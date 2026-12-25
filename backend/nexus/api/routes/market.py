"""Market data, OHLCV candles, snapshots, calendar, intelligence, and scanners."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from nexus.api.deps import NexusRuntime, get_runtime
from nexus.brokers.simulated import default_symbol_specs
from nexus.db.session import get_db
from nexus.engines.market_data import MarketDataError
from nexus.schemas.common import Timeframe, utc_now

router = APIRouter(tags=["market", "scanner"])


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _parse_timeframe(raw: str | Timeframe) -> Timeframe:
    if isinstance(raw, Timeframe):
        return raw
    try:
        return Timeframe(raw.strip().upper())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported timeframe: {raw}",
        ) from exc


@router.get("/market/symbols")
def get_market_symbols(runtime: NexusRuntime = Depends(get_runtime)) -> list[dict[str, Any]]:
    specs = default_symbol_specs()
    items = []
    for sym in sorted(specs.keys()):
        try:
            spec = runtime.market_data_engine.get_symbol_spec(sym)
        except Exception:
            spec = specs[sym]
        items.append(spec.model_dump(mode="json"))
    return items


def _load_candles(
    runtime: NexusRuntime,
    symbol: str,
    timeframe: str,
    limit: int,
    start_utc: str | None,
    end_utc: str | None,
) -> list[dict[str, Any]]:
    tf = _parse_timeframe(timeframe)
    sym = symbol.strip().upper()
    try:
        start_dt = _parse_iso_dt(start_utc)
        end_dt = _parse_iso_dt(end_utc)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid ISO timestamp: {exc}",
        ) from exc

    try:
        df = runtime.market_data_engine.get_ohlcv(
            symbol=sym,
            timeframe=tf,
            limit=limit,
            start_utc=start_dt,
            end_utc=end_dt,
            closed_only=True,
            raise_if_missing=True,
        )
        candles = runtime.market_data_engine.df_to_candles(df, sym, tf)
        return [c.model_dump(mode="json") for c in candles]
    except MarketDataError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.to_dict()["message"],
        ) from exc


@router.get("/market/candles")
def get_market_candles(
    symbol: str = Query(default="EURUSD"),
    timeframe: str = Query(default="M15"),
    limit: int = Query(default=300, ge=1, le=5000),
    start_utc: str | None = Query(default=None),
    end_utc: str | None = Query(default=None),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    return _load_candles(runtime, symbol, timeframe, limit, start_utc, end_utc)


@router.get("/market/ohlcv")
def get_market_ohlcv_alias(
    symbol: str = Query(default="EURUSD"),
    timeframe: str = Query(default="M15"),
    limit: int = Query(default=300, ge=1, le=5000),
    start_utc: str | None = Query(default=None),
    end_utc: str | None = Query(default=None),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    return _load_candles(runtime, symbol, timeframe, limit, start_utc, end_utc)


@router.get("/market/snapshot")
def get_market_snapshot(
    symbol: str = Query(default="EURUSD"),
    timeframe: str = Query(default="M15"),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    tf = _parse_timeframe(timeframe)
    sym = symbol.strip().upper()
    try:
        snap = runtime.market_data_engine.create_snapshot(sym, tf, raise_on_stale=False)
        return snap.model_dump(mode="json")
    except MarketDataError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/market/calendar")
def get_market_calendar(
    symbol: str | None = Query(default=None),
    min_impact: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    currencies = None
    if symbol:
        from nexus.engines.economic_calendar import extract_symbol_currencies

        currencies = extract_symbol_currencies(symbol)
    impact = min_impact.upper().strip() if min_impact else "LOW"
    if impact not in ("LOW", "MEDIUM", "HIGH"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid min_impact: {min_impact}")
    events = runtime.economic_calendar.get_events(
        currencies=currencies,
        min_impact=impact,  # type: ignore[arg-type]
        include_upcoming=True,
    )
    return [ev.model_dump(mode="json") for ev in events[:limit]]


@router.get("/market/intelligence")
async def get_market_intelligence(
    symbol: str = Query(default="EURUSD"),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    sym = symbol.strip().upper()
    events = runtime.economic_calendar.get_events(include_upcoming=True)
    macro = await runtime.fundamental_engine.summarize(sym, events=events)
    sentiment = await runtime.sentiment_engine.assess(sym, headlines=None)
    freshness = runtime.economic_calendar.get_freshness_status()
    session_ctx = runtime.session_engine.get_session_context(utc_now())
    def _to_json(obj: Any) -> Any:
        if hasattr(obj, "model_dump"):
            return obj.model_dump(mode="json")
        if hasattr(obj, "__dataclass_fields__"):
            import dataclasses, json as _json

            return _json.loads(_json.dumps(dataclasses.asdict(obj), default=str))
        return obj

    return {
        "symbol": sym,
        "generated_at_utc": utc_now().isoformat(),
        "data_warning": "Economic calendar uses SYNTHETIC_SEED_DATA unless live feed is configured.",
        "calendar_freshness": freshness,
        "session": _to_json(session_ctx),
        "fundamental": _to_json(macro),
        "sentiment": _to_json(sentiment),
    }


@router.get("/scanner/market")
def scan_market(
    symbols: str | None = Query(default=None),
    timeframe: str = Query(default="M15"),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    tf = _parse_timeframe(timeframe)
    if symbols:
        sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    else:
        sym_list = sorted(default_symbol_specs().keys())

    results: list[dict[str, Any]] = []
    for sym in sym_list:
        try:
            df = runtime.market_data_engine.get_ohlcv(sym, tf, limit=250, closed_only=True, raise_if_missing=True)
            ind_df = runtime.indicator_engine.compute_all(df)
            summary = runtime.indicator_engine.latest_summary(df, ind_df)
            snap = runtime.market_data_engine.create_snapshot(sym, tf, raise_on_stale=False)
            results.append(
                {
                    "symbol": sym,
                    "timeframe": tf.value,
                    "mid": snap.mid,
                    "bid": snap.bid,
                    "ask": snap.ask,
                    "spread_points": snap.spread_points,
                    "regime": snap.regime,
                    "volatility_state": snap.volatility_state,
                    "is_stale": snap.is_stale,
                    "source": snap.source.value,
                    "indicators": summary,
                }
            )
        except Exception as exc:
            results.append(
                {
                    "symbol": sym,
                    "timeframe": tf.value,
                    "status": "UNAVAILABLE",
                    "error": str(exc),
                }
            )
    return results


@router.get("/scanner/ict-smc")
def scan_ict_smc(
    symbol: str = Query(default="EURUSD"),
    timeframe: str = Query(default="H1"),
    limit: int = Query(default=250, ge=30, le=1000),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    tf = _parse_timeframe(timeframe)
    sym = symbol.strip().upper()
    try:
        df = runtime.market_data_engine.get_ohlcv(sym, tf, limit=limit, closed_only=True, raise_if_missing=True)
    except MarketDataError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    candles = runtime.market_data_engine.df_to_candles(df, sym, tf)
    ind_df = runtime.indicator_engine.compute_all(df)
    ind_overlays = runtime.indicator_engine.to_chart_overlays(
        df, sym, tf, indicators_df=ind_df, max_points=120
    )
    ict_res = runtime.ict_smc_engine.analyze(df, timeframe=tf)
    ict_overlays = runtime.ict_smc_engine.to_chart_overlays(ict_res, sym, tf, max_per_type=25)
    pa_res = runtime.price_action_engine.analyze(df, timeframe=tf)
    pa_overlays = runtime.price_action_engine.to_chart_overlays(pa_res, sym, tf, min_touches=2)

    all_overlays = [
        *[o.model_dump(mode="json") for o in ict_overlays],
        *[o.model_dump(mode="json") for o in pa_overlays[:15]],
        *[o.model_dump(mode="json") for o in ind_overlays[:20]],
    ]
    regime = runtime.ict_smc_engine.classify_regime(df)
    data_source = runtime.market_data_engine.get_data_source(sym, tf)
    return {
        "symbol": sym,
        "timeframe": tf.value,
        "data_source": data_source.value if hasattr(data_source, "value") else str(data_source),
        "regime": regime,
        "candles": [c.model_dump(mode="json") for c in candles],
        "overlays": all_overlays,
        "counts": {
            "candles": len(candles),
            "overlays": len(all_overlays),
            "bullish_fvgs": len(ict_res.bullish_fvgs),
            "bearish_fvgs": len(ict_res.bearish_fvgs),
            "order_blocks": len(getattr(ict_res, "order_blocks", [])),
        },
        "generated_at_utc": utc_now().isoformat(),
    }
