"""YAML 설정 파일 파싱 및 검증"""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union

import yaml
from pydantic import BaseModel, field_validator, model_validator


class ConfigError(ValueError):
    pass


class DuplicateUnitIdError(ConfigError):
    pass


class ConditionalRule(BaseModel):
    when: int
    value: Optional[float] = None
    type: Optional[str] = None
    base: Optional[float] = None
    range: Optional[float] = None


class SimulationConfig(BaseModel):
    type: Literal[
        "fixed", "random_walk", "drift_toward",
        "sine_wave", "increment", "conditional", "script"
    ]
    range: Optional[float] = None
    target_register: Optional[int] = None
    speed: Optional[float] = None
    noise: Optional[float] = None
    amplitude: Optional[float] = None
    period: Optional[float] = None
    offset: Optional[float] = None
    interval: Optional[float] = None
    condition_register: Optional[int] = None
    rules: Optional[List[ConditionalRule]] = None


class RegisterConfig(BaseModel):
    address: int
    name: str
    type: Literal["uint16", "int16", "uint32", "int32", "float32", "bool"] = "uint16"
    description: Optional[str] = None
    scale: float = 1.0
    unit: Optional[str] = None
    range: Optional[List[float]] = None
    default: Union[int, float, bool] = 0
    writable: bool = True
    values: Optional[Dict[int, str]] = None
    simulation: Optional[SimulationConfig] = None

    @property
    def register_count(self) -> int:
        """레지스터를 몇 슬롯 차지하는지 (uint32/int32/float32는 2)"""
        return 2 if self.type in ("uint32", "int32", "float32") else 1

    def encode(self, value: Union[int, float, bool]) -> List[int]:
        """값을 raw 레지스터 워드(들)로 변환"""
        if self.type == "bool":
            return [1 if value else 0]
        if self.type in ("uint16", "int16"):
            raw = int(round(value))
            if self.type == "int16":
                raw = raw & 0xFFFF
            return [raw & 0xFFFF]
        if self.type == "uint32":
            raw = int(value) & 0xFFFFFFFF
            return [(raw >> 16) & 0xFFFF, raw & 0xFFFF]
        if self.type == "int32":
            raw = int(value) & 0xFFFFFFFF
            return [(raw >> 16) & 0xFFFF, raw & 0xFFFF]
        if self.type == "float32":
            # 대회 클라이언트: struct.unpack('f', struct.pack('HH', r0, r1))
            # native byte order 사용
            packed = struct.pack("f", float(value))
            lo, hi = struct.unpack("HH", packed)
            return [lo, hi]
        return [int(value) & 0xFFFF]

    def decode(self, words: List[int]) -> Union[int, float]:
        """raw 워드(들)를 값으로 변환"""
        if self.type == "uint16":
            return words[0]
        if self.type == "int16":
            v = words[0]
            return v if v < 0x8000 else v - 0x10000
        if self.type == "uint32":
            return (words[0] << 16) | words[1]
        if self.type == "int32":
            raw = (words[0] << 16) | words[1]
            return raw if raw < 0x80000000 else raw - 0x100000000
        if self.type == "float32":
            packed = struct.pack("HH", words[0], words[1])
            return struct.unpack("f", packed)[0]
        return words[0]

    def display_value(self, raw: Union[int, float]) -> str:
        """표시용 값 문자열 반환"""
        if self.values and isinstance(raw, int) and raw in self.values:
            return self.values[raw]
        scaled = raw * self.scale
        if self.scale != 1.0:
            text = f"{scaled:.1f}"
        else:
            text = str(int(raw))
        if self.unit:
            text += f" {self.unit}"
        return text


class DeviceConfig(BaseModel):
    name: str
    unit_id: int
    description: Optional[str] = None
    holding_registers: List[RegisterConfig] = []
    input_registers: List[RegisterConfig] = []
    coils: List[RegisterConfig] = []
    discrete_inputs: List[RegisterConfig] = []

    @field_validator("unit_id")
    @classmethod
    def validate_unit_id(cls, v: int) -> int:
        if not (1 <= v <= 247):
            raise ConfigError(f"unit_id must be 1-247, got {v}")
        return v


class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 1502
    log_level: str = "INFO"


class WebConfig(BaseModel):
    enabled: bool = True
    host: str = "0.0.0.0"
    port: int = 8080


class SimulationGlobalConfig(BaseModel):
    enabled: bool = True
    tick_interval: float = 1.0


class LoggingConfig(BaseModel):
    log_requests: bool = True
    max_log_entries: int = 1000


class AppConfig(BaseModel):
    server: ServerConfig
    web: WebConfig
    simulation: SimulationGlobalConfig
    logging: LoggingConfig
    devices: List[DeviceConfig]


class ConfigLoader:
    def __init__(self, config_dir: Path):
        self._config_dir = Path(config_dir)

    def load(self) -> AppConfig:
        server_path = self._config_dir / "server.yaml"
        if not server_path.exists():
            raise ConfigError(f"server.yaml not found at {server_path}")

        with open(server_path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

        server_cfg = ServerConfig(**raw.get("server", {}))
        web_cfg = WebConfig(**raw.get("web", {}))
        sim_cfg = SimulationGlobalConfig(**raw.get("simulation", {}))
        log_cfg = LoggingConfig(**raw.get("logging", {}))

        devices: List[DeviceConfig] = []
        devices_dir = self._config_dir / "devices"
        if devices_dir.exists():
            for yaml_path in sorted(devices_dir.glob("*.yaml")):
                devices.append(self._parse_device(yaml_path))

        self._validate_devices(devices)

        return AppConfig(
            server=server_cfg,
            web=web_cfg,
            simulation=sim_cfg,
            logging=log_cfg,
            devices=devices,
        )

    def _parse_device(self, path: Path) -> DeviceConfig:
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

        device_raw = raw.get("device", {})
        try:
            return DeviceConfig(
                name=device_raw["name"],
                unit_id=device_raw["unit_id"],
                description=device_raw.get("description"),
                holding_registers=[
                    RegisterConfig(**r) for r in raw.get("holding_registers", [])
                ],
                input_registers=[
                    RegisterConfig(**r) for r in raw.get("input_registers", [])
                ],
                coils=[RegisterConfig(**r) for r in raw.get("coils", [])],
                discrete_inputs=[
                    RegisterConfig(**r) for r in raw.get("discrete_inputs", [])
                ],
            )
        except Exception as e:
            raise ConfigError(f"Error parsing {path.name}: {e}") from e

    def _validate_devices(self, devices: List[DeviceConfig]) -> None:
        seen: Dict[int, str] = {}
        for dev in devices:
            if dev.unit_id in seen:
                raise DuplicateUnitIdError(
                    f"Duplicate unit_id {dev.unit_id}: '{dev.name}' and '{seen[dev.unit_id]}'"
                )
            seen[dev.unit_id] = dev.name
