"""pymodbus 기반 Modbus TCP 서버"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Optional

from pymodbus.datastore import ModbusDeviceContext, ModbusServerContext
from pymodbus.datastore.store import BaseModbusDataBlock
from pymodbus.server import StartAsyncTcpServer

from src.config_loader import ServerConfig
from src.register_store import (
    AddressOutOfRangeError,
    RegisterStore,
    RegisterType,
    UnitNotFoundError,
    WriteProtectedError,
)

from src.logger import ModbusLogEntry, ModbusLogger

logger = logging.getLogger(__name__)


class _StoreDataBlock(BaseModbusDataBlock):
    """RegisterStore를 pymodbus DataBlock 인터페이스에 연결 (동기 호출)"""

    def __init__(
        self,
        store: RegisterStore,
        unit_id: int,
        reg_type: RegisterType,
        modbus_logger: ModbusLogger,
    ):
        super().__init__()
        self._store = store
        self._unit_id = unit_id
        self._reg_type = reg_type
        self._modbus_logger = modbus_logger

    def validate(self, address: int, count: int = 1) -> bool:  # type: ignore[override]
        addr = address - 1
        try:
            self._store.read_sync(self._unit_id, self._reg_type, addr, count)
            return True
        except (AddressOutOfRangeError, UnitNotFoundError):
            return False
        except Exception:
            return False

    # FC 코드: holding=3, input=4, coil=1, discrete=2 (read) / holding=16, coil=15 (write)
    _READ_FC = {
        RegisterType.HOLDING: 3,
        RegisterType.INPUT: 4,
        RegisterType.COIL: 1,
        RegisterType.DISCRETE: 2,
    }
    _WRITE_FC = {
        RegisterType.HOLDING: 16,
        RegisterType.COIL: 15,
    }

    def getValues(self, address: int, count: int = 1) -> list:  # type: ignore[override]
        addr = address - 1
        try:
            values = self._store.read_sync(self._unit_id, self._reg_type, addr, count)
            self._modbus_logger.log_sync(ModbusLogEntry(
                timestamp=ModbusLogger.now_iso(),
                direction="request",
                unit_id=self._unit_id,
                function_code=self._READ_FC.get(self._reg_type, 3),
                address=addr,
                count=count,
                data=values,
            ))
            return values
        except Exception as e:
            logger.warning("getValues error unit=%d type=%s addr=%d: %s", self._unit_id, self._reg_type, addr, e)
            return [0] * count

    def setValues(self, address: int, values: list) -> None:  # type: ignore[override]
        addr = address - 1
        try:
            self._store.write_sync(self._unit_id, self._reg_type, addr, values)
            self._modbus_logger.log_sync(ModbusLogEntry(
                timestamp=ModbusLogger.now_iso(),
                direction="request",
                unit_id=self._unit_id,
                function_code=self._WRITE_FC.get(self._reg_type, 16),
                address=addr,
                count=len(values),
                data=list(values),
            ))
        except WriteProtectedError:
            logger.debug("Write to read-only register unit=%d addr=%d blocked", self._unit_id, addr)
        except Exception as e:
            logger.warning("setValues error unit=%d addr=%d: %s", self._unit_id, addr, e)


class ModbusServer:
    def __init__(
        self,
        config: ServerConfig,
        store: RegisterStore,
        modbus_logger: ModbusLogger,
    ):
        self._config = config
        self._store = store
        self._modbus_logger = modbus_logger
        self._server_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        slaves: dict = {}

        for unit_id in self._store.unit_ids:
            context = ModbusDeviceContext(
                di=_StoreDataBlock(self._store, unit_id, RegisterType.DISCRETE, self._modbus_logger),
                co=_StoreDataBlock(self._store, unit_id, RegisterType.COIL, self._modbus_logger),
                hr=_StoreDataBlock(self._store, unit_id, RegisterType.HOLDING, self._modbus_logger),
                ir=_StoreDataBlock(self._store, unit_id, RegisterType.INPUT, self._modbus_logger),
            )
            slaves[unit_id] = context

        server_context = ModbusServerContext(devices=slaves, single=False)

        logging.getLogger("pymodbus").setLevel(
            logging.DEBUG if self._config.log_level == "DEBUG" else logging.WARNING
        )

        logger.info(
            "Starting Modbus TCP server on %s:%d (units: %s)",
            self._config.host,
            self._config.port,
            list(self._store.unit_ids),
        )

        await StartAsyncTcpServer(
            context=server_context,
            address=(self._config.host, self._config.port),
        )

    async def stop(self) -> None:
        if self._server_task and not self._server_task.done():
            self._server_task.cancel()
