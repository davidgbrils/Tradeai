"""Zero-lookahead Liquidity engine (EQH/EQL, BSL/SSL, sweeps, PDH/PDL, PWH/PWL, session H/L).

Important analytical caveat:
A detected liquidity sweep in this engine is strictly an objective price excursion beyond
a previously confirmed level followed by a candle close back inside that level. It is NOT
proof of institutional manipulation or stop-hunting intent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

import numpy as np
import pandas as pd

from nexus.engines.market_structure import (
    UTC,
    MarketStructureEngine,
    MarketStructureResult,
    SwingPoint,
    compute_causal_atr,
    ensure_utc,
    make_event_id,
    normalize_ohlcv_df,
)
from nexus.engines.session import SessionEngine
from nexus.schemas.common import Timeframe

EqualKind = Literal["EQH", "EQL"]
PoolSide = Literal["BSL", "SSL"]
PoolSourceType = Literal[
    "SWING_HIGH",
    "SWING_LOW",
    "EQH",
    "EQL",
    "PDH",
    "PDL",
    "PWH",
    "PWL",
    "SESSION_HIGH",
    "SESSION_LOW",
]
KeyLevelKind = Literal["PDH", "PDL", "PWH", "PWL"]
TrackedSessionName = Literal["ASIA", "LONDON", "NEW_YORK"]
SweepDirection = Literal["BEARISH_RECLAIM", "BULLISH_RECLAIM"]

_TRACKED_SESSIONS: tuple[TrackedSessionName, ...] = ("ASIA", "LONDON", "NEW_YORK")


@dataclass(frozen=True, slots=True)
class EqualLevel:
    """Pair of confirmed swings aligned within tolerance, confirmed at the second swing close."""

    equal_id: str
    kind: EqualKind
    tier: Literal["INTERNAL", "EXTERNAL"]
    price: float
    first_swing_id: str
    second_swing_id: str
    price_diff: float
    tolerance_used: float
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class LiquidityPool:
    """Buy-side (BSL) or sell-side (SSL) reference liquidity level derived causally."""

    pool_id: str
    side: PoolSide
    source_type: PoolSourceType
    level: float
    strength: int
    reference_id: str
    formed_at: datetime
    available_at: datetime
    metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class LiquiditySweep:
    """Objective excursion beyond a prior pool followed by a close back inside the level.

    Note: A sweep is purely a deterministic OHLC excursion-and-reclaim observation,
    NOT proof of institutional manipulation or order-flow intent.
    """

    sweep_id: str
    pool_id: str
    pool_side: PoolSide
    pool_source_type: str
    level: float
    direction: SweepDirection
    sweep_bar_index: int
    extreme_price: float
    excursion: float
    close_price: float
    reclaim_distance: float
    formed_at: datetime
    available_at: datetime
    note: str = (
        "Objective price excursion beyond a confirmed prior level followed by close back inside; "
        "not proof of institutional manipulation."
    )


@dataclass(frozen=True, slots=True)
class KeyLevel:
    """Completed prior day (PDH/PDL) or prior week (PWH/PWL) high/low level."""

    level_id: str
    kind: KeyLevelKind
    period_label: str
    price: float
    period_start_utc: datetime
    period_end_utc: datetime
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class SessionRange:
    """DST-aware trading session high/low range anchored to ``SessionEngine`` boundaries."""

    range_id: str
    session_name: TrackedSessionName
    session_date: str
    window_start_utc: datetime
    window_end_utc: datetime
    high: float
    low: float
    high_formed_at: datetime
    low_formed_at: datetime
    bar_count: int
    is_complete: bool
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class LiquidityResult:
    """Complete immutable liquidity analysis up to ``as_of_utc``."""

    as_of_utc: datetime | None
    bar_count: int
    equal_highs: list[EqualLevel]
    equal_lows: list[EqualLevel]
    bsl_pools: list[LiquidityPool]
    ssl_pools: list[LiquidityPool]
    sweeps: list[LiquiditySweep]
    pdh_pdl: list[KeyLevel]
    pwh_pwl: list[KeyLevel]
    session_ranges: list[SessionRange]
    active_session_ranges: list[SessionRange]

    @property
    def pools(self) -> list[LiquidityPool]:
        """All BSL and SSL pools sorted causally by ``available_at``."""
        return sorted(
            [*self.bsl_pools, *self.ssl_pools],
            key=lambda p: (p.available_at, p.side, p.source_type, p.pool_id),
        )

    @property
    def equal_levels(self) -> list[EqualLevel]:
        """All EQH and EQL levels sorted causally by ``available_at``."""
        return sorted(
            [*self.equal_highs, *self.equal_lows],
            key=lambda e: (e.available_at, e.kind, e.equal_id),
        )

    @property
    def key_levels(self) -> list[KeyLevel]:
        """All completed PDH/PDL and PWH/PWL levels sorted causally by ``available_at``."""
        return sorted(
            [*self.pdh_pdl, *self.pwh_pwl],
            key=lambda k: (k.available_at, k.kind, k.period_label),
        )


class LiquidityEngine:
    """Causal, deterministic liquidity pool, sweep, key-level, and session-range engine."""

    def __init__(
        self,
        *,
        market_structure_engine: MarketStructureEngine | None = None,
        session_engine: SessionEngine | None = None,
        pip_size: float = 0.0001,
        equal_tolerance_pips: float = 2.0,
        equal_tolerance_atr_mult: float | None = 0.25,
        equal_lookback_swings: int = 8,
        max_equal_bar_separation: int = 120,
        atr_period: int = 14,
        min_sweep_excursion_pips: float = 0.0,
        single_sweep_per_pool: bool = True,
    ) -> None:
        self.market_structure_engine = market_structure_engine or MarketStructureEngine(
            atr_period=atr_period
        )
        self.session_engine = session_engine or SessionEngine()
        self.pip_size = pip_size
        self.equal_tolerance_pips = equal_tolerance_pips
        self.equal_tolerance_atr_mult = equal_tolerance_atr_mult
        self.equal_lookback_swings = equal_lookback_swings
        self.max_equal_bar_separation = max_equal_bar_separation
        self.atr_period = atr_period
        self.min_sweep_excursion_pips = min_sweep_excursion_pips
        self.single_sweep_per_pool = single_sweep_per_pool

    def _infer_pip_size(self, norm: pd.DataFrame) -> float:
        if "symbol" in norm.columns and not norm.empty:
            raw_sym = str(norm["symbol"].iloc[0]).strip().upper()
            if raw_sym.endswith("JPY"):
                return 0.01
            if "XAU" in raw_sym or "GOLD" in raw_sym:
                return 0.10
        return self.pip_size

    def _tolerance_at_bar(self, atr_val: float, pip_size: float) -> float:
        pip_tol = self.equal_tolerance_pips * pip_size
        if (
            self.equal_tolerance_atr_mult is not None
            and np.isfinite(atr_val)
            and atr_val > 0.0
        ):
            return max(pip_tol, self.equal_tolerance_atr_mult * atr_val)
        return pip_tol

    def _detect_equal_levels(
        self,
        swings: list[SwingPoint],
        atr: np.ndarray,
        pip_size: float,
    ) -> tuple[list[EqualLevel], list[EqualLevel]]:
        eq_highs: list[EqualLevel] = []
        eq_lows: list[EqualLevel] = []

        # Group separately by (tier, kind) and walk strictly in causal confirmation order.
        for tier in ("INTERNAL", "EXTERNAL"):
            for kind, target in (("SWING_HIGH", eq_highs), ("SWING_LOW", eq_lows)):
                bucket = sorted(
                    (s for s in swings if s.tier == tier and s.kind == kind),
                    key=lambda s: (s.available_at, s.bar_index),
                )
                eq_kind: EqualKind = "EQH" if kind == "SWING_HIGH" else "EQL"
                for idx, second in enumerate(bucket):
                    tol = self._tolerance_at_bar(float(atr[second.confirm_bar_index]), pip_size)
                    if tol <= 0.0:
                        continue
                    best_first: SwingPoint | None = None
                    best_diff = float("inf")
                    start = max(0, idx - self.equal_lookback_swings)
                    for prev_idx in range(start, idx):
                        first = bucket[prev_idx]
                        if second.bar_index - first.bar_index > self.max_equal_bar_separation:
                            continue
                        diff = abs(second.price - first.price)
                        if diff <= tol and diff < best_diff:
                            best_diff = diff
                            best_first = first
                    if best_first is not None:
                        avg_price = (best_first.price + second.price) / 2.0
                        target.append(
                            EqualLevel(
                                equal_id=make_event_id(
                                    f"eq_{eq_kind.lower()}_{tier.lower()}",
                                    best_first.swing_id,
                                    second.swing_id,
                                ),
                                kind=eq_kind,
                                tier=tier,
                                price=avg_price,
                                first_swing_id=best_first.swing_id,
                                second_swing_id=second.swing_id,
                                price_diff=best_diff,
                                tolerance_used=tol,
                                formed_at=best_first.formed_at,
                                available_at=second.available_at,
                            )
                        )

        eq_highs.sort(key=lambda e: (e.available_at, e.tier, e.equal_id))
        eq_lows.sort(key=lambda e: (e.available_at, e.tier, e.equal_id))
        return eq_highs, eq_lows

    def _compute_period_key_levels(
        self,
        *,
        highs: np.ndarray,
        lows: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
        effective_as_of: datetime,
    ) -> tuple[list[KeyLevel], list[KeyLevel]]:
        day_groups: dict[date, list[int]] = {}
        week_groups: dict[tuple[int, int], list[int]] = {}

        for idx, open_dt in enumerate(open_times):
            day_groups.setdefault(open_dt.date(), []).append(idx)
            iso = open_dt.isocalendar()
            week_groups.setdefault((iso.year, iso.week), []).append(idx)

        pdh_pdl: list[KeyLevel] = []
        for d in sorted(day_groups):
            idxs = day_groups[d]
            period_start = datetime(d.year, d.month, d.day, 0, 0, tzinfo=UTC)
            period_end = period_start + timedelta(days=1)
            last_close = max(close_times[i] for i in idxs)
            available_at = max(period_end, last_close)
            # Strict causality: only completed days whose end has passed by as_of_utc.
            if effective_as_of < available_at:
                continue
            hi_idx = max(idxs, key=lambda i: (highs[i], -i))
            lo_idx = min(idxs, key=lambda i: (lows[i], i))
            label = d.isoformat()
            pdh_pdl.append(
                KeyLevel(
                    level_id=make_event_id("kl_pdh", label, round(float(highs[hi_idx]), 8)),
                    kind="PDH",
                    period_label=label,
                    price=float(highs[hi_idx]),
                    period_start_utc=period_start,
                    period_end_utc=period_end,
                    formed_at=open_times[hi_idx],
                    available_at=available_at,
                )
            )
            pdh_pdl.append(
                KeyLevel(
                    level_id=make_event_id("kl_pdl", label, round(float(lows[lo_idx]), 8)),
                    kind="PDL",
                    period_label=label,
                    price=float(lows[lo_idx]),
                    period_start_utc=period_start,
                    period_end_utc=period_end,
                    formed_at=open_times[lo_idx],
                    available_at=available_at,
                )
            )

        pwh_pwl: list[KeyLevel] = []
        for iso_year, iso_week in sorted(week_groups):
            idxs = week_groups[(iso_year, iso_week)]
            monday = date.fromisocalendar(iso_year, iso_week, 1)
            period_start = datetime(monday.year, monday.month, monday.day, 0, 0, tzinfo=UTC)
            period_end = period_start + timedelta(days=7)
            last_close = max(close_times[i] for i in idxs)
            available_at = max(period_end, last_close)
            if effective_as_of < available_at:
                continue
            hi_idx = max(idxs, key=lambda i: (highs[i], -i))
            lo_idx = min(idxs, key=lambda i: (lows[i], i))
            label = f"{iso_year}-W{iso_week:02d}"
            pwh_pwl.append(
                KeyLevel(
                    level_id=make_event_id("kl_pwh", label, round(float(highs[hi_idx]), 8)),
                    kind="PWH",
                    period_label=label,
                    price=float(highs[hi_idx]),
                    period_start_utc=period_start,
                    period_end_utc=period_end,
                    formed_at=open_times[hi_idx],
                    available_at=available_at,
                )
            )
            pwh_pwl.append(
                KeyLevel(
                    level_id=make_event_id("kl_pwl", label, round(float(lows[lo_idx]), 8)),
                    kind="PWL",
                    period_label=label,
                    price=float(lows[lo_idx]),
                    period_start_utc=period_start,
                    period_end_utc=period_end,
                    formed_at=open_times[lo_idx],
                    available_at=available_at,
                )
            )

        return pdh_pdl, pwh_pwl

    def _compute_session_ranges(
        self,
        *,
        highs: np.ndarray,
        lows: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
        effective_as_of: datetime,
    ) -> tuple[list[SessionRange], list[SessionRange]]:
        if not open_times:
            return [], []

        # Skip intraday session ranges on D1+ bars where bar duration exceeds a session.
        if len(open_times) >= 2:
            bar_span = min(close_times[i] - open_times[i] for i in range(len(open_times)))
            if bar_span >= timedelta(hours=12):
                return [], []

        unique_dates = sorted({dt.date() for dt in open_times})
        open_ns = np.array([int(dt.timestamp() * 1_000_000) for dt in open_times], dtype=np.int64)

        completed: list[SessionRange] = []
        active: list[SessionRange] = []

        for d in unique_dates:
            for session_name in _TRACKED_SESSIONS:
                win_start, win_end = self.session_engine.get_session_boundaries(d, session_name)
                start_us = int(win_start.timestamp() * 1_000_000)
                end_us = int(win_end.timestamp() * 1_000_000)
                lo_pos = int(np.searchsorted(open_ns, start_us, side="left"))
                hi_pos = int(np.searchsorted(open_ns, end_us, side="left"))
                if hi_pos <= lo_pos:
                    continue

                idxs = range(lo_pos, hi_pos)
                hi_idx = max(idxs, key=lambda i: (highs[i], -i))
                lo_idx = min(idxs, key=lambda i: (lows[i], i))
                last_close = max(close_times[i] for i in idxs)
                effective_end = max(win_end, last_close)
                is_complete = effective_as_of >= effective_end
                session_date = d.isoformat()

                sr = SessionRange(
                    range_id=make_event_id(
                        f"sr_{session_name.lower()}",
                        session_date,
                        win_start,
                        "done" if is_complete else "live",
                    ),
                    session_name=session_name,
                    session_date=session_date,
                    window_start_utc=win_start,
                    window_end_utc=win_end,
                    high=float(highs[hi_idx]),
                    low=float(lows[lo_idx]),
                    high_formed_at=open_times[hi_idx],
                    low_formed_at=open_times[lo_idx],
                    bar_count=hi_pos - lo_pos,
                    is_complete=is_complete,
                    formed_at=open_times[lo_pos],
                    available_at=effective_end if is_complete else last_close,
                )
                if is_complete:
                    completed.append(sr)
                else:
                    active.append(sr)

        completed.sort(key=lambda r: (r.available_at, r.session_name, r.session_date))
        active.sort(key=lambda r: (r.available_at, r.session_name, r.session_date))
        return completed, active

    def _build_pools(
        self,
        *,
        swings: list[SwingPoint],
        eq_highs: list[EqualLevel],
        eq_lows: list[EqualLevel],
        pdh_pdl: list[KeyLevel],
        pwh_pwl: list[KeyLevel],
        session_ranges: list[SessionRange],
    ) -> tuple[list[LiquidityPool], list[LiquidityPool]]:
        bsl: list[LiquidityPool] = []
        ssl: list[LiquidityPool] = []

        for sw in swings:
            strength = 2 if sw.tier == "EXTERNAL" else 1
            if sw.kind == "SWING_HIGH":
                bsl.append(
                    LiquidityPool(
                        pool_id=make_event_id("pool_bsl_sw", sw.swing_id),
                        side="BSL",
                        source_type="SWING_HIGH",
                        level=sw.price,
                        strength=strength,
                        reference_id=sw.swing_id,
                        formed_at=sw.formed_at,
                        available_at=sw.available_at,
                        metadata={"tier": sw.tier, "bar_index": sw.bar_index},
                    )
                )
            else:
                ssl.append(
                    LiquidityPool(
                        pool_id=make_event_id("pool_ssl_sw", sw.swing_id),
                        side="SSL",
                        source_type="SWING_LOW",
                        level=sw.price,
                        strength=strength,
                        reference_id=sw.swing_id,
                        formed_at=sw.formed_at,
                        available_at=sw.available_at,
                        metadata={"tier": sw.tier, "bar_index": sw.bar_index},
                    )
                )

        for eq in eq_highs:
            bsl.append(
                LiquidityPool(
                    pool_id=make_event_id("pool_bsl_eqh", eq.equal_id),
                    side="BSL",
                    source_type="EQH",
                    level=eq.price,
                    strength=3,
                    reference_id=eq.equal_id,
                    formed_at=eq.formed_at,
                    available_at=eq.available_at,
                    metadata={"tier": eq.tier, "price_diff": eq.price_diff},
                )
            )

        for eq in eq_lows:
            ssl.append(
                LiquidityPool(
                    pool_id=make_event_id("pool_ssl_eql", eq.equal_id),
                    side="SSL",
                    source_type="EQL",
                    level=eq.price,
                    strength=3,
                    reference_id=eq.equal_id,
                    formed_at=eq.formed_at,
                    available_at=eq.available_at,
                    metadata={"tier": eq.tier, "price_diff": eq.price_diff},
                )
            )

        for kl in (*pdh_pdl, *pwh_pwl):
            strength = 4 if kl.kind in ("PWH", "PWL") else 3
            pool = LiquidityPool(
                pool_id=make_event_id(f"pool_{kl.kind.lower()}", kl.level_id),
                side="BSL" if kl.kind in ("PDH", "PWH") else "SSL",
                source_type=kl.kind,
                level=kl.price,
                strength=strength,
                reference_id=kl.level_id,
                formed_at=kl.formed_at,
                available_at=kl.available_at,
                metadata={"period_label": kl.period_label},
            )
            if pool.side == "BSL":
                bsl.append(pool)
            else:
                ssl.append(pool)

        for sr in session_ranges:
            bsl.append(
                LiquidityPool(
                    pool_id=make_event_id("pool_bsl_sess", sr.range_id),
                    side="BSL",
                    source_type="SESSION_HIGH",
                    level=sr.high,
                    strength=2,
                    reference_id=sr.range_id,
                    formed_at=sr.high_formed_at,
                    available_at=sr.available_at,
                    metadata={"session_name": sr.session_name, "session_date": sr.session_date},
                )
            )
            ssl.append(
                LiquidityPool(
                    pool_id=make_event_id("pool_ssl_sess", sr.range_id),
                    side="SSL",
                    source_type="SESSION_LOW",
                    level=sr.low,
                    strength=2,
                    reference_id=sr.range_id,
                    formed_at=sr.low_formed_at,
                    available_at=sr.available_at,
                    metadata={"session_name": sr.session_name, "session_date": sr.session_date},
                )
            )

        bsl.sort(key=lambda p: (p.available_at, p.source_type, p.pool_id))
        ssl.sort(key=lambda p: (p.available_at, p.source_type, p.pool_id))
        return bsl, ssl

    def _detect_sweeps(
        self,
        *,
        bsl_pools: list[LiquidityPool],
        ssl_pools: list[LiquidityPool],
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
        pip_size: float,
    ) -> list[LiquiditySweep]:
        """Detect objective excursion-and-reclaim sweeps strictly after pool availability."""
        min_exc = self.min_sweep_excursion_pips * pip_size
        all_pools = sorted(
            [*bsl_pools, *ssl_pools],
            key=lambda p: (p.available_at, p.side, p.source_type, p.pool_id),
        )
        sweeps: list[LiquiditySweep] = []
        swept_ids: set[str] = set()
        active_pools: list[LiquidityPool] = []
        pool_cursor = 0

        for b in range(len(closes)):
            bar_open_dt = open_times[b]
            bar_close_dt = close_times[b]
            # Pool must already be confirmed BEFORE bar b opens (zero intra-bar lookahead).
            while pool_cursor < len(all_pools) and all_pools[pool_cursor].available_at <= bar_open_dt:
                active_pools.append(all_pools[pool_cursor])
                pool_cursor += 1

            high_b = float(highs[b])
            low_b = float(lows[b])
            close_b = float(closes[b])

            for pool in active_pools:
                if self.single_sweep_per_pool and pool.pool_id in swept_ids:
                    continue
                if pool.side == "BSL":
                    if high_b > pool.level + min_exc and close_b < pool.level:
                        swept_ids.add(pool.pool_id)
                        sweeps.append(
                            LiquiditySweep(
                                sweep_id=make_event_id(
                                    "swp_bsl", pool.pool_id, bar_open_dt, round(high_b, 8)
                                ),
                                pool_id=pool.pool_id,
                                pool_side="BSL",
                                pool_source_type=pool.source_type,
                                level=pool.level,
                                direction="BEARISH_RECLAIM",
                                sweep_bar_index=b,
                                extreme_price=high_b,
                                excursion=high_b - pool.level,
                                close_price=close_b,
                                reclaim_distance=pool.level - close_b,
                                formed_at=bar_open_dt,
                                available_at=bar_close_dt,
                            )
                        )
                else:
                    if low_b < pool.level - min_exc and close_b > pool.level:
                        swept_ids.add(pool.pool_id)
                        sweeps.append(
                            LiquiditySweep(
                                sweep_id=make_event_id(
                                    "swp_ssl", pool.pool_id, bar_open_dt, round(low_b, 8)
                                ),
                                pool_id=pool.pool_id,
                                pool_side="SSL",
                                pool_source_type=pool.source_type,
                                level=pool.level,
                                direction="BULLISH_RECLAIM",
                                sweep_bar_index=b,
                                extreme_price=low_b,
                                excursion=pool.level - low_b,
                                close_price=close_b,
                                reclaim_distance=close_b - pool.level,
                                formed_at=bar_open_dt,
                                available_at=bar_close_dt,
                            )
                        )

        sweeps.sort(key=lambda s: (s.available_at, s.sweep_bar_index, s.pool_id))
        return sweeps

    def analyze(
        self,
        df: pd.DataFrame,
        as_of_utc: datetime | None = None,
        *,
        timeframe: Timeframe | str | None = None,
        structure_result: MarketStructureResult | None = None,
    ) -> LiquidityResult:
        """Analyze liquidity pools, sweeps, PDH/PDL, PWH/PWL, and session H/L causally."""
        norm = normalize_ohlcv_df(df, as_of_utc=as_of_utc, timeframe=timeframe)
        if norm.empty:
            return LiquidityResult(
                as_of_utc=ensure_utc(as_of_utc) if as_of_utc is not None else None,
                bar_count=0,
                equal_highs=[],
                equal_lows=[],
                bsl_pools=[],
                ssl_pools=[],
                sweeps=[],
                pdh_pdl=[],
                pwh_pwl=[],
                session_ranges=[],
                active_session_ranges=[],
            )

        highs = norm["high"].to_numpy(dtype=float)
        lows = norm["low"].to_numpy(dtype=float)
        closes = norm["close"].to_numpy(dtype=float)
        open_times = [ensure_utc(ts) for ts in norm["timestamp_utc"]]
        close_times = [ensure_utc(ts) for ts in norm["close_time_utc"]]
        effective_as_of = ensure_utc(as_of_utc) if as_of_utc is not None else close_times[-1]
        atr = compute_causal_atr(norm, period=self.atr_period)
        pip_size = self._infer_pip_size(norm)

        ms = (
            structure_result
            if structure_result is not None
            else self.market_structure_engine.analyze(
                norm, as_of_utc=effective_as_of, timeframe=timeframe
            )
        )
        swings = ms.swings
        eq_highs, eq_lows = self._detect_equal_levels(swings, atr, pip_size)
        pdh_pdl, pwh_pwl = self._compute_period_key_levels(
            highs=highs,
            lows=lows,
            open_times=open_times,
            close_times=close_times,
            effective_as_of=effective_as_of,
        )
        session_ranges, active_session_ranges = self._compute_session_ranges(
            highs=highs,
            lows=lows,
            open_times=open_times,
            close_times=close_times,
            effective_as_of=effective_as_of,
        )
        bsl_pools, ssl_pools = self._build_pools(
            swings=swings,
            eq_highs=eq_highs,
            eq_lows=eq_lows,
            pdh_pdl=pdh_pdl,
            pwh_pwl=pwh_pwl,
            session_ranges=session_ranges,
        )
        sweeps = self._detect_sweeps(
            bsl_pools=bsl_pools,
            ssl_pools=ssl_pools,
            highs=highs,
            lows=lows,
            closes=closes,
            open_times=open_times,
            close_times=close_times,
            pip_size=pip_size,
        )

        return LiquidityResult(
            as_of_utc=effective_as_of,
            bar_count=len(norm),
            equal_highs=eq_highs,
            equal_lows=eq_lows,
            bsl_pools=bsl_pools,
            ssl_pools=ssl_pools,
            sweeps=sweeps,
            pdh_pdl=pdh_pdl,
            pwh_pwl=pwh_pwl,
            session_ranges=session_ranges,
            active_session_ranges=active_session_ranges,
        )
