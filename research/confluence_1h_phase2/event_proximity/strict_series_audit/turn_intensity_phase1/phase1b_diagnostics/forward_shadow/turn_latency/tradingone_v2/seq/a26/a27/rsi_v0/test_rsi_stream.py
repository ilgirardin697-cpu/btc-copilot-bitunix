"""Meaningful integration, durability and isolation contracts; synthetic data only."""
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    import numpy as np
except ImportError as error:
    raise unittest.SkipTest("Numerical research CI requires NumPy") from error

from . import rsi_paper, rsi_stream, rsi_acquire
from ....engine import Ledger
from ....maths import Frame, H, M
from ....paper import Paper
from .test_rsi_paper import fixture


def write_input(folder, h, m, start, end):
    folder.mkdir()
    hashes = {}
    for name, a in (("1h", h[h[:, 0]+H <= end]), ("15m", m[m[:, 0]+M <= end])):
        rsi_acquire.write_csv(folder/(name+".csv.gz"), a)
        hashes[name] = hashlib.sha256((folder/(name+".csv.gz")).read_bytes()).hexdigest()
    raw = b"synthetic test receipt; not market evidence"
    (folder/"receipt.txt").write_bytes(raw)
    manifest = dict(venue="BINANCE_SPOT", symbol="BTCUSDT", start=start, cutoff=end,
                    warmup={"1h": int(h[0, 0]), "15m": int(m[0, 0])}, sha256=hashes,
                    receipts=[dict(file="receipt.txt", sha256=hashlib.sha256(raw).hexdigest(),
                                   received_at_ms=end,
                                   url="https://data-api.binance.vision/api/v3/klines?synthetic_test")])
    (folder/"manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


class Integration(unittest.TestCase):
    def test_cross_reaches_existing_broker_and_next_bar_stop(self):
        h, m = fixture()
        frames = {"1h": Frame(h, "1h", 100*H), "15m": Frame(m, "15m", 100*H)}
        # Controlled cross only tests the wiring; audited real formulas tested separately.
        signals = np.zeros(100, dtype=int)
        signals[80] = 1
        frames["15m"].records[323]["known_low"] = dict(price=90., known_at=81*H)
        m[324] = [81*H, 100, 102, 80, 100, 1]
        frames["15m"].a = m
        values = np.ones(100)*50
        thresholds = np.tile([25, 50, 75], (100, 1))
        with patch.object(rsi_paper, "profile_series", return_value=(values, thresholds, signals)):
            ledger, broker = rsi_paper.replay_profile(frames, 80*H, 82*H, 79, 27, "ALMA")
        self.assertIs(type(broker), Paper)
        entries = [r for r in ledger.rows if r["kind"] == "SIM_ENTRY"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["available_at"], 81*H)
        self.assertEqual(len(broker.trades), 1)
        trade = broker.trades[0]
        self.assertTrue(trade["ambiguous"])
        self.assertEqual(trade["exit_reason"], "INITIAL_STOP")
        self.assertLess(trade["net"], 0)
        self.assertAlmostEqual(trade["net"], trade["gross"]-trade["entry_fee"]-trade["exit_fees"])
        self.assertEqual(Ledger.verify(ledger.rows), ledger.tip)

    def test_incremental_replay_is_identical_including_pending(self):
        h, m = fixture()
        frames = {"1h": Frame(h, "1h", 100*H), "15m": Frame(m, "15m", 100*H)}
        for _, length, method in rsi_paper.PROFILES:
            full, b = rsi_paper.replay_profile(frames, 80*H, 100*H, 79, length, method)
            first, a = rsi_paper.replay_profile(frames, 80*H, 90*H, 79, length, method)
            journal, restored = rsi_stream.restore_account(rsi_stream.export_account(first, a))
            final, resumed = rsi_paper.replay_profile(frames, 80*H, 100*H, 79, length, method,
                                                     ledger=journal, broker=restored)
            self.assertEqual(full.rows, final.rows)
            self.assertEqual(b.summary(), resumed.summary())
            before = len(final.rows)
            rsi_paper.replay_profile(frames, 80*H, 100*H, 79, length, method,
                                     ledger=final, broker=resumed)
            self.assertEqual(before, len(final.rows))

    def test_public_transport_rejects_order_and_account_routes(self):
        for path in ("/api/v3/order", "/api/v3/account", "/fapi/v1/order", "https://evil.invalid"):
            with self.assertRaisesRegex(ValueError, "PUBLIC_MARKET"):
                rsi_acquire.request(path)

    def test_public_transport_is_unsigned_get_with_exact_receipt_hash(self):
        from unittest.mock import MagicMock
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.read.return_value = b'{"serverTime":123}'
        response.headers = {"Content-Type": "application/json"}
        with patch.object(rsi_acquire.urllib.request, "urlopen", return_value=response) as send:
            payload, raw, receipt = rsi_acquire.request("/api/v3/time")
        request = send.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, "https://data-api.binance.vision/api/v3/time")
        self.assertFalse(request.has_header("Authorization"))
        self.assertFalse(request.has_header("X-mbx-apikey"))
        self.assertEqual(receipt["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(payload["serverTime"], 123)

    def test_download_rejects_incorrect_candle_close(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder/"raw").mkdir()
            invalid = [[0, "100", "101", "99", "100", "1", M, "0", 1, "0", "0", "0"]]
            with patch.object(rsi_acquire, "request", return_value=(invalid, b"[]", {})):
                with self.assertRaisesRegex(ValueError, "GAP_OPEN_CANDLE"):
                    rsi_acquire.download_frame("15m", 0, M, folder, [])

    def test_download_pages_do_not_skip_or_duplicate_boundary(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder/"raw").mkdir()
            pages = [([[t, "100", "101", "99", "100", "1", t+M-1, "0", 1, "0", "0", "0"]],
                      b"[]", {}) for t in (0, M)]
            with patch.object(rsi_acquire, "request", side_effect=pages) as send, patch.object(rsi_acquire.time, "sleep"):
                rows = rsi_acquire.download_frame("15m", 0, 2*M, folder, [])
            self.assertEqual([r[0] for r in rows], [0, M])
            self.assertEqual([call.args[1]["startTime"] for call in send.call_args_list], [0, M])

    def test_serialization_no_pickle_or_live_imports(self):
        import ast
        for module in (rsi_paper, rsi_stream, rsi_acquire):
            source = Path(module.__file__).read_text("utf-8")
            tree = ast.parse(source)
            imports = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
            imports += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
            self.assertFalse(any(any(x in name for x in
                ("live_auto", "guardian_", "bitunix", "ccxt", "pickle", "dotenv", "subprocess"))
                                for name in imports), imports)
            self.assertNotIn("os.environ", source)
        self.assertIs(rsi_paper.Paper, Paper)


class Durability(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        x = np.arange(3020*4)
        c = 100+3*np.sin(x/11)+.0001*x
        m = np.column_stack((x*M, c, c+.2, c-.2, c, np.ones(len(x))))
        h = np.asarray([[a[0, 0], a[0, 1], a[:, 2].max(), a[:, 3].min(),
                         a[-1, 4], a[:, 5].sum()] for a in m.reshape(-1, 4, 6)])
        cls.start, cls.mid, cls.end = 3005*H, 3012*H, 3020*H
        m = m[m[:, 0] >= (3005*4-280)*M]
        cls.first = write_input(cls.root/"first", h, m, cls.start, cls.mid)
        cls.full = write_input(cls.root/"full", h, m, cls.start, cls.end)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.test_temp = tempfile.TemporaryDirectory()
        self.db = Path(self.test_temp.name)/"paper.sqlite"

    def tearDown(self):
        self.test_temp.cleanup()

    def test_restart_duplicate_and_replay_parity(self):
        with rsi_stream.StreamStore(self.db) as store:
            store.ingest(self.first, received_at_ms=self.mid)
        with rsi_stream.StreamStore(self.db) as store:
            result = store.ingest(self.full, received_at_ms=self.end)
            self.assertEqual(result["batches"], 2)
            self.assertEqual(result["mode"], "HISTORICAL_CATCHUP")
            state = store.state()
            duplicate = store.ingest(self.full, received_at_ms=self.end)
            self.assertEqual(duplicate["status"], "DUPLICATE_NOOP")
            self.assertEqual(state, store.state())
        frames, start, end, anchor, _, _ = rsi_paper.load_inputs(self.full)
        for name, length, method in rsi_paper.PROFILES:
            ledger, broker = rsi_paper.replay_profile(frames, start, end, anchor, length, method)
            self.assertEqual(state["accounts"][name], rsi_stream.export_account(ledger, broker))

    def test_failure_during_update_rolls_back_all_profiles(self):
        with rsi_stream.StreamStore(self.db) as store:
            store.ingest(self.first, received_at_ms=self.mid)
            before = store.state()
            with patch.object(rsi_stream, "replay_profile", side_effect=RuntimeError("power_loss")):
                with self.assertRaisesRegex(RuntimeError, "power_loss"):
                    store.ingest(self.full, received_at_ms=self.end)
            self.assertEqual(before, store.state())
            self.assertEqual(store.ingest(self.full, received_at_ms=self.end)["batches"], 2)

    def test_corruption_stops_without_resetting_account(self):
        with rsi_stream.StreamStore(self.db) as store:
            store.ingest(self.first, received_at_ms=self.mid)
            store.db.execute("UPDATE checkpoint SET payload='{}'")
            with self.assertRaisesRegex(ValueError, "CORRUPT"):
                store.state()

    def test_history_revision_rejected(self):
        with rsi_stream.StreamStore(self.db) as store:
            store.ingest(self.first, received_at_ms=self.mid)
            frames, _, _, _, _, _ = rsi_paper.load_inputs(self.full)
            h, m = frames["1h"].a.copy(), frames["15m"].a.copy()
            h[0, 1:5] += .01  # Warmup outside M15 overlap: still must never revise.
            dest = write_input(Path(self.test_temp.name)/"revision", h, m, self.start, self.end)
            with self.assertRaisesRegex(ValueError, "HISTORY_REVISION"):
                store.ingest(dest, received_at_ms=self.end)

    def test_stale_data_requires_explicit_catchup(self):
        with rsi_stream.StreamStore(self.db) as store:
            with self.assertRaisesRegex(ValueError, "STALE"):
                store.ingest(self.first, received_at_ms=self.mid+3*M)
            result = store.ingest(self.first, received_at_ms=self.mid+3*M, historical_catchup=True)
            self.assertEqual(result["mode"], "HISTORICAL_CATCHUP")

    def test_open_candle_or_future_receipt_rejected(self):
        with rsi_stream.StreamStore(self.db) as store:
            with self.assertRaisesRegex(ValueError, "FUTURE"):
                store.ingest(self.first, received_at_ms=self.mid-1)
            self.assertIsNone(store.state())

    def test_code_change_requires_explicit_migration(self):
        with rsi_stream.StreamStore(self.db) as store:
            store.ingest(self.first, received_at_ms=self.mid)
            with patch.object(rsi_stream, "implementation_hash", return_value="changed"):
                with self.assertRaisesRegex(ValueError, "CODE_CHANGED"):
                    store.state()

    def test_receipt_tampering_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            import shutil
            dest = Path(temp)/"input"
            shutil.copytree(self.first, dest)
            (dest/"receipt.txt").write_bytes(b"tampered")
            with rsi_stream.StreamStore(self.db) as store:
                with self.assertRaisesRegex(ValueError, "RECEIPT_HASH"):
                    store.ingest(dest, received_at_ms=self.mid)


if __name__ == "__main__":
    unittest.main()
