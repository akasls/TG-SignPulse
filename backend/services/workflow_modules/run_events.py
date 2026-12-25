"""Lightweight thread-safe event notifier for workflow run WebSocket streams."""

from __future__ import annotations

import asyncio
from threading import Lock
from typing import Dict, Set, Tuple

_Waiter = Tuple[asyncio.AbstractEventLoop, asyncio.Event]


class WorkflowRunNotifier:
    """Wakes subscribed WebSocket listeners immediately when a run updates."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._waiters: Dict[str, Set[_Waiter]] = {}

    def subscribe(self, workflow_id: str) -> asyncio.Event:
        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        with self._lock:
            self._waiters.setdefault(workflow_id, set()).add((loop, event))
        return event

    def unsubscribe(self, workflow_id: str, event: asyncio.Event) -> None:
        with self._lock:
            waiters = self._waiters.get(workflow_id)
            if not waiters:
                return
            remaining = {item for item in waiters if item[1] is not event}
            if remaining:
                self._waiters[workflow_id] = remaining
            else:
                self._waiters.pop(workflow_id, None)

    def notify(self, workflow_id: str) -> None:
        if not workflow_id:
            return
        with self._lock:
            waiters = list(self._waiters.get(workflow_id) or ())
        if not waiters:
            return
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        for loop, event in waiters:
            try:
                if loop.is_closed():
                    continue
                if current_loop is loop:
                    event.set()
                else:
                    loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                continue
