"""Public BTCUSDT Spot klines only: no keys, authenticated endpoints or orders."""
import argparse
import gzip
import hashlib
import io
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://data-api.binance.vision"
H, M = 3600000, 900000
DOCS = "https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints"


def utc(text):
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()*1000)


START = utc("2026-11-27T00:00:00Z")
CUTOFF = utc("2026-12-11T00:00:00Z")
WARMUP = {"1h": utc("2026-07-01T00:00:00Z"),
          "15m": utc("2026-11-20T00:00:00Z")}


def request(path, params=None):
    if path not in ("/api/v3/time", "/api/v3/klines"):
        raise ValueError("PUBLIC_MARKET_ENDPOINTS_ONLY")
    url = BASE+path+("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"User-Agent": "IGOD-research-paper-only/0"})
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read()
        receipt = dict(url=url, status=response.status,
                       received_at_ms=time.time_ns()//1000000,
                       headers={k: v for k, v in response.headers.items()
                                if k.lower() in ("date", "content-type", "x-mbx-used-weight-1m")},
                       sha256=hashlib.sha256(raw).hexdigest())
    return json.loads(raw), raw, receipt


def download_frame(interval, start, end, folder, receipts):
    step = {"1h": H, "15m": M}[interval]
    rows = []
    cursor = start
    page = 0
    while cursor < end:
        payload, raw, receipt = request("/api/v3/klines", dict(
            symbol="BTCUSDT", interval=interval, startTime=cursor,
            endTime=end-1, limit=1000))
        file = f"raw/{interval}-{page:03}.json"
        (folder/file).write_bytes(raw)
        receipts.append(dict(receipt, file=file))
        if not isinstance(payload, list) or not payload:
            raise ValueError("EMPTY_OR_NON_LIST_KLINES")
        for record in payload:
            if len(record) != 12 or type(record[0]) is not int:
                raise ValueError("KLINE_SCHEMA")
            t = record[0]
            if t != cursor or record[6] != t+step-1 or t+step > end:
                raise ValueError("GAP_OPEN_CANDLE_OR_UNEXPECTED_TIME_UNIT")
            row = [t] + [float(x) for x in record[1:6]]
            rows.append(row)
            cursor += step
        page += 1
        if page > 100:
            raise ValueError("BOUNDED_PUBLIC_DOWNLOAD")
        time.sleep(.15)
    return rows


def write_csv(path, rows):
    content = "open_time_ms,open,high,low,close,volume\n"
    content += "".join(str(int(r[0]))+","+",".join(format(v, ".17g") for v in r[1:])+"\n"
                       for r in rows)
    path.write_bytes(gzip.compress(content.encode(), mtime=0))


def acquire(folder, start=START, cutoff=CUTOFF, warmup=None):
    warmup = WARMUP if warmup is None else warmup
    if folder.exists():
        raise ValueError("NEVER_OVERWRITE_ACQUISITION")
    if type(start) is not int or type(cutoff) is not int or start % M or cutoff % M or start >= cutoff:
        raise ValueError("INVALID_ACQUISITION_WINDOW")
    clock, raw, receipt = request("/api/v3/time")
    if clock["serverTime"] < cutoff or abs(clock["serverTime"]-receipt["received_at_ms"]) > 60000:
        raise ValueError("FUTURE_CUTOFF_OR_CLOCK_SKEW")
    folder.mkdir(parents=True)
    (folder/"raw").mkdir()
    (folder/"raw/time.json").write_bytes(raw)
    receipts = [dict(receipt, file="raw/time.json")]
    hashes, counts = {}, {}
    for interval, step in (("1h", H), ("15m", M)):
        rows = download_frame(interval, warmup[interval], cutoff//step*step, folder, receipts)
        path = folder/(interval+".csv.gz")
        write_csv(path, rows)
        hashes[interval] = hashlib.sha256(path.read_bytes()).hexdigest()
        counts[interval] = len(rows)
    manifest = dict(schema=1, venue="BINANCE_SPOT", symbol="BTCUSDT", start=start,
                    cutoff=cutoff, warmup=warmup, sha256=hashes, rows=counts,
                    receipts=receipts, provider=BASE, documentation=DOCS,
                    timestamp_unit="milliseconds; REST default, not archive microseconds",
                    provenance="HTTPS public provider responses retained and SHA256 sealed",
                    trade_authority="NONE", real_execution=False)
    (folder/"manifest.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(acquire(args.out), sort_keys=True))
