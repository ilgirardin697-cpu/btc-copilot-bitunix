"""Custody, interruption recovery and storage limits; synthetic fixtures only."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import subprocess
import sys
import unittest
from unittest.mock import patch

from . import test_pilot as fx
from . import archive
from .store import Book
from .storage import StorageGuard


class QuoteCustody(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fx.Persistence.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fx.Persistence.tearDownClass()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/"paper.sqlite"
        shutil.copyfile(fx.Persistence.template,self.path)
        self.folder = self.path.parent/"archives"
        self.at = 3003*fx.H+1000
        self.quotes = [fx.quotes(self.at+300+i*5000) for i in range(3)]
        with Book(self.path) as b:
            pages = [fx.receipt("1h",fx.Persistence.h[-1:],self.at),
                     fx.receipt("15m",fx.Persistence.m[-4:],self.at)]
            with patch.object(fx.store,"profile_series",side_effect=fx.force_cross):
                b.ingest(pages,now=self.at+200)
            for q in self.quotes:
                b.quote(q,now=q.received+1)
            self.before = b.accounts()

    def tearDown(self):
        self.temp.cleanup()

    def archive(self):
        return archive.archive_old(self.path,self.folder,self.at+5*archive.DAY)

    def test_exact_quote_bytes_journal_and_accounts_survive_archival_and_restart(self):
        result = self.archive()
        self.assertEqual(result["archived"],2)  # Last quote is pinned.
        with Book(self.path) as b:
            self.assertEqual(self.before,b.accounts())
            for q in self.quotes:
                self.assertEqual(b.receipt(q.id),q)
            self.assertIsNone(b.db.execute("SELECT id FROM receipts WHERE id=?",(self.quotes[0].id,)).fetchone())
            self.assertEqual(b.quote(self.quotes[0],now=self.quotes[0].received+1),"DUPLICATE_NOOP")
            self.assertEqual(self.before,b.accounts())

    def test_failed_verification_never_removes_sqlite_originals(self):
        with patch.object(archive,"_records",side_effect=ValueError("verification_failed")):
            with self.assertRaisesRegex(ValueError,"verification_failed"):
                self.archive()
        with Book(self.path) as b:
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM archived_quotes").fetchone()[0],0)
            for q in self.quotes:
                self.assertIsNotNone(b.db.execute("SELECT raw FROM receipts WHERE id=?",(q.id,)).fetchone())

    def test_interruption_after_publishing_before_delete_resumes_idempotently(self):
        with patch.object(archive,"_retire",side_effect=RuntimeError("power_loss")):
            with self.assertRaisesRegex(RuntimeError,"power_loss"):
                self.archive()
        with Book(self.path) as b:
            self.assertEqual(self.before,b.accounts())
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM archived_quotes").fetchone()[0],2)
        self.archive()
        self.archive()
        with Book(self.path) as b:
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM quote_archives").fetchone()[0],1)
            self.assertEqual(self.before,b.accounts())
            self.assertEqual(b.receipt(self.quotes[0].id),self.quotes[0])

    def test_corrupt_archive_stops_startup_without_resetting_accounts(self):
        result = self.archive()
        path = self.folder/result["file"]
        raw = bytearray(path.read_bytes())
        raw[-1] ^= 1
        path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError,"QUOTE_ARCHIVE_HASH"):
            Book(self.path)

    def test_candles_and_entry_references_remain_reproducible(self):
        self.archive()
        with Book(self.path) as b:
            self.assertEqual(b.cursor("1h"),3002*fx.H)
            for row in b.db.execute("SELECT payload FROM events WHERE kind='SIM_ENTRY'"):
                event = json.loads(row[0])
                q = b.receipt(event["source_receipt_id"])
                self.assertEqual(q.id,event["quote_receipt_id"])
                self.assertGreaterEqual(q.sent,event["decision_at"])
                self.assertEqual(q.raw,self.quotes[0].raw)

    def test_capacity_pause_preserves_open_positions_and_exact_checkpoint(self):
        guard = StorageGuard(self.path.parent,reader=lambda _:dict(used=920000000,free=4000000000))
        with Book(self.path) as b:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(guard.check(b)["stopped"])
            self.assertEqual(self.before,b.accounts())
            self.assertEqual(b.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIM_CLOSED'").fetchone()[0],0)
        with Book(self.path) as b:
            self.assertEqual(self.before,b.accounts())
            self.assertTrue(StorageGuard(self.path.parent).check()["stopped"])

    def test_archive_operates_under_the_real_application_file_guard(self):
        root = next(p for p in Path(__file__).resolve().parents if (p/".git").exists())
        data = self.path.parent/"guarded"
        data.mkdir()
        copied = data/"paper.sqlite"
        shutil.copyfile(self.path,copied)
        manifest = data/"manifest.json"
        manifest.write_text('{"files":{}}',encoding="utf-8")
        code = ("import sys; sys.path.insert(0,"+repr(str(root))+"); "
            "from "+__package__+".archive import archive_old; "
            "from "+__package__+".safety import install; "
            "install("+repr(str(data))+","+repr(str(manifest))+"); "
            "r=archive_old("+repr(str(copied))+","+repr(str(data/"archives"))+","+str(self.at+5*archive.DAY)+"); "
            "assert r['archived']==2; "
            "\ntry:\n sys.audit('socket.connect',None,('127.0.0.1',443))"
            "\nexcept PermissionError:\n pass"
            "\nelse:\n raise AssertionError('NETWORK_GUARD_DISABLED')"
            "\nprint('GUARDED_ARCHIVE_OK')")
        env = {k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR","USERPROFILE","TEMP","TMP") if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"]="1"
        result = subprocess.run([sys.executable,"-I","-c",code],env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("GUARDED_ARCHIVE_OK",result.stdout)


class VolumeBudget(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.used = 0
        self.reader = lambda _:dict(used=self.used,free=4000000000)

    def tearDown(self):
        self.temp.cleanup()

    def test_70_and_85_alerts_are_durable_and_not_repeated_each_cycle(self):
        capture = io.StringIO()
        with contextlib.redirect_stdout(capture):
            guard = StorageGuard(self.folder,reader=self.reader)
            for used in (699000000,700000000,700000001,849000000,850000000):
                self.used = used
                self.assertFalse(guard.check()["stopped"])
            StorageGuard(self.folder,reader=self.reader).check()
        alerts = [json.loads(r)["threshold_percent"] for r in capture.getvalue().splitlines()]
        self.assertEqual(alerts,[70,85])

    def test_jump_across_both_alerts_emits_both(self):
        self.used = 900000000
        capture = io.StringIO()
        with contextlib.redirect_stdout(capture):
            StorageGuard(self.folder,reader=self.reader).check()
        self.assertEqual([json.loads(r)["threshold_percent"] for r in capture.getvalue().splitlines()],[70,85])

    def test_safe_pause_latches_across_restart_even_if_space_is_freed(self):
        self.used = 920000000
        with contextlib.redirect_stdout(io.StringIO()):
            guard = StorageGuard(self.folder,reader=self.reader)
            self.assertTrue(guard.check()["stopped"])
        self.used = 0
        restored = StorageGuard(self.folder,reader=self.reader)
        self.assertEqual(restored.check()["reason"],"STORAGE_STOP_LATCHED")
        self.assertTrue(restored.stop_file.exists())

    def test_physical_free_space_reserve_stops_before_nominal_quota(self):
        with contextlib.redirect_stdout(io.StringIO()):
            guard = StorageGuard(self.folder,reader=lambda _:dict(used=1000000,free=32000000))
            self.assertTrue(guard.check()["stopped"])

    def test_archiving_does_not_block_the_quote_loop(self):
        entered,release = threading.Event(),threading.Event()
        def slow(*args,**kwargs):
            entered.set()
            release.wait(5)
            return dict(archived=0)
        guard = StorageGuard(self.folder,reader=self.reader)
        with patch(".".join(__package__.split("."))+".storage.archive_old",side_effect=slow):
            guard.archive(self.folder/"db.sqlite",0)
            self.assertTrue(entered.wait(2))
            self.assertFalse(guard.check()["stopped"])
            self.assertTrue(guard.thread.is_alive())
            release.set()
            guard.close()
