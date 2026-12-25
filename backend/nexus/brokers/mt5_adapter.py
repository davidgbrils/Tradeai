"""Production-ready Windows MetaTrader 5 broker adapter with lazy imports and thread serialization."""

from __future__ import annotations

import concurrent.futures
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Literal, TypeVar

import structlog
from pydantic import SecretStr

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
    MT5UnavailableError,
    OrderCheckResult,
    PendingOrderInfo,
)
from nexus.config import NexusSettings, get_settings
from nexus.schemas.common import AccountMode, DataSourceType, OrderSide, Timeframe, utc_now
from nexus.schemas.market import Candle, SymbolSpec, Tick
from nexus.schemas.trading import OrderRequest
from nexus.security.secrets import redact_dict

logger = structlog.get_logger(__name__)
_T = TypeVar("_T")

_SYMBOL_FILLING_FOK = 1
_SYMBOL_FILLING_IOC = 2

_TRADE_RETCODE_DONE = 10009
_TRADE_RETCODE_PLACED = 10008
_TRADE_RETCODE_DONE_PARTIAL = 10010
_TRADE_RETCODE_TIMEOUT = 10012
_TRADE_RETCODE_CONNECTION = 10031

_TF_SECONDS: dict[Timeframe, int] = {
    Timeframe.M1: 60,
    Timeframe.M5: 300,
    Timeframe.M15: 900,
    Timeframe.M30: 1800,
    Timeframe.H1: 3600,
    Timeframe.H4: 14400,
    Timeframe.D1: 86400,
    Timeframe.W1: 604800,
}


def _mask_login(login: str | int | None) -> str:
    raw = str(login or "").strip()
    if not raw:
        return ""
    if len(raw) <= 4:
        return "****"
    return f"****{raw[-4:]}"


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _infer_pip_size(symbol: str, digits: int, point: float) -> float:
    upper = symbol.upper()
    if "XAU" in upper or "XAG" in upper:
        return round(point * 10, digits + 1) if digits >= 2 else point
    if digits in (3, 5):
        return round(point * 10, digits + 1)
    return point


class MT5BrokerAdapter(BrokerAdapter):
    """Windows-only MetaTrader 5 terminal adapter serialized onto one dedicated worker thread.

    Importing this module on Linux is always safe: ``MetaTrader5`` is lazily
    imported inside ``_import_mt5()`` and raises ``MT5UnavailableError`` when absent.
    """

    def __init__(
        self,
        *,
        account_id: str = "mt5-default",
        label: str = "MetaTrader 5 Account",
        account_mode: AccountMode = AccountMode.DEMO,
        terminal_path: str | None = None,
        login: str | int | None = None,
        password: str | SecretStr | None = None,
        server: str | None = None,
        magic_number: int | None = None,
        symbol_map: dict[str, str] | None = None,
        own_magic_only: bool = True,
        timeout_ms: int = 10_000,
        call_timeout_seconds: float = 15.0,
        settings: NexusSettings | None = None,
        mt5_module: Any | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self._account_id = account_id
        self._label = label
        self._account_mode = account_mode
        self._terminal_path = terminal_path if terminal_path is not None else cfg.MT5_TERMINAL_PATH
        raw_login = login if login is not None else cfg.MT5_LOGIN
        self._login: str = str(raw_login).strip() if raw_login not in (None, "") else ""
        raw_password = password if password is not None else cfg.MT5_PASSWORD
        if isinstance(raw_password, SecretStr):
            self._password: SecretStr | None = raw_password
        elif isinstance(raw_password, str) and raw_password:
            self._password = SecretStr(raw_password)
        else:
            self._password = None
        self._server = server if server is not None else cfg.MT5_SERVER
        self._magic_number = int(magic_number if magic_number is not None else cfg.MT5_MAGIC_NUMBER)
        self._symbol_map: dict[str, str] = {k.upper(): v for k, v in (symbol_map or {}).items()}
        self._reverse_symbol_map: dict[str, str] = {v: k for k, v in self._symbol_map.items()}
        self._own_magic_only = own_magic_only
        self._timeout_ms = int(timeout_ms)
        self._call_timeout_seconds = float(call_timeout_seconds)

        # All MT5 C-API calls are serialized through one lock and one dedicated thread.
        self._call_lock = threading.Lock()
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="nexus-mt5",
        )
        self._mt5_module: Any | None = mt5_module
        self._initialized = False

        self._capabilities = BrokerCapabilities(
            name="MT5BrokerAdapter",
            is_simulated=False,
            supports_live_trading=True,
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
            platform_requirement="win32 (MetaTrader 5 desktop terminal)",
        )

    @property
    def capabilities(self) -> BrokerCapabilities:
        return self._capabilities

    @property
    def magic_number(self) -> int:
        return self._magic_number

    def _import_mt5(self) -> Any:
        if self._mt5_module is not None:
            return self._mt5_module
        try:
            import MetaTrader5 as mt5  # type: ignore[import-not-found]
        except ImportError as exc:
            raise MT5UnavailableError(
                "MetaTrader5 package is Windows-only and not installed in this environment. "
                "Deploy on a Windows host with the MetaTrader 5 terminal to connect live or DEMO accounts.",
                error_code="MT5_UNAVAILABLE",
            ) from exc
        self._mt5_module = mt5
        return mt5

    def _run_mt5(
        self,
        fn: Callable[[Any], _T],
        *,
        is_order_mutation: bool = False,
        context: str = "mt5_call",
    ) -> _T:
        mt5 = self._import_mt5()
        with self._call_lock:
            future = self._executor.submit(fn, mt5)
            try:
                return future.result(timeout=self._call_timeout_seconds)
            except concurrent.futures.TimeoutError as exc:
                if is_order_mutation:
                    raise AmbiguousExecutionError(
                        f"MT5 call '{context}' timed out after {self._call_timeout_seconds}s; reconcile terminal state.",
                        error_code="MT5_TIMEOUT",
                    ) from exc
                raise BrokerConnectionError(
                    f"MT5 call '{context}' timed out after {self._call_timeout_seconds}s.",
                    error_code="MT5_TIMEOUT",
                ) from exc

    def _canonical_symbol(self, broker_symbol: str) -> str:
        return self._reverse_symbol_map.get(broker_symbol, broker_symbol.upper())

    def _timeframe_constant(self, mt5: Any, timeframe: Timeframe | str) -> tuple[Timeframe, Any]:
        tf = timeframe if isinstance(timeframe, Timeframe) else Timeframe(str(timeframe).upper().strip())
        mapping = {
            Timeframe.M1: getattr(mt5, "TIMEFRAME_M1", 1),
            Timeframe.M5: getattr(mt5, "TIMEFRAME_M5", 5),
            Timeframe.M15: getattr(mt5, "TIMEFRAME_M15", 15),
            Timeframe.M30: getattr(mt5, "TIMEFRAME_M30", 30),
            Timeframe.H1: getattr(mt5, "TIMEFRAME_H1", 16385),
            Timeframe.H4: getattr(mt5, "TIMEFRAME_H4", 16388),
            Timeframe.D1: getattr(mt5, "TIMEFRAME_D1", 16408),
            Timeframe.W1: getattr(mt5, "TIMEFRAME_W1", 32769),
        }
        return tf, mapping[tf]

    def _select_filling_mode(self, mt5: Any, sym_info: Any) -> int:
        bitmask = int(getattr(sym_info, "filling_mode", 0) or 0)
        if bitmask & _SYMBOL_FILLING_FOK:
            return int(getattr(mt5, "ORDER_FILLING_FOK", 0))
        if bitmask & _SYMBOL_FILLING_IOC:
            return int(getattr(mt5, "ORDER_FILLING_IOC", 1))
        return int(getattr(mt5, "ORDER_FILLING_RETURN", 2))

    def _map_trade_mode(self, mt5: Any, raw_mode: int) -> BrokerTradeMode:
        demo = int(getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0))
        contest = int(getattr(mt5, "ACCOUNT_TRADE_MODE_CONTEST", 1))
        real = int(getattr(mt5, "ACCOUNT_TRADE_MODE_REAL", 2))
        if raw_mode == demo:
            return BrokerTradeMode.DEMO
        if raw_mode == contest:
            return BrokerTradeMode.CONTEST
        if raw_mode == real:
            return BrokerTradeMode.REAL
        raise BrokerError(f"Unrecognized MT5 account trade_mode: {raw_mode}", error_code="UNKNOWN_TRADE_MODE")

    def _map_margin_mode(self, mt5: Any, raw_mode: int) -> Literal["HEDGING", "NETTING"]:
        hedging = int(getattr(mt5, "ACCOUNT_MARGIN_MODE_RETAIL_HEDGING", 2))
        return "HEDGING" if raw_mode == hedging else "NETTING"

    def _extract_execution_mode(self, sym_info: Any) -> str:
        raw = getattr(sym_info, "trade_exemode", None)
        return {0: "REQUEST", 1: "INSTANT", 2: "MARKET", 3: "EXCHANGE"}.get(raw, "UNKNOWN")

    def _require_initialized(self) -> None:
        self._import_mt5()
        if not self._initialized:
            raise BrokerConnectionError(
                "MT5BrokerAdapter is not initialized. Call initialize() first.",
                error_code="MT5_NOT_INITIALIZED",
            )

    def shutdown(self) -> None:
        """Cleanly close the MT5 terminal connection and dedicated worker thread."""
        if self._mt5_module is not None and self._initialized:
            try:
                self._run_mt5(lambda mt5: mt5.shutdown(), context="shutdown")
            except BrokerError:
                pass
        self._initialized = False
        self._executor.shutdown(wait=False)

    # --- 19 Canonical BrokerAdapter Operations ---

    def initialize(self, **kwargs: Any) -> bool:
        path = kwargs.get("terminal_path", self._terminal_path)
        login_raw = kwargs.get("login", self._login)
        password_raw = kwargs.get("password", self._password)
        server = kwargs.get("server", self._server)

        login_str = str(login_raw).strip() if login_raw not in (None, "") else ""
        if isinstance(password_raw, SecretStr):
            secret_pwd = password_raw
        elif isinstance(password_raw, str) and password_raw:
            secret_pwd = SecretStr(password_raw)
        else:
            secret_pwd = None

        self._terminal_path = str(path or "")
        self._login = login_str
        self._password = secret_pwd
        self._server = str(server or "")

        safe_log = redact_dict(
            {
                "terminal_path": self._terminal_path,
                "login_masked": _mask_login(self._login),
                "password": "***" if self._password is not None else None,
                "server": self._server,
                "account_mode": self._account_mode.value,
            }
        )
        logger.info("mt5.initialize.start", **safe_log)

        def _do_init(mt5: Any) -> bool:
            init_kwargs: dict[str, Any] = {"timeout": self._timeout_ms}
            if self._terminal_path:
                init_kwargs["path"] = self._terminal_path
            if self._login and self._password is not None and self._server:
                init_kwargs["login"] = int(self._login)
                init_kwargs["password"] = self._password.get_secret_value()
                init_kwargs["server"] = self._server
            ok = bool(mt5.initialize(**init_kwargs))
            if not ok:
                err = mt5.last_error()
                raise BrokerConnectionError(
                    f"MT5 terminal initialize() failed with code={err[0] if isinstance(err, tuple) else err}",
                    error_code="MT5_INIT_FAILED",
                    details={"last_error": str(err)},
                )
            if self._login and self._password is not None and self._server:
                acct = mt5.account_info()
                if acct is None or str(getattr(acct, "login", "")) != self._login:
                    logged_in = bool(
                        mt5.login(
                            login=int(self._login),
                            password=self._password.get_secret_value(),
                            server=self._server,
                            timeout=self._timeout_ms,
                        )
                    )
                    if not logged_in:
                        err = mt5.last_error()
                        raise BrokerConnectionError(
                            f"MT5 login failed for {_mask_login(self._login)} on {self._server}.",
                            error_code="MT5_LOGIN_FAILED",
                            details={"last_error": str(err)},
                        )
            return True

        ok = self._run_mt5(_do_init, context="initialize")
        self._initialized = ok
        logger.info("mt5.initialize.complete", login_masked=_mask_login(self._login), server=self._server)
        return ok

    def check_connection(self) -> ConnectionStatus:
        mt5 = self._import_mt5()
        if not self._initialized:
            return ConnectionStatus(
                connected=False,
                message="MT5 adapter is not initialized.",
                server=self._server,
                checked_at=utc_now(),
            )
        start_t = time.perf_counter()

        def _check(m: Any) -> Any:
            return m.terminal_info()

        info = self._run_mt5(_check, context="check_connection")
        latency_ms = round((time.perf_counter() - start_t) * 1000.0, 2)
        if info is None:
            return ConnectionStatus(
                connected=False,
                message=f"MT5 terminal_info unavailable: {mt5.last_error()}",
                latency_ms=latency_ms,
                server=self._server,
                checked_at=utc_now(),
            )
        term_connected = bool(getattr(info, "connected", False))
        trade_allowed = bool(getattr(info, "trade_allowed", False))
        return ConnectionStatus(
            connected=term_connected,
            message="MT5 connected" if term_connected else "MT5 terminal disconnected",
            latency_ms=latency_ms,
            server=self._server,
            terminal_connected=term_connected,
            trade_allowed=trade_allowed,
            checked_at=utc_now(),
        )

    def get_account_info(self) -> BrokerAccountInfo:
        self._require_initialized()

        def _fetch(mt5: Any) -> BrokerAccountInfo:
            info = mt5.account_info()
            if info is None:
                raise BrokerConnectionError(
                    f"MT5 account_info() failed: {mt5.last_error()}",
                    error_code="MT5_ACCOUNT_INFO_FAILED",
                )
            trade_mode = self._map_trade_mode(mt5, int(getattr(info, "trade_mode", -1)))
            margin_mode = self._map_margin_mode(mt5, int(getattr(info, "margin_mode", 0)))
            margin = float(getattr(info, "margin", 0.0) or 0.0)
            raw_ml = float(getattr(info, "margin_level", 0.0) or 0.0)
            currency = str(getattr(info, "currency", "USD"))
            return BrokerAccountInfo(
                account_id=self._account_id,
                label=self._label,
                broker=str(getattr(info, "company", "MT5")),
                server=str(getattr(info, "server", self._server)),
                login_masked=_mask_login(getattr(info, "login", self._login)),
                mode=self._account_mode,
                currency=currency,
                balance=float(getattr(info, "balance", 0.0)),
                equity=float(getattr(info, "equity", 0.0)),
                margin=margin,
                free_margin=float(getattr(info, "margin_free", 0.0)),
                margin_level_pct=raw_ml if margin > 0 else None,
                leverage=max(1, int(getattr(info, "leverage", 1) or 1)),
                is_locked=False,
                is_active=True,
                is_cent_account=(self._account_mode == AccountMode.CENT),
                updated_at=utc_now(),
                trade_mode=trade_mode,
                margin_mode=margin_mode,
                stop_out_level_pct=float(getattr(info, "margin_so_so", 50.0) or 50.0),
                company=str(getattr(info, "company", "")),
            )

        return self._run_mt5(_fetch, context="get_account_info")

    def list_symbols(self, group: str | None = None) -> list[str]:
        self._require_initialized()

        def _list(mt5: Any) -> list[str]:
            items = mt5.symbols_get(group=group) if group else mt5.symbols_get()
            if not items:
                return []
            return sorted(str(getattr(item, "name", "")) for item in items if getattr(item, "name", ""))

        return self._run_mt5(_list, context="list_symbols")

    def map_symbol(self, canonical_symbol: str) -> str:
        key = canonical_symbol.upper().strip()
        return self._symbol_map.get(key, key)

    def get_symbol_spec(self, symbol: str) -> SymbolSpec:
        self._require_initialized()
        broker_symbol = self.map_symbol(symbol)

        def _spec(mt5: Any) -> SymbolSpec:
            info = mt5.symbol_info(broker_symbol)
            if info is None:
                raise BrokerError(
                    f"MT5 symbol_info({broker_symbol}) returned None: {mt5.last_error()}",
                    error_code="SYMBOL_NOT_FOUND",
                )
            if not getattr(info, "visible", True):
                mt5.symbol_select(broker_symbol, True)
            digits = int(getattr(info, "digits", 5))
            point = float(getattr(info, "point", 10 ** (-digits)))
            contract_size = float(getattr(info, "trade_contract_size", 100_000.0))
            base_ccy = str(getattr(info, "currency_base", ""))
            quote_ccy = str(getattr(info, "currency_profit", ""))
            path_str = str(getattr(info, "path", "")).upper()
            asset_class = "METAL" if ("XAU" in broker_symbol.upper() or "METAL" in path_str) else "FOREX"
            # Hint only: ModeGuard never trusts is_cent_symbol alone.
            is_cent_hint = (asset_class == "FOREX" and contract_size <= 1000.0) or (
                asset_class == "METAL" and contract_size <= 10.0
            )
            return SymbolSpec(
                symbol=self._canonical_symbol(broker_symbol),
                description=str(getattr(info, "description", "")),
                asset_class=asset_class,
                base_currency=base_ccy,
                quote_currency=quote_ccy,
                digits=digits,
                point=point,
                pip_size=_infer_pip_size(broker_symbol, digits, point),
                contract_size=contract_size,
                tick_size=float(getattr(info, "trade_tick_size", point) or point),
                tick_value=float(getattr(info, "trade_tick_value", 1.0) or 1.0),
                volume_min=float(getattr(info, "volume_min", 0.01) or 0.01),
                volume_max=float(getattr(info, "volume_max", 100.0) or 100.0),
                volume_step=float(getattr(info, "volume_step", 0.01) or 0.01),
                stops_level_points=int(getattr(info, "trade_stops_level", 0) or 0),
                freeze_level_points=int(getattr(info, "trade_freeze_level", 0) or 0),
                spread_typical_points=float(getattr(info, "spread", 0.0) or 0.0),
                commission_per_lot_usd=0.0,
                swap_long=float(getattr(info, "swap_long", 0.0) or 0.0),
                swap_short=float(getattr(info, "swap_short", 0.0) or 0.0),
                tradeable=(int(getattr(info, "trade_mode", 4)) != 0),
                is_cent_symbol=is_cent_hint,
            )

        return self._run_mt5(_spec, context="get_symbol_spec")

    def get_ohlcv(
        self,
        symbol: str,
        timeframe: Timeframe | str,
        start: datetime | None = None,
        end: datetime | None = None,
        count: int | None = None,
        closed_only: bool = True,
    ) -> list[Candle]:
        self._require_initialized()
        broker_symbol = self.map_symbol(symbol)
        canonical = self._canonical_symbol(broker_symbol)

        def _rates(mt5: Any) -> list[Candle]:
            tf, tf_const = self._timeframe_constant(mt5, timeframe)
            if start is not None and end is not None:
                raw = mt5.copy_rates_range(broker_symbol, tf_const, _ensure_utc(start), _ensure_utc(end))
            else:
                start_pos = 1 if closed_only else 0
                raw = mt5.copy_rates_from_pos(broker_symbol, tf_const, start_pos, count or 500)
            if raw is None:
                raise BrokerError(
                    f"MT5 copy_rates failed for {broker_symbol}: {mt5.last_error()}",
                    error_code="MT5_RATES_FAILED",
                )
            now_utc = utc_now()
            tf_sec = _TF_SECONDS.get(tf, 0)
            candles: list[Candle] = []
            for row in raw:
                bar_ts = datetime.fromtimestamp(int(row["time"]), tz=timezone.utc)
                if closed_only and start is not None and end is not None:
                    if (bar_ts.timestamp() + tf_sec) > now_utc.timestamp():
                        continue
                spread_val = float(row["spread"]) if "spread" in row.dtype.names else None
                candles.append(
                    Candle(
                        symbol=canonical,
                        timeframe=tf,
                        timestamp_utc=bar_ts,
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=float(row["close"]),
                        volume=float(row["tick_volume"]),
                        spread_points=spread_val,
                        source=DataSourceType.BROKER_HISTORICAL,
                    )
                )
            if count is not None and count > 0:
                candles = candles[-count:]
            return candles

        return self._run_mt5(_rates, context="get_ohlcv")

    def get_ticks(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
        count: int = 100,
    ) -> list[Tick]:
        self._require_initialized()
        broker_symbol = self.map_symbol(symbol)
        canonical = self._canonical_symbol(broker_symbol)

        def _ticks(mt5: Any) -> list[Tick]:
            flags = int(getattr(mt5, "COPY_TICKS_ALL", 0))
            if start is not None and end is not None:
                raw = mt5.copy_ticks_range(broker_symbol, _ensure_utc(start), _ensure_utc(end), flags)
            else:
                from_dt = _ensure_utc(start) if start is not None else utc_now()
                raw = mt5.copy_ticks_from(broker_symbol, from_dt, count, flags)
            if raw is None:
                raise BrokerError(
                    f"MT5 copy_ticks failed for {broker_symbol}: {mt5.last_error()}",
                    error_code="MT5_TICKS_FAILED",
                )
            result: list[Tick] = []
            for row in raw[-count:] if count > 0 else raw:
                last_val = float(row["last"]) if float(row["last"]) > 0 else None
                result.append(
                    Tick(
                        symbol=canonical,
                        timestamp_utc=datetime.fromtimestamp(int(row["time"]), tz=timezone.utc),
                        bid=float(row["bid"]),
                        ask=float(row["ask"]),
                        last=last_val,
                        volume=float(row["volume_real"] if "volume_real" in row.dtype.names else row["volume"]),
                        source=DataSourceType.BROKER_LIVE,
                    )
                )
            return result

        return self._run_mt5(_ticks, context="get_ticks")

    def get_positions(
        self,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[BrokerPositionInfo]:
        self._require_initialized()
        filter_own = own_magic_only or self._own_magic_only
        broker_symbol = self.map_symbol(symbol) if symbol else None

        def _positions(mt5: Any) -> list[BrokerPositionInfo]:
            raw = mt5.positions_get(symbol=broker_symbol) if broker_symbol else mt5.positions_get()
            if raw is None:
                return []
            buy_const = int(getattr(mt5, "ORDER_TYPE_BUY", 0))
            out: list[BrokerPositionInfo] = []
            for p in raw:
                magic = int(getattr(p, "magic", 0) or 0)
                if filter_own and magic != self._magic_number:
                    continue
                sl = float(getattr(p, "sl", 0.0) or 0.0)
                tp = float(getattr(p, "tp", 0.0) or 0.0)
                ticket = str(getattr(p, "ticket"))
                out.append(
                    BrokerPositionInfo(
                        position_id=ticket,
                        account_id=self._account_id,
                        account_mode=self._account_mode,
                        broker_ticket=ticket,
                        symbol=self._canonical_symbol(str(getattr(p, "symbol", ""))),
                        side=OrderSide.BUY if int(getattr(p, "type", 0)) == buy_const else OrderSide.SELL,
                        volume=float(getattr(p, "volume", 0.0)),
                        entry_price=float(getattr(p, "price_open", 0.0)),
                        current_price=float(getattr(p, "price_current", 0.0)),
                        stop_loss=sl if sl > 0 else None,
                        take_profit=tp if tp > 0 else None,
                        unrealized_pnl=float(getattr(p, "profit", 0.0)),
                        swap=float(getattr(p, "swap", 0.0)),
                        protection_verified=(sl > 0 and tp > 0),
                        status="OPEN",
                        magic_number=magic,
                        comment=str(getattr(p, "comment", "")),
                        opened_at=datetime.fromtimestamp(int(getattr(p, "time", 0)), tz=timezone.utc),
                    )
                )
            return out

        return self._run_mt5(_positions, context="get_positions")

    def get_orders(
        self,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[PendingOrderInfo]:
        self._require_initialized()
        filter_own = own_magic_only or self._own_magic_only
        broker_symbol = self.map_symbol(symbol) if symbol else None

        def _orders(mt5: Any) -> list[PendingOrderInfo]:
            raw = mt5.orders_get(symbol=broker_symbol) if broker_symbol else mt5.orders_get()
            if raw is None:
                return []
            buy_limit = int(getattr(mt5, "ORDER_TYPE_BUY_LIMIT", 2))
            sell_limit = int(getattr(mt5, "ORDER_TYPE_SELL_LIMIT", 3))
            buy_stop = int(getattr(mt5, "ORDER_TYPE_BUY_STOP", 4))
            out: list[PendingOrderInfo] = []
            for o in raw:
                magic = int(getattr(o, "magic", 0) or 0)
                if filter_own and magic != self._magic_number:
                    continue
                otype = int(getattr(o, "type", 2))
                side = OrderSide.BUY if otype in (buy_limit, buy_stop) else OrderSide.SELL
                kind: Literal["LIMIT", "STOP"] = "LIMIT" if otype in (buy_limit, sell_limit) else "STOP"
                sl = float(getattr(o, "sl", 0.0) or 0.0)
                tp = float(getattr(o, "tp", 0.0) or 0.0)
                ticket = str(getattr(o, "ticket"))
                out.append(
                    PendingOrderInfo(
                        order_id=ticket,
                        broker_ticket=ticket,
                        account_id=self._account_id,
                        account_mode=self._account_mode,
                        symbol=self._canonical_symbol(str(getattr(o, "symbol", ""))),
                        side=side,
                        order_type=kind,
                        volume=float(getattr(o, "volume_current", 0.0)),
                        price=float(getattr(o, "price_open", 0.0)),
                        stop_loss=sl if sl > 0 else None,
                        take_profit=tp if tp > 0 else None,
                        magic_number=magic,
                        comment=str(getattr(o, "comment", "")),
                        status="PENDING",
                        created_at=datetime.fromtimestamp(int(getattr(o, "time_setup", 0)), tz=timezone.utc),
                    )
                )
            return out

        return self._run_mt5(_orders, context="get_orders")

    def get_deals(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[BrokerDealInfo]:
        self._require_initialized()
        filter_own = own_magic_only or self._own_magic_only
        broker_symbol = self.map_symbol(symbol) if symbol else None
        date_from = _ensure_utc(start) if start is not None else datetime(2020, 1, 1, tzinfo=timezone.utc)
        date_to = _ensure_utc(end) if end is not None else utc_now()

        def _deals(mt5: Any) -> list[BrokerDealInfo]:
            raw = mt5.history_deals_get(date_from, date_to)
            if raw is None:
                return []
            deal_buy = int(getattr(mt5, "DEAL_TYPE_BUY", 0))
            entry_out = int(getattr(mt5, "DEAL_ENTRY_OUT", 1))
            entry_inout = int(getattr(mt5, "DEAL_ENTRY_INOUT", 2))
            out: list[BrokerDealInfo] = []
            for d in raw:
                magic = int(getattr(d, "magic", 0) or 0)
                if filter_own and magic != self._magic_number:
                    continue
                d_sym = str(getattr(d, "symbol", ""))
                if broker_symbol and d_sym != broker_symbol:
                    continue
                e_raw = int(getattr(d, "entry", 0))
                entry_type: Literal["IN", "OUT", "INOUT"] = (
                    "OUT" if e_raw == entry_out else ("INOUT" if e_raw == entry_inout else "IN")
                )
                deal_ticket = str(getattr(d, "ticket"))
                out.append(
                    BrokerDealInfo(
                        deal_id=deal_ticket,
                        order_id=str(getattr(d, "order", deal_ticket)),
                        position_id=str(getattr(d, "position_id", "")),
                        account_id=self._account_id,
                        account_mode=self._account_mode,
                        broker_deal_ticket=deal_ticket,
                        symbol=self._canonical_symbol(d_sym),
                        side=OrderSide.BUY if int(getattr(d, "type", 0)) == deal_buy else OrderSide.SELL,
                        entry_type=entry_type,
                        volume=float(getattr(d, "volume", 0.0)),
                        price=float(getattr(d, "price", 0.0)),
                        commission=float(getattr(d, "commission", 0.0)),
                        swap=float(getattr(d, "swap", 0.0)),
                        profit=float(getattr(d, "profit", 0.0)),
                        magic_number=magic,
                        comment=str(getattr(d, "comment", "")),
                        executed_at=datetime.fromtimestamp(int(getattr(d, "time", 0)), tz=timezone.utc),
                    )
                )
            return out

        return self._run_mt5(_deals, context="get_deals")

    def calc_margin(
        self,
        symbol: str,
        side: OrderSide,
        volume: float,
        price: float | None = None,
    ) -> float:
        self._require_initialized()
        broker_symbol = self.map_symbol(symbol)

        def _margin(mt5: Any) -> float:
            action = getattr(mt5, "ORDER_TYPE_BUY", 0) if side == OrderSide.BUY else getattr(mt5, "ORDER_TYPE_SELL", 1)
            exec_price = price
            if exec_price is None:
                tick = mt5.symbol_info_tick(broker_symbol)
                if tick is None:
                    raise BrokerError(f"MT5 tick unavailable for {broker_symbol}", error_code="MT5_TICK_FAILED")
                exec_price = float(tick.ask if side == OrderSide.BUY else tick.bid)
            val = mt5.order_calc_margin(action, broker_symbol, float(volume), float(exec_price))
            if val is None:
                raise BrokerError(f"MT5 order_calc_margin failed: {mt5.last_error()}", error_code="MT5_MARGIN_FAILED")
            return float(val)

        return self._run_mt5(_margin, context="calc_margin")

    def calc_profit(
        self,
        symbol: str,
        side: OrderSide,
        volume: float,
        open_price: float,
        close_price: float,
    ) -> float:
        self._require_initialized()
        broker_symbol = self.map_symbol(symbol)

        def _profit(mt5: Any) -> float:
            action = getattr(mt5, "ORDER_TYPE_BUY", 0) if side == OrderSide.BUY else getattr(mt5, "ORDER_TYPE_SELL", 1)
            val = mt5.order_calc_profit(
                action,
                broker_symbol,
                float(volume),
                float(open_price),
                float(close_price),
            )
            if val is None:
                raise BrokerError(f"MT5 order_calc_profit failed: {mt5.last_error()}", error_code="MT5_PROFIT_FAILED")
            return float(val)

        return self._run_mt5(_profit, context="calc_profit")

    def _build_mt5_request(self, mt5: Any, request: OrderRequest, sym_info: Any) -> dict[str, Any]:
        broker_symbol = self.map_symbol(request.symbol)
        filling = self._select_filling_mode(mt5, sym_info)
        if request.order_type == "MARKET":
            tick = mt5.symbol_info_tick(broker_symbol)
            if tick is None:
                raise BrokerConnectionError(f"No live tick available for {broker_symbol}", error_code="MT5_TICK_FAILED")
            price = float(tick.ask if request.side == OrderSide.BUY else tick.bid)
            mt5_type = getattr(mt5, "ORDER_TYPE_BUY", 0) if request.side == OrderSide.BUY else getattr(mt5, "ORDER_TYPE_SELL", 1)
            action = getattr(mt5, "TRADE_ACTION_DEAL", 1)
        else:
            if request.price is None:
                raise BrokerError("Pending order requires price.", error_code="INVALID_PRICE")
            price = float(request.price)
            action = getattr(mt5, "TRADE_ACTION_PENDING", 5)
            if request.order_type == "LIMIT":
                mt5_type = (
                    getattr(mt5, "ORDER_TYPE_BUY_LIMIT", 2)
                    if request.side == OrderSide.BUY
                    else getattr(mt5, "ORDER_TYPE_SELL_LIMIT", 3)
                )
            else:
                mt5_type = (
                    getattr(mt5, "ORDER_TYPE_BUY_STOP", 4)
                    if request.side == OrderSide.BUY
                    else getattr(mt5, "ORDER_TYPE_SELL_STOP", 5)
                )

        return {
            "action": action,
            "symbol": broker_symbol,
            "volume": float(request.volume),
            "type": mt5_type,
            "price": price,
            "sl": float(request.stop_loss),
            "tp": float(request.take_profit),
            "deviation": int(request.deviation_points),
            "magic": int(request.magic_number),
            "comment": str(request.comment or "NEXUS")[:31],
            "type_time": getattr(mt5, "ORDER_TIME_GTC", 0),
            "type_filling": filling,
        }

    def order_check(self, request: OrderRequest) -> OrderCheckResult:
        self._require_initialized()
        broker_symbol = self.map_symbol(request.symbol)

        def _check(mt5: Any) -> OrderCheckResult:
            sym_info = mt5.symbol_info(broker_symbol)
            if sym_info is None:
                return OrderCheckResult(valid=False, retcode=-1, comment=f"Symbol {broker_symbol} not found", errors=("SYMBOL_NOT_FOUND",))
            payload = self._build_mt5_request(mt5, request, sym_info)
            res = mt5.order_check(payload)
            if res is None:
                return OrderCheckResult(
                    valid=False,
                    retcode=-1,
                    comment=f"MT5 order_check returned None: {mt5.last_error()}",
                    errors=("MT5_ORDER_CHECK_NONE",),
                )
            retcode = int(getattr(res, "retcode", -1))
            valid = retcode == 0
            return OrderCheckResult(
                valid=valid,
                retcode=retcode,
                comment=str(getattr(res, "comment", "")),
                margin=float(getattr(res, "margin", 0.0)),
                free_margin_after=float(getattr(res, "margin_free", 0.0)),
                margin_level_pct=float(getattr(res, "margin_level", 0.0)) if getattr(res, "margin", 0.0) else None,
                equity=float(getattr(res, "equity", 0.0)),
                errors=() if valid else (f"MT5_RETCODE_{retcode}",),
            )

        return self._run_mt5(_check, context="order_check")

    def order_send(self, request: OrderRequest) -> BrokerOrderResult:
        self._require_initialized()
        broker_symbol = self.map_symbol(request.symbol)

        def _send(mt5: Any) -> BrokerOrderResult:
            sym_info = mt5.symbol_info(broker_symbol)
            if sym_info is None:
                return BrokerOrderResult(
                    order_id="",
                    order_request_id=request.order_request_id,
                    status="REJECTED",
                    error_code="SYMBOL_NOT_FOUND",
                    error_message=f"Symbol {broker_symbol} not found in MT5.",
                    retcode=-1,
                    executed_at=utc_now(),
                )
            payload = self._build_mt5_request(mt5, request, sym_info)
            res = mt5.order_send(payload)
            if res is None:
                raise AmbiguousExecutionError(
                    f"MT5 order_send returned None: {mt5.last_error()}; reconciliation required.",
                    error_code="MT5_ORDER_SEND_NONE",
                    order_request_id=request.order_request_id,
                    idempotency_key=request.idempotency_key,
                )
            retcode = int(getattr(res, "retcode", -1))
            if retcode in (_TRADE_RETCODE_TIMEOUT, _TRADE_RETCODE_CONNECTION):
                raise AmbiguousExecutionError(
                    f"MT5 ambiguous retcode={retcode}: {getattr(res, 'comment', '')}",
                    error_code=f"MT5_RETCODE_{retcode}",
                    order_request_id=request.order_request_id,
                    idempotency_key=request.idempotency_key,
                )

            order_ticket = str(getattr(res, "order", "") or "")
            raw_comment = str(getattr(res, "comment", ""))
            point = float(getattr(sym_info, "point", 0.00001) or 0.00001)
            fill_price = float(getattr(res, "price", 0.0) or 0.0)
            fill_vol = float(getattr(res, "volume", 0.0) or 0.0)

            if retcode in (_TRADE_RETCODE_DONE, _TRADE_RETCODE_DONE_PARTIAL, _TRADE_RETCODE_PLACED):
                protection_verified = False
                if retcode in (_TRADE_RETCODE_DONE, _TRADE_RETCODE_DONE_PARTIAL) and order_ticket:
                    positions = mt5.positions_get(ticket=int(order_ticket)) if order_ticket.isdigit() else None
                    if positions:
                        pos = positions[0]
                        pos_sl = float(getattr(pos, "sl", 0.0) or 0.0)
                        pos_tp = float(getattr(pos, "tp", 0.0) or 0.0)
                        protection_verified = (
                            abs(pos_sl - request.stop_loss) <= point * 2
                            and abs(pos_tp - request.take_profit) <= point * 2
                        )
                status: Literal["SUBMITTED", "FILLED", "PARTIAL"] = (
                    "SUBMITTED"
                    if retcode == _TRADE_RETCODE_PLACED
                    else ("PARTIAL" if retcode == _TRADE_RETCODE_DONE_PARTIAL else "FILLED")
                )
                return BrokerOrderResult(
                    order_id=order_ticket or request.order_request_id,
                    order_request_id=request.order_request_id,
                    broker_ticket=order_ticket or None,
                    status=status,
                    filled_price=fill_price if fill_price > 0 else None,
                    filled_volume=fill_vol,
                    slippage_points=(
                        round(abs(fill_price - payload["price"]) / point, 2)
                        if fill_price > 0 and point > 0
                        else None
                    ),
                    protection_verified=protection_verified,
                    retcode=retcode,
                    raw_comment=raw_comment,
                    executed_at=utc_now(),
                )

            return BrokerOrderResult(
                order_id=order_ticket or "",
                order_request_id=request.order_request_id,
                broker_ticket=order_ticket or None,
                status="REJECTED",
                error_code=f"MT5_RETCODE_{retcode}",
                error_message=raw_comment or f"MT5 rejected order with retcode {retcode}",
                retcode=retcode,
                raw_comment=raw_comment,
                executed_at=utc_now(),
            )

        return self._run_mt5(_send, is_order_mutation=True, context="order_send")

    def order_modify(
        self,
        ticket: str,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        price: float | None = None,
    ) -> BrokerOrderResult:
        self._require_initialized()

        def _modify(mt5: Any) -> BrokerOrderResult:
            int_ticket = int(ticket)
            positions = mt5.positions_get(ticket=int_ticket)
            if positions:
                pos = positions[0]
                magic = int(getattr(pos, "magic", 0) or 0)
                if self._own_magic_only and magic != self._magic_number:
                    raise BrokerSafetyViolation(
                        f"Refusing to modify foreign-magic MT5 position {ticket} (magic={magic}).",
                        error_code="OWNERSHIP_VIOLATION",
                    )
                payload = {
                    "action": getattr(mt5, "TRADE_ACTION_SLTP", 6),
                    "position": int_ticket,
                    "symbol": str(getattr(pos, "symbol")),
                    "sl": float(stop_loss if stop_loss is not None else getattr(pos, "sl", 0.0)),
                    "tp": float(take_profit if take_profit is not None else getattr(pos, "tp", 0.0)),
                }
            else:
                orders = mt5.orders_get(ticket=int_ticket)
                if not orders:
                    return BrokerOrderResult(
                        order_id="",
                        order_request_id="",
                        broker_ticket=ticket,
                        status="REJECTED",
                        error_code="TICKET_NOT_FOUND",
                        error_message=f"MT5 ticket {ticket} not found.",
                        retcode=-1,
                        executed_at=utc_now(),
                    )
                order = orders[0]
                magic = int(getattr(order, "magic", 0) or 0)
                if self._own_magic_only and magic != self._magic_number:
                    raise BrokerSafetyViolation(
                        f"Refusing to modify foreign-magic MT5 order {ticket} (magic={magic}).",
                        error_code="OWNERSHIP_VIOLATION",
                    )
                payload = {
                    "action": getattr(mt5, "TRADE_ACTION_MODIFY", 7),
                    "order": int_ticket,
                    "price": float(price if price is not None else getattr(order, "price_open", 0.0)),
                    "sl": float(stop_loss if stop_loss is not None else getattr(order, "sl", 0.0)),
                    "tp": float(take_profit if take_profit is not None else getattr(order, "tp", 0.0)),
                }
            res = mt5.order_send(payload)
            if res is None:
                raise AmbiguousExecutionError(
                    f"MT5 order_modify returned None: {mt5.last_error()}",
                    error_code="MT5_MODIFY_NONE",
                    broker_ticket=ticket,
                )
            retcode = int(getattr(res, "retcode", -1))
            ok = retcode == _TRADE_RETCODE_DONE
            return BrokerOrderResult(
                order_id=ticket,
                order_request_id="",
                broker_ticket=ticket,
                status="FILLED" if ok else "REJECTED",
                error_code=None if ok else f"MT5_RETCODE_{retcode}",
                error_message=None if ok else str(getattr(res, "comment", "")),
                protection_verified=ok and payload["sl"] > 0 and payload["tp"] > 0,
                retcode=retcode,
                raw_comment=str(getattr(res, "comment", "")),
                executed_at=utc_now(),
            )

        return self._run_mt5(_modify, is_order_mutation=True, context="order_modify")

    def order_cancel(self, ticket: str) -> BrokerOrderResult:
        self._require_initialized()

        def _cancel(mt5: Any) -> BrokerOrderResult:
            int_ticket = int(ticket)
            orders = mt5.orders_get(ticket=int_ticket)
            if not orders:
                return BrokerOrderResult(
                    order_id="",
                    order_request_id="",
                    broker_ticket=ticket,
                    status="REJECTED",
                    error_code="ORDER_NOT_FOUND",
                    error_message=f"MT5 pending order {ticket} not found.",
                    retcode=-1,
                    executed_at=utc_now(),
                )
            magic = int(getattr(orders[0], "magic", 0) or 0)
            if self._own_magic_only and magic != self._magic_number:
                raise BrokerSafetyViolation(
                    f"Refusing to cancel foreign-magic MT5 order {ticket} (magic={magic}).",
                    error_code="OWNERSHIP_VIOLATION",
                )
            res = mt5.order_send({"action": getattr(mt5, "TRADE_ACTION_REMOVE", 8), "order": int_ticket})
            if res is None:
                raise AmbiguousExecutionError(
                    f"MT5 order_cancel returned None: {mt5.last_error()}",
                    error_code="MT5_CANCEL_NONE",
                    broker_ticket=ticket,
                )
            retcode = int(getattr(res, "retcode", -1))
            ok = retcode == _TRADE_RETCODE_DONE
            return BrokerOrderResult(
                order_id=ticket,
                order_request_id="",
                broker_ticket=ticket,
                status="CANCELLED" if ok else "REJECTED",
                error_code=None if ok else f"MT5_RETCODE_{retcode}",
                error_message=None if ok else str(getattr(res, "comment", "")),
                retcode=retcode,
                raw_comment=str(getattr(res, "comment", "")),
                executed_at=utc_now(),
            )

        return self._run_mt5(_cancel, is_order_mutation=True, context="order_cancel")

    def close_position(
        self,
        ticket: str,
        volume: float | None = None,
        deviation_points: int | None = None,
        comment: str = "NEXUS_CLOSE",
    ) -> BrokerOrderResult:
        self._require_initialized()

        def _close(mt5: Any) -> BrokerOrderResult:
            int_ticket = int(ticket)
            positions = mt5.positions_get(ticket=int_ticket)
            if not positions:
                return BrokerOrderResult(
                    order_id="",
                    order_request_id="",
                    broker_ticket=ticket,
                    status="REJECTED",
                    error_code="POSITION_NOT_FOUND",
                    error_message=f"MT5 position {ticket} not found.",
                    retcode=-1,
                    executed_at=utc_now(),
                )
            pos = positions[0]
            magic = int(getattr(pos, "magic", 0) or 0)
            if self._own_magic_only and magic != self._magic_number:
                raise BrokerSafetyViolation(
                    f"Refusing to close foreign-magic MT5 position {ticket} (magic={magic}).",
                    error_code="OWNERSHIP_VIOLATION",
                )
            broker_symbol = str(getattr(pos, "symbol"))
            sym_info = mt5.symbol_info(broker_symbol)
            tick = mt5.symbol_info_tick(broker_symbol)
            if sym_info is None or tick is None:
                raise BrokerConnectionError(f"MT5 quote unavailable to close {broker_symbol}", error_code="MT5_TICK_FAILED")
            is_buy = int(getattr(pos, "type", 0)) == int(getattr(mt5, "ORDER_TYPE_BUY", 0))
            close_type = getattr(mt5, "ORDER_TYPE_SELL", 1) if is_buy else getattr(mt5, "ORDER_TYPE_BUY", 0)
            close_price = float(tick.bid if is_buy else tick.ask)
            close_vol = float(volume if volume is not None else getattr(pos, "volume", 0.0))
            payload = {
                "action": getattr(mt5, "TRADE_ACTION_DEAL", 1),
                "symbol": broker_symbol,
                "volume": close_vol,
                "type": close_type,
                "position": int_ticket,
                "price": close_price,
                "deviation": int(deviation_points if deviation_points is not None else 20),
                "magic": self._magic_number,
                "comment": comment[:31],
                "type_time": getattr(mt5, "ORDER_TIME_GTC", 0),
                "type_filling": self._select_filling_mode(mt5, sym_info),
            }
            res = mt5.order_send(payload)
            if res is None:
                raise AmbiguousExecutionError(
                    f"MT5 close_position returned None: {mt5.last_error()}",
                    error_code="MT5_CLOSE_NONE",
                    broker_ticket=ticket,
                )
            retcode = int(getattr(res, "retcode", -1))
            ok = retcode in (_TRADE_RETCODE_DONE, _TRADE_RETCODE_DONE_PARTIAL)
            return BrokerOrderResult(
                order_id=str(getattr(res, "order", ticket)),
                order_request_id="",
                broker_ticket=ticket,
                status=("PARTIAL" if retcode == _TRADE_RETCODE_DONE_PARTIAL else "FILLED") if ok else "REJECTED",
                filled_price=float(getattr(res, "price", 0.0) or 0.0) or None,
                filled_volume=float(getattr(res, "volume", 0.0) or 0.0),
                error_code=None if ok else f"MT5_RETCODE_{retcode}",
                error_message=None if ok else str(getattr(res, "comment", "")),
                protection_verified=ok,
                retcode=retcode,
                raw_comment=str(getattr(res, "comment", "")),
                executed_at=utc_now(),
            )

        return self._run_mt5(_close, is_order_mutation=True, context="close_position")

    def recover_connection(
        self,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
    ) -> bool:
        self._import_mt5()
        attempts = max(1, int(max_attempts))
        for attempt in range(attempts):
            try:
                if self._initialized:
                    try:
                        self._run_mt5(lambda mt5: mt5.shutdown(), context="recover_shutdown")
                    except BrokerError:
                        pass
                self._initialized = False
                if self.initialize():
                    status = self.check_connection()
                    if status.connected:
                        logger.info("mt5.recover_connection.success", attempt=attempt + 1)
                        return True
            except BrokerConnectionError as exc:
                logger.warning("mt5.recover_connection.retry", attempt=attempt + 1, error=exc.message)
            if attempt < attempts - 1 and backoff_seconds > 0:
                time.sleep(backoff_seconds * (2 ** attempt))
        logger.error("mt5.recover_connection.exhausted", attempts=attempts)
        return False
