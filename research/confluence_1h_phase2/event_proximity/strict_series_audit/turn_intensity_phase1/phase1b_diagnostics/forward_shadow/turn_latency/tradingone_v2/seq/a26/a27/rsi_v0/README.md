# RSI PAPER V0 — operation and limits

This addendum connects the audited hourly ML RSI crosses to the **existing**
`seq.Paper` broker. The three profiles have separate accounts. No production
module imports this experiment. Prior sealed research artifacts and negative
findings are unchanged; PR53/54 and Divergence Intelligence remain excluded.

## Reproduce

From the repository root, with the research requirements installed, set this
PowerShell variable:

```powershell
$PaperModule = 'research.confluence_1h_phase2.event_proximity.strict_series_audit.turn_intensity_phase1.phase1b_diagnostics.forward_shadow.turn_latency.tradingone_v2.seq.a26.a27.rsi_v0'
```

- `python -m "${PaperModule}.test_rsi_paper"` and `python -m "${PaperModule}.test_rsi_stream"`.
- `python -m "${PaperModule}.rsi_evidence" --out NEW_DIRECTORY` obtains public data,
  compares all three accounts, repeats the replay and tests restart recovery.
- Every virtual trade, entry, exit fill, decision, rejection and equity mark is
  retained. Open positions are censored at cutoff, never silently force-closed.
- `python -m "${PaperModule}.rsi_paper" --data EVIDENCE/data --out NEW_DIRECTORY`
  repeats the supplied historical comparison without network access.
- `PLAN.md` fixes the period and methods before acquisition. Original ZIP
  SHA256: FE0CDABEC8C17B0AFFF8C72F14FD84265237BC2E2332D9843CC924D6BECD3187.

Existing workflows and isolation checks are unchanged. No new workflow,
deployment, scheduler, secrets, exchange accounts or messaging is installed.
The numerical research CI discovers these new tests. Public REST responses are retained with URL,
UTC receipt time and SHA256. These hashes detect changes to captured bytes;
they do not independently certify the provider or actual fills.

The package lives under the latest addendum, `seq/a26/a27/rsi_v0`, to
preserve every earlier frozen file and its isolation checks. It calls the
original `seq.Paper`; it does not duplicate or replace that broker. The attached
ZIP's two modules keep their names with relative imports adapted to this location.
The complete online comparison remains pending while network/write access is
unavailable. The historical cached comparison and its captures are separate.

## Explicit local continuation, not deployed

Bootstrap a **new local** checkpoint from a verified data folder:

`python -m "${PaperModule}.rsi_stream" --state paper.sqlite --data DATA --historical-catchup`

Prepare the next public closed-candle ingestion:

`python -m "${PaperModule}.rsi_stream" --state paper.sqlite --poll --spool NEW_SPOOL --cycles 1`

Explicit continuous local polling uses `--cycles 0` and stops on Ctrl-C.
Nothing is installed or started automatically. A database made by the evidence
runner is already bootstrapped; retain it with its exact source revision.
SQLite WAL/FULL transactions commit all profiles and the receipt chain together.
Restart restores positions, pending plans, fees, risk halt and ledger hashes.
Duplicate timestamps are no-ops; revised history, gaps, stale inputs, invalid
hashes, future candles and changed implementation code stop processing.
A code change requires a separately reviewed migration or a new explicit replay,
never an automatic reset of the account.

## Modeling and practical limitations

These are **modeled virtual trades on closed bars**, including when polling new
data. Entry at the next recorded M15 open is an assumption, not a contemporaneous
quote or guaranteed live fill. Catch-up after downtime is explicitly historical
model reconstruction. Receipt times are recorded separately from market times.
No exchange orders, wallet or credentials exist in this adapter.

Shorts are synthetic directional accounting, not an executable Spot short or a
complete futures model. Commission/slippage and risk sizing are the existing
broker assumptions. Intrabar order is adverse-first; gaps can exceed modeled
risk. None of the three results establishes private Bitman parity or an edge.

For the initial review the adapter refetches complete pinned history and
rebuilds context on each new cutoff. This favors replay equivalence and detects
provider history changes, at the cost of growing memory, database size and
download work. It is prepared for a controlled local paper pilot; it is not
presented as a scaled or deployed service. A network/source error stops the
cycle without advancing the checkpoint. Storage/hardware failure remains
outside SQLite's durability guarantees; keep artifact backups.

**PAPER ONLY — TRADE AUTHORITY NONE — REAL EXECUTION DISABLED.**
