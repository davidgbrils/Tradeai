"""Virtual Office Event Engine normalizing EventBus telemetry into OfficeSnapshot & read-only replay."""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pydantic import ConfigDict

from nexus.agents.roster import get_roster
from nexus.core.event_bus import EventBus
from nexus.schemas.common import AgentState, utc_now
from nexus.schemas.events import EventEnvelope, EventType
from nexus.schemas.office import OfficeAgentStatus, OfficeReplayEvent, OfficeSnapshot


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class ReadOnlyOfficeReplayEvent(OfficeReplayEvent):
    """Immutable read-only historical replay record strictly decoupled from execution."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True, extra="forbid", frozen=True)
    read_only: bool = True


class OfficeEventEngine:
    """Subscribes to EventBus and maintains live Virtual Office state for all 31 agents.

    Strictly read-only telemetry projection — never triggers trading or execution actions.
    """

    def __init__(
        self,
        event_bus: EventBus | None = None,
        *,
        layout_id: str = "nexus_hq_v1",
        max_replay_events: int = 2000,
        dedup_cache_size: int = 5000,
        stale_after_seconds: float = 120.0,
        offline_after_seconds: float = 600.0,
    ) -> None:
        self.event_bus = event_bus
        self.layout_id = layout_id
        self.stale_after_seconds = float(stale_after_seconds)
        self.offline_after_seconds = float(offline_after_seconds)
        self._dedup_cache_size = max(100, int(dedup_cache_size))

        self._last_sequence: int = 0
        self._seen_event_ids: OrderedDict[str, None] = OrderedDict()
        self._seen_sequences: OrderedDict[int, None] = OrderedDict()
        self._replay_log: deque[ReadOnlyOfficeReplayEvent] = deque(maxlen=max(100, int(max_replay_events)))
        self._active_meetings: dict[str, dict[str, Any]] = {}

        # Pre-seed all 31 permanent roster agents at their home rooms & desks.
        now = utc_now()
        self._home_positions: dict[str, tuple[str, float, float]] = {}
        self._agent_states: dict[str, OfficeAgentStatus] = {}
        self._heartbeats: dict[str, datetime] = {}

        for entry in get_roster():
            self._home_positions[entry.agent_id] = (entry.default_room, entry.seat_x, entry.seat_y)
            self._heartbeats[entry.agent_id] = now
            self._agent_states[entry.agent_id] = OfficeAgentStatus(
                agent_id=entry.agent_id,
                state=AgentState.IDLE,
                room_id=entry.default_room,
                x=entry.seat_x,
                y=entry.seat_y,
                status_text="Standby",
                last_event_seq=0,
                updated_at=now,
            )

        self._subscriber_id = f"office_events_{uuid4().hex[:8]}"
        self._subscriber = None
        if self.event_bus is not None:
            self._subscriber = self.event_bus.subscribe(self._subscriber_id)
            self.sync_from_bus()

    def detach(self) -> None:
        """Unsubscribe from EventBus cleanly."""
        if self.event_bus is not None and self._subscriber is not None:
            self.event_bus.unsubscribe(self._subscriber_id)
            self._subscriber = None

    def _is_duplicate(self, event: EventEnvelope) -> bool:
        if event.event_id in self._seen_event_ids:
            self._seen_event_ids.move_to_end(event.event_id)
            return True
        if event.sequence_number > 0 and event.sequence_number in self._seen_sequences:
            self._seen_sequences.move_to_end(event.sequence_number)
            return True
        self._seen_event_ids[event.event_id] = None
        while len(self._seen_event_ids) > self._dedup_cache_size:
            self._seen_event_ids.popitem(last=False)
        if event.sequence_number > 0:
            self._seen_sequences[event.sequence_number] = None
            while len(self._seen_sequences) > self._dedup_cache_size:
                self._seen_sequences.popitem(last=False)
        return False

    def _canonical_agent_id(self, raw_id: str | None) -> str | None:
        if not raw_id:
            return None
        if raw_id in self._agent_states:
            return raw_id
        up = raw_id.strip().upper()
        for aid in self._agent_states:
            if aid.upper() == up or aid.split("_", 1)[0] == up or aid.split("_", 1)[1] == up:
                return aid
        return None

    def ingest_event(self, event: EventEnvelope) -> bool:
        """Normalize one ``EventEnvelope`` into live office state & bounded read-only replay log."""
        if self._is_duplicate(event):
            return False

        ev_type = event.event_type.value if hasattr(event.event_type, "value") else str(event.event_type)
        payload = dict(event.payload or {})
        ts = _ensure_utc(event.timestamp_utc)
        seq = int(event.sequence_number)
        if seq > self._last_sequence:
            self._last_sequence = seq

        aid = self._canonical_agent_id(event.agent_id)
        room_id: str | None = payload.get("room_id")
        target_room_id: str | None = None
        state_val: AgentState | None = None
        message = str(payload.get("status_text") or payload.get("reason") or payload.get("summary") or ev_type)

        # Track structured meetings in the War Room.
        if payload.get("workflow_id") == "structured_meeting":
            mtg_id = str(payload.get("meeting_id") or event.workflow_run_id or event.event_id)
            if ev_type == EventType.WORKFLOW_STARTED.value:
                self._active_meetings[mtg_id] = {
                    "meeting_id": mtg_id,
                    "topic": str(payload.get("topic") or "Coordination Meeting"),
                    "participants": list(payload.get("participants") or []),
                    "room_id": "meeting_room",
                    "started_at": ts.isoformat(),
                    "last_sequence": seq,
                }
            elif ev_type == EventType.WORKFLOW_COMPLETED.value:
                self._active_meetings.pop(mtg_id, None)

        if aid is not None:
            current = self._agent_states[aid]
            home_room, home_x, home_y = self._home_positions[aid]
            self._heartbeats[aid] = ts

            raw_state = payload.get("state_after") or payload.get("state")
            if isinstance(raw_state, str) and raw_state in AgentState._value2member_map_:
                state_val = AgentState(raw_state)
            elif ev_type == EventType.AGENT_TASK_STARTED.value:
                state_val = AgentState.WORKING
            elif ev_type == EventType.AGENT_TASK_COMPLETED.value:
                state_val = AgentState.COMPLETED
            elif ev_type == EventType.AGENT_TASK_FAILED.value:
                state_val = AgentState.ERROR
            elif ev_type == EventType.RISK_APPROVED.value or ev_type == EventType.RISK_REJECTED.value:
                state_val = AgentState.RISK_REVIEW
            elif ev_type == EventType.AGENT_MESSAGE_SENT.value:
                state_val = AgentState.COMMUNICATING
            else:
                state_val = current.state

            dest_room = str(room_id) if room_id else home_room
            target_room_id = dest_room if dest_room != current.room_id else None
            new_x, new_y = (home_x, home_y) if dest_room == home_room else (1580.0, 855.0)
            speech = payload.get("speech_bubble")
            if speech is None and ev_type == EventType.AGENT_MESSAGE_SENT.value:
                speech = str(payload.get("content") or "")[:120]

            self._agent_states[aid] = OfficeAgentStatus(
                agent_id=aid,
                state=state_val,
                room_id=dest_room,
                x=new_x,
                y=new_y,
                target_room_id=target_room_id,
                target_x=new_x if target_room_id else None,
                target_y=new_y if target_room_id else None,
                current_task_id=event.task_id if ev_type != EventType.AGENT_TASK_COMPLETED.value else None,
                status_text=message[:160],
                speech_bubble=speech,
                last_event_seq=max(current.last_event_seq, seq),
                updated_at=ts,
            )
            room_id = dest_room

        replay_entry = ReadOnlyOfficeReplayEvent(
            replay_id=f"rep-{uuid4().hex[:12]}",
            sequence_number=seq,
            event_id=event.event_id,
            event_type=ev_type,
            agent_id=aid,
            room_id=room_id,
            target_room_id=target_room_id,
            state=state_val,
            message=message[:240],
            payload={**payload, "read_only": True},
            timestamp_utc=ts,
            read_only=True,
        )
        self._replay_log.append(replay_entry)
        return True

    def drain_subscriber(self) -> int:
        """Drain queued EventBus events synchronously into office state."""
        if self._subscriber is None:
            return 0
        count = 0
        while True:
            try:
                ev = self._subscriber.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if self.ingest_event(ev):
                count += 1
        return count

    def sync_from_bus(self) -> int:
        """Catch up from the EventBus ring buffer since ``last_sequence``."""
        if self.event_bus is None:
            return 0
        count = self.drain_subscriber()
        for ev in self.event_bus.replay_since(self._last_sequence, limit=2000):
            if self.ingest_event(ev):
                count += 1
        return count

    def get_snapshot(self, *, now_utc: datetime | None = None) -> OfficeSnapshot:
        """Return normalized ``OfficeSnapshot`` with all 31 agents and stale/offline detection."""
        self.sync_from_bus()
        now = _ensure_utc(now_utc) if now_utc is not None else utc_now()
        agents_out: list[OfficeAgentStatus] = []

        for aid, status in self._agent_states.items():
            last_hb = self._heartbeats.get(aid, status.updated_at)
            age_s = max(0.0, (now - _ensure_utc(last_hb)).total_seconds())
            effective_state = status.state
            status_text = status.status_text
            if age_s >= self.offline_after_seconds and effective_state not in {AgentState.OFFLINE}:
                effective_state = AgentState.OFFLINE
                status_text = f"Offline (heartbeat age {int(age_s)}s)"
            elif age_s >= self.stale_after_seconds and effective_state not in {AgentState.OFFLINE, AgentState.ERROR}:
                effective_state = AgentState.DEGRADED
                status_text = f"Stale heartbeat ({int(age_s)}s)"

            agents_out.append(
                status.model_copy(
                    update={
                        "state": effective_state,
                        "status_text": status_text,
                    }
                )
            )

        return OfficeSnapshot(
            layout_id=self.layout_id,
            last_sequence=self._last_sequence,
            connection_state="CONNECTED" if self.event_bus is not None else "DISCONNECTED",
            agents=agents_out,
            active_meetings=list(self._active_meetings.values()),
            generated_at=now,
        )

    def get_agent_heartbeat_ages(self, *, now_utc: datetime | None = None) -> dict[str, float]:
        """Return heartbeat age in seconds for every tracked agent."""
        now = _ensure_utc(now_utc) if now_utc is not None else utc_now()
        return {
            aid: round(max(0.0, (now - _ensure_utc(hb)).total_seconds()), 3)
            for aid, hb in self._heartbeats.items()
        }

    def get_replay_events(
        self,
        since_seq: int = 0,
        limit: int = 200,
    ) -> list[ReadOnlyOfficeReplayEvent]:
        """Return immutable read-only historical playback records (decoupled from execution)."""
        self.sync_from_bus()
        capped = max(1, min(int(limit), 2000))
        out: list[ReadOnlyOfficeReplayEvent] = []
        for entry in self._replay_log:
            if entry.sequence_number <= since_seq:
                continue
            out.append(entry)
            if len(out) >= capped:
                break
        return out
