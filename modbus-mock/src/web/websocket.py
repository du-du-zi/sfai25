"""WebSocket 실시간 상태 브로드캐스트"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from src.config_loader import DeviceConfig, RegisterConfig
from src.register_store import RegisterStore, RegisterType, UnitNotFoundError

logger = logging.getLogger(__name__)
router = APIRouter()


def _decode_reg_dict(
    regs: List[RegisterConfig],
    raw_dict: Dict[int, int],
) -> Dict[int, object]:
    """float32 등 멀티워드 레지스터를 디코딩한 dict 반환.

    단일 워드 레지스터는 기존 display_value 사용,
    float32는 2워드를 합쳐 소수점 2자리 문자열로 반환.
    두 번째 워드(보조 주소)는 결과에서 제외.
    """
    # 보조 주소 집합 (float32의 address+1 등)
    secondary_addrs: set[int] = set()
    for cfg in regs:
        if cfg.register_count > 1:
            for i in range(1, cfg.register_count):
                secondary_addrs.add(cfg.address + i)

    decoded: Dict[int, object] = {}
    for cfg in regs:
        addr = cfg.address
        if addr in secondary_addrs:
            continue  # 보조 워드는 스킵

        if cfg.type == "float32":
            w0 = raw_dict.get(addr, 0)
            w1 = raw_dict.get(addr + 1, 0)
            val = cfg.decode([w0, w1])
            display = f"{val:.2f}"
            if cfg.unit:
                display += f" {cfg.unit}"
            decoded[addr] = display
        else:
            raw = raw_dict.get(addr, cfg.default)
            decoded[addr] = cfg.display_value(raw)
    return decoded


def _build_decoded_state(
    dev: DeviceConfig,
    raw_state: dict,
) -> dict:
    """raw_state를 디코딩된 display 값으로 변환"""
    return {
        "unit_id": raw_state["unit_id"],
        "holding_registers": _decode_reg_dict(
            dev.holding_registers, raw_state["holding_registers"],
        ),
        "input_registers": _decode_reg_dict(
            dev.input_registers, raw_state["input_registers"],
        ),
        "coils": raw_state["coils"],
        "discrete_inputs": raw_state["discrete_inputs"],
    }


@router.websocket("/ws/devices/{unit_id}")
async def ws_device(websocket: WebSocket, unit_id: int):
    """특정 기기 상태 스트리밍 (1초 주기)"""
    await websocket.accept()
    store: RegisterStore = websocket.app.state.store
    devices_meta: List[DeviceConfig] = websocket.app.state.devices_meta

    # unit_id 검증
    if unit_id not in store.unit_ids:
        await websocket.send_json({"error": f"Unit {unit_id} not found"})
        await websocket.close()
        return

    dev = next((d for d in devices_meta if d.unit_id == unit_id), None)

    try:
        while True:
            raw_state = await store.get_all(unit_id)
            if dev:
                state = _build_decoded_state(dev, raw_state)
            else:
                state = raw_state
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
