from datetime import datetime
from contextlib import closing
from importlib.util import find_spec
import asyncio
import ctypes
import json
import ipaddress
import os
from pathlib import Path
import shutil
import sqlite3
from typing import Literal
from threading import Event, Lock, Thread
import time
from uuid import UUID, uuid4
from urllib.parse import urlparse

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from .analysis import LiveTrafficAnalyzer, analyze_video, validate_direction_zones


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


WINDOWS_DPI_ERROR = configure_windows_dpi_awareness()

app = FastAPI(title="TrafficMind API", version="0.1.0")
LOCAL_UI_ORIGINS = {
    f"http://{host}:{port}"
    for host in ("localhost", "127.0.0.1")
    for port in range(5173, 5180)
}
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(LOCAL_UI_ORIGINS),
    allow_methods=["GET", "POST"],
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

UPLOADS_DIR = Path(__file__).resolve().parent.parent / "uploads"
DATABASE_PATH = UPLOADS_DIR / "trafficmind.sqlite3"
DATASETS_DIR = Path(os.getenv("TRAFFIC_DATASETS_DIR", str(Path(__file__).resolve().parent.parent / "datasets"))).resolve()
TRAINING_DIR = Path(os.getenv("TRAFFIC_TRAINING_DIR", str(Path(__file__).resolve().parent.parent / "runs" / "train"))).resolve()
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_SCREEN_FRAME_BYTES = 8 * 1024 * 1024
SCREEN_TRACK_GAP_RESET_SECONDS = 5.0
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}
ANALYSIS_JOBS: dict[str, dict] = {}
ANALYSIS_LOCK = Lock()
TRAINING_JOBS: dict[str, dict] = {}
LIVE_MODEL = None
LIVE_MODEL_LOCK = Lock()
LIVE_ANALYZERS: dict[str, tuple[str, LiveTrafficAnalyzer, Lock]] = {}
LIVE_ANALYZERS_LOCK = Lock()
LIVE_CAMERA_CAPTURE = None
LIVE_CAMERA_CAPTURE_LOCK = Lock()
LIVE_CAMERA_ID = "camera-01"
LIVE_CAMERA_ZONES = []
LIVE_CAMERA_LIGHT_ROI = None
SCREEN_CAPTURE_LOCK = Lock()
SCREEN_CAPTURE_THREAD = None
SCREEN_CAPTURE_WEBSOCKET = None
SCREEN_CAPTURE_STATE = {
    "session_id": None,
    "status": "stopped",
    "monitor_index": None,
    "capture_region": None,
    "capture_visible": False,
    "region_revision": 0,
    "latest_frame": None,
    "vehicle_count": 0,
    "track_count": 0,
    "vehicles_crossed": 0,
    "violation_count": 0,
    "fps": 0.0,
    "inference_device": None,
    "events": [],
    "error": None,
}
SCREEN_CAPTURE_STOP_EVENT = None


def _validate_light_roi_value(value):
    if value is not None and (
        any(not isinstance(coordinate, (int, float)) or not 0 <= coordinate <= 1 for coordinate in value)
        or value[0] >= value[2]
        or value[1] >= value[3]
    ):
        raise ValueError("Vùng đèn cần tọa độ chuẩn hóa [x1,y1,x2,y2] tăng dần trong khoảng 0..1.")
    return value


class AnalysisRequest(BaseModel):
    camera_id: str = Field(default="camera-01", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    allowed_direction: Literal["down", "up", "left", "right"] = "down"
    line_position: float = Field(default=0.6, ge=0.1, le=0.9)
    light_roi: list[float] | None = Field(default=None, min_length=4, max_length=4)
    direction_zones: list[dict] | None = None

    @field_validator("light_roi")
    @classmethod
    def validate_light_roi(cls, value):
        return _validate_light_roi_value(value)

    @field_validator("direction_zones")
    @classmethod
    def validate_zones(cls, value):
        return validate_direction_zones(value) if value is not None else None


class CameraConfigRequest(BaseModel):
    camera_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    direction_zones: list[dict] = Field(default_factory=list)
    light_roi: list[float] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("direction_zones")
    @classmethod
    def validate_zones(cls, value):
        return validate_direction_zones(value)

    @field_validator("light_roi")
    @classmethod
    def validate_light_roi(cls, value):
        return _validate_light_roi_value(value)


class CameraConnectRequest(BaseModel):
    source_url: str = Field(min_length=8, max_length=2048)
    camera_id: str = Field(default="camera-01", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    direction_zones: list[dict] | None = None
    light_roi: list[float] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("direction_zones")
    @classmethod
    def validate_zones(cls, value):
        return validate_direction_zones(value) if value is not None else None

    @field_validator("light_roi")
    @classmethod
    def validate_light_roi(cls, value):
        return _validate_light_roi_value(value)


class ScreenCaptureRequest(BaseModel):
    camera_id: str = Field(default="camera-01", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    monitor_index: int = Field(ge=1)
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(ge=64)
    height: int = Field(ge=64)
    allowed_direction: Literal["down", "up", "left", "right"] = "down"
    line_position: float = Field(default=0.6, ge=0.1, le=0.9)
    direction_zones: list[dict] | None = None
    light_roi: list[float] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("direction_zones")
    @classmethod
    def validate_zones(cls, value):
        return validate_direction_zones(value) if value is not None else None

    @field_validator("light_roi")
    @classmethod
    def validate_light_roi(cls, value):
        return _validate_light_roi_value(value)


class ScreenCaptureRegionUpdate(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=1)
    monitor_index: int = Field(ge=1)
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(ge=64)
    height: int = Field(ge=64)
    visible: bool


class ScreenCaptureStopRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


class TrainingRequest(BaseModel):
    data_yaml: str = Field(min_length=1, max_length=512)
    epochs: int = Field(default=50, ge=1, le=500)
    image_size: int = Field(default=640, ge=64, le=1280)


def initialize_storage():
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS analysis_runs (
                    job_id TEXT PRIMARY KEY,
                    video_id TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    result_json TEXT NOT NULL
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS uploaded_videos (
                    video_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS camera_configs (
                    camera_id TEXT PRIMARY KEY,
                    direction_zones_json TEXT NOT NULL,
                    light_roi_json TEXT,
                    updated_at TEXT NOT NULL
                )"""
            )


def load_analysis_runs():
    initialize_storage()
    with sqlite3.connect(DATABASE_PATH) as connection:
        return connection.execute(
            "SELECT job_id, source_name, created_at, result_json FROM analysis_runs ORDER BY created_at DESC"
        ).fetchall()


def load_camera_config(camera_id: str):
    initialize_storage()
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        row = connection.execute(
            "SELECT direction_zones_json, light_roi_json, updated_at FROM camera_configs WHERE camera_id = ?",
            (camera_id,),
        ).fetchone()
    if row is None:
        return {"camera_id": camera_id, "direction_zones": [], "light_roi": None, "updated_at": None}
    return {
        "camera_id": camera_id,
        "direction_zones": json.loads(row[0]),
        "light_roi": json.loads(row[1]) if row[1] else None,
        "updated_at": row[2],
    }


def get_live_analyzer(
    camera_id: str,
    direction_zones=None,
    light_roi=None,
    allowed_direction="down",
    line_position=0.6,
):
    saved_config = load_camera_config(camera_id)
    zones = validate_direction_zones(
        direction_zones if direction_zones is not None else saved_config["direction_zones"]
    )
    signal_roi = light_roi if light_roi is not None else saved_config["light_roi"]
    signature = json.dumps(
        [zones, signal_roi, allowed_direction, line_position],
        sort_keys=True,
    )
    with LIVE_ANALYZERS_LOCK:
        cached = LIVE_ANALYZERS.get(camera_id)
        if cached is None or cached[0] != signature:
            analyzer = LiveTrafficAnalyzer(
                allowed_direction,
                line_position,
                direction_zones=zones,
                light_roi=signal_roi,
            )
            LIVE_ANALYZERS[camera_id] = (signature, analyzer, Lock())
        return LIVE_ANALYZERS[camera_id][1], LIVE_ANALYZERS[camera_id][2]


initialize_storage()


def find_video(video_id: str) -> Path | None:
    try:
        normalized_id = str(UUID(video_id))
    except ValueError:
        return None
    for extension in VIDEO_EXTENSIONS:
        candidate = UPLOADS_DIR / f"{normalized_id}{extension}"
        if candidate.is_file():
            return candidate
    return None


def run_analysis_job(job_id: str, video_id: str, source_path: Path, request: AnalysisRequest):
    with ANALYSIS_LOCK:
        ANALYSIS_JOBS[job_id]["status"] = "running"
        try:
            output_path = UPLOADS_DIR / f"{video_id}-annotated.mp4"

            def update_progress(progress: int):
                ANALYSIS_JOBS[job_id]["progress"] = progress

            saved_config = load_camera_config(request.camera_id)
            direction_zones = (
                request.direction_zones
                if request.direction_zones is not None
                else saved_config["direction_zones"]
            )
            light_roi = request.light_roi if request.light_roi is not None else saved_config["light_roi"]
            analysis_config = {
                "camera_id": request.camera_id,
                "direction_zones": direction_zones,
            }
            if light_roi is not None:
                analysis_config["light_roi"] = light_roi
            result = analyze_video(
                source_path,
                output_path,
                request.allowed_direction,
                request.line_position,
                update_progress,
                config=analysis_config,
            )
            result["camera_id"] = request.camera_id
            with sqlite3.connect(DATABASE_PATH) as connection:
                row = connection.execute(
                    "SELECT filename FROM uploaded_videos WHERE video_id = ?", (video_id,)
                ).fetchone()
                source_name = row[0] if row else source_path.name
                created_at = datetime.now().isoformat(timespec="seconds")
                connection.execute(
                    """INSERT OR REPLACE INTO analysis_runs
                    (job_id, video_id, source_name, created_at, result_json)
                    VALUES (?, ?, ?, ?, ?)""",
                    (job_id, video_id, source_name, created_at, json.dumps(result, ensure_ascii=False)),
                )
            ANALYSIS_JOBS[job_id].update({
                "status": "completed",
                "progress": 100,
                "result": result,
                "created_at": created_at,
                "annotated_video_url": f"/api/analysis/{job_id}/video",
            })
        except Exception as error:
            ANALYSIS_JOBS[job_id].update({"status": "failed", "error": str(error)[:500]})


def run_training_job(job_id: str, data_yaml: Path, request: TrainingRequest):
    TRAINING_JOBS[job_id]["status"] = "running"
    try:
        with ANALYSIS_LOCK:
            from ultralytics import YOLO

            model_name = os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt")
            model = YOLO(model_name)
            output_dir = TRAINING_DIR / job_id
            model.train(
                data=str(data_yaml),
                epochs=request.epochs,
                imgsz=request.image_size,
                project=str(output_dir.parent),
                name=output_dir.name,
                exist_ok=True,
            )
            best_weights = output_dir / "weights" / "best.pt"
            if not best_weights.is_file():
                raise RuntimeError("Huấn luyện kết thúc nhưng không tạo được weights best.pt.")
            TRAINING_JOBS[job_id].update({
                "status": "completed",
                "weights_path": str(best_weights),
            })
    except Exception as error:
        TRAINING_JOBS[job_id].update({"status": "failed", "error": str(error)[:500]})


@app.get("/api/health")
def health():
    ai_available = find_spec("ultralytics") is not None
    project_dir = Path(__file__).resolve().parent.parent

    def configured_model_exists(variable: str) -> bool:
        value = os.getenv(variable)
        if not value:
            return False
        path = Path(value)
        return (path if path.is_absolute() else project_dir / path).is_file()

    tesseract_path = os.getenv("TESSERACT_CMD", "tesseract")
    tesseract_available = Path(tesseract_path).is_file() or shutil.which(tesseract_path) is not None
    return {
        "status": "ok",
        "mode": "local-ai" if ai_available else "unavailable",
        "ai_enabled": ai_available,
        "model": os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt") if ai_available else None,
        "features": {
            "vehicle_detection": ai_available,
            "bytetrack": ai_available,
            "screen_capture": (
                ai_available
                and find_spec("mss") is not None
                and WINDOWS_DPI_ERROR is None
            ),
            "helmet_detection": ai_available and configured_model_exists("TRAFFIC_HELMET_MODEL"),
            "license_plate_recognition": (
                ai_available
                and configured_model_exists("TRAFFIC_PLATE_MODEL")
                and find_spec("pytesseract") is not None
                and tesseract_available
            ),
            "red_light_detection": bool(os.getenv("TRAFFIC_LIGHT_ROI")),
            "lane_rules": bool(os.getenv("TRAFFIC_LANE_ZONES")),
            "excel_report": find_spec("openpyxl") is not None,
            "gradio": find_spec("gradio") is not None,
            "model_training": ai_available,
        },
    }


@app.get("/api/camera/config")
def get_camera_config(camera_id: str = Query(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")):
    return load_camera_config(camera_id)


@app.put("/api/camera/config")
def save_camera_config(request: CameraConfigRequest):
    updated_at = datetime.now().isoformat(timespec="seconds")
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute(
                """INSERT INTO camera_configs
                (camera_id, direction_zones_json, light_roi_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(camera_id) DO UPDATE SET
                    direction_zones_json = excluded.direction_zones_json,
                    light_roi_json = excluded.light_roi_json,
                    updated_at = excluded.updated_at""",
                (
                    request.camera_id,
                    json.dumps(request.direction_zones, ensure_ascii=False),
                    json.dumps(request.light_roi) if request.light_roi is not None else None,
                    updated_at,
                ),
            )
    with LIVE_ANALYZERS_LOCK:
        LIVE_ANALYZERS.pop(request.camera_id, None)
    return load_camera_config(request.camera_id)


def detect_vehicles(image):
    global LIVE_MODEL
    with LIVE_MODEL_LOCK:
        if LIVE_MODEL is None:
            from ultralytics import YOLO

            model_name = os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt")
            LIVE_MODEL = YOLO(model_name)
        result = LIVE_MODEL.track(
            image,
            persist=True,
            tracker="bytetrack.yaml",
            classes=[2, 3, 5, 7],
            conf=0.3,
            imgsz=640,
            verbose=False,
        )[0]

    names = {2: "Ô tô", 3: "Xe máy", 5: "Xe buýt", 7: "Xe tải"}
    detections = []
    boxes = result.boxes
    if boxes is not None:
        coordinates = boxes.xyxy.int().cpu().tolist()
        class_ids = boxes.cls.int().cpu().tolist()
        confidences = boxes.conf.cpu().tolist()
        track_ids = boxes.id.int().cpu().tolist() if boxes.id is not None else [-1] * len(coordinates)
        for box, track_id, class_id, confidence in zip(coordinates, track_ids, class_ids, confidences):
            detections.append({
                "x1": box[0],
                "y1": box[1],
                "x2": box[2],
                "y2": box[3],
                "track_id": track_id,
                "vehicle": names.get(class_id, "Phương tiện"),
                "confidence": round(confidence, 3),
            })
    return detections


@app.post("/api/camera/connect")
def connect_camera(request: CameraConnectRequest):
    global LIVE_CAMERA_CAPTURE, LIVE_CAMERA_ID, LIVE_CAMERA_ZONES, LIVE_CAMERA_LIGHT_ROI
    parsed_url = urlparse(request.source_url)
    if parsed_url.scheme not in {"rtsp", "rtsps", "http", "https"} or not parsed_url.hostname:
        raise HTTPException(status_code=422, detail="Nhập URL RTSP/HTTP hợp lệ của camera.")
    try:
        import cv2
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"OpenCV chưa sẵn sàng: {error}")

    capture = cv2.VideoCapture(
        request.source_url,
        cv2.CAP_FFMPEG,
        [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000],
    )
    if not capture.isOpened():
        capture.release()
        raise HTTPException(status_code=502, detail="Không thể mở luồng camera. Kiểm tra URL, thông tin đăng nhập và kết nối mạng.")

    ok, _ = capture.read()
    if not ok:
        capture.release()
        raise HTTPException(status_code=502, detail="Đã mở URL nhưng chưa nhận được khung hình từ camera.")

    with LIVE_CAMERA_CAPTURE_LOCK:
        if LIVE_CAMERA_CAPTURE is not None:
            LIVE_CAMERA_CAPTURE.release()
        LIVE_CAMERA_CAPTURE = capture
        LIVE_CAMERA_ID = request.camera_id
        LIVE_CAMERA_ZONES = request.direction_zones
        LIVE_CAMERA_LIGHT_ROI = request.light_roi
    with LIVE_ANALYZERS_LOCK:
        LIVE_ANALYZERS.pop(request.camera_id, None)
    return {"connected": True, "message": "Đã kết nối luồng camera.", "source_type": "video"}


@app.post("/api/camera/disconnect")
def disconnect_camera():
    global LIVE_CAMERA_CAPTURE
    with LIVE_CAMERA_CAPTURE_LOCK:
        if LIVE_CAMERA_CAPTURE is not None:
            LIVE_CAMERA_CAPTURE.release()
            LIVE_CAMERA_CAPTURE = None
    with LIVE_ANALYZERS_LOCK:
        LIVE_ANALYZERS.pop(LIVE_CAMERA_ID, None)
    return {"connected": False}


@app.get("/api/camera/frame")
def get_camera_frame():
    with LIVE_CAMERA_CAPTURE_LOCK:
        if LIVE_CAMERA_CAPTURE is None:
            raise HTTPException(status_code=409, detail="Chưa kết nối camera.")
        ok, image = LIVE_CAMERA_CAPTURE.read()
    if not ok:
        raise HTTPException(status_code=502, detail="Mất tín hiệu camera hoặc không thể đọc khung hình.")

    try:
        import cv2
        analyzer, analyzer_lock = get_live_analyzer(
            LIVE_CAMERA_ID,
            LIVE_CAMERA_ZONES,
            LIVE_CAMERA_LIGHT_ROI,
        )
        with analyzer_lock:
            image, metrics = analyzer.process_frame(image)
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 78])
        if not ok:
            raise HTTPException(status_code=500, detail="Không thể mã hóa khung hình camera.")
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Không thể phân tích khung hình camera: {error}")

    return Response(
        content=encoded.tobytes(),
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Vehicle-Count": str(metrics["vehicle_count"]),
            "X-Track-Count": str(metrics["track_count"]),
            "X-Fps": str(metrics["fps"]),
            "X-Violation-Count": str(metrics["violation_count"]),
            "X-Generated-At": datetime.now().isoformat(timespec="seconds"),
        },
    )


def run_screen_capture(session_id: str, region: dict, request: ScreenCaptureRequest, stop_event: Event):
    try:
        import cv2
        import mss
        import numpy as np

        saved_config = load_camera_config(request.camera_id)
        zones = (
            request.direction_zones
            if request.direction_zones is not None
            else saved_config["direction_zones"]
        )
        light_roi = request.light_roi if request.light_roi is not None else saved_config["light_roi"]
        analyzer = LiveTrafficAnalyzer(
            request.allowed_direction,
            request.line_position,
            direction_zones=zones,
            light_roi=light_roi,
        )
        last_frame_received_at = None
        with mss.mss() as capture:
            while not stop_event.is_set():
                with SCREEN_CAPTURE_LOCK:
                    if SCREEN_CAPTURE_STATE["session_id"] != session_id:
                        return
                    if not SCREEN_CAPTURE_STATE["capture_visible"]:
                        capture_region = None
                        region_revision = SCREEN_CAPTURE_STATE["region_revision"]
                    else:
                        capture_region = dict(SCREEN_CAPTURE_STATE["capture_region"] or region)
                        region_revision = SCREEN_CAPTURE_STATE["region_revision"]
                if capture_region is None:
                    stop_event.wait(0.05)
                    continue
                frame_started = time.perf_counter()
                received_at = time.perf_counter()
                if (
                    last_frame_received_at is not None
                    and received_at - last_frame_received_at > SCREEN_TRACK_GAP_RESET_SECONDS
                ):
                    analyzer.reset_tracking()
                last_frame_received_at = received_at
                screenshot = np.asarray(capture.grab(capture_region))
                frame = cv2.cvtColor(screenshot, cv2.COLOR_BGRA2BGR)
                annotated, metrics = analyzer.process_frame(frame)
                ok, encoded = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 78])
                if not ok:
                    raise RuntimeError("Không thể mã hóa khung hình Screen Capture.")
                with SCREEN_CAPTURE_LOCK:
                    if SCREEN_CAPTURE_STATE["session_id"] != session_id:
                        return
                    if (
                        region_revision != SCREEN_CAPTURE_STATE["region_revision"]
                        or not SCREEN_CAPTURE_STATE["capture_visible"]
                    ):
                        continue
                    SCREEN_CAPTURE_STATE.update(metrics)
                    SCREEN_CAPTURE_STATE["latest_frame"] = encoded.tobytes()
                    SCREEN_CAPTURE_STATE["error"] = None
                stop_event.wait(max(0.0, (1 / 30) - (time.perf_counter() - frame_started)))
    except Exception as error:
        with SCREEN_CAPTURE_LOCK:
            if SCREEN_CAPTURE_STATE["session_id"] == session_id:
                SCREEN_CAPTURE_STATE.update({"status": "failed", "error": str(error)[:500]})
    finally:
        with SCREEN_CAPTURE_LOCK:
            if SCREEN_CAPTURE_STATE["session_id"] == session_id and SCREEN_CAPTURE_STATE["status"] != "failed":
                SCREEN_CAPTURE_STATE["status"] = "stopped"


def require_local_screen_client(request: Request | WebSocket):
    origin = request.headers.get("origin")
    fetch_site = request.headers.get("sec-fetch-site")
    if (origin is not None and origin not in LOCAL_UI_ORIGINS) or (
        fetch_site == "cross-site" and origin not in LOCAL_UI_ORIGINS
    ):
        raise HTTPException(status_code=403, detail="Screen Capture API chỉ cho phép giao diện cục bộ đã cấu hình.")
    client = request.client
    try:
        address = ipaddress.ip_address(client.host) if client is not None else None
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
    except ValueError:
        address = None
    if address is None or not address.is_loopback:
        raise HTTPException(status_code=403, detail="Screen Capture API chỉ cho phép truy cập từ máy backend.")


def require_physical_screen_coordinates():
    if WINDOWS_DPI_ERROR:
        raise HTTPException(status_code=503, detail=WINDOWS_DPI_ERROR)


@app.get("/api/screen/monitors")
def get_screen_monitors(request: Request):
    require_local_screen_client(request)
    require_physical_screen_coordinates()
    if find_spec("mss") is None:
        raise HTTPException(status_code=503, detail="Chưa cài MSS. Cài dependency từ backend/requirements.txt.")
    try:
        import mss

        with mss.mss() as capture:
            monitors = [
                {
                    "index": index,
                    "left": monitor["left"],
                    "top": monitor["top"],
                    "width": monitor["width"],
                    "height": monitor["height"],
                }
                for index, monitor in enumerate(capture.monitors[1:], start=1)
            ]
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Không thể lấy danh sách màn hình: {error}") from error
    return {"monitors": monitors}


@app.get("/api/screen/snapshot")
def get_screen_snapshot(
    request: Request,
    monitor_index: int = Query(ge=1),
):
    require_local_screen_client(request)
    require_physical_screen_coordinates()
    if find_spec("mss") is None:
        raise HTTPException(status_code=503, detail="Chưa cài MSS. Cài dependency từ backend/requirements.txt.")
    try:
        import cv2
        import mss
        import numpy as np

        with mss.mss() as capture:
            if monitor_index >= len(capture.monitors):
                raise HTTPException(status_code=422, detail="Màn hình đã chọn không còn khả dụng.")
            monitor = capture.monitors[monitor_index]
            image = np.asarray(capture.grab(monitor))
        frame = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
        ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            raise HTTPException(status_code=500, detail="Không thể mã hóa ảnh chọn vùng.")
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Không thể chụp ảnh màn hình: {error}") from error
    height, width = frame.shape[:2]
    return Response(
        content=encoded.tobytes(),
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Capture-Width": str(width),
            "X-Capture-Height": str(height),
            "X-Monitor-Left": str(monitor["left"]),
            "X-Monitor-Top": str(monitor["top"]),
        },
    )


@app.post("/api/screen/start")
def start_screen_capture(request: ScreenCaptureRequest, http_request: Request):
    require_local_screen_client(http_request)
    require_physical_screen_coordinates()
    global SCREEN_CAPTURE_THREAD, SCREEN_CAPTURE_STOP_EVENT
    if find_spec("mss") is None:
        raise HTTPException(status_code=503, detail="Chưa cài MSS. Cài dependency từ backend/requirements.txt.")
    if find_spec("ultralytics") is None:
        raise HTTPException(status_code=503, detail="Chưa cài Ultralytics trong môi trường backend.")
    try:
        import mss

        with mss.mss() as capture:
            if request.monitor_index >= len(capture.monitors):
                raise HTTPException(status_code=422, detail="Màn hình đã chọn không còn khả dụng.")
            monitor = capture.monitors[request.monitor_index]
            if request.x + request.width > monitor["width"] or request.y + request.height > monitor["height"]:
                raise HTTPException(status_code=422, detail="Vùng chụp vượt ra ngoài màn hình đã chọn.")
            region = {
                "left": monitor["left"] + request.x,
                "top": monitor["top"] + request.y,
                "width": request.width,
                "height": request.height,
            }
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Không thể khởi tạo MSS: {error}") from error

    with SCREEN_CAPTURE_LOCK:
        if (
            SCREEN_CAPTURE_WEBSOCKET is not None
            or SCREEN_CAPTURE_THREAD is not None and SCREEN_CAPTURE_THREAD.is_alive()
            or SCREEN_CAPTURE_STATE["status"] in {"starting", "running", "stopping"}
        ):
            raise HTTPException(status_code=409, detail="Screen Capture hiện đang chạy hoặc đang dừng.")
        session_id = str(uuid4())
        stop_event = Event()
        SCREEN_CAPTURE_STOP_EVENT = stop_event
        SCREEN_CAPTURE_STATE.update({
            "session_id": session_id,
            "status": "starting",
            "monitor_index": request.monitor_index,
            "capture_region": region,
            "capture_visible": True,
            "region_revision": 0,
            "latest_frame": None,
            "vehicle_count": 0,
            "track_count": 0,
            "vehicles_crossed": 0,
            "violation_count": 0,
            "fps": 0.0,
            "inference_device": None,
            "events": [],
            "error": None,
        })
        SCREEN_CAPTURE_THREAD = Thread(
            target=run_screen_capture,
            args=(session_id, region, request, stop_event),
            daemon=True,
            name=f"screen-capture-{session_id}",
        )
        SCREEN_CAPTURE_THREAD.start()
    return {"session_id": session_id, "status": "starting"}


@app.post("/api/screen/region")
def update_screen_capture_region(
    request: ScreenCaptureRegionUpdate,
    http_request: Request,
):
    require_local_screen_client(http_request)
    require_physical_screen_coordinates()
    with SCREEN_CAPTURE_LOCK:
        if (
            SCREEN_CAPTURE_STATE["session_id"] != request.session_id
            or SCREEN_CAPTURE_STATE["status"] not in {"starting", "running"}
            or SCREEN_CAPTURE_THREAD is None
            or not SCREEN_CAPTURE_THREAD.is_alive()
        ):
            raise HTTPException(status_code=409, detail="Phiên MSS không còn hoạt động.")
        if request.revision <= SCREEN_CAPTURE_STATE["region_revision"]:
            return {
                "status": "unchanged",
                "revision": SCREEN_CAPTURE_STATE["region_revision"],
                "visible": SCREEN_CAPTURE_STATE["capture_visible"],
            }

    if not request.visible:
        with SCREEN_CAPTURE_LOCK:
            if SCREEN_CAPTURE_STATE["session_id"] != request.session_id:
                raise HTTPException(status_code=409, detail="Phiên MSS đã thay đổi.")
            if request.revision > SCREEN_CAPTURE_STATE["region_revision"]:
                SCREEN_CAPTURE_STATE["capture_visible"] = False
                SCREEN_CAPTURE_STATE["region_revision"] = request.revision
            current_revision = SCREEN_CAPTURE_STATE["region_revision"]
            visible = SCREEN_CAPTURE_STATE["capture_visible"]
        return {
            "status": "running" if visible else "paused",
            "revision": current_revision,
            "visible": visible,
        }

    if find_spec("mss") is None:
        raise HTTPException(status_code=503, detail="Chưa cài MSS. Cài dependency từ backend/requirements.txt.")
    try:
        import mss

        with mss.mss() as capture:
            if request.monitor_index >= len(capture.monitors):
                raise HTTPException(status_code=422, detail="Màn hình đã chọn không còn khả dụng.")
            monitor = capture.monitors[request.monitor_index]
            if request.x + request.width > monitor["width"] or request.y + request.height > monitor["height"]:
                with SCREEN_CAPTURE_LOCK:
                    if SCREEN_CAPTURE_STATE["session_id"] != request.session_id:
                        raise HTTPException(status_code=409, detail="Phiên MSS đã thay đổi.")
                    if request.revision > SCREEN_CAPTURE_STATE["region_revision"]:
                        SCREEN_CAPTURE_STATE["capture_visible"] = False
                        SCREEN_CAPTURE_STATE["region_revision"] = request.revision
                    current_revision = SCREEN_CAPTURE_STATE["region_revision"]
                    visible = SCREEN_CAPTURE_STATE["capture_visible"]
                return {
                    "status": "running" if visible else "paused",
                    "revision": current_revision,
                    "visible": visible,
                    "reason": None if visible else "Vùng YouTube nằm ngoài màn hình MSS đã chọn.",
                }
            region = {
                "left": monitor["left"] + request.x,
                "top": monitor["top"] + request.y,
                "width": request.width,
                "height": request.height,
            }
    except HTTPException as error:
        if error.status_code == 422:
            with SCREEN_CAPTURE_LOCK:
                if (
                    SCREEN_CAPTURE_STATE["session_id"] == request.session_id
                    and request.revision > SCREEN_CAPTURE_STATE["region_revision"]
                ):
                    SCREEN_CAPTURE_STATE["capture_visible"] = False
                    SCREEN_CAPTURE_STATE["region_revision"] = request.revision
        raise
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Không thể cập nhật vùng MSS: {error}") from error

    with SCREEN_CAPTURE_LOCK:
        if (
            SCREEN_CAPTURE_STATE["session_id"] != request.session_id
            or SCREEN_CAPTURE_STATE["status"] not in {"starting", "running"}
        ):
            raise HTTPException(status_code=409, detail="Phiên MSS đã thay đổi.")
        if request.revision > SCREEN_CAPTURE_STATE["region_revision"]:
            SCREEN_CAPTURE_STATE.update({
                "monitor_index": request.monitor_index,
                "capture_region": region,
                "capture_visible": True,
                "region_revision": request.revision,
            })
        return {
            "status": "running" if SCREEN_CAPTURE_STATE["capture_visible"] else "paused",
            "revision": SCREEN_CAPTURE_STATE["region_revision"],
            "visible": SCREEN_CAPTURE_STATE["capture_visible"],
        }


@app.websocket("/api/screen/ws")
async def screen_capture_websocket(websocket: WebSocket):
    global SCREEN_CAPTURE_WEBSOCKET
    try:
        require_local_screen_client(websocket)
    except HTTPException as error:
        await websocket.close(code=1008, reason=error.detail)
        return

    await websocket.accept()
    session_id = None
    try:
        start_message = await asyncio.wait_for(websocket.receive_json(), timeout=10)
        if not isinstance(start_message, dict) or start_message.get("type") != "start":
            await websocket.send_json({"type": "error", "error": "Phiên WebSocket cần bắt đầu bằng thông điệp start."})
            await websocket.close(code=1008)
            return
        if find_spec("ultralytics") is None:
            await websocket.send_json({"type": "error", "error": "Chưa cài Ultralytics trong môi trường backend."})
            await websocket.close(code=1011)
            return
        try:
            request = AnalysisRequest(
                camera_id=start_message.get("camera_id", "camera-01"),
                allowed_direction=start_message.get("allowed_direction", "down"),
                line_position=start_message.get("line_position", 0.6),
                direction_zones=start_message.get("direction_zones"),
                light_roi=start_message.get("light_roi"),
            )
        except ValidationError as error:
            await websocket.send_json({"type": "error", "error": str(error)})
            await websocket.close(code=1008)
            return

        with SCREEN_CAPTURE_LOCK:
            busy = (
                SCREEN_CAPTURE_WEBSOCKET is not None
                or SCREEN_CAPTURE_THREAD is not None and SCREEN_CAPTURE_THREAD.is_alive()
                or SCREEN_CAPTURE_STATE["status"] in {"starting", "running", "stopping"}
            )
            if not busy:
                session_id = str(uuid4())
                SCREEN_CAPTURE_WEBSOCKET = websocket
                SCREEN_CAPTURE_STATE.update({
                    "session_id": session_id,
                    "status": "starting",
                    "monitor_index": None,
                    "capture_region": None,
                    "capture_visible": False,
                    "region_revision": 0,
                    "latest_frame": None,
                    "vehicle_count": 0,
                    "track_count": 0,
                    "vehicles_crossed": 0,
                    "violation_count": 0,
                    "fps": 0.0,
                    "inference_device": None,
                    "events": [],
                    "error": None,
                })
        if busy:
            await websocket.send_json({"type": "error", "error": "Đã có phiên Screen Capture đang hoạt động."})
            await websocket.close(code=1013)
            return

        saved_config = load_camera_config(request.camera_id)
        direction_zones = (
            request.direction_zones
            if request.direction_zones is not None
            else saved_config["direction_zones"]
        )
        light_roi = request.light_roi if request.light_roi is not None else saved_config["light_roi"]
        analyzer = await asyncio.to_thread(
            LiveTrafficAnalyzer,
            request.allowed_direction,
            request.line_position,
            direction_zones,
            light_roi,
        )
        import cv2
        import numpy as np

        with SCREEN_CAPTURE_LOCK:
            if (
                SCREEN_CAPTURE_STATE["session_id"] != session_id
                or SCREEN_CAPTURE_STATE["status"] in {"stopping", "stopped"}
            ):
                return
        await websocket.send_json({
            "type": "ready",
            "session_id": session_id,
            "status": "running",
        })
        last_frame_received_at = None
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("text") is not None:
                try:
                    control = json.loads(message["text"])
                except json.JSONDecodeError:
                    await websocket.send_json({"type": "error", "error": "Thông điệp điều khiển không phải JSON hợp lệ."})
                    continue
                if isinstance(control, dict) and control.get("type") == "stop":
                    break
                if isinstance(control, dict) and control.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
                continue

            frame_bytes = message.get("bytes")
            if frame_bytes is None:
                continue
            if len(frame_bytes) > MAX_SCREEN_FRAME_BYTES:
                await websocket.send_json({"type": "frame_error", "error": "Khung hình vượt quá giới hạn 8 MB."})
                continue
            frame = cv2.imdecode(np.frombuffer(frame_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is None or frame.ndim != 3 or frame.shape[0] < 64 or frame.shape[1] < 64:
                await websocket.send_json({"type": "frame_error", "error": "Khung hình JPEG không hợp lệ hoặc quá nhỏ."})
                continue

            received_at = time.perf_counter()
            tracking_reset = (
                last_frame_received_at is not None
                and received_at - last_frame_received_at > SCREEN_TRACK_GAP_RESET_SECONDS
            )
            if tracking_reset:
                await asyncio.to_thread(analyzer.reset_tracking)
            last_frame_received_at = received_at
            annotated, metrics = await asyncio.to_thread(analyzer.process_frame, frame)
            ok, encoded = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 78])
            if not ok:
                raise RuntimeError("Không thể mã hóa khung hình đã phân tích.")
            image_bytes = encoded.tobytes()
            with SCREEN_CAPTURE_LOCK:
                if (
                    SCREEN_CAPTURE_STATE["session_id"] != session_id
                    or SCREEN_CAPTURE_STATE["status"] in {"stopping", "stopped"}
                ):
                    break
                SCREEN_CAPTURE_STATE.update(metrics)
                SCREEN_CAPTURE_STATE["status"] = "running"
                SCREEN_CAPTURE_STATE["latest_frame"] = image_bytes
                SCREEN_CAPTURE_STATE["error"] = None
            await websocket.send_json({
                "type": "result",
                "metrics": metrics,
                "tracking_reset": tracking_reset,
            })
            await websocket.send_bytes(image_bytes)
    except WebSocketDisconnect:
        pass
    except asyncio.TimeoutError:
        try:
            await websocket.send_json({"type": "error", "error": "Không nhận được cấu hình khởi tạo WebSocket."})
            await websocket.close(code=1008)
        except RuntimeError:
            pass
    except Exception as error:
        if session_id is not None:
            with SCREEN_CAPTURE_LOCK:
                if (
                    SCREEN_CAPTURE_STATE["session_id"] == session_id
                    and SCREEN_CAPTURE_STATE["status"] not in {"stopping", "stopped"}
                ):
                    SCREEN_CAPTURE_STATE.update({"status": "failed", "error": str(error)[:500]})
        try:
            await websocket.send_json({"type": "error", "error": str(error)[:500]})
            await websocket.close(code=1011)
        except RuntimeError:
            pass
    finally:
        with SCREEN_CAPTURE_LOCK:
            if SCREEN_CAPTURE_WEBSOCKET is websocket:
                SCREEN_CAPTURE_WEBSOCKET = None
            if (
                session_id is not None
                and SCREEN_CAPTURE_STATE["session_id"] == session_id
                and SCREEN_CAPTURE_STATE["status"] != "failed"
            ):
                SCREEN_CAPTURE_STATE["status"] = "stopped"


@app.post("/api/screen/stop")
async def stop_screen_capture(
    request: Request,
    stop_request: ScreenCaptureStopRequest | None = None,
):
    require_local_screen_client(request)
    with SCREEN_CAPTURE_LOCK:
        if (
            stop_request is not None
            and SCREEN_CAPTURE_STATE["session_id"] != stop_request.session_id
        ):
            return {
                "status": SCREEN_CAPTURE_STATE["status"],
                "session_id": SCREEN_CAPTURE_STATE["session_id"],
            }
        thread = SCREEN_CAPTURE_THREAD
        stop_event = SCREEN_CAPTURE_STOP_EVENT
        websocket = SCREEN_CAPTURE_WEBSOCKET
        if stop_event is not None:
            stop_event.set()
        SCREEN_CAPTURE_STATE["capture_visible"] = False
        if SCREEN_CAPTURE_STATE["status"] in {"starting", "running"}:
            SCREEN_CAPTURE_STATE["status"] = "stopping"
    if websocket is not None:
        try:
            await websocket.close(code=1000)
        except RuntimeError:
            pass
        with SCREEN_CAPTURE_LOCK:
            if SCREEN_CAPTURE_STATE["status"] == "stopping":
                SCREEN_CAPTURE_STATE["status"] = "stopped"
    if thread is not None and thread.is_alive():
        await asyncio.to_thread(thread.join, 5)
    with SCREEN_CAPTURE_LOCK:
        if (thread is None or not thread.is_alive()) and websocket is None:
            SCREEN_CAPTURE_STATE["status"] = "stopped"
        elif websocket is not None and SCREEN_CAPTURE_STATE["status"] == "stopping":
            SCREEN_CAPTURE_STATE["status"] = "stopped"
        return {
            "status": SCREEN_CAPTURE_STATE["status"],
            "session_id": SCREEN_CAPTURE_STATE["session_id"],
        }


@app.get("/api/screen/status")
def get_screen_capture_status(request: Request):
    require_local_screen_client(request)
    with SCREEN_CAPTURE_LOCK:
        return {
            key: value
            for key, value in SCREEN_CAPTURE_STATE.items()
            if key != "latest_frame"
        }


@app.get("/api/screen/frame")
def get_screen_capture_frame(request: Request):
    require_local_screen_client(request)
    with SCREEN_CAPTURE_LOCK:
        state = dict(SCREEN_CAPTURE_STATE)
    if state["status"] == "failed":
        raise HTTPException(status_code=503, detail=state["error"] or "Screen Capture thất bại.")
    if state["latest_frame"] is None:
        raise HTTPException(status_code=409, detail="Screen Capture chưa có khung hình.")
    return Response(
        content=state["latest_frame"],
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Vehicle-Count": str(state["vehicle_count"]),
            "X-Track-Count": str(state["track_count"]),
            "X-Fps": str(state["fps"]),
            "X-Violation-Count": str(state["violation_count"]),
        },
    )


@app.get("/api/violations")
def violations():
    items = []
    for job_id, source_name, created_at, result_json in load_analysis_runs():
        result = json.loads(result_json)
        for index, event in enumerate(reversed(result.get("violation_candidates", [])), start=1):
            event_type = event.get("type", "Sự kiện AI")
            analysis_stale = (
                event_type == "Đi ngược chiều"
                and not result.get("direction_zones")
            )
            if analysis_stale:
                event_type = "Cần phân tích lại hướng"
            color = {
                "Vượt đèn đỏ": "red",
                "Đi sai làn": "orange",
                "Không đội mũ bảo hiểm": "yellow",
                "Đi ngược chiều": "blue",
                "Cần phân tích lại hướng": "yellow",
            }.get(event_type, "green")
            seconds = int(event.get("time_seconds", 0))
            items.append({
                "id": f"EV-{job_id[:8]}-{index:03d}",
                "vehicle": event.get("vehicle", "Không xác định"),
                "plate": event.get("plate", "Chưa nhận diện"),
                "type": event_type,
                "time": f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}",
                "camera": source_name,
                "created_at": created_at,
                "color": color,
                "review_required": event.get("review_required", True),
                "analysis_stale": analysis_stale,
            })
    return {
        "mode": "local-ai",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "items": items,
    }


@app.get("/api/dashboard")
def dashboard():
    runs = load_analysis_runs()
    detected = 0
    crossed = 0
    event_count = 0
    for _, _, _, result_json in runs:
        result = json.loads(result_json)
        detected += int(result.get("vehicles_detected", 0))
        crossed += int(result.get("vehicles_crossed", 0))
        event_count += sum(
            event.get("type") != "Nhận diện biển số"
            for event in result.get("violation_candidates", [])
        )
    return {
        "mode": "local-ai" if find_spec("ultralytics") is not None else "unavailable",
        "ai_enabled": find_spec("ultralytics") is not None,
        "summary": {
            "vehicles": detected,
            "vehicles_crossed": crossed,
            "violations": event_count,
            "analysis_runs": len(runs),
            "cameras_online": 1 if LIVE_CAMERA_CAPTURE is not None else 0,
            "cameras_total": 1,
        },
    }


@app.post("/api/camera/analyze")
async def analyze_camera_frame(
    frame: UploadFile = File(...),
    camera_id: str = Form(default="camera-01", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"),
):
    if find_spec("ultralytics") is None:
        raise HTTPException(status_code=503, detail="Chưa cài Ultralytics trong môi trường backend.")

    try:
        import cv2
        import numpy as np
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Không thể khởi tạo bộ nhận diện: {error}")

    image_bytes = await frame.read(10 * 1024 * 1024)
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Khung hình camera trống.")

    encoded = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None:
        raise HTTPException(status_code=400, detail="Không thể giải mã khung hình camera.")
    analyzer, analyzer_lock = get_live_analyzer(camera_id)
    with analyzer_lock:
        annotated, metrics = analyzer.process_frame(image)

    return {
        "width": annotated.shape[1],
        "height": annotated.shape[0],
        "detections": metrics["detections"],
        "events": metrics["events"],
        "violation_count": metrics["violation_count"],
        "wrong_way_count": metrics["wrong_way_count"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


@app.post("/api/videos")
async def upload_video(file: UploadFile = File(...)):
    extension = Path(file.filename or "").suffix.lower()
    if file.content_type is None or not file.content_type.startswith("video/") or extension not in VIDEO_EXTENSIONS:
        raise HTTPException(status_code=415, detail="Chỉ chấp nhận tệp video MP4, MOV, AVI, MKV hoặc WEBM.")

    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    upload_id = str(uuid4())
    target = UPLOADS_DIR / f"{upload_id}{extension}"
    original_name = Path(file.filename or target.name).name
    size_bytes = 0

    try:
        with target.open("wb") as destination:
            while chunk := await file.read(1024 * 1024):
                size_bytes += len(chunk)
                if size_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Dung lượng video vượt quá giới hạn 200 MB.")
                destination.write(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    with sqlite3.connect(DATABASE_PATH) as connection:
        connection.execute(
            "INSERT INTO uploaded_videos (video_id, filename) VALUES (?, ?)",
            (upload_id, original_name),
        )
    return {
        "id": upload_id,
        "filename": original_name,
        "size_bytes": size_bytes,
        "status": "uploaded",
        "mode": "local-ai" if find_spec("ultralytics") else "unavailable",
        "ai_enabled": find_spec("ultralytics") is not None,
        "message": "Video đã lưu cục bộ; có thể chạy phân tích YOLO." if find_spec("ultralytics") else "Video đã lưu cục bộ; chưa cài Ultralytics.",
    }


@app.post("/api/videos/{video_id}/analyze", status_code=202)
def start_analysis(video_id: str, background_tasks: BackgroundTasks, request: AnalysisRequest):
    if find_spec("ultralytics") is None:
        raise HTTPException(status_code=503, detail="Chưa cài Ultralytics trong môi trường backend.")
    source_path = find_video(video_id)
    if source_path is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy video đã tải lên.")

    job_id = str(uuid4())
    ANALYSIS_JOBS[job_id] = {"job_id": job_id, "video_id": video_id, "status": "queued", "progress": 0}
    background_tasks.add_task(run_analysis_job, job_id, video_id, source_path, request)
    return {
        "job_id": job_id,
        "status": "queued",
        "model": os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt"),
        "tracker": "ByteTrack",
    }


@app.get("/api/analysis/{job_id}")
def analysis_status(job_id: str):
    job = ANALYSIS_JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ phân tích.")
    return job


@app.get("/api/analysis/{job_id}/video")
def annotated_video(job_id: str):
    job = ANALYSIS_JOBS.get(job_id)
    if job is None or job.get("status") != "completed":
        raise HTTPException(status_code=404, detail="Video kết quả chưa sẵn sàng.")
    path = UPLOADS_DIR / f"{job['video_id']}-annotated.mp4"
    return FileResponse(path, media_type="video/mp4", filename="traffic-analysis.mp4")


@app.get("/api/reports.xlsx")
def export_excel_report():
    if find_spec("openpyxl") is None:
        raise HTTPException(status_code=503, detail="Chưa cài openpyxl trong môi trường backend.")
    from io import BytesIO
    from openpyxl import Workbook

    runs = load_analysis_runs()
    workbook = Workbook()
    run_sheet = workbook.active
    run_sheet.title = "Phan tich"
    run_sheet.append(["Tác vụ", "Video", "Thời gian phân tích", "Track phương tiện", "Qua vạch", "Số sự kiện"])
    event_sheet = workbook.create_sheet("Su kien")
    event_sheet.append(["Tác vụ", "Video", "Loại sự kiện", "Phương tiện", "Biển số", "Thời gian video (giây)", "Track ID", "Cần rà soát"])

    for job_id, source_name, created_at, result_json in runs:
        result = json.loads(result_json)
        events = result.get("violation_candidates", [])
        run_sheet.append([
            job_id, source_name, created_at, result.get("vehicles_detected", 0),
            result.get("vehicles_crossed", 0), len(events),
        ])
        for event in events:
            event_sheet.append([
                job_id, source_name, event.get("type"), event.get("vehicle"),
                event.get("plate", ""), event.get("time_seconds"),
                event.get("track_id"), bool(event.get("review_required", True)),
            ])

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="traffic-analysis.xlsx"'},
    )


@app.post("/api/training", status_code=202)
def start_training(request: TrainingRequest, background_tasks: BackgroundTasks):
    if find_spec("ultralytics") is None:
        raise HTTPException(status_code=503, detail="Chưa cài Ultralytics trong môi trường backend.")
    dataset_path = (DATASETS_DIR / request.data_yaml).resolve()
    try:
        dataset_path.relative_to(DATASETS_DIR)
    except ValueError:
        raise HTTPException(status_code=400, detail="Dataset phải nằm bên trong thư mục datasets đã cấu hình.")
    if dataset_path.suffix.lower() not in {".yaml", ".yml"} or not dataset_path.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy file YAML dataset trong thư mục datasets.")

    job_id = str(uuid4())
    TRAINING_JOBS[job_id] = {"job_id": job_id, "status": "queued"}
    background_tasks.add_task(run_training_job, job_id, dataset_path, request)
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/training/{job_id}")
def training_status(job_id: str):
    job = TRAINING_JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ huấn luyện.")
    return job


@app.get("/api/training/{job_id}/weights")
def download_trained_weights(job_id: str):
    job = TRAINING_JOBS.get(job_id)
    if job is None or job.get("status") != "completed" or not job.get("weights_path"):
        raise HTTPException(status_code=404, detail="Weights tốt nhất chưa sẵn sàng.")
    return FileResponse(
        job["weights_path"],
        media_type="application/octet-stream",
        filename=f"traffic-{job_id[:8]}-best.pt",
    )


if find_spec("gradio") is not None:
    import gradio as gr

    def process_gradio_video(video_path, direction, line_position):
        if not video_path:
            raise ValueError("Hãy chọn video cần phân tích.")
        output_path = UPLOADS_DIR / f"gradio-{uuid4()}.mp4"
        with ANALYSIS_LOCK:
            result = analyze_video(
                Path(video_path),
                output_path,
                direction,
                line_position,
                lambda progress: progress,
            )
        return str(output_path), json.dumps(result, ensure_ascii=False, indent=2)

    gradio_interface = gr.Interface(
        fn=process_gradio_video,
        inputs=[
            gr.Video(label="Video giao thông"),
            gr.Dropdown(choices=list(("down", "up", "left", "right")), value="down", label="Hướng hợp lệ"),
            gr.Slider(minimum=0.1, maximum=0.9, value=0.6, step=0.01, label="Vị trí vạch"),
        ],
        outputs=[gr.Video(label="Video đã xử lý"), gr.Code(label="Kết quả phân tích", language="json")],
        title="TrafficMind · Phân tích video",
        api_name=False,
    )
    app = gr.mount_gradio_app(app, gradio_interface, path="/gradio")