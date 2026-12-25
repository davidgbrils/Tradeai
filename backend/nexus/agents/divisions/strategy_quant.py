"""Strategy & Quant Division agents (B01 GHOST through B09 FUSION)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pandas as pd

from nexus.agents.base import RuntimeAgent
from nexus.agents.roster import get_roster_entry
from nexus.core.event_bus import EventBus
from nexus.engines.ict_smc import ICTSMCEngine
from nexus.engines.indicators import TechnicalIndicatorEngine
from nexus.engines.liquidity import LiquidityEngine
from nexus.engines.market_structure import MarketStructureEngine
from nexus.engines.ml import MLEngine
from nexus.engines.price_action import PriceActionEngine
from nexus.engines.signal_fusion import ProposalParams, SignalFusionEngine
from nexus.schemas.common import AccountMode, AgentState, OrderSide, SignalAction, Timeframe, utc_now
from nexus.schemas.events import EventType
from nexus.schemas.trading import SignalEvidence, TradeProposal
from nexus.strategies.base import StrategyContext
from nexus.strategies.registry import StrategyRegistry, get_default_registry


def _ensure_utc(ts: datetime | None) -> datetime:
    if ts is None:
        return utc_now()
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _direction_from_trend(value: Any) -> str:
    txt = str(value or "").upper()
    if "BULL" in txt or "UP" in txt or txt == "BUY":
        return "BULLISH"
    if "BEAR" in txt or "DOWN" in txt or txt == "SELL":
        return "BEARISH"
    return "NEUTRAL"


class GhostAgent(RuntimeAgent):
    """B01 GHOST — ICT/SMC concepts & ICT 2022 model specialist."""

    def __init__(
        self,
        *,
        ict_engine: ICTSMCEngine | None = None,
        strategy_registry: StrategyRegistry | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("B01_GHOST"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.ANALYZING,
        )
        self.ict_engine = ict_engine or ICTSMCEngine()
        self.strategy_registry = strategy_registry or get_default_registry()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        symbol = str(context.get("symbol", "EURUSD")).upper()
        timeframe = Timeframe(str(context.get("timeframe", "M15")).upper())
        df: pd.DataFrame | None = context.get("ohlcv_df")
        if df is None or df.empty:
            return {
                "status": "DEGRADED",
                "degraded": True,
                "summary": f"No OHLCV data for ICT/SMC analysis on {symbol}.",
                "findings": {"evidences": [], "candidate_proposals": []},
            }

        as_of_utc = _ensure_utc(context.get("as_of_utc"))
        res = self.ict_engine.analyze(df, as_of_utc=as_of_utc, timeframe=timeframe)
        evidences: list[SignalEvidence] = []
        bull_fvg = len(res.bullish_fvgs)
        bear_fvg = len(res.bearish_fvgs)
        if bull_fvg > bear_fvg:
            evidences.append(
                SignalEvidence(
                    source_agent=self.agent_id,
                    timeframe=timeframe,
                    signal_type="ICT_FVG_BULLISH",
                    summary=f"{bull_fvg} bullish FVGs vs {bear_fvg} bearish FVGs.",
                    confidence=min(0.85, 0.35 + 0.08 * (bull_fvg - bear_fvg)),
                    metrics={"direction": "BULLISH", "factor_family": "STRUCTURE", "bull_fvgs": bull_fvg, "bear_fvgs": bear_fvg},
                )
            )
        elif bear_fvg > bull_fvg:
            evidences.append(
                SignalEvidence(
                    source_agent=self.agent_id,
                    timeframe=timeframe,
                    signal_type="ICT_FVG_BEARISH",
                    summary=f"{bear_fvg} bearish FVGs vs {bull_fvg} bullish FVGs.",
                    confidence=min(0.85, 0.35 + 0.08 * (bear_fvg - bull_fvg)),
                    metrics={"direction": "BEARISH", "factor_family": "STRUCTURE", "bull_fvgs": bull_fvg, "bear_fvgs": bear_fvg},
                )
            )

        candidate_proposals: list[TradeProposal] = []
        mtf_bars = context.get("mtf_bars")
        snapshot = context.get("snapshot")
        spec = context.get("symbol_spec")
        if mtf_bars and snapshot is not None and spec is not None and "ict_2022_model" in self.strategy_registry:
            try:
                strat = self.strategy_registry.instantiate("ict_2022_model")
                strat_ctx = StrategyContext(
                    symbol=symbol,
                    primary_timeframe=timeframe,
                    mtf_bars=mtf_bars,
                    as_of_utc=as_of_utc,
                    session_info=snapshot.session,
                    account_mode=self.account_mode,
                    spread_points=float(snapshot.spread_points),
                    commission_per_lot=float(spec.commission_per_lot_usd),
                    pip_size=float(spec.pip_size),
                    point=float(spec.point),
                    stops_level=int(spec.stops_level_points),
                    market_snapshot_id=snapshot.snapshot_id,
                    contract_size=float(spec.contract_size),
                )
                proposal = strat.evaluate(strat_ctx)
                if proposal is not None:
                    candidate_proposals.append(proposal)
                    evidences.extend(proposal.evidence)
            except Exception:
                pass

        return {
            "status": "OK",
            "summary": (
                f"ICT/SMC {symbol}: fvgs={len(res.fvgs)} (bull={bull_fvg}, bear={bear_fvg}), "
                f"obs={len(res.order_blocks)}, regime={res.regime}."
            ),
            "findings": {
                "ict_smc_result": res,
                "fvg_count": len(res.fvgs),
                "bullish_fvg_count": bull_fvg,
                "bearish_fvg_count": bear_fvg,
                "order_block_count": len(res.order_blocks),
                "displacement_count": len(res.displacements),
                "candidate_proposals": candidate_proposals,
                "evidences": evidences,
            },
        }


class PhantomAgent(RuntimeAgent):
    """B02 PHANTOM — market structure (BOS/CHoCH/MSS) and liquidity pools/sweeps."""

    def __init__(
        self,
        *,
        structure_engine: MarketStructureEngine | None = None,
        liquidity_engine: LiquidityEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("B02_PHANTOM"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.ANALYZING,
        )
        self.structure_engine = structure_engine or MarketStructureEngine()
        self.liquidity_engine = liquidity_engine or LiquidityEngine(
            market_structure_engine=self.structure_engine
        )

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        symbol = str(context.get("symbol", "EURUSD")).upper()
        timeframe = Timeframe(str(context.get("timeframe", "M15")).upper())
        df: pd.DataFrame | None = context.get("ohlcv_df")
        if df is None or df.empty:
            return {
                "status": "DEGRADED",
                "degraded": True,
                "summary": f"No OHLCV data for structure/liquidity analysis on {symbol}.",
                "findings": {"evidences": []},
            }

        as_of_utc = _ensure_utc(context.get("as_of_utc"))
        s_res = self.structure_engine.analyze(df, as_of_utc=as_of_utc, timeframe=timeframe)
        l_res = self.liquidity_engine.analyze(
            df,
            as_of_utc=as_of_utc,
            timeframe=timeframe,
            structure_result=s_res,
        )

        ext_dir = _direction_from_trend(s_res.external_trend)
        evidences: list[SignalEvidence] = []
        if ext_dir != "NEUTRAL":
            evidences.append(
                SignalEvidence(
                    source_agent=self.agent_id,
                    timeframe=timeframe,
                    signal_type=f"STRUCTURE_{ext_dir}",
                    summary=f"External structure trend={s_res.external_trend}, internal={s_res.internal_trend}.",
                    confidence=0.6 if s_res.external_trend == s_res.internal_trend else 0.4,
                    metrics={"direction": ext_dir, "factor_family": "STRUCTURE"},
                )
            )
        if l_res.sweeps:
            last_sweep = l_res.sweeps[-1]
            sweep_type = str(getattr(last_sweep, "pool_type", getattr(last_sweep, "side", ""))).upper()
            sweep_dir = "BULLISH" if "SSL" in sweep_type or "LOW" in sweep_type else (
                "BEARISH" if "BSL" in sweep_type or "HIGH" in sweep_type else "NEUTRAL"
            )
            evidences.append(
                SignalEvidence(
                    source_agent=self.agent_id,
                    timeframe=timeframe,
                    signal_type=f"LIQUIDITY_SWEEP_{sweep_dir}",
                    summary=f"Recent liquidity sweep detected ({len(l_res.sweeps)} total).",
                    confidence=0.55 if sweep_dir != "NEUTRAL" else 0.25,
                    metrics={"direction": sweep_dir, "factor_family": "LIQUIDITY"},
                )
            )

        return {
            "status": "OK",
            "summary": (
                f"Structure {symbol}: ext={s_res.external_trend}, int={s_res.internal_trend}, "
                f"sweeps={len(l_res.sweeps)}, eqh={len(l_res.equal_highs)}, eql={len(l_res.equal_lows)}."
            ),
            "findings": {
                "structure_result": s_res,
                "liquidity_result": l_res,
                "external_trend": str(s_res.external_trend),
                "internal_trend": str(s_res.internal_trend),
                "sweep_count": len(l_res.sweeps),
                "evidences": evidences,
            },
        }


class CandleAgent(RuntimeAgent):
    """B03 CANDLE — candlestick patterns, S/R zones, and breakout/retest analysis."""

    def __init__(
        self,
        *,
        pa_engine: PriceActionEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("B03_CANDLE"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.ANALYZING,
        )
        self.pa_engine = pa_engine or PriceActionEngine()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        symbol = str(context.get("symbol", "EURUSD")).upper()
        timeframe = Timeframe(str(context.get("timeframe", "M15")).upper())
        df: pd.DataFrame | None = context.get("ohlcv_df")
        if df is None or df.empty:
            return {
                "status": "DEGRADED",
                "degraded": True,
                "summary": f"No OHLCV data for price action analysis on {symbol}.",
                "findings": {"evidences": []},
            }

        as_of_utc = _ensure_utc(context.get("as_of_utc"))
        pa_res = self.pa_engine.analyze(df, as_of_utc=as_of_utc, timeframe=timeframe)
        evidences: list[SignalEvidence] = []
        if pa_res.patterns:
            latest = pa_res.patterns[-1]
            p_dir = _direction_from_trend(getattr(latest, "direction", "NEUTRAL"))
            p_name = str(getattr(latest, "pattern_type", getattr(latest, "name", "CANDLE")))
            if p_dir != "NEUTRAL":
                evidences.append(
                    SignalEvidence(
                        source_agent=self.agent_id,
                        timeframe=timeframe,
                        signal_type=f"{p_name}_{p_dir}",
                        summary=f"Latest price action pattern: {p_name} ({p_dir}).",
                        confidence=float(getattr(latest, "confidence", 0.5) or 0.5),
                        metrics={"direction": p_dir, "factor_family": "PRICE_ACTION"},
                    )
                )

        return {
            "status": "OK",
            "summary": (
                f"Price Action {symbol}: sr_zones={len(pa_res.sr_zones)}, "
                f"patterns={len(pa_res.patterns)}, breakouts={len(pa_res.breakouts_retests)}."
            ),
            "findings": {
                "price_action_result": pa_res,
                "sr_zone_count": len(pa_res.sr_zones),
                "pattern_count": len(pa_res.patterns),
                "breakout_count": len(pa_res.breakouts_retests),
                "evidences": evidences,
            },
        }


class BlazeAgent(RuntimeAgent):
    """B04 BLAZE — trend/momentum indicators & EMA Trend baseline strategy candidate."""

    def __init__(
        self,
        *,
        indicator_engine: TechnicalIndicatorEngine | None = None,
        strategy_registry: StrategyRegistry | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("B04_BLAZE"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.ANALYZING,
        )
        self.indicator_engine = indicator_engine or TechnicalIndicatorEngine()
        self.strategy_registry = strategy_registry or get_default_registry()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        symbol = str(context.get("symbol", "EURUSD")).upper()
        timeframe = Timeframe(str(context.get("timeframe", "M15")).upper())
        df: pd.DataFrame | None = context.get("ohlcv_df")
        if df is None or df.empty:
            return {
                "status": "DEGRADED",
                "degraded": True,
                "summary": f"No OHLCV data for indicators on {symbol}.",
                "findings": {"evidences": [], "candidate_proposals": []},
            }

        ind_df = self.indicator_engine.compute_all(df)
        summary = self.indicator_engine.latest_summary(df, ind_df)
        evidences: list[SignalEvidence] = []

        ema_fast = summary.get("ema_20") or summary.get("ema_9")
        ema_slow = summary.get("ema_50") or summary.get("ema_200")
        if isinstance(ema_fast, (int, float)) and isinstance(ema_slow, (int, float)) and ema_slow != 0:
            ema_dir = "BULLISH" if ema_fast > ema_slow else ("BEARISH" if ema_fast < ema_slow else "NEUTRAL")
            if ema_dir != "NEUTRAL":
                evidences.append(
                    SignalEvidence(
                        source_agent=self.agent_id,
                        timeframe=timeframe,
                        signal_type=f"EMA_{ema_dir}",
                        summary=f"EMA fast ({ema_fast:.5f}) vs slow ({ema_slow:.5f}) -> {ema_dir}.",
                        confidence=0.62,
                        metrics={"direction": ema_dir, "factor_family": "TREND", "indicator": "ema"},
                    )
                )

        rsi_val = summary.get("rsi_14") or summary.get("rsi")
        if isinstance(rsi_val, (int, float)):
            if rsi_val >= 55.0:
                rsi_dir = "BULLISH"
            elif rsi_val <= 45.0:
                rsi_dir = "BEARISH"
            else:
                rsi_dir = "NEUTRAL"
            if rsi_dir != "NEUTRAL":
                evidences.append(
                    SignalEvidence(
                        source_agent=self.agent_id,
                        timeframe=timeframe,
                        signal_type=f"RSI_{rsi_dir}",
                        summary=f"RSI={rsi_val:.1f} ({rsi_dir} momentum).",
                        confidence=0.5,
                        metrics={"direction": rsi_dir, "factor_family": "MOMENTUM", "indicator": "rsi"},
                    )
                )

        candidate_proposals: list[TradeProposal] = []
        mtf_bars = context.get("mtf_bars")
        snapshot = context.get("snapshot")
        spec = context.get("symbol_spec")
        as_of_utc = _ensure_utc(context.get("as_of_utc"))
        if mtf_bars and snapshot is not None and spec is not None and "ema_trend_following" in self.strategy_registry:
            try:
                strat = self.strategy_registry.instantiate("ema_trend_following")
                strat_ctx = StrategyContext(
                    symbol=symbol,
                    primary_timeframe=timeframe,
                    mtf_bars=mtf_bars,
                    as_of_utc=as_of_utc,
                    session_info=snapshot.session,
                    account_mode=self.account_mode,
                    spread_points=float(snapshot.spread_points),
                    commission_per_lot=float(spec.commission_per_lot_usd),
                    pip_size=float(spec.pip_size),
                    point=float(spec.point),
                    stops_level=int(spec.stops_level_points),
                    market_snapshot_id=snapshot.snapshot_id,
                    contract_size=float(spec.contract_size),
                )
                proposal = strat.evaluate(strat_ctx)
                if proposal is not None:
                    candidate_proposals.append(proposal)
                    evidences.extend(proposal.evidence)
            except Exception:
                pass

        return {
            "status": "OK",
            "summary": f"Indicators {symbol}: {len(evidences)} signals, candidate_proposals={len(candidate_proposals)}.",
            "findings": {
                "indicator_summary": summary,
                "candidate_proposals": candidate_proposals,
                "evidences": evidences,
            },
        }


class NovaAgent(RuntimeAgent):
    """B05 NOVA — volatility expansion and mean-reversion diagnostics."""

    def __init__(
        self,
        *,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("B05_NOVA"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.ANALYZING,
        )

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        summary = context.get("indicator_summary") or {}
        rsi = summary.get("rsi_14") or summary.get("rsi")
        atr = summary.get("atr_14") or summary.get("atr")
        evidences: list[SignalEvidence] = []
        pressure = "NEUTRAL"
        if isinstance(rsi, (int, float)):
            if rsi >= 72.0:
                pressure = "BEARISH"
                evidences.append(
                    SignalEvidence(
                        source_agent=self.agent_id,
                        signal_type="MEAN_REV_OVERBOUGHT_BEARISH",
                        summary=f"Overbought RSI={rsi:.1f} signals mean-reversion caution.",
                        confidence=0.45,
                        metrics={"direction": "BEARISH", "factor_family": "VOLATILITY"},
                    )
                )
            elif rsi <= 28.0:
                pressure = "BULLISH"
                evidences.append(
                    SignalEvidence(
                        source_agent=self.agent_id,
                        signal_type="MEAN_REV_OVERSOLD_BULLISH",
                        summary=f"Oversold RSI={rsi:.1f} signals rebound pressure.",
                        confidence=0.45,
                        metrics={"direction": "BULLISH", "factor_family": "VOLATILITY"},
                    )
                )
        return {
            "status": "OK",
            "summary": f"Volatility/mean-reversion pressure={pressure}, atr={atr}.",
            "findings": {"mean_reversion_bias": pressure, "atr": atr, "rsi": rsi, "evidences": evidences},
        }


class HorizonAgent(RuntimeAgent):
    """B06 HORIZON — higher-timeframe (H4/D1/H1) directional bias."""

    def __init__(
        self,
        *,
        structure_engine: MarketStructureEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("B06_HORIZON"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.ANALYZING,
        )
        self.structure_engine = structure_engine or MarketStructureEngine()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        mtf_bars: dict[str, pd.DataFrame] = context.get("mtf_bars") or {}
        htf_key = next((k for k in ("H4", "D1", "H1") if k in mtf_bars and not mtf_bars[k].empty), None)
        if htf_key is None:
            return {
                "status": "DEGRADED",
                "degraded": True,
                "summary": "No higher-timeframe bars available for HTF bias.",
                "findings": {"htf_timeframe": None, "htf_bias": "NEUTRAL", "evidences": []},
            }
        htf_df = mtf_bars[htf_key]
        s_res = self.structure_engine.analyze(
            htf_df,
            as_of_utc=_ensure_utc(context.get("as_of_utc")),
            timeframe=Timeframe(htf_key),
        )
        bias = _direction_from_trend(s_res.external_trend)
        evidences: list[SignalEvidence] = []
        if bias != "NEUTRAL":
            evidences.append(
                SignalEvidence(
                    source_agent=self.agent_id,
                    timeframe=Timeframe(htf_key),
                    signal_type=f"HTF_{htf_key}_{bias}",
                    summary=f"{htf_key} external trend is {bias}.",
                    confidence=0.65,
                    metrics={"direction": bias, "factor_family": "TREND"},
                )
            )
        return {
            "status": "OK",
            "summary": f"HTF bias ({htf_key})={bias}.",
            "findings": {"htf_timeframe": htf_key, "htf_bias": bias, "evidences": evidences},
        }


class RegimeAgent(RuntimeAgent):
    """B07 REGIME — causal market regime classifier."""

    def __init__(
        self,
        *,
        ict_engine: ICTSMCEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("B07_REGIME"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.ANALYZING,
        )
        self.ict_engine = ict_engine or ICTSMCEngine()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        df: pd.DataFrame | None = context.get("ohlcv_df")
        if df is None or df.empty:
            return {
                "status": "DEGRADED",
                "degraded": True,
                "summary": "No OHLCV data for regime classification.",
                "findings": {"regime": "UNKNOWN"},
            }
        regime = self.ict_engine.classify_regime(df, as_of_utc=_ensure_utc(context.get("as_of_utc")))
        return {
            "status": "OK",
            "summary": f"Classified regime={regime}.",
            "findings": {"regime": str(regime)},
        }


class NeuronAgent(RuntimeAgent):
    """B08 NEURON — ML inference & drift specialist (honest when no model trained)."""

    def __init__(
        self,
        *,
        ml_engine: MLEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("B08_NEURON"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.ANALYZING,
        )
        self.ml_engine = ml_engine or MLEngine()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        symbol = str(context.get("symbol", "EURUSD")).upper()
        timeframe = Timeframe(str(context.get("timeframe", "M15")).upper())
        df: pd.DataFrame | None = context.get("ohlcv_df")
        models = self.ml_engine.list_models(symbol=symbol, timeframe=timeframe, promotion_status="CHAMPION")
        if not models:
            return {
                "status": "OK",
                "summary": f"No active champion ML model for {symbol} {timeframe.value}; ML probability omitted.",
                "findings": {
                    "has_active_model": False,
                    "calibrated_ml_probability": None,
                    "calibrated_model_id": None,
                    "evidences": [],
                },
            }
        if df is None or df.empty:
            return {
                "status": "DEGRADED",
                "degraded": True,
                "summary": "Champion ML model present but OHLCV DataFrame missing.",
                "findings": {"has_active_model": True, "evidences": []},
            }
        model_id = str(models[0]["model_id"])
        prediction, meta = self.ml_engine.predict_with_metadata(
            model_id,
            df,
            symbol,
            as_of_utc=_ensure_utc(context.get("as_of_utc")),
        )
        direction = "BULLISH" if prediction.probability_up >= 0.5 else "BEARISH"
        calibrated = not bool(prediction.is_baseline_only)
        return {
            "status": "OK",
            "summary": (
                f"ML {model_id}: p_up={prediction.probability_up:.3f}, "
                f"calibrated={calibrated}."
            ),
            "findings": {
                "has_active_model": True,
                "prediction": prediction,
                "model_metadata": meta,
                "calibrated_ml_probability": prediction.probability_up if calibrated else None,
                "calibrated_model_id": model_id if calibrated else None,
                "evidences": [
                    SignalEvidence(
                        source_agent=self.agent_id,
                        timeframe=timeframe,
                        signal_type=f"ML_MODEL_PROB_{direction}",
                        summary=f"ML model {model_id} p_up={prediction.probability_up:.3f}",
                        confidence=float(prediction.confidence),
                        metrics={"direction": direction, "factor_family": "ML", "p_up": float(prediction.probability_up)},
                    )
                ],
            },
        }


class FusionAgent(RuntimeAgent):
    """B09 FUSION — deterministic correlation-deduplicated signal fusion & proposal builder."""

    def __init__(
        self,
        *,
        fusion_engine: SignalFusionEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("B09_FUSION"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.WORKING,
        )
        self.fusion_engine = fusion_engine or SignalFusionEngine()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        symbol = str(context.get("symbol", "EURUSD")).upper()
        evidences: list[SignalEvidence] = list(context.get("evidences") or [])
        candidate_proposals: list[TradeProposal] = list(context.get("candidate_proposals") or [])
        snapshot = context.get("snapshot")
        spec = context.get("symbol_spec")
        as_of_utc = _ensure_utc(context.get("as_of_utc"))

        proposal_params: ProposalParams | None = None
        selected_strategy_id = "nexus_fusion_v1"
        selected_strategy_version = "1.0.0"

        if candidate_proposals:
            cand = candidate_proposals[0]
            selected_strategy_id = cand.strategy_id
            selected_strategy_version = cand.strategy_version
            proposal_params = ProposalParams(
                proposal_id=cand.proposal_id,
                strategy_id=cand.strategy_id,
                strategy_version=cand.strategy_version,
                symbol=cand.symbol,
                entry_type=cand.entry_type,
                proposed_entry=cand.proposed_entry,
                stop_loss=cand.stop_loss,
                take_profit=cand.take_profit,
                estimated_costs=cand.estimated_costs,
                market_snapshot_id=cand.market_snapshot_id,
                invalidation_condition=cand.invalidation_condition,
                expiration_time=cand.expiration_time,
                execution_mode=self.account_mode,
            )
        elif snapshot is not None and spec is not None:
            # Construct neutral-safe geometric proposal levels ONLY for fusion evaluation
            # if there is a clear directional signal and ATR exists (AEGIS still validates everything).
            atr = float(snapshot.atr or (spec.pip_size * 15.0))
            if atr > 0:
                mid = float(snapshot.mid)
                bull_hint = sum(
                    1
                    for ev in evidences
                    if str(ev.metrics.get("direction", "")).upper() in {"BUY", "BULLISH", "LONG"}
                )
                bear_hint = sum(
                    1
                    for ev in evidences
                    if str(ev.metrics.get("direction", "")).upper() in {"SELL", "BEARISH", "SHORT"}
                )
                if bull_hint != bear_hint:
                    sl_dist = max(atr * 1.2, spec.pip_size * 10.0)
                    tp_dist = sl_dist * 2.5
                    if bull_hint > bear_hint:
                        sl_price = round(mid - sl_dist, spec.digits)
                        tp_price = round(mid + tp_dist, spec.digits)
                    else:
                        sl_price = round(mid + sl_dist, spec.digits)
                        tp_price = round(mid - tp_dist, spec.digits)
                    if sl_price > 0 and tp_price > 0:
                        proposal_params = ProposalParams(
                            strategy_id=selected_strategy_id,
                            strategy_version=selected_strategy_version,
                            symbol=symbol,
                            entry_type="MARKET",
                            proposed_entry=round(mid, spec.digits),
                            stop_loss=sl_price,
                            take_profit=tp_price,
                            estimated_costs=0.0,
                            market_snapshot_id=snapshot.snapshot_id,
                            invalidation_condition="ATR stop loss hit or opposing HTF structure break.",
                            expiration_minutes=60,
                            execution_mode=self.account_mode,
                        )

        decision = self.fusion_engine.fuse(
            evidences,
            proposal_params=proposal_params,
            calibrated_ml_probability=context.get("calibrated_ml_probability"),
            calibrated_model_id=context.get("calibrated_model_id"),
            decided_at=as_of_utc,
        )

        # Preserve explicit validated baseline strategy proposal if fusion did not contradict it
        # and returned NO_TRADE solely due to low evidence count.
        final_proposal = decision.proposal
        if final_proposal is None and candidate_proposals and decision.action in {
            SignalAction.BUY,
            SignalAction.SELL,
        }:
            cand = candidate_proposals[0]
            if (cand.side == OrderSide.BUY and decision.action == SignalAction.BUY) or (
                cand.side == OrderSide.SELL and decision.action == SignalAction.SELL
            ):
                final_proposal = cand.model_copy(update={"execution_mode": self.account_mode})

        event_type = EventType.SIGNAL_CREATED if final_proposal is not None else EventType.SIGNAL_REJECTED
        self._emit(
            event_type,
            correlation_id=context.get("correlation_id"),
            workflow_run_id=context.get("workflow_run_id"),
            symbol=symbol,
            status="OK" if final_proposal is not None else "REJECTED",
            payload={
                "action": decision.action.value,
                "composite_score": decision.composite_score,
                "is_calibrated_probability": decision.is_calibrated_probability,
                "proposal_id": final_proposal.proposal_id if final_proposal else None,
                "evidence_count": len(evidences),
                "reasons": decision.reasons,
            },
        )
        return {
            "status": "OK",
            "summary": (
                f"FUSION {symbol}: action={decision.action.value}, score={decision.composite_score:.3f}, "
                f"proposal={'YES' if final_proposal else 'NONE'}."
            ),
            "findings": {
                "fusion_decision": decision,
                "trade_proposal": final_proposal,
                "action": decision.action.value,
                "composite_score": decision.composite_score,
                "is_calibrated_probability": decision.is_calibrated_probability,
                "reasons": list(decision.reasons),
                "has_conflict": any("conflict" in r.lower() for r in decision.reasons),
            },
        }


def build_strategy_quant_agents(
    *,
    strategy_registry: StrategyRegistry | None = None,
    ml_engine: MLEngine | None = None,
    fusion_engine: SignalFusionEngine | None = None,
    event_bus: EventBus | None = None,
    account_mode: AccountMode = AccountMode.BACKTEST,
) -> dict[str, RuntimeAgent]:
    """Instantiate all 9 Strategy & Quant Division agents."""
    reg = strategy_registry or get_default_registry()
    struct = MarketStructureEngine()
    liq = LiquidityEngine(market_structure_engine=struct)
    ict = ICTSMCEngine(market_structure_engine=struct, liquidity_engine=liq)
    agents: list[RuntimeAgent] = [
        GhostAgent(ict_engine=ict, strategy_registry=reg, event_bus=event_bus, account_mode=account_mode),
        PhantomAgent(structure_engine=struct, liquidity_engine=liq, event_bus=event_bus, account_mode=account_mode),
        CandleAgent(event_bus=event_bus, account_mode=account_mode),
        BlazeAgent(strategy_registry=reg, event_bus=event_bus, account_mode=account_mode),
        NovaAgent(event_bus=event_bus, account_mode=account_mode),
        HorizonAgent(structure_engine=struct, event_bus=event_bus, account_mode=account_mode),
        RegimeAgent(ict_engine=ict, event_bus=event_bus, account_mode=account_mode),
        NeuronAgent(ml_engine=ml_engine, event_bus=event_bus, account_mode=account_mode),
        FusionAgent(fusion_engine=fusion_engine, event_bus=event_bus, account_mode=account_mode),
    ]
    return {agent.agent_id: agent for agent in agents}
