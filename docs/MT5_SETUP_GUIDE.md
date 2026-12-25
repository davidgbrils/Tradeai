# docs/MT5_SETUP_GUIDE.md — Windows MetaTrader 5 Setup Guide

> **Verification Status:** `MT5BrokerAdapter` (`backend/nexus/brokers/mt5_adapter.py`) and `ModeGuard` (`backend/nexus/brokers/mode_guard.py`) are **complete & mock-verified**. **Live Windows MT5 terminal connectivity is NOT yet verified (`EXT-01`).**
> **Platform Note:** The official `MetaTrader5` Python wheel is Windows-only (`MetaTrader5>=5.0; sys_platform == 'win32'` in `backend/pyproject.toml`). On Ubuntu Linux VMs, NEXUS honestly reports `mt5_terminal_connected: false` and operates safely on `SimulatedBrokerAdapter`.

---

## 1. Prerequisites (Windows Host)

- Windows 10/11 or Windows Server (64-bit)
- **MetaTrader 5 desktop terminal** installed and logged into a **DEMO account only** (*never connect a REAL account during initial setup!*)
- Python `3.12` (64-bit) + `uv`
- Node.js `>=20` + `pnpm`
- NEXUS `.env` configured with:
  ```env
  ALLOW_LIVE_CENT=false
  ALLOW_LIVE_STANDARD=false
  ```

---

## 2. Enable Algorithmic Trading in MT5

1. Open MetaTrader 5 and sign into your broker's **DEMO** server.
2. Confirm the account banner/title explicitly shows **Demo** (never Live/Real).
3. Open **Tools → Options → Expert Advisors**:
   - Check **Allow algorithmic trading**.
   - Keep DLL imports unchecked (not required by NEXUS IPC).
4. Ensure target symbols (`EURUSD`, `GBPUSD`, `USDJPY`, `XAUUSD`, or broker-suffixed names) are visible in **Market Watch**.
5. Click the toolbar **Algo Trading** toggle so it turns green.

---

## 3. Configure NEXUS Environment Variables

Edit `.env` on the Windows host (never commit `.env`):

```env
MT5_TERMINAL_PATH=C:\Program Files\MetaTrader 5\terminal64.exe
MT5_LOGIN=12345678
MT5_PASSWORD=your_demo_password_only
MT5_SERVER=YourBroker-Demo
MT5_MAGIC_NUMBER=20261225

# KEEP LOCKED:
ALLOW_LIVE_CENT=false
ALLOW_LIVE_STANDARD=false
```

> **Windows Secret Hygiene:** POSIX `0o600` chmod bits are a no-op on Windows. Restrict NTFS permissions on `backend\data\` (containing `.api_token`, `.nexus.key`, `secrets.enc`) and `.env` to your Windows user account only.

---

## 4. Install Dependencies & Start NEXUS

```powershell
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn nexus.main:app --host 127.0.0.1 --port 8000
```

In a second terminal:
```powershell
cd frontend
pnpm install
pnpm dev
```

---

## 5. Verify Demo Connection & Safety Rejections (`EXT-01`)

1. Read your bearer token from `backend\data\.api_token`.
2. Call demo validation (verifies broker-reported `trade_mode == DEMO`; rejects `REAL`, `CONTEST`, or `UNVERIFIED`):
   ```powershell
   $TOKEN = Get-Content backend\data\.api_token -Raw
   Invoke-RestMethod -Method POST http://127.0.0.1:8000/api/v1/accounts/validate-demo `
     -Headers @{ Authorization = "Bearer $TOKEN" }
   ```
3. Inspect promotion gates (`GET /api/v1/accounts/promotion-gates`):
   - Confirm `mt5_terminal_connected` becomes `true`.
   - Confirm `cent_locked: true` and `standard_locked: true`.
4. Confirm live locks remain hard-enforced (expected `HTTP 403 CENT_LOCKED`):
   ```powershell
   Invoke-WebRequest -Method POST http://127.0.0.1:8000/api/v1/accounts/mode `
     -Headers @{ Authorization = "Bearer $TOKEN"; "Content-Type" = "application/json" } `
     -Body '{"mode":"CENT","human_approved":true}'
   ```
5. Verify broker `SymbolSpec` inspection (digits, point, `contract_size`, `volume_min`, `volume_step`, stops level, freeze level, spread) in `/terminal` and `/accounts`.
6. Execute a monitored **DEMO** micro-lot test only after reviewing [DEMO_TRADING_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/DEMO_TRADING_GUIDE.md):
   - Confirm protective SL & TP attach and pass `D02_RADAR` verification.
   - Restart the backend and confirm `D04_SYNC` reconciles open demo positions/orders cleanly.

---

## 6. Troubleshooting

| Symptom | Cause | Resolution |
| --- | --- | --- |
| `mt5_terminal_connected: false` | Linux host or MT5 terminal closed / path invalid | Verify Windows host, terminal running, and `MT5_TERMINAL_PATH` |
| `AccountModeMismatchError` | Terminal logged into a `REAL` or `CONTEST` account | Switch MT5 terminal strictly to a **DEMO** account |
| `order_check` / stops-level failure | SL/TP closer than broker `trade_stops_level` or spread widened | Increase SL/TP distance beyond stops+freeze level; check live spread |
| `403 CENT_LOCKED` / `STANDARD_LOCKED` | Expected safety lock | Leave locked until all Section 44 promotion gates are satisfied |
