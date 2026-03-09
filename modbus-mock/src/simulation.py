"""시뮬레이션 엔진 — 전략 패턴으로 레지스터 값 자동 갱신"""
from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Tuple

from src.actuator import ActuatorStateMachine, build_actuators
from src.config_loader import (
    DeviceConfig,
    RegisterConfig,
    SimulationConfig,
    SimulationGlobalConfig,
)
from src.register_store import RegisterStore, RegisterType

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────
# Strategy 인터페이스
# ─────────────────────────────────────────────────────────────────

class SimulationStrategy(ABC):
    @abstractmethod
    async def tick(
        self,
        cfg: RegisterConfig,
        current_raw: int,
        store: RegisterStore,
        unit_id: int,
        elapsed: float,
    ) -> Optional[int]:
        """새 raw값 반환. None이면 변경 없음."""


# ─────────────────────────────────────────────────────────────────
# 전략 구현체
# ─────────────────────────────────────────────────────────────────

class FixedStrategy(SimulationStrategy):
    async def tick(self, cfg, current_raw, store, unit_id, elapsed) -> Optional[int]:
        return None


class RandomWalkStrategy(SimulationStrategy):
    async def tick(self, cfg, current_raw, store, unit_id, elapsed):
        sim = cfg.simulation
        walk_range = sim.range if sim and sim.range is not None else 1.0
        delta = random.uniform(-walk_range, walk_range)
        new_val = current_raw + delta

        if cfg.range:
            new_val = max(cfg.range[0], min(cfg.range[1], new_val))
        if cfg.type == "float32":
            return float(new_val)
        return int(round(new_val)) & 0xFFFF


class DriftTowardStrategy(SimulationStrategy):
    async def tick(self, cfg, current_raw, store, unit_id, elapsed):
        sim = cfg.simulation
        if sim is None or sim.target_register is None:
            return None

        speed = sim.speed if sim.speed is not None else 0.5
        noise = sim.noise if sim.noise is not None else 0.0

        # 목표 레지스터 읽기
        try:
            target_words = await store.read(unit_id, RegisterType.HOLDING, sim.target_register)
            target = target_words[0]
        except Exception:
            return None

        diff = target - current_raw
        delta = diff * speed * elapsed
        if noise > 0:
            delta += random.uniform(-noise, noise)

        new_val = current_raw + delta
        if cfg.range:
            new_val = max(cfg.range[0], min(cfg.range[1], new_val))
        if cfg.type == "float32":
            return float(new_val)
        return int(round(new_val)) & 0xFFFF


class SineWaveStrategy(SimulationStrategy):
    def __init__(self):
        self._start_time = time.monotonic()

    async def tick(self, cfg, current_raw, store, unit_id, elapsed):
        sim = cfg.simulation
        amplitude = sim.amplitude if sim and sim.amplitude is not None else 10.0
        period = sim.period if sim and sim.period is not None else 60.0
        offset = sim.offset if sim and sim.offset is not None else float(cfg.default)

        t = time.monotonic() - self._start_time
        new_val = offset + amplitude * math.sin(2 * math.pi * t / period)
        if cfg.range:
            new_val = max(cfg.range[0], min(cfg.range[1], new_val))
        if cfg.type == "float32":
            return float(new_val)
        return int(round(new_val)) & 0xFFFF


class IncrementStrategy(SimulationStrategy):
    def __init__(self):
        self._accumulated: Dict[Tuple[int, int], float] = {}

    async def tick(self, cfg, current_raw, store, unit_id, elapsed):
        sim = cfg.simulation
        interval = sim.interval if sim and sim.interval is not None else 1.0

        key = (unit_id, cfg.address)
        self._accumulated[key] = self._accumulated.get(key, 0.0) + elapsed

        if self._accumulated[key] >= interval:
            self._accumulated[key] -= interval
            if cfg.type == "float32":
                return float(current_raw + 1)
            return (current_raw + 1) & 0xFFFF
        return None


class ConditionalStrategy(SimulationStrategy):
    def __init__(self):
        self._sub_strategies: Dict[str, SimulationStrategy] = {
            "random_walk": RandomWalkStrategy(),
            "fixed": FixedStrategy(),
        }

    async def tick(self, cfg, current_raw, store, unit_id, elapsed) -> Optional[int]:
        sim = cfg.simulation
        if sim is None or sim.condition_register is None or not sim.rules:
            return None

        # 조건 레지스터 읽기
        try:
            cond_words = await store.read(unit_id, RegisterType.HOLDING, sim.condition_register)
            cond_val = cond_words[0]
        except Exception:
            return None

        # 해당 rule 탐색
        matched_rule = None
        for rule in sim.rules:
            if rule.when == cond_val:
                matched_rule = rule
                break

        if matched_rule is None:
            return None

        if matched_rule.value is not None:
            return int(matched_rule.value) & 0xFFFF

        if matched_rule.type == "random_walk":
            walk_range = matched_rule.range if matched_rule.range is not None else 1.0
            base = matched_rule.base if matched_rule.base is not None else float(current_raw)
            delta = random.uniform(-walk_range, walk_range)
            new_val = base + delta
            if cfg.range:
                new_val = max(cfg.range[0], min(cfg.range[1], new_val))
            return int(round(new_val)) & 0xFFFF

        return None


# ─────────────────────────────────────────────────────────────────
# 전략 레지스트리
# ─────────────────────────────────────────────────────────────────

def _make_strategy(sim_type: str) -> SimulationStrategy:
    mapping = {
        "fixed": FixedStrategy,
        "random_walk": RandomWalkStrategy,
        "drift_toward": DriftTowardStrategy,
        "sine_wave": SineWaveStrategy,
        "increment": IncrementStrategy,
        "conditional": ConditionalStrategy,
    }
    cls = mapping.get(sim_type, FixedStrategy)
    return cls()


# ─────────────────────────────────────────────────────────────────
# SimulationEngine
# ─────────────────────────────────────────────────────────────────

class SimulationEngine:
    def __init__(
        self,
        config: SimulationGlobalConfig,
        store: RegisterStore,
        devices: List[DeviceConfig],
    ):
        self._config = config
        self._store = store
        self._devices = devices
        self._paused = False
        self._task: Optional[asyncio.Task] = None
        self._last_tick = time.monotonic()

        # {(unit_id, reg_type, address): SimulationStrategy}
        self._strategies: Dict[Tuple[int, RegisterType, int], SimulationStrategy] = {}
        self._build_strategies()

        # 수동 오버라이드된 레지스터 — 시뮬레이션 스킵
        self._overrides: set[Tuple[int, RegisterType, int]] = set()

        # 액추에이터 상태 머신
        self._actuators: List[ActuatorStateMachine] = build_actuators(store)

    def _build_strategies(self) -> None:
        for dev in self._devices:
            for reg_type, regs in [
                (RegisterType.HOLDING, dev.holding_registers),
                (RegisterType.INPUT, dev.input_registers),
            ]:
                for cfg in regs:
                    if cfg.simulation and cfg.simulation.type != "fixed":
                        key = (dev.unit_id, reg_type, cfg.address)
                        self._strategies[key] = _make_strategy(cfg.simulation.type)

    async def start(self) -> None:
        if not self._config.enabled:
            logger.info("Simulation engine disabled")
            return
        self._task = asyncio.create_task(self._run())
        logger.info("Simulation engine started (tick=%.1fs)", self._config.tick_interval)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def pause(self) -> None:
        self._paused = True
        logger.info("Simulation paused")

    def resume(self) -> None:
        self._paused = False
        self._last_tick = time.monotonic()
        logger.info("Simulation resumed")

    @property
    def is_paused(self) -> bool:
        return self._paused

    def add_override(self, unit_id: int, reg_type: RegisterType, address: int) -> None:
        key = (unit_id, reg_type, address)
        self._overrides.add(key)
        logger.info("Override ON: unit=%d type=%s addr=%d", unit_id, reg_type.value, address)

    def remove_override(self, unit_id: int, reg_type: RegisterType, address: int) -> None:
        key = (unit_id, reg_type, address)
        self._overrides.discard(key)
        logger.info("Override OFF: unit=%d type=%s addr=%d", unit_id, reg_type.value, address)

    def is_overridden(self, unit_id: int, reg_type: RegisterType, address: int) -> bool:
        return (unit_id, reg_type, address) in self._overrides

    @property
    def overrides(self) -> list:
        return [{"unit_id": u, "reg_type": r.value, "address": a} for u, r, a in self._overrides]

    async def _run(self) -> None:
        self._last_tick = time.monotonic()
        while True:
            await asyncio.sleep(self._config.tick_interval)
            now = time.monotonic()
            elapsed = now - self._last_tick
            self._last_tick = now

            # 센서 시뮬레이션: pause 시 멈춤 (값 고정)
            if not self._paused:
                await self._tick_sensors(elapsed)

            # 액추에이터 상태 머신: pause 중에도 항상 동작
            # → 센서값 고정 후 구동기 명령 테스트 가능
            await self._tick_actuators()

    async def _tick_sensors(self, elapsed: float) -> None:
        """센서값 자동 갱신 (random_walk, sine_wave 등)"""
        for dev in self._devices:
            for reg_type, regs in [
                (RegisterType.HOLDING, dev.holding_registers),
                (RegisterType.INPUT, dev.input_registers),
            ]:
                for cfg in regs:
                    if cfg.simulation is None:
                        continue
                    key = (dev.unit_id, reg_type, cfg.address)
                    if key in self._overrides:
                        continue
                    strategy = self._strategies.get(key)
                    if strategy is None:
                        continue

                    try:
                        if cfg.type == "float32":
                            current_words = await self._store.read(
                                dev.unit_id, reg_type, cfg.address, count=2
                            )
                            current_float = cfg.decode(current_words)
                            new_val = await strategy.tick(
                                cfg, current_float, self._store, dev.unit_id, elapsed
                            )
                            if new_val is not None:
                                new_words = cfg.encode(new_val)
                                await self._store.write_raw(
                                    dev.unit_id, reg_type, cfg.address, new_words
                                )
                        else:
                            current_words = await self._store.read(
                                dev.unit_id, reg_type, cfg.address
                            )
                            current_raw = current_words[0]
                            new_raw = await strategy.tick(
                                cfg, current_raw, self._store, dev.unit_id, elapsed
                            )
                            if new_raw is not None:
                                await self._store.write_raw(
                                    dev.unit_id, reg_type, cfg.address, [new_raw]
                                )
                    except Exception as e:
                        logger.debug("Simulation tick error unit=%d addr=%d: %s", dev.unit_id, cfg.address, e)

    async def _tick_actuators(self) -> None:
        """액추에이터 상태 머신 — 명령 감지 + 상태 전이 (항상 동작)"""
        for actuator in self._actuators:
            try:
                await actuator.tick()
            except Exception as e:
                logger.debug("Actuator tick error: %s", e)
