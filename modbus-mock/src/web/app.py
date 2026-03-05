"""FastAPI 앱 팩토리"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from src.logger import ModbusLogger
from src.register_store import RegisterStore
from src.simulation import SimulationEngine

TEMPLATES_DIR = Path(__file__).parent / "templates"


def create_app(
    store: RegisterStore,
    modbus_logger: ModbusLogger,
    sim_engine: SimulationEngine,
    devices_meta: list,
) -> FastAPI:
    app = FastAPI(title="Modbus Mock Server", version="1.0.0")

    # 의존성 주입용 앱 상태
    app.state.store = store
    app.state.modbus_logger = modbus_logger
    app.state.sim_engine = sim_engine
    app.state.devices_meta = devices_meta  # List[DeviceConfig]

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    app.state.templates = templates

    # 라우터 등록
    from src.web.api import router as api_router
    from src.web.websocket import router as ws_router
    from src.web.pages import router as pages_router

    app.include_router(api_router, prefix="/api")
    app.include_router(ws_router)
    app.include_router(pages_router)

    return app
