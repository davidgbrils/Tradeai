# docs/NINEROUTER_GUIDE.md — NineRouter OpenAI-Compatible LLM Gateway Guide

> **Verification Status:** **Complete & Mock-Verified** against a local HTTP mock server. **Live NineRouter service (`http://127.0.0.1:20128/v1`) is NOT yet live-verified (`EXT-02`).**
> **Design Principle:** NEXUS trades deterministically without any LLM. NineRouter is optional and restricted to **5** agents (`M00_ATLAS`, `A04_MACRO`, `A05_PULSE`, `E02_METRIC`, `E03_SCRIBE`).

---

## 1. Request Lifecycle & Fault Tolerance

```mermaid
sequenceDiagram
    participant A as "LLM-Enabled Agent (5 only)"
    participant G as "NineRouter Gateway (gateway.py)"
    participant PG as "Prompt Guard (prompt_guard.py)"
    participant CB as "Circuit Breaker + Budget + Semaphore"
    participant NR as "NineRouter (127.0.0.1:20128/v1)"
    participant DB as "SQLite (llm_requests / llm_usage)"

    A->>G: Invoke role slot (e.g., sentiment)
    G->>PG: Sanitize untrusted input text
    G->>CB: Check budget, circuit (3 fails / 30s), concurrency (<=3)
    alt Gateway Disabled / Open / Over Budget
        CB-->>A: Fail-closed DEGRADED response (no crash)
    else Allowed
        CB->>NR: POST /chat/completions (Bearer key from SecretStore)
        NR-->>G: Response or timeout/429
        G->>DB: Log latency, tokens, cost, status (secrets redacted)
        G-->>A: Typed structured output or fallback model retry
    end
```

---

## 2. Environment & Config Settings (`backend/nexus/config.py`)

| Env Var | Default | Purpose |
| --- | --- | --- |
| `LLM_PROVIDER` | `openai_compatible` | Gateway protocol |
| `LLM_BASE_URL` | `http://127.0.0.1:20128/v1` | Local NineRouter OpenAI-compatible base URL |
| `LLM_API_KEY` | *(empty / None)* | Optional API key; prefer configuring via `/llm` UI (Fernet `0o600` store) |
| `LLM_ENABLED` | `true` | Set `false` for fully offline deterministic mode |
| `LLM_TIMEOUT_SECONDS` | `60.0` | Per-request timeout (`>0`, `<=600`) |
| `LLM_MAX_RETRIES` | `2` | Retries before falling back (`0..10`) |
| `LLM_MAX_CONCURRENCY` | `3` | `asyncio.Semaphore` concurrency cap (`1..32`) |
| `LLM_DAILY_BUDGET_USD` | *(None = uncapped)* | Hard daily spend guard (`LLMBudgetExceededError`) |

### Model Role Slots (`resolve_model_for_role()`)
Fallback chain for every slot: `<role model>` → `LLM_DEFAULT_MODEL` → `LLM_FALLBACK_MODEL`.

| Env Var | Role Slot | Default Agent Consumer(s) |
| --- | --- | --- |
| `LLM_ORCHESTRATOR_MODEL` | `orchestrator` | `M00_ATLAS` |
| `LLM_REASONING_MODEL` | `reasoning` | `A04_MACRO` |
| `LLM_SENTIMENT_MODEL` | `sentiment` | `A05_PULSE` |
| `LLM_EVALUATION_MODEL` | `evaluation` | `E02_METRIC` |
| `LLM_FAST_MODEL` | `fast` | `E03_SCRIBE` |
| `LLM_DEFAULT_MODEL` | `default` | Global fallback |
| `LLM_FALLBACK_MODEL` | `fallback` | Secondary fallback |

### Circuit Breaker Defaults (`backend/nexus/llm/gateway.py`)
- **`circuit_failure_threshold`:** `3` consecutive failures opens the circuit (`LLMCircuitOpenError`).
- **`circuit_cooldown_seconds`:** `30.0` seconds before half-open recovery probe.
- **No trading impact:** When `OPEN` or unreachable, `A04_MACRO`/`A05_PULSE` report `DEGRADED`, `E02_METRIC`/`E03_SCRIBE` skip narrative text while preserving exact metrics/journal rows, and `M00_ATLAS` runs deterministic orchestration.

---

## 3. First-Time Live Setup Checklist (`EXT-02`)

1. Start your local NineRouter service listening on `http://127.0.0.1:20128/v1`.
2. Open the NEXUS **LLM Provider Center** at `http://127.0.0.1:3000/llm` (or use `PUT /api/v1/llm/config` with Bearer auth).
3. Enter your NineRouter API key in the masked `type="password"` field. NEXUS encrypts it in `backend/data/secrets.enc` (`0o600` Fernet); `GET /api/v1/llm/config` only returns `api_key_masked` (e.g., `sk...Z987`) and `api_key_configured: true`.
4. Confirm health & discovery:
   ```bash
   TOKEN="$(cat backend/data/.api_token)"
   curl -s http://127.0.0.1:8000/api/v1/llm/health | jq .
   curl -s http://127.0.0.1:8000/api/v1/llm/models | jq .
   curl -s -X POST http://127.0.0.1:8000/api/v1/llm/test-connection \
     -H "Authorization: Bearer $TOKEN" | jq .
   ```
5. Probe a model (`POST /api/v1/llm/models/{model_id}/probe`) and confirm latency, token counts, and redacted request logs appear in `GET /api/v1/llm/usage` and `GET /api/v1/llm/requests`.
6. Optionally verify fallback by setting `LLM_FALLBACK_MODEL` and checking `HTTP 429` / timeout degradation.

---

## 4. Security & Isolation Guarantees

- **Zero `order_send` access:** `backend/nexus/llm/*` contains `0` `order_send` calls and `0` risk-approval signing paths.
- **Prompt-injection guard:** `backend/nexus/security/prompt_guard.py` frames news, headlines, and operator chat as untrusted data.
- **No raw secret leaks:** `redact_dict()` and `mask_secret()` prevent API keys from leaking into HTTP responses, logs, or SQLite audit rows. *(Minor note: `api_key_updated` in audit logs is fail-safely redacted to `"[REDACTED]"`.)*
