"""Experimental ML Hybrid strategy combining base technical signal with calibrated MLPrediction."""

from __future__ import annotations

from typing import Any, ClassVar

from nexus.schemas.common import OrderSide, StrategyStatus
from nexus.schemas.trading import PositionInfo, TradeProposal
from nexus.strategies.base import (
    MTF_INTRADAY,
    BaseStrategy,
    StrategyContext,
    default_evidence,
    ensure_utc,
    make_proposal_id,
)
from nexus.strategies.ema_trend import EMATrendFollowingStrategy


class MLHybridStrategy(BaseStrategy):
    """Combines causal trend/structure signal with an explicit ``MLPrediction`` probability gate.

    SAFETY INVARIANT: NEVER invents, defaults, or simulates an ML probability.
    Returns ``None`` whenever ``context.ml_prediction`` is absent, stale/future-dated,
    for a different symbol, or below configured probability/confidence thresholds.
    """

    strategy_id: ClassVar[str] = "ml_hybrid"
    display_name: ClassVar[str] = "ML Hybrid (Trend + Probability Filter)"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Gates deterministic EMA trend-following proposals with an external calibrated "
        "MLPrediction probability and confidence threshold. Returns None when no valid "
        "ML prediction is attached (never fabricates probabilities)."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Valid base trend signal from EMATrendFollowingStrategy.",
        "context.ml_prediction is present, matches symbol, and has timestamp_utc <= as_of_utc.",
        "Directional probability >= prob_threshold and confidence >= min_confidence.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = (
        "Inherits base trend structural/ATR stop, >= 2.0 RR target, and EMA reversal exit.",
    )
    invalidation_rules: ClassVar[tuple[str, ...]] = (
        "Missing ML prediction, mismatched symbol, future timestamp, or probability below threshold.",
    )
    regime_requirements: ClassVar[tuple[str, ...]] = ("TRENDING_UP", "TRENDING_DOWN")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP", "ASIA")
    default_params: ClassVar[dict[str, Any]] = {
        "prob_threshold": 0.60,
        "min_confidence": 0.55,
        "allow_baseline_model": True,
        "max_spread_points": 25.0,
        "min_rr": 2.0,
    }

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        self._base = EMATrendFollowingStrategy()
        super().__init__(params=params)

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        pred = context.ml_prediction
        if pred is None:
            # Never fabricate or approximate an ML probability.
            return None

        if pred.symbol.strip().upper() != context.symbol:
            return None
        if ensure_utc(pred.timestamp_utc) > context.as_of_utc:
            # Reject future-dated predictions to maintain strict causality.
            return None
        if not bool(self._params["allow_baseline_model"]) and pred.is_baseline_only:
            return None
        if not self.check_spread_allowed(context):
            return None

        base_proposal = self._base.evaluate(context)
        if base_proposal is None:
            return None

        p_thresh = float(self._params["prob_threshold"])
        c_thresh = float(self._params["min_confidence"])
        if float(pred.confidence) < c_thresh:
            return None

        directional_prob = (
            float(pred.probability_up)
            if base_proposal.side == OrderSide.BUY
            else float(pred.probability_down)
        )
        if directional_prob < p_thresh:
            return None

        ml_evidence = default_evidence(
            "ML_INFERENCE",
            pred.timeframe,
            "ML_PROBABILITY_FILTER",
            (
                f"Model {pred.model_id} supports {base_proposal.side.value} "
                f"(p={directional_prob:.3f} >= {p_thresh:.2f}, conf={pred.confidence:.3f}, "
                f"baseline_only={pred.is_baseline_only})."
            ),
            confidence=directional_prob,
            data_ref=pred.prediction_id,
            metrics={
                "model_id": pred.model_id,
                "probability_up": round(float(pred.probability_up), 4),
                "probability_down": round(float(pred.probability_down), 4),
                "confidence": round(float(pred.confidence), 4),
                "threshold": p_thresh,
                "is_baseline_only": bool(pred.is_baseline_only),
            },
        )

        return base_proposal.model_copy(
            update={
                "proposal_id": make_proposal_id(
                    self.strategy_id,
                    context.symbol,
                    base_proposal.side,
                    context.as_of_utc,
                    base_proposal.proposed_entry,
                ),
                "strategy_id": self.strategy_id,
                "strategy_version": self.version,
                "evidence": [*base_proposal.evidence, ml_evidence],
            }
        )

    def check_exit(self, position: PositionInfo, context: StrategyContext) -> str | None:
        return self._base.check_exit(position, context)
