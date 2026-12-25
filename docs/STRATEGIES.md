# docs/STRATEGIES.md — 15 Strategies & 26 ICT/SMC Concepts

> **Source of Truth:** [registry.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/strategies/registry.py) & [ict_smc.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/engines/ict_smc.py)
> **Live Eligibility Rule:** `StrategyRegistry.list_live_eligible()` returns **ONLY** strategies marked `BASELINE_VALIDATED` (**2 / 15**). The remaining **13** are `EXPERIMENTAL` and restricted to research/backtesting until promoted with multi-year `BROKER_HISTORICAL` walk-forward evidence.

> **Data Caution (`SYNTHETIC_SEED_DATA`):** Backtests executed on bundled seed datasets (`seed=42`, e.g., `ema_trend_following` synth Sharpe `18.045` on `4` trades, `ict_2022_model` synth Sharpe `16.7435` on `2` trades) reflect synthetic dynamics and tiny sample sizes—**NOT live FX edge**.

---

## 1. Strategy Catalog (15 Built-In Strategies)

All 15 strategies support `EURUSD`, `GBPUSD`, `USDJPY`, and `XAUUSD` across `M1`, `M5`, `M15`, `H1`, `H4`, and `D1`, enforce `min_planned_rr: 2.0`, and are strictly causal (zero lookahead).

### `BASELINE_VALIDATED` (2 — Live/Demo Eligible)
| Strategy ID | Display Name | Ver | MTF Preset | Regimes | Sessions | Max Spread (pts) |
| --- | --- | --- | --- | --- | --- | ---: |
| `ema_trend_following` | EMA Trend Following (MTF Baseline) | `1.0.0` | `INTRADAY` | `TRENDING_UP`, `TRENDING_DOWN` | `LONDON`, `NEW_YORK`, `LONDON_NY_OVERLAP`, `ASIA` | `25.0` |
| `ict_2022_model` | ICT 2022 Model (Deterministic Baseline) | `1.0.0` | `INTRADAY` | `TRENDING_UP`, `TRENDING_DOWN`, `VOLATILE` | `LONDON_OPEN`, `NY_AM`, `LONDON_CLOSE`, `NY_PM` | `25.0` |

### `EXPERIMENTAL` (13 — Research / Backtest Only)
| Strategy ID | Display Name | Ver | MTF Preset | Regimes | Sessions | Max Spread (pts) |
| --- | --- | --- | --- | --- | --- | ---: |
| `breakout_retest` | Breakout & Retest | `0.9.0` | `INTRADAY` | `TRENDING_UP`, `TRENDING_DOWN`, `VOLATILE` | `LONDON`, `NEW_YORK`, `LONDON_NY_OVERLAP` | `25.0` |
| `ict_judas_swing` | ICT Judas Swing | `0.9.0` | `INTRADAY` | `VOLATILE`, `RANGING`, `TRENDING_UP`, `TRENDING_DOWN` | `LONDON_OPEN`, `NY_AM` | `20.0` |
| `ict_ote` | ICT Optimal Trade Entry (OTE) | `0.9.0` | `INTRADAY` | `TRENDING_UP`, `TRENDING_DOWN` | `LONDON`, `NEW_YORK`, `LONDON_NY_OVERLAP` | `25.0` |
| `ict_power_of_three` | ICT Power of Three (AMD) | `0.9.0` | `INTRADAY` | `VOLATILE`, `TRENDING_UP`, `TRENDING_DOWN` | `LONDON`, `NEW_YORK`, `LONDON_NY_OVERLAP` | `25.0` |
| `ict_silver_bullet` | ICT Silver Bullet | `0.9.0` | `INTRADAY` | `TRENDING_UP`, `TRENDING_DOWN`, `VOLATILE` | `SB_LONDON`, `SB_NY_AM`, `SB_NY_PM` | `20.0` |
| `london_breakout` | London Asian-Range Breakout | `0.9.0` | `INTRADAY` | `TRENDING_UP`, `TRENDING_DOWN`, `VOLATILE` | `LONDON` | `22.0` |
| `mean_reversion` | Bollinger/RSI Mean Reversion | `0.9.0` | `INTRADAY` | `RANGING` | `ASIA`, `LONDON`, `NEW_YORK` | `20.0` |
| `ml_hybrid` | ML Hybrid (Trend + Probability Filter) | `0.9.0` | `INTRADAY` | `TRENDING_UP`, `TRENDING_DOWN` | `LONDON`, `NEW_YORK`, `LONDON_NY_OVERLAP`, `ASIA` | `25.0` |
| `momentum_scalping` | Momentum Scalping (EMA Ribbon) | `0.9.0` | `SCALPING` | `TRENDING_UP`, `TRENDING_DOWN`, `VOLATILE` | `LONDON`, `LONDON_NY_OVERLAP`, `NEW_YORK` | `15.0` |
| `smc_liquidity_sweep` | SMC Liquidity Sweep + BOS | `0.9.0` | `INTRADAY` | `RANGING`, `VOLATILE`, `TRENDING_UP`, `TRENDING_DOWN` | `LONDON`, `NEW_YORK`, `LONDON_NY_OVERLAP` | `25.0` |
| `support_resistance` | Support & Resistance Bounce | `0.9.0` | `INTRADAY` | `RANGING`, `TRENDING_UP`, `TRENDING_DOWN` | `LONDON`, `NEW_YORK`, `LONDON_NY_OVERLAP`, `ASIA` | `25.0` |
| `swing_trend_following` | Swing Trend Following (D1/H4/H1) | `0.9.0` | `SWING` | `TRENDING_UP`, `TRENDING_DOWN` | `LONDON`, `NEW_YORK`, `LONDON_NY_OVERLAP`, `ASIA` | `30.0` |
| `turtle_soup` | Turtle Soup (20-Bar False Breakout) | `0.9.0` | `INTRADAY` | `RANGING`, `VOLATILE` | `LONDON`, `NEW_YORK`, `LONDON_NY_OVERLAP`, `ASIA` | `25.0` |

### MTF Presets
- **`SCALPING`:** Context `H1` → Structure `M15` → Setup `M5` → Entry `M1`
- **`INTRADAY`:** Context `H4` → Structure `H1` → Setup `M15` → Entry `M5`
- **`SWING`:** Context `D1` → Structure `H4` → Setup `H1` → Entry `H1`

---

## 2. 26 Zero-Lookahead ICT/SMC Concepts (`SECTION_14_CONCEPTS`)

Detected causally by `ICTSMCEngine` (`backend/nexus/engines/ict_smc.py`) and exposed via `GET /api/v1/scanner/ict-smc` and `/scanner/ict-smc`:

| # | Concept ID | Group |
| ---: | --- | --- |
| 1 | `SWING_HIGH` | Swings & Market Structure |
| 2 | `SWING_LOW` | Swings & Market Structure |
| 3 | `INTERNAL_STRUCTURE` | Swings & Market Structure |
| 4 | `EXTERNAL_STRUCTURE` | Swings & Market Structure |
| 5 | `BOS` | Break of Structure |
| 6 | `CHOCH` | Change of Character |
| 7 | `MSS` | Market Structure Shift |
| 8 | `EQH` | Equal Highs (Liquidity) |
| 9 | `EQL` | Equal Lows (Liquidity) |
| 10 | `BSL` | Buy-Side Liquidity Pool |
| 11 | `SSL` | Sell-Side Liquidity Pool |
| 12 | `LIQUIDITY_SWEEP` | Sweep Event |
| 13 | `PDH_PDL` | Previous Day High / Low |
| 14 | `PWH_PWL` | Previous Week High / Low |
| 15 | `SESSION_HIGH_LOW` | Session High / Low |
| 16 | `DISPLACEMENT` | Impulsive Displacement Candle |
| 17 | `BULLISH_FVG` | Bullish Fair Value Gap |
| 18 | `BEARISH_FVG` | Bearish Fair Value Gap |
| 19 | `IFVG` | Inverse Fair Value Gap |
| 20 | `ORDER_BLOCK` | Order Block |
| 21 | `BREAKER_BLOCK` | Breaker Block |
| 22 | `MITIGATION_BLOCK` | Mitigation Block |
| 23 | `PREMIUM_DISCOUNT` | Dealing Range Premium / Discount |
| 24 | `OTE` | Optimal Trade Entry (`0.618–0.786`) |
| 25 | `KILL_ZONE` | ICT Kill Zone Window |
| 26 | `POWER_OF_THREE` | Accumulation / Manipulation / Distribution |

---

## 3. Managing Strategies via API & UI

- **Frontend:** `/strategies` (Strategy Lab) and `/scanner/ict-smc` (ICT/SMC Scanner).
- **Endpoints:**
  - `GET /api/v1/strategies` — list all 15 built-ins (baselines sorted first)
  - `GET /api/v1/strategies/{strategy_id}` — inspect metadata & parameters
  - `PATCH /api/v1/strategies/{strategy_id}` *(Bearer)* — update parameter overrides
  - `POST /api/v1/strategies/{strategy_id}/toggle` *(Bearer)* — enable/disable strategy
