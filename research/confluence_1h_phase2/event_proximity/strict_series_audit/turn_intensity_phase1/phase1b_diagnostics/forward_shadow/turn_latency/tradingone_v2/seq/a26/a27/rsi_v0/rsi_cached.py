"""Explicit historical fallback from SHA256-verified existing public captures.

Never claims to download new data. No model parameters are selected from results.
"""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.parse
import numpy as np

from .rsi_acquire import utc, write_csv
from .rsi_paper import execute
from .rsi_evidence import public_restart_check

START = utc("2026-11-18T00:00:00Z")
CUTOFF = utc("2026-11-26T07:00:00Z")
MID = utc("2026-11-22T00:00:00Z")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(cache, out):
    if out.exists():
        raise ValueError("NEVER_OVERWRITE_CACHED_DERIVATION")
    out.mkdir(parents=True)
    (out/"raw").mkdir()
    receipts, sources = [], []
    merged = {"1h": {}, "15m": {}}
    for dirname in ("tv2_data", "seq_data", "seq26_data"):
        root = cache/dirname
        manifest = json.loads((root/"manifest.json").read_text("utf-8"))
        if manifest["venue"] != "BINANCE_SPOT" or manifest["symbol"] != "BTCUSDT":
            raise ValueError("CACHE_VENUE")
        sources.append(dict(folder=dirname, manifest_sha256=digest(root/"manifest.json")))
        reconstructed = {"1h": {}, "15m": {}}
        selected = []
        for original in manifest["receipts"]:
            interval = original.get("params", {}).get("interval")
            if interval not in ("1h", "15m") or original["file"] == "forming.json":
                continue
            path = root/original["file"]
            if digest(path) != original["sha256"]:
                raise ValueError("ORIGINAL_PUBLIC_RECEIPT_HASH")
            if original.get("status", original.get("http_status")) != 200:
                raise ValueError("ORIGINAL_PUBLIC_HTTP_STATUS")
            if original["params"].get("symbol") != "BTCUSDT":
                raise ValueError("CACHE_SYMBOL")
            step = 3600000 if interval == "1h" else 900000
            for record in json.loads(path.read_bytes()):
                t = record[0]
                if type(t) is not int or record[6] != t+step-1:
                    raise ValueError("CACHE_TIMESTAMP_SCHEMA")
                if t+step > CUTOFF:
                    continue
                row = [t] + [float(v) for v in record[1:6]]
                previous = merged[interval].get(t)
                if previous is not None and previous != row:
                    raise ValueError("PUBLIC_CAPTURE_REVISION")
                reconstructed[interval][t] = row
                merged[interval][t] = row
            file = "raw/"+dirname+"_"+original["file"]
            (out/file).write_bytes(path.read_bytes())
            captured = original.get("received_at", original.get("response_received_at"))
            receipt = dict(original, file=file,
                           url=original["url"]+"?"+urllib.parse.urlencode(original["params"]),
                           received_at_ms=utc(captured), original_capture_folder=dirname)
            receipts.append(receipt)
            selected.append(original["file"])
        # Independently compare every cached normalized bar to verified raw JSON.
        for interval in ("1h", "15m"):
            if dirname == "tv2_data":
                if interval != "1h":
                    continue
                path = root/"bars.csv.gz"
                expected_hash = manifest["bars_sha256"]
            else:
                path = root/(interval+".csv.gz")
                expected_hash = manifest["frames"][interval]["sha256"]
            if digest(path) != expected_hash:
                raise ValueError("ORIGINAL_NORMALIZED_CACHE_HASH")
            a = np.loadtxt(path, delimiter=",", skiprows=1, ndmin=2)
            for row in a:
                raw = merged[interval].get(int(row[0]))
                if raw is None or not np.array_equal(row, raw):
                    raise ValueError("CACHE_CSV_NOT_EXPLAINED_BY_PUBLIC_RAW")
        sources[-1]["selected_receipt_files"] = selected
    hashes, warmup, counts = {}, {}, {}
    for interval, bytime in merged.items():
        rows = np.array([bytime[t] for t in sorted(bytime)], float)
        if interval == "15m":
            rows = rows[rows[:, 0] >= START-7*24*3600000]
        write_csv(out/(interval+".csv.gz"), rows)
        hashes[interval] = digest(out/(interval+".csv.gz"))
        warmup[interval] = int(rows[0, 0])
        counts[interval] = len(rows)
    manifest = dict(schema=1, venue="BINANCE_SPOT", symbol="BTCUSDT", start=START,
                    cutoff=CUTOFF, warmup=warmup, sha256=hashes, rows=counts,
                    receipts=receipts, reused_cache_sources=sources,
                    provenance="REUSED_DOCUMENTED_PUBLIC_CAPTURES_NOT_NEW_DOWNLOAD",
                    period_reason="Fresh acquisition blocked; availability-fixed historical fallback",
                    trade_authority="NONE", real_execution=False)
    (out/"manifest.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    prepare(args.cache, args.out/"data")
    result = execute(args.out/"data", args.out/"comparison")
    repeat = execute(args.out/"data", args.out/"reproduction")
    if result != repeat:
        raise AssertionError("CACHED_REPRODUCTION_MISMATCH")
    restart = public_restart_check(args.out/"data", args.out, result, mid=MID)
    (args.out/"restart-validation.json").write_text(json.dumps(restart, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(dict(comparison=result, restart=restart), indent=2))
