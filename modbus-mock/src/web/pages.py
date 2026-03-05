"""HTML 페이지 라우터"""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    templates = request.app.state.templates
    devices = request.app.state.devices_meta
    return templates.TemplateResponse(
        "dashboard.html",
        {"request": request, "devices": devices},
    )
