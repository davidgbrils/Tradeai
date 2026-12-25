"""Shared FastAPI runtime container, idempotent startup seeding, and dependencies."""

from __future__ import annotations

import asyncio
import json
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.agents.atlas import ATLASOrchestrator
from nexus.agents.chat import AgentChatService
from nexus.agents.roster import (
    build_default_office_layout,
    get_agent_definitions,
    get_character_configs,
)
from nexus.agents.workflow_engine import WorkflowEngine
from nexus.brokers.mode_guard import ModeGuard
from nexus.brokers.mt5_adapter import MT5BrokerAdapter
from nexus.brokers.simulated import SimulatedBrokerAdapter, default_symbol_specs
from nexus.config import NexusSettings, get_settings
from nexus.core.audit import AuditLogger, configure_logging, get_logger
from nexus.core.event_bus import EventBus
from nexus.core.notifications import NotificationCenter, NotificationSeverity
from nexus.core.qa_engine import QAEngine
from nexus.core.scheduler import NexusScheduler
from nexus.db.models import (
    AccountModel,
    AgentConfigurationModel,
    AgentModel,
    CharacterConfigurationModel,
    EconomicEventModel,
    OfficeLayoutModel,
    StrategyModel,
    StrategyVersionModel,
    SymbolModel,
    WorkflowModel,
    WorkflowVersionModel,
)
from nexus.db.repositories import (
    get_active_agent_config,
    get_active_office_layout,
    get_max_event_sequence,
    save_event,
    upsert_account,
    upsert_office_layout,
)
from nexus.db.session import SessionLocal, check_db_health, get_engine, init_db
from nexus.db.duckdb_store import DuckDBMarketStore
from nexus.engines.backtest import BacktestEngine
from nexus.engines.economic_calendar import EconomicCalendarEngine, seed_economic_events
from nexus.engines.evaluation import PerformanceEvaluationEngine
from nexus.engines.execution import ExecutionEngine
from nexus.engines.fundamental import FundamentalEngine
from nexus.engines.ict_smc import ICTSMCEngine
from nexus.engines.journal import TradingJournalEngine
from nexus.engines.margin_cost import MarginCostEngine
from nexus.engines.market_data import MarketDataEngine
from nexus.engines.ml import MLEngine
from nexus.engines.office_events import OfficeEventEngine
from nexus.engines.optimization import OptimizationEngine
from nexus.engines.portfolio import PortfolioEngine
from nexus.engines.position_mgmt import PositionManagementEngine
from nexus.engines.position_sizing import PositionSizingEngine
from nexus.engines.price_action import PriceActionEngine
from nexus.engines.risk import RiskEngine, RiskPolicy, create_default_risk_profile
from nexus.engines.sentiment import SentimentEngine
from nexus.engines.session import SessionEngine
from nexus.engines.signal_fusion import SignalFusionEngine
from nexus.engines.sl_tp import SLTPEngine
from nexus.engines.indicators import TechnicalIndicatorEngine
from nexus.llm.gateway import NineRouterGateway
from nexus.schemas.common import AccountMode, Timeframe, utc_now
from nexus.schemas.events import EventEnvelope
from nexus.schemas.llm import LLMProviderConfig
from nexus.schemas.office import OfficeLayout
from nexus.schemas.trading import AccountInfo, RiskDecision, RiskProfile, TradeProposal
from nexus.schemas.workflow import WorkflowDefinition, WorkflowRunRecord
from nexus.security.auth import get_or_create_api_token, require_auth
from nexus.security.rate_limit import SlidingWindowRateLimiter
from nexus.security.secrets import SecretStore, redact_dict
from nexus.strategies.registry import StrategyRegistry, get_default_registry

logger = get_logger("nexus.api.deps")

LLM_CONFIG_SECRET_KEY = "llm_provider_config_json"
LLM_API_KEY_SECRET_KEY = "LLM_API_KEY"
LLM_ROUTING_SECRET_KEY = "llm_agent_routing_json"
SETTINGS_FILE_NAME = "runtime_settings.json"
DEFAULT_PAPER_BALANCE_USD = 1000.0
DEFAULT_MICRO_SANDBOX_USD = 15.0


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def account_row_to_dict(row: AccountModel) -> dict[str, Any]:
    return {
        "account_id": row.account_id,
        "label": row.label,
        "broker": row.broker,
        "server": row.server,
        "login_masked": row.login_masked,
        "mode": row.mode,
        "currency": row.currency,
        "balance": float(row.balance),
        "equity": float(row.equity),
        "margin": float(row.margin),
        "free_margin": float(row.free_margin),
        "margin_level_pct": float(row.margin_level_pct) if row.margin_level_pct is not None else None,
        "leverage": int(row.leverage),
        "is_locked": bool(row.is_locked),
        "is_active": bool(row.is_active),
        "is_cent_account": bool(row.is_cent_account),
        "updated_at": _ensure_utc(row.updated_at).isoformat() if row.updated_at else utc_now().isoformat(),
    }


def agent_row_to_dict(row: AgentModel) -> dict[str, Any]:
    return {
        "agent_id": row.agent_id,
        "display_name": row.display_name,
        "codename": row.codename,
        "role": row.role,
        "division": row.division,
        "description": row.description,
        "runtime_kind": row.runtime_kind,
        "state": row.state,
        "enabled": bool(row.enabled),
        "is_critical": bool(row.is_critical),
        "can_be_disabled": bool(row.can_be_disabled),
        "llm_role": row.llm_role,
        "model_id": row.model_id,
        "tools_allowed": list(row.tools_allowed or []),
        "inputs": list(row.inputs_json or []),
        "outputs": list(row.outputs_json or []),
        "version": row.version,
        "room_id": row.room_id,
        "seat_id": row.seat_id,
        "avatar_key": row.avatar_key,
        "last_heartbeat_at": (
            _ensure_utc(row.last_heartbeat_at).isoformat() if row.last_heartbeat_at else None
        ),
    }


def event_row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "event_id": row.event_id,
        "correlation_id": row.correlation_id,
        "workflow_run_id": row.workflow_run_id,
        "task_id": row.task_id,
        "agent_id": row.agent_id,
        "parent_task_id": row.parent_task_id,
        "event_type": row.event_type,
        "timestamp_utc": _ensure_utc(row.timestamp_utc).isoformat() if row.timestamp_utc else utc_now().isoformat(),
        "sequence_number": int(row.sequence_number),
        "account_mode": row.account_mode,
        "symbol": row.symbol,
        "status": row.status,
        "input_ref": row.input_ref,
        "output_ref": row.output_ref,
        "error_code": row.error_code,
        "latency_ms": float(row.latency_ms) if row.latency_ms is not None else None,
        "model_id": row.model_id,
        "token_usage": row.token_usage_json,
        "schema_version": row.schema_version,
        "payload": dict(row.payload_json or {}),
    }


def workflow_rows_to_dict(wf: WorkflowModel, ver: WorkflowVersionModel | None) -> dict[str, Any]:
    return {
        "workflow_id": wf.workflow_id,
        "name": wf.name,
        "description": wf.description,
        "version": int(ver.version if ver is not None else wf.active_version),
        "is_active": bool(wf.is_active),
        "nodes": list(ver.nodes_json if ver is not None else []),
        "edges": list(ver.edges_json if ver is not None else []),
        "metadata": dict(ver.metadata_json if ver is not None else {}),
        "created_at": _ensure_utc(wf.created_at).isoformat() if wf.created_at else utc_now().isoformat(),
        "updated_at": _ensure_utc(wf.updated_at).isoformat() if wf.updated_at else utc_now().isoformat(),
    }


def strategy_rows_to_dict(
    strat: StrategyModel,
    ver: StrategyVersionModel | None,
    *,
    runtime_enabled: bool = True,
) -> dict[str, Any]:
    metrics = dict(ver.validation_metrics if ver is not None else {})
    return {
        "strategy_id": strat.strategy_id,
        "name": strat.name,
        "version": strat.active_version,
        "status": strat.status if runtime_enabled else "DISABLED",
        "description": strat.description,
        "symbols": list(strat.supported_symbols or []),
        "timeframes": list(strat.supported_timeframes or []),
        "parameters": dict(ver.parameters if ver is not None else {}),
        "win_rate_pct": metrics.get("win_rate_pct"),
        "profit_factor": metrics.get("profit_factor"),
        "sharpe_ratio": metrics.get("sharpe_ratio"),
        "max_drawdown_pct": metrics.get("max_drawdown_pct"),
        "total_trades": int(metrics.get("total_trades", 0) or 0),
        "updated_at": _ensure_utc(strat.updated_at).isoformat() if strat.updated_at else utc_now().isoformat(),
    }


def office_layout_row_to_model(row: OfficeLayoutModel) -> OfficeLayout:
    return OfficeLayout(
        layout_id=row.layout_id,
        name=row.name,
        version=int(row.version),
        canvas_width=int(row.canvas_width),
        canvas_height=int(row.canvas_height),
        tile_size=int(row.tile_size),
        theme=row.theme,
        rooms=list(row.rooms_json or []),
        furniture=list(row.furniture_json or []),
        waypoints=dict(row.waypoints_json or {}),
        is_active=bool(row.is_active),
        updated_at=_ensure_utc(row.updated_at) or utc_now(),
    )


def qa_report_row_to_dict(row: Any) -> dict[str, Any]:
    findings = list(row.findings_json or [])
    checks = []
    warn_count = 0
    for idx, item in enumerate(findings):
        passed = bool(item.get("passed", False))
        raw_status = str(item.get("status") or ("PASS" if passed else "FAIL")).upper()
        if raw_status == "WARN":
            warn_count += 1
        checks.append(
            {
                "check_id": str(item.get("check_id") or item.get("check") or f"chk_{idx}"),
                "category": str(item.get("category") or row.suite_name),
                "name": str(item.get("name") or item.get("check") or f"Check {idx + 1}"),
                "status": raw_status if raw_status in ("PASS", "WARN", "FAIL", "SKIP") else ("PASS" if passed else "FAIL"),
                "message": str(item.get("message") or item.get("detail") or ""),
                "details": dict(item.get("details") or {}),
            }
        )
    overall = str(row.status or "PASS").upper()
    if overall not in ("PASS", "WARN", "FAIL"):
        overall = "FAIL" if int(row.checks_failed or 0) > 0 else "PASS"
    return {
        "report_id": row.report_id,
        "generated_at_utc": _ensure_utc(row.created_at).isoformat() if row.created_at else utc_now().isoformat(),
        "overall_status": overall,
        "passed_count": int(row.checks_passed or 0),
        "warn_count": warn_count,
        "fail_count": int(row.checks_failed or 0),
        "checks": checks,
        "summary": row.summary,
    }


@dataclass
class BotControlState:
    status: str = "STOPPED"  # STOPPED | RUNNING | PAUSED
    mode: AccountMode = AccountMode.BACKTEST
    active_strategy_ids: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=lambda: ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD"])
    started_at: str | None = None
    updated_at: str = field(default_factory=lambda: utc_now().isoformat())
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "mode": self.mode.value,
            "active_strategy_ids": list(self.active_strategy_ids),
            "symbols": list(self.symbols),
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "last_error": self.last_error,
        }


class NexusRuntime:
    """Singleton application runtime container wired during FastAPI lifespan."""

    def __init__(self, settings: NexusSettings | None = None) -> None:
        self.settings: NexusSettings = settings or get_settings()
        self.settings.ensure_data_dirs()
        configure_logging(self.settings.NEXUS_LOG_LEVEL)

        # Core infrastructure
        self.secret_store = SecretStore()
        self.audit = AuditLogger()
        self.notifications = NotificationCenter()
        self.qa_engine = QAEngine()
        self.scheduler = NexusScheduler(timezone="UTC")
        self.rate_limiter = SlidingWindowRateLimiter(max_requests=240, window_seconds=60.0)
        self.event_bus = EventBus(persist_fn=self._persist_event)

        # Brokers & Market Data
        self.sim_broker = SimulatedBrokerAdapter(
            account_id="acct_backtest",
            label="Backtest Paper ($1,000)",
            initial_balance=DEFAULT_PAPER_BALANCE_USD,
            leverage=100,
            currency="USD",
            account_mode=AccountMode.BACKTEST,
            magic_number=self.settings.MT5_MAGIC_NUMBER,
        )
        self.sim_broker.initialize()
        self.mt5_adapter = MT5BrokerAdapter(
            account_id="acct_demo",
            label="MT5 Demo Terminal",
            account_mode=AccountMode.DEMO,
            settings=self.settings,
        )
        self.duckdb_store = DuckDBMarketStore(base_dir=self.settings.resolved_parquet_dir)
        self.session_engine = SessionEngine()
        self.economic_calendar = EconomicCalendarEngine()
        self.market_data_engine = MarketDataEngine(
            store=self.duckdb_store,
            broker_adapter=self.sim_broker,
            session_engine=self.session_engine,
            symbol_specs=default_symbol_specs(),
        )
        self.indicator_engine = TechnicalIndicatorEngine()
        self.price_action_engine = PriceActionEngine()
        self.ict_smc_engine = ICTSMCEngine(session_engine=self.session_engine)
        self.signal_fusion_engine = SignalFusionEngine()
        self.strategy_registry: StrategyRegistry = get_default_registry()

        # Risk & Execution
        self.mode_guard = ModeGuard(initial_mode=AccountMode.BACKTEST, settings=self.settings)
        self.risk_profile: RiskProfile = create_default_risk_profile()
        self.sizing_engine = PositionSizingEngine()
        self.sl_tp_engine = SLTPEngine()
        self.margin_cost_engine = MarginCostEngine()
        self.portfolio_engine = PortfolioEngine()
        self.risk_engine = RiskEngine(
            policy=RiskPolicy.from_profile(self.risk_profile),
            sizing_engine=self.sizing_engine,
            sl_tp_engine=self.sl_tp_engine,
            margin_cost_engine=self.margin_cost_engine,
            portfolio_engine=self.portfolio_engine,
            economic_calendar=self.economic_calendar,
            mode_guard=self.mode_guard,
        )
        self.position_mgmt = PositionManagementEngine(
            magic_number=self.settings.MT5_MAGIC_NUMBER,
            event_bus=self.event_bus,
        )
        self.journal_engine = TradingJournalEngine(persist=True, session_factory=SessionLocal)
        self.execution_engine = ExecutionEngine(
            mode_guard=self.mode_guard,
            position_mgmt=self.position_mgmt,
            journal_engine=self.journal_engine,
            event_bus=self.event_bus,
            magic_number=self.settings.MT5_MAGIC_NUMBER,
            expected_account_id="acct_backtest",
            require_account_identity_pin=False,
            token_verifier=self._verify_risk_decision_token,
        )

        # Backtest, Optimization, Evaluation, ML
        self.evaluation_engine = PerformanceEvaluationEngine(session_engine=self.session_engine)
        self.backtest_engine = BacktestEngine(
            market_data_engine=self.market_data_engine,
            strategy_registry=self.strategy_registry,
            session_engine=self.session_engine,
            evaluation_engine=self.evaluation_engine,
            economic_calendar=self.economic_calendar,
            symbol_specs=default_symbol_specs(),
        )
        self.optimization_engine = OptimizationEngine(
            backtest_engine=self.backtest_engine,
            strategy_registry=self.strategy_registry,
        )
        self.ml_engine = MLEngine(models_dir=self.settings.resolved_models_dir)

        # LLM Gateway & Intelligence Engines
        llm_config, llm_api_key, routing_overrides = self._load_persisted_llm_settings()
        self.llm_gateway = NineRouterGateway(
            config=llm_config,
            settings=self.settings,
            api_key=llm_api_key,
            secret_store=self.secret_store,
            db_session_factory=SessionLocal,
            event_bus=self.event_bus,
            agent_model_overrides=routing_overrides,
        )
        self.fundamental_engine = FundamentalEngine(llm_gateway=self.llm_gateway)
        self.sentiment_engine = SentimentEngine(llm_gateway=self.llm_gateway)

        # Multi-agent runtime, Workflows, Chat, Virtual Office
        self.atlas = ATLASOrchestrator(
            event_bus=self.event_bus,
            market_data_engine=self.market_data_engine,
            session_engine=self.session_engine,
            economic_calendar=self.economic_calendar,
            strategy_registry=self.strategy_registry,
            ml_engine=self.ml_engine,
            fusion_engine=self.signal_fusion_engine,
            risk_engine=self.risk_engine,
            execution_engine=self.execution_engine,
            position_mgmt=self.position_mgmt,
            journal_engine=self.journal_engine,
            evaluation_engine=self.evaluation_engine,
            backtest_engine=self.backtest_engine,
            qa_engine=self.qa_engine,
            broker=self.sim_broker,
            llm_gateway=self.llm_gateway,
            account_mode=AccountMode.BACKTEST,
            register_on_init=False,
        )
        self.workflow_engine = WorkflowEngine()
        self.chat_service = AgentChatService(
            event_bus=self.event_bus,
            market_data_engine=self.market_data_engine,
            session_factory=SessionLocal,
            atlas=self.atlas,
            llm_gateway=self.llm_gateway,
        )
        self.office_events = OfficeEventEngine(event_bus=self.event_bus)

        # Runtime state buffers (bounded, non-trading control metadata)
        self._lock = threading.RLock()
        self.bot_state = BotControlState()
        self.strategy_enabled: dict[str, bool] = {}
        self.optimization_runs: deque[dict[str, Any]] = deque(maxlen=100)
        self.workflow_runs: deque[WorkflowRunRecord] = deque(maxlen=200)
        self.meetings: deque[dict[str, Any]] = deque(maxlen=100)
        self.runtime_settings: dict[str, Any] = self._load_runtime_settings()
        self.started: bool = False
        self.startup_completed_at: str | None = None
        self.ws_manager: Any = None

    def _verify_risk_decision_token(self, decision: Any, proposal: TradeProposal) -> bool:
        """Bind HMAC decision verification strictly to proposal identity, symbol, and side."""
        return self.risk_engine.verify_decision_token(
            decision,
            proposal_id=proposal.proposal_id,
            volume=getattr(decision, "approved_volume", None),
            sl=getattr(decision, "effective_stop_loss", None),
            tp=getattr(decision, "effective_take_profit", None),
            symbol=proposal.symbol,
            side=proposal.side,
            require_approved=True,
        )

    def _persist_event(self, event: EventEnvelope) -> None:
        db = SessionLocal()
        try:
            save_event(db, event)
        except Exception as exc:
            logger.warning("event_persist_failed", error=str(exc), event_id=event.event_id)
        finally:
            db.close()

    def _settings_file(self) -> Path:
        return self.settings.resolved_secrets_dir / SETTINGS_FILE_NAME

    def _load_runtime_settings(self) -> dict[str, Any]:
        defaults: dict[str, Any] = {
            "theme": "dark_executive",
            "language": "en",
            "wizard_completed": False,
            "default_symbol": "EURUSD",
            "default_timeframe": "M15",
            "notifications_enabled": True,
            "paper_balance_usd": DEFAULT_PAPER_BALANCE_USD,
            "micro_sandbox_usd": DEFAULT_MICRO_SANDBOX_USD,
            "allow_live_cent_env": self.settings.ALLOW_LIVE_CENT,
            "allow_live_standard_env": self.settings.ALLOW_LIVE_STANDARD,
        }
        path = self._settings_file()
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    defaults.update(redact_dict(loaded))
            except Exception as exc:
                logger.warning("runtime_settings_load_failed", error=str(exc))
        return defaults

    def save_runtime_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        blocked_keys = {"LLM_API_KEY", "MT5_PASSWORD", "NEXUS_API_TOKEN", "api_key", "password", "token"}
        safe_updates = {k: v for k, v in updates.items() if k not in blocked_keys}
        with self._lock:
            self.runtime_settings.update(redact_dict(safe_updates))
            self.runtime_settings["updated_at"] = utc_now().isoformat()
            path = self._settings_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.runtime_settings, indent=2), encoding="utf-8")
            return dict(self.runtime_settings)

    def _load_persisted_llm_settings(
        self,
    ) -> tuple[LLMProviderConfig | None, str | None, dict[str, str]]:
        cfg: LLMProviderConfig | None = None
        api_key: str | None = None
        routing: dict[str, str] = {}
        try:
            raw_key = self.secret_store.get_secret(LLM_API_KEY_SECRET_KEY)
            if raw_key and not self.settings.LLM_API_KEY:
                api_key = raw_key
            raw_cfg = self.secret_store.get_secret(LLM_CONFIG_SECRET_KEY)
            if raw_cfg:
                parsed = json.loads(raw_cfg)
                if isinstance(parsed, dict):
                    parsed.pop("api_key", None)
                    parsed.pop("api_key_masked", None)
                    cfg = LLMProviderConfig.model_validate(parsed)
            raw_routing = self.secret_store.get_secret(LLM_ROUTING_SECRET_KEY)
            if raw_routing:
                parsed_routing = json.loads(raw_routing)
                if isinstance(parsed_routing, dict):
                    routing = {str(k): str(v) for k, v in parsed_routing.items() if v}
        except Exception as exc:
            logger.warning("llm_secret_store_load_failed", error=str(exc))
        return cfg, api_key, routing

    def persist_llm_config(self, cfg: LLMProviderConfig, *, routing: dict[str, str] | None = None) -> None:
        safe = cfg.model_dump(mode="json")
        safe.pop("api_key_masked", None)
        self.secret_store.set_secret(LLM_CONFIG_SECRET_KEY, json.dumps(safe))
        if routing is not None:
            self.secret_store.set_secret(LLM_ROUTING_SECRET_KEY, json.dumps(routing))

    def active_broker(self) -> Any:
        if self.mode_guard.current_mode == AccountMode.BACKTEST:
            return self.sim_broker
        return self.mt5_adapter

    def get_active_account(self, db: Session | None = None) -> AccountInfo:
        owns_db = db is None
        session = db if db is not None else SessionLocal()
        try:
            mode = self.mode_guard.current_mode.value
            row = session.execute(
                select(AccountModel).where(AccountModel.mode == mode).limit(1)
            ).scalar_one_or_none()
            if row is not None:
                return AccountInfo(**account_row_to_dict(row))
        finally:
            if owns_db:
                session.close()
        return AccountInfo(
            account_id="acct_backtest",
            label="Backtest Paper ($1,000)",
            broker="LOCAL_SIM",
            mode=AccountMode.BACKTEST,
            balance=DEFAULT_PAPER_BALANCE_USD,
            equity=DEFAULT_PAPER_BALANCE_USD,
            free_margin=DEFAULT_PAPER_BALANCE_USD,
            leverage=100,
        )

    def _seed_database(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        db = SessionLocal()
        try:
            # 1. Accounts (BACKTEST $1000 paper active, DEMO placeholder, CENT/STANDARD locked)
            default_accounts = [
                {
                    "account_id": "acct_backtest",
                    "label": "Backtest Paper ($1,000)",
                    "broker": "LOCAL_SIM",
                    "server": "LOCAL_SIM",
                    "login_masked": "SIM-0001",
                    "mode": AccountMode.BACKTEST.value,
                    "currency": "USD",
                    "balance": DEFAULT_PAPER_BALANCE_USD,
                    "equity": DEFAULT_PAPER_BALANCE_USD,
                    "margin": 0.0,
                    "free_margin": DEFAULT_PAPER_BALANCE_USD,
                    "leverage": 100,
                    "is_locked": False,
                    "is_active": True,
                    "is_cent_account": False,
                    "metadata_json": {"micro_sandbox_capital_usd": DEFAULT_MICRO_SANDBOX_USD},
                },
                {
                    "account_id": "acct_demo",
                    "label": "MT5 Demo Account (Awaiting Terminal)",
                    "broker": "MT5",
                    "server": self.settings.MT5_SERVER or "",
                    "login_masked": (
                        f"****{self.settings.MT5_LOGIN[-4:]}"
                        if len(self.settings.MT5_LOGIN) > 4
                        else ("****" if self.settings.MT5_LOGIN else "")
                    ),
                    "mode": AccountMode.DEMO.value,
                    "currency": "USD",
                    "balance": 0.0,
                    "equity": 0.0,
                    "margin": 0.0,
                    "free_margin": 0.0,
                    "leverage": 100,
                    "is_locked": False,
                    "is_active": False,
                    "is_cent_account": False,
                    "metadata_json": {"awaiting_mt5": True},
                },
                {
                    "account_id": "acct_cent",
                    "label": "Live Cent Account (Locked)",
                    "broker": "MT5",
                    "server": "",
                    "login_masked": "",
                    "mode": AccountMode.CENT.value,
                    "currency": "USC",
                    "balance": 0.0,
                    "equity": 0.0,
                    "margin": 0.0,
                    "free_margin": 0.0,
                    "leverage": 100,
                    "is_locked": self.settings.is_cent_locked,
                    "is_active": False,
                    "is_cent_account": True,
                    "metadata_json": {"locked_by_default": True},
                },
                {
                    "account_id": "acct_standard",
                    "label": "Live Standard Account (Locked)",
                    "broker": "MT5",
                    "server": "",
                    "login_masked": "",
                    "mode": AccountMode.STANDARD.value,
                    "currency": "USD",
                    "balance": 0.0,
                    "equity": 0.0,
                    "margin": 0.0,
                    "free_margin": 0.0,
                    "leverage": 100,
                    "is_locked": self.settings.is_standard_locked,
                    "is_active": False,
                    "is_cent_account": False,
                    "metadata_json": {"locked_by_default": True},
                },
            ]
            for acct in default_accounts:
                if db.get(AccountModel, acct["account_id"]) is None:
                    upsert_account(db, acct)
            counts["accounts"] = len(db.execute(select(AccountModel)).scalars().all())

            # 2. Symbols
            for sym, spec in default_symbol_specs().items():
                if db.get(SymbolModel, sym) is None:
                    db.add(SymbolModel(**spec.model_dump()))
            db.commit()
            counts["symbols"] = len(db.execute(select(SymbolModel)).scalars().all())

            # 3. All 31 agents + initial configurations
            for defn in get_agent_definitions():
                if db.get(AgentModel, defn.agent_id) is None:
                    db.add(
                        AgentModel(
                            agent_id=defn.agent_id,
                            display_name=defn.display_name,
                            codename=defn.codename,
                            role=defn.role,
                            division=defn.division.value,
                            description=defn.description,
                            runtime_kind=defn.runtime_kind,
                            state=defn.state.value,
                            enabled=defn.enabled,
                            is_critical=defn.is_critical,
                            can_be_disabled=defn.can_be_disabled,
                            llm_role=defn.llm_role,
                            model_id=defn.model_id,
                            tools_allowed=list(defn.tools_allowed),
                            inputs_json=list(defn.inputs),
                            outputs_json=list(defn.outputs),
                            version=defn.version,
                            room_id=defn.room_id,
                            seat_id=defn.seat_id,
                            avatar_key=defn.avatar_key,
                            last_heartbeat_at=utc_now(),
                        )
                    )
                    db.flush()
                if get_active_agent_config(db, defn.agent_id) is None:
                    db.add(
                        AgentConfigurationModel(
                            agent_id=defn.agent_id,
                            version=1,
                            is_active=True,
                            enabled=defn.enabled,
                            llm_role=defn.llm_role,
                            model_id=defn.model_id,
                            reason="initial_seed",
                        )
                    )
            db.commit()
            counts["agents"] = len(db.execute(select(AgentModel)).scalars().all())

            # 4. Character configurations (31 PixiJS characters)
            for char in get_character_configs():
                if db.get(CharacterConfigurationModel, char.agent_id) is None:
                    db.add(
                        CharacterConfigurationModel(
                            agent_id=char.agent_id,
                            display_name=char.display_name,
                            codename=char.codename,
                            division=char.division.value,
                            sprite_key=char.sprite_key,
                            skin_tone=char.skin_tone,
                            outfit_color=char.outfit_color,
                            hair_color=char.hair_color,
                            accent_color=char.accent_color,
                            idle_animation=char.idle_animation,
                            scale=char.scale,
                            home_room_id=char.home_room_id,
                            home_seat_x=char.home_seat_x,
                            home_seat_y=char.home_seat_y,
                            facing=char.facing,
                            metadata_json=dict(char.metadata),
                        )
                    )
            db.commit()
            counts["characters"] = len(db.execute(select(CharacterConfigurationModel)).scalars().all())

            # 5. Default OfficeLayout
            if get_active_office_layout(db) is None:
                upsert_office_layout(db, build_default_office_layout())
            counts["office_layouts"] = len(db.execute(select(OfficeLayoutModel)).scalars().all())

            # 6. Default Workflow Templates
            for tmpl in self.workflow_engine.get_default_templates():
                if db.get(WorkflowModel, tmpl.workflow_id) is None:
                    db.add(
                        WorkflowModel(
                            workflow_id=tmpl.workflow_id,
                            name=tmpl.name,
                            description=tmpl.description,
                            active_version=tmpl.version,
                            is_active=tmpl.is_active,
                        )
                    )
                    db.flush()
                    db.add(
                        WorkflowVersionModel(
                            workflow_id=tmpl.workflow_id,
                            version=tmpl.version,
                            nodes_json=[n.model_dump(mode="json") for n in tmpl.nodes],
                            edges_json=[e.model_dump(mode="json") for e in tmpl.edges],
                            metadata_json=dict(tmpl.metadata),
                            validation_status="VALID",
                            created_by="system_seed",
                        )
                    )
            db.commit()
            counts["workflows"] = len(db.execute(select(WorkflowModel)).scalars().all())

            # 7. Default 15 Strategies
            for meta in self.strategy_registry.list_strategies():
                if db.get(StrategyModel, meta.strategy_id) is None:
                    db.add(
                        StrategyModel(
                            strategy_id=meta.strategy_id,
                            name=meta.name,
                            category=str(meta.mtf_preset.name if meta.mtf_preset else "QUANT"),
                            description=meta.description,
                            status=meta.status.value,
                            active_version=meta.version,
                            supported_symbols=list(meta.supported_symbols),
                            supported_timeframes=[
                                tf.value if hasattr(tf, "value") else str(tf)
                                for tf in meta.supported_timeframes
                            ],
                        )
                    )
                    db.flush()
                    db.add(
                        StrategyVersionModel(
                            strategy_id=meta.strategy_id,
                            version=meta.version,
                            parameters=dict(meta.parameters),
                            rules_summary="; ".join(meta.entry_rules[:5]),
                            validation_metrics={},
                            is_baseline_validated=(meta.status.value == "BASELINE_VALIDATED"),
                        )
                    )
                self.strategy_enabled.setdefault(meta.strategy_id, meta.status.value != "DISABLED")
            db.commit()
            counts["strategies"] = len(db.execute(select(StrategyModel)).scalars().all())

            # 8. Default synthetic economic events (explicitly tagged SYNTHETIC_SEED_DATA)
            existing_events = db.execute(select(EconomicEventModel).limit(1)).scalar_one_or_none()
            if existing_events is None:
                syn_file = self.settings.resolved_parquet_dir / "synthetic_economic_events.json"
                if syn_file.exists():
                    self.economic_calendar.load_from_json(syn_file, replace=True)
                else:
                    raw_events = seed_economic_events(source="SYNTHETIC_SEED_DATA")
                    self.economic_calendar.ingest_events(raw_events, replace=True)
                self.economic_calendar.save_to_db(db)
            else:
                self.economic_calendar.load_from_db(db, replace=True)
            counts["economic_events"] = len(db.execute(select(EconomicEventModel)).scalars().all())

            # Sync EventBus monotonic sequence from DB
            self.event_bus.set_initial_sequence(get_max_event_sequence(db))
        finally:
            db.close()
        return counts

    async def startup(self) -> None:
        if self.started:
            return
        init_db(get_engine())
        get_or_create_api_token()
        counts = self._seed_database()

        # Sync active office layout ID into OfficeEventEngine
        db = SessionLocal()
        try:
            active_layout = get_active_office_layout(db)
            if active_layout is not None:
                self.office_events.layout_id = active_layout.layout_id
        finally:
            db.close()

        # Register all 31 agents and flush registration events into EventBus + Office projection
        self.atlas.register_all_agents()
        await asyncio.sleep(0.05)
        self.office_events.sync_from_bus()
        self.office_events.drain_subscriber()

        # Seed initial read-only market snapshot (places zero orders / zero fake trades)
        try:
            self.market_data_engine.create_snapshot(
                "EURUSD",
                Timeframe.M15,
                raise_on_stale=False,
            )
        except Exception as exc:
            logger.warning("initial_market_snapshot_skipped", error=str(exc))

        # Start scheduler (no automated order placement jobs registered)
        if not self.scheduler.is_running:
            self.scheduler.start()

        self.notifications.push(
            "NEXUS Runtime Ready",
            f"Initialized {counts.get('agents', 0)} agents, {counts.get('strategies', 0)} strategies, "
            f"{counts.get('accounts', 0)} accounts (CENT & STANDARD locked).",
            severity=NotificationSeverity.INFO,
            category="startup",
            source="nexus.api",
        )
        self.audit.log(
            actor="system",
            action="runtime.startup",
            resource_type="system",
            resource_id="nexus-api",
            details={"counts": counts, "cent_locked": self.mode_guard.is_cent_locked, "standard_locked": self.mode_guard.is_standard_locked},
        )
        self.started = True
        self.startup_completed_at = utc_now().isoformat()

    async def shutdown(self) -> None:
        if self.ws_manager is not None:
            await self.ws_manager.shutdown()
        if self.scheduler.is_running:
            self.scheduler.shutdown(wait=False)
        self.office_events.detach()
        await self.llm_gateway.aclose()
        try:
            self.mt5_adapter.shutdown()
        except Exception:
            pass
        self.started = False

    def build_health_payload(self) -> dict[str, Any]:
        try:
            db_health = check_db_health(get_engine())
            db_ok = bool(db_health.get("ok"))
        except Exception as exc:
            db_health = {"ok": False, "error": str(exc)}
            db_ok = False

        duckdb_ok = self.settings.resolved_parquet_dir.exists()
        try:
            mt5_status_obj = self.mt5_adapter.check_connection()
            mt5_connected = bool(mt5_status_obj.connected)
            mt5_status = mt5_status_obj.message
        except Exception as exc:
            mt5_connected = False
            mt5_status = f"MT5 unavailable: {type(exc).__name__}"

        llm_health = self.llm_gateway.get_health()
        llm_status = str(llm_health.get("status") or "UNKNOWN")
        llm_reachable = llm_status == "ONLINE"
        emergency_paused = bool(
            self.execution_engine.control_state.entries_paused
            or self.execution_engine.control_state.service_stopped
            or self.execution_engine.control_state.emergency_stop_active
            or self.risk_engine.is_kill_switch_active
        )
        return {
            "status": "OK" if db_ok else "DEGRADED",
            "service": "nexus-api",
            "version": "1.0.0",
            "timestamp_utc": utc_now().isoformat(),
            "account_mode": self.mode_guard.current_mode.value,
            "db_ok": db_ok,
            "duckdb_ok": duckdb_ok,
            "mt5_connected": mt5_connected,
            "mt5_status": mt5_status,
            "llm_reachable": llm_reachable,
            "llm_status": llm_status,
            "emergency_paused": emergency_paused,
            "details": redact_dict(
                {
                    "db": db_health,
                    "cent_locked": self.mode_guard.is_cent_locked,
                    "standard_locked": self.mode_guard.is_standard_locked,
                    "event_bus": self.event_bus.stats(),
                    "bot_status": self.bot_state.status,
                    "scheduler_running": self.scheduler.is_running,
                }
            ),
        }


def get_runtime(request: Request) -> NexusRuntime:
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="NEXUS runtime is not initialized.",
        )
    return runtime


__all__ = [
    "NexusRuntime",
    "account_row_to_dict",
    "agent_row_to_dict",
    "event_row_to_dict",
    "get_runtime",
    "office_layout_row_to_model",
    "qa_report_row_to_dict",
    "require_auth",
    "strategy_rows_to_dict",
    "workflow_rows_to_dict",
]
