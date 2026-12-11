"""Offline RSI-first paper replay: no network, credentials or scheduler.

Reuses audited a27 profiles and seq.Paper. Exploratory, not Bitman private
parity, a futures simulator, a validated strategy or a live execution path.
"""
import argparse
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

import numpy as np

from ..audit import smoothed_rsi, percentile_thresholds, crosses
from ....maths import Frame, H, M
from ....engine import Ledger
from ....paper import Paper
from ....run import csvwrite, dump

PROFILES = (("LOW27_ALMA4", 27, "ALMA"),
            ("LOW29_EMA4", 29, "EMA"),
            ("LOW27_SMA4", 27, "SMA"))


def profile_series(bars, anchor, length, method):
    """Fixed initial load anchor; no eviction or refitting on later bars."""
    value = smoothed_rsi(bars[:, 3], length, method)
    thresholds = percentile_thresholds(value, anchor)
    return value, thresholds, crosses(value, thresholds[:, 0], thresholds[:, 2])


def check_overlap(h1, m15):
    """Check every fully overlapping hourly candle against quarter hours."""
    by_time = {int(row[0]): row for row in m15}
    count = 0
    for row in h1:
        t = int(row[0])
        parts = [by_time.get(t + j*M) for j in range(4)]
        if any(part is None for part in parts):
            continue
        a = np.asarray(parts)
        expected = [a[0, 1], a[:, 2].max(), a[:, 3].min(),
                    a[-1, 4], a[:, 5].sum()]
        if not np.allclose(expected, row[1:], rtol=1e-12, atol=1e-7):
            raise ValueError("H1_M15_MISMATCH")
        count += 1
    return count


def load_inputs(folder):
    """User-supplied local data, hashes checked; venue assertion not certified."""
    manifest = json.loads((folder/"manifest.json").read_text("utf-8"))
    if manifest["venue"] != "BINANCE_SPOT" or manifest["symbol"] != "BTCUSDT":
        raise ValueError("SPOT_ONLY_FUTURES_BLOCKED")
    start, end = manifest["start"], manifest["cutoff"]
    if (type(start) is not int or type(end) is not int or
            start % M or end % M or end <= start):
        raise ValueError("INVALID_REPLAY_WINDOW")
    frames = {}
    for name in ("1h", "15m"):
        file = folder/(name+".csv.gz")
        if hashlib.sha256(file.read_bytes()).hexdigest() != manifest["sha256"][name]:
            raise ValueError("INPUT_HASH")
        frames[name] = Frame(np.loadtxt(file, delimiter=",", skiprows=1, ndmin=2),
                             name, end)
    h1, m15 = frames["1h"].a, frames["15m"].a
    anchor = int(np.searchsorted(h1[:, 0]+H, start, side="right")-1)
    if anchor < 3000 or np.count_nonzero(m15[:, 0]+M <= start) < 266:
        raise ValueError("INSUFFICIENT_FIXED_WARMUP")
    if (m15[-1, 0]+M != end or h1[-1, 0]+H != end//H*H or
            not np.any(m15[:, 0] == start)):
        raise ValueError("MISSING_WINDOW_COVERAGE")
    matched = check_overlap(h1, m15)
    if not matched:
        raise ValueError("NO_OVERLAP")
    return frames, start, end, anchor, matched, manifest


def plan_for_signal(record, h1, m15, side):
    if side not in (-1, 1):
        raise ValueError("SIDE_REQUIRED")
    when = record["available_at"]
    if h1["available_at"] != when or m15["available_at"] != when:
        raise ValueError("CLOSED_DECISION_ALIGNMENT")
    pivot = m15["known_low"] if side == 1 else m15["known_high"]
    if pivot is not None and pivot["known_at"] > when:
        raise ValueError("FUTURE_PIVOT")
    return dict(id=record["record_hash"][:20], side=side, at=when,
                signal_price=m15["close"], atr=h1["atr"],
                pivot=pivot["price"] if pivot else None,
                thesis_level=pivot["price"] if pivot else None)


def num(x):
    return float(x) if np.isfinite(x) else None


def replay_profile(frames, start, end, anchor, length, method, *, ledger=None, broker=None):
    """Raw H1 threshold-cross baseline, all filters descriptive only.

    Independent account; no reverse/scale-in on an existing position. Entries
    at next modeled 15m open; adverse-first existing broker.
    """
    hframe, mframe = frames["1h"], frames["15m"]
    value, thresholds, signal = profile_series(hframe.a, anchor, length, method)
    index = {int(row[0]+H): i for i, row in enumerate(hframe.a)}
    if (ledger is None) != (broker is None):
        raise ValueError("LEDGER_BROKER_PAIR_REQUIRED")
    ledger = Ledger() if ledger is None else ledger
    broker = Paper(ledger) if broker is None else broker
    if broker.log is not ledger:
        raise ValueError("LEDGER_BROKER_MISMATCH")
    for row in mframe.a:
        t = int(row[0])
        if t < start or t+M > end:
            continue
        if broker.last_closed is not None and t < broker.last_closed:
            continue
        broker.step(row, hframe.at(t)["atr"])
        when = t+M
        if when not in index:
            continue
        i = index[when]
        h, m = hframe.at(when), mframe.at(when)
        side = int(signal[i])
        r = ledger.add("RSI_DECISION", when, side=side,
                       decision=("LONG" if side == 1 else "SHORT" if side == -1 else "WAIT"),
                       value=num(value[i]), lower=num(thresholds[i, 0]),
                       upper=num(thresholds[i, 2]),
                       reason=("RAW_THRESHOLD_CROSS" if side else "NO_NEW_CROSS"),
                       context={k: h.get(k) for k in ("ao", "ao_slope", "adx",
                           "adx_slope", "plus_di", "minus_di", "bbwp",
                           "bbwp_slope", "pececillos", "roja", "tsa_trend")},
                       evidence="EXPLORATORY_REPLAY_NOT_PRIVATE_BITMAN_SIGNAL")
        if side:
            broker.enqueue(plan_for_signal(r, h, m, side))
    if Ledger.verify(ledger.rows) != ledger.tip:
        raise AssertionError("LEDGER")
    return ledger, broker


def economics(ledger, broker):
    """Include actual modeled entries, rejects and costs; retain censored exposure."""
    counts = Counter(r["kind"] for r in ledger.rows)
    rejections = Counter(r["reason"] for r in ledger.rows if r["kind"] == "SIM_REJECTED")
    decisions = Counter(r["decision"] for r in ledger.rows if r["kind"] == "RSI_DECISION")
    entry_fees = sum(r["fee"] for r in ledger.rows if r["kind"] == "SIM_ENTRY")
    exit_fees = sum(r["fee"] for r in broker.fills)
    return dict(entries=counts["SIM_ENTRY"], exit_fills=len(broker.fills),
                decisions=dict(decisions), rejections=dict(rejections),
                gross_closed=sum(t["gross"] for t in broker.trades),
                entry_fees_all=entry_fees, exit_fees_all=exit_fees,
                fees_all=entry_fees+exit_fees,
                marked_net=broker.summary()["marked_equity"]-10000.,
                open_unrealized=broker.summary()["marked_equity"]-broker.cash,
                profit_factor=(sum(max(0., t["net"]) for t in broker.trades) /
                               -sum(min(0., t["net"]) for t in broker.trades)
                               if any(t["net"] < 0 for t in broker.trades) else None))


def execute(folder, out):
    if out.exists():
        raise ValueError("NEVER_OVERWRITE_REPLAY")
    frames, start, end, anchor, matched, manifest = load_inputs(folder)
    out.mkdir(parents=True)
    results = {}
    for name, length, method in PROFILES:
        ledger, broker = replay_profile(frames, start, end, anchor, length, method)
        dest = out/name
        dest.mkdir()
        csvwrite(dest/"trades.csv", broker.trades)
        csvwrite(dest/"equity.csv", broker.curve)
        csvwrite(dest/"fills.csv", broker.fills)
        csvwrite(dest/"entries.csv", [r for r in ledger.rows if r["kind"]=="SIM_ENTRY"])
        csvwrite(dest/"rejections.csv", [r for r in ledger.rows if r["kind"]=="SIM_REJECTED"])
        csvwrite(dest/"decisions.csv", [r for r in ledger.rows if r["kind"]=="RSI_DECISION"])
        with gzip.open(dest/"ledger.jsonl.gz", "wt", encoding="utf-8") as handle:
            for r in ledger.rows:
                handle.write(json.dumps(r, sort_keys=True, allow_nan=False)+"\n")
        results[name] = dict(summary=broker.summary(), ledger_tip=ledger.tip,
                             records=len(ledger.rows), economics=economics(ledger, broker))
    result = dict(start=start, cutoff=end, initial_anchor_index=anchor,
                  initial_anchor_close=int(frames["1h"].a[anchor, 0]+H),
                  input_sha256=manifest["sha256"], matched_hours=matched,
                  venue="BINANCE_SPOT_ASSERTED_BY_INPUT", results=results,
                  execution="MODELED_15M_OPEN_ADVERSE_FIRST_NOT_ACTUAL_FILL",
                  shorts="SYNTHETIC_DIRECTIONAL_PAPER_NOT_FUTURES",
                  fees="EXISTING_PAPER_ASSUMPTIONS",
                  evidence="EXPLORATORY_NOT_VALIDATED_NO_PRIVATE_PARITY",
                  selection="ALL_THREE_REPORTED_NO_WINNER_SELECTED",
                  trade_authority="NONE", real_execution=False)
    dump(out/"summary.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(execute(args.data, args.out), allow_nan=False))
