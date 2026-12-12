# Continuous paper pilot — fixed protocol, 2026-12-11

Preserve f19aa1c and every previous artifact. No winner selection, parameter
optimization, production edits, PR53/54 or Divergence Intelligence.

Three independent 10,000 virtual-USDT accounts:
LOW27_ALMA4, LOW29_EMA4, LOW27_SMA4. Original seq.Paper sizing, fee .001,
slippage .0005, max 1x exposure, risk .005, TP1 1%/50%, cost-aware BE,
1.5 ATR trailing, 24-hour timeout and 5% drawdown entry halt unchanged.

Historical: original next-recorded-M15-open replay is immutable. Pending fixed
window [2026-11-27T00:00Z, 2026-12-11T00:00Z), plus continuous extension from
18 November with the original warmup and anchor. Check all old ledger prefixes.
December results will not be used to adjust any profile or management parameter.

Prospective: separate SQLite schema/epoch; start with zero historical trades.
Detect crossings from closed H1 only. Record source receipt and decision times.
After committing the decision, request the first available public bookTicker.
Long enters at observed ask, short at bid, plus unchanged adverse slippage.
No modeled entry before the decision. Quote observations manage positions;
never infer a prospective fill from backfilled OHLC. Gap after disconnection:
use the first newly observed quote, record unobserved path explicitly.
Old/recovered signals remain journaled and are not submitted for a new entry.

Operational freshness, fixed before prospective results:
closed H1 signal lag < 15 minutes; quote request starts after the decision,
request latency <= 10 seconds, and local receipt lag at processing <= 10 seconds.
These are data-validity controls, not additional indicator filters.

All contexts descriptive: AO, ADX/DMI, Konkorde components, BBWP,
existing audited FE27/HMA5, existing Trend Speed line/speed. No new indicators.

Public Binance Spot data-only origin, unsigned GET only: time, klines,
ticker/bookTicker. Normalized bars and quotes verified against retained raw
responses on every ingestion; overlaps immutable. Futures blocked pending
verified trade/mark/funding series and a complete cost/contract model.
Results always labeled synthetic directional Spot paper, not futures.

SQLite WAL/FULL; one writer, atomic account/observation/event/checkpoint commits.
Incremental fetch overlaps one closed candle, never redownloads full history.
No trading while data stale, no replayed fills labeled prospective.
Daily UTC reports, reproducible from persisted events, no Telegram sending.

Railway project victorious-energy 6c6bb439-74e8-44f8-9af8-3777e38ada89.
New independent igod-paper-trader service and its own /data volume only.
No modifications to seven existing services or their variables.
Prepared/staged only; no source connection/build/start/deploy/activation
until isolation is checked and the owner explicitly approves the concrete pilot.

PAPER ONLY. TRADE AUTHORITY NONE. REAL EXECUTION DISABLED.
