# docs/API.md — NEXUS FastAPI REST & WebSocket Reference

> **Base URL (Default):** `http://127.0.0.1:8000`
> **OpenAPI Docs:** `http://127.0.0.1:8000/docs` (Swagger UI) · `http://127.0.0.1:8000/openapi.json`
> **Verified Counts (Wave 8):** **133** HTTP operations (**71** read-only `GET`, **62/62** mutating `POST`/`PUT`/`PATCH`/`DELETE` routes protected by `require_auth`) + **2** read-only WebSocket endpoints.

---

## 1. Authentication, CORS & Rate Limiting

- **Bearer Auth (`require_auth`):** Every mutating route (`POST`, `PUT`, `PATCH`, `DELETE`) validates `Authorization: Bearer <token>` using constant-time `secrets.compare_digest`. Missing or invalid tokens return `HTTP 401`.
- **Token Source:** `NEXUS_API_TOKEN` env var, or auto-generated `32`-byte URL-safe token at `backend/data/.api_token` (POSIX `0o600`).
- **Read-Only `GET` Routes (`71`):** Accessible on localhost (`127.0.0.1`) without auth for UI telemetry. Secret fields (`api_key`, `mt5_password`) are strictly masked (`sk...Z987`) or exposed as boolean `*_configured` flags.
- **CORS:** Explicit allow-list `http://127.0.0.1:3000,http://localhost:3000` (configurable via `NEXUS_ALLOWED_ORIGINS`). Wildcard `*` is forbidden; disallowed origins receive `HTTP 400` without `Access-Control-Allow-Origin`.
- **Rate Limiting:** `SlidingWindowRateLimiter` (`backend/nexus/security/rate_limit.py`) protects mutating API traffic.
- **Live Mode Locks:** `POST /api/v1/accounts/mode` for `CENT` or `STANDARD` returns `HTTP 403` (`CENT_LOCKED` / `STANDARD_LOCKED`) when `ALLOW_LIVE_CENT=False` / `ALLOW_LIVE_STANDARD=False` (default).

> **Note:** On FastAPI `0.168.4`, internal route inspection shows `{model_id:path}` while OpenAPI renders `{model_id}` on `POST /api/v1/llm/models/{model_id}/probe` (cosmetic converter difference only).

### Quick `curl` Examples
```bash
TOKEN="$(cat backend/data/.api_token)"

# Read-only health check
curl -s http://127.0.0.1:8000/api/v1/health | jq .

# Authenticated promotion-gate / mode-lock verification (returns 403 CENT_LOCKED)
curl -i -X POST http://127.0.0.1:8000/api/v1/accounts/mode \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"mode":"CENT","human_approved":true}'

# Authenticated zero-lookahead backtest on SYNTHETIC_SEED_DATA
curl -s -X POST http://127.0.0.1:8000/api/v1/backtest/run \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"strategy_id":"ema_trend_following","symbol":"EURUSD","timeframe":"M15","bars":200}' | jq .
```

---

## 2. Complete HTTP Endpoint Catalog (133 Operations)

### `root` (1)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/` | Localhost (read-only) | Root |

### `accounts` (5)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/accounts` | Localhost (read-only) | Get Accounts |
| `POST` | `/api/v1/accounts/mode` | Bearer | Switch Account Mode (enforces `ModeGuard` `403` locks) |
| `GET` | `/api/v1/accounts/promotion-gates` | Localhost (read-only) | Get Promotion Gates (`BACKTEST→DEMO`, `DEMO→CENT`, `CENT→STANDARD`) |
| `POST` | `/api/v1/accounts/validate-demo` | Bearer | Validate Demo Account (rejects `REAL`/`CONTEST`) |
| `GET` | `/api/v1/accounts/{account_id}` | Localhost (read-only) | Get Account |

### `agents` (16)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/agents` | Localhost (read-only) | List Agents (all 31 runtime agents) |
| `POST` | `/api/v1/agents/chat` | Bearer | Agent Chat |
| `POST` | `/api/v1/agents/command` | Bearer | Agent Command |
| `GET` | `/api/v1/agents/meetings` | Localhost (read-only) | List Meetings |
| `POST` | `/api/v1/agents/meetings` | Bearer | Create Meeting |
| `GET` | `/api/v1/agents/messages` | Localhost (read-only) | List Agent Messages |
| `POST` | `/api/v1/agents/run-cycle` | Bearer | Run ATLAS Cycle (`M00_ATLAS` LangGraph) |
| `GET` | `/api/v1/agents/runs` | Localhost (read-only) | List Agent Runs |
| `GET` | `/api/v1/agents/tasks` | Localhost (read-only) | List Agent Tasks |
| `GET` | `/api/v1/agents/{agent_id}` | Localhost (read-only) | Get Agent |
| `PATCH` | `/api/v1/agents/{agent_id}` | Bearer | Patch Agent |
| `GET` | `/api/v1/agents/{agent_id}/config` | Localhost (read-only) | Get Agent Config |
| `PATCH` | `/api/v1/agents/{agent_id}/config` | Bearer | Patch Agent Config |
| `PUT` | `/api/v1/agents/{agent_id}/config` | Bearer | Put Agent Config |
| `POST` | `/api/v1/agents/{agent_id}/test` | Bearer | Test Agent |
| `POST` | `/api/v1/agents/{agent_id}/toggle` | Bearer | Toggle Agent (rejects disabling 5 critical agents) |

### `backtest` & `optimization` (10)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `POST` | `/api/v1/backtest/run` | Bearer | Run Backtest |
| `GET` | `/api/v1/backtest/runs` | Localhost (read-only) | List Backtest Runs |
| `GET` | `/api/v1/backtest/runs/{run_id}` | Localhost (read-only) | Get Backtest Run |
| `GET` | `/api/v1/backtest/runs/{run_id}/export` | Localhost (read-only) | Export Backtest Run |
| `POST` | `/api/v1/optimization/compare` | Bearer | Compare Strategies |
| `POST` | `/api/v1/optimization/cost-sensitivity` | Bearer | Run Cost Sensitivity |
| `POST` | `/api/v1/optimization/grid` | Bearer | Run Grid Search |
| `POST` | `/api/v1/optimization/monte-carlo` | Bearer | Run Monte Carlo |
| `GET` | `/api/v1/optimization/runs` | Localhost (read-only) | List Optimization Runs |
| `POST` | `/api/v1/optimization/walk-forward` | Bearer | Run Walk Forward |

### `health` & `qa` (12)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/audit/logs` | Localhost (read-only) | Get Audit Logs |
| `GET` | `/api/v1/auth/status` | Localhost (read-only) | Get Auth Status |
| `GET` | `/api/v1/health` | Localhost (read-only) | Get Health |
| `GET` | `/api/v1/health/components` | Localhost (read-only) | Get Health Components |
| `GET` | `/api/v1/health/events` | Localhost (read-only) | Get Health Events |
| `GET` | `/api/v1/notifications` | Localhost (read-only) | Get Notifications |
| `POST` | `/api/v1/notifications/read-all` | Bearer | Mark All Notifications Read |
| `POST` | `/api/v1/notifications/{notification_id}/read` | Bearer | Mark Notification Read |
| `GET` | `/api/v1/qa/audit-logs` | Localhost (read-only) | Get QA Audit Logs |
| `GET` | `/api/v1/qa/notifications` | Localhost (read-only) | Get QA Notifications |
| `GET` | `/api/v1/qa/reports` | Localhost (read-only) | Get QA Reports |
| `POST` | `/api/v1/qa/run` | Bearer | Run QA Checks |

### `llm` (13)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/llm/agent-routing` | Localhost (read-only) | Get Agent Routing |
| `PUT` | `/api/v1/llm/agent-routing` | Bearer | Update Agent Routing |
| `GET` | `/api/v1/llm/config` | Localhost (read-only) | Get LLM Config (masked key only) |
| `PATCH` | `/api/v1/llm/config` | Bearer | Patch LLM Config |
| `PUT` | `/api/v1/llm/config` | Bearer | Put LLM Config (persists key in Fernet `SecretStore`) |
| `GET` | `/api/v1/llm/health` | Localhost (read-only) | Get LLM Health (status + circuit breaker state) |
| `GET` | `/api/v1/llm/models` | Localhost (read-only) | List LLM Models |
| `POST` | `/api/v1/llm/models/{model_id}/probe` | Bearer | Probe LLM Model |
| `GET` | `/api/v1/llm/requests` | Localhost (read-only) | Get LLM Requests |
| `POST` | `/api/v1/llm/test` | Bearer | Test LLM Connection Alias |
| `POST` | `/api/v1/llm/test-connection` | Bearer | Test LLM Connection |
| `POST` | `/api/v1/llm/test-prompt` | Bearer | Test LLM Prompt |
| `GET` | `/api/v1/llm/usage` | Localhost (read-only) | Get LLM Usage |

### `market` & `scanner` (8)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/market/calendar` | Localhost (read-only) | Get Market Calendar |
| `GET` | `/api/v1/market/candles` | Localhost (read-only) | Get Market Candles |
| `GET` | `/api/v1/market/intelligence` | Localhost (read-only) | Get Market Intelligence |
| `GET` | `/api/v1/market/ohlcv` | Localhost (read-only) | Get Market OHLCV Alias |
| `GET` | `/api/v1/market/snapshot` | Localhost (read-only) | Get Market Snapshot |
| `GET` | `/api/v1/market/symbols` | Localhost (read-only) | Get Market Symbols |
| `GET` | `/api/v1/scanner/ict-smc` | Localhost (read-only) | Scan ICT/SMC (26 concepts) |
| `GET` | `/api/v1/scanner/market` | Localhost (read-only) | Scan Market |

### `ml` (7)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `POST` | `/api/v1/ml/compare` | Bearer | Compare ML Models |
| `GET` | `/api/v1/ml/drift` | Localhost (read-only) | Get ML Drift Overview |
| `GET` | `/api/v1/ml/models` | Localhost (read-only) | List ML Models |
| `GET` | `/api/v1/ml/models/{model_id}/drift` | Localhost (read-only) | Get ML Model Drift |
| `POST` | `/api/v1/ml/models/{model_id}/predict` | Bearer | Predict ML Model |
| `POST` | `/api/v1/ml/models/{model_id}/promote` | Bearer | Promote ML Model |
| `POST` | `/api/v1/ml/train` | Bearer | Train ML Model |

### `office` (10)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/office/assets/manifest` | Localhost (read-only) | Get Office Assets Manifest |
| `GET` | `/api/v1/office/characters` | Localhost (read-only) | List Office Characters |
| `GET` | `/api/v1/office/characters/{agent_id}` | Localhost (read-only) | Get Office Character |
| `PATCH` | `/api/v1/office/characters/{agent_id}` | Bearer | Patch Office Character |
| `PUT` | `/api/v1/office/characters/{agent_id}` | Bearer | Put Office Character |
| `GET` | `/api/v1/office/layout` | Localhost (read-only) | Get Office Layout |
| `POST` | `/api/v1/office/layout` | Bearer | Reset Office Layout |
| `PUT` | `/api/v1/office/layout` | Bearer | Save Office Layout |
| `GET` | `/api/v1/office/replay` | Localhost (read-only) | Get Office Replay (`read_only=true`) |
| `GET` | `/api/v1/office/snapshot` | Localhost (read-only) | Get Office Snapshot |

### `settings` (6)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/settings` | Localhost (read-only) | Get Settings View (redacted) |
| `PATCH` | `/api/v1/settings` | Bearer | Patch Settings |
| `PUT` | `/api/v1/settings` | Bearer | Put Settings |
| `POST` | `/api/v1/settings/backup` | Bearer | Create Backup |
| `POST` | `/api/v1/settings/restore` | Bearer | Restore Backup (path-contained inside `backups/`) |
| `GET` | `/api/v1/settings/wizard-status` | Localhost (read-only) | Get Wizard Status |

### `strategies` (4)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/strategies` | Localhost (read-only) | List Strategies (15 built-in) |
| `GET` | `/api/v1/strategies/{strategy_id}` | Localhost (read-only) | Get Strategy |
| `PATCH` | `/api/v1/strategies/{strategy_id}` | Bearer | Update Strategy |
| `POST` | `/api/v1/strategies/{strategy_id}/toggle` | Bearer | Toggle Strategy |

### `trading`, `risk` & `emergency` (33)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/analytics/attribution` | Localhost (read-only) | Get Analytics Attribution |
| `GET` | `/api/v1/analytics/equity-curve` | Localhost (read-only) | Get Analytics Equity Curve |
| `GET` | `/api/v1/analytics/summary` | Localhost (read-only) | Get Analytics Summary |
| `POST` | `/api/v1/bot/pause` | Bearer | Pause Bot |
| `POST` | `/api/v1/bot/start` | Bearer | Start Bot |
| `GET` | `/api/v1/bot/status` | Localhost (read-only) | Get Bot Status |
| `POST` | `/api/v1/bot/stop` | Bearer | Stop Bot |
| `POST` | `/api/v1/emergency/close-all` | Bearer | Emergency Close All |
| `POST` | `/api/v1/emergency/flatten` | Bearer | Emergency Flatten |
| `POST` | `/api/v1/emergency/pause` | Bearer | Emergency Pause |
| `POST` | `/api/v1/emergency/pause-entries` | Bearer | Emergency Pause Entries |
| `POST` | `/api/v1/emergency/reset` | Bearer | Emergency Reset |
| `POST` | `/api/v1/emergency/resume` | Bearer | Emergency Resume |
| `GET` | `/api/v1/emergency/status` | Localhost (read-only) | Get Emergency Status |
| `POST` | `/api/v1/emergency/stop-service` | Bearer | Emergency Stop Service |
| `POST` | `/api/v1/emergency/stop-strategy` | Bearer | Emergency Stop Strategy |
| `GET` | `/api/v1/journal` | Localhost (read-only) | List Journal |
| `POST` | `/api/v1/journal` | Bearer | Create Journal Entry |
| `GET` | `/api/v1/orders` | Localhost (read-only) | Get Orders Alias |
| `GET` | `/api/v1/positions` | Localhost (read-only) | Get Positions Alias |
| `POST` | `/api/v1/risk/calculate-size` | Bearer | Calculate Position Size |
| `GET` | `/api/v1/risk/decisions` | Localhost (read-only) | Get Risk Decisions |
| `GET` | `/api/v1/risk/profile` | Localhost (read-only) | Get Risk Profile |
| `PATCH` | `/api/v1/risk/profile` | Bearer | Patch Risk Profile |
| `PUT` | `/api/v1/risk/profile` | Bearer | Put Risk Profile |
| `GET` | `/api/v1/risk/status` | Localhost (read-only) | Get Risk Status |
| `GET` | `/api/v1/trading/deals` | Localhost (read-only) | Get Trading Deals |
| `GET` | `/api/v1/trading/orders` | Localhost (read-only) | Get Trading Orders |
| `GET` | `/api/v1/trading/positions` | Localhost (read-only) | Get Trading Positions |
| `POST` | `/api/v1/trading/positions/{position_id}/close` | Bearer | Close Position |
| `GET` | `/api/v1/trading/proposals` | Localhost (read-only) | Get Trading Proposals |
| `POST` | `/api/v1/trading/proposals` | Bearer | Submit Trading Proposal (runs `AEGIS` → `STRIKE`) |
| `GET` | `/api/v1/trading/risk-decisions` | Localhost (read-only) | Get Trading Risk Decisions |

### `workflows` (8)
| Method | Path | Auth | Summary |
| --- | --- | --- | --- |
| `GET` | `/api/v1/workflows` | Localhost (read-only) | List Workflows |
| `POST` | `/api/v1/workflows` | Bearer | Create Workflow |
| `GET` | `/api/v1/workflows/templates` | Localhost (read-only) | Get Workflow Templates |
| `POST` | `/api/v1/workflows/validate` | Bearer | Validate Workflow (`RISK_GATE_BYPASS`, `CYCLE_DETECTED`, `CODE_INJECTION_BLOCKED`) |
| `GET` | `/api/v1/workflows/{workflow_id}` | Localhost (read-only) | Get Workflow |
| `PUT` | `/api/v1/workflows/{workflow_id}` | Bearer | Save Workflow |
| `POST` | `/api/v1/workflows/{workflow_id}/run` | Bearer | Run Workflow |
| `GET` | `/api/v1/workflows/{workflow_id}/runs` | Localhost (read-only) | List Workflow Runs |

---

## 3. WebSocket Telemetry Streaming (`backend/nexus/api/ws.py`)

Both routes are **read-only** telemetry streams (client frames support only `ping`, `pong`, and `snapshot`—zero order/config mutation commands exist):
- `ws://127.0.0.1:8000/ws/{channel}`
- `ws://127.0.0.1:8000/api/v1/ws/{channel}` *(frontend default: `/api/v1/ws/events`)*

### Close Codes
- **`1008`:** Unknown/invalid channel name.
- **`4401`:** Invalid `?token=` query parameter (anonymous localhost read-only allowed when omitted).

### Supported Channels (9)
| Channel | Event Filter |
| --- | --- |
| `all` | Unfiltered stream (all events) |
| `events` | Unfiltered stream (default UI feed) |
| `office` | Unfiltered stream (consumed by PixiJS Virtual Office) |
| `market` | `market.snapshot.created` |
| `agents` | `agent.registered`, `agent.task.*`, `agent.message.sent`, `agent.state.changed`, `agent.heartbeat` |
| `workflows` | `workflow.started`, `workflow.completed` |
| `trading` | `signal.created`, `signal.rejected`, `risk.approved`, `risk.rejected`, `order.*`, `position.*`, `protection.*` |
| `health` | `system.degraded`, `system.recovered`, `agent.heartbeat` |
| `backtest` | `backtest.started`, `backtest.completed`, `model.training.started`, `model.training.completed` |
