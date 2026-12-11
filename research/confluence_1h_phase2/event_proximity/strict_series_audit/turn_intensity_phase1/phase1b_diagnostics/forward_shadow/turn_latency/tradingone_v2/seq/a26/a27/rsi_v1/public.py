"""Unsigned public data only. Transport endpoints are not configurable."""
import hashlib
import json
import math
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

ORIGIN = "https://data-api.binance.vision"
H, M = 3600000, 900000
ROUTES = {"/api/v3/time", "/api/v3/klines", "/api/v3/ticker/bookTicker"}


class SourceError(ValueError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise SourceError("PUBLIC_REDIRECT_REFUSED")


@dataclass(frozen=True)
class Receipt:
    url: str
    sent: int
    received: int
    raw: bytes
    status: int = 200

    @property
    def sha(self):
        return hashlib.sha256(self.raw).hexdigest()

    @property
    def id(self):
        text = f"{self.url}\n{self.sent}\n{self.received}\n{self.sha}"
        return hashlib.sha256(text.encode()).hexdigest()

    def payload(self):
        if self.status != 200 or self.received < self.sent:
            raise SourceError("INVALID_HTTP_RECEIPT")
        if not self.url.startswith(ORIGIN+"/api/v3/"):
            raise SourceError("PUBLIC_ORIGIN_REQUIRED")
        return json.loads(self.raw)

    def metadata(self):
        return dict(id=self.id, url=self.url, sent_at_ms=self.sent,
                    received_at_ms=self.received, sha256=self.sha, status=self.status)


def url_for(path, params=None):
    if path not in ROUTES:
        raise SourceError("ORDER_ACCOUNT_AND_OTHER_ENDPOINTS_DISABLED")
    params = {} if params is None else dict(params)
    expected = {"symbol", "interval", "startTime", "endTime", "limit"} if path.endswith("klines") else {"symbol"} if path.endswith("bookTicker") else set()
    if set(params) != expected:
        raise SourceError("EXACT_PUBLIC_QUERY_REQUIRED")
    if params and params.get("symbol") != "BTCUSDT":
        raise SourceError("BTCUSDT_SPOT_ONLY")
    if path.endswith("klines"):
        if (params["interval"] not in ("1h", "15m") or
                any(type(params[k]) is not int for k in ("startTime","endTime","limit")) or
                not 1 <= params["limit"] <= 1000 or params["startTime"] > params["endTime"]):
            raise SourceError("KLINE_QUERY")
    return ORIGIN+path+("?" + urllib.parse.urlencode(params) if params else "")


class Client:
    def __init__(self, clock=None):
        self.clock = clock or (lambda: time.time_ns()//1000000)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def get(self, path, params=None):
        url = url_for(path, params)
        sent = self.clock()
        req = urllib.request.Request(url, headers={"User-Agent":"IGOD-public-paper/1"}, method="GET")
        with self.opener.open(req, timeout=10) as response:
            raw, status = response.read(), response.status
        receipt = Receipt(url, sent, self.clock(), raw, status)
        receipt.payload()
        return receipt

    def server_time(self):
        receipt = self.get("/api/v3/time")
        now = receipt.payload().get("serverTime")
        if type(now) is not int or abs(now-receipt.received) > 60000:
            raise SourceError("CLOCK_SKEW")
        return now, receipt

    def bars(self, frame, start, cutoff):
        step = H if frame == "1h" else M
        end = cutoff//step*step
        rows, receipts = [], []
        cursor = start
        while cursor < end:
            receipt = self.get("/api/v3/klines", dict(symbol="BTCUSDT", interval=frame,
                startTime=cursor, endTime=end-1, limit=1000))
            page = normalize_bars(receipt)
            if not page or page[0][0] != cursor:
                raise SourceError("KLINE_GAP_OR_EMPTY_PAGE")
            rows += page
            cursor = int(page[-1][0])+step
            receipts.append(receipt)
            if len(receipts) > 100:
                raise SourceError("BOUNDED_RECOVERY_EXCEEDED")
        return rows, receipts

    def quote(self):
        return self.get("/api/v3/ticker/bookTicker", {"symbol":"BTCUSDT"})


def normalize_bars(receipt):
    parsed = urllib.parse.urlsplit(receipt.url)
    params = {k:v[0] for k,v in urllib.parse.parse_qs(parsed.query).items()}
    if parsed.scheme != "https" or parsed.netloc != "data-api.binance.vision" or parsed.path != "/api/v3/klines":
        raise SourceError("KLINE_RECEIPT_ROUTE")
    frame = params.get("interval")
    if frame not in ("1h", "15m") or params.get("symbol") != "BTCUSDT":
        raise SourceError("KLINE_RECEIPT_QUERY")
    step = H if frame == "1h" else M
    lo, hi = int(params["startTime"]), int(params["endTime"])
    payload = receipt.payload()
    if not isinstance(payload,list) or len(payload) > 1000:
        raise SourceError("KLINE_SCHEMA")
    rows = []
    for record in payload:
        if not isinstance(record,list) or len(record) != 12 or type(record[0]) is not int:
            raise SourceError("KLINE_SCHEMA")
        t = record[0]
        if (t % step or not lo <= t <= hi or record[6] != t+step-1 or
                t+step > hi+1 or t+step > receipt.received):
            raise SourceError("OPEN_OR_OUT_OF_QUERY_CANDLE")
        values = [float(v) for v in record[1:6]]
        o,h,l,c,v = values
        if not all(math.isfinite(x) for x in values) or min(o,l,c) <= 0 or h < max(o,c) or l > min(o,c) or v < 0:
            raise SourceError("OHLCV_RANGE")
        if rows and t != rows[-1][0]+step:
            raise SourceError("KLINE_GAP_OR_DUPLICATE")
        rows.append([t]+values)
    return rows


def normalize_quote(receipt):
    if receipt.url != url_for("/api/v3/ticker/bookTicker", {"symbol":"BTCUSDT"}):
        raise SourceError("QUOTE_RECEIPT_ROUTE")
    data = receipt.payload()
    if data.get("symbol") != "BTCUSDT":
        raise SourceError("QUOTE_SYMBOL")
    quote = dict(bid=float(data["bidPrice"]), ask=float(data["askPrice"]),
                 bid_qty=float(data["bidQty"]), ask_qty=float(data["askQty"]),
                 update_id=(int(data["lastUpdateId"]) if "lastUpdateId" in data else None),
                 exchange_timestamp_provided=False, sent_at=receipt.sent,
                 received_at=receipt.received, receipt_id=receipt.id)
    if (not all(math.isfinite(quote[k]) for k in ("bid","ask","bid_qty","ask_qty")) or
            not 0 < quote["bid"] <= quote["ask"] or min(quote["bid_qty"],quote["ask_qty"]) <= 0):
        raise SourceError("INVALID_PUBLIC_BOOK")
    return quote
