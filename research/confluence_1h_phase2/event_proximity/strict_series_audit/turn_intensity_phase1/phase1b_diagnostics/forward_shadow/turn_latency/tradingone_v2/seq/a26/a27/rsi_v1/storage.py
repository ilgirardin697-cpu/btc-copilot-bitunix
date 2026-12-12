"""One-GB volume budget, durable alerts and a latched preservation pause."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import threading
import time

from .archive import archive_old

CAPACITY = 1000000000
RESERVE = 64*1024*1024


def atomic_json(path, value):
    temp = path.with_suffix(".pending")
    with temp.open("w",encoding="utf-8",newline="\n") as f:
        json.dump(value,f,sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp,path)


def usage(folder):
    folder = Path(folder).resolve()
    used = 0
    for p in folder.rglob("*"):
        if p.is_symlink() or not p.resolve().is_relative_to(folder):
            raise ValueError("FOREIGN_STORAGE_PATH")
        if p.is_file():
            s = p.stat()
            used += max(s.st_size,getattr(s,"st_blocks",0)*512)
    return dict(used=used,free=shutil.disk_usage(folder).free)


class StorageGuard:
    def __init__(self, folder, capacity=CAPACITY, reader=usage):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True,exist_ok=True)
        self.capacity,self.reader = capacity,reader
        self.state = self.folder/"storage-state.json"
        self.stop_file = self.folder/"STORAGE_STOP.json"
        self.cancel = threading.Event()
        self.thread = None
        self.last_archive = -3600.
        self.archive_error = None

    def check(self, book=None):
        if self.stop_file.exists():
            return dict(stopped=True,reason="STORAGE_STOP_LATCHED")
        reading = self.reader(self.folder)
        ratio = reading["used"]/self.capacity
        old = json.loads(self.state.read_text()) if self.state.exists() else {}
        level = 85 if ratio >= .85 else 70 if ratio >= .70 else 0
        for threshold in (70,85):
            if old.get("level",0) < threshold <= level:
                notice = dict(status="STORAGE_ALERT",threshold_percent=threshold,**reading,capacity=self.capacity)
                print(json.dumps(notice),flush=True)
                if book:
                    book.health("STORAGE_"+str(threshold)+"_PERCENT")
        if level != old.get("level",0):
            atomic_json(self.state,dict(level=level))
        if ratio >= .92 or reading["free"] < RESERVE or self.capacity-reading["used"] < RESERVE:
            self.cancel.set()
            marker = dict(status="STORAGE_SAFE_PAUSE",reason="CAPACITY_RESERVE",**reading,
                capacity=self.capacity,stop_percent=92,real_execution=False,
                positions="PRESERVED_NO_SYNTHETIC_LIQUIDATION",
                accounts=book.accounts() if book else None)
            atomic_json(self.stop_file,marker)
            if book:
                book.health("STORAGE_SAFE_PAUSE")
            print(json.dumps(marker),flush=True)
            return dict(stopped=True,reason="CAPACITY_RESERVE")
        if self.archive_error:
            # Custody failures stop operation instead of deleting evidence or guessing.
            self.cancel.set()
            atomic_json(self.stop_file,dict(status="ARCHIVE_ERROR_PAUSE",error=self.archive_error,
                real_execution=False,positions="PRESERVED_NO_SYNTHETIC_LIQUIDATION"))
            return dict(stopped=True,reason="ARCHIVE_ERROR")
        return dict(stopped=False,**reading)

    def archive(self, database, now):
        if self.thread and self.thread.is_alive() or time.monotonic()-self.last_archive < 3600:
            return
        self.last_archive = time.monotonic()
        reading = self.reader(self.folder)
        budget = min(self.capacity-reading["used"]-RESERVE,reading["free"]-RESERVE)
        if budget <= 0:
            return
        def work():
            try:
                result = archive_old(database,self.folder/"archives",now,max_bytes=budget,stopped=self.cancel)
                if result["archived"]:
                    print(json.dumps(dict(status="QUOTE_ARCHIVE_VERIFIED",**result)),flush=True)
            except Exception as error:
                if isinstance(error,sqlite3.OperationalError) and any(x in str(error).lower() for x in ("locked","busy")):
                    self.last_archive = time.monotonic()-3540
                    print(json.dumps(dict(status="QUOTE_ARCHIVE_DEFERRED",reason="WRITER_BUSY")),flush=True)
                else:
                    self.archive_error = type(error).__name__+":"+str(error)
        self.thread = threading.Thread(target=work,name="verified-quote-archive",daemon=True)
        self.thread.start()

    def close(self):
        self.cancel.set()
        if self.thread:
            self.thread.join(timeout=10)
