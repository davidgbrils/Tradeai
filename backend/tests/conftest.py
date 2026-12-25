"""Shared pytest fixtures for NEXUS backend unit and integration tests."""

from __future__ import annotations

from collections.abc import Callable, Generator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from nexus.brokers.base import BrokerTradeMode
from nexus.brokers.simulated import SimulatedBrokerAdapter
from nexus.db.duckdb_store import DuckDBMarketStore
from nexus.db.models import Base
from nexus.engines.economic_calendar import EconomicCalendarEngine
from nexus.engines.market_data import MarketDataEngine
from nexus.engines.session import SessionEngine
from nexus.schemas.common import AccountMode, OrderSide
from nexus.schemas.trading import OrderRequest

BACKEND_DIR = Path(__file__).resolve().parents[1]
SEEDED_MARKET_DIR = BACKEND_DIR / "data" / "market"


@pytest.fixture()
def sqlite_engine() -> Generator[Engine, None, None]:
    """Create an isolated in-memory SQLite engine with foreign keys enabled."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection: object, _connection_record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        try:
            cursor.execute("PRAGMA foreign_keys=ON;")
        finally:
            cursor.close()

    Base.metadata.create_all(bind=engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def sqlite_session(sqlite_engine: Engine) -> Generator[Session, None, None]:
    """Yield a clean SQLAlchemy session bound to the in-memory SQLite database."""
    factory = sessionmaker(
        bind=sqlite_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def temp_market_dir(tmp_path: Path) -> Path:
    """Return a temporary directory for isolated DuckDB/Parquet market data tests."""
    market_dir = tmp_path / "market"
    market_dir.mkdir(parents=True, exist_ok=True)
    return market_dir


@pytest.fixture()
def temp_duckdb_store(temp_market_dir: Path) -> DuckDBMarketStore:
    """Return a DuckDBMarketStore backed by a temporary directory."""
    return DuckDBMarketStore(base_dir=temp_market_dir)


@pytest.fixture()
def temp_market_engine(
    temp_duckdb_store: DuckDBMarketStore,
    session_engine: SessionEngine,
) -> MarketDataEngine:
    """Return a MarketDataEngine backed by an empty temporary Parquet store."""
    return MarketDataEngine(store=temp_duckdb_store, session_engine=session_engine)


@pytest.fixture()
def seeded_market_dir() -> Path:
    """Return the path to the real seeded synthetic market dataset directory."""
    return SEEDED_MARKET_DIR


@pytest.fixture()
def seeded_market_store(seeded_market_dir: Path) -> DuckDBMarketStore:
    """Return a DuckDBMarketStore pointing at backend/data/market/."""
    return DuckDBMarketStore(base_dir=seeded_market_dir)


@pytest.fixture()
def session_engine() -> SessionEngine:
    """Return a default DST-aware FX/Gold SessionEngine."""
    return SessionEngine()


@pytest.fixture()
def market_data_engine(
    seeded_market_store: DuckDBMarketStore,
    session_engine: SessionEngine,
) -> MarketDataEngine:
    """Return a MarketDataEngine pointing at the real seeded backend/data/market/ directory."""
    return MarketDataEngine(store=seeded_market_store, session_engine=session_engine)


@pytest.fixture()
def calendar_engine() -> EconomicCalendarEngine:
    """Return an empty EconomicCalendarEngine for isolated point-in-time tests."""
    return EconomicCalendarEngine()


@pytest.fixture()
def seeded_calendar_engine(seeded_market_dir: Path) -> EconomicCalendarEngine:
    """Return an EconomicCalendarEngine loaded from synthetic_economic_events.json."""
    engine = EconomicCalendarEngine()
    engine.load_from_json(seeded_market_dir / "synthetic_economic_events.json")
    return engine


@pytest.fixture()
def sim_broker_15() -> SimulatedBrokerAdapter:
    """Return an initialized $15.0 micro-capital SimulatedBrokerAdapter."""
    broker = SimulatedBrokerAdapter(
        account_id="sim-15",
        label="Simulated Micro $15",
        initial_balance=15.0,
        leverage=100,
        currency="USD",
        margin_mode="HEDGING",
        account_mode=AccountMode.BACKTEST,
        trade_mode=BrokerTradeMode.SIMULATED,
    )
    broker.initialize()
    return broker


@pytest.fixture()
def sim_broker_1000() -> SimulatedBrokerAdapter:
    """Return an initialized $1000.0 SimulatedBrokerAdapter."""
    broker = SimulatedBrokerAdapter(
        account_id="sim-1000",
        label="Simulated $1000",
        initial_balance=1000.0,
        leverage=100,
        currency="USD",
        margin_mode="HEDGING",
        account_mode=AccountMode.BACKTEST,
        trade_mode=BrokerTradeMode.SIMULATED,
    )
    broker.initialize()
    return broker


@pytest.fixture()
def make_order_request() -> Callable[..., OrderRequest]:
    """Factory fixture producing valid canonical OrderRequest instances."""
    counter = {"n": 0}

    def _factory(
        *,
        symbol: str = "EURUSD",
        side: OrderSide = OrderSide.BUY,
        order_type: str = "MARKET",
        volume: float = 0.01,
        price: float | None = None,
        stop_loss: float = 1.08000,
        take_profit: float = 1.09500,
        account_id: str = "sim-1000",
        account_mode: AccountMode = AccountMode.BACKTEST,
        magic_number: int = 20261225,
        idempotency_key: str | None = None,
        comment: str = "NEXUS_TEST",
    ) -> OrderRequest:
        counter["n"] += 1
        seq = counter["n"]
        return OrderRequest(
            order_request_id=f"req-{seq}",
            proposal_id=f"prop-{seq}",
            risk_decision_id=f"risk-{seq}",
            account_id=account_id,
            account_mode=account_mode,
            symbol=symbol,
            side=side,
            order_type=order_type,  # type: ignore[arg-type]
            volume=volume,
            price=price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            magic_number=magic_number,
            comment=comment,
            idempotency_key=idempotency_key or f"idem-{seq}",
        )

    return _factory
