"""Atomic incremental market observations and three quote-paper accounts."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import time

import numpy as np
from ....engine import canonical, Ledger
from ....paper import Paper
from ....maths import Frame, H, M
from ..audit import fractal_energy
from ..rsi_v0.rsi_paper import PROFILES, profile_series, plan_for_signal, num
from .broker import QuotePaper
from .public import normalize_bars, normalize_quote, SourceError, Receipt
from .pivots import advance
from . import archive as custody
from research.confluence_1h import indicators
from research.confluence_1h_phase2.event_proximity.strict_series_audit.turn_intensity_phase1.phase1b_diagnostics.forward_shadow.swing_capture import simulator

APP_ID = 0x49474f44
CORE_FIELDS = set(vars(Paper()))-{"log","trades","fills","curve"}


def code_hash():
    here = Path(__file__).resolve().parent
    seq = here.parents[2]
    paths = [here/(name+".py") for name in
             ("__init__","public","broker","pivots","store","reports","service","safety","archive","storage")]
    paths += [seq/"paper.py", seq/"maths.py", seq/"engine.py",
              seq/"a26/a27/audit.py", seq/"a26/a27/rsi_v0/rsi_paper.py"]
    paths += [seq.parent/"profile.py",seq.parent/"profile.json",seq.parent/"source_manifest.json",
              seq.parent/"backquant.py"]
    paths += [Path(indicators.__file__),Path(simulator.__file__)]
    material = [p.read_bytes().replace(b"\r\n",b"\n") for p in paths]
    material += [np.__version__.encode()]
    return hashlib.sha256(b"\0".join(material)).hexdigest()


class EventList:
    """Paper's lists are views of its existing journal events, not growing snapshots."""
    def __init__(self, ledger, kind):
        self.ledger, self.kind = ledger, kind

    def append(self, value):
        pass  # Paper writes the equivalent SIM_* journal event in the same transaction.

    def __len__(self):
        return self.ledger.db.execute("SELECT COUNT(*) FROM events WHERE profile=? AND kind=?",
                                      (self.ledger.name,self.kind)).fetchone()[0]

    def __iter__(self):
        for row in self.ledger.db.execute("SELECT payload FROM events WHERE profile=? AND kind=? ORDER BY idx",
                                         (self.ledger.name,self.kind)):
            yield json.loads(row[0])

    def __getitem__(self, index):
        if index != -1:
            return list(self)[index]
        row = self.ledger.db.execute("SELECT payload FROM events WHERE profile=? AND kind=? ORDER BY idx DESC LIMIT 1",
                                     (self.ledger.name,self.kind)).fetchone()
        if row is None:
            raise IndexError(index)
        return json.loads(row[0])


class SQLLedger:
    def __init__(self, db, name, receipt=None):
        self.db,self.name,self.receipt = db,name,receipt
        last = db.execute("SELECT idx,digest FROM events WHERE profile=? ORDER BY idx DESC LIMIT 1",(name,)).fetchone()
        self.index,self.tip = (last[0]+1,last[1]) if last else (0,"0"*64)

    def add(self, kind, when, **fields):
        if kind == "SIM_ENTRY":
            fields["fill_assumption"] = "FIRST_OBSERVED_POST_DECISION_BID_ASK_PLUS_ADVERSE_SLIPPAGE"
        elif kind == "SIM_CLOSED":
            fields["evidence"] = "ENGINEERING_OBSERVED_QUOTES_NOT_STRATEGY_VALIDATION"
        record = dict(index=self.index, kind=kind, available_at=int(when), profile=self.name,
                      source_receipt_id=self.receipt, **deepcopy(fields))
        record["prev_hash"] = self.tip
        record["record_hash"] = hashlib.sha256(canonical(record)).hexdigest()
        text = canonical(record).decode()
        self.db.execute("INSERT INTO events VALUES (?,?,?,?,?,?)",
                        (self.name,self.index,kind,int(when),text,record["record_hash"]))
        self.index += 1
        self.tip = record["record_hash"]
        return deepcopy(record)


class Book:
    def __init__(self, path, clock=None):
        self.path = Path(path).resolve()
        self.archive_folder = self.path.parent/"archives"
        self.clock = clock or (lambda: time.time_ns()//1000000)
        self.identity = code_hash()
        self._hcache = None
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        tables = self.db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        app = self.db.execute("PRAGMA application_id").fetchone()[0]
        if tables and app != APP_ID:
            self.db.close()
            raise ValueError("FOREIGN_DATABASE_REFUSED")
        self.lease = sqlite3.connect(str(path)+".lease",timeout=0,isolation_level=None)
        try:
            self.lease.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            self.db.close()
            self.lease.close()
            raise ValueError("PAPER_WRITER_ALREADY_RUNNING") from error
        self.db.execute(f"PRAGMA application_id={APP_ID}")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL, digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY, metadata TEXT NOT NULL, raw BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS bars (frame TEXT, t INTEGER, payload TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(frame,t));
CREATE TABLE IF NOT EXISTS accounts (name TEXT PRIMARY KEY, payload TEXT NOT NULL, digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (profile TEXT, idx INTEGER, kind TEXT, at INTEGER, payload TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(profile,idx));
CREATE INDEX IF NOT EXISTS events_kind_time ON events(profile,kind,at);
CREATE TABLE IF NOT EXISTS health (id INTEGER PRIMARY KEY, at INTEGER NOT NULL, code TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reports (day TEXT PRIMARY KEY, payload TEXT NOT NULL, digest TEXT NOT NULL);
""")
        custody.schema(self.db)
        try:
            if self.db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("SQLITE_INTEGRITY")
            self.runtime = self._meta()
            if self.runtime and self.runtime["implementation"] != self.identity:
                raise ValueError("CODE_CHANGED_REVIEW_MIGRATION_REQUIRED")
            self._verify_accounts()
        except BaseException:
            self.db.close()
            self.lease.close()
            raise

    def close(self):
        self.db.close()
        self.lease.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _meta(self):
        row = self.db.execute("SELECT payload,digest FROM meta WHERE id=1").fetchone()
        if row is None:
            return None
        if hashlib.sha256(row[0].encode()).hexdigest() != row[1]:
            raise ValueError("META_CORRUPT")
        state = json.loads(row[0])
        if state["trade_authority"] != "NONE" or state["real_execution"] is not False:
            raise ValueError("PAPER_IDENTITY_INVALID")
        return state

    def _verify_accounts(self):
        names = {row[0] for row in self.db.execute("SELECT name FROM accounts")}
        expected = {name for name,_,_ in PROFILES}
        if self.runtime is not None and names != expected:
            raise ValueError("ACCOUNT_SET_CORRUPT")
        if self.runtime is None and (names or self.db.execute(
                "SELECT 1 FROM events UNION ALL SELECT 1 FROM bars LIMIT 1").fetchone()):
            raise ValueError("PAPER_STATE_INCOMPLETE")
        for name,text,digest in self.db.execute("SELECT name,payload,digest FROM accounts"):
            if hashlib.sha256(text.encode()).hexdigest() != digest:
                raise ValueError("ACCOUNT_CORRUPT")
            state = json.loads(text)
            if set(state["core"]) != CORE_FIELDS:
                raise ValueError("ACCOUNT_CORE_CORRUPT")
            rows = (json.loads(r[0]) for r in self.db.execute("SELECT payload FROM events WHERE profile=? ORDER BY idx",(name,)))
            if Ledger.verify(rows) != state["ledger_tip"]:
                raise ValueError("JOURNAL_CORRUPT")
        for rid,metadata,raw in self.db.execute("SELECT id,metadata,raw FROM receipts"):
            meta = json.loads(metadata)
            receipt = Receipt(meta["url"],meta["sent_at_ms"],meta["received_at_ms"],raw,meta["status"])
            if hashlib.sha256(raw).hexdigest() != meta["sha256"] or receipt.id != rid:
                raise ValueError("RAW_RECEIPT_CORRUPT")
        custody.verify(self.db,self.archive_folder)
        missing = self.db.execute("""SELECT 1 FROM events e
            LEFT JOIN receipts r ON r.id=json_extract(e.payload,'$.source_receipt_id')
            LEFT JOIN archived_quotes a ON a.id=json_extract(e.payload,'$.source_receipt_id')
            WHERE json_extract(e.payload,'$.source_receipt_id') IS NOT NULL AND r.id IS NULL AND a.id IS NULL LIMIT 1""").fetchone()
        if missing:
            raise ValueError("EVENT_SOURCE_RECEIPT_MISSING")
        previous,normalized = None,None
        query = "SELECT t,payload,receipt FROM bars ORDER BY receipt,t"
        for t,payload,rid in self.db.execute(query):
            if rid != previous:
                source = self.db.execute("SELECT metadata,raw FROM receipts WHERE id=?",(rid,)).fetchone()
                if source is None:
                    raise ValueError("RAW_RECEIPT_MISSING")
                metadata,raw = source
                meta = json.loads(metadata)
                normalized = {int(row[0]):canonical(row).decode() for row in normalize_bars(
                    Receipt(meta["url"],meta["sent_at_ms"],meta["received_at_ms"],raw,meta["status"]))}
                previous = rid
            if normalized.get(t) != payload:
                raise ValueError("STORED_NORMALIZATION_DIFFERS_FROM_RAW")

    def _receipt(self, receipt):
        metadata = canonical(receipt.metadata()).decode()
        existing = self.db.execute("SELECT metadata,raw FROM receipts WHERE id=?",(receipt.id,)).fetchone()
        if existing is None:
            existing = custody.get(self.db,self.archive_folder,receipt.id)
        if existing:
            if existing != (metadata,receipt.raw):
                raise ValueError("RECEIPT_CONFLICT")
            return False
        self.db.execute("INSERT INTO receipts VALUES (?,?,?)",(receipt.id,metadata,receipt.raw))
        return True

    def receipt(self, rid):
        """Read exact original bytes from hot SQLite or verified compressed custody."""
        row = self.db.execute("SELECT metadata,raw FROM receipts WHERE id=?",(rid,)).fetchone()
        if row is None:
            row = custody.get(self.db,self.archive_folder,rid)
        if row is None:
            return None
        meta = json.loads(row[0])
        return Receipt(meta["url"],meta["sent_at_ms"],meta["received_at_ms"],row[1],meta["status"])

    def _insert_bars(self, receipts):
        for receipt in receipts:
            rows = normalize_bars(receipt)
            frame = "1h" if "interval=1h" in receipt.url else "15m"
            self._receipt(receipt)
            for row in rows:
                t = int(row[0])
                text = canonical(row).decode()
                old = self.db.execute("SELECT payload FROM bars WHERE frame=? AND t=?",(frame,t)).fetchone()
                if old and old[0] != text:
                    raise ValueError("CLOSED_HISTORY_REVISION")
                self.db.execute("INSERT OR IGNORE INTO bars VALUES (?,?,?,?)",(frame,t,text,receipt.id))
        for frame,step in (("1h",H),("15m",M)):
            times = [r[0] for r in self.db.execute("SELECT t FROM bars WHERE frame=? ORDER BY t",(frame,))]
            if any(b-a != step for a,b in zip(times,times[1:])):
                raise ValueError("CLOSED_HISTORY_GAP")
        for t,text in self.db.execute("SELECT t,payload FROM bars WHERE frame='1h'"):
            parts = [json.loads(r[0]) for r in self.db.execute("SELECT payload FROM bars WHERE frame='15m' AND t>=? AND t<? ORDER BY t",(t,t+H))]
            if len(parts) == 4:
                expected = [parts[0][1],max(r[2] for r in parts),min(r[3] for r in parts),parts[-1][4],sum(r[5] for r in parts)]
                if not np.allclose(expected,json.loads(text)[1:],rtol=1e-12,atol=1e-7):
                    raise ValueError("H1_M15_MISMATCH")

    def record_clock(self, receipt):
        if not receipt.url.endswith("/api/v3/time"):
            raise SourceError("CLOCK_ROUTE")
        stamp = receipt.payload().get("serverTime")
        if type(stamp) is not int or abs(stamp-receipt.received) > 60000:
            raise SourceError("CLOCK_SKEW")
        self._receipt(receipt)

    def frame(self):
        latest = self.cursor("1h")
        if self._hcache and self._hcache[0] == latest:
            return self._hcache[1]
        rows = [json.loads(r[0]) for r in self.db.execute("SELECT payload FROM bars WHERE frame='1h' ORDER BY t")]
        frame = Frame(np.array(rows,float),"1h",int(rows[-1][0])+H)
        self._hcache = (latest,frame)
        return frame

    def _account(self, name, receipt=None):
        ledger = SQLLedger(self.db,name,receipt)
        broker = QuotePaper(ledger)
        row = self.db.execute("SELECT payload FROM accounts WHERE name=?",(name,)).fetchone()
        pending = None
        if row:
            data = json.loads(row[0])
            for k,v in data["core"].items():
                setattr(broker,k,v)
            pending = data["pending_signal"]
        broker.trades,broker.fills,broker.curve = EventList(ledger,"SIM_CLOSED"),EventList(ledger,"SIM_FILL"),EventList(ledger,"SIM_MARK")
        return ledger,broker,pending

    def _save(self, name, ledger, broker, pending):
        data = dict(core={k:deepcopy(getattr(broker,k)) for k in CORE_FIELDS},
                    pending_signal=pending,ledger_tip=ledger.tip)
        text = canonical(data).decode()
        self.db.execute("INSERT OR REPLACE INTO accounts VALUES (?,?,?)",(name,text,hashlib.sha256(text.encode()).hexdigest()))

    def _save_meta(self, runtime):
        text = canonical(runtime).decode()
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (1,?,?)",(text,hashlib.sha256(text.encode()).hexdigest()))

    def bootstrap(self, receipts, now=None):
        if self.runtime is not None:
            raise ValueError("NEVER_RESET_ACCOUNT")
        now = self.clock() if now is None else now
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self._insert_bars(receipts)
            h = self.frame()
            m = [json.loads(r[0]) for r in self.db.execute("SELECT payload FROM bars WHERE frame='15m' ORDER BY t")]
            if len(h.a) < 3001 or len(m) < 266 or now-(m[-1][0]+M) > M or now < m[-1][0]+M:
                raise ValueError("WARMUP_OR_FRESH_BOOTSTRAP_REQUIRED")
            tracker = {}
            for row in m:
                advance(tracker,row)
            runtime = dict(implementation=self.identity,trade_authority="NONE",real_execution=False,
                mode="PROSPECTIVE_OBSERVED_QUOTES_SPOT_SYNTHETIC",armed_at=now,anchor=len(h.a)-1,
                start=int(h.a[-1,0])+H,last_decision=int(h.a[-1,0])+H,pivots=tracker,
                last_quote=None,last_quote_id=None,atr=h.at(int(h.a[-1,0])+H)["atr"],atr_at=int(h.a[-1,0])+H)
            for name,_,_ in PROFILES:
                ledger,broker,_ = self._account(name)
                ledger.add("PAPER_ACCOUNT_STARTED",now,initial_equity=10000.,mode=runtime["mode"],
                           historical_trades_imported=0)
                ledger.add("SIM_MARK",now,equity=10000.,cash=10000.,open_id=None,halted=False)
                self._save(name,ledger,broker,None)
            self._save_meta(runtime)
            self.db.execute("COMMIT")
            self.runtime = runtime
        except BaseException:
            self.db.execute("ROLLBACK")
            self._hcache = None
            raise

    def ingest(self, receipts, now=None, recovery=False):
        if self.runtime is None:
            raise ValueError("BOOTSTRAP_REQUIRED")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            runtime = self._meta()
            self._insert_bars(receipts)
            h = self.frame()
            new_hour = h.records[-1]["available_at"] > runtime["last_decision"]
            if new_hour:
                raw_fe,fe = fractal_energy(h.a)
                series = {name:profile_series(h.a,runtime["anchor"],length,method) for name,length,method in PROFILES}
            index = {int(row[0])+H:i for i,row in enumerate(h.a)}
            new_rows = self.db.execute("SELECT payload,receipt FROM bars WHERE frame='15m' AND t>? ORDER BY t",(runtime["pivots"]["last"],)).fetchall()
            for text,receipt_id in new_rows:
                row = json.loads(text)
                m = advance(runtime["pivots"],row)
                when = int(row[0])+M
                if when not in index or when <= runtime["last_decision"]:
                    continue
                i = index[when]
                context = h.at(when)
                h_receipt = self.db.execute("SELECT receipt FROM bars WHERE frame='1h' AND t=?",(when-H,)).fetchone()[0]
                seen = max(json.loads(self.db.execute("SELECT metadata FROM receipts WHERE id=?",(rid,)).fetchone()[0])["received_at_ms"] for rid in (receipt_id,h_receipt))
                decision_at = self.clock() if now is None else now
                if decision_at < seen:
                    raise ValueError("DECISION_BEFORE_DATA")
                descriptive = {k:context.get(k) for k in ("ao","ao_slope","adx","adx_slope","plus_di","minus_di",
                    "pececillos","tendencia","tiburones","roja","bbwp","bbwp_slope","tsa_trend","tsa_speed","atr")}
                descriptive.update(fe_raw=num(raw_fe[i]),fe27_hma5=num(fe[i]),filtering="DESCRIPTIVE_ONLY")
                for name,_,_ in PROFILES:
                    ledger,broker,pending = self._account(name,receipt_id)
                    value,thresholds,signals = series[name]
                    side = int(signals[i])
                    record = ledger.add("RSI_DECISION",decision_at,market_signal_at=when,
                        data_received_at=seen,decision_at=decision_at,side=side,
                        decision="LONG" if side==1 else "SHORT" if side==-1 else "WAIT",
                        ingestion="RECOVERY_NOT_PROSPECTIVE" if recovery else "CONTINUOUS_OBSERVATION",
                        reason="RAW_THRESHOLD_CROSS" if side else "NO_NEW_CROSS",
                        value=num(value[i]),lower=num(thresholds[i,0]),upper=num(thresholds[i,2]),
                        context=descriptive,source_h1_receipt=h_receipt,source_m15_receipt=receipt_id)
                    if side:
                        plan = plan_for_signal(dict(record,available_at=when),context,m,side)
                        plan.update(decision_at=decision_at,market_signal_at=when,expires_at=decision_at+10000)
                        reason = ("RECOVERED_OR_STALE_SIGNAL_NOT_PROSPECTIVE" if recovery or decision_at-when >= M else
                                  "POSITION_OPEN_NO_AVERAGING" if broker.position else
                                  "CUMULATIVE_RISK_BUDGET" if broker.halted else
                                  "PENDING_SIGNAL_EXISTS" if pending else None)
                        if reason:
                            ledger.add("SIM_REJECTED",decision_at,trade_id=plan["id"],side=side,reason=reason)
                        else:
                            pending = plan
                            ledger.add("AWAITING_POST_DECISION_QUOTE",decision_at,trade_id=plan["id"],
                                       quote_deadline=plan["expires_at"])
                    self._save(name,ledger,broker,pending)
                runtime["last_decision"] = when
            runtime["atr"],runtime["atr_at"] = h.records[-1]["atr"],h.records[-1]["available_at"]
            self._save_meta(runtime)
            self.db.execute("COMMIT")
            self.runtime = runtime
        except BaseException:
            self.db.execute("ROLLBACK")
            self._hcache = None
            raise

    def quote(self, receipt, now=None):
        quote = normalize_quote(receipt)  # Normalization is always from these retained raw bytes.
        now = self.clock() if now is None else now
        if receipt.received > now+1000 or now-receipt.received > 10000 or receipt.received-receipt.sent > 10000:
            raise SourceError("STALE_OR_FUTURE_PUBLIC_QUOTE")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            runtime = self._meta()
            if runtime is None:
                raise ValueError("BOOTSTRAP_REQUIRED")
            if not self._receipt(receipt):
                self.db.execute("COMMIT")
                return "DUPLICATE_NOOP"
            previous = runtime["last_quote"]
            if previous is not None and receipt.received <= previous:
                raise SourceError("QUOTE_TIME_REVERSED_OR_DUPLICATED")
            atr = runtime["atr"] if receipt.received-runtime["atr_at"] <= H+M else None
            for name,_,_ in PROFILES:
                ledger,broker,pending = self._account(name,receipt.id)
                if previous is not None and receipt.received-previous > 60000 and broker.position:
                    ledger.add("UNOBSERVED_QUOTE_GAP",receipt.received,gap_ms=receipt.received-previous,
                               recovered_fills_inferred=False)
                if broker.position:
                    broker.observe(quote,atr)
                if pending:
                    if receipt.sent < pending["decision_at"]:
                        ledger.add("QUOTE_NOT_AFTER_DECISION",receipt.received,trade_id=pending["id"])
                    elif receipt.received > pending["expires_at"]:
                        ledger.add("SIM_REJECTED",receipt.received,trade_id=pending["id"],side=pending["side"],
                                   reason="NO_FRESH_POST_DECISION_QUOTE")
                        pending = None
                    else:
                        broker.enter(pending,quote)
                        pending = None
                self._save(name,ledger,broker,pending)
            runtime.update(last_quote=receipt.received,last_quote_id=receipt.id)
            self._save_meta(runtime)
            self.db.execute("COMMIT")
            self.runtime = runtime
            return "COMMITTED"
        except BaseException:
            self.db.execute("ROLLBACK")
            self._hcache = None
            raise

    def active(self):
        return any(json.loads(row[0])["core"]["position"] or json.loads(row[0])["pending_signal"]
                   for row in self.db.execute("SELECT payload FROM accounts"))

    def health(self, code, now=None):
        self.db.execute("INSERT INTO health(at,code) VALUES (?,?)",(self.clock() if now is None else now,code))

    def cursor(self, frame):
        row = self.db.execute("SELECT MAX(t) FROM bars WHERE frame=?",(frame,)).fetchone()
        return row[0]

    def accounts(self):
        return {name:dict(summary=self._account(name)[1].summary(),
                          pending_signal=json.loads(text)["pending_signal"],
                          ledger_tip=json.loads(text)["ledger_tip"])
                for name,text in self.db.execute("SELECT name,payload FROM accounts")}
