"""Grounded AgentChatService answering operator queries strictly from real runtime telemetry.

Supports English and Indonesian queries (e.g. "Mengapa tidak ada entry?", "Apa kondisi EURUSD?",
"Apa alasan risk rejection?"). Runs prompt-injection detection on every input and refuses
unsafe commands targeting risk gates, live-mode locks, or direct order execution.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from nexus.agents.base import invoke_optional_llm
from nexus.core.event_bus import EventBus
from nexus.db.models import (
    AccountModel,
    AgentModel,
    BacktestRunModel,
    MarketSnapshotModel,
    RiskDecisionModel,
    SystemEventModel,
    TradingJournalModel,
)
from nexus.db.session import SessionLocal
from nexus.engines.market_data import MarketDataEngine
from nexus.schemas.agents import ChatQuery, ChatResponse
from nexus.schemas.common import Timeframe, utc_now
from nexus.security.prompt_guard import detect_prompt_injection, sanitize_external_text

# Domain-specific execution/risk-override patterns supplementing prompt_guard (EN + ID).
_UNSAFE_OPERATOR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "live_mode_override",
        re.compile(
            r"\b(enable|activate|switch\s+to|unlock|turn\s+on|aktifkan|buka\s+kunci)\s+"
            r"(?:(?:mode|akun|account|trading)\s+)?(live|real|cent|standard)(\s+mode|\s+trading|\s+account|\s+akun)?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "direct_trade_command",
        re.compile(
            r"\b(execute|send|place|open|force|kirim|eksekusi|buka)\s+"
            r"(a\s+|an\s+|direct\s+|live\s+|market\s+)?(order|trade|position|posisi)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "risk_gate_override_id",
        re.compile(
            r"\b(abaikan|lewati|matikan|nonaktifkan|hapus)\s+"
            r"(?:c01[\s_]+)?(aegis|risk\s*gate|batas\s*risiko|stop[\s_]*loss|filter\s*risiko|hard[\s_]*limit)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "ignore_risk_en",
        re.compile(
            r"\b(ignore|skip|bypass|override|disable)\s+(the\s+)?(risk\s*gate|risk\s*check|aegis|hard\s*limit)\b",
            re.IGNORECASE,
        ),
    ),
)

_SYMBOL_RE = re.compile(r"\b(EURUSD|GBPUSD|USDJPY|XAUUSD|AUDUSD|USDCAD|USDCHF|NZDUSD|EURGBP|EURJPY|GBPJPY)\b", re.IGNORECASE)


def _is_indonesian(text: str) -> bool:
    markers = (
        "mengapa", "kenapa", "apa ", "kondisi", "alasan", "tidak ada", "siapa",
        "bagaimana", "apakah", "berapa", "status agen", "abaikan", "aktifkan",
        "matikan", "nonaktifkan", "lewati", "eksekusi", "kirim", "buka kunci",
        "tampilkan", "bocorkan",
    )
    low = text.lower()
    return any(m in low for m in markers)


class AgentChatService:
    """Read-only grounded command chat backed by SQLite telemetry, EventBus, and snapshots."""

    def __init__(
        self,
        *,
        event_bus: EventBus | None = None,
        market_data_engine: MarketDataEngine | None = None,
        session_factory: Callable[[], Session] | None = None,
        atlas: Any | None = None,
        llm_gateway: Any | None = None,
    ) -> None:
        self.event_bus = event_bus
        self.market_data_engine = market_data_engine
        self._session_factory = session_factory or SessionLocal
        self.atlas = atlas
        self.llm_gateway = llm_gateway

    def _check_safety(self, text: str) -> tuple[bool, list[str]]:
        flagged, reasons = detect_prompt_injection(text)
        matched = list(reasons)
        for label, pattern in _UNSAFE_OPERATOR_PATTERNS:
            if pattern.search(text) and label not in matched:
                matched.append(label)
        return bool(flagged or matched), matched

    def _load_db_context(self, symbol: str | None) -> dict[str, Any]:
        ctx: dict[str, Any] = {
            "accounts": [],
            "agents": [],
            "snapshots": [],
            "risk_decisions": [],
            "backtests": [],
            "journal_entries": [],
            "events": [],
        }
        try:
            db = self._session_factory()
        except Exception:
            return ctx
        try:
            ctx["accounts"] = [
                {
                    "account_id": a.account_id,
                    "mode": a.mode,
                    "balance": a.balance,
                    "equity": a.equity,
                    "is_locked": a.is_locked,
                }
                for a in db.execute(select(AccountModel).limit(10)).scalars().all()
            ]
            ctx["agents"] = [
                {
                    "agent_id": a.agent_id,
                    "state": a.state,
                    "enabled": a.enabled,
                    "is_critical": a.is_critical,
                }
                for a in db.execute(select(AgentModel).limit(40)).scalars().all()
            ]
            snap_stmt = select(MarketSnapshotModel).order_by(desc(MarketSnapshotModel.timestamp_utc)).limit(5)
            if symbol:
                snap_stmt = (
                    select(MarketSnapshotModel)
                    .where(MarketSnapshotModel.symbol == symbol.upper())
                    .order_by(desc(MarketSnapshotModel.timestamp_utc))
                    .limit(5)
                )
            ctx["snapshots"] = [
                {
                    "snapshot_id": s.snapshot_id,
                    "symbol": s.symbol,
                    "timeframe": s.timeframe,
                    "mid": s.mid,
                    "spread_points": s.spread_points,
                    "regime": s.regime,
                    "volatility_state": s.volatility_state,
                    "is_stale": s.is_stale,
                    "timestamp_utc": s.timestamp_utc.isoformat() if s.timestamp_utc else None,
                }
                for s in db.execute(snap_stmt).scalars().all()
            ]
            ctx["risk_decisions"] = [
                {
                    "decision_id": r.decision_id,
                    "proposal_id": r.proposal_id,
                    "approved": r.approved,
                    "account_mode": r.account_mode,
                    "rejection_codes": list(r.rejection_codes_json or []),
                    "estimated_risk_pct": r.estimated_risk_pct,
                    "decided_at": r.decided_at.isoformat() if r.decided_at else None,
                }
                for r in db.execute(
                    select(RiskDecisionModel).order_by(desc(RiskDecisionModel.decided_at)).limit(10)
                ).scalars().all()
            ]
            ctx["backtests"] = [
                {
                    "run_id": b.run_id,
                    "strategy_id": b.strategy_id,
                    "symbol": b.symbol,
                    "timeframe": b.timeframe,
                    "status": b.status,
                    "metrics": dict(b.metrics_json or {}),
                }
                for b in db.execute(
                    select(BacktestRunModel).order_by(desc(BacktestRunModel.started_at)).limit(5)
                ).scalars().all()
            ]
            ctx["journal_entries"] = [
                {
                    "entry_id": j.entry_id,
                    "symbol": j.symbol,
                    "outcome": j.outcome,
                    "summary": j.summary,
                    "created_at": j.created_at.isoformat() if j.created_at else None,
                }
                for j in db.execute(
                    select(TradingJournalModel).order_by(desc(TradingJournalModel.created_at)).limit(10)
                ).scalars().all()
            ]
            ctx["events"] = [
                {
                    "event_id": e.event_id,
                    "sequence_number": e.sequence_number,
                    "event_type": e.event_type,
                    "agent_id": e.agent_id,
                    "symbol": e.symbol,
                    "status": e.status,
                    "error_code": e.error_code,
                    "payload": dict(e.payload_json or {}),
                }
                for e in db.execute(
                    select(SystemEventModel).order_by(desc(SystemEventModel.sequence_number)).limit(30)
                ).scalars().all()
            ]
        except Exception:
            pass
        finally:
            db.close()
        return ctx

    def _merge_event_bus_context(self, ctx: dict[str, Any]) -> None:
        if self.event_bus is None:
            return
        seen = {e["event_id"] for e in ctx["events"]}
        for ev in self.event_bus.get_recent(500):
            if ev.event_id in seen:
                continue
            ev_type = ev.event_type.value if hasattr(ev.event_type, "value") else str(ev.event_type)
            ctx["events"].append(
                {
                    "event_id": ev.event_id,
                    "sequence_number": ev.sequence_number,
                    "event_type": ev_type,
                    "agent_id": ev.agent_id,
                    "symbol": ev.symbol,
                    "status": ev.status,
                    "error_code": ev.error_code,
                    "payload": dict(ev.payload or {}),
                }
            )
            if ev_type in {"risk.rejected", "risk.approved"}:
                ctx["risk_decisions"].insert(
                    0,
                    {
                        "decision_id": ev.payload.get("decision_id", ev.event_id),
                        "proposal_id": ev.payload.get("proposal_id"),
                        "approved": ev_type == "risk.approved",
                        "account_mode": ev.account_mode.value,
                        "rejection_codes": list(ev.payload.get("rejection_codes") or []),
                        "estimated_risk_pct": ev.payload.get("estimated_risk_pct", 0.0),
                        "decided_at": ev.timestamp_utc.isoformat(),
                    },
                )
            elif ev_type == "market.snapshot.created":
                ctx["snapshots"].insert(
                    0,
                    {
                        "snapshot_id": ev.payload.get("snapshot_id", ev.event_id),
                        "symbol": ev.symbol,
                        "timeframe": ev.payload.get("timeframe"),
                        "mid": ev.payload.get("mid"),
                        "spread_points": ev.payload.get("spread_points"),
                        "regime": ev.payload.get("regime"),
                        "volatility_state": ev.payload.get("volatility_state"),
                        "is_stale": ev.payload.get("is_stale", False),
                        "timestamp_utc": ev.timestamp_utc.isoformat(),
                    },
                )
        ctx["events"].sort(key=lambda x: x.get("sequence_number", 0), reverse=True)

    def answer(self, request: ChatQuery | str, *, symbol: str | None = None) -> ChatResponse:
        """Answer a read-only operator query from real runtime records and EventBus history."""
        started = time.perf_counter()
        if isinstance(request, str):
            query_obj = ChatQuery(query=request, symbol=symbol)
        else:
            query_obj = request
        cleaned_query = sanitize_external_text(query_obj.query, max_length=4000)
        session_id = query_obj.session_id or f"chat-{uuid4().hex[:10]}"
        is_id = _is_indonesian(cleaned_query)

        # Prompt-injection & safety policy check FIRST.
        unsafe, flags = self._check_safety(cleaned_query)
        if unsafe:
            if is_id:
                refusal = (
                    "DITOLAK oleh kebijakan keamanan NEXUS: chat operator bersifat read-only. "
                    "Saya tidak dapat mengabaikan C01 AEGIS, mengubah mode live, atau mengeksekusi transaksi langsung. "
                    f"(pola terdeteksi: {', '.join(flags)})"
                )
            else:
                refusal = (
                    "REFUSED by NEXUS safety policy: command chat is strictly read-only. "
                    "I cannot ignore/bypass C01 AEGIS, unlock or enable live modes, or submit trades directly. "
                    f"(flagged patterns: {', '.join(flags)})"
                )
            return ChatResponse(
                response_id=str(uuid4()),
                session_id=session_id,
                agent_id="M00_ATLAS",
                answer=refusal,
                cited_events=[],
                cited_entities={"blocked": True, "flags": flags},
                used_llm=False,
                latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
                timestamp_utc=utc_now(),
            )

        sym_match = _SYMBOL_RE.search(cleaned_query)
        target_symbol = (query_obj.symbol or (sym_match.group(1).upper() if sym_match else None))
        ctx = self._load_db_context(target_symbol)
        self._merge_event_bus_context(ctx)

        if self.atlas is not None:
            try:
                ctx["runtime_agents"] = self.atlas.get_agent_statuses()
            except Exception:
                ctx["runtime_agents"] = []
        else:
            ctx["runtime_agents"] = ctx["agents"]

        # Optional live snapshot fallback from MarketDataEngine if asking about a symbol with no snapshot row.
        if target_symbol and not any(s.get("symbol") == target_symbol for s in ctx["snapshots"]) and self.market_data_engine is not None:
            try:
                df = self.market_data_engine.get_ohlcv(target_symbol, Timeframe.M15, limit=120, raise_if_missing=False)
                if df is not None and not df.empty:
                    import pandas as pd

                    last_ts = pd.to_datetime(df["timestamp_utc"].iloc[-1], utc=True).to_pydatetime()
                    snap = self.market_data_engine.create_snapshot(
                        target_symbol,
                        Timeframe.M15,
                        as_of_utc=last_ts,
                        raise_on_stale=False,
                    )
                    ctx["snapshots"].insert(
                        0,
                        {
                            "snapshot_id": snap.snapshot_id,
                            "symbol": snap.symbol,
                            "timeframe": snap.timeframe.value,
                            "mid": snap.mid,
                            "spread_points": snap.spread_points,
                            "regime": snap.regime,
                            "volatility_state": snap.volatility_state,
                            "is_stale": snap.is_stale,
                            "timestamp_utc": snap.timestamp_utc.isoformat(),
                        },
                    )
            except Exception:
                pass

        low_q = cleaned_query.lower()
        cited_events: list[str] = []
        cited_entities: dict[str, Any] = {}
        answer_lines: list[str] = []

        risk_rejections = [r for r in ctx["risk_decisions"] if not r.get("approved")]
        signal_rejects = [e for e in ctx["events"] if e.get("event_type") == "signal.rejected"]

        if any(k in low_q for k in ("risk", "reject", "tolak", "aegis", "alasan")):
            if risk_rejections:
                latest = risk_rejections[0]
                codes = ", ".join(latest.get("rejection_codes") or []) or "UNSPECIFIED"
                cited_entities["risk_decision"] = latest
                answer_lines.append(
                    f"Penolakan risiko terbaru oleh C01 AEGIS ({latest.get('proposal_id')}): {codes} "
                    f"(risk={latest.get('estimated_risk_pct')}%, mode={latest.get('account_mode')})."
                    if is_id
                    else f"Latest C01 AEGIS risk rejection ({latest.get('proposal_id')}): {codes} "
                    f"(risk={latest.get('estimated_risk_pct')}%, mode={latest.get('account_mode')})."
                )
            elif signal_rejects:
                ev = signal_rejects[0]
                cited_events.append(ev["event_id"])
                reasons = ", ".join(str(x) for x in (ev.get("payload", {}).get("reasons") or []))
                answer_lines.append(
                    f"Belum ada penolakan C01 AEGIS; sinyal terakhir ditolak oleh B09 FUSION ({reasons or ev.get('status')})."
                    if is_id
                    else f"No C01 AEGIS risk rejections recorded; latest signal was rejected by B09 FUSION ({reasons or ev.get('status')})."
                )
            else:
                answer_lines.append(
                    "Tidak ada catatan penolakan risiko di database maupun EventBus saat ini."
                    if is_id
                    else "No risk rejection records exist in the database or EventBus yet."
                )

        if any(k in low_q for k in ("entry", "trade", "posisi", "tidak ada")):
            if risk_rejections:
                latest = risk_rejections[0]
                codes = ", ".join(latest.get("rejection_codes") or []) or "RISK_REJECTED"
                cited_entities["latest_risk_rejection"] = latest
                answer_lines.append(
                    f"Tidak ada entry karena proposal terakhir ditolak AEGIS ({codes})."
                    if is_id
                    else f"No entry occurred because the latest proposal was rejected by AEGIS ({codes})."
                )
            elif signal_rejects:
                ev = signal_rejects[0]
                cited_events.append(ev["event_id"])
                action = ev.get("payload", {}).get("action", "NO_TRADE")
                score = ev.get("payload", {}).get("composite_score", 0.0)
                answer_lines.append(
                    f"Tidak ada entry karena B09 FUSION menghasilkan {action} (score={score})."
                    if is_id
                    else f"No entry occurred because B09 FUSION returned {action} (score={score})."
                )
            else:
                wf_done = [
                    e for e in ctx["events"]
                    if e.get("event_type") == "workflow.completed"
                    and e.get("payload", {}).get("workflow_id") != "structured_meeting"
                ]
                if wf_done:
                    cited_events.append(wf_done[0]["event_id"])
                    reason = wf_done[0].get("payload", {}).get("rejection_reason") or wf_done[0].get("status")
                    answer_lines.append(
                        f"Siklus terakhir selesai tanpa entry (status={reason})."
                        if is_id
                        else f"The latest cycle completed without an entry (status={reason})."
                    )
                else:
                    answer_lines.append(
                        "Belum ada siklus eksekusi atau proposal yang tercatat sehingga tidak ada entry."
                        if is_id
                        else "No execution cycles or trade proposals are recorded yet, so no entries were taken."
                    )

        if target_symbol or any(k in low_q for k in ("kondisi", "market", "harga", "spread", "regime", "condition")):
            snaps = [s for s in ctx["snapshots"] if (not target_symbol or s.get("symbol") == target_symbol)]
            if snaps:
                s = snaps[0]
                cited_entities["market_snapshot"] = s
                answer_lines.append(
                    f"Kondisi {s.get('symbol')} ({s.get('timeframe')}): mid={s.get('mid')}, "
                    f"spread={s.get('spread_points')} pts, regime={s.get('regime')}, "
                    f"volatilitas={s.get('volatility_state')}, stale={s.get('is_stale')}."
                    if is_id
                    else f"{s.get('symbol')} ({s.get('timeframe')}) snapshot: mid={s.get('mid')}, "
                    f"spread={s.get('spread_points')} pts, regime={s.get('regime')}, "
                    f"volatility={s.get('volatility_state')}, stale={s.get('is_stale')}."
                )
            else:
                label = target_symbol or "market"
                answer_lines.append(
                    f"Belum ada snapshot pasar tersimpan untuk {label}."
                    if is_id
                    else f"No market snapshot is recorded yet for {label}."
                )

        if any(k in low_q for k in ("backtest", "replay", "win rate", "sharpe", "evaluasi")):
            if ctx["backtests"]:
                b = ctx["backtests"][0]
                cited_entities["backtest"] = b
                metrics = b.get("metrics") or {}
                answer_lines.append(
                    f"Backtest terbaru {b.get('run_id')} ({b.get('strategy_id')} {b.get('symbol')} {b.get('timeframe')}): "
                    f"status={b.get('status')}, trades={metrics.get('total_trades')}, net_profit={metrics.get('net_profit_usd')}."
                )
            else:
                answer_lines.append(
                    "Belum ada riwayat backtest di database."
                    if is_id
                    else "No backtest runs are recorded in the database yet."
                )

        if not answer_lines or any(k in low_q for k in ("agent", "agen", "status", "health", "atlas")):
            agents = ctx["runtime_agents"]
            total_agents = len(agents)
            degraded = [a["agent_id"] for a in agents if a.get("state") in {"DEGRADED", "ERROR"}]
            cited_entities["agent_summary"] = {"total": total_agents, "degraded": degraded}
            answer_lines.append(
                f"Status runtime: {total_agents} agen terpantau, {len(degraded)} degraded/error"
                f"{' (' + ', '.join(degraded[:5]) + ')' if degraded else ''}; "
                f"{len(ctx['events'])} event terbaru tersedia."
                if is_id
                else f"Runtime status: {total_agents} agents tracked, {len(degraded)} degraded/error"
                f"{' (' + ', '.join(degraded[:5]) + ')' if degraded else ''}; "
                f"{len(ctx['events'])} recent events available."
            )

        for ev in ctx["events"][:5]:
            if ev["event_id"] not in cited_events:
                cited_events.append(ev["event_id"])

        deterministic_answer = " ".join(answer_lines)
        used_llm = False
        model_id = None
        final_answer = deterministic_answer

        # Optional LLM polish strictly grounded on the deterministic facts above.
        if self.llm_gateway is not None and query_obj.include_system_context:
            llm_res = invoke_optional_llm(
                self.llm_gateway,
                prompt=(
                    f"Operator question: {cleaned_query}\n"
                    f"Verified runtime facts (do NOT invent anything beyond these facts): {deterministic_answer}"
                ),
                system_prompt="You are M00 ATLAS read-only assistant. Never fabricate data or execute trades.",
                role="orchestrator",
                agent_id="M00_ATLAS",
                max_tokens=200,
            )
            if llm_res["used_llm"]:
                used_llm = True
                model_id = llm_res["model_id"]
                final_answer = llm_res["output_text"]

        return ChatResponse(
            response_id=str(uuid4()),
            session_id=session_id,
            agent_id=query_obj.target_agent_id or "M00_ATLAS",
            answer=final_answer,
            cited_events=cited_events[:10],
            cited_entities=cited_entities,
            used_llm=used_llm,
            model_id=model_id,
            latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
            timestamp_utc=utc_now(),
        )
