"""Structured trading journal engine (Agent E03 SCRIBE).

Records entry/exit rationale, evidence summary, deterministic risk decisions,
execution latency, slippage, spread/commission/swap costs, realized PnL,
actual R-multiple, and trade outcome with optional SQLite persistence.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.db.models import TradingJournalModel
from nexus.db.session import SessionLocal
from nexus.schemas.common import AccountMode, OrderSide, utc_now
from nexus.schemas.trading import JournalEntry, TradeProposal
from nexus.security.secrets import redact_dict

JournalOutcome = Literal["WIN", "LOSS", "BREAKEVEN", "REJECTED", "NO_TRADE", "OPEN"]


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _serialize_risk_decision(risk_decision: Any) -> dict[str, Any] | None:
    if risk_decision is None:
        return None
    if hasattr(risk_decision, "model_dump"):
        raw = risk_decision.model_dump(mode="json")
    elif isinstance(risk_decision, dict):
        raw = dict(risk_decision)
    else:
        raw = {
            "decision_id": getattr(risk_decision, "decision_id", None),
            "proposal_id": getattr(risk_decision, "proposal_id", None),
            "approved": getattr(risk_decision, "approved", None),
            "approved_volume": getattr(risk_decision, "approved_volume", None),
            "estimated_risk_usd": getattr(risk_decision, "estimated_risk_usd", None),
            "estimated_risk_pct": getattr(risk_decision, "estimated_risk_pct", None),
            "net_rr": getattr(risk_decision, "net_rr", None),
            "rejection_codes": list(getattr(risk_decision, "rejection_codes", []) or []),
        }
    return redact_dict(raw)


def _summarize_evidence(proposal: TradeProposal | None, fallback: str = "") -> str:
    if fallback:
        return fallback
    if proposal is None or not proposal.evidence:
        return ""
    parts = [
        f"[{ev.source_agent}:{ev.signal_type} conf={ev.confidence:.2f}] {ev.summary}"
        for ev in proposal.evidence
    ]
    return " | ".join(parts)


def _model_to_entry(row: TradingJournalModel) -> JournalEntry:
    return JournalEntry(
        entry_id=row.entry_id,
        position_id=row.position_id,
        proposal_id=row.proposal_id,
        strategy_id=row.strategy_id,
        symbol=row.symbol,
        account_mode=AccountMode(row.account_mode),
        side=OrderSide(row.side) if row.side else None,
        outcome=row.outcome,  # type: ignore[arg-type]
        pnl_usd=float(row.pnl_usd),
        r_multiple=float(row.r_multiple) if row.r_multiple is not None else None,
        summary=row.summary,
        lessons_learned=row.lessons_learned or "",
        tags=list(row.tags_json or []),
        metadata=dict(row.metadata_json or {}),
        created_at=_ensure_utc(row.created_at),
    )


class TradingJournalEngine:
    """Creates, persists, queries, and exports structured NEXUS trading journal entries."""

    def __init__(
        self,
        *,
        persist: bool = False,
        session_factory: Callable[[], Session] | None = None,
    ) -> None:
        self._persist = bool(persist)
        self._session_factory = session_factory or SessionLocal
        self._entries: dict[str, JournalEntry] = {}
        self._order: list[str] = []

    @property
    def persistence_enabled(self) -> bool:
        return self._persist

    def create_entry(
        self,
        *,
        symbol: str,
        account_mode: AccountMode,
        outcome: JournalOutcome,
        summary: str,
        position_id: str | None = None,
        proposal_id: str | None = None,
        strategy_id: str | None = None,
        side: OrderSide | None = None,
        pnl_usd: float = 0.0,
        r_multiple: float | None = None,
        entry_rationale: str = "",
        exit_rationale: str = "",
        evidence_summary: str = "",
        risk_decision: Any = None,
        execution_latency_ms: float | None = None,
        slippage_points: float | None = None,
        spread_cost_usd: float = 0.0,
        commission_usd: float = 0.0,
        swap_usd: float = 0.0,
        gross_pnl_usd: float | None = None,
        realized_pnl_usd: float | None = None,
        planned_rr: float | None = None,
        entry_price: float | None = None,
        exit_price: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        volume: float | None = None,
        broker_ticket: str | None = None,
        lessons_learned: str = "",
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        entry_id: str | None = None,
        created_at: datetime | None = None,
    ) -> JournalEntry:
        """Create a canonical JournalEntry with structured trade audit fields."""
        eid = entry_id or f"JRN-{uuid4().hex[:12].upper()}"
        ts = _ensure_utc(created_at or utc_now())
        final_realized = float(realized_pnl_usd if realized_pnl_usd is not None else pnl_usd)

        structured_meta: dict[str, Any] = {
            "entry_rationale": entry_rationale,
            "exit_rationale": exit_rationale,
            "evidence_summary": evidence_summary,
            "risk_decision": _serialize_risk_decision(risk_decision),
            "execution_latency_ms": (
                round(float(execution_latency_ms), 3) if execution_latency_ms is not None else None
            ),
            "slippage_points": round(float(slippage_points), 3) if slippage_points is not None else None,
            "costs": {
                "spread_cost_usd": round(float(spread_cost_usd), 6),
                "commission_usd": round(float(commission_usd), 6),
                "swap_usd": round(float(swap_usd), 6),
                # Explicit transaction drag (swap < 0 adds to cost, swap > 0 offsets as credit).
                "net_drag_usd": round(float(spread_cost_usd) + float(commission_usd) - float(swap_usd), 6),
            },
            "gross_pnl_usd": round(float(gross_pnl_usd), 6) if gross_pnl_usd is not None else None,
            "realized_pnl_usd": round(final_realized, 6),
            "actual_r_multiple": round(float(r_multiple), 4) if r_multiple is not None else None,
            "planned_rr": round(float(planned_rr), 4) if planned_rr is not None else None,
            "entry_price": entry_price,
            "exit_price": exit_price,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "volume": volume,
            "broker_ticket": broker_ticket,
        }
        if metadata:
            safe_extra = redact_dict(metadata)
            structured_meta["extra"] = safe_extra

        entry = JournalEntry(
            entry_id=eid,
            position_id=position_id,
            proposal_id=proposal_id,
            strategy_id=strategy_id,
            symbol=symbol.upper(),
            account_mode=account_mode,
            side=side,
            outcome=outcome,
            pnl_usd=round(final_realized, 6),
            r_multiple=round(float(r_multiple), 4) if r_multiple is not None else None,
            summary=summary,
            lessons_learned=lessons_learned,
            tags=list(tags or []),
            metadata=structured_meta,
            created_at=ts,
        )

        self._entries[entry.entry_id] = entry
        if entry.entry_id not in self._order:
            self._order.append(entry.entry_id)

        if self._persist:
            self._save_to_db(entry)

        return entry

    def record_trade_entry(
        self,
        *,
        proposal: TradeProposal,
        risk_decision: Any,
        broker_ticket: str | None = None,
        position_id: str | None = None,
        filled_price: float | None = None,
        filled_volume: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        execution_latency_ms: float | None = None,
        slippage_points: float | None = None,
        spread_cost_usd: float = 0.0,
        commission_usd: float = 0.0,
        entry_rationale: str = "",
        evidence_summary: str = "",
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> JournalEntry:
        """Record an opened position with full proposal, risk decision, and execution details."""
        rationale = entry_rationale or proposal.invalidation_condition
        ev_sum = _summarize_evidence(proposal, evidence_summary)
        summary = (
            f"OPEN {proposal.side.value} {proposal.symbol} vol={filled_volume or 0.0} "
            f"@ {filled_price or proposal.proposed_entry} (ticket={broker_ticket or 'N/A'})"
        )
        return self.create_entry(
            symbol=proposal.symbol,
            account_mode=proposal.execution_mode,
            outcome="OPEN",
            summary=summary,
            position_id=position_id or broker_ticket,
            proposal_id=proposal.proposal_id,
            strategy_id=proposal.strategy_id,
            side=proposal.side,
            pnl_usd=0.0,
            entry_rationale=rationale,
            evidence_summary=ev_sum,
            risk_decision=risk_decision,
            execution_latency_ms=execution_latency_ms,
            slippage_points=slippage_points,
            spread_cost_usd=spread_cost_usd,
            commission_usd=commission_usd,
            planned_rr=proposal.planned_rr,
            entry_price=filled_price or proposal.proposed_entry,
            stop_loss=stop_loss if stop_loss is not None else proposal.stop_loss,
            take_profit=take_profit if take_profit is not None else proposal.take_profit,
            volume=filled_volume,
            broker_ticket=broker_ticket,
            tags=list(tags or []) + ["ENTRY"],
            metadata=metadata,
        )

    def record_trade_exit(
        self,
        *,
        symbol: str,
        account_mode: AccountMode,
        side: OrderSide,
        realized_pnl_usd: float,
        position_id: str | None = None,
        proposal_id: str | None = None,
        strategy_id: str | None = None,
        broker_ticket: str | None = None,
        entry_price: float | None = None,
        exit_price: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        volume: float | None = None,
        initial_risk_usd: float | None = None,
        r_multiple: float | None = None,
        gross_pnl_usd: float | None = None,
        spread_cost_usd: float = 0.0,
        commission_usd: float = 0.0,
        swap_usd: float = 0.0,
        slippage_points: float | None = None,
        execution_latency_ms: float | None = None,
        entry_rationale: str = "",
        exit_rationale: str = "",
        evidence_summary: str = "",
        risk_decision: Any = None,
        lessons_learned: str = "",
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> JournalEntry:
        """Record a closed trade outcome, automatically inferring WIN/LOSS/BREAKEVEN and R-multiple."""
        if realized_pnl_usd > 1e-6:
            outcome: JournalOutcome = "WIN"
        elif realized_pnl_usd < -1e-6:
            outcome = "LOSS"
        else:
            outcome = "BREAKEVEN"

        computed_r = r_multiple
        if computed_r is None and initial_risk_usd is not None and abs(initial_risk_usd) > 1e-9:
            computed_r = realized_pnl_usd / abs(initial_risk_usd)

        r_str = f", R={computed_r:.2f}" if computed_r is not None else ""
        summary = (
            f"CLOSED {outcome} {side.value} {symbol} pnl=${realized_pnl_usd:.4f}{r_str} "
            f"({exit_rationale or 'exit'})"
        )
        return self.create_entry(
            symbol=symbol,
            account_mode=account_mode,
            outcome=outcome,
            summary=summary,
            position_id=position_id or broker_ticket,
            proposal_id=proposal_id,
            strategy_id=strategy_id,
            side=side,
            pnl_usd=realized_pnl_usd,
            realized_pnl_usd=realized_pnl_usd,
            gross_pnl_usd=gross_pnl_usd,
            r_multiple=computed_r,
            entry_rationale=entry_rationale,
            exit_rationale=exit_rationale,
            evidence_summary=evidence_summary,
            risk_decision=risk_decision,
            execution_latency_ms=execution_latency_ms,
            slippage_points=slippage_points,
            spread_cost_usd=spread_cost_usd,
            commission_usd=commission_usd,
            swap_usd=swap_usd,
            entry_price=entry_price,
            exit_price=exit_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            volume=volume,
            broker_ticket=broker_ticket,
            lessons_learned=lessons_learned,
            tags=list(tags or []) + ["EXIT", outcome],
            metadata=metadata,
        )

    def record_rejection(
        self,
        *,
        proposal: TradeProposal,
        reason: str,
        outcome: Literal["REJECTED", "NO_TRADE"] = "REJECTED",
        risk_decision: Any = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> JournalEntry:
        """Record a rejected proposal or NO_TRADE decision with structured audit evidence."""
        return self.create_entry(
            symbol=proposal.symbol,
            account_mode=proposal.execution_mode,
            outcome=outcome,
            summary=f"{outcome} {proposal.side.value} {proposal.symbol}: {reason}",
            proposal_id=proposal.proposal_id,
            strategy_id=proposal.strategy_id,
            side=proposal.side,
            pnl_usd=0.0,
            entry_rationale=proposal.invalidation_condition,
            evidence_summary=_summarize_evidence(proposal),
            risk_decision=risk_decision,
            planned_rr=proposal.planned_rr,
            entry_price=proposal.proposed_entry,
            stop_loss=proposal.stop_loss,
            take_profit=proposal.take_profit,
            tags=list(tags or []) + [outcome],
            metadata=metadata,
        )

    def _save_to_db(self, entry: JournalEntry) -> None:
        db = self._session_factory()
        try:
            existing = db.get(TradingJournalModel, entry.entry_id)
            if existing is None:
                row = TradingJournalModel(
                    entry_id=entry.entry_id,
                    position_id=entry.position_id,
                    proposal_id=entry.proposal_id,
                    strategy_id=entry.strategy_id,
                    symbol=entry.symbol,
                    account_mode=entry.account_mode.value,
                    side=entry.side.value if entry.side else None,
                    outcome=entry.outcome,
                    pnl_usd=entry.pnl_usd,
                    r_multiple=entry.r_multiple,
                    summary=entry.summary,
                    lessons_learned=entry.lessons_learned,
                    tags_json=entry.tags,
                    metadata_json=entry.metadata,
                    created_at=entry.created_at,
                )
                db.add(row)
            else:
                existing.outcome = entry.outcome
                existing.pnl_usd = entry.pnl_usd
                existing.r_multiple = entry.r_multiple
                existing.summary = entry.summary
                existing.lessons_learned = entry.lessons_learned
                existing.tags_json = entry.tags
                existing.metadata_json = entry.metadata
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def get_entry(self, entry_id: str) -> JournalEntry | None:
        if entry_id in self._entries:
            return self._entries[entry_id]
        if self._persist:
            db = self._session_factory()
            try:
                row = db.get(TradingJournalModel, entry_id)
                if row is not None:
                    entry = _model_to_entry(row)
                    self._entries[entry.entry_id] = entry
                    return entry
            finally:
                db.close()
        return None

    def list_entries(
        self,
        *,
        symbol: str | None = None,
        strategy_id: str | None = None,
        account_mode: AccountMode | None = None,
        outcome: JournalOutcome | None = None,
        position_id: str | None = None,
        proposal_id: str | None = None,
        limit: int = 200,
    ) -> list[JournalEntry]:
        if self._persist:
            db = self._session_factory()
            try:
                stmt = select(TradingJournalModel).order_by(TradingJournalModel.created_at.desc())
                if symbol:
                    stmt = stmt.where(TradingJournalModel.symbol == symbol.upper())
                if strategy_id:
                    stmt = stmt.where(TradingJournalModel.strategy_id == strategy_id)
                if account_mode:
                    stmt = stmt.where(TradingJournalModel.account_mode == account_mode.value)
                if outcome:
                    stmt = stmt.where(TradingJournalModel.outcome == outcome)
                if position_id:
                    stmt = stmt.where(TradingJournalModel.position_id == position_id)
                if proposal_id:
                    stmt = stmt.where(TradingJournalModel.proposal_id == proposal_id)
                if limit > 0:
                    stmt = stmt.limit(limit)
                rows = db.execute(stmt).scalars().all()
                return [_model_to_entry(r) for r in rows]
            finally:
                db.close()

        items = [self._entries[eid] for eid in reversed(self._order) if eid in self._entries]
        filtered: list[JournalEntry] = []
        sym_up = symbol.upper() if symbol else None
        for entry in items:
            if sym_up and entry.symbol != sym_up:
                continue
            if strategy_id and entry.strategy_id != strategy_id:
                continue
            if account_mode and entry.account_mode != account_mode:
                continue
            if outcome and entry.outcome != outcome:
                continue
            if position_id and entry.position_id != position_id:
                continue
            if proposal_id and entry.proposal_id != proposal_id:
                continue
            filtered.append(entry)
            if limit > 0 and len(filtered) >= limit:
                break
        return filtered

    def export_json(self, path: str | Path | None = None, **filters: Any) -> str:
        """Export matching journal entries as formatted JSON text (optionally to file)."""
        entries = self.list_entries(**filters)
        payload = json.dumps([e.model_dump(mode="json") for e in entries], indent=2)
        if path is not None:
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(payload, encoding="utf-8")
        return payload

    def export_csv(self, path: str | Path | None = None, **filters: Any) -> str:
        """Export matching journal entries as CSV text (optionally to file)."""
        entries = self.list_entries(**filters)
        buf = io.StringIO()
        fieldnames = [
            "entry_id",
            "created_at",
            "account_mode",
            "symbol",
            "side",
            "outcome",
            "pnl_usd",
            "r_multiple",
            "strategy_id",
            "proposal_id",
            "position_id",
            "broker_ticket",
            "volume",
            "entry_price",
            "exit_price",
            "stop_loss",
            "take_profit",
            "execution_latency_ms",
            "slippage_points",
            "spread_cost_usd",
            "commission_usd",
            "swap_usd",
            "entry_rationale",
            "exit_rationale",
            "evidence_summary",
            "summary",
            "lessons_learned",
            "tags",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for entry in entries:
            meta = entry.metadata or {}
            costs = meta.get("costs", {}) if isinstance(meta.get("costs"), dict) else {}
            writer.writerow(
                {
                    "entry_id": entry.entry_id,
                    "created_at": entry.created_at.isoformat(),
                    "account_mode": entry.account_mode.value,
                    "symbol": entry.symbol,
                    "side": entry.side.value if entry.side else "",
                    "outcome": entry.outcome,
                    "pnl_usd": entry.pnl_usd,
                    "r_multiple": entry.r_multiple if entry.r_multiple is not None else "",
                    "strategy_id": entry.strategy_id or "",
                    "proposal_id": entry.proposal_id or "",
                    "position_id": entry.position_id or "",
                    "broker_ticket": meta.get("broker_ticket") or "",
                    "volume": meta.get("volume") if meta.get("volume") is not None else "",
                    "entry_price": meta.get("entry_price") if meta.get("entry_price") is not None else "",
                    "exit_price": meta.get("exit_price") if meta.get("exit_price") is not None else "",
                    "stop_loss": meta.get("stop_loss") if meta.get("stop_loss") is not None else "",
                    "take_profit": meta.get("take_profit") if meta.get("take_profit") is not None else "",
                    "execution_latency_ms": (
                        meta.get("execution_latency_ms")
                        if meta.get("execution_latency_ms") is not None
                        else ""
                    ),
                    "slippage_points": (
                        meta.get("slippage_points") if meta.get("slippage_points") is not None else ""
                    ),
                    "spread_cost_usd": costs.get("spread_cost_usd", 0.0),
                    "commission_usd": costs.get("commission_usd", 0.0),
                    "swap_usd": costs.get("swap_usd", 0.0),
                    "entry_rationale": meta.get("entry_rationale", ""),
                    "exit_rationale": meta.get("exit_rationale", ""),
                    "evidence_summary": meta.get("evidence_summary", ""),
                    "summary": entry.summary,
                    "lessons_learned": entry.lessons_learned,
                    "tags": ",".join(entry.tags),
                }
            )
        text = buf.getvalue()
        if path is not None:
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return text
