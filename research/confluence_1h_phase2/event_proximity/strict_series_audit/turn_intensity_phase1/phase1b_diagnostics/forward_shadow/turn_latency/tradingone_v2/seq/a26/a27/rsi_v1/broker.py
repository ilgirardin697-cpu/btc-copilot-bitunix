"""Quote-time adapter around the unchanged seq.Paper accounting and entry engine."""
from copy import deepcopy
import math
from numbers import Real
from ....paper import Paper, be_level, FEE, SLIP
from ....maths import H, M


class _ObservedQuoteLog:
    """Keep observed timing and disclose the displayed liquidity for every fill."""
    def __init__(self, ledger, broker, at, quote):
        self.ledger, self.broker, self.at, self.quote = ledger, broker, at, quote
        self.used = {"bid":0.,"ask":0.}

    def add(self, kind, when, **fields):
        when = self.at if when == self.at+M else when
        if kind == "SIM_MARK":
            p = self.broker.position
            mark = self.quote["bid"] if p and p["side"] == 1 else self.quote["ask"]
            fields["equity"] = self.broker._equity(mark)
        if kind == "SIM_ENTRY":
            fields["entry_latency_ms"] = self.at-self.broker.position["decision_at"]
            fields["decision_at"] = self.broker.position["decision_at"]
            fields["quote_receipt_id"] = self.quote["receipt_id"]
        if kind in ("SIM_ENTRY","SIM_FILL"):
            side = self.broker.position["side"]
            book_side = "ask" if (side == 1) == (kind == "SIM_ENTRY") else "bid"
            displayed = self.quote[book_side+"_qty"]
            remaining = max(0.,displayed-self.used[book_side])
            qty = fields["qty"]
            fields["liquidity"] = dict(book_side=book_side,modeled_qty=qty,
                displayed_qty=displayed,previously_modeled_qty=self.used[book_side],
                remaining_displayed_qty=remaining,sufficient_at_snapshot=qty <= remaining,
                status="WITHIN_DISPLAYED_QUANTITY" if qty <= remaining else "INSUFFICIENT_DISPLAYED_QUANTITY",
                limitation="REST_SNAPSHOT_NO_DEPTH_OR_EXECUTION_GUARANTEE")
            fields.update(quote_receipt_id=self.quote["receipt_id"],
                quote_requested_at=self.quote["sent_at"],quote_received_at=self.quote["received_at"],
                quote_market_timestamp=None,market_timestamp_verified=False)
            self.used[book_side] += qty
        return self.ledger.add(kind, when, **fields)


class QuotePaper(Paper):
    """Same risk/fees/stops/targets. Actual received quotes replace retrospective OHLC."""
    def enter(self, plan, quote):
        now = quote["received_at"]
        if quote["sent_at"] < plan["decision_at"] or now < plan["decision_at"]:
            raise ValueError("QUOTE_PRECEDES_DECISION")
        original = self.log
        self.last_open = self.last_closed = None
        order = deepcopy(plan)
        order["at"] = now
        self.enqueue(order)
        self.log = _ObservedQuoteLog(original, self, now, quote)
        reference = quote["ask"] if order["side"] == 1 else quote["bid"]
        try:
            # Degenerate bar is entry-only. No unseen high/low is supplied.
            super().step([now, reference, reference, reference, reference, 0.], order["atr"])
        finally:
            self.log = original
            self.last_open = self.last_closed = now
        if type(self.curve) is list and self.curve:
            p = self.position
            mark = quote["bid"] if p and p["side"] == 1 else quote["ask"]
            self.curve[-1].update(available_at=now, equity=self._equity(mark))
        if self.position and self.position["id"] == plan["id"]:
            self.position["at"] = plan["decision_at"]
            self.position["origin_market_signal_at"] = plan["market_signal_at"]
            self.position["entry_quote_receipt"] = quote["receipt_id"]
            self.position["entry_reference"] = reference
            self.position["entry_quote_bid"] = quote["bid"]
            self.position["entry_quote_ask"] = quote["ask"]
            self._limit(quote["bid"] if plan["side"] == 1 else quote["ask"], now)

    def observe(self, quote, atr):
        original = self.log
        self.log = _ObservedQuoteLog(original,self,quote["received_at"],quote)
        try:
            return self._observe(quote,atr)
        finally:
            self.log = original

    def _tighten_stop(self, level, kind, now):
        p = self.position
        old = p["stop"]
        if p["side"]*(level-old) > 0:
            p["stop"],p["stop_kind"] = level,kind
            self.log.add("SIM_STOP_UPDATE",now,trade_id=p["id"],old=old,new=level,
                         effective_at=now,kind_name=kind,never_widened=True)

    def _observe(self, quote, atr):
        now = quote["received_at"]
        p = self.position
        if p:
            side = p["side"]
            reference = quote["bid"] if side == 1 else quote["ask"]
            self._limit(reference, now)
            p["peak"], p["trough"] = max(p["peak"], reference), min(p["trough"], reference)
            p["mfe"] = max(p["mfe"], max(0., side*(reference-p["entry"])/p["entry"]))
            p["mae"] = max(p["mae"], max(0., -side*(reference-p["entry"])/p["entry"]))
            if side*(reference-p["stop"]) <= 0:
                self._fill(p["left"], reference, "QUOTE_GAP_"+p["stop_kind"], now, 0)
            elif not p["tp1"] and side*(reference-p["target"]) >= 0:
                self._fill(p["qty"]*.5, reference, "TP1", now, 0)
                if self.position:
                    p["tp1"] = True
                    self.log.add("BE_ARMED", now, trade_id=p["id"],
                                 cost_aware_floor=be_level(p["entry"], side, 0.))
            if self.position and now-p["entry_at"] >= 24*H:
                self._fill(p["left"], reference, "TIMEOUT_24H", now, 0)
            if self.position and p["tp1"]:
                # The cost-aware BE floor depends only on the executed entry.
                self._tighten_stop(be_level(p["entry"],side,0.),"NET_BE_STOP",now)
                # ATR freshness controls the trail only; it cannot disable BE.
                if isinstance(atr,Real) and not isinstance(atr,bool) and math.isfinite(atr) and atr > 0:
                    trail = p["peak"]-1.5*atr if side == 1 else p["trough"]+1.5*atr
                    self._tighten_stop(trail,"TRAIL_STOP",now)
        reference = quote["bid"] if self.position and self.position["side"] == 1 else quote["ask"]
        self._limit(reference, now)
        self.log.add("SIM_MARK", now, equity=self._equity(reference), cash=self.cash,
                     open_id=self.position["id"] if self.position else None, halted=self.halted)
        self.last_open = self.last_closed = now
        expected = 10000+sum(t["net"] for t in self.trades)
        if self.position:
            expected -= self.position["entry_fee"]-self.position["gross"]+self.position["exit_fees"]
        if not math.isclose(self.cash, expected, abs_tol=1e-7):
            raise AssertionError("SIM_CASH_RECONCILIATION")
