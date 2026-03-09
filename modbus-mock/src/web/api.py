"""REST API 엔드포인트"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from src.register_store import (
    AddressOutOfRangeError,
    RegisterStore,
    RegisterType,
    UnitNotFoundError,
    WriteProtectedError,
)

router = APIRouter()

REG_TYPE_MAP: Dict[str, RegisterType] = {
    "holding": RegisterType.HOLDING,
    "input": RegisterType.INPUT,
    "coil": RegisterType.COIL,
    "discrete": RegisterType.DISCRETE,
}


def _get_store(request: Request) -> RegisterStore:
    return request.app.state.store


def _get_devices(request: Request) -> list:
    return request.app.state.devices_meta


def _get_sim_engine(request: Request):
    return request.app.state.sim_engine


# ─────────────────────────────────────────────────────────────────
# 기기 목록 / 상세
# ─────────────────────────────────────────────────────────────────

@router.get("/devices")
async def list_devices(request: Request) -> List[dict]:
    store = _get_store(request)
    devices = _get_devices(request)
    result = []
    for dev in devices:
        result.append({
            "unit_id": dev.unit_id,
            "name": dev.name,
            "description": dev.description,
            "register_counts": {
                "holding": len(dev.holding_registers),
                "input": len(dev.input_registers),
                "coils": len(dev.coils),
                "discrete": len(dev.discrete_inputs),
            },
        })
    return result


@router.get("/devices/{unit_id}")
async def get_device(unit_id: int, request: Request) -> dict:
    store = _get_store(request)
    devices = _get_devices(request)

    dev = next((d for d in devices if d.unit_id == unit_id), None)
    if dev is None:
        raise HTTPException(status_code=404, detail=f"Unit {unit_id} not found")

    try:
        state = await store.get_all(unit_id)
    except UnitNotFoundError:
        raise HTTPException(status_code=404, detail=f"Unit {unit_id} not found")

    engine = _get_sim_engine(request)

    def build_reg_list(regs, raw_dict: dict, reg_type_str: str) -> List[dict]:
        result = []
        rt = REG_TYPE_MAP[reg_type_str]
        for cfg in regs:
            has_sim = cfg.simulation is not None and cfg.simulation.type != "fixed"
            overridden = engine.is_overridden(dev.unit_id, rt, cfg.address) if has_sim else False
            if cfg.type == "float32":
                # float32: 2 워드 디코딩 → 실제 float 값
                w0 = raw_dict.get(cfg.address, 0)
                w1 = raw_dict.get(cfg.address + 1, 0)
                decoded = cfg.decode([w0, w1])
                display = f"{decoded:.2f}"
                if cfg.unit:
                    display += f" {cfg.unit}"
                result.append({
                    "address": cfg.address,
                    "name": cfg.name,
                    "type": cfg.type,
                    "raw_value": decoded,
                    "display_value": display,
                    "unit": cfg.unit,
                    "writable": cfg.writable,
                    "has_simulation": has_sim,
                    "overridden": overridden,
                    "description": cfg.description,
                    "scale": cfg.scale,
                })
            else:
                raw = raw_dict.get(cfg.address, cfg.default)
                result.append({
                    "address": cfg.address,
                    "name": cfg.name,
                    "type": cfg.type,
                    "raw_value": raw,
                    "display_value": cfg.display_value(raw),
                    "unit": cfg.unit,
                    "writable": cfg.writable,
                    "has_simulation": has_sim,
                    "overridden": overridden,
                    "description": cfg.description,
                    "scale": cfg.scale,
                })
        return result

    return {
        "unit_id": dev.unit_id,
        "name": dev.name,
        "description": dev.description,
        "holding_registers": build_reg_list(dev.holding_registers, state["holding_registers"], "holding"),
        "input_registers": build_reg_list(dev.input_registers, state["input_registers"], "input"),
        "coils": [
            {
                "address": cfg.address,
                "name": cfg.name,
                "raw_value": state["coils"].get(cfg.address, cfg.default),
                "writable": cfg.writable,
            }
            for cfg in dev.coils
        ],
        "discrete_inputs": [
            {
                "address": cfg.address,
                "name": cfg.name,
                "raw_value": state["discrete_inputs"].get(cfg.address, cfg.default),
            }
            for cfg in dev.discrete_inputs
        ],
    }


# ─────────────────────────────────────────────────────────────────
# 레지스터 단일 읽기 / 쓰기
# ─────────────────────────────────────────────────────────────────

@router.get("/devices/{unit_id}/registers/{reg_type}/{address}")
async def get_register(
    unit_id: int,
    reg_type: str,
    address: int,
    request: Request,
) -> dict:
    store = _get_store(request)
    rt = _resolve_reg_type(reg_type)

    try:
        words = await store.read(unit_id, rt, address)
    except UnitNotFoundError:
        raise HTTPException(status_code=404, detail=f"Unit {unit_id} not found")
    except AddressOutOfRangeError:
        raise HTTPException(status_code=404, detail=f"Address {address} not found")

    cfg = store.get_register_config(unit_id, rt, address)
    raw = words[0]
    return {
        "address": address,
        "name": cfg.name if cfg else "",
        "raw_value": raw,
        "display_value": cfg.display_value(raw) if cfg else str(raw),
    }


class WriteRegisterBody(BaseModel):
    value: Any  # int or bool


@router.put("/devices/{unit_id}/registers/{reg_type}/{address}")
async def write_register(
    unit_id: int,
    reg_type: str,
    address: int,
    body: WriteRegisterBody,
    request: Request,
) -> dict:
    store = _get_store(request)
    rt = _resolve_reg_type(reg_type)
    cfg = store.get_register_config(unit_id, rt, address)

    if cfg is None:
        raise HTTPException(status_code=404, detail=f"Register {address} not found")

    try:
        words = cfg.encode(body.value)
        await store.write(unit_id, rt, address, words)
    except UnitNotFoundError:
        raise HTTPException(status_code=404, detail=f"Unit {unit_id} not found")
    except WriteProtectedError:
        raise HTTPException(status_code=422, detail="Register is read-only")
    except AddressOutOfRangeError:
        raise HTTPException(status_code=404, detail=f"Address {address} not found")

    return {"success": True, "raw_value": words[0]}


# ─────────────────────────────────────────────────────────────────
# 로그
# ─────────────────────────────────────────────────────────────────

@router.get("/logs")
async def get_logs(
    request: Request,
    limit: int = 100,
    unit_id: Optional[int] = None,
) -> List[dict]:
    ml = request.app.state.modbus_logger
    return await ml.get_recent(limit=limit, unit_id=unit_id)


# ─────────────────────────────────────────────────────────────────
# 시뮬레이션 제어
# ─────────────────────────────────────────────────────────────────

@router.post("/simulation/pause")
async def pause_simulation(request: Request) -> dict:
    request.app.state.sim_engine.pause()
    return {"status": "paused"}


@router.post("/simulation/resume")
async def resume_simulation(request: Request) -> dict:
    request.app.state.sim_engine.resume()
    return {"status": "running"}


@router.get("/simulation/status")
async def simulation_status(request: Request) -> dict:
    engine = _get_sim_engine(request)
    paused = engine.is_paused
    return {"status": "paused" if paused else "running", "overrides": engine.overrides}


# ─────────────────────────────────────────────────────────────────
# 센서 수동 오버라이드
# ─────────────────────────────────────────────────────────────────

class OverrideBody(BaseModel):
    value: Any


@router.put("/devices/{unit_id}/registers/{reg_type}/{address}/override")
async def override_register(
    unit_id: int,
    reg_type: str,
    address: int,
    body: OverrideBody,
    request: Request,
) -> dict:
    """센서 값을 수동으로 설정하고 시뮬레이션에서 제외"""
    store = _get_store(request)
    engine = _get_sim_engine(request)
    rt = _resolve_reg_type(reg_type)
    cfg = store.get_register_config(unit_id, rt, address)

    if cfg is None:
        raise HTTPException(status_code=404, detail=f"Register {address} not found")

    try:
        words = cfg.encode(body.value)
        await store.write_raw(unit_id, rt, address, words)
        engine.add_override(unit_id, rt, address)
    except UnitNotFoundError:
        raise HTTPException(status_code=404, detail=f"Unit {unit_id} not found")

    return {"success": True, "overridden": True, "raw_value": body.value}


@router.delete("/devices/{unit_id}/registers/{reg_type}/{address}/override")
async def release_override(
    unit_id: int,
    reg_type: str,
    address: int,
    request: Request,
) -> dict:
    """수동 오버라이드 해제 → 시뮬레이션 재개"""
    engine = _get_sim_engine(request)
    rt = _resolve_reg_type(reg_type)
    engine.remove_override(unit_id, rt, address)
    return {"success": True, "overridden": False}


# ─────────────────────────────────────────────────────────────────
# Helper
# ─────────────────────────────────────────────────────────────────

def _resolve_reg_type(raw: str) -> RegisterType:
    rt = REG_TYPE_MAP.get(raw.lower())
    if rt is None:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid register type '{raw}'. Use: holding, input, coil, discrete",
        )
    return rt
