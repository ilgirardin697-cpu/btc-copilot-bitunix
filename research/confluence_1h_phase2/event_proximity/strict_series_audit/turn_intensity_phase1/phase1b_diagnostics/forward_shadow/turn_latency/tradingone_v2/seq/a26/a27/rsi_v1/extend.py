"""Fixed pending historical windows. This CLI never arms the prospective pilot."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import zipfile

import numpy as np

from ..rsi_v0.rsi_acquire import write_csv,utc
from ..rsi_v0.rsi_paper import execute,load_inputs,PROFILES,replay_profile,economics
from ..rsi_v0.rsi_stream import restore_account
from ....run import csvwrite,dump
from .public import Client,H,M,normalize_bars

F19_ARCHIVE_SHA256 = "5fe41274600af06bb311185029d40533875e3921037208f02c7dc695857d9233"
START = utc("2026-11-27T00:00:00Z")
CUTOFF = utc("2026-12-11T00:00:00Z")
EARLY_H1 = utc("2026-07-01T00:00:00Z")


def original(out):
    archive = Path(__file__).resolve().parent.parent/"rsi_v0/evidence.zip"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != F19_ARCHIVE_SHA256:
        raise ValueError("ORIGINAL_EVIDENCE_CHANGED")
    with zipfile.ZipFile(archive) as z:
        declared = json.loads(z.read("SHA256.json"))
        for name,digest in declared.items():
            if hashlib.sha256(z.read(name)).hexdigest() != digest:
                raise ValueError("ORIGINAL_EVIDENCE_HASH")
        for name in z.namelist():
            if name.startswith("data/"):
                path = (out/name).resolve()
                if not path.is_relative_to(out.resolve()):
                    raise ValueError("ZIP_PATH")
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(z.read(name))
        ledgers = {profile:[json.loads(line) for line in gzip.decompress(z.read(
            "comparison/"+profile+"/ledger.jsonl.gz")).decode().splitlines()]
            for profile in ("LOW27_ALMA4","LOW29_EMA4","LOW27_SMA4")}
        checkpoint = out/"f19-original.sqlite"
        checkpoint.write_bytes(z.read("paper.sqlite"))
    manifest = json.loads((out/"data/manifest.json").read_text("utf-8"))
    frames = {name:np.loadtxt(out/"data"/(name+".csv.gz"),delimiter=",",skiprows=1,ndmin=2)
              for name in ("1h","15m")}
    with sqlite3.connect(checkpoint.resolve().as_uri()+"?mode=ro&immutable=1",uri=True) as db:
        payload,digest = db.execute("SELECT payload,sha FROM checkpoint WHERE id=1").fetchone()
    if hashlib.sha256(payload.encode()).hexdigest() != digest:
        raise ValueError("ORIGINAL_CHECKPOINT_HASH")
    state = json.loads(payload)
    if state["trade_authority"] != "NONE" or state["real_execution"] is not False:
        raise ValueError("ORIGINAL_CHECKPOINT_IDENTITY")
    for frame,values in state["bars"].items():
        if values != frames[frame].tolist():
            raise ValueError("ORIGINAL_CHECKPOINT_DATA")
    for name,prefix in ledgers.items():
        if state["accounts"][name]["ledger"] != prefix:
            raise ValueError("ORIGINAL_CHECKPOINT_PREFIX")
    return manifest,frames,ledgers,state


def continue_profile(frames,start,end,anchor,length,method,account,prefix):
    ledger,broker = restore_account(account)
    if ledger.rows != prefix:
        raise ValueError("ORIGINAL_CHECKPOINT_PREFIX")
    ledger,broker = replay_profile(frames,start,end,anchor,length,method,ledger=ledger,broker=broker)
    if ledger.rows[:len(prefix)] != prefix:
        raise AssertionError("ORIGINAL_REPLAY_PREFIX_CHANGED")
    return ledger,broker


def continue_execute(folder,out,state,prefixes):
    frames,start,end,anchor,matched,manifest = load_inputs(folder)
    if start != state["start"] or anchor != state["anchor"] or end <= state["cutoff"]:
        raise ValueError("FIXED_START_ANCHOR_OR_CUTOFF_CHANGED")
    if out.exists():
        raise ValueError("NEVER_OVERWRITE_HISTORICAL_COMPARISON")
    out.mkdir()
    results = {}
    for name,length,method in PROFILES:
        ledger,broker = continue_profile(frames,start,end,anchor,length,method,state["accounts"][name],prefixes[name])
        dest = out/name
        dest.mkdir()
        for filename,rows in (("trades",broker.trades),("equity",broker.curve),("fills",broker.fills),
            ("entries",[r for r in ledger.rows if r["kind"]=="SIM_ENTRY"]),
            ("rejections",[r for r in ledger.rows if r["kind"]=="SIM_REJECTED"]),
            ("decisions",[r for r in ledger.rows if r["kind"]=="RSI_DECISION"])):
            csvwrite(dest/(filename+".csv"),rows)
        with gzip.open(dest/"ledger.jsonl.gz","wt",encoding="utf-8") as file:
            for record in ledger.rows:
                file.write(json.dumps(record,sort_keys=True,allow_nan=False)+"\n")
        results[name] = dict(summary=broker.summary(),economics=economics(ledger,broker),
            ledger_tip=ledger.tip,records=len(ledger.rows),original_prefix_records=len(prefixes[name]),
            original_prefix_identical=True)
    result = dict(start=start,cutoff=end,initial_anchor_index=anchor,input_sha256=manifest["sha256"],
        matched_hours=matched,results=results,venue="BINANCE_SPOT",
        execution="HISTORICAL_ORIGINAL_M15_MODEL_NOT_PROSPECTIVE",
        continuation="EXACT_SEALED_F19_CHECKPOINT_NO_OLD_RECORD_RECALCULATION",
        original_cutoff=state["cutoff"],selection="ALL_THREE_NO_OPTIMIZATION",
        trade_authority="NONE",real_execution=False)
    dump(out/"summary.json",result)
    return result


def run(out, client=None):
    if out.exists():
        raise ValueError("NEVER_OVERWRITE_HISTORICAL_COMPARISON")
    out.mkdir(parents=True)
    old,frames,old_ledgers,state = original(out)
    client = Client() if client is None else client
    stamp,clock = client.server_time()
    if stamp < CUTOFF:
        raise ValueError("FIXED_CUTOFF_NOT_CLOSED")
    receipts = [clock]
    merged = {}
    for frame in ("1h","15m"):
        values = {int(r[0]):list(r) for r in frames[frame]}
        _,pages = client.bars(frame,int(frames[frame][-1,0]),CUTOFF)
        if frame == "1h":
            _,earlier = client.bars("1h",EARLY_H1,int(frames[frame][0,0]))
            pages = earlier+pages
        for receipt in pages:
            # Never trust a separate normalized transport return value.
            for row in normalize_bars(receipt):
                t = int(row[0])
                if t in values and values[t] != row:
                    raise ValueError("ORIGINAL_PUBLIC_HISTORY_REVISED")
                values[t] = row
        receipts += pages
        merged[frame] = np.asarray([values[t] for t in sorted(values)],float)
    raw = out/"new_raw"
    raw.mkdir()
    new_metadata = []
    for i,receipt in enumerate(receipts):
        path = raw/f"r{i:03}.json"
        path.write_bytes(receipt.raw)
        new_metadata.append(dict(receipt.metadata(),file=path.relative_to(out).as_posix()))
    outputs = {}
    for label,start,first_h,first_m in (
        ("pending_27nov_11dec",START,EARLY_H1,utc("2026-11-20T00:00:00Z")),
        ("extended_18nov_11dec",old["start"],int(frames["1h"][0,0]),int(frames["15m"][0,0]))):
        data = out/(label+"_data")
        data.mkdir()
        (data/"raw").mkdir()
        metadata = []
        for i,r in enumerate(old["receipts"]):
            filename = f"raw/o{i:03}.json"
            (data/filename).write_bytes((out/"data"/r["file"]).read_bytes())
            metadata.append(dict(r,file=filename))
        for i,r in enumerate(new_metadata):
            filename = f"raw/n{i:03}.json"
            (data/filename).write_bytes((out/r["file"]).read_bytes())
            metadata.append(dict(r,file=filename,received_at_ms=r["received_at_ms"]))
        hashes,counts = {},{}
        for frame,first in (("1h",first_h),("15m",first_m)):
            rows = merged[frame][merged[frame][:,0] >= first]
            write_csv(data/(frame+".csv.gz"),rows)
            hashes[frame] = hashlib.sha256((data/(frame+".csv.gz")).read_bytes()).hexdigest()
            counts[frame] = len(rows)
        manifest = dict(venue="BINANCE_SPOT",symbol="BTCUSDT",start=start,cutoff=CUTOFF,
            warmup={"1h":first_h,"15m":first_m},sha256=hashes,rows=counts,receipts=metadata,
            authority="NONE",real_execution=False,selection="ALL_THREE_NO_OPTIMIZATION",
            execution="HISTORICAL_ORIGINAL_M15_MODEL_NOT_PROSPECTIVE")
        (data/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8",newline="\n")
        outputs[label] = (continue_execute(data,out/label,state,old_ledgers)
                          if label.startswith("extended") else execute(data,out/label))
        if label.startswith("extended"):
            for profile,previous in old_ledgers.items():
                with gzip.open(out/label/profile/"ledger.jsonl.gz","rt",encoding="utf-8") as f:
                    actual = [json.loads(line) for line in f]
                if actual[:len(previous)] != previous:
                    raise AssertionError("ORIGINAL_REPLAY_PREFIX_CHANGED")
    (out/"comparison.json").write_text(json.dumps(outputs,indent=2)+"\n",encoding="utf-8",newline="\n")
    return outputs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.out),indent=2))
