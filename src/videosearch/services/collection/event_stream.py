from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timezone
from typing import Any


class JobEventBroker:
    """Thread-safe + asyncio SSE broadcaster backed by persistent DB event logs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = {}

    def publish(self, job_id: str, event_type: str, stage: str, message: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "job_id": job_id,
            "event": event_type,
            "stage": stage,
            "message": message,
            "ts": datetime.now(timezone.utc).isoformat(),
            **(extra or {}),
        }
        with self._lock:
            subs = list(self._subscribers.get(job_id, []))
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, payload)
            except RuntimeError:
                continue
        return payload

    def subscribe(self, job_id: str) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        with self._lock:
            self._subscribers.setdefault(job_id, []).append((loop, q))
        return loop, q

    def unsubscribe(self, job_id: str, sub: tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]) -> None:
        with self._lock:
            items = self._subscribers.get(job_id, [])
            if sub in items:
                items.remove(sub)
            if not items and job_id in self._subscribers:
                del self._subscribers[job_id]


job_event_broker = JobEventBroker()


def format_sse_frame(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
