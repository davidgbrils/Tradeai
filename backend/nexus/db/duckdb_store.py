"""DuckDB + Parquet analytical store for OHLCV bars and tick datasets.

Reads/writes columnar market datasets outside SQLite so heavy backtest and ML
queries never contend with transactional SQLite writes.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from nexus.config import get_settings

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _validate_token(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned or not _SAFE_TOKEN_RE.match(cleaned) or ".." in cleaned:
        raise ValueError(f"Invalid {label} identifier for Parquet path: {value!r}")
    return cleaned


class DuckDBMarketStore:
    """Safe, lock-free Parquet storage queried via in-memory DuckDB."""

    def __init__(self, base_dir: str | Path | None = None) -> None:
        settings = get_settings()
        self.base_dir = Path(base_dir).resolve() if base_dir else settings.resolved_parquet_dir
        self.ohlcv_dir = self.base_dir / "ohlcv"
        self.ticks_dir = self.base_dir / "ticks"
        self.ohlcv_dir.mkdir(parents=True, exist_ok=True)
        self.ticks_dir.mkdir(parents=True, exist_ok=True)

    def ohlcv_path(self, symbol: str, timeframe: str, source: str = "SYNTHETIC_SEED_DATA") -> Path:
        sym = _validate_token(symbol.upper(), "symbol")
        tf = _validate_token(timeframe.upper(), "timeframe")
        src = _validate_token(source.upper(), "source")
        target = self.ohlcv_dir / src / sym / f"{tf}.parquet"
        return target

    def ticks_path(self, symbol: str, source: str = "BROKER_LIVE") -> Path:
        sym = _validate_token(symbol.upper(), "symbol")
        src = _validate_token(source.upper(), "source")
        return self.ticks_dir / src / f"{sym}.parquet"

    def _atomic_write_parquet(self, df: pd.DataFrame, target: Path) -> Path:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(".parquet.tmp")
        table = pa.Table.from_pandas(df, preserve_index=False)
        pq.write_table(table, tmp_path, compression="zstd")
        os.replace(tmp_path, target)
        return target

    def write_ohlcv(
        self,
        symbol: str,
        timeframe: str,
        data: pd.DataFrame | list[dict[str, Any]],
        source: str = "SYNTHETIC_SEED_DATA",
        merge_existing: bool = True,
    ) -> Path:
        """Persist normalized OHLCV rows deduplicated and sorted by timestamp_utc."""
        df = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
        if df.empty:
            raise ValueError("Cannot write empty OHLCV dataset")

        required = {"timestamp_utc", "open", "high", "low", "close"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(f"Missing required OHLCV columns: {sorted(missing)}")

        df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        if "volume" not in df.columns:
            df["volume"] = 0.0
        if "spread_points" not in df.columns:
            df["spread_points"] = 0.0
        df["symbol"] = symbol.upper()
        df["timeframe"] = timeframe.upper()
        df["source"] = source.upper()

        target = self.ohlcv_path(symbol, timeframe, source)
        if merge_existing and target.exists():
            existing = pd.read_parquet(target)
            existing["timestamp_utc"] = pd.to_datetime(existing["timestamp_utc"], utc=True)
            df = pd.concat([existing, df], ignore_index=True)

        df = (
            df.drop_duplicates(subset=["timestamp_utc"], keep="last")
            .sort_values("timestamp_utc")
            .reset_index(drop=True)
        )
        return self._atomic_write_parquet(df, target)

    def read_ohlcv(
        self,
        symbol: str,
        timeframe: str,
        source: str = "SYNTHETIC_SEED_DATA",
        start_time_utc: datetime | None = None,
        end_time_utc: datetime | None = None,
        limit: int | None = None,
    ) -> pd.DataFrame:
        """Query OHLCV Parquet dataset via in-memory DuckDB with zero lock contention."""
        target = self.ohlcv_path(symbol, timeframe, source)
        if not target.exists():
            return pd.DataFrame(
                columns=[
                    "timestamp_utc",
                    "open",
                    "high",
                    "low",
                    "close",
                    "volume",
                    "spread_points",
                    "symbol",
                    "timeframe",
                    "source",
                ]
            )

        clauses: list[str] = []
        params: list[Any] = [str(target)]
        if start_time_utc is not None:
            clauses.append("timestamp_utc >= ?")
            params.append(start_time_utc)
        if end_time_utc is not None:
            clauses.append("timestamp_utc <= ?")
            params.append(end_time_utc)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM read_parquet(?) {where_sql} ORDER BY timestamp_utc ASC"
        if limit is not None and limit > 0:
            sql += f" LIMIT {int(limit)}"

        conn = duckdb.connect(database=":memory:")
        try:
            df = conn.execute(sql, params).df()
        finally:
            conn.close()
        if not df.empty and "timestamp_utc" in df.columns:
            df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        return df

    def write_ticks(
        self,
        symbol: str,
        data: pd.DataFrame | list[dict[str, Any]],
        source: str = "BROKER_LIVE",
        merge_existing: bool = True,
    ) -> Path:
        """Persist tick rows sorted ascending by timestamp_utc."""
        df = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
        if df.empty:
            raise ValueError("Cannot write empty tick dataset")

        required = {"timestamp_utc", "bid", "ask"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(f"Missing required tick columns: {sorted(missing)}")

        df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        if "volume" not in df.columns:
            df["volume"] = 0.0
        df["symbol"] = symbol.upper()
        df["source"] = source.upper()

        target = self.ticks_path(symbol, source)
        if merge_existing and target.exists():
            existing = pd.read_parquet(target)
            existing["timestamp_utc"] = pd.to_datetime(existing["timestamp_utc"], utc=True)
            df = pd.concat([existing, df], ignore_index=True)

        df = (
            df.drop_duplicates(subset=["timestamp_utc", "bid", "ask"], keep="last")
            .sort_values("timestamp_utc")
            .reset_index(drop=True)
        )
        return self._atomic_write_parquet(df, target)

    def read_ticks(
        self,
        symbol: str,
        source: str = "BROKER_LIVE",
        start_time_utc: datetime | None = None,
        end_time_utc: datetime | None = None,
        limit: int | None = None,
    ) -> pd.DataFrame:
        """Query tick Parquet dataset via in-memory DuckDB."""
        target = self.ticks_path(symbol, source)
        if not target.exists():
            return pd.DataFrame(columns=["timestamp_utc", "bid", "ask", "volume", "symbol", "source"])

        clauses: list[str] = []
        params: list[Any] = [str(target)]
        if start_time_utc is not None:
            clauses.append("timestamp_utc >= ?")
            params.append(start_time_utc)
        if end_time_utc is not None:
            clauses.append("timestamp_utc <= ?")
            params.append(end_time_utc)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM read_parquet(?) {where_sql} ORDER BY timestamp_utc ASC"
        if limit is not None and limit > 0:
            sql += f" LIMIT {int(limit)}"

        conn = duckdb.connect(database=":memory:")
        try:
            df = conn.execute(sql, params).df()
        finally:
            conn.close()
        if not df.empty and "timestamp_utc" in df.columns:
            df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        return df

    def list_datasets(self) -> list[dict[str, Any]]:
        """List available OHLCV and tick Parquet files with sizes and row counts."""
        results: list[dict[str, Any]] = []
        for kind, root in (("ohlcv", self.ohlcv_dir), ("ticks", self.ticks_dir)):
            if not root.exists():
                continue
            for file_path in sorted(root.rglob("*.parquet")):
                rel = file_path.relative_to(root).parts
                row_count = 0
                try:
                    row_count = pq.read_metadata(file_path).num_rows
                except Exception:
                    row_count = 0
                results.append(
                    {
                        "kind": kind,
                        "path": str(file_path),
                        "relative_parts": list(rel),
                        "size_bytes": file_path.stat().st_size,
                        "row_count": row_count,
                    }
                )
        return results
