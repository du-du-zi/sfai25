"""엔트리포인트 — 모든 컴포넌트 초기화 및 실행"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

import uvicorn

# 프로젝트 루트를 sys.path에 추가 (Docker 환경에서 src/ 기준)
ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_loader import AppConfig, ConfigLoader
from src.logger import ModbusLogger
from src.modbus_server import ModbusServer
from src.register_store import RegisterStore
from src.simulation import SimulationEngine
from src.web.app import create_app


def setup_logging(log_level: str) -> None:
    level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # pymodbus 로그 억제 (DEBUG 외)
    if level > logging.DEBUG:
        logging.getLogger("pymodbus").setLevel(logging.WARNING)


async def main() -> None:
    config_dir = Path(os.environ.get("CONFIG_DIR", "config"))
    loader = ConfigLoader(config_dir)

    try:
        config: AppConfig = loader.load()
    except Exception as e:
        print(f"[ERROR] Failed to load config: {e}", file=sys.stderr)
        sys.exit(1)

    setup_logging(config.server.log_level)
    log = logging.getLogger("main")
    log.info("Loaded %d device(s): %s", len(config.devices), [d.name for d in config.devices])

    # 공유 컴포넌트 초기화
    store = RegisterStore(config.devices)
    modbus_logger = ModbusLogger(config.logging.max_log_entries)

    # Modbus 서버
    modbus_server = ModbusServer(config.server, store, modbus_logger)

    # 시뮬레이션 엔진
    sim_engine = SimulationEngine(config.simulation, store, config.devices)

    tasks = []

    # Modbus TCP 서버 시작 (백그라운드)
    modbus_task = asyncio.create_task(
        modbus_server.start(),
        name="modbus-server",
    )
    tasks.append(modbus_task)

    # 시뮬레이션 엔진 시작
    await sim_engine.start()

    # 웹 대시보드 시작
    if config.web.enabled:
        app = create_app(store, modbus_logger, sim_engine, config.devices)
        uvi_config = uvicorn.Config(
            app,
            host=config.web.host,
            port=config.web.port,
            log_level=config.server.log_level.lower(),
        )
        server = uvicorn.Server(uvi_config)
        log.info("Starting web dashboard on http://%s:%d", config.web.host, config.web.port)
        web_task = asyncio.create_task(server.serve(), name="web-server")
        tasks.append(web_task)

    log.info(
        "Modbus TCP listening on %s:%d",
        config.server.host,
        config.server.port,
    )

    # SIGINT/SIGTERM 처리
    stop_event = asyncio.Event()

    def _shutdown(*_):
        log.info("Shutdown signal received")
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, _shutdown)

    # 종료 대기
    await stop_event.wait()
    log.info("Stopping...")
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    log.info("Bye.")


if __name__ == "__main__":
    asyncio.run(main())
