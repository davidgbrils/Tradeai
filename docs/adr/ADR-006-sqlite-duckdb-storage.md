# ADR-006: Dual-Engine SQLite (WAL) + DuckDB/Parquet Storage

- **Status:** Accepted
- **Date:** 2026-12-25
- **Scope:** Local persistence (`backend/nexus/db/*`, `backend/alembic/*`, `data/`)

## Context

NEXUS handles two fundamentally different local workloads:
1. **OLTP operational state (33 tables):** Accounts, orders, fills, risk decisions, agent tasks, LLM usage logs, audit logs, and Virtual Office configs — high frequency of small point reads/writes requiring strict foreign keys and ACID durability.
2. **OLAP market time-series:** Multi-year OHLCV bars and tick streams across multiple symbols/timeframes — bulk columnar scans for backtesting, feature generation, walk-forward validation, and ML training.

Running external database servers (PostgreSQL + TimescaleDB + Redis) complicates local Windows laptop setup and backups for a single-user workstation.

## Decision

Adopt an embedded **dual-engine local storage** stack:
1. **SQLite 3 in WAL mode** (`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000; PRAGMA foreign_keys=ON;`) managed via SQLAlchemy 2.0 + Alembic migrations for all 33 operational, audit, and replay tables (`data/nexus.db`).
2. **DuckDB + Apache Parquet** (`data/market/`) partitioned by `data_source_type`, `symbol`, `timeframe`, and `year`/`date` for OHLCV bars and tick history, using atomic `.tmp` + rename writes.
3. **Filesystem artifacts** for ML models (`data/models/`) and Fernet-encrypted secrets (`data/secrets.enc`), keeping binary blobs and credentials out of SQLite and Git.

## Alternatives Considered

- **SQLite alone for ticks & multi-year OHLCV:** Rejected. Massive BLOB/row bloat slows WAL checkpoints, inflates online backup size, and creates write-lock contention during backtests.
- **PostgreSQL + TimescaleDB + Redis:** Rejected. Heavy operational footprint on a Windows laptop/VPS with unnecessary daemon management for a single-operator local terminal.
- **DuckDB alone for OLTP state:** Rejected. DuckDB is optimized for analytical bulk scans rather than concurrent small row-level operational writes with foreign-key enforcement.

## Consequences

- **Positive:** Zero external DB daemon installation; fast concurrent reads alongside WAL writes; compact columnar market scans via DuckDB; trivial portable backup via `backup_sqlite()` + copying `data/market/` Parquet files.
- **Negative:** SQLite remains single-writer — write transactions must stay short and never wrap network I/O (`NineRouter`, `MT5`). Moving to multi-user cloud deployment in the distant future would require swapping SQLAlchemy's dialect to PostgreSQL (cleanly isolated in `db/session.py` and Alembic).

## Verification

- `alembic upgrade head` creates all 33 tables cleanly in `data/nexus.db` with `WAL`, `busy_timeout=5000`, and `foreign_keys=ON` verified via PRAGMA inspection.
- `backup_sqlite()` + `restore_sqlite()` drill passes `PRAGMA integrity_check;`.
- DuckDB/Parquet read/write round-trip preserves UTC timestamps, `data_source_type` partition isolation, and zero SQLite lock contention during backtest scans.
