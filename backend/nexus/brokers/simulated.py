"""Deterministic simulated broker adapter for backtesting and execution safety testing."""

from __future__ import annotations

import math
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from nexus.brokers.base import (
    AmbiguousExecutionError,
    BrokerAccountInfo,
    BrokerAdapter,
    BrokerCapabilities,
    BrokerConnectionError,
    BrokerDealInfo,
    BrokerError,
    BrokerOrderResult,
    BrokerPositionInfo,
    BrokerSafetyViolation,
    BrokerTradeMode,
    ConnectionStatus,
    OrderCheckResult,
    OrderRejectedError,
    PendingOrderInfo,
)
from nexus.schemas.common import AccountMode, DataSourceType, OrderSide, Timeframe, utc_now
from nexus.schemas.market import Candle, SymbolSpec, Tick
from nexus.schemas.trading import OrderRequest

_TIMEFRAME_DELTAS: dict[Timeframe, timedelta] = {
    Timeframe.M1: timedelta(minutes=1),
    Timeframe.M5: timedelta(minutes=5),
    Timeframe.M15: timedelta(minutes=15),
    Timeframe.M30: timedelta(minutes=30),
    Timeframe.H1: timedelta(hours=1),
    Timeframe.H4: timedelta(hours=4),
    Timeframe.D1: timedelta(days=1),
    Timeframe.W1: timedelta(weeks=1),
}

_DEFAULT_MID_PRICES: dict[str, float] = {
    "EURUSD": 1.08500,
    "GBPUSD": 1.26500,
    "USDJPY": 154.500,
    "XAUUSD": 2650.00,
}

# Standard MT5-compatible return codes used in simulation results.
RETCODE_REQUOTE = 10004
RETCODE_REJECT = 10006
RETCODE_PLACED = 10008
RETCODE_DONE = 10009
RETCODE_DONE_PARTIAL = 10010
RETCODE_TIMEOUT = 10012
RETCODE_INVALID_VOLUME = 10014
RETCODE_INVALID_PRICE = 10015
RETCODE_INVALID_STOPS = 10016
RETCODE_MARKET_CLOSED = 10018
RETCODE_NO_MONEY = 10019
RETCODE_FROZEN = 10029
RETCODE_CONNECTION = 10031


def default_symbol_specs() -> dict[str, SymbolSpec]:
    """Return realistic broker symbol specifications for core NEXUS instruments."""
    return {
        "EURUSD": SymbolSpec(
            symbol="EURUSD",
            description="Euro vs US Dollar",
            asset_class="FOREX",
            base_currency="EUR",
            quote_currency="USD",
            digits=5,
            point=0.00001,
            pip_size=0.0001,
            contract_size=100_000.0,
            tick_size=0.00001,
            tick_value=1.0,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            stops_level_points=10,
            freeze_level_points=5,
            spread_typical_points=12.0,
            commission_per_lot_usd=7.0,
            swap_long=-6.5,
            swap_short=1.2,
            tradeable=True,
            is_cent_symbol=False,
        ),
        "GBPUSD": SymbolSpec(
            symbol="GBPUSD",
            description="British Pound vs US Dollar",
            asset_class="FOREX",
            base_currency="GBP",
            quote_currency="USD",
            digits=5,
            point=0.00001,
            pip_size=0.0001,
            contract_size=100_000.0,
            tick_size=0.00001,
            tick_value=1.0,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            stops_level_points=15,
            freeze_level_points=5,
            spread_typical_points=16.0,
            commission_per_lot_usd=7.0,
            swap_long=-5.0,
            swap_short=-1.5,
            tradeable=True,
            is_cent_symbol=False,
        ),
        "USDJPY": SymbolSpec(
            symbol="USDJPY",
            description="US Dollar vs Japanese Yen",
            asset_class="FOREX",
            base_currency="USD",
            quote_currency="JPY",
            digits=3,
            point=0.001,
            pip_size=0.01,
            contract_size=100_000.0,
            tick_size=0.001,
            tick_value=0.65,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            stops_level_points=15,
            freeze_level_points=5,
            spread_typical_points=14.0,
            commission_per_lot_usd=7.0,
            swap_long=8.5,
            swap_short=-14.0,
            tradeable=True,
            is_cent_symbol=False,
        ),
        "XAUUSD": SymbolSpec(
            symbol="XAUUSD",
            description="Gold vs US Dollar",
            asset_class="METAL",
            base_currency="XAU",
            quote_currency="USD",
            digits=2,
            point=0.01,
            pip_size=0.1,
            contract_size=100.0,
            tick_size=0.01,
            tick_value=1.0,
            volume_min=0.01,
            volume_max=50.0,
            volume_step=0.01,
            stops_level_points=30,
            freeze_level_points=10,
            spread_typical_points=25.0,
            commission_per_lot_usd=7.0,
            swap_long=-18.0,
            swap_short=6.5,
            tradeable=True,
            is_cent_symbol=False,
        ),
    }


@dataclass
class FaultConfig:
    """Configurable fault-injection hooks for execution safety and reconciliation testing."""

    inject_timeout: bool = False
    inject_ambiguous_fill: bool = False
    inject_requote: bool = False
    inject_invalid_stops: bool = False
    inject_partial_fill_ratio: float | None = None
    inject_missing_sl_tp: bool = False
    inject_disconnect: bool = False
    inject_market_closed: bool = False
    inject_insufficient_margin: bool = False
    inject_reject_code: int | None = None


@dataclass(frozen=True)
class CandleExecutionEvent:
    """Execution or risk event triggered while processing a simulated OHLCV bar."""

    event_type: Literal["SL_TRIGGERED", "TP_TRIGGERED", "PENDING_FILLED", "STOP_OUT"]
    ticket: str
    symbol: str
    side: OrderSide
    volume: float
    price: float
    pnl_usd: float
    commission_usd: float
    swap_usd: float
    ambiguous_bar: bool
    timestamp_utc: datetime
    deal: BrokerDealInfo | None = None
    position: BrokerPositionInfo | None = None


@dataclass
class _Quote:
    bid: float
    ask: float
    timestamp_utc: datetime


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _normalize_tf(timeframe: Timeframe | str) -> Timeframe:
    if isinstance(timeframe, Timeframe):
        return timeframe
    return Timeframe(str(timeframe).upper().strip())


class SimulatedBrokerAdapter(BrokerAdapter):
    """Deterministic in-memory broker simulator supporting hedging/netting and fault injection."""

    def __init__(
        self,
        *,
        account_id: str = "sim-default",
        label: str = "NEXUS Simulated Broker",
        initial_balance: float = 15.0,
        leverage: int = 100,
        currency: str = "USD",
        margin_mode: Literal["HEDGING", "NETTING"] = "HEDGING",
        account_mode: AccountMode = AccountMode.BACKTEST,
        trade_mode: BrokerTradeMode = BrokerTradeMode.SIMULATED,
        stop_out_level_pct: float = 50.0,
        magic_number: int = 20261225,
        slippage_points: float = 0.0,
        spread_multiplier: float = 1.0,
        execution_delay_ms: float = 0.0,
        simulate_delay_sleep: bool = False,
        raise_on_reject: bool = False,
        symbol_specs: dict[str, SymbolSpec] | None = None,
        symbol_map: dict[str, str] | None = None,
        faults: FaultConfig | None = None,
    ) -> None:
        if initial_balance < 0:
            raise ValueError("initial_balance must be non-negative.")
        if leverage < 1:
            raise ValueError("leverage must be >= 1.")
        if stop_out_level_pct < 0:
            raise ValueError("stop_out_level_pct must be non-negative.")

        self._lock = threading.RLock()
        self._account_id = account_id
        self._label = label
        self._balance = float(initial_balance)
        self._leverage = int(leverage)
        self._currency = currency.upper()
        self._margin_mode: Literal["HEDGING", "NETTING"] = margin_mode
        self._account_mode = account_mode
        self._trade_mode = trade_mode
        self._stop_out_level_pct = float(stop_out_level_pct)
        self._magic_number = int(magic_number)
        self._slippage_points = max(0.0, float(slippage_points))
        self._spread_multiplier = max(0.0, float(spread_multiplier))
        self._execution_delay_ms = max(0.0, float(execution_delay_ms))
        self._simulate_delay_sleep = simulate_delay_sleep
        self._raise_on_reject = raise_on_reject

        self._specs: dict[str, SymbolSpec] = symbol_specs if symbol_specs is not None else default_symbol_specs()
        self._symbol_map: dict[str, str] = dict(symbol_map or {})
        self._reverse_symbol_map: dict[str, str] = {v: k for k, v in self._symbol_map.items()}

        self.faults: FaultConfig = faults if faults is not None else FaultConfig()

        self._connected: bool = False
        self._current_time: datetime | None = None
        self._ticket_seq: int = 1000
        self._deal_seq: int = 5000
        self._order_seq: int = 9000

        self._quotes: dict[str, _Quote] = {}
        self._ticks: dict[str, list[Tick]] = defaultdict(list)
        self._ohlcv: dict[tuple[str, Timeframe], list[Candle]] = defaultdict(list)
        self._positions: dict[str, BrokerPositionInfo] = {}
        self._pending_orders: dict[str, PendingOrderInfo] = {}
        self._deals: list[BrokerDealInfo] = []
        self._idempotency_cache: dict[str, BrokerOrderResult] = {}

        now = utc_now()
        for sym, spec in self._specs.items():
            mid = _DEFAULT_MID_PRICES.get(sym, 1.0)
            half_spread = (spec.spread_typical_points * self._spread_multiplier * spec.point) / 2.0
            bid = round(mid - half_spread, spec.digits)
            ask = round(mid + half_spread, spec.digits)
            self._quotes[sym] = _Quote(bid=bid, ask=ask, timestamp_utc=now)

        self._capabilities = BrokerCapabilities(
            name="SimulatedBrokerAdapter",
            is_simulated=True,
            supports_live_trading=False,
            supports_ticks=True,
            supports_pending_orders=True,
            supports_partial_fills=True,
            supports_hedging=True,
            supports_netting=True,
            supports_server_sl_tp=True,
            supports_margin_calc=True,
            supports_profit_calc=True,
            supports_order_check=True,
            supports_symbol_mapping=True,
            platform_requirement=None,
        )

    @property
    def capabilities(self) -> BrokerCapabilities:
        return self._capabilities

    @property
    def magic_number(self) -> int:
        return self._magic_number

    @property
    def margin_mode(self) -> Literal["HEDGING", "NETTING"]:
        return self._margin_mode

    @property
    def balance(self) -> float:
        with self._lock:
            return self._balance

    # --- Fault and simulation feed helpers ---

    def set_faults(self, **kwargs: Any) -> FaultConfig:
        """Update one or more fault-injection flags atomically."""
        with self._lock:
            for key, value in kwargs.items():
                if not hasattr(self.faults, key):
                    raise ValueError(f"Unknown fault flag: {key}")
                setattr(self.faults, key, value)
            return self.faults

    def clear_faults(self) -> None:
        """Reset all fault-injection hooks to disabled defaults."""
        with self._lock:
            self.faults = FaultConfig()

    def set_symbol_spec(self, spec: SymbolSpec) -> None:
        """Register or override a broker symbol specification."""
        with self._lock:
            sym = spec.symbol.upper()
            self._specs[sym] = spec
            if sym not in self._quotes:
                mid = _DEFAULT_MID_PRICES.get(sym, 1.0)
                half_spread = (spec.spread_typical_points * self._spread_multiplier * spec.point) / 2.0
                self._quotes[sym] = _Quote(
                    bid=round(mid - half_spread, spec.digits),
                    ask=round(mid + half_spread, spec.digits),
                    timestamp_utc=self._now(),
                )

    def set_ohlcv_data(
        self,
        symbol: str,
        timeframe: Timeframe | str,
        candles: list[Candle],
    ) -> None:
        """Inject deterministic historical OHLCV bars sorted chronologically."""
        with self._lock:
            canonical = self._canonical_symbol(symbol)
            tf = _normalize_tf(timeframe)
            ordered = sorted(candles, key=lambda c: _ensure_utc(c.timestamp_utc))
            self._ohlcv[(canonical, tf)] = ordered
            if ordered and canonical in self._specs:
                last = ordered[-1]
                spec = self._specs[canonical]
                spread_pts = (
                    last.spread_points if last.spread_points is not None else spec.spread_typical_points
                ) * self._spread_multiplier
                spread_price = spread_pts * spec.point
                ts = _ensure_utc(last.timestamp_utc)
                self._quotes[canonical] = _Quote(
                    bid=round(last.close, spec.digits),
                    ask=round(last.close + spread_price, spec.digits),
                    timestamp_utc=ts,
                )

    def advance_price(
        self,
        symbol: str,
        bid: float,
        ask: float,
        ts: datetime | None = None,
        *,
        volume: float = 0.0,
    ) -> list[CandleExecutionEvent]:
        """Advance current bid/ask quote for a symbol, revalue positions, and evaluate triggers."""
        with self._lock:
            canonical = self._canonical_symbol(symbol)
            spec = self._require_spec(canonical)
            if bid <= 0 or ask <= 0 or ask < bid:
                raise ValueError(f"Invalid bid/ask quote for {canonical}: bid={bid}, ask={ask}")
            event_ts = _ensure_utc(ts) if ts is not None else self._now()
            self._current_time = event_ts
            bid_r = round(bid, spec.digits)
            ask_r = round(ask, spec.digits)
            self._quotes[canonical] = _Quote(bid=bid_r, ask=ask_r, timestamp_utc=event_ts)
            self._ticks[canonical].append(
                Tick(
                    symbol=canonical,
                    timestamp_utc=event_ts,
                    bid=bid_r,
                    ask=ask_r,
                    last=round((bid_r + ask_r) / 2.0, spec.digits),
                    volume=volume,
                    source=DataSourceType.SYNTHETIC_SEED_DATA,
                )
            )
            events: list[CandleExecutionEvent] = []
            events.extend(self._check_pending_orders_quote(canonical, bid_r, ask_r, event_ts))
            events.extend(self._check_sl_tp_quote(canonical, bid_r, ask_r, event_ts))
            self._revalue_positions(canonical)
            events.extend(self._check_stop_out(event_ts))
            return events

    def process_candle(self, candle: Candle) -> list[CandleExecutionEvent]:
        """Simulate pending triggers, server-side SL/TP fills, and stop-out on one OHLCV bar.

        When both SL and TP are touched within the same bar, execution conservatively
        fills the STOP LOSS first and flags ``ambiguous_bar=True``.
        """
        with self._lock:
            canonical = self._canonical_symbol(candle.symbol)
            spec = self._require_spec(canonical)
            bar_ts = _ensure_utc(candle.timestamp_utc)
            tf_delta = _TIMEFRAME_DELTAS.get(candle.timeframe, timedelta(0))
            close_ts = bar_ts + tf_delta
            self._current_time = close_ts

            base_spread_pts = (
                candle.spread_points if candle.spread_points is not None else spec.spread_typical_points
            )
            spread_price = base_spread_pts * self._spread_multiplier * spec.point
            events: list[CandleExecutionEvent] = []

            # 1. Evaluate working pending orders against bar OHLC (bid/ask adjusted).
            for ticket in list(self._pending_orders.keys()):
                pending = self._pending_orders.get(ticket)
                if pending is None or pending.symbol != canonical or pending.status != "PENDING":
                    continue
                ask_low = candle.low + spread_price
                ask_high = candle.high + spread_price
                triggered = False
                fill_price = pending.price
                if pending.side == OrderSide.BUY and pending.order_type == "LIMIT":
                    if ask_low <= pending.price:
                        triggered = True
                        fill_price = pending.price
                elif pending.side == OrderSide.SELL and pending.order_type == "LIMIT":
                    if candle.high >= pending.price:
                        triggered = True
                        fill_price = pending.price
                elif pending.side == OrderSide.BUY and pending.order_type == "STOP":
                    if ask_high >= pending.price:
                        triggered = True
                        fill_price = self._apply_slippage(pending.price, OrderSide.BUY, spec)
                elif pending.side == OrderSide.SELL and pending.order_type == "STOP":
                    if candle.low <= pending.price:
                        triggered = True
                        fill_price = self._apply_slippage(pending.price, OrderSide.SELL, spec)

                if not triggered:
                    continue

                req_margin = self._calc_margin_internal(canonical, pending.side, pending.volume, fill_price)
                acct_snap = self._compute_account_metrics()
                if req_margin > acct_snap["free_margin"]:
                    pending = pending.model_copy(update={"status": "REJECTED"})
                    self._pending_orders.pop(ticket, None)
                    continue

                pos, deal = self._open_position_from_fill(
                    symbol=canonical,
                    side=pending.side,
                    volume=pending.volume,
                    fill_price=round(fill_price, spec.digits),
                    stop_loss=pending.stop_loss,
                    take_profit=pending.take_profit,
                    magic_number=pending.magic_number,
                    comment=pending.comment,
                    order_id=pending.order_id,
                    executed_at=bar_ts,
                    protection_verified=(pending.stop_loss is not None and pending.take_profit is not None),
                )
                self._pending_orders.pop(ticket, None)
                events.append(
                    CandleExecutionEvent(
                        event_type="PENDING_FILLED",
                        ticket=pos.broker_ticket or pos.position_id,
                        symbol=canonical,
                        side=pos.side,
                        volume=pos.volume,
                        price=pos.entry_price,
                        pnl_usd=0.0,
                        commission_usd=deal.commission,
                        swap_usd=0.0,
                        ambiguous_bar=False,
                        timestamp_utc=bar_ts,
                        deal=deal,
                        position=pos,
                    )
                )

            # 2. Evaluate open positions' server-side SL/TP with conservative SL-first ordering.
            ask_open = candle.open + spread_price
            ask_high = candle.high + spread_price
            ask_low = candle.low + spread_price

            for ticket in list(self._positions.keys()):
                pos = self._positions.get(ticket)
                if pos is None or pos.symbol != canonical:
                    continue

                sl = pos.stop_loss
                tp = pos.take_profit
                if pos.side == OrderSide.BUY:
                    sl_hit = sl is not None and candle.low <= sl
                    tp_hit = tp is not None and candle.high >= tp
                    if sl_hit:
                        exit_base = min(sl, candle.open) if candle.open < sl else sl
                        exit_price = self._apply_slippage(exit_base, OrderSide.SELL, spec)
                        event_type: Literal["SL_TRIGGERED", "TP_TRIGGERED"] = "SL_TRIGGERED"
                        ambiguous = bool(tp_hit)
                    elif tp_hit and tp is not None:
                        exit_price = tp
                        event_type = "TP_TRIGGERED"
                        ambiguous = False
                    else:
                        continue
                else:
                    sl_hit = sl is not None and ask_high >= sl
                    tp_hit = tp is not None and ask_low <= tp
                    if sl_hit:
                        exit_base = max(sl, ask_open) if ask_open > sl else sl
                        exit_price = self._apply_slippage(exit_base, OrderSide.BUY, spec)
                        event_type = "SL_TRIGGERED"
                        ambiguous = bool(tp_hit)
                    elif tp_hit and tp is not None:
                        exit_price = tp
                        event_type = "TP_TRIGGERED"
                        ambiguous = False
                    else:
                        continue

                closed_pos, deal = self._close_position_internal(
                    ticket=ticket,
                    volume=pos.volume,
                    exit_price=round(exit_price, spec.digits),
                    executed_at=close_ts,
                    comment=event_type,
                )
                events.append(
                    CandleExecutionEvent(
                        event_type=event_type,
                        ticket=ticket,
                        symbol=canonical,
                        side=pos.side,
                        volume=deal.volume,
                        price=deal.price,
                        pnl_usd=deal.profit,
                        commission_usd=deal.commission,
                        swap_usd=deal.swap,
                        ambiguous_bar=ambiguous,
                        timestamp_utc=close_ts,
                        deal=deal,
                        position=closed_pos,
                    )
                )

            # 3. Mark quote to bar close, revalue open positions, and evaluate stop-out.
            bid_close = round(candle.close, spec.digits)
            ask_close = round(candle.close + spread_price, spec.digits)
            self._quotes[canonical] = _Quote(bid=bid_close, ask=ask_close, timestamp_utc=close_ts)
            self._revalue_positions(canonical)
            events.extend(self._check_stop_out(close_ts))
            return events

    def seed_foreign_position(
        self,
        *,
        symbol: str,
        side: OrderSide,
        volume: float,
        entry_price: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        magic_number: int = 0,
        comment: str = "MANUAL",
    ) -> BrokerPositionInfo:
        """Seed a manual or foreign-magic position to test ownership isolation."""
        with self._lock:
            if magic_number == self._magic_number:
                raise ValueError("Foreign position magic_number must differ from adapter magic_number.")
            canonical = self._canonical_symbol(symbol)
            spec = self._require_spec(canonical)
            quote = self._quotes[canonical]
            price = entry_price if entry_price is not None else (quote.ask if side == OrderSide.BUY else quote.bid)
            ticket = self._next_ticket()
            pos = BrokerPositionInfo(
                position_id=ticket,
                account_id=self._account_id,
                account_mode=self._account_mode,
                broker_ticket=ticket,
                symbol=canonical,
                side=side,
                volume=volume,
                entry_price=round(price, spec.digits),
                current_price=quote.bid if side == OrderSide.BUY else quote.ask,
                stop_loss=stop_loss,
                take_profit=take_profit,
                unrealized_pnl=0.0,
                realized_pnl=0.0,
                swap=0.0,
                commission=0.0,
                protection_verified=(stop_loss is not None and take_profit is not None),
                status="OPEN",
                magic_number=magic_number,
                comment=comment,
                opened_at=self._now(),
            )
            self._positions[ticket] = pos
            self._revalue_positions(canonical)
            return self._positions[ticket]

    # --- 19 Canonical BrokerAdapter Operations ---

    def initialize(self, **kwargs: Any) -> bool:
        with self._lock:
            if self.faults.inject_disconnect:
                self._connected = False
                raise BrokerConnectionError(
                    "Simulated disconnect during initialize.",
                    error_code="DISCONNECTED",
                )
            self._connected = True
            return True

    def check_connection(self) -> ConnectionStatus:
        with self._lock:
            if self.faults.inject_disconnect or not self._connected:
                return ConnectionStatus(
                    connected=False,
                    message="Simulated broker disconnected.",
                    latency_ms=None,
                    server="LOCAL_SIM",
                    terminal_connected=False,
                    trade_allowed=False,
                    checked_at=self._now(),
                )
            return ConnectionStatus(
                connected=True,
                message="Simulated broker connected.",
                latency_ms=self._execution_delay_ms,
                server="LOCAL_SIM",
                terminal_connected=True,
                trade_allowed=True,
                checked_at=self._now(),
            )

    def get_account_info(self) -> BrokerAccountInfo:
        with self._lock:
            self._ensure_connected()
            metrics = self._compute_account_metrics()
            return BrokerAccountInfo(
                account_id=self._account_id,
                label=self._label,
                broker="LOCAL_SIM",
                server="LOCAL_SIM",
                login_masked="SIM-****",
                mode=self._account_mode,
                currency=self._currency,
                balance=round(self._balance, 2),
                equity=round(metrics["equity"], 2),
                margin=round(metrics["margin"], 2),
                free_margin=round(metrics["free_margin"], 2),
                margin_level_pct=(
                    round(metrics["margin_level_pct"], 2)
                    if metrics["margin_level_pct"] is not None
                    else None
                ),
                leverage=self._leverage,
                is_locked=False,
                is_active=True,
                is_cent_account=(self._account_mode == AccountMode.CENT),
                updated_at=self._now(),
                trade_mode=self._trade_mode,
                margin_mode=self._margin_mode,
                stop_out_level_pct=self._stop_out_level_pct,
                company="NEXUS Local Simulator",
            )

    def list_symbols(self, group: str | None = None) -> list[str]:
        with self._lock:
            self._ensure_connected()
            symbols = sorted(self._specs.keys())
            if group:
                needle = group.upper().strip("*")
                symbols = [s for s in symbols if needle in s or needle in self._specs[s].asset_class.upper()]
            return symbols

    def map_symbol(self, canonical_symbol: str) -> str:
        key = canonical_symbol.upper().strip()
        return self._symbol_map.get(key, key)

    def get_symbol_spec(self, symbol: str) -> SymbolSpec:
        with self._lock:
            self._ensure_connected()
            canonical = self._canonical_symbol(symbol)
            return self._require_spec(canonical).model_copy(deep=True)

    def get_ohlcv(
        self,
        symbol: str,
        timeframe: Timeframe | str,
        start: datetime | None = None,
        end: datetime | None = None,
        count: int | None = None,
        closed_only: bool = True,
    ) -> list[Candle]:
        with self._lock:
            self._ensure_connected()
            canonical = self._canonical_symbol(symbol)
            tf = _normalize_tf(timeframe)
            bars = list(self._ohlcv.get((canonical, tf), []))
            start_utc = _ensure_utc(start) if start is not None else None
            end_utc = _ensure_utc(end) if end is not None else None
            tf_delta = _TIMEFRAME_DELTAS.get(tf, timedelta(0))

            filtered: list[Candle] = []
            for bar in bars:
                bar_ts = _ensure_utc(bar.timestamp_utc)
                if start_utc is not None and bar_ts < start_utc:
                    continue
                if end_utc is not None and bar_ts > end_utc:
                    continue
                if closed_only and self._current_time is not None and (bar_ts + tf_delta) > self._current_time:
                    continue
                filtered.append(bar)

            if count is not None and count > 0:
                filtered = filtered[-count:]
            return filtered

    def get_ticks(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
        count: int = 100,
    ) -> list[Tick]:
        with self._lock:
            self._ensure_connected()
            canonical = self._canonical_symbol(symbol)
            ticks = list(self._ticks.get(canonical, []))
            if not ticks and canonical in self._quotes:
                q = self._quotes[canonical]
                ticks = [
                    Tick(
                        symbol=canonical,
                        timestamp_utc=q.timestamp_utc,
                        bid=q.bid,
                        ask=q.ask,
                        last=round((q.bid + q.ask) / 2.0, self._require_spec(canonical).digits),
                        volume=0.0,
                        source=DataSourceType.SYNTHETIC_SEED_DATA,
                    )
                ]
            start_utc = _ensure_utc(start) if start is not None else None
            end_utc = _ensure_utc(end) if end is not None else None
            filtered = [
                t
                for t in ticks
                if (start_utc is None or _ensure_utc(t.timestamp_utc) >= start_utc)
                and (end_utc is None or _ensure_utc(t.timestamp_utc) <= end_utc)
            ]
            return filtered[-count:] if count > 0 else filtered

    def get_positions(
        self,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[BrokerPositionInfo]:
        with self._lock:
            self._ensure_connected()
            canonical = self._canonical_symbol(symbol) if symbol else None
            results: list[BrokerPositionInfo] = []
            for pos in self._positions.values():
                if canonical is not None and pos.symbol != canonical:
                    continue
                if own_magic_only and pos.magic_number != self._magic_number:
                    continue
                results.append(pos.model_copy(deep=True))
            return results

    def get_orders(
        self,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[PendingOrderInfo]:
        with self._lock:
            self._ensure_connected()
            canonical = self._canonical_symbol(symbol) if symbol else None
            results: list[PendingOrderInfo] = []
            for order in self._pending_orders.values():
                if canonical is not None and order.symbol != canonical:
                    continue
                if own_magic_only and order.magic_number != self._magic_number:
                    continue
                results.append(order.model_copy(deep=True))
            return results

    def get_deals(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[BrokerDealInfo]:
        with self._lock:
            self._ensure_connected()
            canonical = self._canonical_symbol(symbol) if symbol else None
            start_utc = _ensure_utc(start) if start is not None else None
            end_utc = _ensure_utc(end) if end is not None else None
            results: list[BrokerDealInfo] = []
            for deal in self._deals:
                deal_ts = _ensure_utc(deal.executed_at)
                if start_utc is not None and deal_ts < start_utc:
                    continue
                if end_utc is not None and deal_ts > end_utc:
                    continue
                if canonical is not None and deal.symbol != canonical:
                    continue
                if own_magic_only and deal.magic_number != self._magic_number:
                    continue
                results.append(deal.model_copy(deep=True))
            return results

    def calc_margin(
        self,
        symbol: str,
        side: OrderSide,
        volume: float,
        price: float | None = None,
    ) -> float:
        with self._lock:
            self._ensure_connected()
            canonical = self._canonical_symbol(symbol)
            return round(self._calc_margin_internal(canonical, side, volume, price), 4)

    def calc_profit(
        self,
        symbol: str,
        side: OrderSide,
        volume: float,
        open_price: float,
        close_price: float,
    ) -> float:
        with self._lock:
            self._ensure_connected()
            canonical = self._canonical_symbol(symbol)
            return round(self._calc_profit_internal(canonical, side, volume, open_price, close_price), 4)

    def order_check(self, request: OrderRequest) -> OrderCheckResult:
        with self._lock:
            self._ensure_connected()
            if self.faults.inject_market_closed:
                return OrderCheckResult(
                    valid=False,
                    retcode=RETCODE_MARKET_CLOSED,
                    comment="Market is closed (injected fault).",
                    errors=("MARKET_CLOSED",),
                )
            if self.faults.inject_invalid_stops:
                return OrderCheckResult(
                    valid=False,
                    retcode=RETCODE_INVALID_STOPS,
                    comment="Invalid stops (injected fault).",
                    errors=("INVALID_STOPS",),
                )
            if self.faults.inject_insufficient_margin:
                return OrderCheckResult(
                    valid=False,
                    retcode=RETCODE_NO_MONEY,
                    comment="Insufficient margin (injected fault).",
                    errors=("INSUFFICIENT_MARGIN",),
                )

            errors: list[str] = []
            canonical = self._canonical_symbol(request.symbol)
            try:
                spec = self._require_spec(canonical)
            except BrokerError as exc:
                return OrderCheckResult(
                    valid=False,
                    retcode=RETCODE_REJECT,
                    comment=exc.message,
                    errors=(exc.error_code or "UNKNOWN_SYMBOL",),
                )

            if not spec.tradeable:
                return OrderCheckResult(
                    valid=False,
                    retcode=RETCODE_MARKET_CLOSED,
                    comment=f"Symbol {canonical} is not tradeable.",
                    errors=("SYMBOL_DISABLED",),
                )

            vol_error = self._validate_volume(request.volume, spec)
            if vol_error:
                return OrderCheckResult(
                    valid=False,
                    retcode=RETCODE_INVALID_VOLUME,
                    comment=vol_error,
                    errors=("INVALID_VOLUME",),
                )

            ref_price = self._reference_price_for_request(canonical, request)
            if ref_price is None or ref_price <= 0:
                return OrderCheckResult(
                    valid=False,
                    retcode=RETCODE_INVALID_PRICE,
                    comment="Pending order requires a valid positive price.",
                    errors=("INVALID_PRICE",),
                )

            stop_err = self._validate_stops(
                side=request.side,
                ref_price=ref_price,
                stop_loss=request.stop_loss,
                take_profit=request.take_profit,
                spec=spec,
            )
            if stop_err:
                return OrderCheckResult(
                    valid=False,
                    retcode=RETCODE_INVALID_STOPS,
                    comment=stop_err,
                    errors=("INVALID_STOPS",),
                )

            metrics = self._compute_account_metrics()
            req_margin = self._calc_margin_internal(canonical, request.side, request.volume, ref_price)
            free_after = metrics["free_margin"] - req_margin
            total_margin = metrics["margin"] + req_margin
            margin_level_after = (metrics["equity"] / total_margin * 100.0) if total_margin > 0 else None

            if free_after < 0:
                errors.append("INSUFFICIENT_MARGIN")
                return OrderCheckResult(
                    valid=False,
                    retcode=RETCODE_NO_MONEY,
                    comment=f"Insufficient margin: required={req_margin:.2f}, free={metrics['free_margin']:.2f}",
                    margin=round(req_margin, 4),
                    free_margin_after=round(free_after, 4),
                    margin_level_pct=round(margin_level_after, 2) if margin_level_after is not None else None,
                    equity=round(metrics["equity"], 4),
                    errors=tuple(errors),
                )

            return OrderCheckResult(
                valid=True,
                retcode=0,
                comment="OK",
                margin=round(req_margin, 4),
                free_margin_after=round(free_after, 4),
                margin_level_pct=round(margin_level_after, 2) if margin_level_after is not None else None,
                equity=round(metrics["equity"], 4),
                errors=(),
            )

    def order_send(self, request: OrderRequest) -> BrokerOrderResult:
        with self._lock:
            self._maybe_sleep_delay()
            self._ensure_connected()

            if request.idempotency_key in self._idempotency_cache:
                return self._idempotency_cache[request.idempotency_key].model_copy(deep=True)

            if self.faults.inject_timeout:
                raise AmbiguousExecutionError(
                    "Simulated execution timeout during order_send.",
                    error_code="TIMEOUT",
                    order_request_id=request.order_request_id,
                    idempotency_key=request.idempotency_key,
                )

            if self.faults.inject_market_closed:
                return self._reject(request, RETCODE_MARKET_CLOSED, "MARKET_CLOSED", "Market is closed (injected).")

            if self.faults.inject_requote:
                return self._reject(request, RETCODE_REQUOTE, "REQUOTE", "Requote (injected).")

            if self.faults.inject_invalid_stops:
                return self._reject(request, RETCODE_INVALID_STOPS, "INVALID_STOPS", "Invalid stops (injected).")

            if self.faults.inject_insufficient_margin:
                return self._reject(
                    request, RETCODE_NO_MONEY, "INSUFFICIENT_MARGIN", "Insufficient margin (injected)."
                )

            if self.faults.inject_reject_code is not None:
                code = int(self.faults.inject_reject_code)
                return self._reject(request, code, f"REJECT_{code}", f"Broker reject code {code} (injected).")

            check = self.order_check(request)
            if not check.valid:
                err_code = check.errors[0] if check.errors else "ORDER_CHECK_FAILED"
                return self._reject(request, check.retcode, err_code, check.comment)

            canonical = self._canonical_symbol(request.symbol)
            spec = self._require_spec(canonical)
            now = self._now()

            if request.order_type in ("LIMIT", "STOP"):
                assert request.price is not None
                order_id = self._next_order_id()
                ticket = self._next_ticket()
                pending = PendingOrderInfo(
                    order_id=order_id,
                    order_request_id=request.order_request_id,
                    broker_ticket=ticket,
                    account_id=self._account_id,
                    account_mode=request.account_mode,
                    symbol=canonical,
                    side=request.side,
                    order_type=request.order_type,
                    volume=request.volume,
                    price=round(request.price, spec.digits),
                    stop_loss=None if self.faults.inject_missing_sl_tp else round(request.stop_loss, spec.digits),
                    take_profit=None if self.faults.inject_missing_sl_tp else round(request.take_profit, spec.digits),
                    magic_number=request.magic_number,
                    comment=request.comment[:31],
                    status="PENDING",
                    created_at=now,
                )
                self._pending_orders[ticket] = pending
                result = BrokerOrderResult(
                    order_id=order_id,
                    order_request_id=request.order_request_id,
                    broker_ticket=ticket,
                    status="SUBMITTED",
                    filled_price=None,
                    filled_volume=0.0,
                    slippage_points=0.0,
                    commission_usd=0.0,
                    protection_verified=not self.faults.inject_missing_sl_tp,
                    executed_at=now,
                    retcode=RETCODE_PLACED,
                    raw_comment="Pending order placed",
                )
                if self.faults.inject_ambiguous_fill:
                    raise AmbiguousExecutionError(
                        "Simulated ambiguous pending placement: order accepted before connection dropped.",
                        error_code="AMBIGUOUS_FILL",
                        order_request_id=request.order_request_id,
                        idempotency_key=request.idempotency_key,
                        broker_ticket=ticket,
                    )
                self._idempotency_cache[request.idempotency_key] = result
                return result

            # Market execution path.
            fill_volume = request.volume
            is_partial = False
            if self.faults.inject_partial_fill_ratio is not None:
                ratio = float(self.faults.inject_partial_fill_ratio)
                if not (0.0 < ratio < 1.0):
                    return self._reject(
                        request,
                        RETCODE_INVALID_VOLUME,
                        "INVALID_PARTIAL_RATIO",
                        f"Partial fill ratio must be in (0, 1), got {ratio}.",
                    )
                raw_partial = request.volume * ratio
                steps = math.floor((raw_partial + 1e-12) / spec.volume_step)
                fill_volume = round(steps * spec.volume_step, 8)
                if fill_volume < spec.volume_min:
                    return self._reject(
                        request,
                        RETCODE_INVALID_VOLUME,
                        "PARTIAL_BELOW_MIN_VOLUME",
                        f"Partial fill volume {fill_volume} below volume_min {spec.volume_min}.",
                    )
                is_partial = fill_volume < request.volume - 1e-12

            quote = self._quotes[canonical]
            raw_market = quote.ask if request.side == OrderSide.BUY else quote.bid
            fill_price = round(self._apply_slippage(raw_market, request.side, spec), spec.digits)
            sl = None if self.faults.inject_missing_sl_tp else round(request.stop_loss, spec.digits)
            tp = None if self.faults.inject_missing_sl_tp else round(request.take_profit, spec.digits)
            protection_verified = not self.faults.inject_missing_sl_tp
            order_id = self._next_order_id()

            pos_or_ticket, deal = self._execute_market_fill(
                symbol=canonical,
                side=request.side,
                volume=fill_volume,
                fill_price=fill_price,
                stop_loss=sl,
                take_profit=tp,
                magic_number=request.magic_number,
                comment=request.comment[:31],
                order_id=order_id,
                executed_at=now,
                protection_verified=protection_verified,
            )

            ticket = pos_or_ticket if isinstance(pos_or_ticket, str) else (pos_or_ticket.broker_ticket or pos_or_ticket.position_id)
            slippage_pts = abs(fill_price - raw_market) / spec.point

            result = BrokerOrderResult(
                order_id=order_id,
                order_request_id=request.order_request_id,
                broker_ticket=ticket,
                status="PARTIAL" if is_partial else "FILLED",
                filled_price=fill_price,
                filled_volume=fill_volume,
                slippage_points=round(slippage_pts, 2),
                commission_usd=deal.commission,
                protection_verified=protection_verified,
                executed_at=now,
                retcode=RETCODE_DONE_PARTIAL if is_partial else RETCODE_DONE,
                raw_comment="Partial fill" if is_partial else "Filled",
            )

            if self.faults.inject_ambiguous_fill:
                raise AmbiguousExecutionError(
                    "Simulated ambiguous fill: order executed silently before response failed.",
                    error_code="AMBIGUOUS_FILL",
                    order_request_id=request.order_request_id,
                    idempotency_key=request.idempotency_key,
                    broker_ticket=ticket,
                )

            self._idempotency_cache[request.idempotency_key] = result
            return result

    def order_modify(
        self,
        ticket: str,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        price: float | None = None,
    ) -> BrokerOrderResult:
        with self._lock:
            self._maybe_sleep_delay()
            self._ensure_connected()
            if self.faults.inject_timeout:
                raise AmbiguousExecutionError(
                    "Simulated timeout during order_modify.",
                    error_code="TIMEOUT",
                    broker_ticket=ticket,
                )

            if ticket in self._positions:
                pos = self._positions[ticket]
                self._assert_ownership(pos.magic_number, ticket)
                spec = self._require_spec(pos.symbol)
                new_sl = round(stop_loss, spec.digits) if stop_loss is not None else pos.stop_loss
                new_tp = round(take_profit, spec.digits) if take_profit is not None else pos.take_profit
                quote = self._quotes[pos.symbol]
                ref_price = quote.bid if pos.side == OrderSide.BUY else quote.ask
                stop_err = self._validate_stops(pos.side, ref_price, new_sl, new_tp, spec)
                if stop_err:
                    return BrokerOrderResult(
                        order_id=self._next_order_id(),
                        order_request_id="",
                        broker_ticket=ticket,
                        status="REJECTED",
                        error_code="INVALID_STOPS",
                        error_message=stop_err,
                        retcode=RETCODE_INVALID_STOPS,
                        raw_comment=stop_err,
                        executed_at=self._now(),
                    )
                updated = pos.model_copy(
                    update={
                        "stop_loss": new_sl,
                        "take_profit": new_tp,
                        "protection_verified": (new_sl is not None and new_tp is not None),
                    }
                )
                self._positions[ticket] = updated
                return BrokerOrderResult(
                    order_id=self._next_order_id(),
                    order_request_id="",
                    broker_ticket=ticket,
                    status="FILLED",
                    filled_price=pos.entry_price,
                    filled_volume=pos.volume,
                    protection_verified=updated.protection_verified,
                    retcode=RETCODE_DONE,
                    raw_comment="Position modified",
                    executed_at=self._now(),
                )

            if ticket in self._pending_orders:
                pending = self._pending_orders[ticket]
                self._assert_ownership(pending.magic_number, ticket)
                spec = self._require_spec(pending.symbol)
                quote = self._quotes[pending.symbol]
                market_ref = quote.ask if pending.side == OrderSide.BUY else quote.bid
                if spec.freeze_level_points > 0:
                    if abs(pending.price - market_ref) < spec.freeze_level_points * spec.point:
                        return BrokerOrderResult(
                            order_id=pending.order_id,
                            order_request_id=pending.order_request_id,
                            broker_ticket=ticket,
                            status="REJECTED",
                            error_code="FROZEN",
                            error_message="Pending order is within freeze level.",
                            retcode=RETCODE_FROZEN,
                            raw_comment="Order frozen",
                            executed_at=self._now(),
                        )
                new_price = round(price, spec.digits) if price is not None else pending.price
                new_sl = round(stop_loss, spec.digits) if stop_loss is not None else pending.stop_loss
                new_tp = round(take_profit, spec.digits) if take_profit is not None else pending.take_profit
                stop_err = self._validate_stops(pending.side, new_price, new_sl, new_tp, spec)
                if stop_err:
                    return BrokerOrderResult(
                        order_id=pending.order_id,
                        order_request_id=pending.order_request_id,
                        broker_ticket=ticket,
                        status="REJECTED",
                        error_code="INVALID_STOPS",
                        error_message=stop_err,
                        retcode=RETCODE_INVALID_STOPS,
                        raw_comment=stop_err,
                        executed_at=self._now(),
                    )
                self._pending_orders[ticket] = pending.model_copy(
                    update={"price": new_price, "stop_loss": new_sl, "take_profit": new_tp}
                )
                return BrokerOrderResult(
                    order_id=pending.order_id,
                    order_request_id=pending.order_request_id,
                    broker_ticket=ticket,
                    status="SUBMITTED",
                    protection_verified=(new_sl is not None and new_tp is not None),
                    retcode=RETCODE_DONE,
                    raw_comment="Pending order modified",
                    executed_at=self._now(),
                )

            return BrokerOrderResult(
                order_id=self._next_order_id(),
                order_request_id="",
                broker_ticket=ticket,
                status="REJECTED",
                error_code="TICKET_NOT_FOUND",
                error_message=f"Ticket {ticket} not found.",
                retcode=RETCODE_REJECT,
                raw_comment="Ticket not found",
                executed_at=self._now(),
            )

    def order_cancel(self, ticket: str) -> BrokerOrderResult:
        with self._lock:
            self._maybe_sleep_delay()
            self._ensure_connected()
            if self.faults.inject_timeout:
                raise AmbiguousExecutionError(
                    "Simulated timeout during order_cancel.",
                    error_code="TIMEOUT",
                    broker_ticket=ticket,
                )
            pending = self._pending_orders.get(ticket)
            if pending is None:
                return BrokerOrderResult(
                    order_id=self._next_order_id(),
                    order_request_id="",
                    broker_ticket=ticket,
                    status="REJECTED",
                    error_code="ORDER_NOT_FOUND",
                    error_message=f"Pending order {ticket} not found.",
                    retcode=RETCODE_REJECT,
                    raw_comment="Order not found",
                    executed_at=self._now(),
                )
            self._assert_ownership(pending.magic_number, ticket)
            spec = self._require_spec(pending.symbol)
            quote = self._quotes[pending.symbol]
            market_ref = quote.ask if pending.side == OrderSide.BUY else quote.bid
            if spec.freeze_level_points > 0 and abs(pending.price - market_ref) < spec.freeze_level_points * spec.point:
                return BrokerOrderResult(
                    order_id=pending.order_id,
                    order_request_id=pending.order_request_id,
                    broker_ticket=ticket,
                    status="REJECTED",
                    error_code="FROZEN",
                    error_message="Pending order is within freeze level.",
                    retcode=RETCODE_FROZEN,
                    raw_comment="Order frozen",
                    executed_at=self._now(),
                )
            self._pending_orders.pop(ticket, None)
            return BrokerOrderResult(
                order_id=pending.order_id,
                order_request_id=pending.order_request_id,
                broker_ticket=ticket,
                status="CANCELLED",
                retcode=RETCODE_DONE,
                raw_comment="Pending order cancelled",
                executed_at=self._now(),
            )

    def close_position(
        self,
        ticket: str,
        volume: float | None = None,
        deviation_points: int | None = None,
        comment: str = "NEXUS_CLOSE",
    ) -> BrokerOrderResult:
        with self._lock:
            self._maybe_sleep_delay()
            self._ensure_connected()
            if self.faults.inject_timeout:
                raise AmbiguousExecutionError(
                    "Simulated timeout during close_position.",
                    error_code="TIMEOUT",
                    broker_ticket=ticket,
                )
            pos = self._positions.get(ticket)
            if pos is None:
                return BrokerOrderResult(
                    order_id=self._next_order_id(),
                    order_request_id="",
                    broker_ticket=ticket,
                    status="REJECTED",
                    error_code="POSITION_NOT_FOUND",
                    error_message=f"Open position {ticket} not found.",
                    retcode=RETCODE_REJECT,
                    raw_comment="Position not found",
                    executed_at=self._now(),
                )
            self._assert_ownership(pos.magic_number, ticket)

            close_vol = pos.volume if volume is None else float(volume)
            if close_vol <= 0 or close_vol > pos.volume + 1e-12:
                return BrokerOrderResult(
                    order_id=self._next_order_id(),
                    order_request_id="",
                    broker_ticket=ticket,
                    status="REJECTED",
                    error_code="INVALID_VOLUME",
                    error_message=f"Invalid close volume {close_vol} for position volume {pos.volume}.",
                    retcode=RETCODE_INVALID_VOLUME,
                    raw_comment="Invalid close volume",
                    executed_at=self._now(),
                )
            spec = self._require_spec(pos.symbol)
            quote = self._quotes[pos.symbol]
            close_side = OrderSide.SELL if pos.side == OrderSide.BUY else OrderSide.BUY
            raw_exit = quote.bid if pos.side == OrderSide.BUY else quote.ask
            exit_price = round(self._apply_slippage(raw_exit, close_side, spec), spec.digits)
            slippage_pts = abs(exit_price - raw_exit) / spec.point

            _, deal = self._close_position_internal(
                ticket=ticket,
                volume=min(close_vol, pos.volume),
                exit_price=exit_price,
                executed_at=self._now(),
                comment=comment[:31],
            )
            return BrokerOrderResult(
                order_id=deal.order_id,
                order_request_id="",
                broker_ticket=ticket,
                status="PARTIAL" if ticket in self._positions else "FILLED",
                filled_price=deal.price,
                filled_volume=deal.volume,
                slippage_points=round(slippage_pts, 2),
                commission_usd=deal.commission,
                protection_verified=True,
                retcode=RETCODE_DONE_PARTIAL if ticket in self._positions else RETCODE_DONE,
                raw_comment="Position closed",
                executed_at=deal.executed_at,
            )

    def recover_connection(
        self,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
    ) -> bool:
        with self._lock:
            for attempt in range(max(1, max_attempts)):
                if not self.faults.inject_disconnect:
                    self._connected = True
                    return True
                if attempt < max_attempts - 1 and backoff_seconds > 0:
                    time.sleep(min(backoff_seconds, 0.05))
            self._connected = False
            return False

    # --- Internal helpers ---

    def _now(self) -> datetime:
        return self._current_time if self._current_time is not None else utc_now()

    def _next_ticket(self) -> str:
        self._ticket_seq += 1
        return str(self._ticket_seq)

    def _next_deal_id(self) -> str:
        self._deal_seq += 1
        return f"D{self._deal_seq}"

    def _next_order_id(self) -> str:
        self._order_seq += 1
        return f"O{self._order_seq}"

    def _canonical_symbol(self, symbol: str) -> str:
        clean = symbol.strip()
        if clean in self._reverse_symbol_map:
            return self._reverse_symbol_map[clean]
        upper = clean.upper()
        if upper in self._reverse_symbol_map:
            return self._reverse_symbol_map[upper]
        return upper

    def _require_spec(self, canonical_symbol: str) -> SymbolSpec:
        spec = self._specs.get(canonical_symbol)
        if spec is None:
            raise BrokerError(f"Unknown symbol: {canonical_symbol}", error_code="UNKNOWN_SYMBOL")
        return spec

    def _ensure_connected(self) -> None:
        if self.faults.inject_disconnect:
            self._connected = False
            raise BrokerConnectionError(
                "Simulated broker connection lost (injected fault).",
                error_code="DISCONNECTED",
            )
        if not self._connected:
            raise BrokerConnectionError(
                "Simulated broker is not initialized. Call initialize() first.",
                error_code="NOT_INITIALIZED",
            )

    def _assert_ownership(self, position_magic: int, ticket: str) -> None:
        if position_magic != self._magic_number:
            raise BrokerSafetyViolation(
                f"Refusing to mutate foreign-magic ticket {ticket} (magic={position_magic}, own={self._magic_number}).",
                error_code="OWNERSHIP_VIOLATION",
                details={"ticket": ticket, "position_magic": position_magic, "own_magic": self._magic_number},
            )

    def _maybe_sleep_delay(self) -> None:
        if self._simulate_delay_sleep and self._execution_delay_ms > 0:
            time.sleep(self._execution_delay_ms / 1000.0)

    def _reject(
        self,
        request: OrderRequest,
        retcode: int,
        error_code: str,
        message: str,
    ) -> BrokerOrderResult:
        if self._raise_on_reject:
            raise OrderRejectedError(
                message,
                error_code=error_code,
                details={"retcode": retcode, "order_request_id": request.order_request_id},
            )
        return BrokerOrderResult(
            order_id=self._next_order_id(),
            order_request_id=request.order_request_id,
            broker_ticket=None,
            status="REJECTED",
            filled_price=None,
            filled_volume=0.0,
            error_code=error_code,
            error_message=message,
            protection_verified=False,
            retcode=retcode,
            raw_comment=message,
            executed_at=self._now(),
        )

    def _apply_slippage(self, price: float, exec_side: OrderSide, spec: SymbolSpec) -> float:
        if self._slippage_points <= 0:
            return price
        delta = self._slippage_points * spec.point
        return price + delta if exec_side == OrderSide.BUY else max(spec.point, price - delta)

    def _validate_volume(self, volume: float, spec: SymbolSpec) -> str | None:
        if volume < spec.volume_min - 1e-12:
            return f"Volume {volume} below minimum {spec.volume_min}."
        if volume > spec.volume_max + 1e-12:
            return f"Volume {volume} above maximum {spec.volume_max}."
        steps = round((volume - spec.volume_min) / spec.volume_step)
        expected = spec.volume_min + steps * spec.volume_step
        if abs(volume - expected) > 1e-6:
            return f"Volume {volume} does not align with volume_step {spec.volume_step}."
        return None

    def _reference_price_for_request(self, canonical: str, request: OrderRequest) -> float | None:
        if request.order_type in ("LIMIT", "STOP"):
            return request.price
        quote = self._quotes[canonical]
        return quote.ask if request.side == OrderSide.BUY else quote.bid

    def _validate_stops(
        self,
        side: OrderSide,
        ref_price: float,
        stop_loss: float | None,
        take_profit: float | None,
        spec: SymbolSpec,
    ) -> str | None:
        min_dist = spec.stops_level_points * spec.point
        tol = spec.point * 1e-3
        if stop_loss is not None:
            if stop_loss <= 0:
                return "Stop loss must be positive."
            if side == OrderSide.BUY:
                if stop_loss >= ref_price:
                    return f"BUY stop_loss ({stop_loss}) must be below reference price ({ref_price})."
                if (ref_price - stop_loss) + tol < min_dist:
                    return f"BUY stop_loss distance below stops_level ({spec.stops_level_points} pts)."
            else:
                if stop_loss <= ref_price:
                    return f"SELL stop_loss ({stop_loss}) must be above reference price ({ref_price})."
                if (stop_loss - ref_price) + tol < min_dist:
                    return f"SELL stop_loss distance below stops_level ({spec.stops_level_points} pts)."
        if take_profit is not None:
            if take_profit <= 0:
                return "Take profit must be positive."
            if side == OrderSide.BUY:
                if take_profit <= ref_price:
                    return f"BUY take_profit ({take_profit}) must be above reference price ({ref_price})."
                if (take_profit - ref_price) + tol < min_dist:
                    return f"BUY take_profit distance below stops_level ({spec.stops_level_points} pts)."
            else:
                if take_profit >= ref_price:
                    return f"SELL take_profit ({take_profit}) must be below reference price ({ref_price})."
                if (ref_price - take_profit) + tol < min_dist:
                    return f"SELL take_profit distance below stops_level ({spec.stops_level_points} pts)."
        return None

    def _calc_margin_internal(
        self,
        canonical: str,
        side: OrderSide,
        volume: float,
        price: float | None = None,
    ) -> float:
        spec = self._require_spec(canonical)
        quote = self._quotes[canonical]
        exec_price = price if price is not None else (quote.ask if side == OrderSide.BUY else quote.bid)
        base_notional = volume * spec.contract_size
        if spec.base_currency.upper() == self._currency:
            usd_notional = base_notional
        elif spec.quote_currency.upper() == self._currency:
            usd_notional = base_notional * exec_price
        else:
            usd_notional = base_notional * exec_price
        return usd_notional / self._leverage

    def _calc_profit_internal(
        self,
        canonical: str,
        side: OrderSide,
        volume: float,
        open_price: float,
        close_price: float,
    ) -> float:
        spec = self._require_spec(canonical)
        diff = (close_price - open_price) if side == OrderSide.BUY else (open_price - close_price)
        raw_profit = diff * volume * spec.contract_size
        if spec.quote_currency.upper() == self._currency:
            return raw_profit
        if spec.base_currency.upper() == self._currency and close_price > 0:
            return raw_profit / close_price
        return (diff / spec.tick_size) * spec.tick_value * volume

    def _compute_account_metrics(self) -> dict[str, float | None]:
        unrealized_total = 0.0
        margin_total = 0.0
        for pos in self._positions.values():
            quote = self._quotes[pos.symbol]
            mark = quote.bid if pos.side == OrderSide.BUY else quote.ask
            unrealized = self._calc_profit_internal(pos.symbol, pos.side, pos.volume, pos.entry_price, mark)
            unrealized_total += unrealized + pos.swap
            margin_total += self._calc_margin_internal(pos.symbol, pos.side, pos.volume, pos.entry_price)
        equity = self._balance + unrealized_total
        free_margin = equity - margin_total
        margin_level_pct = (equity / margin_total * 100.0) if margin_total > 0 else None
        return {
            "equity": equity,
            "margin": margin_total,
            "free_margin": free_margin,
            "margin_level_pct": margin_level_pct,
        }

    def _revalue_positions(self, symbol: str | None = None) -> None:
        for ticket in list(self._positions.keys()):
            pos = self._positions[ticket]
            if symbol is not None and pos.symbol != symbol:
                continue
            quote = self._quotes[pos.symbol]
            mark = quote.bid if pos.side == OrderSide.BUY else quote.ask
            pnl = self._calc_profit_internal(pos.symbol, pos.side, pos.volume, pos.entry_price, mark)
            self._positions[ticket] = pos.model_copy(
                update={
                    "current_price": mark,
                    "unrealized_pnl": round(pnl, 4),
                }
            )

    def _half_commission(self, spec: SymbolSpec, volume: float) -> float:
        return round((spec.commission_per_lot_usd * volume) / 2.0, 4)

    def _execute_market_fill(
        self,
        *,
        symbol: str,
        side: OrderSide,
        volume: float,
        fill_price: float,
        stop_loss: float | None,
        take_profit: float | None,
        magic_number: int,
        comment: str,
        order_id: str,
        executed_at: datetime,
        protection_verified: bool,
    ) -> tuple[BrokerPositionInfo | str, BrokerDealInfo]:
        if self._margin_mode == "NETTING":
            existing_ticket = next(
                (t for t, p in self._positions.items() if p.symbol == symbol),
                None,
            )
            if existing_ticket is not None:
                existing = self._positions[existing_ticket]
                if existing.side == side:
                    # Increase netted position using volume-weighted average entry.
                    spec = self._require_spec(symbol)
                    comm = self._half_commission(spec, volume)
                    self._balance -= comm
                    total_vol = round(existing.volume + volume, 8)
                    avg_entry = (
                        existing.entry_price * existing.volume + fill_price * volume
                    ) / total_vol
                    updated = existing.model_copy(
                        update={
                            "volume": total_vol,
                            "entry_price": round(avg_entry, spec.digits),
                            "stop_loss": stop_loss if stop_loss is not None else existing.stop_loss,
                            "take_profit": take_profit if take_profit is not None else existing.take_profit,
                            "commission": round(existing.commission + comm, 4),
                            "protection_verified": protection_verified,
                        }
                    )
                    self._positions[existing_ticket] = updated
                    deal = BrokerDealInfo(
                        deal_id=self._next_deal_id(),
                        order_id=order_id,
                        position_id=existing_ticket,
                        account_id=self._account_id,
                        account_mode=self._account_mode,
                        broker_deal_ticket=self._next_ticket(),
                        symbol=symbol,
                        side=side,
                        entry_type="IN",
                        volume=volume,
                        price=fill_price,
                        commission=comm,
                        swap=0.0,
                        profit=0.0,
                        magic_number=magic_number,
                        comment=comment,
                        executed_at=executed_at,
                    )
                    self._deals.append(deal)
                    self._revalue_positions(symbol)
                    return updated, deal

                # Opposite side: reduce, close, or flip netted position.
                close_qty = min(existing.volume, volume)
                closed_pos, close_deal = self._close_position_internal(
                    ticket=existing_ticket,
                    volume=close_qty,
                    exit_price=fill_price,
                    executed_at=executed_at,
                    comment=comment,
                    order_id=order_id,
                )
                remaining = round(volume - close_qty, 8)
                if remaining > 1e-12:
                    new_pos, _ = self._open_position_from_fill(
                        symbol=symbol,
                        side=side,
                        volume=remaining,
                        fill_price=fill_price,
                        stop_loss=stop_loss,
                        take_profit=take_profit,
                        magic_number=magic_number,
                        comment=comment,
                        order_id=order_id,
                        executed_at=executed_at,
                        protection_verified=protection_verified,
                    )
                    return new_pos, close_deal
                return closed_pos.broker_ticket or existing_ticket, close_deal

        return self._open_position_from_fill(
            symbol=symbol,
            side=side,
            volume=volume,
            fill_price=fill_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            magic_number=magic_number,
            comment=comment,
            order_id=order_id,
            executed_at=executed_at,
            protection_verified=protection_verified,
        )

    def _open_position_from_fill(
        self,
        *,
        symbol: str,
        side: OrderSide,
        volume: float,
        fill_price: float,
        stop_loss: float | None,
        take_profit: float | None,
        magic_number: int,
        comment: str,
        order_id: str,
        executed_at: datetime,
        protection_verified: bool,
    ) -> tuple[BrokerPositionInfo, BrokerDealInfo]:
        spec = self._require_spec(symbol)
        ticket = self._next_ticket()
        comm = self._half_commission(spec, volume)
        self._balance -= comm
        quote = self._quotes[symbol]
        mark = quote.bid if side == OrderSide.BUY else quote.ask
        unrealized = self._calc_profit_internal(symbol, side, volume, fill_price, mark)
        pos = BrokerPositionInfo(
            position_id=ticket,
            account_id=self._account_id,
            account_mode=self._account_mode,
            broker_ticket=ticket,
            symbol=symbol,
            side=side,
            volume=volume,
            entry_price=fill_price,
            current_price=mark,
            stop_loss=stop_loss,
            take_profit=take_profit,
            unrealized_pnl=round(unrealized, 4),
            realized_pnl=0.0,
            swap=0.0,
            commission=comm,
            protection_verified=protection_verified,
            status="OPEN",
            magic_number=magic_number,
            comment=comment,
            opened_at=executed_at,
        )
        self._positions[ticket] = pos
        deal = BrokerDealInfo(
            deal_id=self._next_deal_id(),
            order_id=order_id,
            position_id=ticket,
            account_id=self._account_id,
            account_mode=self._account_mode,
            broker_deal_ticket=self._next_ticket(),
            symbol=symbol,
            side=side,
            entry_type="IN",
            volume=volume,
            price=fill_price,
            commission=comm,
            swap=0.0,
            profit=0.0,
            magic_number=magic_number,
            comment=comment,
            executed_at=executed_at,
        )
        self._deals.append(deal)
        return pos, deal

    def _close_position_internal(
        self,
        *,
        ticket: str,
        volume: float,
        exit_price: float,
        executed_at: datetime,
        comment: str,
        order_id: str | None = None,
    ) -> tuple[BrokerPositionInfo, BrokerDealInfo]:
        pos = self._positions[ticket]
        spec = self._require_spec(pos.symbol)
        close_vol = min(volume, pos.volume)
        fraction = close_vol / pos.volume
        gross_pnl = round(
            self._calc_profit_internal(pos.symbol, pos.side, close_vol, pos.entry_price, exit_price),
            4,
        )
        exit_comm = self._half_commission(spec, close_vol)
        swap_part = round(pos.swap * fraction, 4)
        self._balance += gross_pnl - exit_comm + swap_part

        deal = BrokerDealInfo(
            deal_id=self._next_deal_id(),
            order_id=order_id or self._next_order_id(),
            position_id=ticket,
            account_id=self._account_id,
            account_mode=self._account_mode,
            broker_deal_ticket=self._next_ticket(),
            symbol=pos.symbol,
            side=OrderSide.SELL if pos.side == OrderSide.BUY else OrderSide.BUY,
            entry_type="OUT",
            volume=close_vol,
            price=exit_price,
            commission=exit_comm,
            swap=swap_part,
            profit=gross_pnl,
            magic_number=pos.magic_number,
            comment=comment,
            executed_at=executed_at,
        )
        self._deals.append(deal)

        remaining = round(pos.volume - close_vol, 8)
        if remaining <= 1e-12:
            closed_pos = pos.model_copy(
                update={
                    "current_price": exit_price,
                    "unrealized_pnl": 0.0,
                    "realized_pnl": round(pos.realized_pnl + gross_pnl, 4),
                    "commission": round(pos.commission + exit_comm, 4),
                    "status": "CLOSED",
                    "closed_at": executed_at,
                }
            )
            self._positions.pop(ticket, None)
            return closed_pos, deal

        updated_pos = pos.model_copy(
            update={
                "volume": remaining,
                "current_price": exit_price,
                "realized_pnl": round(pos.realized_pnl + gross_pnl, 4),
                "swap": round(pos.swap - swap_part, 4),
                "commission": round(pos.commission + exit_comm, 4),
            }
        )
        self._positions[ticket] = updated_pos
        self._revalue_positions(pos.symbol)
        return updated_pos, deal

    def _check_pending_orders_quote(
        self,
        symbol: str,
        bid: float,
        ask: float,
        ts: datetime,
    ) -> list[CandleExecutionEvent]:
        spec = self._require_spec(symbol)
        events: list[CandleExecutionEvent] = []
        for ticket in list(self._pending_orders.keys()):
            pending = self._pending_orders.get(ticket)
            if pending is None or pending.symbol != symbol or pending.status != "PENDING":
                continue
            triggered = False
            fill_price = pending.price
            if pending.side == OrderSide.BUY and pending.order_type == "LIMIT" and ask <= pending.price:
                triggered = True
                fill_price = ask
            elif pending.side == OrderSide.SELL and pending.order_type == "LIMIT" and bid >= pending.price:
                triggered = True
                fill_price = bid
            elif pending.side == OrderSide.BUY and pending.order_type == "STOP" and ask >= pending.price:
                triggered = True
                fill_price = self._apply_slippage(ask, OrderSide.BUY, spec)
            elif pending.side == OrderSide.SELL and pending.order_type == "STOP" and bid <= pending.price:
                triggered = True
                fill_price = self._apply_slippage(bid, OrderSide.SELL, spec)
            if not triggered:
                continue
            req_margin = self._calc_margin_internal(symbol, pending.side, pending.volume, fill_price)
            if req_margin > self._compute_account_metrics()["free_margin"]:
                self._pending_orders.pop(ticket, None)
                continue
            pos, deal = self._open_position_from_fill(
                symbol=symbol,
                side=pending.side,
                volume=pending.volume,
                fill_price=round(fill_price, spec.digits),
                stop_loss=pending.stop_loss,
                take_profit=pending.take_profit,
                magic_number=pending.magic_number,
                comment=pending.comment,
                order_id=pending.order_id,
                executed_at=ts,
                protection_verified=(pending.stop_loss is not None and pending.take_profit is not None),
            )
            self._pending_orders.pop(ticket, None)
            events.append(
                CandleExecutionEvent(
                    event_type="PENDING_FILLED",
                    ticket=pos.broker_ticket or pos.position_id,
                    symbol=symbol,
                    side=pos.side,
                    volume=pos.volume,
                    price=pos.entry_price,
                    pnl_usd=0.0,
                    commission_usd=deal.commission,
                    swap_usd=0.0,
                    ambiguous_bar=False,
                    timestamp_utc=ts,
                    deal=deal,
                    position=pos,
                )
            )
        return events

    def _check_sl_tp_quote(
        self,
        symbol: str,
        bid: float,
        ask: float,
        ts: datetime,
    ) -> list[CandleExecutionEvent]:
        spec = self._require_spec(symbol)
        events: list[CandleExecutionEvent] = []
        for ticket in list(self._positions.keys()):
            pos = self._positions.get(ticket)
            if pos is None or pos.symbol != symbol:
                continue
            exit_ref = bid if pos.side == OrderSide.BUY else ask
            sl_hit = pos.stop_loss is not None and (
                exit_ref <= pos.stop_loss if pos.side == OrderSide.BUY else exit_ref >= pos.stop_loss
            )
            tp_hit = pos.take_profit is not None and (
                exit_ref >= pos.take_profit if pos.side == OrderSide.BUY else exit_ref <= pos.take_profit
            )
            if not sl_hit and not tp_hit:
                continue
            event_type: Literal["SL_TRIGGERED", "TP_TRIGGERED"] = "SL_TRIGGERED" if sl_hit else "TP_TRIGGERED"
            close_side = OrderSide.SELL if pos.side == OrderSide.BUY else OrderSide.BUY
            exit_price = round(
                self._apply_slippage(exit_ref, close_side, spec) if sl_hit else exit_ref,
                spec.digits,
            )
            closed_pos, deal = self._close_position_internal(
                ticket=ticket,
                volume=pos.volume,
                exit_price=exit_price,
                executed_at=ts,
                comment=event_type,
            )
            events.append(
                CandleExecutionEvent(
                    event_type=event_type,
                    ticket=ticket,
                    symbol=symbol,
                    side=pos.side,
                    volume=deal.volume,
                    price=deal.price,
                    pnl_usd=deal.profit,
                    commission_usd=deal.commission,
                    swap_usd=deal.swap,
                    ambiguous_bar=False,
                    timestamp_utc=ts,
                    deal=deal,
                    position=closed_pos,
                )
            )
        return events

    def _check_stop_out(self, ts: datetime) -> list[CandleExecutionEvent]:
        events: list[CandleExecutionEvent] = []
        while self._positions:
            metrics = self._compute_account_metrics()
            ml = metrics["margin_level_pct"]
            if ml is None or ml > self._stop_out_level_pct:
                break
            # Liquidate the largest losing position first (standard MT5 stop-out rule).
            worst_ticket = min(
                self._positions.keys(),
                key=lambda t: self._positions[t].unrealized_pnl + self._positions[t].swap,
            )
            pos = self._positions[worst_ticket]
            quote = self._quotes[pos.symbol]
            exit_price = quote.bid if pos.side == OrderSide.BUY else quote.ask
            closed_pos, deal = self._close_position_internal(
                ticket=worst_ticket,
                volume=pos.volume,
                exit_price=exit_price,
                executed_at=ts,
                comment="STOP_OUT",
            )
            events.append(
                CandleExecutionEvent(
                    event_type="STOP_OUT",
                    ticket=worst_ticket,
                    symbol=pos.symbol,
                    side=pos.side,
                    volume=deal.volume,
                    price=deal.price,
                    pnl_usd=deal.profit,
                    commission_usd=deal.commission,
                    swap_usd=deal.swap,
                    ambiguous_bar=False,
                    timestamp_utc=ts,
                    deal=deal,
                    position=closed_pos,
                )
            )
        return events
