# docs/BACKTESTING_GUIDE.md — Zero-Lookahead Backtesting, Optimization & ML Lab

> **CRITICAL DATA WARNING (`SYNTHETIC_SEED_DATA`):**
> The bundled `24` Parquet datasets (`3.9 MB`, `93,696` rows, `seed=42`, `is_synthetic: true`) and `14` synthetic economic events are **software-verification fixtures ONLY**.
> In Wave 8 benchmarks (`EURUSD M15`, `500` bars), `ema_trend_following` reported **`sharpe_ratio = 18.045`** (`4` trades) and `ict_2022_model` reported **`sharpe_ratio = 16.7435`** (`2` trades). High synthetic Sharpe ratios or ML AUC reflect generator lag-1 autocorrelation, static base spreads, and tiny sample sizes—**NOT live FX trading edge**.

---

## 1. Bundled Synthetic Datasets (`backend/data/market/`)

Generated deterministically by `scripts/seed_sample_market_data.py` (`SEED_METADATA.json`):
- **Symbols (`4`):** `EURUSD` (`10.5` pts base spread), `GBPUSD` (`13.5` pts), `USDJPY` (`12.5` pts), `XAUUSD` (`24.0` pts)
- **Timeframes (`6`):** `M1`, `M5`, `M15`, `H1`, `H4`, `D1` (coherently resampled upward from weekday M1 series)
- **Total:** `24` Parquet files (`3,970,113` bytes, `93,696` rows) + `synthetic_economic_events.json` (`14` events)
- **Cutoff:** `2026-12-25T00:00:00+00:00`

---

## 2. Zero-Lookahead Backtest Engine (`backend/nexus/engines/backtest.py`)

`BacktestEngine` simulates strictly causal bar-by-bar execution reusing `C01_AEGIS` risk sizing and `SimulatedBrokerAdapter`:
- **No future data leakage:** Closed bars only; indicator, ICT/SMC, and strategy logic are prefix-invariant.
- **Default Cost Parameters (`backend/nexus/schemas/backtest.py`):**
  - `spread_points`: `10.0` (increase to stress-test variable/news spreads)
  - `slippage_points`: `2.0`
  - `commission_per_lot_usd`: `0.0` (set to your broker's round-turn commission, e.g., `$7.0`)
- **UI Route:** `http://127.0.0.1:3000/backtesting` *(Wave 8 fix updated bar input range to `min="50" max="5000" step="10"` so `500` submits cleanly).*

### Running a Backtest via API
```bash
TOKEN="$(cat backend/data/.api_token)"
curl -s -X POST http://127.0.0.1:8000/api/v1/backtest/run \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "strategy_id": "ema_trend_following",
    "symbol": "EURUSD",
    "timeframe": "M15",
    "bars": 500,
    "spread_points": 12.0,
    "slippage_points": 3.0,
    "commission_per_lot_usd": 7.0
  }' | jq .
```
- List runs: `GET /api/v1/backtest/runs`
- Detail: `GET /api/v1/backtest/runs/{run_id}`
- Export: `GET /api/v1/backtest/runs/{run_id}/export`

---

## 3. Importing Real Broker Historical Data (`EXT-03`)

To evaluate genuine strategy performance:
1. Export multi-year OHLCV/tick history from MetaTrader 5 for `EURUSD`, `GBPUSD`, `USDJPY`, and `XAUUSD`.
2. Store imported Parquet datasets under a `BROKER_HISTORICAL` partition (never overwrite or mislabel `SYNTHETIC_SEED_DATA`).
3. Verify timestamps are UTC, monotonic, duplicate-free, and match broker digits/spreads.
4. Re-run baseline strategies (`ema_trend_following`, `ict_2022_model`) across multiple regimes and years before promoting any `EXPERIMENTAL` strategy.

---

## 4. Optimization Lab (`backend/nexus/engines/optimization.py`)

Accessible at `/optimization` or via Bearer-authenticated endpoints:
- `POST /api/v1/optimization/grid` — parameter grid sweep
- `POST /api/v1/optimization/walk-forward` — rolling in-sample / out-of-sample validation
- `POST /api/v1/optimization/monte-carlo` — trade-sequence / drawdown stress testing
- `POST /api/v1/optimization/cost-sensitivity` — spread & slippage degradation curves
- `POST /api/v1/optimization/compare` — side-by-side strategy comparison
- `GET /api/v1/optimization/runs` — historical optimization runs

---

## 5. ML Lab (`backend/nexus/engines/ml.py`)

Accessible at `/ml` (agent `B08_NEURON`):
- **Supported Models (`3`):** `logistic_regression`, `random_forest`, `xgboost` (deterministic single-threaded CPU config)
- **Leakage Guard:** Chronological splits (`n_splits` time-series folds); raises `DataLeakageError` on invalid splits.
- **Artifact Integrity:** Saves under `backend/data/models/` with `checksum.sha256` and `metadata.json["artifact_sha256"]`. Dual SHA-256 verification and directory containment run before `joblib.load()`. **Only load locally trained artifacts.**
- **Endpoints:**
  - `POST /api/v1/ml/train` *(Bearer)*
  - `GET /api/v1/ml/models`
  - `POST /api/v1/ml/compare` *(Bearer)*
  - `POST /api/v1/ml/models/{model_id}/predict` *(Bearer)*
  - `POST /api/v1/ml/models/{model_id}/promote` *(Bearer)*
  - `GET /api/v1/ml/drift` & `GET /api/v1/ml/models/{model_id}/drift`

*(CPU benchmark reference: `logistic_regression` 1,500 rows / 3 splits ≈ `2.83 s`; `random_forest` ≈ `6.75 s`; peak RSS ≈ `322 MB`.)*
