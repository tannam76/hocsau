"""Điểm vào FastAPI của TrafficMind: ``uvicorn backend.main:app``.

Module này chỉ lắp ráp ứng dụng. Logic nằm ở:
- ``config`` / ``security`` / ``schemas``: cấu hình, xác thực, mô hình request
- ``routes/*``: các nhóm API
- ``services/*``: hàng đợi job, phiên live (camera IP, webcam)
- ``vision/*``: model YOLO, luật giao thông, pipeline xử lý khung hình dùng chung
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import LOCAL_UI_ORIGINS, PROJECT_ROOT, get_storage, settings, validate_deployment_security, windows_dpi_error
from .gradio_app import mount_gradio
from .routes import auth as auth_routes
from .routes import cameras, screen, system, training, videos
from .schemas import frame_exceeds_limits
from .services.live import close_all_live_sessions
from .services.maintenance import apply_retention_policy
from .storage import SQLiteStorage

logger = logging.getLogger("trafficmind")

# Tên cũ giữ lại cho script/test hiện có.
_frame_exceeds_limits = frame_exceeds_limits
__all__ = ["app", "create_app", "initialize_storage", "validate_deployment_security", "SQLiteStorage", "settings"]


def initialize_storage():
    storage = get_storage()
    storage.initialize()
    storage.reconcile_interrupted_jobs()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_deployment_security()
    initialize_storage()
    apply_retention_policy()
    if windows_dpi_error():
        logger.warning(windows_dpi_error())
    yield
    screen.stop_active_capture()
    close_all_live_sessions()


def create_app() -> FastAPI:
    application = FastAPI(title="TrafficMind API", version="0.2.0", lifespan=lifespan)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=sorted(LOCAL_UI_ORIGINS),
        allow_credentials=True,  # cookie phiên khi giao diện chạy ở origin khác
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["*"],
        expose_headers=[
            "X-Vehicle-Count",
            "X-Generated-At",
            "X-Track-Count",
            "X-Fps",
            "X-Violation-Count",
            "X-Capture-Width",
            "X-Capture-Height",
            "X-Monitor-Left",
            "X-Monitor-Top",
        ],
    )
    application.include_router(system.public_router)
    application.include_router(auth_routes.router)
    for module in (system, cameras, videos, training, screen):
        application.include_router(module.router)
    application.include_router(screen.ws_router)

    application = mount_gradio(application)

    frontend_dist = PROJECT_ROOT / "dist"
    if frontend_dist.is_dir():
        application.mount("/", StaticFiles(directory=frontend_dist, html=True), name="trafficmind-dashboard")
    return application


app = create_app()
