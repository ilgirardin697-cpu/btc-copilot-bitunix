"""Durable, isolated closed-bar paper model. Never represents exchange/live fills.

A restart processes unseen closed candles once; downtime fills are explicitly
historical modeled catch-up. State, receipt chain and all three broker accounts
commit atomically in SQLite. No pickle, credentials, exchange SDK or order path.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import time

import numpy as np

from ....engine import Ledger, canonical
from ....paper import Paper
from ....maths import H, M
from .rsi_paper import PROFILES, load_inputs, replay_profile, economics


def implementation_hash():
    here = Path(__file__).resolve().parents[3]
    paths = [here/"a26/a27/rsi_v0/rsi_stream.py", here/"a26/a27/rsi_v0/rsi_paper.py", here/"paper.py",
             here/"engine.py", here/"maths.py", here/"a26/a27/audit.py",
             here.parent/"profile.py", here.parent/"backquant.py"]
    # Shared numerical kernels and cost model are also pinned across restarts.
    from research.confluence_1h import indicators
    from research.confluence_1h_phase2.event_proximity.strict_series_audit.turn_intensity_phase1.phase1b_diagnostics.forward_shadow.swing_capture import simulator
    paths += [Path(indicators.__file__), Path(simulator.__file__)]
    return hashlib.sha256(b"".join(p.read_bytes() for p in paths)).hexdigest()


def export_account(ledger, broker):
    return dict(ledger=ledger.rows, tip=ledger.tip,
                broker={k: deepcopy(v) for k, v in vars(broker).items() if k != "log"})


def restore_account(account):
    ledger = Ledger()
    ledger.rows = deepcopy(account["ledger"])
    ledger.tip = Ledger.verify(ledger.rows)
    if ledger.tip != account["tip"]:
        raise ValueError("STATE_LEDGER_TIP")
    broker = Paper(ledger)
    if set(account["broker"]) != set(vars(broker))-{"log"}:
        raise ValueError("STATE_BROKER_SCHEMA")
    for k, v in account["broker"].items():
        setattr(broker, k, deepcopy(v))
    return ledger, broker


def verify_receipts(folder, manifest):
    receipts = manifest.get("receipts", [])
    if not receipts:
        raise ValueError("PUBLIC_SOURCE_RECEIPTS_REQUIRED")
    root = folder.resolve()
    for receipt in receipts:
        path = (root/receipt["file"]).resolve()
        if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != receipt["sha256"]:
            raise ValueError("SOURCE_RECEIPT_HASH_OR_PATH")
        if not receipt["url"].startswith("https://data-api.binance.vision/api/v3/"):
            raise ValueError("PUBLIC_PROVIDER_REQUIRED")
    return receipts


class StreamStore:
    """One explicit local database. No services, deployment or background start."""
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS checkpoint (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL, sha TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS batches (seq INTEGER PRIMARY KEY, payload TEXT NOT NULL, sha TEXT NOT NULL)")

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _load(self):
        row = self.db.execute("SELECT payload,sha FROM checkpoint WHERE id=1").fetchone()
        prev = "0"*64
        last = None
        for seq, payload, digest in self.db.execute("SELECT seq,payload,sha FROM batches ORDER BY seq"):
            record = json.loads(payload)
            if seq != record["seq"] or record["prev_hash"] != prev or hashlib.sha256(payload.encode()).hexdigest() != digest:
                raise ValueError("RECEIPT_CHAIN_CORRUPT")
            if seq != (0 if last is None else last["seq"]+1):
                raise ValueError("RECEIPT_SEQUENCE_CORRUPT")
            prev, last = digest, record
        if row is None:
            if last is not None:
                raise ValueError("MISSING_CHECKPOINT")
            return None, prev, 0
        payload, digest = row
        if hashlib.sha256(payload.encode()).hexdigest() != digest or last is None or last["state_sha256"] != digest:
            raise ValueError("CHECKPOINT_CORRUPT")
        state = json.loads(payload)
        if (state["schema"] != 1 or state["trade_authority"] != "NONE" or
                state["real_execution"] is not False or
                state["implementation_sha256"] != implementation_hash()):
            raise ValueError("STATE_IDENTITY_OR_CODE_CHANGED")
        return state, prev, last["seq"]+1

    def state(self):
        self.db.execute("BEGIN")
        try:
            state, _, _ = self._load()
            self.db.execute("COMMIT")
            return state
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def ingest(self, folder, *, received_at_ms=None, historical_catchup=False):
        frames, start, end, anchor, _, manifest = load_inputs(folder)
        receipts = verify_receipts(folder, manifest)
        now = time.time_ns()//1000000 if received_at_ms is None else received_at_ms
        if type(now) is not int or now < end or any(r["received_at_ms"] > now+1000 for r in receipts):
            raise ValueError("OPEN_CANDLE_OR_RECEIPT_IN_FUTURE")
        if not historical_catchup and now-end > 2*M:
            raise ValueError("STALE_INPUT_REQUIRES_EXPLICIT_HISTORICAL_CATCHUP")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            old, prev, seq = self._load()
            arrays = {name: frame.a.tolist() for name, frame in frames.items()}
            if old:
                if old["start"] != start or old["anchor"] != anchor:
                    raise ValueError("FIXED_START_OR_ANCHOR_CHANGED")
                if end < old["cutoff"]:
                    raise ValueError("TIME_REVERSED")
                for name, values in old["bars"].items():
                    if len(arrays[name]) < len(values) or arrays[name][:len(values)] != values:
                        raise ValueError("CLOSED_HISTORY_REVISION")
                if end == old["cutoff"]:
                    self.db.execute("COMMIT")
                    return dict(status="DUPLICATE_NOOP", cutoff=end, batches=seq)
            accounts, summaries, ledger_ranges = {}, {}, {}
            for name, length, method in PROFILES:
                ledger, broker = restore_account(old["accounts"][name]) if old else (Ledger(), Paper())
                if not old:
                    broker.log = ledger
                first_record = len(ledger.rows)
                ledger, broker = replay_profile(frames, start, end, anchor, length, method,
                                                ledger=ledger, broker=broker)
                accounts[name] = export_account(ledger, broker)
                ledger_ranges[name] = dict(first=first_record, end_exclusive=len(ledger.rows))
                summaries[name] = dict(summary=broker.summary(), economics=economics(ledger, broker),
                                       ledger_tip=ledger.tip)
            state = dict(schema=1, trade_authority="NONE", real_execution=False,
                         implementation_sha256=implementation_hash(), start=start,
                         cutoff=end, anchor=anchor, bars=arrays, accounts=accounts,
                         warmup=manifest["warmup"], summaries=summaries)
            payload = canonical(state).decode()
            digest = hashlib.sha256(payload.encode()).hexdigest()
            catchup_bars = (end-(old["cutoff"] if old else start))//M
            historical = historical_catchup or catchup_bars > 1
            batch = dict(seq=seq, prev_hash=prev, state_sha256=digest,
                         received_at_ms=now, cutoff=end, bars_processed=catchup_bars,
                         execution="HISTORICAL_CATCHUP" if historical else "CONTINUOUS_CLOSED_BAR_MODEL",
                         fills="MODELED_OPEN_FROM_CLOSED_BAR_NOT_OBSERVED_LIVE",
                         ledger_ranges=ledger_ranges,
                         input_sha256=manifest["sha256"], receipts=receipts)
            text = canonical(batch).decode()
            self.db.execute("INSERT INTO batches VALUES (?,?,?)",
                            (seq, text, hashlib.sha256(text.encode()).hexdigest()))
            self.db.execute("INSERT OR REPLACE INTO checkpoint VALUES (1,?,?)", (payload, digest))
            self.db.execute("COMMIT")
            return dict(status="COMMITTED", cutoff=end, batches=seq+1,
                        summaries=summaries, mode=batch["execution"])
        except BaseException:
            self.db.execute("ROLLBACK")
            raise


def poll_once(store, spool):
    from .rsi_acquire import request, acquire
    state = store.state()
    if state is None:
        raise ValueError("BOOTSTRAP_WITH_VERIFIED_INPUT_REQUIRED")
    clock, _, receipt = request("/api/v3/time")
    if abs(clock["serverTime"]-receipt["received_at_ms"]) > 60000:
        raise ValueError("CLOCK_SKEW")
    cutoff = clock["serverTime"]//M*M
    if cutoff <= state["cutoff"]:
        return dict(status="WAIT_NO_NEW_CLOSED_BAR", cutoff=state["cutoff"])
    dest = spool/(str(cutoff)+"-"+str(receipt["received_at_ms"]))
    acquire(dest, state["start"], cutoff, state["warmup"])
    return store.ingest(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--historical-catchup", action="store_true")
    parser.add_argument("--poll", action="store_true")
    parser.add_argument("--spool", type=Path)
    parser.add_argument("--cycles", type=int, default=1, help="0 polls until Ctrl-C; not a deployed service")
    args = parser.parse_args()
    if args.cycles < 0 or bool(args.data) == bool(args.poll) or args.poll and args.spool is None:
        parser.error("Choose --data or --poll --spool; cycles >= 0")
    with StreamStore(args.state) as store:
        if args.data:
            print(json.dumps(store.ingest(args.data, historical_catchup=args.historical_catchup)))
        else:
            cycle = 0
            while args.cycles == 0 or cycle < args.cycles:
                print(json.dumps(poll_once(store, args.spool)), flush=True)
                cycle += 1
                if args.cycles == 0 or cycle < args.cycles:
                    time.sleep(60)
