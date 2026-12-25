"""Machine learning model registry, training, inference, drift, promotion, and comparison routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nexus.api.deps import NexusRuntime, get_runtime, require_auth
from nexus.db.session import get_db
from nexus.engines.ml import MLEngineError, ModelNotFoundError
from nexus.schemas.common import Timeframe

router = APIRouter(prefix="/ml", tags=["ml"])


class MLTrainRequest(BaseModel):
    model_name: str = Field(default="eurusd_m15_rf", min_length=1, max_length=128)
    model_type: str = "random_forest"
    symbol: str = "EURUSD"
    timeframe: Timeframe = Timeframe.M15
    limit: int = Field(default=600, ge=120, le=5000)
    horizon_bars: int = Field(default=8, ge=1, le=200)
    tp_atr_mult: float = Field(default=2.0, gt=0.0)
    sl_atr_mult: float = Field(default=1.0, gt=0.0)
    hyperparameters: dict[str, Any] = Field(default_factory=dict)


class MLPredictRequest(BaseModel):
    symbol: str | None = None
    timeframe: Timeframe | None = None
    limit: int = Field(default=200, ge=50, le=2000)


class MLPromoteRequest(BaseModel):
    reason: str = "operator_promotion"


class MLCompareRequest(BaseModel):
    model_ids: list[str] = Field(min_length=1)


def _serialize_model_entry(entry: Any) -> dict[str, Any]:
    if isinstance(entry, dict):
        return dict(entry)
    if hasattr(entry, "to_dict"):
        return entry.to_dict()
    if hasattr(entry, "to_model_record"):
        return entry.to_model_record().model_dump(mode="json")
    if hasattr(entry, "model_dump"):
        return entry.model_dump(mode="json")
    raise TypeError(f"Unsupported ML model entry type: {type(entry).__name__}")


def _entry_model_id(entry: Any) -> str:
    if isinstance(entry, dict):
        return str(entry["model_id"])
    return str(entry.model_id)


@router.get("/models")
def list_ml_models(
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    entries = runtime.ml_engine.list_models(
        symbol=symbol.upper() if symbol else None,
        timeframe=timeframe.upper() if timeframe else None,
    )
    return [_serialize_model_entry(entry) for entry in entries]


@router.post("/train")
def train_ml_model(
    body: MLTrainRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    sym = body.symbol.strip().upper()
    try:
        df = runtime.market_data_engine.get_ohlcv(sym, body.timeframe, limit=body.limit, closed_only=True, raise_if_missing=True)
        entry = runtime.ml_engine.train_and_register(
            df,
            model_name=body.model_name,
            model_type=body.model_type,
            symbol=sym,
            timeframe=body.timeframe,
            horizon_bars=body.horizon_bars,
            tp_atr_mult=body.tp_atr_mult,
            sl_atr_mult=body.sl_atr_mult,
            hyperparameters=body.hyperparameters or None,
            db_session=db,
        )
        serialized = _serialize_model_entry(entry)
        runtime.audit.log(
            actor=actor,
            action="ml.model_trained",
            resource_type="ml_model",
            resource_id=_entry_model_id(entry),
            details={"symbol": sym, "timeframe": body.timeframe.value, "model_type": body.model_type},
        )
        return serialized
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/drift")
def get_ml_drift_overview(
    model_id: str | None = Query(default=None),
    limit: int = Query(default=250, ge=60, le=2000),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    if model_id:
        return get_ml_model_drift(model_id, limit=limit, runtime=runtime)
    models = runtime.ml_engine.list_models()
    if not models:
        return {"status": "NO_MODELS", "models_checked": 0, "drift_reports": []}
    reports = []
    for entry in models[:10]:
        entry_id = _entry_model_id(entry)
        try:
            meta = runtime.ml_engine.get_model_metadata(entry_id)
            sym = str(meta.get("symbol") or "EURUSD")
            tf = Timeframe(str(meta.get("timeframe") or "M15"))
            df = runtime.market_data_engine.get_ohlcv(sym, tf, limit=limit, closed_only=True, raise_if_missing=True)
            rep = runtime.ml_engine.detect_drift(entry_id, df, symbol=sym)
            reports.append({"model_id": entry_id, "report": rep.model_dump(mode="json") if hasattr(rep, "model_dump") else rep})
        except Exception as exc:
            reports.append({"model_id": entry_id, "error": str(exc)})
    return {"status": "OK", "models_checked": len(reports), "drift_reports": reports}


@router.post("/compare")
def compare_ml_models(
    body: MLCompareRequest,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    try:
        res = runtime.ml_engine.compare_models(body.model_ids)
        return res.model_dump(mode="json") if hasattr(res, "model_dump") else (res if isinstance(res, dict) else {"comparison": res})
    except MLEngineError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/models/{model_id}/predict")
def predict_ml_model(
    model_id: str,
    body: MLPredictRequest | None = None,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    try:
        meta = runtime.ml_engine.get_model_metadata(model_id)
    except ModelNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    sym = (body.symbol if body and body.symbol else str(meta.get("symbol") or "EURUSD")).upper()
    tf = body.timeframe if (body and body.timeframe) else Timeframe(str(meta.get("timeframe") or "M15"))
    limit = body.limit if body else 200
    try:
        df = runtime.market_data_engine.get_ohlcv(sym, tf, limit=limit, closed_only=True, raise_if_missing=True)
        pred_result = runtime.ml_engine.predict_with_metadata(model_id, df, symbol=sym)
        if isinstance(pred_result, tuple):
            pred, provenance = pred_result
            payload = pred.model_dump(mode="json") if hasattr(pred, "model_dump") else dict(pred)
            if isinstance(provenance, dict):
                payload["provenance"] = provenance
            return payload
        return pred_result.model_dump(mode="json") if hasattr(pred_result, "model_dump") else dict(pred_result)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/models/{model_id}/drift")
def get_ml_model_drift(
    model_id: str,
    limit: int = Query(default=250, ge=60, le=2000),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    try:
        meta = runtime.ml_engine.get_model_metadata(model_id)
    except ModelNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    sym = str(meta.get("symbol") or "EURUSD")
    tf = Timeframe(str(meta.get("timeframe") or "M15"))
    try:
        df = runtime.market_data_engine.get_ohlcv(sym, tf, limit=limit, closed_only=True, raise_if_missing=True)
        res = runtime.ml_engine.detect_drift(model_id, df, symbol=sym)
        return res.model_dump(mode="json") if hasattr(res, "model_dump") else dict(res)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/models/{model_id}/promote")
def promote_ml_model(
    model_id: str,
    body: MLPromoteRequest | None = None,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    reason = body.reason if body else "operator_promotion"
    try:
        entry = runtime.ml_engine.promote_model(model_id, approved_by=actor, reason=reason, db_session=db)
        serialized = _serialize_model_entry(entry)
        runtime.audit.log(
            actor=actor,
            action="ml.model_promoted",
            resource_type="ml_model",
            resource_id=model_id,
            details={"reason": reason},
        )
        return serialized
    except ModelNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MLEngineError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
