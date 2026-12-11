"""Reproducible economic comparison and restart proof on documented public data."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

import numpy as np

from .rsi_acquire import acquire, write_csv
from .rsi_paper import execute, load_inputs, PROFILES
from .rsi_stream import StreamStore

MID = 1796342400000  # 2026-12-04 00:00 UTC, fixed before results


def public_restart_check(data, out, baseline, mid=MID):
    frames, start, end, _, _, manifest = load_inputs(data)
    if not start < mid < end:
        raise ValueError("FIXED_RESTART_CUT_OUTSIDE_WINDOW")
    prefix = out/"restart-prefix"
    prefix.mkdir()
    shutil.copytree(data/"raw", prefix/"raw")
    prefix_manifest = dict(manifest, cutoff=mid, sha256={}, rows={})
    for name, step in (("1h", 3600000), ("15m", 900000)):
        a = frames[name].a
        write_csv(prefix/(name+".csv.gz"), a[a[:, 0]+step <= mid])
        prefix_manifest["sha256"][name] = hashlib.sha256((prefix/(name+".csv.gz")).read_bytes()).hexdigest()
        prefix_manifest["rows"][name] = int(np.count_nonzero(a[:, 0]+step <= mid))
    (prefix/"manifest.json").write_text(json.dumps(prefix_manifest, indent=2)+"\n", encoding="utf-8")
    db = out/"paper.sqlite"
    with StreamStore(db) as store:
        first = store.ingest(prefix, historical_catchup=True)
    with StreamStore(db) as store:
        resumed = store.ingest(data, historical_catchup=True)
        duplicate = store.ingest(data, historical_catchup=True)
        state = store.state()
        for name, _, _ in PROFILES:
            if resumed["summaries"][name]["ledger_tip"] != baseline["results"][name]["ledger_tip"]:
                raise AssertionError("PUBLIC_RESTART_LEDGER_MISMATCH")
            if resumed["summaries"][name]["summary"] != baseline["results"][name]["summary"]:
                raise AssertionError("PUBLIC_RESTART_ECONOMICS_MISMATCH")
        if duplicate["status"] != "DUPLICATE_NOOP":
            raise AssertionError("PUBLIC_RESTART_DUPLICATED_OPERATIONS")
        store.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return dict(first_cutoff=mid, first_batches=first["batches"],
                final_batches=resumed["batches"], duplicate_status=duplicate["status"],
                profiles_identical_to_full_replay=3, checkpoint_cutoff=state["cutoff"],
                execution="HISTORICAL_MODELED_CATCHUP_NOT_LIVE_TRADES")


def run(folder):
    if folder.exists():
        raise ValueError("NEVER_OVERWRITE_EVIDENCE")
    folder.mkdir(parents=True)
    data = folder/"data"
    acquire(data)
    result = execute(data, folder/"comparison")
    repeat = execute(data, folder/"reproduction")
    if result != repeat:
        raise AssertionError("INDEPENDENT_REPLAY_SUMMARY_MISMATCH")
    for profile, _, _ in PROFILES:
        for name in ("trades.csv", "equity.csv", "decisions.csv", "entries.csv", "fills.csv", "rejections.csv"):
            if (folder/"comparison"/profile/name).read_bytes() != (folder/"reproduction"/profile/name).read_bytes():
                raise AssertionError("INDEPENDENT_REPLAY_CSV_MISMATCH")
    restart = public_restart_check(data, folder, result)
    (folder/"restart-validation.json").write_text(json.dumps(restart, indent=2)+"\n", encoding="utf-8")
    lines = ["# I-GOD RSI PAPER V0 — virtual modeled operations",
             "", "BTCUSDT Binance Spot; 2026-11-27 00:00 to 2026-12-11 00:00 UTC.",
             "Three independent 10,000 USDT accounts. No winner selected. Not a validation of economic edge.",
             "SHORT is synthetic directional arithmetic, not executable Spot borrowing or a futures model.",
             "Fees 0.1% and adverse slippage 0.05% per fill; M15 adverse-first bar resolution.",
             "", "| Profile | Entries | Closed L/S | Realized net USDT | Marked equity USDT | All fees USDT | Max DD |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for name, _, _ in PROFILES:
        row = result["results"][name]
        s, e = row["summary"], row["economics"]
        lines.append(f"| {name} | {e['entries']} | {s['long']}/{s['short']} | {s['net_realized']:.6f} | {s['marked_equity']:.6f} | {e['fees_all']:.6f} | {s['max_close_drawdown']:.4%} |")
        print("PROFILE_RESULT "+json.dumps(dict(profile=name, **row), sort_keys=True))
        for line in (folder/"comparison"/name/"trades.csv").read_text("utf-8").splitlines():
            print("TRADE_CSV "+name+" "+line)
    lines += ["", "WAIT decisions, rejected crosses, fills, equity and censored open positions are retained in the artifact.",
              "Every completed virtual trade is in comparison/<profile>/trades.csv.",
              "Independent replay CSVs are byte-identical. Restart at 2026-12-04 preserves all three ledger tips and economics; duplicate ingestion is a no-op.",
              "SQLite checkpoint is supplied for explicit local continuation; no service has been started.",
              "Public source responses, URLs, receipt times and SHA256 hashes are in data/manifest.json and data/raw/.",
              "Previous negative research findings remain unchanged. No Divergence Intelligence or PR53/54 activation.",
              "", "PAPER ONLY. TRADE AUTHORITY NONE. REAL EXECUTION DISABLED. NO DEPLOYMENT."]
    (folder/"REPORT.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    checksums = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.name not in ("SHA256.json", "paper.sqlite-wal", "paper.sqlite-shm"):
            checksums[path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    (folder/"SHA256.json").write_text(json.dumps(checksums, indent=2)+"\n", encoding="utf-8")
    print("RESTART_RESULT "+json.dumps(restart, sort_keys=True))
    print("COMPARISON_REPORT_BEGIN\n"+(folder/"REPORT.md").read_text("utf-8")+"COMPARISON_REPORT_END")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.out)
