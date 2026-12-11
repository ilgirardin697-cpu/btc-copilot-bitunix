"""Fixed pending historical windows. This CLI never arms the prospective pilot."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import zipfile

import numpy as np

from ..rsi_v0.rsi_acquire import write_csv,utc
from ..rsi_v0.rsi_paper import execute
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
    manifest = json.loads((out/"data/manifest.json").read_text("utf-8"))
    frames = {name:np.loadtxt(out/"data"/(name+".csv.gz"),delimiter=",",skiprows=1,ndmin=2)
              for name in ("1h","15m")}
    return manifest,frames,ledgers


def run(out, client=None):
    if out.exists():
        raise ValueError("NEVER_OVERWRITE_HISTORICAL_COMPARISON")
    out.mkdir(parents=True)
    old,frames,old_ledgers = original(out)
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
        outputs[label] = execute(data,out/label)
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
