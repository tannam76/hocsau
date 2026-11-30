"""Cấu hình chung của backend: đường dẫn, giới hạn, origin giao diện, chính sách token.

Không có tác dụng phụ nặng khi import: DB, DPI và kiểm tra token chạy lúc khởi động app.
"""
import ctypes
import functools
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent

MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_SCREEN_FRAME_BYTES = 8 * 1024 * 1024
MAX_WEBCAM_FRAME_BYTES = 10 * 1024 * 1024
MAX_FRAME_PIXELS = 12_000_000
MAX_FRAME_DIMENSION = 8192
SCREEN_TRACK_GAP_RESET_SECONDS = 5.0
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}
CAMERA_ID_PATTERN = r"^[A-Za-z0-9._:-]+$"


@dataclass
class Settings:
    uploads_dir: Path
    database_path: Path
    datasets_dir: Path
    training_dir: Path

    @classmethod
    def from_env(cls) -> "Settings":
        uploads_dir = Path(os.getenv("TRAFFIC_UPLOADS_DIR", str(PROJECT_ROOT / "uploads"))).resolve()
        return cls(
            uploads_dir=uploads_dir,
            database_path=uploads_dir / "trafficmind.sqlite3",
            datasets_dir=Path(os.getenv("TRAFFIC_DATASETS_DIR", str(PROJECT_ROOT / "datasets"))).resolve(),
            training_dir=Path(os.getenv("TRAFFIC_TRAINING_DIR", str(PROJECT_ROOT / "runs" / "train"))).resolve(),
        )


# Một đối tượng dùng chung; test có thể đổi settings.database_path / uploads_dir.
settings = Settings.from_env()


def get_storage():
    from .storage import SQLiteStorage

    return SQLiteStorage(settings.database_path)


def configure_windows_dpi_awareness():
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)

        def current_awareness():
            get_context = user32.GetThreadDpiAwarenessContext
            get_context.restype = ctypes.c_void_p
            get_awareness = user32.GetAwarenessFromDpiAwarenessContext
            get_awareness.argtypes = [ctypes.c_void_p]
            get_awareness.restype = ctypes.c_int
            return get_awareness(get_context())

        try:
            set_context = user32.SetProcessDpiAwarenessContext
            set_context.argtypes = [ctypes.c_void_p]
            set_context.restype = ctypes.c_bool
            if set_context(ctypes.c_void_p(-4)) or current_awareness() == 2:
                return None
        except AttributeError:
            pass

        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        set_awareness = shcore.SetProcessDpiAwareness
        set_awareness.argtypes = [ctypes.c_int]
        set_awareness.restype = ctypes.c_long
        if set_awareness(2) == 0 or current_awareness() == 2:
            return None
        return "Không bật được Per-Monitor DPI Awareness; hãy khởi động lại backend trong desktop session."
    except (AttributeError, OSError) as error:
        return f"Không xác định được tọa độ màn hình vật lý trên Windows: {error}"



@functools.cache
def windows_dpi_error() -> str | None:
    """Bật Per-Monitor DPI Awareness một lần; trả về thông báo lỗi nếu thất bại."""
    return configure_windows_dpi_awareness()


def configured_ui_origins():
    configured = os.getenv("TRAFFIC_UI_ORIGINS")
    if not configured:
        return {
            f"http://{host}:{port}"
            for host in ("localhost", "127.0.0.1")
            for port in range(5173, 5180)
        }
    origins = set()
    for candidate in configured.split(","):
        candidate = candidate.strip().rstrip("/")
        parsed = urlparse(candidate)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise RuntimeError("TRAFFIC_UI_ORIGINS cần là danh sách origin HTTP(S) phân tách bằng dấu phẩy.")
        origins.add(candidate)
    if not origins:
        raise RuntimeError("TRAFFIC_UI_ORIGINS không được để trống.")
    return origins



LOCAL_UI_ORIGINS = configured_ui_origins()


def validate_deployment_security() -> None:
    """TRAFFIC_REQUIRE_AUTH=1 (hoặc tên cũ TRAFFIC_REQUIRE_API_TOKEN=1): không chạy khi chưa
    cấu hình cách xác thực nào, thay vì chạy ở chế độ mở."""
    truthy = {"1", "true", "yes", "on"}
    require_auth = (
        os.getenv("TRAFFIC_REQUIRE_AUTH", "").strip().lower() in truthy
        or os.getenv("TRAFFIC_REQUIRE_API_TOKEN", "").strip().lower() in truthy
    )
    has_token = bool(os.getenv("TRAFFIC_API_TOKEN", "").strip())
    has_password = bool(
        os.getenv("TRAFFIC_ADMIN_PASSWORD_HASH", "").strip() or os.getenv("TRAFFIC_ADMIN_PASSWORD", "")
    )
    if require_auth and not (has_token or has_password):
        raise RuntimeError(
            "TRAFFIC_REQUIRE_API_TOKEN=1 requires TRAFFIC_API_TOKEN to be configured "
            "(hoặc đặt TRAFFIC_ADMIN_PASSWORD_HASH để đăng nhập bằng mật khẩu)."
        )
    if has_password and not os.getenv("TRAFFIC_SESSION_SECRET"):
        import logging

        logging.getLogger("trafficmind").warning(
            "Chưa đặt TRAFFIC_SESSION_SECRET: phiên đăng nhập sẽ mất khi khởi động lại backend."
        )
