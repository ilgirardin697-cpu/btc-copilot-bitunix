"""Explicit 24/7 worker. Importing does not arm accounts or contact the network."""
import argparse
import json
from pathlib import Path
import time

from .public import Client,H,M,SourceError
from .store import Book
from .reports import write_reports
from .storage import StorageGuard

QUOTE_POLL_SECONDS = 5
CLOCK_POLL_SECONDS = 60


def resource_snapshot(book):
    database = Path(book.db.execute("PRAGMA database_list").fetchone()[2])
    sizes = {suffix or "main":Path(str(database)+suffix).stat().st_size
             if Path(str(database)+suffix).exists() else 0 for suffix in ("","-wal","-shm",".lease")}
    try:
        import resource
        peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024
    except ImportError:
        peak_rss = None
    return dict(sqlite_bytes=sizes,sqlite_total_bytes=sum(sizes.values()),
        archived_quote_files=sum(p.stat().st_size for p in (database.parent/"archives").glob("*.jsonl.gz")),
        process_cpu_seconds=time.process_time(),peak_rss_bytes_linux=peak_rss,
        events=book.db.execute("SELECT COUNT(*) FROM events").fetchone()[0],
        receipts=book.db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0])


def bootstrap(book, client):
    stamp,clock_receipt = client.server_time()
    cutoff = stamp//M*M
    hour = cutoff//H*H
    h,hr = client.bars("1h",hour-3002*H,cutoff)
    m,mr = client.bars("15m",cutoff-672*M,cutoff)
    book.bootstrap(hr+mr)
    book.record_clock(clock_receipt)
    client._paper_clock_seen = client.clock()
    client._paper_source_interrupted = False


def cycle(book, client, refresh=True):
    if book.runtime is None:
        bootstrap(book,client)
    elif refresh:
        try:
            stamp,receipt = client.server_time()
            book.record_clock(receipt)
            previous = getattr(client,"_paper_clock_seen",None)
            recovery = (previous is None or getattr(client,"_paper_source_interrupted",False)
                        or receipt.sent-previous > 2*CLOCK_POLL_SECONDS*1000)
            cutoff = stamp//M*M
            if cutoff > book.cursor("15m")+M:
                receipts = []
                for frame in ("1h","15m"):
                    # Exactly one overlapping CLOSED candle checks provider revisions.
                    _,pages = client.bars(frame,book.cursor(frame),cutoff)
                    receipts += pages
                book.ingest(receipts,recovery=recovery)
            client._paper_clock_seen = receipt.received
            client._paper_source_interrupted = False
        except (SourceError,OSError):
            client._paper_source_interrupted = True
            book.health("CANDLE_SOURCE_UNAVAILABLE")
            if not book.active():
                raise
    if book.active():
        # This GET is issued after the decision transaction has committed.
        book.quote(client.quote())
    return book.accounts()


def run(data, cycles=0):
    from .safety import install
    install(data)
    client = Client()
    data.mkdir(parents=True,exist_ok=True)
    guard = StorageGuard(data)
    if guard.check()["stopped"]:
        _preservation_pause(guard,cycles)
        return
    last_refresh = last_report = 0.
    previous_metrics = None
    with Book(data/"igod-paper-v1.sqlite") as book:
        count = 0
        while cycles == 0 or count < cycles:
            started = time.monotonic()
            if guard.check(book)["stopped"]:
                guard.close()
                break
            guard.archive(data/"igod-paper-v1.sqlite",client.clock())
            refresh = started-last_refresh >= CLOCK_POLL_SECONDS
            try:
                cycle(book,client,refresh)
                if refresh:
                    last_refresh = started
                if started-last_report >= 3600:
                    reports = write_reports(book,data/"reports",client.clock())
                    latest = reports[-1]
                    print(json.dumps(dict(status="DAILY_PAPER_SUMMARY",day_utc=latest["day_utc"],
                        coverage=latest["coverage"],profiles={name:dict(
                            equity=r["ending_marked_equity"],daily_net=r["marked_net_change"],
                            net_closed=r["net_closed_trades"],fees=r["fees"],
                            drawdown=r["cumulative_marked_drawdown"],open=len(r["open_positions"]),
                            closed=len(r["closed"]),decisions=r["decisions"],
                            rejections=r["rejection_reasons"]) for name,r in latest["profiles"].items()})),flush=True)
                    last_report = started
                    metrics = resource_snapshot(book)
                    if previous_metrics:
                        elapsed = started-previous_metrics["at"]
                        metrics["mean_process_vcpu"] = (metrics["process_cpu_seconds"]-previous_metrics["cpu"])/elapsed
                        metrics["sqlite_growth_bytes_per_day"] = (metrics["sqlite_total_bytes"]-previous_metrics["bytes"])*86400/elapsed
                    previous_metrics = dict(at=started,cpu=metrics["process_cpu_seconds"],bytes=metrics["sqlite_total_bytes"])
                    print(json.dumps(dict(status="PAPER_RESOURCE_METRICS",**metrics)),flush=True)
                print(json.dumps(dict(status="PAPER_RUNNING",trade_authority="NONE",
                    real_execution=False,armed=book.runtime is not None,received_at=client.clock())),flush=True)
            except (SourceError,OSError) as exc:
                # Preserve accounts. Never create historical fills during reconnect.
                book.health(type(exc).__name__)
                print(json.dumps(dict(status="DATA_UNAVAILABLE_NO_NEW_FILL",
                                      error_code=type(exc).__name__,real_execution=False)),flush=True)
            count += 1
            if cycles == 0 or count < cycles:
                time.sleep(max(.1,QUOTE_POLL_SECONDS-(time.monotonic()-started)))
    guard.close()
    if guard.stop_file.exists():
        _preservation_pause(guard,cycles)


def _preservation_pause(guard, cycles):
    # Keep the container alive without HTTP or DB writes. A restart alone cannot
    # erase a preservation stop; operator review/acknowledgement is required.
    print(json.dumps(dict(status="STORAGE_STOP_LATCHED",real_execution=False,
        action="REVIEW_STORAGE_AND_CHECKPOINT_BEFORE_MANUAL_RESUME")),flush=True)
    if cycles == 0:
        while True:
            time.sleep(60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=Path("/data"))
    parser.add_argument("--cycles",type=int,default=0)
    args = parser.parse_args()
    if args.cycles < 0:
        parser.error("cycles >= 0")
    run(args.data,args.cycles)
