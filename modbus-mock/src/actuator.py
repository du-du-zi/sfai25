"""액추에이터 상태 머신 — 명령→상태 전이→타이머 카운트다운"""
from __future__ import annotations

import logging
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional

from src.register_store import RegisterStore, RegisterType

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────
# 명령/상태 코드 상수
# ─────────────────────────────────────────────────────────────────

# 공통
CMD_OFF = 0
STATUS_READY = 0
STATUS_ERROR = 1

# 스위치 계열
CMD_ON = 201
CMD_TIMED_ON = 202
STATUS_WORKING = 201

# 개폐장치 계열
CMD_OPEN = 301
CMD_CLOSE = 302
CMD_TIMED_OPEN = 303
CMD_TIMED_CLOSE = 304
CMD_SET_POSITION = 305
STATUS_OPENING = 301
STATUS_CLOSING = 302

# 양액기 계열
CMD_NUT_WATER = 403
STATUS_PREPARING = 401
STATUS_SUPPLYING = 402
STATUS_FINISHING = 403

# 개도율 변화 속도 (%/초)
DEGREE_SPEED = 0.2

# 양액기 PREPARING/FINISHING 단계 시간 (초)
NUTRIENT_PREP_TIME = 7
NUTRIENT_FINISH_TIME = 7


def _split32(val: int) -> tuple[int, int]:
    """32-bit int → (low16, high16) — 낮은 주소에 low word (프로젝트 convention)"""
    val = max(0, int(val))
    return val & 0xFFFF, (val >> 16) & 0xFFFF


def _join32(word_lo: int, word_hi: int) -> int:
    """(low16, high16) → 32-bit int — 낮은 주소가 low word"""
    return ((word_hi & 0xFFFF) << 16) | (word_lo & 0xFFFF)


# ─────────────────────────────────────────────────────────────────
# 레지스터 매핑 정의
# ─────────────────────────────────────────────────────────────────

@dataclass
class SwitchMapping:
    """스위치 레지스터 주소 매핑"""
    unit_id: int
    # 상태 레지스터: [opid, status, remain_h, remain_l]
    status_addr: int  # 203, 207, 211, 215
    # 명령 레지스터: [cmd, opid, time_h, time_l]
    cmd_addr: int     # 503, 507, 511, 515
    name: str = ""


@dataclass
class DamperMapping:
    """개폐장치 레지스터 주소 매핑"""
    unit_id: int
    # 상태 레지스터: [opid, status, remain_h, remain_l, degree]
    status_addr: int  # 267, 272, 277, 282
    # 명령 레지스터: [cmd, opid, time_h, time_l]
    cmd_addr: int     # 567, 572, 577, 582
    name: str = ""


@dataclass
class NutrientMapping:
    """양액기 레지스터 주소 매핑"""
    unit_id: int
    # 상태 레지스터: [opid, status, remain_h, remain_l, ec_h, ec_l]
    status_addr: int  # 401
    # 명령 레지스터: [cmd, opid, time_h, time_l, ec_h, ec_l, ph_h, ph_l]
    cmd_addr: int     # 504
    # 센서 레지스터 (float32, 2 words each)
    ec_addr: int = 204    # 양액 EC
    ph_addr: int = 213    # 양액 pH
    flow_addr: int = 225  # 누적유량
    name: str = ""


# ─────────────────────────────────────────────────────────────────
# 베이스 클래스
# ─────────────────────────────────────────────────────────────────

class ActuatorStateMachine(ABC):
    """액추에이터 상태 머신 베이스"""

    def __init__(self, store: RegisterStore):
        self._store = store
        self._last_opid: int = 0

    @abstractmethod
    async def tick(self) -> None:
        """1초마다 호출 — 명령 감지 + 상태 갱신"""

    async def _read_regs(self, unit_id: int, addr: int, count: int) -> List[int]:
        return await self._store.read(unit_id, RegisterType.HOLDING, addr, count)

    async def _write_regs(self, unit_id: int, addr: int, values: List[int]) -> None:
        await self._store.write_raw(unit_id, RegisterType.HOLDING, addr, values)


# ─────────────────────────────────────────────────────────────────
# 스위치 상태 머신
# ─────────────────────────────────────────────────────────────────

class SwitchStateMachine(ActuatorStateMachine):
    """ON/TIMED_ON/OFF 스위치 제어"""

    def __init__(self, store: RegisterStore, mapping: SwitchMapping):
        super().__init__(store)
        self._m = mapping
        self._status: int = STATUS_READY
        self._remain: int = 0  # 잔여시간 (초)

    async def tick(self) -> None:
        unit = self._m.unit_id

        # 1) 명령 레지스터 읽기: [cmd, opid, time_lo, time_hi]
        cmd_regs = await self._read_regs(unit, self._m.cmd_addr, 4)
        cmd, opid, time_lo, time_hi = cmd_regs

        # 2) 새 명령 감지 (opid 변경)
        if opid != 0 and opid != self._last_opid:
            self._last_opid = opid
            duration = _join32(time_lo, time_hi)
            self._handle_command(cmd, opid, duration)

        # 3) 타이머 카운트다운
        if self._status == STATUS_WORKING and self._remain > 0:
            self._remain -= 1
            if self._remain <= 0:
                self._remain = 0
                self._status = STATUS_READY
                logger.debug("[%s] TIMED_ON expired → READY", self._m.name)

        # 4) 상태 레지스터 갱신: [opid, status, remain_lo, remain_hi]
        r_lo, r_hi = _split32(self._remain)
        await self._write_regs(unit, self._m.status_addr, [
            self._last_opid, self._status, r_lo, r_hi
        ])

    def _handle_command(self, cmd: int, opid: int, duration: int) -> None:
        if cmd == CMD_ON:
            self._status = STATUS_WORKING
            self._remain = 0  # 무기한
            logger.info("[%s] ON (opid=%d)", self._m.name, opid)
        elif cmd == CMD_TIMED_ON:
            self._status = STATUS_WORKING
            self._remain = duration
            logger.info("[%s] TIMED_ON %ds (opid=%d)", self._m.name, duration, opid)
        elif cmd == CMD_OFF:
            self._status = STATUS_READY
            self._remain = 0
            logger.info("[%s] OFF (opid=%d)", self._m.name, opid)
        else:
            logger.warning("[%s] Unknown cmd=%d (opid=%d)", self._m.name, cmd, opid)


# ─────────────────────────────────────────────────────────────────
# 개폐장치 상태 머신
# ─────────────────────────────────────────────────────────────────

class DamperStateMachine(ActuatorStateMachine):
    """OPEN/CLOSE/TIMED_*/SET_POSITION 개폐장치 제어"""

    def __init__(self, store: RegisterStore, mapping: DamperMapping):
        super().__init__(store)
        self._m = mapping
        self._status: int = STATUS_READY
        self._remain: int = 0
        self._degree: float = 0.0  # 개도율 0~100
        self._target_degree: Optional[float] = None  # SET_POSITION 목표

    async def tick(self) -> None:
        unit = self._m.unit_id

        # 1) 명령 레지스터 읽기: [cmd, opid, time_lo, time_hi, position]
        cmd_regs = await self._read_regs(unit, self._m.cmd_addr, 5)
        cmd, opid, time_lo, time_hi, position = cmd_regs

        # 2) 새 명령 감지
        if opid != 0 and opid != self._last_opid:
            self._last_opid = opid
            duration = _join32(time_lo, time_hi)
            self._handle_command(cmd, opid, duration, position)

        # 3) 개도율 변화 + 타이머
        if self._status == STATUS_OPENING:
            self._degree = min(100.0, self._degree + DEGREE_SPEED)
            if self._remain > 0:
                self._remain -= 1
            # 정지 조건: 시간 만료 또는 100% 도달 또는 SET_POSITION 목표 도달
            if self._should_stop_opening():
                self._status = STATUS_READY
                self._remain = 0
                self._target_degree = None
                logger.debug("[%s] OPEN done, degree=%.1f", self._m.name, self._degree)

        elif self._status == STATUS_CLOSING:
            self._degree = max(0.0, self._degree - DEGREE_SPEED)
            if self._remain > 0:
                self._remain -= 1
            if self._should_stop_closing():
                self._status = STATUS_READY
                self._remain = 0
                self._target_degree = None
                logger.debug("[%s] CLOSE done, degree=%.1f", self._m.name, self._degree)

        # 4) 상태 레지스터 갱신: [opid, status, remain_lo, remain_hi, degree]
        r_lo, r_hi = _split32(self._remain)
        await self._write_regs(unit, self._m.status_addr, [
            self._last_opid, self._status, r_lo, r_hi, int(round(self._degree))
        ])

    def _should_stop_opening(self) -> bool:
        if self._target_degree is not None:
            return self._degree >= self._target_degree
        if self._remain <= 0 and self._remain != 0:
            return True
        # TIMED: remain=0이면 만료, 무기한 OPEN: degree==100
        if self._remain <= 0:
            # 무기한 OPEN (remain이 원래 0이었으면 100% 도달시 정지)
            return self._degree >= 100.0
        return False

    def _should_stop_closing(self) -> bool:
        if self._target_degree is not None:
            return self._degree <= self._target_degree
        if self._remain <= 0:
            return self._degree <= 0.0
        return False

    def _handle_command(self, cmd: int, opid: int, duration: int, position: int = 0) -> None:
        self._target_degree = None

        if cmd == CMD_OPEN:
            self._status = STATUS_OPENING
            self._remain = 0  # 무기한 (100%까지)
            logger.info("[%s] OPEN (opid=%d)", self._m.name, opid)

        elif cmd == CMD_CLOSE:
            self._status = STATUS_CLOSING
            self._remain = 0  # 무기한 (0%까지)
            logger.info("[%s] CLOSE (opid=%d)", self._m.name, opid)

        elif cmd == CMD_TIMED_OPEN:
            self._status = STATUS_OPENING
            self._remain = duration
            logger.info("[%s] TIMED_OPEN %ds (opid=%d)", self._m.name, duration, opid)

        elif cmd == CMD_TIMED_CLOSE:
            self._status = STATUS_CLOSING
            self._remain = duration
            logger.info("[%s] TIMED_CLOSE %ds (opid=%d)", self._m.name, duration, opid)

        elif cmd == CMD_SET_POSITION:
            # 5번째 레지스터(position)를 target degree(%)로 사용
            target = min(100, max(0, position))
            self._target_degree = float(target)
            if self._degree < target:
                self._status = STATUS_OPENING
            elif self._degree > target:
                self._status = STATUS_CLOSING
            else:
                self._status = STATUS_READY  # 이미 목표
            self._remain = 0
            logger.info("[%s] SET_POSITION %d%% (opid=%d)", self._m.name, target, opid)

        elif cmd == CMD_OFF:
            self._status = STATUS_READY
            self._remain = 0
            # degree는 현재값 유지
            logger.info("[%s] OFF, degree=%.1f (opid=%d)", self._m.name, self._degree, opid)

        else:
            logger.warning("[%s] Unknown cmd=%d (opid=%d)", self._m.name, cmd, opid)


# ─────────────────────────────────────────────────────────────────
# 양액기 상태 머신
# ─────────────────────────────────────────────────────────────────

class NutrientStateMachine(ActuatorStateMachine):
    """PREPARING→SUPPLYING→FINISHING→READY 양액기 제어"""

    def __init__(self, store: RegisterStore, mapping: NutrientMapping):
        super().__init__(store)
        self._m = mapping
        self._status: int = STATUS_READY
        self._remain: int = 0
        self._phase_remain: int = 0  # 현재 단계 잔여시간
        self._supply_duration: int = 0  # SUPPLYING 단계 전체 시간
        self._target_ec: float = 0.0
        self._target_ph: float = 0.0
        self._zone: int = 0  # 관수구역
        self._error_code: int = 0

    async def tick(self) -> None:
        unit = self._m.unit_id

        # 1) 명령 레지스터 읽기: [cmd, opid, zone, area, time_lo, time_hi, ec_lo, ec_hi, ph_lo, ph_hi]
        cmd_regs = await self._read_regs(unit, self._m.cmd_addr, 10)
        cmd, opid = cmd_regs[0], cmd_regs[1]
        zone, area = cmd_regs[2], cmd_regs[3]

        # 2) 새 명령 감지
        if opid != 0 and opid != self._last_opid:
            self._last_opid = opid
            duration = _join32(cmd_regs[4], cmd_regs[5])
            ec_raw = _join32(cmd_regs[6], cmd_regs[7])
            ph_raw = _join32(cmd_regs[8], cmd_regs[9])
            self._zone = zone
            self._handle_command(cmd, opid, duration, ec_raw, ph_raw)

        # 3) 페이즈 진행
        if self._status == STATUS_PREPARING:
            self._phase_remain -= 1
            if self._phase_remain <= 0:
                # → SUPPLYING
                self._status = STATUS_SUPPLYING
                self._phase_remain = self._supply_duration
                self._remain = self._supply_duration
                logger.info("[%s] PREPARING → SUPPLYING (%ds)",
                            self._m.name, self._supply_duration)
            else:
                self._remain = (
                    self._phase_remain + self._supply_duration + NUTRIENT_FINISH_TIME
                )

        elif self._status == STATUS_SUPPLYING:
            self._phase_remain -= 1
            self._remain = self._phase_remain + NUTRIENT_FINISH_TIME

            # EC/pH 변동 시뮬레이션 (약간의 노이즈)
            await self._simulate_sensors()

            if self._phase_remain <= 0:
                # → FINISHING
                self._status = STATUS_FINISHING
                self._phase_remain = NUTRIENT_FINISH_TIME
                self._remain = NUTRIENT_FINISH_TIME
                logger.info("[%s] SUPPLYING → FINISHING", self._m.name)

        elif self._status == STATUS_FINISHING:
            self._phase_remain -= 1
            self._remain = self._phase_remain
            if self._phase_remain <= 0:
                # → READY
                self._status = STATUS_READY
                self._remain = 0
                logger.info("[%s] FINISHING → READY", self._m.name)

        # 4) 상태 레지스터 갱신: [status, zone, error_code, opid, remain_h, remain_l]
        r_lo, r_hi = _split32(max(0, self._remain))
        await self._write_regs(unit, self._m.status_addr, [
            self._status, self._zone, self._error_code,
            self._last_opid, r_lo, r_hi
        ])

    async def _simulate_sensors(self) -> None:
        """SUPPLYING 중 EC/pH에 노이즈 추가, 누적유량 증가"""
        unit = self._m.unit_id
        try:
            # EC: 현재값 읽기 → 약간의 랜덤 변동
            ec_words = await self._read_regs(unit, self._m.ec_addr, 2)
            ec_val = _float_from_words(ec_words)
            ec_val += random.uniform(-0.05, 0.05)
            ec_val = max(0.4, min(3.0, ec_val))
            await self._write_regs(unit, self._m.ec_addr, _float_to_words(ec_val))

            # pH: 현재값 읽기 → 약간의 랜덤 변동
            ph_words = await self._read_regs(unit, self._m.ph_addr, 2)
            ph_val = _float_from_words(ph_words)
            ph_val += random.uniform(-0.02, 0.02)
            ph_val = max(4.5, min(7.0, ph_val))
            await self._write_regs(unit, self._m.ph_addr, _float_to_words(ph_val))

            # 누적유량: 매초 약 1.5L 증가
            flow_words = await self._read_regs(unit, self._m.flow_addr, 2)
            flow_val = _float_from_words(flow_words)
            flow_val += 1.5
            await self._write_regs(unit, self._m.flow_addr, _float_to_words(flow_val))

        except Exception as e:
            logger.debug("[%s] sensor sim error: %s", self._m.name, e)

    def _handle_command(
        self, cmd: int, opid: int, duration: int,
        ec_raw: int, ph_raw: int,
    ) -> None:
        if cmd == CMD_NUT_WATER:
            self._supply_duration = max(1, duration)
            self._target_ec = ec_raw / 100.0  # EC * 100 정수 → float
            self._target_ph = ph_raw / 100.0
            # → PREPARING
            self._status = STATUS_PREPARING
            self._phase_remain = NUTRIENT_PREP_TIME
            self._remain = NUTRIENT_PREP_TIME + duration + NUTRIENT_FINISH_TIME
            logger.info(
                "[%s] NUT_WATER: supply=%ds, EC=%.1f, pH=%.1f (opid=%d)",
                self._m.name, duration, self._target_ec, self._target_ph, opid,
            )
        elif cmd == CMD_OFF:
            self._status = STATUS_READY
            self._remain = 0
            self._phase_remain = 0
            logger.info("[%s] OFF (opid=%d)", self._m.name, opid)
        else:
            logger.warning("[%s] Unknown cmd=%d (opid=%d)", self._m.name, cmd, opid)


# ─────────────────────────────────────────────────────────────────
# float32 ↔ 2 words 변환 (IEEE 754 big-endian)
# ─────────────────────────────────────────────────────────────────

import struct


def _float_to_words(val: float) -> List[int]:
    """float → [lo_word, hi_word] (native byte order, 프로젝트 convention)"""
    packed = struct.pack("f", float(val))
    lo, hi = struct.unpack("HH", packed)
    return [lo, hi]


def _float_from_words(words: List[int]) -> float:
    """[lo_word, hi_word] → float (native byte order, 프로젝트 convention)"""
    packed = struct.pack("HH", words[0], words[1])
    return struct.unpack("f", packed)[0]


# ─────────────────────────────────────────────────────────────────
# 팩토리: 하드코딩된 레지스터 매핑으로 액추에이터 생성
# ─────────────────────────────────────────────────────────────────

def build_actuators(store: RegisterStore) -> List[ActuatorStateMachine]:
    """Unit 4 스위치 5개 + 개폐장치 4개, Unit 5 양액기 1개 생성"""
    actuators: List[ActuatorStateMachine] = []

    # Unit 4 — 스위치 5개
    switch_defs = [
        (203, 503, "FCU팬"),
        (207, 507, "FCU순환"),
        (211, 511, "CO2"),
        (215, 515, "유동팬"),
        (219, 519, "FOG"),
    ]
    for status_addr, cmd_addr, name in switch_defs:
        mapping = SwitchMapping(
            unit_id=4, status_addr=status_addr, cmd_addr=cmd_addr, name=name,
        )
        actuators.append(SwitchStateMachine(store, mapping))

    # Unit 4 — 개폐장치 4개
    damper_defs = [
        (267, 567, "천창좌"),
        (272, 572, "천창우"),
        (277, 577, "스크린"),
        (282, 582, "보온커튼"),
    ]
    for status_addr, cmd_addr, name in damper_defs:
        mapping = DamperMapping(
            unit_id=4, status_addr=status_addr, cmd_addr=cmd_addr, name=name,
        )
        actuators.append(DamperStateMachine(store, mapping))

    # Unit 5 — 양액기 1개
    nut_mapping = NutrientMapping(
        unit_id=5, status_addr=401, cmd_addr=504, name="양액기",
    )
    actuators.append(NutrientStateMachine(store, nut_mapping))

    logger.info("Built %d actuator state machines", len(actuators))
    return actuators
