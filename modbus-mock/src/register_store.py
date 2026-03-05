"""unit_id별 레지스터 메모리 저장소 — 비연속 주소 지원"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from src.config_loader import DeviceConfig, RegisterConfig


class RegisterType(str, Enum):
    HOLDING = "holding"
    INPUT = "input"
    COIL = "coil"
    DISCRETE = "discrete"


class UnitNotFoundError(KeyError):
    pass


class AddressOutOfRangeError(IndexError):
    pass


class WriteProtectedError(PermissionError):
    pass


@dataclass
class RegisterEntry:
    address: int
    raw_value: int
    config: RegisterConfig


class RegisterStore:
    """
    unit_id → RegisterType → address → raw_word 구조.
    비연속 주소 지원: YAML에 정의된 주소들 사이 빈 주소도 0으로 자동 채움.
    대회 스펙의 read_holding_registers(203, count=3) 같은 연속 읽기를 지원.
    """

    def __init__(self, devices: List[DeviceConfig]):
        # {unit_id: {RegisterType: {address: raw_word}}}
        self._data: Dict[int, Dict[RegisterType, Dict[int, int]]] = {}
        # {unit_id: {RegisterType: {address: RegisterConfig}}}
        self._configs: Dict[int, Dict[RegisterType, Dict[int, RegisterConfig]]] = {}
        self._lock = asyncio.Lock()

        for dev in devices:
            self._data[dev.unit_id] = {t: {} for t in RegisterType}
            self._configs[dev.unit_id] = {t: {} for t in RegisterType}

            self._init_registers(dev.unit_id, RegisterType.HOLDING, dev.holding_registers)
            self._init_registers(dev.unit_id, RegisterType.INPUT, dev.input_registers)
            self._init_registers(dev.unit_id, RegisterType.COIL, dev.coils)
            self._init_registers(dev.unit_id, RegisterType.DISCRETE, dev.discrete_inputs)

        # 비연속 주소 사이 빈 공간을 0으로 채움
        self._fill_gaps()

    def _init_registers(
        self,
        unit_id: int,
        reg_type: RegisterType,
        configs: List[RegisterConfig],
    ) -> None:
        for cfg in configs:
            words = cfg.encode(cfg.default)
            for i, word in enumerate(words):
                self._data[unit_id][reg_type][cfg.address + i] = word
            self._configs[unit_id][reg_type][cfg.address] = cfg

    def _fill_gaps(self) -> None:
        """각 unit/type별로 최소~최대 주소 사이 빈 슬롯을 0으로 채움"""
        for unit_id in self._data:
            for reg_type in RegisterType:
                store = self._data[unit_id][reg_type]
                if not store:
                    continue
                min_addr = min(store.keys())
                max_addr = max(store.keys())
                for addr in range(min_addr, max_addr + 1):
                    if addr not in store:
                        store[addr] = 0

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    async def read(
        self,
        unit_id: int,
        reg_type: RegisterType,
        address: int,
        count: int = 1,
    ) -> List[int]:
        self._check_unit(unit_id)
        async with self._lock:
            store = self._data[unit_id][reg_type]
            result: List[int] = []
            for addr in range(address, address + count):
                if addr not in store:
                    raise AddressOutOfRangeError(
                        f"unit={unit_id} type={reg_type} addr={addr} not found"
                    )
                result.append(store[addr])
            return result

    async def write(
        self,
        unit_id: int,
        reg_type: RegisterType,
        address: int,
        values: List[int],
    ) -> None:
        self._check_unit(unit_id)
        async with self._lock:
            store = self._data[unit_id][reg_type]
            for i, val in enumerate(values):
                addr = address + i
                if addr not in store:
                    raise AddressOutOfRangeError(
                        f"unit={unit_id} type={reg_type} addr={addr} not found"
                    )
                store[addr] = val & 0xFFFF

    async def write_raw(
        self,
        unit_id: int,
        reg_type: RegisterType,
        address: int,
        values: List[int],
    ) -> None:
        """시뮬레이션 엔진 전용 — writable 체크 없이 직접 쓰기"""
        self._check_unit(unit_id)
        async with self._lock:
            store = self._data[unit_id][reg_type]
            for i, val in enumerate(values):
                addr = address + i
                if addr in store:
                    store[addr] = val & 0xFFFF

    async def get_all(self, unit_id: int) -> Dict[str, Any]:
        """대시보드 용: config가 매핑된 레지스터만 반환"""
        self._check_unit(unit_id)
        async with self._lock:
            result: Dict[str, Any] = {"unit_id": unit_id}
            for reg_type in RegisterType:
                configs = self._configs[unit_id][reg_type]
                reg_data: Dict[int, int] = {}
                for addr, cfg in configs.items():
                    if reg_type in (RegisterType.COIL, RegisterType.DISCRETE):
                        reg_data[addr] = bool(self._data[unit_id][reg_type].get(addr, 0))
                    else:
                        # multi-word: 해당 레지스터가 차지하는 모든 워드 포함
                        for i in range(cfg.register_count):
                            a = addr + i
                            reg_data[a] = self._data[unit_id][reg_type].get(a, 0)

                key = {
                    RegisterType.HOLDING: "holding_registers",
                    RegisterType.INPUT: "input_registers",
                    RegisterType.COIL: "coils",
                    RegisterType.DISCRETE: "discrete_inputs",
                }[reg_type]
                result[key] = reg_data
            return result

    def get_register_config(
        self,
        unit_id: int,
        reg_type: RegisterType,
        address: int,
    ) -> Optional[RegisterConfig]:
        return self._configs.get(unit_id, {}).get(reg_type, {}).get(address)

    def get_all_configs(
        self, unit_id: int, reg_type: RegisterType
    ) -> Dict[int, RegisterConfig]:
        return self._configs.get(unit_id, {}).get(reg_type, {})

    @property
    def unit_ids(self) -> List[int]:
        return list(self._data.keys())

    # ------------------------------------------------------------------ #
    # Sync API (pymodbus DataBlock 콜백용 — 같은 이벤트 루프에서 호출)
    # ------------------------------------------------------------------ #

    def read_sync(
        self,
        unit_id: int,
        reg_type: RegisterType,
        address: int,
        count: int = 1,
    ) -> List[int]:
        """동기 읽기 — pymodbus DataBlock에서 사용 (lock 없음)"""
        self._check_unit(unit_id)
        store = self._data[unit_id][reg_type]
        result: List[int] = []
        for addr in range(address, address + count):
            if addr not in store:
                raise AddressOutOfRangeError(
                    f"unit={unit_id} type={reg_type} addr={addr} not found"
                )
            result.append(store[addr])
        return result

    def write_sync(
        self,
        unit_id: int,
        reg_type: RegisterType,
        address: int,
        values: List[int],
    ) -> None:
        """동기 쓰기 — pymodbus DataBlock에서 사용 (lock 없음)"""
        self._check_unit(unit_id)
        store = self._data[unit_id][reg_type]
        for i, val in enumerate(values):
            addr = address + i
            if addr not in store:
                raise AddressOutOfRangeError(
                    f"unit={unit_id} type={reg_type} addr={addr} not found"
                )
            store[addr] = val & 0xFFFF

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    def _check_unit(self, unit_id: int) -> None:
        if unit_id not in self._data:
            raise UnitNotFoundError(f"unit_id {unit_id} not found")
