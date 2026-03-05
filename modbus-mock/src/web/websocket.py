"""WebSocket 실시간 상태 브로드캐스트"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from src.register_store import RegisterStore, UnitNotFoundError

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws/devices/{unit_id}")
async def ws_device(websocket: WebSocket, unit_id: int):
    """특정 기기 상태 스트리밍 (1초 주기)"""
    await websocket.accept()
    store: RegisterStore = websocket.app.state.store

    # unit_id 검증
    if unit_id not in store.unit_ids:
        await websocket.send_json({"error": f"Unit {unit_id} not found"})
        await websocket.close()
        return

    try:
        while True:
            state = await store.get_all(unit_id)
            state["type"] = "state_update"
            state["timestamp"] = datetime.now(timezone.utc).isoformat()
            await websocket.send_text(json.dumps(state))
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        logger.debug("WS device %d disconnected", unit_id)
    except Exception as e:
        logger.warning("WS device %d error: %s", unit_id, e)


@router.websocket("/ws/devices/all")
async def ws_all_devices(websocket: WebSocket):
    """전체 기기 상태 스트리밍 (1초 주기)"""
    await websocket.accept()
    store: RegisterStore = websocket.app.state.store

    try:
        while True:
            all_states = []
            for uid in store.unit_ids:
                state = await store.get_all(uid)
                state["type"] = "state_update"
                state["timestamp"] = datetime.now(timezone.utc).isoformat()
                all_states.append(state)
            await websocket.send_text(json.dumps({"devices": all_states}))
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        logger.debug("WS all-devices disconnected")
    except Exception as e:
        logger.warning("WS all-devices error: %s", e)


@router.websocket("/ws/logs")
async def ws_logs(websocket: WebSocket):
    """Modbus 통신 로그 실시간 스트리밍"""
    await websocket.accept()
    ml = websocket.app.state.modbus_logger
    queue = ml.subscribe()

    try:
        while True:
            try:
                entry = await asyncio.wait_for(queue.get(), timeout=30.0)
                await websocket.send_text(json.dumps({
                    "type": "log_entry",
                    **entry.to_dict(),
                }))
            except asyncio.TimeoutError:
                # 핑으로 연결 유지
                await websocket.send_json({"type": "ping"})
    except WebSocketDisconnect:
        logger.debug("WS logs disconnected")
    except Exception as e:
        logger.warning("WS logs error: %s", e)
    finally:
        ml.unsubscribe(queue)
