"""Verified gzip custody of old public quote receipts; journals stay in SQLite."""
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from .public import Receipt,normalize_quote

DAY = 86400000
_cache = threading.local()


def schema(db):
    db.executescript("""
CREATE TABLE IF NOT EXISTS quote_archives (id TEXT PRIMARY KEY, filename TEXT NOT NULL, sha256 TEXT NOT NULL,
    count INTEGER NOT NULL, first_at INTEGER NOT NULL, last_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS archived_quotes (id TEXT PRIMARY KEY, archive TEXT NOT NULL) WITHOUT ROWID;
""")


def _file(folder, name):
    if Path(name).name != name or not name.endswith(".jsonl.gz"):
        raise ValueError("UNSAFE_ARCHIVE_PATH")
    original = Path(folder)/name
    path = original.resolve()
    if not path.is_relative_to(Path(folder).resolve()) or original.is_symlink():
        raise ValueError("UNSAFE_ARCHIVE_PATH")
    return path


def _line(row):
    rid,metadata,raw = row
    return (json.dumps([rid,metadata,base64.b64encode(raw).decode()],separators=(",",":"))+"\n").encode()


def _records(path, expected_sha=None):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            digest.update(chunk)
    if expected_sha and digest.hexdigest() != expected_sha:
        raise ValueError("QUOTE_ARCHIVE_HASH")
    with gzip.open(path,"rb") as f:
        for line in f:
            rid,metadata,encoded = json.loads(line)
            raw = base64.b64decode(encoded,validate=True)
            meta = json.loads(metadata)
            receipt = Receipt(meta["url"],meta["sent_at_ms"],meta["received_at_ms"],raw,meta["status"])
            if receipt.id != rid or receipt.sha != meta["sha256"]:
                raise ValueError("QUOTE_ARCHIVE_RECEIPT_CORRUPT")
            normalize_quote(receipt)
            yield rid,metadata,raw


def verify(db, folder):
    for aid,name,digest,count,_,_ in db.execute("SELECT * FROM quote_archives ORDER BY first_at,id"):
        expected = {r[0] for r in db.execute("SELECT id FROM archived_quotes WHERE archive=?",(aid,))}
        seen = set()
        for rid,_,_ in _records(_file(folder,name),digest):
            if rid in seen:
                raise ValueError("QUOTE_ARCHIVE_DUPLICATE")
            seen.add(rid)
        if seen != expected or len(seen) != count:
            raise ValueError("QUOTE_ARCHIVE_INDEX_CORRUPT")
    orphan = db.execute("SELECT 1 FROM archived_quotes q LEFT JOIN quote_archives a ON q.archive=a.id WHERE a.id IS NULL LIMIT 1").fetchone()
    if orphan:
        raise ValueError("QUOTE_ARCHIVE_MISSING")


def get(db, folder, rid):
    source = db.execute("SELECT a.filename,a.sha256 FROM archived_quotes q JOIN quote_archives a ON a.id=q.archive WHERE q.id=?",(rid,)).fetchone()
    if not source:
        return None
    # Cache only one immutable archive per thread; hot trading does not read archives.
    key = (str(Path(folder).resolve()),source[0],source[1])
    if getattr(_cache,"key",None) != key:
        _cache.rows = {r[0]:r[1:] for r in _records(_file(folder,source[0]),source[1])}
        _cache.key = key
    if rid not in _cache.rows:
        raise ValueError("QUOTE_ARCHIVE_INDEX_CORRUPT")
    return _cache.rows[rid]


def _retire(db, rows, stopped):
    # Short commits leave the quote writer time between maintenance batches.
    for offset in range(0,len(rows),200):
        if stopped and stopped.is_set():
            return
        db.execute("BEGIN IMMEDIATE")
        try:
            for rid,metadata,raw in rows[offset:offset+200]:
                old = db.execute("SELECT metadata,raw FROM receipts WHERE id=?",(rid,)).fetchone()
                if old is not None and old != (metadata,raw):
                    raise ValueError("ARCHIVE_DIFFERS_FROM_SQLITE")
                db.execute("DELETE FROM receipts WHERE id=?",(rid,))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        if stopped:
            stopped.wait(.02)


def archive_old(database, folder, now, max_bytes=64000000, stopped=None):
    folder = Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(database,timeout=2,isolation_level=None)
    try:
        if db.execute("PRAGMA application_id").fetchone()[0] != 0x49474f44:
            raise ValueError("FOREIGN_DATABASE_REFUSED")
        schema(db)
        verify(db,folder)
        # Complete retirement after a process died after publishing its verified index.
        for _,name,digest,_,_,_ in db.execute("SELECT * FROM quote_archives ORDER BY first_at,id").fetchall():
            pending_ids = {r[0] for r in db.execute("""SELECT r.id FROM receipts r
                JOIN archived_quotes q ON q.id=r.id JOIN quote_archives a ON q.archive=a.id
                WHERE a.filename=?""",(name,))}
            if pending_ids:
                rows = [r for r in _records(_file(folder,name),digest) if r[0] in pending_ids]
                _retire(db,rows,stopped)
        cutoff = (now-2*DAY)//DAY*DAY
        last = db.execute("SELECT payload FROM meta WHERE id=1").fetchone()
        pinned = json.loads(last[0]).get("last_quote_id") if last else None
        candidates = []
        first_day = None
        # Only old BBO responses; candles, time receipts and every event remain live.
        for rid,metadata,raw in db.execute("SELECT id,metadata,raw FROM receipts WHERE metadata LIKE '%/api/v3/ticker/bookTicker%' ORDER BY json_extract(metadata,'$.received_at_ms')"):
            meta = json.loads(metadata)
            at = meta["received_at_ms"]
            if at >= cutoff or rid == pinned:
                continue
            day = at//DAY
            if first_day is None:
                first_day = day
            if day != first_day:
                break
            candidates.append((rid,metadata,raw))
        if not candidates or stopped and stopped.is_set():
            return dict(archived=0)
        # An interrupted unindexed final file is safely reused on the next attempt.
        plain = hashlib.sha256()
        for row in candidates:
            plain.update(_line(row))
        aid = plain.hexdigest()
        name = f"quotes-{first_day}-{aid[:16]}.jsonl.gz"
        target = _file(folder,name)
        pending = folder/(".pending-"+uuid.uuid4().hex+".tmp")
        try:
            if not target.exists():
                with pending.open("xb") as file:
                    with gzip.GzipFile(filename="",mode="wb",fileobj=file,mtime=0) as zipped:
                        for row in candidates:
                            if stopped and stopped.is_set():
                                return dict(archived=0)
                            zipped.write(_line(row))
                            if file.tell() > max_bytes:
                                raise OSError("ARCHIVE_SPACE_BUDGET")
                    file.flush()
                    os.fsync(file.fileno())
                if pending.stat().st_size > max_bytes:
                    raise OSError("ARCHIVE_SPACE_BUDGET")
                os.replace(pending,target)
                if os.name == "posix":
                    fd = os.open(folder,os.O_RDONLY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            restored = list(_records(target,digest))
            if restored != candidates:
                raise ValueError("ARCHIVE_DIFFERS_FROM_SQLITE")
            # The verified, fsynced file and complete lookup index precede every DELETE.
            times = [json.loads(row[1])["received_at_ms"] for row in restored]
            db.execute("BEGIN IMMEDIATE")
            try:
                old = db.execute("SELECT filename,sha256,count FROM quote_archives WHERE id=?",(aid,)).fetchone()
                if old and old != (name,digest,len(restored)):
                    raise ValueError("QUOTE_ARCHIVE_CONFLICT")
                db.execute("INSERT OR IGNORE INTO quote_archives VALUES (?,?,?,?,?,?)",
                           (aid,name,digest,len(restored),min(times),max(times)))
                db.executemany("INSERT OR IGNORE INTO archived_quotes VALUES (?,?)",((row[0],aid) for row in restored))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
            _retire(db,restored,stopped)
            return dict(archived=len(restored),file=name,sha256=digest,bytes=target.stat().st_size)
        finally:
            if pending.exists():
                pending.unlink()  # No SQLite original was removed on an incomplete copy.
    finally:
        db.close()
