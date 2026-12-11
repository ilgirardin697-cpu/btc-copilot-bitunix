"""UTC reports from persisted observed-time events; no messaging integration."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
from ....engine import canonical
from ..rsi_v0.rsi_paper import PROFILES


def daily(book, day, generated_at):
    begin = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()*1000)
    end = begin+86400000
    output = dict(day_utc=day, generated_at=generated_at, market="BINANCE_SPOT",
        execution="OBSERVED_QUOTES_SYNTHETIC_DIRECTIONAL_PAPER",funding="NOT_APPLICABLE_SPOT",
        real_execution=False,trade_authority="NONE",profiles={})
    armed = book.runtime["armed_at"]
    output["coverage"] = "NOT_ARMED_THIS_DAY" if armed >= end else "PARTIAL_DAY" if armed > begin else "ARMED"
    output["source_error_events"] = book.db.execute("SELECT COUNT(*) FROM health WHERE at>=? AND at<?",(begin,end)).fetchone()[0]
    for name,_,_ in PROFILES:
        rows = (json.loads(row[0]) for row in book.db.execute(
            "SELECT payload FROM events WHERE profile=? AND at<? ORDER BY idx",(name,end)))
        opening = closing = peak = 10000.
        maximum_dd = 0.
        fees = net_closed = 0.
        insufficient_liquidity = 0
        decisions,rejects,actions = {},{},{}
        active = {}
        marks_at = None
        closed = []
        for r in rows:
            at,kind = r["available_at"],r["kind"]
            in_day = begin <= at < end
            if kind == "SIM_MARK":
                equity = r["equity"]
                if at < begin:
                    opening = equity
                closing,marks_at = equity,at
                peak = max(peak,equity)
                maximum_dd = max(maximum_dd,(peak-equity)/peak)
            if kind == "SIM_ENTRY":
                active[r["trade_id"]] = dict(r,remaining_qty=r["qty"])
            if kind == "SIM_FILL" and r["trade_id"] in active:
                active[r["trade_id"]]["remaining_qty"] -= r["qty"]
            if kind == "SIM_STOP_UPDATE" and r["trade_id"] in active:
                active[r["trade_id"]].update(current_stop=r["new"],stop_kind=r["kind_name"])
            if kind == "SIM_CLOSED":
                active.pop(r["id"],None)
                if in_day:
                    closed.append(r)
                    net_closed += r["net"]
            if in_day:
                actions[kind] = actions.get(kind,0)+1
                if kind in ("SIM_ENTRY","SIM_FILL"):
                    fees += r["fee"]
                    insufficient_liquidity += int(r.get("liquidity",{}).get("sufficient_at_snapshot") is False)
                if kind == "RSI_DECISION":
                    key = r["decision"]
                    decisions[key] = decisions.get(key,0)+1
                if kind == "SIM_REJECTED":
                    key = r["reason"]
                    rejects[key] = rejects.get(key,0)+1
        output["profiles"][name] = dict(opening_marked_equity=opening,ending_marked_equity=closing,
            marked_net_change=closing-opening,net_closed_trades=net_closed,fees=fees,
            cumulative_marked_drawdown=maximum_dd,closed=closed,open_positions=list(active.values()),
            decisions=decisions,rejection_reasons=rejects,events=actions,last_mark_at=marks_at,
            insufficient_displayed_liquidity_fills=insufficient_liquidity,
            liquidity_assumption="SYNTHETIC_FILLS_NO_DEPTH_OR_EXECUTION_GUARANTEE",
            market_timestamp_verified=False,
            mark_stale=bool(active and (marks_at is None or min(end,generated_at)-marks_at > 60000)),
            quote_path_during_outages="UNKNOWN_NOT_RETROSPECTIVELY_FILLED")
    text = canonical(output).decode()
    book.db.execute("INSERT OR REPLACE INTO reports VALUES (?,?,?)",
                    (day,text,hashlib.sha256(text.encode()).hexdigest()))
    return output


def write_reports(book, folder, now):
    folder.mkdir(parents=True,exist_ok=True)
    date = datetime.fromtimestamp(now/1000,timezone.utc).date()
    results = []
    for value in (date-timedelta(days=1),date):
        result = daily(book,value.isoformat(),now)
        dest = folder/(value.isoformat()+".json")
        temp = folder/(value.isoformat()+".tmp")
        temp.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8",newline="\n")
        temp.replace(dest)
        results.append(result)
    return results
