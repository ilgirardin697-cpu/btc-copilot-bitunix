"""Synthetic integration tests. No market evidence or network downloads."""
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

try:
    import numpy as np
except ImportError as error:
    raise unittest.SkipTest("Numerical research CI requires NumPy") from error

from ....engine import Ledger
from ....paper import Paper, FEE, SLIP, be_level
from ....maths import Frame,H,M
from . import store
from .broker import QuotePaper
from .pivots import advance
from .public import Receipt,normalize_quote,normalize_bars,url_for,SourceError
from .reports import daily
from .safety import check_environment


def receipt(frame, rows, at):
    step = H if frame=="1h" else M
    body = [[int(r[0])]+[str(v) for v in r[1:]]+[int(r[0])+step-1,"0",1,"0","0","0"] for r in rows]
    url = url_for("/api/v3/klines",dict(symbol="BTCUSDT",interval=frame,
        startTime=int(rows[0][0]),endTime=int(rows[-1][0])+step-1,limit=1000))
    return Receipt(url,at-100,at,json.dumps(body).encode())


def quotes(at, bid=109.9, ask=110., sent=None):
    raw = json.dumps(dict(symbol="BTCUSDT",bidPrice=str(bid),askPrice=str(ask),
                          bidQty="10",askQty="10")).encode()
    return Receipt(url_for("/api/v3/ticker/bookTicker",{"symbol":"BTCUSDT"}),at-1 if sent is None else sent,at,raw)


def arrays(hours):
    x = np.arange(hours*4)
    c = 100+3*np.sin(x/11)+.0001*x
    m = np.column_stack((x*M,c,c+.2,c-.2,c,np.ones(len(x))))
    h = np.asarray([[a[0,0],a[0,1],a[:,2].max(),a[:,3].min(),a[-1,4],a[:,5].sum()]
                    for a in m.reshape(-1,4,6)])
    return h,m


def force_cross(bars, anchor, length, method):
    n = len(bars)
    signs = np.zeros(n,int)
    signs[-1] = 1
    return np.full(n,50.),np.tile([25.,50.,75.],(n,1)),signs


class Public(unittest.TestCase):
    def test_book_ticker_does_not_require_nonexistent_rest_update_id(self):
        quote = normalize_quote(quotes(1000))
        self.assertIsNone(quote["update_id"])
        self.assertFalse(quote["exchange_timestamp_provided"])

    def test_every_private_or_order_route_is_rejected(self):
        for route in ("/api/v3/order","/api/v3/account","/fapi/v1/order","https://api.bitunix.com"):
            with self.assertRaises(SourceError):
                url_for(route)

    def test_rejects_unexpected_query_and_futures_symbol(self):
        with self.assertRaises(SourceError):
            url_for("/api/v3/ticker/bookTicker",{"symbol":"BTCUSDT","signature":"none"})
        with self.assertRaises(SourceError):
            url_for("/api/v3/ticker/bookTicker",{"symbol":"BTCUSD_PERP"})

    def test_raw_quote_normalization_and_hash(self):
        r = quotes(1000)
        q = normalize_quote(r)
        self.assertEqual(q["ask"],110.)
        self.assertEqual(r.sha,hashlib.sha256(r.raw).hexdigest())
        bad = Receipt(r.url,r.sent,r.received,r.raw.replace(b'109.9',b'111.9'))
        with self.assertRaises(SourceError):
            normalize_quote(bad)

    def test_bars_raw_normalization_and_future_candle_rejected(self):
        h,_ = arrays(2)
        r = receipt("1h",h,2*H+1000)
        self.assertEqual(normalize_bars(r),h.tolist())
        bad = Receipt(r.url,0,H,r.raw)
        with self.assertRaises(SourceError):
            normalize_bars(bad)

    def test_sensitive_environment_fails_without_exposing_values(self):
        with self.assertRaises(PermissionError) as found:
            check_environment({"BITUNIX_API_KEY":"DO_NOT_PRINT_CANARY"})
        self.assertNotIn("DO_NOT_PRINT_CANARY",str(found.exception))
        with self.assertRaises(PermissionError):
            check_environment({"TRADE_AUTHORITY":"LIVE"})


class Broker(unittest.TestCase):
    def plan(self, at=1000):
        return dict(id="x",side=1,at=at,decision_at=at,market_signal_at=0,
                    pivot=95.,atr=1.,signal_price=100.,thesis_level=95.)

    def test_reuses_original_entry_sizing_and_fees_after_decision(self):
        ledger = Ledger()
        b = QuotePaper(ledger)
        q = normalize_quote(quotes(1002,bid=99.9,ask=100.))
        b.enter(self.plan(),q)
        self.assertIsInstance(b,Paper)
        p = b.position
        self.assertAlmostEqual(p["entry"],100*(1+SLIP))
        self.assertAlmostEqual(p["entry_fee"],p["qty"]*p["entry"]*FEE)
        self.assertEqual(p["entry_at"],1002)
        entry = next(r for r in ledger.rows if r["kind"]=="SIM_ENTRY")
        self.assertEqual(entry["entry_latency_ms"],2)
        self.assertTrue(all(r["available_at"] <= 1002 for r in ledger.rows))
        self.assertEqual(b.curve[-1]["available_at"],1002)

    def test_cannot_use_quote_requested_before_decision(self):
        b = QuotePaper(Ledger())
        with self.assertRaisesRegex(ValueError,"PRECEDES"):
            b.enter(self.plan(1001),normalize_quote(quotes(1002,sent=1000)))

    def test_partial_be_trailing_and_quote_gap_reconcile(self):
        ledger = Ledger()
        b = QuotePaper(ledger)
        b.enter(self.plan(),normalize_quote(quotes(1002,bid=99.9,ask=100.)))
        b.observe(normalize_quote(quotes(2000,bid=102.,ask=102.1)),.2)
        self.assertTrue(b.position["tp1"])
        self.assertTrue(any(r["kind"]=="BE_ARMED" for r in ledger.rows))
        b.observe(normalize_quote(quotes(100000,bid=90.,ask=90.1)),.2)
        self.assertIsNone(b.position)
        trade = b.trades[0]
        self.assertEqual(trade["exit_at"],100000)
        self.assertEqual(trade["signal_at"],1000)
        self.assertAlmostEqual(trade["net"],trade["gross"]-trade["entry_fee"]-trade["exit_fees"])
        self.assertAlmostEqual(b.cash,10000+trade["net"])
        self.assertEqual(Ledger.verify(ledger.rows),ledger.tip)

    def test_timeout_uses_received_time_not_artificial_m15_delay(self):
        b = QuotePaper(Ledger())
        b.enter(self.plan(),normalize_quote(quotes(1002,bid=99.9,ask=100.)))
        b.observe(normalize_quote(quotes(1002+24*H-1,bid=100.,ask=100.1)),1.)
        self.assertIsNotNone(b.position)
        b.observe(normalize_quote(quotes(1002+24*H,bid=100.,ask=100.1)),1.)
        self.assertEqual(b.trades[0]["exit_reason"],"TIMEOUT_24H")

    def test_incremental_pivots_equal_original_frame_levels(self):
        _,m = arrays(100)
        frame = Frame(m,"15m",100*H)
        state = {}
        for row,expected in zip(m,frame.records):
            actual = advance(state,row)
            for name in ("known_low","known_high"):
                for key in ("price","known_at","pivot_at"):
                    self.assertEqual(actual[name][key] if actual[name] else None,
                                     expected[name][key] if expected[name] else None)

    def test_long_break_even_without_valid_atr_and_trailing_never_widens(self):
        self._break_even_matrix(1)

    def test_short_break_even_without_valid_atr_and_trailing_never_widens(self):
        self._break_even_matrix(-1)

    def _break_even_matrix(self, side):
        for atr in (None,float("nan"),float("inf"),-float("inf"),0.,-1.,"invalid",True):
            with self.subTest(side=side,atr=atr):
                ledger = Ledger()
                b = QuotePaper(ledger)
                plan = dict(self.plan(),side=side,pivot=95. if side==1 else 105.)
                b.enter(plan,normalize_quote(quotes(1002,bid=99.9,ask=100.)))
                entry = b.position["entry"]
                tp = normalize_quote(quotes(2000,bid=102. if side==1 else 97.9,
                                             ask=102.1 if side==1 else 98.))
                b.observe(tp,atr)
                floor = be_level(entry,side,0.)
                self.assertTrue(b.position["tp1"])
                self.assertAlmostEqual(b.position["stop"],floor)
                updates = [r for r in ledger.rows if r["kind"]=="SIM_STOP_UPDATE"]
                self.assertEqual(updates[-1]["kind_name"],"NET_BE_STOP")
                b.observe(normalize_quote(quotes(3000,bid=103. if side==1 else 96.9,
                                                 ask=103.1 if side==1 else 97.)),.1)
                tightened = b.position["stop"]
                self.assertGreater(side*(tightened-floor),0)
                b.observe(normalize_quote(quotes(4000,bid=104. if side==1 else 95.9,
                                                 ask=104.1 if side==1 else 96.)),10.)
                b.observe(normalize_quote(quotes(5000,bid=104.5 if side==1 else 95.4,
                                                 ask=104.6 if side==1 else 95.5)),atr)
                self.assertEqual(b.position["stop"],tightened)
                self.assertTrue(all(side*(r["new"]-r["old"])>0 for r in ledger.rows if r["kind"]=="SIM_STOP_UPDATE"))

    def test_insufficient_displayed_liquidity_is_explicit_for_entry_and_exit(self):
        ledger = Ledger()
        b = QuotePaper(ledger)
        q = normalize_quote(quotes(1002,bid=99.9,ask=100.))
        q["ask_qty"] = .001
        b.enter(self.plan(),q)
        q = normalize_quote(quotes(2000,bid=102.,ask=102.1))
        q["bid_qty"] = .001
        b.observe(q,None)
        fills = [r for r in ledger.rows if r["kind"] in ("SIM_ENTRY","SIM_FILL")]
        self.assertEqual(len(fills),2)
        self.assertTrue(all(r["liquidity"]["status"]=="INSUFFICIENT_DISPLAYED_QUANTITY" for r in fills))
        self.assertTrue(all(r["quote_market_timestamp"] is None and not r["market_timestamp_verified"] for r in fills))
        self.assertEqual([r["liquidity"]["book_side"] for r in fills],["ask","bid"])


class Persistence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        cls.h,cls.m = arrays(3003)
        cls.end = 3002*H
        warmup = []
        for i in range(0,3002,1000):
            warmup.append(receipt("1h",cls.h[i:min(i+1000,3002)],cls.end+1000))
        warmup.append(receipt("15m",cls.m[3002*4-672:3002*4],cls.end+1000))
        cls.template = cls.folder/"template.sqlite"
        with store.Book(cls.template) as book:
            book.bootstrap(warmup,now=cls.end+2000)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/"paper.sqlite"
        shutil.copy2(self.template,self.path)
        self.at = 3003*H+1000
        self.pages = [receipt("1h",self.h[-1:],self.at),
                      receipt("15m",self.m[-4:],self.at)]

    def tearDown(self):
        self.temp.cleanup()

    def signal(self, book, now=None):
        with patch.object(store,"profile_series",side_effect=force_cross):
            book.ingest(self.pages,now=self.at+200 if now is None else now)

    def test_bootstrap_never_imports_historical_trades(self):
        with store.Book(self.path) as b:
            self.assertEqual(len(b.accounts()),3)
            self.assertTrue(all(s["summary"]["completed"]==0 for s in b.accounts().values()))
            self.assertFalse(b.active())

    def test_first_quote_after_decision_restart_and_dedup(self):
        with store.Book(self.path) as b:
            self.signal(b)
            self.assertTrue(b.active())
        q = quotes(self.at+300)
        with store.Book(self.path) as b:
            self.assertEqual(b.quote(q,now=self.at+400),"COMMITTED")
            first = b.accounts()
            self.assertTrue(all(a["summary"]["censored_open"] for a in first.values()))
            self.assertEqual(b.quote(q,now=self.at+400),"DUPLICATE_NOOP")
            self.assertEqual(first,b.accounts())
            self.assertEqual(len({a["ledger_tip"] for a in first.values()}),3)
            for row in b.db.execute("SELECT payload FROM events WHERE kind='SIM_ENTRY'"):
                event = json.loads(row[0])
                self.assertEqual(event["fill_assumption"],
                                 "FIRST_OBSERVED_POST_DECISION_BID_ASK_PLUS_ADVERSE_SLIPPAGE")
            b.quote(quotes(self.at+1000,bid=50.,ask=50.1),now=self.at+1100)
            closed = [json.loads(row[0]) for row in b.db.execute(
                "SELECT payload FROM events WHERE kind='SIM_CLOSED'")]
            self.assertEqual(len(closed),3)
            self.assertTrue(all(r["evidence"]=="ENGINEERING_OBSERVED_QUOTES_NOT_STRATEGY_VALIDATION" for r in closed))

    def test_backfilled_signals_are_logged_but_not_traded(self):
        with store.Book(self.path) as b:
            self.signal(b,now=self.at+M)
            self.assertFalse(b.active())
            count = b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_REJECTED'").fetchone()[0]
            self.assertEqual(count,3)

    def test_long_be_after_disconnection_persists_without_fresh_atr(self):
        self._persisted_break_even(1)

    def test_short_be_after_disconnection_persists_without_fresh_atr(self):
        self._persisted_break_even(-1)

    def _persisted_break_even(self, side):
        def cross(bars,anchor,length,method):
            result = force_cross(bars,anchor,length,method)
            result[2][-1] = side
            return result
        with store.Book(self.path) as b:
            with patch.object(store,"profile_series",side_effect=cross):
                b.ingest(self.pages,now=self.at+200)
            b.quote(quotes(self.at+300,bid=109.9 if side==1 else 100.,
                           ask=110. if side==1 else 100.1),now=self.at+400)
        # Reconnect with a genuinely new quote. H1 ATR is now stale; no
        # recovered OHLC is allowed to execute the missing path.
        later = self.at+2*H
        q = quotes(later,bid=113. if side==1 else 96.9,ask=113.1 if side==1 else 97.)
        with store.Book(self.path) as b:
            b.quote(q,now=later+100)
            stops = {}
            for name,a in b.accounts().items():
                p = a["summary"]["censored_open"]
                self.assertTrue(p["tp1"])
                self.assertAlmostEqual(p["stop"],be_level(p["entry"],side,0.))
                stops[name] = p["stop"]
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='UNOBSERVED_QUOTE_GAP'").fetchone()[0],3)
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_FILL'").fetchone()[0],3)
        with store.Book(self.path) as b:
            self.assertEqual(b.quote(q,now=later+100),"DUPLICATE_NOOP")
            b.quote(quotes(later+5000,bid=q.payload()["bidPrice"],ask=q.payload()["askPrice"]),now=later+5100)
            self.assertEqual(stops,{name:a["summary"]["censored_open"]["stop"] for name,a in b.accounts().items()})
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_FILL'").fetchone()[0],3)

    def test_short_outage_recovered_cross_is_not_a_prospective_entry(self):
        with store.Book(self.path) as b:
            with patch.object(store,"profile_series",side_effect=force_cross):
                b.ingest(self.pages,now=self.at+200,recovery=True)
            self.assertFalse(b.active())
            decisions = [json.loads(row[0]) for row in b.db.execute(
                "SELECT payload FROM events WHERE kind='RSI_DECISION'")]
            self.assertTrue(all(r["ingestion"]=="RECOVERY_NOT_PROSPECTIVE" for r in decisions))
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_REJECTED'").fetchone()[0],3)

    def _cycle_client(self):
        from types import SimpleNamespace
        clock = Receipt(url_for("/api/v3/time"),self.at-100,self.at,
                        json.dumps({"serverTime":self.at}).encode())
        calls = []
        def bars(frame,start,cutoff):
            calls.append((frame,start,cutoff))
            source = self.pages[0 if frame=="1h" else 1]
            return normalize_bars(source),[source]
        client = SimpleNamespace(server_time=lambda:(self.at,clock),bars=bars,
                                 quote=lambda:quotes(self.at+300))
        return client,calls

    def test_worker_first_refresh_after_restart_rejects_recovered_signal(self):
        from .service import cycle
        client,calls = self._cycle_client()
        with store.Book(self.path,clock=lambda:self.at+200) as b:
            with patch.object(store,"profile_series",side_effect=force_cross):
                cycle(b,client)
            self.assertFalse(b.active())
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_ENTRY'").fetchone()[0],0)
        self.assertEqual([frame for frame,_,_ in calls],["1h","15m"])
        self.assertEqual(calls[0][1],3001*H)
        self.assertEqual(calls[1][1],3002*H-M)

    def test_worker_continuous_refresh_fills_only_new_post_decision_quote(self):
        from .service import cycle
        client,_ = self._cycle_client()
        client._paper_clock_seen = self.at-60000
        client.quote = lambda:quotes(self.at+500)
        with store.Book(self.path,clock=lambda:self.at+400) as b:
            with patch.object(store,"profile_series",side_effect=force_cross):
                cycle(b,client)
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_ENTRY'").fetchone()[0],3)
            for row in b.db.execute("SELECT payload FROM events WHERE kind='SIM_ENTRY'"):
                event = json.loads(row[0])
                self.assertEqual(event["available_at"],self.at+500)
                self.assertEqual(event["decision_at"],self.at+400)

    def test_worker_flags_short_source_failure_as_recovery(self):
        from .service import cycle
        client,_ = self._cycle_client()
        client._paper_clock_seen = self.at-60000
        original = client.server_time
        def unavailable():
            raise SourceError("temporary_public_source")
        client.server_time = unavailable
        with store.Book(self.path,clock=lambda:self.at+400) as b:
            with self.assertRaises(SourceError):
                cycle(b,client)
            self.assertTrue(client._paper_source_interrupted)
            client.server_time = original
            with patch.object(store,"profile_series",side_effect=force_cross):
                cycle(b,client)
            self.assertFalse(b.active())
            self.assertFalse(client._paper_source_interrupted)

    def test_expired_pending_signal_not_filled_after_outage(self):
        with store.Book(self.path) as b:
            self.signal(b)
            b.quote(quotes(self.at+20000),now=self.at+20001)
            self.assertTrue(all(a["summary"]["censored_open"] is None for a in b.accounts().values()))

    def test_quote_requested_before_decision_cannot_open_position(self):
        with store.Book(self.path) as b:
            self.signal(b)
            b.quote(quotes(self.at+300,sent=self.at),now=self.at+400)
            self.assertTrue(all(a["summary"]["censored_open"] is None for a in b.accounts().values()))
            self.assertTrue(b.active())

    def test_normalized_rows_are_always_checked_against_raw(self):
        with store.Book(self.path) as b:
            self.signal(b)
            old = b.accounts()
            changed = self.h[-1:].copy()
            changed[0,4] += .01
            bad = receipt("1h",changed,self.at+1000)
            with self.assertRaisesRegex(ValueError,"REVISION"):
                b.ingest([bad],now=self.at+1100)
            self.assertEqual(old,b.accounts())

    def test_partial_failure_rolls_back_all_three_accounts(self):
        with store.Book(self.path) as b:
            before = b.accounts()
            with patch.object(store,"profile_series",side_effect=RuntimeError("power_loss")):
                with self.assertRaises(RuntimeError):
                    b.ingest(self.pages,now=self.at+200)
            self.assertEqual(before,b.accounts())
            self.assertEqual(b.cursor("1h"),3001*H)
            # A rolled-back uncommitted candle may differ on the retry. Its raw
            # response, rather than a stale in-memory frame, must supply the price.
            h,m = self.h[-1:].copy(),self.m[-4:].copy()
            h[:,1:5] += 1.
            m[:,1:5] += 1.
            b.ingest([receipt("1h",h,self.at),receipt("15m",m,self.at)],now=self.at+200)
            self.assertEqual(b.frame().a[-1,4],h[0,4])

    def test_corruption_stops_without_reset(self):
        with store.Book(self.path) as b:
            b.db.execute("UPDATE accounts SET payload='{}' WHERE name='LOW27_ALMA4'")
        with self.assertRaisesRegex(ValueError,"CORRUPT"):
            store.Book(self.path)

    def test_missing_account_stops_instead_of_recreating_initial_cash(self):
        with store.Book(self.path) as b:
            b.db.execute("DELETE FROM accounts WHERE name='LOW27_ALMA4'")
        with self.assertRaisesRegex(ValueError,"ACCOUNT_SET_CORRUPT"):
            store.Book(self.path)

    def test_missing_runtime_cannot_bootstrap_over_existing_account_history(self):
        with store.Book(self.path) as b:
            b.db.execute("DELETE FROM meta")
        with self.assertRaisesRegex(ValueError,"PAPER_STATE_INCOMPLETE"):
            store.Book(self.path)

    def test_foreign_database_is_not_modified(self):
        other = Path(self.temp.name)/"foreign.sqlite"
        db = sqlite3.connect(other)
        db.execute("CREATE TABLE real_position (id INTEGER)")
        db.commit()
        db.close()
        before = other.read_bytes()
        with self.assertRaisesRegex(ValueError,"FOREIGN"):
            store.Book(other)
        self.assertEqual(before,other.read_bytes())

    def test_daily_report_pnl_fees_and_open_positions(self):
        with store.Book(self.path) as b:
            self.signal(b)
            b.quote(quotes(self.at+300),now=self.at+400)
            from datetime import datetime,timezone
            day = datetime.fromtimestamp((self.at+300)/1000,timezone.utc).date().isoformat()
            result = daily(b,day,self.at+500)
            for profile,r in result["profiles"].items():
                self.assertEqual(len(r["open_positions"]),1)
                self.assertGreater(r["fees"],0)
                self.assertLess(r["marked_net_change"],0)
                self.assertEqual(r["decisions"]["LONG"],1)

    def test_context_is_descriptive_and_complete(self):
        with store.Book(self.path) as b:
            self.signal(b)
            decision = json.loads(b.db.execute("SELECT payload FROM events WHERE kind='RSI_DECISION' LIMIT 1").fetchone()[0])
            self.assertEqual(decision["context"]["filtering"],"DESCRIPTIVE_ONLY")
            required = {"ao","adx","plus_di","minus_di","pececillos","tendencia","tiburones","roja","bbwp","fe27_hma5","tsa_trend","tsa_speed"}
            self.assertTrue(required <= set(decision["context"]))
            self.assertLessEqual(decision["data_received_at"],decision["decision_at"])

    def test_ohlc_recovered_during_outage_never_creates_prospective_fills(self):
        with store.Book(self.path) as b:
            self.signal(b)
            b.quote(quotes(self.at+300),now=self.at+400)
            next_open = 3003*H
            m = np.asarray([[next_open+j*M,100.,200.,1.,100.,1.] for j in range(4)])
            h = np.asarray([[next_open,100.,200.,1.,100.,4.]])
            pages = [receipt("1h",h,next_open+H+1000),receipt("15m",m,next_open+H+1000)]
            before = {name:a["summary"]["censored_open"]["qty"] for name,a in b.accounts().items()}
            b.ingest(pages,now=next_open+H+1200)
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_FILL'").fetchone()[0],0)
            self.assertEqual(before,{name:a["summary"]["censored_open"]["qty"] for name,a in b.accounts().items()})

    def test_failure_after_one_entry_rolls_back_all_profiles_and_receipt(self):
        with store.Book(self.path) as b:
            self.signal(b)
            before = b.accounts()
            original = QuotePaper.enter
            calls = []
            def failing(account,plan,quote):
                calls.append(plan["id"])
                if len(calls) == 2:
                    raise RuntimeError("interrupted_after_first_account")
                return original(account,plan,quote)
            q = quotes(self.at+300)
            with patch.object(QuotePaper,"enter",failing):
                with self.assertRaises(RuntimeError):
                    b.quote(q,now=self.at+400)
            self.assertEqual(before,b.accounts())
            self.assertIsNone(b.db.execute("SELECT id FROM receipts WHERE id=?",(q.id,)).fetchone())
            b.quote(q,now=self.at+400)
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_ENTRY'").fetchone()[0],3)

    def test_real_process_restart_preserves_pending_entry_and_dedup(self):
        import os,subprocess,sys
        root = next(p for p in Path(__file__).resolve().parents if (p/".git").exists())
        with store.Book(self.path) as b:
            self.signal(b)
        q = quotes(self.at+300)
        module = __package__
        script = ("import sys; sys.path.insert(0,"+repr(str(root))+"); "
                  "from "+module+".store import Book; from "+module+".public import Receipt; "
                  "r=Receipt("+repr(q.url)+","+repr(q.sent)+","+repr(q.received)+","+repr(q.raw)+"); "
                  "b=Book("+repr(str(self.path))+"); print(b.quote(r,now="+str(self.at+400)+"),flush=True); __import__('os')._exit(0)")
        environment = {k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR","USERPROFILE","TEMP","TMP") if k in os.environ}
        first = subprocess.run([sys.executable,"-I","-c",script],env=environment,capture_output=True,text=True,check=True)
        second = subprocess.run([sys.executable,"-I","-c",script],env=environment,capture_output=True,text=True,check=True)
        self.assertIn("COMMITTED",first.stdout)
        self.assertIn("DUPLICATE_NOOP",second.stdout)
        with store.Book(self.path) as b:
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_ENTRY'").fetchone()[0],3)

    def test_second_writer_is_refused_without_changing_the_account(self):
        with store.Book(self.path) as b:
            before = b.accounts()
            with self.assertRaisesRegex(ValueError,"WRITER_ALREADY"):
                store.Book(self.path)
            self.assertEqual(before,b.accounts())

    def test_persisted_normalization_is_reverified_against_raw_after_restart(self):
        with store.Book(self.path) as b:
            row = json.loads(b.db.execute("SELECT payload FROM bars WHERE frame='1h' AND t=0").fetchone()[0])
            row[1] += .01
            b.db.execute("UPDATE bars SET payload=? WHERE frame='1h' AND t=0",(json.dumps(row),))
        with self.assertRaisesRegex(ValueError,"NORMALIZATION_DIFFERS"):
            store.Book(self.path)
