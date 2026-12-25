"""Zero-lookahead ICT/SMC engine for Agents B01 GHOST & B02 PHANTOM (plus B07 REGIME helper).

Covers all 26 canonical Section 14 market-structure, liquidity, and ICT/SMC concepts using
strictly causal bar-close confirmation timestamps (``formed_at`` and ``available_at``).
Every emitted object is immutable after creation so prefix slices ``analyze(bars[:t])``
match ``analyze(bars[:t + k])`` filtered to ``available_at <= bars[t - 1].close_time_utc``.

Note on objectivity:
Liquidity sweeps and Power of Three (PO3) phases are objective price-range excursion and
expansion events anchored to confirmed levels and DST-aware sessions. They do NOT claim
or prove institutional manipulation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

import numpy as np
import pandas as pd

from nexus.engines.liquidity import (
    EqualLevel,
    KeyLevel,
    LiquidityEngine,
    LiquidityResult,
    LiquiditySweep,
    SessionRange,
)
from nexus.engines.market_structure import (
    UTC,
    MarketStructureEngine,
    MarketStructureResult,
    StructureBreak,
    StructureTier,
    SwingPoint,
    TrendDirection,
    compute_causal_atr,
    ensure_utc,
    make_event_id,
    normalize_ohlcv_df,
)
from nexus.engines.session import SessionContext, SessionEngine
from nexus.schemas.common import Timeframe
from nexus.schemas.market import ChartOverlay

Direction = Literal["BULLISH", "BEARISH"]
PO3Phase = Literal["ACCUMULATION", "MANIPULATION", "DISTRIBUTION"]
RegimeLabel = Literal["TRENDING_UP", "TRENDING_DOWN", "RANGING", "VOLATILE", "LOW_LIQUIDITY"]

SECTION_14_CONCEPTS: tuple[str, ...] = (
    "SWING_HIGH",
    "SWING_LOW",
    "INTERNAL_STRUCTURE",
    "EXTERNAL_STRUCTURE",
    "BOS",
    "CHOCH",
    "MSS",
    "EQH",
    "EQL",
    "BSL",
    "SSL",
    "LIQUIDITY_SWEEP",
    "PDH_PDL",
    "PWH_PWL",
    "SESSION_HIGH_LOW",
    "DISPLACEMENT",
    "BULLISH_FVG",
    "BEARISH_FVG",
    "IFVG",
    "ORDER_BLOCK",
    "BREAKER_BLOCK",
    "MITIGATION_BLOCK",
    "PREMIUM_DISCOUNT",
    "OTE",
    "KILL_ZONE",
    "POWER_OF_THREE",
)


@dataclass(frozen=True, slots=True)
class DisplacementCandle:
    """Strong impulsive candle exceeding ATR body threshold with high body-to-range ratio."""

    disp_id: str
    bar_index: int
    direction: Direction
    open: float
    high: float
    low: float
    close: float
    body_size: float
    candle_range: float
    body_to_range: float
    atr_value: float
    body_to_atr: float
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class FairValueGap:
    """Three-candle Fair Value Gap confirmed on the close of candle ``i``."""

    fvg_id: str
    direction: Direction
    top: float
    bottom: float
    midpoint: float
    gap_size: float
    gap_atr_ratio: float | None
    first_bar_index: int
    middle_bar_index: int
    confirm_bar_index: int
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class InverseFVG:
    """Fair Value Gap whose far boundary was closed through, flipping polarity causally."""

    ifvg_id: str
    source_fvg_id: str
    original_direction: Direction
    direction: Direction
    top: float
    bottom: float
    midpoint: float
    inversion_bar_index: int
    inversion_close: float
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class OrderBlock:
    """Last opposing candle prior to displacement and BOS/MSS/displacement-CHoCH close."""

    ob_id: str
    tier: StructureTier
    direction: Direction
    ob_bar_index: int
    break_bar_index: int
    break_id: str
    break_event_type: Literal["BOS", "CHoCH", "MSS"]
    high: float
    low: float
    body_high: float
    body_low: float
    mean_threshold: float
    had_prior_sweep: bool
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class BreakerBlock:
    """Order Block with a prior opposing liquidity sweep whose far edge was closed through."""

    breaker_id: str
    source_ob_id: str
    tier: StructureTier
    original_direction: Direction
    direction: Direction
    high: float
    low: float
    mean_threshold: float
    violation_bar_index: int
    violation_close: float
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class MitigationBlock:
    """Order Block without a prior opposing liquidity sweep whose far edge was closed through."""

    mitigation_id: str
    source_ob_id: str
    tier: StructureTier
    original_direction: Direction
    direction: Direction
    high: float
    low: float
    mean_threshold: float
    violation_bar_index: int
    violation_close: float
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class PremiumDiscountZone:
    """Dealing-range 50% equilibrium dividing Premium (upper) and Discount (lower) halves."""

    zone_id: str
    tier: StructureTier
    bias: TrendDirection
    range_high: float
    range_low: float
    equilibrium: float
    premium_low: float
    premium_high: float
    discount_low: float
    discount_high: float
    high_swing_id: str
    low_swing_id: str
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class OTEZone:
    """Optimal Trade Entry zone (61.8% - 79.0% retracement, 70.5% sweet spot) of a dealing range."""

    ote_id: str
    source_zone_id: str
    tier: StructureTier
    direction: Direction
    range_high: float
    range_low: float
    fib_618: float
    fib_705: float
    fib_790: float
    zone_top: float
    zone_bottom: float
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class KillZoneEvent:
    """DST-aware ICT Kill Zone & Silver Bullet classification on a closed bar."""

    kz_id: str
    name: str
    silver_bullet_window: str | None
    session_name: str
    bar_index: int
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class PO3Model:
    """Objective Power of Three event anchored to completed Asian range + London/NY breaks.

    Phases are emitted as immutable events:
      - ``ACCUMULATION`` when the Asian range completes.
      - ``MANIPULATION`` on the first London/NY excursion outside the Asian range that closes back inside.
      - ``DISTRIBUTION`` when price closes beyond the opposite side of the Asian range.

    Note: Describes objective price geometry only; not proof of institutional manipulation.
    """

    po3_id: str
    session_date: str
    phase: PO3Phase
    direction: TrendDirection
    asia_range_id: str
    asia_high: float
    asia_low: float
    asia_midpoint: float
    trigger_bar_index: int | None
    manipulation_price: float | None
    distribution_price: float | None
    formed_at: datetime
    available_at: datetime
    note: str = (
        "Objective Asian-range accumulation/excursion/expansion model; "
        "not proof of institutional manipulation."
    )


@dataclass(frozen=True, slots=True)
class ICTSMCResult:
    """Complete immutable ICT/SMC analysis combining structure, liquidity, and zone engines."""

    as_of_utc: datetime | None
    bar_count: int
    regime: RegimeLabel
    structure: MarketStructureResult
    liquidity: LiquidityResult
    displacements: list[DisplacementCandle]
    fvgs: list[FairValueGap]
    ifvgs: list[InverseFVG]
    order_blocks: list[OrderBlock]
    breaker_blocks: list[BreakerBlock]
    mitigation_blocks: list[MitigationBlock]
    premium_discount_zones: list[PremiumDiscountZone]
    ote_zones: list[OTEZone]
    kill_zones: list[KillZoneEvent]
    active_session_context: SessionContext | None
    po3_events: list[PO3Model]
    concepts_covered: tuple[str, ...] = SECTION_14_CONCEPTS

    @property
    def bullish_fvgs(self) -> list[FairValueGap]:
        return [f for f in self.fvgs if f.direction == "BULLISH"]

    @property
    def bearish_fvgs(self) -> list[FairValueGap]:
        return [f for f in self.fvgs if f.direction == "BEARISH"]

    @property
    def latest_premium_discount(self) -> PremiumDiscountZone | None:
        return self.premium_discount_zones[-1] if self.premium_discount_zones else None

    @property
    def latest_ote(self) -> OTEZone | None:
        return self.ote_zones[-1] if self.ote_zones else None


def classify_regime(
    df: pd.DataFrame,
    *,
    as_of_utc: datetime | None = None,
    session_engine: SessionEngine | None = None,
) -> RegimeLabel:
    """Classify current market regime strictly causally for Agent ``B07 REGIME``.

    Returns one of: ``TRENDING_UP``, ``TRENDING_DOWN``, ``RANGING``, ``VOLATILE``,
    or ``LOW_LIQUIDITY``.
    """
    norm = normalize_ohlcv_df(df, as_of_utc=as_of_utc)
    if norm.empty:
        return "LOW_LIQUIDITY"

    sess_eng = session_engine or SessionEngine()
    last_close_ts = ensure_utc(norm["close_time_utc"].iloc[-1])
    sess_info = sess_eng.get_session_info(last_close_ts)

    if len(norm) < 15:
        return "LOW_LIQUIDITY" if sess_info.liquidity_regime == "LOW" else "RANGING"

    close = norm["close"].astype(float)
    atr_arr = compute_causal_atr(norm, period=14)
    atr_series = pd.Series(atr_arr)
    valid_atr = atr_series.dropna()
    atr_val = float(atr_arr[-1]) if np.isfinite(atr_arr[-1]) else None

    atr_ratio: float | None = None
    if atr_val is not None and len(valid_atr) >= 10:
        baseline = float(valid_atr.tail(min(50, len(valid_atr))).median())
        if baseline > 0.0:
            atr_ratio = atr_val / baseline

    vol_low = False
    if "volume" in norm.columns and len(norm) >= 20:
        vols = norm["volume"].astype(float)
        med_vol = float(vols.tail(min(50, len(vols))).median())
        if med_vol > 0.0 and float(vols.iloc[-1]) <= 0.55 * med_vol:
            vol_low = True

    if sess_info.liquidity_regime == "LOW":
        return "LOW_LIQUIDITY"
    if atr_ratio is not None and (atr_ratio <= 0.50 or (atr_ratio <= 0.65 and vol_low)):
        return "LOW_LIQUIDITY"
    if atr_ratio is not None and atr_ratio >= 1.50:
        return "VOLATILE"

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    ema20_val = float(ema20.iloc[-1])
    ema50_val = float(ema50.iloc[-1])

    if atr_val is not None and atr_val > 0.0:
        slope = (ema20_val - float(ema20.iloc[-5])) / atr_val if len(ema20) >= 6 else 0.0
        if len(norm) >= 50:
            spread_ema = (ema20_val - ema50_val) / atr_val
            if spread_ema > 0.5 and slope > 0.10:
                return "TRENDING_UP"
            if spread_ema < -0.5 and slope < -0.10:
                return "TRENDING_DOWN"
        else:
            if slope > 0.35:
                return "TRENDING_UP"
            if slope < -0.35:
                return "TRENDING_DOWN"

    return "RANGING"


class ICTSMCEngine:
    """Composes MarketStructureEngine, LiquidityEngine, and SessionEngine with full ICT/SMC suite."""

    def __init__(
        self,
        *,
        market_structure_engine: MarketStructureEngine | None = None,
        liquidity_engine: LiquidityEngine | None = None,
        session_engine: SessionEngine | None = None,
        atr_period: int = 14,
        displacement_atr_mult: float = 1.2,
        displacement_min_body_ratio: float = 0.55,
        fvg_min_gap_atr_ratio: float = 0.0,
        ob_lookback_bars: int = 15,
        ob_candle_lookback: int = 8,
        ob_sweep_lookback_bars: int = 12,
        po3_distribution_min_asia_mult: float = 0.0,
        dealing_range_tier: StructureTier = "EXTERNAL",
    ) -> None:
        self.session_engine = session_engine or SessionEngine()
        self.market_structure_engine = market_structure_engine or MarketStructureEngine(
            atr_period=atr_period,
            mss_displacement_atr_mult=displacement_atr_mult,
            mss_min_body_ratio=displacement_min_body_ratio,
        )
        self.liquidity_engine = liquidity_engine or LiquidityEngine(
            market_structure_engine=self.market_structure_engine,
            session_engine=self.session_engine,
            atr_period=atr_period,
        )
        self.atr_period = atr_period
        self.displacement_atr_mult = displacement_atr_mult
        self.displacement_min_body_ratio = displacement_min_body_ratio
        self.fvg_min_gap_atr_ratio = fvg_min_gap_atr_ratio
        self.ob_lookback_bars = ob_lookback_bars
        self.ob_candle_lookback = ob_candle_lookback
        self.ob_sweep_lookback_bars = ob_sweep_lookback_bars
        self.po3_distribution_min_asia_mult = po3_distribution_min_asia_mult
        self.dealing_range_tier = dealing_range_tier

    def _detect_displacements(
        self,
        *,
        opens: np.ndarray,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        atr: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
    ) -> list[DisplacementCandle]:
        out: list[DisplacementCandle] = []
        for i in range(len(closes)):
            atr_val = float(atr[i])
            if not np.isfinite(atr_val) or atr_val <= 0.0:
                continue
            body = abs(float(closes[i] - opens[i]))
            rng = max(float(highs[i] - lows[i]), 0.0)
            if rng <= 0.0:
                continue
            body_ratio = body / rng
            body_atr = body / atr_val
            if body_atr >= self.displacement_atr_mult and body_ratio >= self.displacement_min_body_ratio:
                direction: Direction = "BULLISH" if closes[i] > opens[i] else "BEARISH"
                out.append(
                    DisplacementCandle(
                        disp_id=make_event_id("disp", open_times[i], direction, round(body, 8)),
                        bar_index=i,
                        direction=direction,
                        open=float(opens[i]),
                        high=float(highs[i]),
                        low=float(lows[i]),
                        close=float(closes[i]),
                        body_size=body,
                        candle_range=rng,
                        body_to_range=body_ratio,
                        atr_value=atr_val,
                        body_to_atr=body_atr,
                        formed_at=open_times[i],
                        available_at=close_times[i],
                    )
                )
        return out

    def _detect_fvgs_and_ifvgs(
        self,
        *,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        atr: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
    ) -> tuple[list[FairValueGap], list[InverseFVG]]:
        fvgs: list[FairValueGap] = []
        for i in range(2, len(closes)):
            atr_val = float(atr[i])
            valid_atr = atr_val if np.isfinite(atr_val) and atr_val > 0.0 else None

            # Bullish FVG: bar i low sits strictly above bar i-2 high.
            if lows[i] > highs[i - 2]:
                gap = float(lows[i] - highs[i - 2])
                gap_ratio = (gap / valid_atr) if valid_atr is not None else None
                if self.fvg_min_gap_atr_ratio <= 0.0 or (
                    gap_ratio is not None and gap_ratio >= self.fvg_min_gap_atr_ratio
                ):
                    bottom = float(highs[i - 2])
                    top = float(lows[i])
                    fvgs.append(
                        FairValueGap(
                            fvg_id=make_event_id(
                                "fvg_bull", open_times[i - 1], close_times[i], round(bottom, 8), round(top, 8)
                            ),
                            direction="BULLISH",
                            top=top,
                            bottom=bottom,
                            midpoint=(top + bottom) / 2.0,
                            gap_size=gap,
                            gap_atr_ratio=gap_ratio,
                            first_bar_index=i - 2,
                            middle_bar_index=i - 1,
                            confirm_bar_index=i,
                            formed_at=open_times[i - 1],
                            available_at=close_times[i],
                        )
                    )
            # Bearish FVG: bar i high sits strictly below bar i-2 low.
            elif highs[i] < lows[i - 2]:
                gap = float(lows[i - 2] - highs[i])
                gap_ratio = (gap / valid_atr) if valid_atr is not None else None
                if self.fvg_min_gap_atr_ratio <= 0.0 or (
                    gap_ratio is not None and gap_ratio >= self.fvg_min_gap_atr_ratio
                ):
                    bottom = float(highs[i])
                    top = float(lows[i - 2])
                    fvgs.append(
                        FairValueGap(
                            fvg_id=make_event_id(
                                "fvg_bear", open_times[i - 1], close_times[i], round(bottom, 8), round(top, 8)
                            ),
                            direction="BEARISH",
                            top=top,
                            bottom=bottom,
                            midpoint=(top + bottom) / 2.0,
                            gap_size=gap,
                            gap_atr_ratio=gap_ratio,
                            first_bar_index=i - 2,
                            middle_bar_index=i - 1,
                            confirm_bar_index=i,
                            formed_at=open_times[i - 1],
                            available_at=close_times[i],
                        )
                    )

        # Causal Inverse FVG detection: first close strictly beyond far boundary after confirm bar.
        ifvgs: list[InverseFVG] = []
        n = len(closes)
        for fvg in fvgs:
            for b in range(fvg.confirm_bar_index + 1, n):
                close_b = float(closes[b])
                if fvg.direction == "BULLISH" and close_b < fvg.bottom:
                    ifvgs.append(
                        InverseFVG(
                            ifvg_id=make_event_id("ifvg_bear", fvg.fvg_id, open_times[b]),
                            source_fvg_id=fvg.fvg_id,
                            original_direction="BULLISH",
                            direction="BEARISH",
                            top=fvg.top,
                            bottom=fvg.bottom,
                            midpoint=fvg.midpoint,
                            inversion_bar_index=b,
                            inversion_close=close_b,
                            formed_at=open_times[b],
                            available_at=close_times[b],
                        )
                    )
                    break
                if fvg.direction == "BEARISH" and close_b > fvg.top:
                    ifvgs.append(
                        InverseFVG(
                            ifvg_id=make_event_id("ifvg_bull", fvg.fvg_id, open_times[b]),
                            source_fvg_id=fvg.fvg_id,
                            original_direction="BEARISH",
                            direction="BULLISH",
                            top=fvg.top,
                            bottom=fvg.bottom,
                            midpoint=fvg.midpoint,
                            inversion_bar_index=b,
                            inversion_close=close_b,
                            formed_at=open_times[b],
                            available_at=close_times[b],
                        )
                    )
                    break

        ifvgs.sort(key=lambda x: (x.available_at, x.inversion_bar_index, x.ifvg_id))
        return fvgs, ifvgs

    def _detect_order_breaker_mitigation_blocks(
        self,
        *,
        breaks: list[StructureBreak],
        displacements: list[DisplacementCandle],
        sweeps: list[LiquiditySweep],
        opens: np.ndarray,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
    ) -> tuple[list[OrderBlock], list[BreakerBlock], list[MitigationBlock]]:
        disp_by_dir: dict[Direction, list[DisplacementCandle]] = {"BULLISH": [], "BEARISH": []}
        for d in displacements:
            disp_by_dir[d.direction].append(d)

        order_blocks: list[OrderBlock] = []
        seen_keys: set[tuple[str, int, str]] = set()

        for brk in sorted(breaks, key=lambda b: (b.available_at, b.tier, b.break_bar_index)):
            if brk.event_type == "CHoCH" and not brk.has_displacement:
                continue
            b_idx = brk.break_bar_index
            win_start = max(0, b_idx - self.ob_lookback_bars)
            candidates = [
                d
                for d in disp_by_dir[brk.direction]
                if win_start <= d.bar_index <= b_idx
            ]
            if not candidates:
                continue
            anchor_disp = candidates[-1]
            ob_idx: int | None = None
            stop_k = max(0, anchor_disp.bar_index - self.ob_candle_lookback)
            for k in range(anchor_disp.bar_index - 1, stop_k - 1, -1):
                if brk.direction == "BULLISH" and closes[k] < opens[k]:
                    ob_idx = k
                    break
                if brk.direction == "BEARISH" and closes[k] > opens[k]:
                    ob_idx = k
                    break
            if ob_idx is None:
                continue

            dedup_key = (brk.tier, ob_idx, brk.direction)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            # Determine objectively whether an opposing liquidity sweep preceded the break.
            needed_sweep_dir = "BULLISH_RECLAIM" if brk.direction == "BULLISH" else "BEARISH_RECLAIM"
            sw_lo = max(0, ob_idx - self.ob_sweep_lookback_bars)
            had_sweep = any(
                s.direction == needed_sweep_dir
                and sw_lo <= s.sweep_bar_index <= b_idx
                and s.available_at <= brk.available_at
                for s in sweeps
            )

            ob_open = float(opens[ob_idx])
            ob_close = float(closes[ob_idx])
            body_high = max(ob_open, ob_close)
            body_low = min(ob_open, ob_close)
            order_blocks.append(
                OrderBlock(
                    ob_id=make_event_id(
                        f"ob_{brk.tier.lower()}_{brk.direction.lower()}",
                        open_times[ob_idx],
                        brk.break_id,
                    ),
                    tier=brk.tier,
                    direction=brk.direction,
                    ob_bar_index=ob_idx,
                    break_bar_index=b_idx,
                    break_id=brk.break_id,
                    break_event_type=brk.event_type,
                    high=float(highs[ob_idx]),
                    low=float(lows[ob_idx]),
                    body_high=body_high,
                    body_low=body_low,
                    mean_threshold=(body_high + body_low) / 2.0,
                    had_prior_sweep=had_sweep,
                    formed_at=open_times[ob_idx],
                    available_at=brk.available_at,
                )
            )

        breakers: list[BreakerBlock] = []
        mitigations: list[MitigationBlock] = []
        n = len(closes)

        for ob in order_blocks:
            for b in range(ob.break_bar_index + 1, n):
                close_b = float(closes[b])
                violated = (ob.direction == "BULLISH" and close_b < ob.low) or (
                    ob.direction == "BEARISH" and close_b > ob.high
                )
                if not violated:
                    continue
                flipped: Direction = "BEARISH" if ob.direction == "BULLISH" else "BULLISH"
                if ob.had_prior_sweep:
                    breakers.append(
                        BreakerBlock(
                            breaker_id=make_event_id("brkblk", ob.ob_id, open_times[b]),
                            source_ob_id=ob.ob_id,
                            tier=ob.tier,
                            original_direction=ob.direction,
                            direction=flipped,
                            high=ob.high,
                            low=ob.low,
                            mean_threshold=ob.mean_threshold,
                            violation_bar_index=b,
                            violation_close=close_b,
                            formed_at=open_times[b],
                            available_at=close_times[b],
                        )
                    )
                else:
                    mitigations.append(
                        MitigationBlock(
                            mitigation_id=make_event_id("mitblk", ob.ob_id, open_times[b]),
                            source_ob_id=ob.ob_id,
                            tier=ob.tier,
                            original_direction=ob.direction,
                            direction=flipped,
                            high=ob.high,
                            low=ob.low,
                            mean_threshold=ob.mean_threshold,
                            violation_bar_index=b,
                            violation_close=close_b,
                            formed_at=open_times[b],
                            available_at=close_times[b],
                        )
                    )
                break

        order_blocks.sort(key=lambda o: (o.available_at, o.tier, o.ob_bar_index))
        breakers.sort(key=lambda x: (x.available_at, x.tier, x.violation_bar_index))
        mitigations.sort(key=lambda x: (x.available_at, x.tier, x.violation_bar_index))
        return order_blocks, breakers, mitigations

    def _build_dealing_range_and_ote(
        self,
        *,
        structure: MarketStructureResult,
    ) -> tuple[list[PremiumDiscountZone], list[OTEZone]]:
        """Emit immutable Premium/Discount & OTE snapshots whenever a new dealing range confirms."""
        tier: StructureTier = self.dealing_range_tier
        swings: list[SwingPoint] = (
            structure.external_swings if tier == "EXTERNAL" else structure.internal_swings
        )
        ordered_swings = sorted(swings, key=lambda s: (s.available_at, s.bar_index, s.kind))

        pd_zones: list[PremiumDiscountZone] = []
        ote_zones: list[OTEZone] = []
        cur_high: SwingPoint | None = None
        cur_low: SwingPoint | None = None
        last_pair_key: tuple[str, str] | None = None

        for sw in ordered_swings:
            if sw.kind == "SWING_HIGH":
                cur_high = sw
            else:
                cur_low = sw

            if cur_high is None or cur_low is None:
                continue
            if cur_high.price <= cur_low.price:
                continue
            pair_key = (cur_high.swing_id, cur_low.swing_id)
            if pair_key == last_pair_key:
                continue
            last_pair_key = pair_key

            # Impulse direction from swing ordering: low formed before high -> bullish dealing leg.
            bias: TrendDirection = (
                "BULLISH" if cur_low.bar_index < cur_high.bar_index else "BEARISH"
            )
            span = cur_high.price - cur_low.price
            eq = (cur_high.price + cur_low.price) / 2.0
            formed_at = min(cur_high.formed_at, cur_low.formed_at)
            available_at = max(cur_high.available_at, cur_low.available_at)
            zone_id = make_event_id(
                f"pd_{tier.lower()}", cur_high.swing_id, cur_low.swing_id
            )
            pd_zones.append(
                PremiumDiscountZone(
                    zone_id=zone_id,
                    tier=tier,
                    bias=bias,
                    range_high=cur_high.price,
                    range_low=cur_low.price,
                    equilibrium=eq,
                    premium_low=eq,
                    premium_high=cur_high.price,
                    discount_low=cur_low.price,
                    discount_high=eq,
                    high_swing_id=cur_high.swing_id,
                    low_swing_id=cur_low.swing_id,
                    formed_at=formed_at,
                    available_at=available_at,
                )
            )

            if bias == "BULLISH":
                fib_618 = cur_high.price - 0.618 * span
                fib_705 = cur_high.price - 0.705 * span
                fib_790 = cur_high.price - 0.790 * span
                ote_dir: Direction = "BULLISH"
            else:
                fib_618 = cur_low.price + 0.618 * span
                fib_705 = cur_low.price + 0.705 * span
                fib_790 = cur_low.price + 0.790 * span
                ote_dir = "BEARISH"

            ote_zones.append(
                OTEZone(
                    ote_id=make_event_id("ote", zone_id, ote_dir),
                    source_zone_id=zone_id,
                    tier=tier,
                    direction=ote_dir,
                    range_high=cur_high.price,
                    range_low=cur_low.price,
                    fib_618=fib_618,
                    fib_705=fib_705,
                    fib_790=fib_790,
                    zone_top=max(fib_618, fib_790),
                    zone_bottom=min(fib_618, fib_790),
                    formed_at=formed_at,
                    available_at=available_at,
                )
            )

        return pd_zones, ote_zones

    def _detect_kill_zones(
        self,
        *,
        open_times: list[datetime],
        close_times: list[datetime],
    ) -> list[KillZoneEvent]:
        events: list[KillZoneEvent] = []
        for i, open_dt in enumerate(open_times):
            active_kzs = self.session_engine.get_active_kill_zones(open_dt)
            if not active_kzs:
                continue
            sb = self.session_engine.get_active_silver_bullet(open_dt)
            sess = self.session_engine.get_session_info(open_dt)
            for kz_name in active_kzs:
                events.append(
                    KillZoneEvent(
                        kz_id=make_event_id(f"kz_{kz_name.lower()}", open_dt),
                        name=kz_name,
                        silver_bullet_window=sb,
                        session_name=sess.name,
                        bar_index=i,
                        formed_at=open_dt,
                        available_at=close_times[i],
                    )
                )
        return events

    def _detect_po3_events(
        self,
        *,
        session_ranges: list[SessionRange],
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
    ) -> list[PO3Model]:
        """Detect immutable PO3 Accumulation / Manipulation / Distribution phase events."""
        events: list[PO3Model] = []
        open_us = np.array([int(dt.timestamp() * 1_000_000) for dt in open_times], dtype=np.int64)

        for sr in session_ranges:
            if sr.session_name != "ASIA" or not sr.is_complete:
                continue
            asia_span = sr.high - sr.low
            if asia_span <= 0.0:
                continue
            asia_mid = (sr.high + sr.low) / 2.0

            events.append(
                PO3Model(
                    po3_id=make_event_id("po3_acc", sr.range_id),
                    session_date=sr.session_date,
                    phase="ACCUMULATION",
                    direction="NEUTRAL",
                    asia_range_id=sr.range_id,
                    asia_high=sr.high,
                    asia_low=sr.low,
                    asia_midpoint=asia_mid,
                    trigger_bar_index=None,
                    manipulation_price=None,
                    distribution_price=None,
                    formed_at=sr.formed_at,
                    available_at=sr.available_at,
                )
            )

            day_start = datetime.fromisoformat(sr.session_date).replace(tzinfo=UTC)
            day_end = day_start + timedelta(days=1)
            start_us = int(sr.available_at.timestamp() * 1_000_000)
            end_us = int(day_end.timestamp() * 1_000_000)
            lo_pos = int(np.searchsorted(open_us, start_us, side="left"))
            hi_pos = int(np.searchsorted(open_us, end_us, side="left"))
            if hi_pos <= lo_pos:
                continue

            manip_dir: Direction | None = None
            manip_price: float | None = None
            dist_emitted = False
            dist_buf = self.po3_distribution_min_asia_mult * asia_span

            for b in range(lo_pos, hi_pos):
                bar_open_dt = open_times[b]
                bar_close_dt = close_times[b]
                high_b = float(highs[b])
                low_b = float(lows[b])
                close_b = float(closes[b])

                if manip_dir is None:
                    # Only treat excursions during active London / New York sessions as PO3 manipulation.
                    sess_name = self.session_engine.get_session_info(bar_open_dt).name
                    if sess_name not in ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP"):
                        continue
                    # Objective excursion outside Asian range followed by close back inside.
                    if high_b > sr.high and close_b < sr.high:
                        manip_dir = "BEARISH"
                        manip_price = high_b
                        events.append(
                            PO3Model(
                                po3_id=make_event_id("po3_man_bear", sr.range_id, bar_open_dt),
                                session_date=sr.session_date,
                                phase="MANIPULATION",
                                direction="BEARISH",
                                asia_range_id=sr.range_id,
                                asia_high=sr.high,
                                asia_low=sr.low,
                                asia_midpoint=asia_mid,
                                trigger_bar_index=b,
                                manipulation_price=high_b,
                                distribution_price=None,
                                formed_at=bar_open_dt,
                                available_at=bar_close_dt,
                            )
                        )
                    elif low_b < sr.low and close_b > sr.low:
                        manip_dir = "BULLISH"
                        manip_price = low_b
                        events.append(
                            PO3Model(
                                po3_id=make_event_id("po3_man_bull", sr.range_id, bar_open_dt),
                                session_date=sr.session_date,
                                phase="MANIPULATION",
                                direction="BULLISH",
                                asia_range_id=sr.range_id,
                                asia_high=sr.high,
                                asia_low=sr.low,
                                asia_midpoint=asia_mid,
                                trigger_bar_index=b,
                                manipulation_price=low_b,
                                distribution_price=None,
                                formed_at=bar_open_dt,
                                available_at=bar_close_dt,
                            )
                        )
                elif not dist_emitted:
                    if manip_dir == "BEARISH" and close_b < sr.low - dist_buf:
                        dist_emitted = True
                        events.append(
                            PO3Model(
                                po3_id=make_event_id("po3_dist_bear", sr.range_id, bar_open_dt),
                                session_date=sr.session_date,
                                phase="DISTRIBUTION",
                                direction="BEARISH",
                                asia_range_id=sr.range_id,
                                asia_high=sr.high,
                                asia_low=sr.low,
                                asia_midpoint=asia_mid,
                                trigger_bar_index=b,
                                manipulation_price=manip_price,
                                distribution_price=close_b,
                                formed_at=bar_open_dt,
                                available_at=bar_close_dt,
                            )
                        )
                    elif manip_dir == "BULLISH" and close_b > sr.high + dist_buf:
                        dist_emitted = True
                        events.append(
                            PO3Model(
                                po3_id=make_event_id("po3_dist_bull", sr.range_id, bar_open_dt),
                                session_date=sr.session_date,
                                phase="DISTRIBUTION",
                                direction="BULLISH",
                                asia_range_id=sr.range_id,
                                asia_high=sr.high,
                                asia_low=sr.low,
                                asia_midpoint=asia_mid,
                                trigger_bar_index=b,
                                manipulation_price=manip_price,
                                distribution_price=close_b,
                                formed_at=bar_open_dt,
                                available_at=bar_close_dt,
                            )
                        )

        events.sort(key=lambda e: (e.available_at, e.session_date, e.phase, e.po3_id))
        return events

    def analyze(
        self,
        df: pd.DataFrame,
        as_of_utc: datetime | None = None,
        *,
        timeframe: Timeframe | str | None = None,
    ) -> ICTSMCResult:
        """Run full zero-lookahead ICT/SMC analysis covering all 26 Section 14 concepts."""
        norm = normalize_ohlcv_df(df, as_of_utc=as_of_utc, timeframe=timeframe)
        if norm.empty:
            effective_as_of = ensure_utc(as_of_utc) if as_of_utc is not None else None
            ms = self.market_structure_engine.analyze(
                norm, as_of_utc=effective_as_of, timeframe=timeframe
            )
            liq = self.liquidity_engine.analyze(
                norm, as_of_utc=effective_as_of, timeframe=timeframe, structure_result=ms
            )
            return ICTSMCResult(
                as_of_utc=effective_as_of,
                bar_count=0,
                regime="LOW_LIQUIDITY",
                structure=ms,
                liquidity=liq,
                displacements=[],
                fvgs=[],
                ifvgs=[],
                order_blocks=[],
                breaker_blocks=[],
                mitigation_blocks=[],
                premium_discount_zones=[],
                ote_zones=[],
                kill_zones=[],
                active_session_context=(
                    self.session_engine.get_session_context(effective_as_of)
                    if effective_as_of is not None
                    else None
                ),
                po3_events=[],
            )

        opens = norm["open"].to_numpy(dtype=float)
        highs = norm["high"].to_numpy(dtype=float)
        lows = norm["low"].to_numpy(dtype=float)
        closes = norm["close"].to_numpy(dtype=float)
        atr = compute_causal_atr(norm, period=self.atr_period)
        open_times = [ensure_utc(ts) for ts in norm["timestamp_utc"]]
        close_times = [ensure_utc(ts) for ts in norm["close_time_utc"]]
        effective_as_of = ensure_utc(as_of_utc) if as_of_utc is not None else close_times[-1]

        ms = self.market_structure_engine.analyze(
            norm, as_of_utc=effective_as_of, timeframe=timeframe
        )
        liq = self.liquidity_engine.analyze(
            norm, as_of_utc=effective_as_of, timeframe=timeframe, structure_result=ms
        )
        displacements = self._detect_displacements(
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            atr=atr,
            open_times=open_times,
            close_times=close_times,
        )
        fvgs, ifvgs = self._detect_fvgs_and_ifvgs(
            highs=highs,
            lows=lows,
            closes=closes,
            atr=atr,
            open_times=open_times,
            close_times=close_times,
        )
        order_blocks, breaker_blocks, mitigation_blocks = (
            self._detect_order_breaker_mitigation_blocks(
                breaks=ms.breaks,
                displacements=displacements,
                sweeps=liq.sweeps,
                opens=opens,
                highs=highs,
                lows=lows,
                closes=closes,
                open_times=open_times,
                close_times=close_times,
            )
        )
        pd_zones, ote_zones = self._build_dealing_range_and_ote(structure=ms)
        kill_zones = self._detect_kill_zones(open_times=open_times, close_times=close_times)
        po3_events = self._detect_po3_events(
            session_ranges=liq.session_ranges,
            highs=highs,
            lows=lows,
            closes=closes,
            open_times=open_times,
            close_times=close_times,
        )
        active_session_ctx = self.session_engine.get_session_context(effective_as_of)
        regime = classify_regime(
            norm, as_of_utc=effective_as_of, session_engine=self.session_engine
        )

        return ICTSMCResult(
            as_of_utc=effective_as_of,
            bar_count=len(norm),
            regime=regime,
            structure=ms,
            liquidity=liq,
            displacements=displacements,
            fvgs=fvgs,
            ifvgs=ifvgs,
            order_blocks=order_blocks,
            breaker_blocks=breaker_blocks,
            mitigation_blocks=mitigation_blocks,
            premium_discount_zones=pd_zones,
            ote_zones=ote_zones,
            kill_zones=kill_zones,
            active_session_context=active_session_ctx,
            po3_events=po3_events,
        )

    def classify_regime(
        self,
        df: pd.DataFrame,
        *,
        as_of_utc: datetime | None = None,
    ) -> RegimeLabel:
        """Convenience wrapper around module-level ``classify_regime``."""
        return classify_regime(df, as_of_utc=as_of_utc, session_engine=self.session_engine)

    def to_chart_overlays(
        self,
        result: ICTSMCResult,
        symbol: str,
        timeframe: Timeframe | str,
        *,
        max_per_type: int | None = 50,
    ) -> list[ChartOverlay]:
        """Convenience wrapper around module-level ``to_chart_overlays``."""
        return to_chart_overlays(result, symbol, timeframe, max_per_type=max_per_type)


def _tail(items: list[Any], limit: int | None) -> list[Any]:
    if limit is None or len(items) <= limit:
        return items
    return items[-limit:]


def to_chart_overlays(
    result: ICTSMCResult,
    symbol: str,
    timeframe: Timeframe | str,
    *,
    max_per_type: int | None = 50,
) -> list[ChartOverlay]:
    """Convert an ``ICTSMCResult`` into validated ``ChartOverlay`` DTOs for TradingView LWC."""
    tf = timeframe if isinstance(timeframe, Timeframe) else Timeframe(timeframe.strip().upper())
    sym = symbol.strip().upper()
    overlays: list[ChartOverlay] = []

    def _base_meta(concept: str, formed_at: datetime, available_at: datetime, **extra: Any) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "concept": concept,
            "formed_at": ensure_utc(formed_at).isoformat(),
            "available_at": ensure_utc(available_at).isoformat(),
        }
        meta.update(extra)
        return meta

    # 1. Structure breaks (BOS / CHoCH / MSS)
    for brk in _tail(result.structure.breaks, max_per_type):
        is_bos = brk.event_type == "BOS"
        color = "#14b8a6" if brk.direction == "BULLISH" else "#f43f5e"
        overlays.append(
            ChartOverlay(
                overlay_id=brk.break_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="STRUCTURE_BOS" if is_bos else "STRUCTURE_CHOCH",
                label=f"{brk.tier[0]} {brk.event_type}",
                start_time_utc=brk.formed_at,
                end_time_utc=brk.available_at,
                price_high=brk.broken_level,
                price_low=brk.break_close,
                direction=brk.direction,
                color=color,
                metadata=_base_meta(
                    brk.event_type,
                    brk.formed_at,
                    brk.available_at,
                    tier=brk.tier,
                    prior_trend=brk.prior_trend,
                    has_displacement=brk.has_displacement,
                    body_to_atr=brk.body_to_atr,
                ),
            )
        )

    # 2. Fair Value Gaps & Inverse FVGs
    for fvg in _tail(result.fvgs, max_per_type):
        color = "#10b981" if fvg.direction == "BULLISH" else "#ef4444"
        overlays.append(
            ChartOverlay(
                overlay_id=fvg.fvg_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="FAIR_VALUE_GAP",
                label=f"{'Bullish' if fvg.direction == 'BULLISH' else 'Bearish'} FVG",
                start_time_utc=fvg.formed_at,
                end_time_utc=fvg.available_at,
                price_high=fvg.top,
                price_low=fvg.bottom,
                direction=fvg.direction,
                color=color,
                metadata=_base_meta(
                    f"{fvg.direction}_FVG",
                    fvg.formed_at,
                    fvg.available_at,
                    midpoint=fvg.midpoint,
                    gap_size=fvg.gap_size,
                    gap_atr_ratio=fvg.gap_atr_ratio,
                ),
            )
        )

    for ifvg in _tail(result.ifvgs, max_per_type):
        color = "#06b6d4" if ifvg.direction == "BULLISH" else "#f97316"
        overlays.append(
            ChartOverlay(
                overlay_id=ifvg.ifvg_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="FAIR_VALUE_GAP",
                label=f"{'Bullish' if ifvg.direction == 'BULLISH' else 'Bearish'} IFVG",
                start_time_utc=ifvg.formed_at,
                end_time_utc=ifvg.available_at,
                price_high=ifvg.top,
                price_low=ifvg.bottom,
                direction=ifvg.direction,
                color=color,
                metadata=_base_meta(
                    "IFVG",
                    ifvg.formed_at,
                    ifvg.available_at,
                    source_fvg_id=ifvg.source_fvg_id,
                    original_direction=ifvg.original_direction,
                    midpoint=ifvg.midpoint,
                ),
            )
        )

    # 3. Order Blocks, Breaker Blocks, Mitigation Blocks
    for ob in _tail(result.order_blocks, max_per_type):
        color = "#22c55e" if ob.direction == "BULLISH" else "#e11d48"
        overlays.append(
            ChartOverlay(
                overlay_id=ob.ob_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="ORDER_BLOCK",
                label=f"{'Bullish' if ob.direction == 'BULLISH' else 'Bearish'} OB",
                start_time_utc=ob.formed_at,
                end_time_utc=ob.available_at,
                price_high=ob.high,
                price_low=ob.low,
                direction=ob.direction,
                color=color,
                metadata=_base_meta(
                    "ORDER_BLOCK",
                    ob.formed_at,
                    ob.available_at,
                    tier=ob.tier,
                    mean_threshold=ob.mean_threshold,
                    break_id=ob.break_id,
                    break_event_type=ob.break_event_type,
                    had_prior_sweep=ob.had_prior_sweep,
                ),
            )
        )

    for bb in _tail(result.breaker_blocks, max_per_type):
        color = "#3b82f6" if bb.direction == "BULLISH" else "#a855f7"
        overlays.append(
            ChartOverlay(
                overlay_id=bb.breaker_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="ORDER_BLOCK",
                label=f"{'Bullish' if bb.direction == 'BULLISH' else 'Bearish'} Breaker",
                start_time_utc=bb.formed_at,
                end_time_utc=bb.available_at,
                price_high=bb.high,
                price_low=bb.low,
                direction=bb.direction,
                color=color,
                metadata=_base_meta(
                    "BREAKER_BLOCK",
                    bb.formed_at,
                    bb.available_at,
                    tier=bb.tier,
                    source_ob_id=bb.source_ob_id,
                    mean_threshold=bb.mean_threshold,
                ),
            )
        )

    for mb in _tail(result.mitigation_blocks, max_per_type):
        color = "#6366f1" if mb.direction == "BULLISH" else "#ec4899"
        overlays.append(
            ChartOverlay(
                overlay_id=mb.mitigation_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="ORDER_BLOCK",
                label=f"{'Bullish' if mb.direction == 'BULLISH' else 'Bearish'} Mitigation",
                start_time_utc=mb.formed_at,
                end_time_utc=mb.available_at,
                price_high=mb.high,
                price_low=mb.low,
                direction=mb.direction,
                color=color,
                metadata=_base_meta(
                    "MITIGATION_BLOCK",
                    mb.formed_at,
                    mb.available_at,
                    tier=mb.tier,
                    source_ob_id=mb.source_ob_id,
                    mean_threshold=mb.mean_threshold,
                ),
            )
        )

    # 4. Liquidity Sweeps
    for swp in _tail(result.liquidity.sweeps, max_per_type):
        bull = swp.direction == "BULLISH_RECLAIM"
        overlays.append(
            ChartOverlay(
                overlay_id=swp.sweep_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="LIQUIDITY_SWEEP",
                label=f"{'SSL' if bull else 'BSL'} Sweep",
                start_time_utc=swp.formed_at,
                end_time_utc=swp.available_at,
                price_high=max(swp.level, swp.extreme_price),
                price_low=min(swp.level, swp.extreme_price),
                direction="BULLISH" if bull else "BEARISH",
                color="#f59e0b",
                metadata=_base_meta(
                    "LIQUIDITY_SWEEP",
                    swp.formed_at,
                    swp.available_at,
                    pool_id=swp.pool_id,
                    pool_side=swp.pool_side,
                    pool_source_type=swp.pool_source_type,
                    excursion=swp.excursion,
                    note=swp.note,
                ),
            )
        )

    # 5. Equal Highs/Lows & Key Levels (PDH/PDL, PWH/PWL)
    eq_levels: list[EqualLevel] = _tail(result.liquidity.equal_levels, max_per_type)
    for eq in eq_levels:
        overlays.append(
            ChartOverlay(
                overlay_id=eq.equal_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="SUPPORT_RESISTANCE",
                label=eq.kind,
                start_time_utc=eq.formed_at,
                end_time_utc=eq.available_at,
                price_high=eq.price,
                price_low=None,
                direction="BEARISH" if eq.kind == "EQH" else "BULLISH",
                color="#eab308",
                metadata=_base_meta(
                    eq.kind,
                    eq.formed_at,
                    eq.available_at,
                    tier=eq.tier,
                    price_diff=eq.price_diff,
                ),
            )
        )

    key_levels: list[KeyLevel] = _tail(result.liquidity.key_levels, max_per_type)
    for kl in key_levels:
        overlays.append(
            ChartOverlay(
                overlay_id=kl.level_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="SUPPORT_RESISTANCE",
                label=f"{kl.kind} ({kl.period_label})",
                start_time_utc=kl.period_start_utc,
                end_time_utc=kl.available_at,
                price_high=kl.price,
                price_low=None,
                direction="NEUTRAL",
                color="#94a3b8" if kl.kind.startswith("PD") else "#cbd5e1",
                metadata=_base_meta(
                    "PDH_PDL" if kl.kind.startswith("PD") else "PWH_PWL",
                    kl.formed_at,
                    kl.available_at,
                    kind=kl.kind,
                    period_label=kl.period_label,
                ),
            )
        )

    # 6. Session Ranges, Premium/Discount, OTE, and PO3
    session_colors = {
        "ASIA": "#64748b",
        "LONDON": "#0ea5e9",
        "NEW_YORK": "#8b5cf6",
    }
    for sr in _tail(result.liquidity.session_ranges, max_per_type):
        overlays.append(
            ChartOverlay(
                overlay_id=sr.range_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="ZONE",
                label=f"{sr.session_name} Range",
                start_time_utc=sr.window_start_utc,
                end_time_utc=sr.window_end_utc,
                price_high=sr.high,
                price_low=sr.low,
                direction="NEUTRAL",
                color=session_colors.get(sr.session_name, "#64748b"),
                metadata=_base_meta(
                    "SESSION_HIGH_LOW",
                    sr.formed_at,
                    sr.available_at,
                    session_name=sr.session_name,
                    session_date=sr.session_date,
                    is_complete=sr.is_complete,
                ),
            )
        )

    pd_tail = _tail(result.premium_discount_zones, 3 if max_per_type is not None else None)
    for pdz in pd_tail:
        overlays.append(
            ChartOverlay(
                overlay_id=pdz.zone_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="ZONE",
                label=f"P/D EQ ({pdz.tier[0]})",
                start_time_utc=pdz.formed_at,
                end_time_utc=pdz.available_at,
                price_high=pdz.range_high,
                price_low=pdz.range_low,
                direction=pdz.bias,
                color="#14b8a6",
                metadata=_base_meta(
                    "PREMIUM_DISCOUNT",
                    pdz.formed_at,
                    pdz.available_at,
                    tier=pdz.tier,
                    equilibrium=pdz.equilibrium,
                ),
            )
        )

    ote_tail = _tail(result.ote_zones, 3 if max_per_type is not None else None)
    for ote in ote_tail:
        overlays.append(
            ChartOverlay(
                overlay_id=ote.ote_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="ZONE",
                label=f"{'Bullish' if ote.direction == 'BULLISH' else 'Bearish'} OTE",
                start_time_utc=ote.formed_at,
                end_time_utc=ote.available_at,
                price_high=ote.zone_top,
                price_low=ote.zone_bottom,
                direction=ote.direction,
                color="#fbbf24",
                metadata=_base_meta(
                    "OTE",
                    ote.formed_at,
                    ote.available_at,
                    tier=ote.tier,
                    fib_618=ote.fib_618,
                    fib_705=ote.fib_705,
                    fib_790=ote.fib_790,
                ),
            )
        )

    for po3 in _tail(result.po3_events, max_per_type):
        if po3.phase == "ACCUMULATION":
            p_hi, p_lo = po3.asia_high, po3.asia_low
        elif po3.phase == "MANIPULATION" and po3.manipulation_price is not None:
            p_hi = max(po3.asia_midpoint, po3.manipulation_price)
            p_lo = min(po3.asia_midpoint, po3.manipulation_price)
        elif po3.distribution_price is not None:
            p_hi = max(po3.asia_midpoint, po3.distribution_price)
            p_lo = min(po3.asia_midpoint, po3.distribution_price)
        else:
            p_hi, p_lo = po3.asia_high, po3.asia_low
        overlays.append(
            ChartOverlay(
                overlay_id=po3.po3_id,
                symbol=sym,
                timeframe=tf,
                overlay_type="ZONE",
                label=f"PO3 {po3.phase}",
                start_time_utc=po3.formed_at,
                end_time_utc=po3.available_at,
                price_high=p_hi,
                price_low=p_lo,
                direction=po3.direction,
                color="#f472b6" if po3.phase == "MANIPULATION" else "#38bdf8",
                metadata=_base_meta(
                    "POWER_OF_THREE",
                    po3.formed_at,
                    po3.available_at,
                    phase=po3.phase,
                    session_date=po3.session_date,
                    note=po3.note,
                ),
            )
        )

    overlays.sort(key=lambda o: (ensure_utc(o.end_time_utc or o.start_time_utc), o.overlay_id))
    return overlays
