# RSI paper comparison — fixed protocol
Prepared 2026-12-11 before acquisition/results. Original package SHA256:
FE0CDABEC8C17B0AFFF8C72F14FD84265237BC2E2332D9843CC924D6BECD3187.

- PR58 baseline 668c93c5e404a24509757a4a62634a4b40b9547b.
- BTCUSDT Binance SPOT, closed H1 and M15, UTC.
- H1 warmup 2026-07-01; M15 warmup 2026-11-20.
- Evaluation [2026-11-27T00:00Z, 2026-12-11T00:00Z).
- Report LOW27_ALMA4, LOW29_EMA4, LOW27_SMA4, separate 10,000 USDT accounts.
- Audited LOW/RSI smoothing and fixed initial percentile anchor. No optimization.
- Raw hourly threshold crosses drive existing seq.Paper; context is descriptive.
- Unchanged broker: risk .5%, exposure at most 1x, TP1 1%/50%, cost-aware BE,
  ATR trailing, 24h timeout, DD halt 5%. Fee .1%, slippage .05% per fill.
- M15 adverse-first bar model; shorts synthetic, no futures/funding/borrowing parity.
- Keep WAIT/rejections/pending/censored positions, fees and marked equity.
- Fixed UTC boundaries are not a claim of a virgin holdout or economic validation.
- New continuous adapter is a closed-bar model with observed receipt times.
  Recovered downtime bars are historical modeled catch-up, not fills observed live.
- PAPER TRADING ONLY. TRADE AUTHORITY NONE. REAL EXECUTION DISABLED.
- Prior negative findings preserved. PR53/54 and Divergence Intelligence untouched.
- No deployment, scheduler, service, exchange credentials, order API or Telegram.
