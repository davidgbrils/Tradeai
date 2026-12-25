"""Deterministic typed signal fusion engine (Agent B09 FUSION).

Aggregates validated ``SignalEvidence`` objects from multiple analytical engines
into a ``FusionDecision`` with:
- Separate ``bullish_evidence``, ``bearish_evidence``, and ``neutral_evidence``
- Factor-family correlation deduplication (geometric decay + per-family cap so
  e.g. 3 moving averages cannot triple-count TREND)
- Explicit ``is_calibrated_probability`` honesty flag (``False`` unless a
  calibrated ML model probability is explicitly supplied)
- Optional structured ``TradeProposal`` (all 17 fields, ``PENDING`` for AEGIS)

SAFETY INVARIANT: This engine NEVER parses natural-language LLM text into a
trade order or proposal. Only strictly typed ``SignalEvidence`` objects with
validated numeric fields are accepted.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Sequence

from pydantic import Field

from nexus.engines.indicators import INDICATOR_FAMILIES
from nexus.schemas.common import AccountMode, NexusSchema, OrderSide, SignalAction, utc_now
from nexus.schemas.trading import SignalEvidence, TradeProposal

UTC = timezone.utc

_BULLISH_TOKENS = frozenset({"BUY", "BULLISH", "LONG"})
_BEARISH_TOKENS = frozenset({"SELL", "BEARISH", "SHORT"})
_NEUTRAL_TOKENS = frozenset({"NEUTRAL", "HOLD", "NO_TRADE", "FLAT"})

_KNOWN_FAMILIES = frozenset(
    {
        "TREND",
        "MOMENTUM",
        "VOLATILITY",
        "VOLUME",
        "STRUCTURE",
        "LIQUIDITY",
        "PRICE_ACTION",
        "SESSION",
        "ML",
        "MACRO",
        "OTHER",
    }
)


def _is_real_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _extract_direction(evidence: SignalEvidence) -> Literal[-1, 0, 1]:
    """Determine direction strictly from structured metrics or signal_type token.

    NEVER inspects ``evidence.summary`` prose.
    """
    metrics = evidence.metrics

    dir_raw = metrics.get("direction")
    if isinstance(dir_raw, str):
        tok = dir_raw.strip().upper()
        if tok in _BULLISH_TOKENS:
            return 1
        if tok in _BEARISH_TOKENS:
            return -1
        if tok in _NEUTRAL_TOKENS:
            return 0

    for num_key in ("score", "bias"):
        num_raw = metrics.get(num_key)
        if _is_real_number(num_raw):
            fval = float(num_raw)
            if fval > 0.0:
                return 1
            if fval < 0.0:
                return -1
            return 0

    sig_upper = evidence.signal_type.strip().upper()
    tokens = [t for t in sig_upper.replace("-", "_").split("_") if t]
    has_bull = any(t in _BULLISH_TOKENS for t in tokens)
    has_bear = any(t in _BEARISH_TOKENS for t in tokens)
    if has_bull and not has_bear:
        return 1
    if has_bear and not has_bull:
        return -1
    return 0


_INDICATOR_TOKEN_FAMILIES: dict[str, str] = {
    k.upper(): v for k, v in INDICATOR_FAMILIES.items()
}

_SIGNAL_FAMILY_TOKENS: tuple[tuple[frozenset[str], str], ...] = (
    (frozenset({"EMA", "SMA", "ADX", "PLUS", "MINUS", "DI", "TREND", "MA"}), "TREND"),
    (frozenset({"RSI", "MACD", "STOCH", "STOCHASTIC", "MOMENTUM"}), "MOMENTUM"),
    (frozenset({"ATR", "BB", "BOLLINGER", "VOLATILITY"}), "VOLATILITY"),
    (frozenset({"VWAP", "VOLUME", "OBV"}), "VOLUME"),
    (frozenset({"BOS", "CHOCH", "MSS", "FVG", "IFVG", "OB", "ORDERBLOCK", "BREAKER", "MITIGATION", "OTE", "STRUCTURE"}), "STRUCTURE"),
    (frozenset({"SWEEP", "LIQUIDITY", "EQH", "EQL", "BSL", "SSL", "PDH", "PDL", "PWH", "PWL"}), "LIQUIDITY"),
    (frozenset({"ENGULFING", "HAMMER", "SHOOTING", "PINBAR", "INSIDE", "BREAKOUT", "RETEST", "SR", "SUPPORT", "RESISTANCE", "CANDLE"}), "PRICE_ACTION"),
    (frozenset({"SESSION", "KILLZONE", "SILVER", "BULLET", "PO3"}), "SESSION"),
    (frozenset({"ML", "XGB", "XGBOOST"}), "ML"),
    (frozenset({"NEWS", "MACRO", "CALENDAR", "EVENT"}), "MACRO"),
)

_SIGNAL_FAMILY_SUBSTRINGS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("ORDER_BLOCK",), "STRUCTURE"),
    (("SHOOTING_STAR", "INSIDE_BAR", "PRICE_ACTION"), "PRICE_ACTION"),
    (("KILL_ZONE", "SILVER_BULLET"), "SESSION"),
    (("MODEL_PROB",), "ML"),
)


def _extract_factor_family(evidence: SignalEvidence) -> str:
    """Resolve canonical factor family strictly from structured metadata/type."""
    metrics = evidence.metrics

    for fam_key in ("factor_family", "indicator_family"):
        raw = metrics.get(fam_key)
        if isinstance(raw, str):
            fam = raw.strip().upper()
            if fam in _KNOWN_FAMILIES:
                return fam

    ind_raw = metrics.get("indicator")
    if isinstance(ind_raw, str):
        ind_key = ind_raw.strip().lower()
        if ind_key in INDICATOR_FAMILIES:
            return INDICATOR_FAMILIES[ind_key]
        ind_tokens = set(ind_key.upper().replace("-", "_").split("_"))
        for fam_tokens, fam in _SIGNAL_FAMILY_TOKENS:
            if ind_tokens & fam_tokens:
                return fam

    sig_norm = evidence.signal_type.strip().upper().replace("-", "_")
    if sig_norm in _INDICATOR_TOKEN_FAMILIES:
        return _INDICATOR_TOKEN_FAMILIES[sig_norm]
    for phrases, fam in _SIGNAL_FAMILY_SUBSTRINGS:
        if any(phrase in sig_norm for phrase in phrases):
            return fam
    sig_tokens = [t for t in sig_norm.split("_") if t]
    for ind_name, fam in _INDICATOR_TOKEN_FAMILIES.items():
        if ind_name == sig_norm or ind_name in sig_tokens:
            return fam
    sig_token_set = set(sig_tokens)
    for fam_tokens, fam in _SIGNAL_FAMILY_TOKENS:
        if sig_token_set & fam_tokens:
            return fam
    # Handle numbered prefixes like EMA9, SMA20, RSI14, ATR14, ADX14.
    for tok in sig_tokens:
        alpha_prefix = tok.rstrip("0123456789")
        if alpha_prefix in _INDICATOR_TOKEN_FAMILIES:
            return _INDICATOR_TOKEN_FAMILIES[alpha_prefix]

    return "OTHER"


class DeduplicatedGroupInfo(NexusSchema):
    factor_family: str
    raw_count: int = Field(ge=0)
    bullish_count: int = Field(ge=0)
    bearish_count: int = Field(ge=0)
    bullish_raw_weight: float = Field(ge=0.0)
    bullish_effective_weight: float = Field(ge=0.0)
    bearish_raw_weight: float = Field(ge=0.0)
    bearish_effective_weight: float = Field(ge=0.0)
    decay_factor: float = Field(ge=0.0, le=1.0)
    family_cap: float = Field(gt=0.0)
    was_deduplicated: bool
    sources: list[str] = Field(default_factory=list)


class ProposalParams(NexusSchema):
    """Typed numeric parameters for constructing an optional ``TradeProposal``."""

    proposal_id: str | None = None
    strategy_id: str
    strategy_version: str = "1.0.0"
    symbol: str
    entry_type: Literal["MARKET", "LIMIT", "STOP"] = "MARKET"
    proposed_entry: float = Field(gt=0.0)
    stop_loss: float = Field(gt=0.0)
    take_profit: float = Field(gt=0.0)
    estimated_costs: float = Field(default=0.0, ge=0.0)
    market_snapshot_id: str
    invalidation_condition: str
    expiration_time: datetime | None = None
    expiration_minutes: int = Field(default=60, ge=1)
    execution_mode: AccountMode = AccountMode.BACKTEST


class FusionDecision(NexusSchema):
    """Canonical structured decision emitted by ``SignalFusionEngine`` (B09 FUSION)."""

    agent: str = "B09_FUSION"
    action: SignalAction
    composite_score: float = Field(ge=-1.0, le=1.0)
    is_calibrated_probability: bool = False
    calibrated_probability: float | None = Field(default=None, ge=0.0, le=1.0)
    calibrated_model_id: str | None = None
    bullish_score: float = Field(ge=0.0, le=1.0)
    bearish_score: float = Field(ge=0.0, le=1.0)
    raw_bullish_weight: float = Field(ge=0.0)
    raw_bearish_weight: float = Field(ge=0.0)
    deduplicated_bullish_weight: float = Field(ge=0.0)
    deduplicated_bearish_weight: float = Field(ge=0.0)
    bullish_evidence: list[SignalEvidence] = Field(default_factory=list)
    bearish_evidence: list[SignalEvidence] = Field(default_factory=list)
    neutral_evidence: list[SignalEvidence] = Field(default_factory=list)
    correlated_groups_deduplicated: dict[str, DeduplicatedGroupInfo] = Field(
        default_factory=dict
    )
    reasons: list[str] = Field(default_factory=list)
    proposal: TradeProposal | None = None
    decided_at: datetime = Field(default_factory=utc_now)


class SignalFusionEngine:
    """Deterministic multi-evidence fusion engine with correlation deduplication."""

    AGENT_ID: str = "B09_FUSION"

    def __init__(
        self,
        family_decay: float = 0.5,
        family_max_cap: float = 1.0,
        min_composite_score: float = 0.25,
        min_dominant_ratio: float = 1.35,
        conflict_threshold: float = 0.45,
        min_norm_weight: float = 2.0,
        min_rr: float = 2.0,
        agent_weights: dict[str, float] | None = None,
    ) -> None:
        if not (0.0 <= family_decay <= 1.0):
            raise ValueError(f"family_decay must be in [0.0, 1.0], got {family_decay!r}")
        if family_max_cap <= 0.0:
            raise ValueError(f"family_max_cap must be > 0, got {family_max_cap!r}")
        if not (0.0 < min_composite_score <= 1.0):
            raise ValueError(
                f"min_composite_score must be in (0.0, 1.0], got {min_composite_score!r}"
            )
        if min_dominant_ratio < 1.0:
            raise ValueError(f"min_dominant_ratio must be >= 1.0, got {min_dominant_ratio!r}")
        if min_norm_weight <= 0.0:
            raise ValueError(f"min_norm_weight must be > 0, got {min_norm_weight!r}")
        if min_rr <= 0.0:
            raise ValueError(f"min_rr must be > 0, got {min_rr!r}")

        self.family_decay = family_decay
        self.family_max_cap = family_max_cap
        self.min_composite_score = min_composite_score
        self.min_dominant_ratio = min_dominant_ratio
        self.conflict_threshold = conflict_threshold
        self.min_norm_weight = min_norm_weight
        self.min_rr = min_rr
        self.agent_weights: dict[str, float] = {
            k.upper(): float(v) for k, v in (agent_weights or {}).items()
        }

    def _effective_item_weight(self, evidence: SignalEvidence) -> float:
        agent_mult = self.agent_weights.get(evidence.source_agent.upper(), 1.0)
        if agent_mult < 0.0 or not math.isfinite(agent_mult):
            raise ValueError(
                f"Invalid agent weight {agent_mult!r} for {evidence.source_agent!r}"
            )
        return float(evidence.confidence) * agent_mult

    def _deduplicate_side(self, weights: list[float]) -> tuple[float, float]:
        """Apply geometric decay and per-family cap to sorted weights on one side."""
        if not weights:
            return 0.0, 0.0
        sorted_w = sorted(weights, reverse=True)
        raw_sum = sum(sorted_w)
        decayed = sum(w * (self.family_decay**rank) for rank, w in enumerate(sorted_w))
        capped = min(self.family_max_cap, decayed)
        return raw_sum, capped

    @staticmethod
    def _resolve_calibrated_ml(
        evidences: list[SignalEvidence],
        calibrated_ml_probability: float | None,
        calibrated_model_id: str | None,
    ) -> tuple[bool, float | None, str | None]:
        if calibrated_ml_probability is not None:
            if not _is_real_number(calibrated_ml_probability):
                raise ValueError("calibrated_ml_probability must be a finite float in [0, 1]")
            prob = float(calibrated_ml_probability)
            if not (0.0 <= prob <= 1.0):
                raise ValueError(
                    f"calibrated_ml_probability must be in [0.0, 1.0], got {prob!r}"
                )
            model_id = (calibrated_model_id or "").strip()
            if not model_id:
                raise ValueError(
                    "calibrated_model_id is required when calibrated_ml_probability is supplied"
                )
            return True, prob, model_id

        # Only accept explicitly flagged calibrated probability inside structured evidence metrics.
        for ev in evidences:
            m = ev.metrics
            if m.get("is_calibrated_probability") is True:
                p_raw = m.get("calibrated_probability")
                mod_raw = m.get("model_id")
                if (
                    _is_real_number(p_raw)
                    and 0.0 <= float(p_raw) <= 1.0
                    and isinstance(mod_raw, str)
                    and mod_raw.strip()
                ):
                    return True, float(p_raw), mod_raw.strip()

        return False, None, None

    def _build_proposal(
        self,
        action: SignalAction,
        params: ProposalParams,
        evidence: list[SignalEvidence],
        now_utc: datetime,
    ) -> tuple[TradeProposal | None, str | None]:
        side = OrderSide.BUY if action == SignalAction.BUY else OrderSide.SELL
        entry = params.proposed_entry
        sl = params.stop_loss
        tp = params.take_profit

        if side == OrderSide.BUY:
            if not (sl < entry < tp):
                return None, "INVALID_BUY_SL_TP_GEOMETRY"
        else:
            if not (tp < entry < sl):
                return None, "INVALID_SELL_SL_TP_GEOMETRY"

        risk_dist = abs(entry - sl)
        reward_dist = abs(tp - entry)
        if risk_dist <= 0.0:
            return None, "ZERO_STOP_DISTANCE"
        planned_rr = reward_dist / risk_dist
        if planned_rr < self.min_rr:
            return None, f"PLANNED_RR_BELOW_MIN({planned_rr:.2f}<{self.min_rr:.2f})"

        expiration = (
            _ensure_utc(params.expiration_time)
            if params.expiration_time is not None
            else now_utc + timedelta(minutes=params.expiration_minutes)
        )
        proposal = TradeProposal(
            proposal_id=params.proposal_id or f"prop_{uuid.uuid4().hex[:12]}",
            strategy_id=params.strategy_id,
            strategy_version=params.strategy_version,
            symbol=params.symbol,
            side=side,
            entry_type=params.entry_type,
            proposed_entry=entry,
            stop_loss=sl,
            take_profit=tp,
            planned_rr=round(planned_rr, 6),
            estimated_costs=params.estimated_costs,
            market_snapshot_id=params.market_snapshot_id,
            evidence=list(evidence),
            invalidation_condition=params.invalidation_condition,
            expiration_time=expiration,
            risk_approval_status="PENDING",
            execution_mode=params.execution_mode,
        )
        return proposal, None

    def fuse(
        self,
        evidences: Sequence[SignalEvidence],
        *,
        proposal_params: ProposalParams | None = None,
        calibrated_ml_probability: float | None = None,
        calibrated_model_id: str | None = None,
        decided_at: datetime | None = None,
    ) -> FusionDecision:
        """Fuse typed ``SignalEvidence`` objects into a deterministic ``FusionDecision``.

        Raises ``TypeError`` if ``evidences`` is raw text or contains any non-
        ``SignalEvidence`` element (natural-language LLM output is strictly rejected).
        """
        if isinstance(evidences, (str, bytes)):
            raise TypeError(
                "SignalFusionEngine rejects natural-language text; pass Sequence[SignalEvidence]"
            )

        validated: list[SignalEvidence] = []
        for idx, item in enumerate(evidences):
            if not isinstance(item, SignalEvidence):
                raise TypeError(
                    f"evidences[{idx}] must be a SignalEvidence instance, got {type(item).__name__}. "
                    "Natural-language LLM text cannot be parsed into trade proposals."
                )
            validated.append(item)

        now_utc = _ensure_utc(decided_at) if decided_at is not None else utc_now()

        bullish_evidence: list[SignalEvidence] = []
        bearish_evidence: list[SignalEvidence] = []
        neutral_evidence: list[SignalEvidence] = []

        family_bull_weights: dict[str, list[float]] = {}
        family_bear_weights: dict[str, list[float]] = {}
        family_sources: dict[str, list[str]] = {}

        for ev in validated:
            direction = _extract_direction(ev)
            family = _extract_factor_family(ev)
            w = self._effective_item_weight(ev)
            source_label = f"{ev.source_agent}:{ev.signal_type}"

            if direction == 1:
                bullish_evidence.append(ev)
                family_bull_weights.setdefault(family, []).append(w)
                family_sources.setdefault(family, []).append(source_label)
            elif direction == -1:
                bearish_evidence.append(ev)
                family_bear_weights.setdefault(family, []).append(w)
                family_sources.setdefault(family, []).append(source_label)
            else:
                neutral_evidence.append(ev)

        all_families = sorted(set(family_bull_weights) | set(family_bear_weights))
        dedup_groups: dict[str, DeduplicatedGroupInfo] = {}

        raw_bull_total = 0.0
        raw_bear_total = 0.0
        eff_bull_total = 0.0
        eff_bear_total = 0.0

        for fam in all_families:
            b_weights = family_bull_weights.get(fam, [])
            s_weights = family_bear_weights.get(fam, [])
            b_raw, b_eff = self._deduplicate_side(b_weights)
            s_raw, s_eff = self._deduplicate_side(s_weights)
            raw_bull_total += b_raw
            raw_bear_total += s_raw
            eff_bull_total += b_eff
            eff_bear_total += s_eff

            was_dedup = (
                len(b_weights) > 1
                or len(s_weights) > 1
                or b_eff < b_raw - 1e-12
                or s_eff < s_raw - 1e-12
            )
            dedup_groups[fam] = DeduplicatedGroupInfo(
                factor_family=fam,
                raw_count=len(b_weights) + len(s_weights),
                bullish_count=len(b_weights),
                bearish_count=len(s_weights),
                bullish_raw_weight=round(b_raw, 6),
                bullish_effective_weight=round(b_eff, 6),
                bearish_raw_weight=round(s_raw, 6),
                bearish_effective_weight=round(s_eff, 6),
                decay_factor=self.family_decay,
                family_cap=self.family_max_cap,
                was_deduplicated=was_dedup,
                sources=family_sources.get(fam, []),
            )

        denom = max(eff_bull_total + eff_bear_total, self.min_norm_weight * self.family_max_cap)
        bullish_score = min(1.0, max(0.0, eff_bull_total / denom))
        bearish_score = min(1.0, max(0.0, eff_bear_total / denom))
        composite_score = max(-1.0, min(1.0, (eff_bull_total - eff_bear_total) / denom))

        is_cal_prob, cal_prob, cal_model_id = self._resolve_calibrated_ml(
            validated,
            calibrated_ml_probability=calibrated_ml_probability,
            calibrated_model_id=calibrated_model_id,
        )

        reasons: list[str] = []
        if not bullish_evidence and not bearish_evidence:
            action = SignalAction.NO_TRADE
            reasons.append("NO_DIRECTIONAL_EVIDENCE")
        elif (
            eff_bull_total >= self.conflict_threshold
            and eff_bear_total >= self.conflict_threshold
            and abs(composite_score) < self.min_composite_score
        ):
            action = SignalAction.NO_TRADE
            reasons.append("CONFLICTING_SIGNALS")
        elif (
            composite_score >= self.min_composite_score
            and eff_bull_total > 0.0
            and (eff_bear_total == 0.0 or eff_bull_total / eff_bear_total >= self.min_dominant_ratio)
        ):
            action = SignalAction.BUY
            reasons.append("BULLISH_CONSENSUS_THRESHOLD_MET")
        elif (
            composite_score <= -self.min_composite_score
            and eff_bear_total > 0.0
            and (eff_bull_total == 0.0 or eff_bear_total / eff_bull_total >= self.min_dominant_ratio)
        ):
            action = SignalAction.SELL
            reasons.append("BEARISH_CONSENSUS_THRESHOLD_MET")
        else:
            action = SignalAction.HOLD
            reasons.append("BELOW_CONVICTION_OR_DOMINANCE_THRESHOLD")

        if any(g.was_deduplicated for g in dedup_groups.values()):
            dedup_names = [k for k, g in dedup_groups.items() if g.was_deduplicated]
            reasons.append(f"CORRELATED_GROUPS_DEDUPLICATED:{','.join(dedup_names)}")

        if not is_cal_prob:
            reasons.append("HEURISTIC_COMPOSITE_SCORE_NOT_CALIBRATED_PROBABILITY")

        proposal: TradeProposal | None = None
        if action in (SignalAction.BUY, SignalAction.SELL) and proposal_params is not None:
            proposal, reject_reason = self._build_proposal(
                action=action,
                params=proposal_params,
                evidence=validated,
                now_utc=now_utc,
            )
            if reject_reason is not None:
                reasons.append(f"PROPOSAL_OMITTED:{reject_reason}")

        return FusionDecision(
            agent=self.AGENT_ID,
            action=action,
            composite_score=round(composite_score, 6),
            is_calibrated_probability=is_cal_prob,
            calibrated_probability=round(cal_prob, 6) if cal_prob is not None else None,
            calibrated_model_id=cal_model_id,
            bullish_score=round(bullish_score, 6),
            bearish_score=round(bearish_score, 6),
            raw_bullish_weight=round(raw_bull_total, 6),
            raw_bearish_weight=round(raw_bear_total, 6),
            deduplicated_bullish_weight=round(eff_bull_total, 6),
            deduplicated_bearish_weight=round(eff_bear_total, 6),
            bullish_evidence=bullish_evidence,
            bearish_evidence=bearish_evidence,
            neutral_evidence=neutral_evidence,
            correlated_groups_deduplicated=dedup_groups,
            reasons=reasons,
            proposal=proposal,
            decided_at=now_utc,
        )


__all__ = [
    "DeduplicatedGroupInfo",
    "FusionDecision",
    "ProposalParams",
    "SignalFusionEngine",
]
