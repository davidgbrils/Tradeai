# ADR-004: Zero-Lookahead Backtesting & Feature Engine

- **Status:** Accepted
- **Date:** 2026-12-25
- **Scope:** Quant engine, backtesting, walk-forward, and ML pipelines (`backend/nexus/quant/*`, `ml/*`)

## Context

Most retail trading backtests fail live validation because indicators, scalers, labels, or execution fills leak future information (lookahead bias), ignore spread/slippage/commission, or mix synthetic bars with real broker history. On micro-capital (`$15.00`), even minor unrealistic fill assumptions invalidate strategy expectancy.

## Decision

Mandate strict **zero-lookahead invariants** across all historical simulation and ML pipelines:
1. **Strict Causal Bar Interface:** At bar index `t` (decision timestamp `bar_close_t`), features, signals, and ML inference may read **only** bars with `timestamp_utc <= bar_close_t`.
2. **Next-Bar / Realistic Fill Model:** Market signals generated at close of bar `t` execute at open of bar `t+1` (or simulated bid/ask quote) plus configured spread, slippage, and commission (`cost_model_json`). Intrabar SL/TP collision defaults to conservative worst-case ordering (stop-loss hit first unless lower-timeframe ticks resolve order).
3. **Purged Chronological Splits:** Walk-forward optimization and ML training split strictly by time (never random `train_test_split` on overlapping returns) and fit scalers/encoders inside each training fold only.
4. **Provenance Tagging:** Every `backtest_runs`, `market_snapshots`, and `model_versions` record persists `data_source_type` (`SYNTHETIC_SEED_DATA`, `BROKER_HISTORICAL`, `BROKER_LIVE`, `CSV_IMPORT`, `PARQUET_IMPORT`). Synthetic runs can never be flagged `BASELINE_VALIDATED` for live promotion.

## Alternatives Considered

- **Naive vectorized close-to-close backtesting:** Rejected. Prone to same-bar fill bias, ignored bid/ask spread, and silent full-series normalization leakage.
- **Third-party black-box backtester only:** Rejected. Harder to guarantee exact parity with NEXUS `TradeProposal`, `AEGIS` risk sizing, and event envelope semantics.

## Consequences

- **Positive:** Backtest metrics reflect realistic conservative performance; exact `AEGIS` sizing logic is reused across `BACKTEST` and `DEMO`; reproducible seeded runs stored in `backtest_runs` / `backtest_trades`.
- **Negative:** Conservative fills and strict chronological splits produce lower headline Sharpe/win-rate numbers than leaky backtests and run slightly slower than pure shifted array multiplication.

## Verification

- **Shift-invariance / Prefix test:** Truncating future bars after timestamp `T` and re-running indicators, signals, and proposals up to `T` must produce bit-identical outputs as running on the full dataset through `T`.
- **Cost sensitivity test:** Non-zero spread/slippage strictly decreases net PnL relative to zero-cost runs on identical trade sequences.
- **Provenance guard test:** Attempting to promote a strategy validated solely on `SYNTHETIC_SEED_DATA` is rejected or flagged non-live-eligible.
