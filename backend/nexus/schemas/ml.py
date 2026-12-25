"""Machine learning training, model registry, inference, and drift schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.schemas.common import DataSourceType, NexusSchema, Timeframe, utc_now


class MLTrainRequest(NexusSchema):
    model_name: str
    model_type: Literal["LOGISTIC_REGRESSION", "RANDOM_FOREST", "XGBOOST", "GRADIENT_BOOSTING"] = (
        "XGBOOST"
    )
    symbol: str = "EURUSD"
    timeframe: Timeframe = Timeframe.M15
    target_horizon_bars: int = Field(default=8, ge=1, le=200)
    dataset_source: DataSourceType = DataSourceType.SYNTHETIC_SEED_DATA
    feature_columns: list[str] = Field(default_factory=list)
    hyperparameters: dict[str, Any] = Field(default_factory=dict)
    n_splits: int = Field(default=5, ge=2, le=10)
    embargo_bars: int = Field(default=5, ge=0, le=200)
    random_seed: int = 42


class MLModelRecord(NexusSchema):
    model_id: str
    model_name: str
    version: str
    model_type: str
    symbol: str
    timeframe: Timeframe
    status: Literal["TRAINED", "VALIDATED", "ACTIVE", "ARCHIVED", "FAILED"] = "TRAINED"
    dataset_source: DataSourceType = DataSourceType.SYNTHETIC_SEED_DATA
    artifact_path: str | None = None
    feature_columns: list[str] = Field(default_factory=list)
    train_metrics: dict[str, float] = Field(default_factory=dict)
    validation_metrics: dict[str, float] = Field(default_factory=dict)
    hyperparameters: dict[str, Any] = Field(default_factory=dict)
    leakage_checked: bool = True
    created_at: datetime = Field(default_factory=utc_now)


class MLPrediction(NexusSchema):
    prediction_id: str
    model_id: str
    symbol: str
    timeframe: Timeframe
    timestamp_utc: datetime = Field(default_factory=utc_now)
    predicted_class: int
    probability_up: float = Field(ge=0.0, le=1.0)
    probability_down: float = Field(ge=0.0, le=1.0)
    confidence: float = Field(ge=0.0, le=1.0)
    feature_snapshot: dict[str, float] = Field(default_factory=dict)
    is_baseline_only: bool = True


class MLDriftReport(NexusSchema):
    report_id: str
    model_id: str
    symbol: str
    evaluated_at: datetime = Field(default_factory=utc_now)
    psi_score: float = Field(ge=0.0)
    ks_statistic: float | None = Field(default=None, ge=0.0, le=1.0)
    feature_drifts: dict[str, float] = Field(default_factory=dict)
    drift_detected: bool = False
    severity: Literal["LOW", "MODERATE", "HIGH"] = "LOW"
    recommendation: str = "No retraining required."
