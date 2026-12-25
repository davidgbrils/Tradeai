"""WebSocket telemetry streaming matching frontend ws.ts and channel aliases."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from nexus.api.deps import NexusRuntime
from nexus.schemas.common import utc_now
from nexus.security.auth import verify_token_value

CHANNEL_EVENT_FILTERS: dict[str, set[str] | None] = {
    "all": None,
    "events": None,  # Matches frontend/src/lib/ws.ts default: /api/v1/ws/events
    "office": None,
    "market": {"market.snapshot.created"},
    "agents": {
        "agent.registered",
        "agent.task.queued",
        "agent.task.assigned",
        "agent.task.started",
        "agent.task.progress",
        "agent.task.completed",
        "agent.task.failed",
        "agent.message.sent",
        "agent.state.changed",
        "agent.heartbeat",
    },
    "workflows": {"workflow.started", "workflow.completed"},
    "trading": {
        "signal.created",
        "signal.rejected",
        "risk.approved",
        "risk.rejected",
        "order.submitted",
        "order.filled",
        "order.rejected",
        "position.opened",
        "position.updated",
        "position.closed",
        "protection.verified",
        "protection.failed",
    },
    "health": {"system.degraded", "system.recovered", "agent.heartbeat"},
    "backtest": {
        "backtest.started",
        "backtest.completed",
        "model.training.started",
        "model.training.completed",
    },
}


class WebSocketManager:
    """Tracks active WebSocket clients and manages clean shutdown/heartbeat."""

    def __init__(self, *, heartbeat_seconds: float = 25.0) -> None:
        self._connections: set[WebSocket] = set()
        self._heartbeat_seconds = max(5.0, float(heartbeat_seconds))
        self._closing = False
        self._lock = asyncio.Lock()

    @property
    def active_count(self) -> int:
        return len(self._connections)

    async def register(self, ws: WebSocket) -> None:
        async with self._lock:
            self._connections.add(ws)

    async def unregister(self, ws: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(ws)

    async def shutdown(self) -> None:
        self._closing = True
        async with self._lock:
            sockets = list(self._connections)
            self._connections.clear()
        for ws in sockets:
            try:
                await ws.close(code=1001, reason="server_shutdown")
            except Exception:
                pass


router = APIRouter(tags=["websocket"])


async def _send_initial_snapshot(websocket: WebSocket, channel: str, runtime: NexusRuntime) -> None:
    if channel in ("office", "events", "all"):
        runtime.office_events.drain_subscriber()
        snapshot = runtime.office_events.get_snapshot()
        await websocket.send_json({"type": "snapshot", "data": snapshot.model_dump(mode="json")})
    elif channel == "health":
        await websocket.send_json({"type": "snapshot", "data": runtime.build_health_payload()})


async def _stream_channel(websocket: WebSocket, channel: str) -> None:
    normalized = channel.strip().lower()
    if normalized not in CHANNEL_EVENT_FILTERS:
        await websocket.close(code=1008, reason=f"Unknown WebSocket channel: {normalized}")
        return

    runtime: NexusRuntime | None = getattr(websocket.app.state, "runtime", None)
    if runtime is None:
        await websocket.close(code=1011, reason="Runtime unavailable")
        return

    # If client supplies a token query param, verify strictly; anonymous localhost read-only stream stays allowed.
    token_param = websocket.query_params.get("token")
    if token_param and not verify_token_value(token_param):
        await websocket.close(code=4401, reason="Invalid authentication token")
        return

    await websocket.accept()
    ws_manager: WebSocketManager | None = runtime.ws_manager
    if ws_manager is not None:
        await ws_manager.register(websocket)

    sub_id = f"ws_{normalized}_{uuid4().hex[:8]}"
    subscriber = runtime.event_bus.subscribe(
        sub_id,
        event_types=CHANNEL_EVENT_FILTERS[normalized],
        maxsize=256,
    )

    try:
        await _send_initial_snapshot(websocket, normalized, runtime)

        async def _reader() -> None:
            while True:
                raw = await websocket.receive_text()
                text = raw.strip()
                if text.lower() == "ping":
                    await websocket.send_json(
                        {"type": "pong", "timestamp_utc": utc_now().isoformat()}
                    )
                    continue
                try:
                    msg: Any = json.loads(text)
                except json.JSONDecodeError:
                    await websocket.send_json({"type": "ack", "status": "ignored"})
                    continue
                if isinstance(msg, dict) and msg.get("type") == "ping":
                    await websocket.send_json(
                        {"type": "pong", "timestamp_utc": utc_now().isoformat()}
                    )
                elif isinstance(msg, dict) and msg.get("type") == "pong":
                    continue
                elif isinstance(msg, dict) and msg.get("type") == "snapshot":
                    await _send_initial_snapshot(websocket, normalized, runtime)
                else:
                    await websocket.send_json({"type": "ack", "status": "ok"})

        async def _writer() -> None:
            heartbeat_s = ws_manager._heartbeat_seconds if ws_manager else 25.0
            while True:
                try:
                    event = await asyncio.wait_for(subscriber.queue.get(), timeout=heartbeat_s)
                    await websocket.send_json(event.model_dump(mode="json"))
                except asyncio.TimeoutError:
                    await websocket.send_json(
                        {"type": "ping", "timestamp_utc": utc_now().isoformat()}
                    )

        reader_task = asyncio.create_task(_reader())
        writer_task = asyncio.create_task(_writer())
        done, pending = await asyncio.wait(
            {reader_task, writer_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                raise exc
    except WebSocketDisconnect:
        pass
    except Exception:
        try:
            await websocket.close(code=1011, reason="stream_error")
        except Exception:
            pass
    finally:
        runtime.event_bus.unsubscribe(sub_id)
        if ws_manager is not None:
            await ws_manager.unregister(websocket)


@router.websocket("/ws/{channel}")
async def websocket_root_channel(websocket: WebSocket, channel: str) -> None:
    await _stream_channel(websocket, channel)


@router.websocket("/api/v1/ws/{channel}")
async def websocket_api_v1_channel(websocket: WebSocket, channel: str) -> None:
    await _stream_channel(websocket, channel)
