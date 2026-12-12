"""Finite synthetic benchmark in a disposable DB. Never a prospective market run."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time
import tracemalloc
from unittest.mock import patch
from . import test_pilot as fixture
from .store import Book
from .service import resource_snapshot
from ....maths import H,M


def windows_peak_working_set():
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_ = [("cb",wintypes.DWORD),("faults",wintypes.DWORD)]+[
            (name,ctypes.c_size_t) for name in ("peak_ws","ws","peak_pool","pool","peak_nonpool","nonpool","pagefile","peak_pagefile")]
    value = Counters()
    value.cb = ctypes.sizeof(value)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1),ctypes.byref(value),value.cb):
        raise ctypes.WinError()
    return value.peak_ws


def measure(count):
    h,m = fixture.arrays(3003)
    at = 3003*H+1000
    warmup = [fixture.receipt("1h",h[i:min(i+1000,3002)],3002*H+1000) for i in range(0,3002,1000)]
    warmup += [fixture.receipt("15m",m[3002*4-672:3002*4],3002*H+1000)]
    with tempfile.TemporaryDirectory(prefix="igod-bench-") as folder:
        with Book(Path(folder)/"benchmark.sqlite") as book:
            book.bootstrap(warmup,now=3002*H+2000)
            with patch(".".join(__package__.split("."))+".store.profile_series",side_effect=fixture.force_cross):
                book.ingest([fixture.receipt("1h",h[-1:],at),fixture.receipt("15m",m[-4:],at)],now=at+200)
            book.quote(fixture.quotes(at+300),now=at+400)
            book.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            initial = resource_snapshot(book)
            tracemalloc.start()
            started,cpu = time.perf_counter(),time.process_time()
            peak_files = initial["sqlite_total_bytes"]
            for i in range(count):
                stamp = at+5000*(i+1)
                book.quote(fixture.quotes(stamp),now=stamp+1)
                book.accounts()  # Same account summary path as the real cycle.
                if i%100==0:
                    peak_files = max(peak_files,resource_snapshot(book)["sqlite_total_bytes"])
            elapsed,cpu = time.perf_counter()-started,time.process_time()-cpu
            _,peak_allocated = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            before_checkpoint = resource_snapshot(book)
            book.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            final = resource_snapshot(book)
            delta = final["sqlite_total_bytes"]-initial["sqlite_total_bytes"]
            per_quote = delta/count
            return dict(mode="SYNTHETIC_OFFLINE_BENCHMARK_NOT_MARKET_RESULTS",python=sys.version.split()[0],
                platform=sys.platform,accounts=3,quote_observations=count,wall_seconds=elapsed,cpu_seconds=cpu,
                cpu_seconds_per_observation=cpu/count,mean_vcpu_at_5s=(cpu/count)/5,
                python_tracemalloc_peak_bytes=peak_allocated,initial=initial,final=final,
                native_peak_working_set_bytes_windows=windows_peak_working_set(),
                sqlite_growth_bytes=delta,sqlite_bytes_per_observation=per_quote,
                sqlite_bytes_per_day_at_continuous_exposure=per_quote*17280,
                one_GB_capacity_days_at_continuous_exposure=(1e9-initial["sqlite_total_bytes"])/(per_quote*17280),
                peak_sqlite_file_bytes=max(peak_files,before_checkpoint["sqlite_total_bytes"]),
                limitations=["Synthetic three-open-position quote path; not a Linux/Railway measurement",
                    "Does not include H1 recalculation, network wait or daily report CPU",
                    "tracemalloc measures Python allocations, not full process RSS",
                    "CPU figures include tracemalloc overhead; actual Railway CPU/RSS remain unmeasured",
                    "No private credentials, public HTTP, orders, signal optimization or live service"],
                real_execution=False,trade_authority="NONE")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quotes",type=int,default=2000)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    if not 100 <= args.quotes <= 10000:
        parser.error("quotes must be between 100 and 10000")
    result = measure(args.quotes)
    args.out.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8",newline="\n")
    print(json.dumps(result,indent=2))
