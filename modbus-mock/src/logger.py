"""Modbus 통신 로그 관리 — 링 버퍼 방식"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Literal, Optional


@dataclass
class ModbusLogEntry:
    timestamp: str          # ISO 8601
    direction: Literal["request", "response"]
    unit_id: int
    function_code: int
    address: int
    count: int
    data: Optional[List[int]] = None
    error: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "direction": self.direction,
            "unit_id": self.unit_id,
            "function_code": self.function_code,
            "address": self.address,
            "count": self.count,
            "data": self.data,
            "error": self.error,
        }


class ModbusLogger:
    def __init__(self, max_entries: int = 1000):
        self._buffer: deque[ModbusLogEntry] = deque(maxlen=max_entries)
        self._lock = asyncio.Lock()
        self._subscribers: List[asyncio.Queue] = []

    async def log(self, entry: ModbusLogEntry) -> None:
        async with self._lock:
            self._buffer.append(entry)
        # WebSocket 구독자에게 브로드캐스트
        for q in list(self._subscribers):
            try:
                q.put_nowait(entry)
            except asyncio.QueueFull:
                pass

    def log_sync(self, entry: ModbusLogEntry) -> None:
        """동기 컨텍스트(pymodbus DataBlock 콜백)에서 호출용"""
        self._buffer.append(entry)
        for q in list(self._subscribers):
            try:
                q.put_nowait(entry)
            except asyncio.QueueFull:
                pass

    async def get_recent(
        self,
        limit: int = 100,
        unit_id: Optional[int] = None,
    ) -> List[dict]:
        async with self._lock:
            entries = list(self._buffer)
        if unit_id is not None:
            entries = [e for e in entries if e.unit_id == unit_id]
        return [e.to_dict() for e in entries[-limit:]]

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        try:
            self._subscribers.remove(q)
        except ValueError:
            pass

    @staticmethod
    def now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()
