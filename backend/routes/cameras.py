"""Cấu hình camera, camera IP (RTSP/HTTP), webcam trình duyệt và video sự kiện live."""
import asyncio
from datetime import datetime
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response

from ..config import CAMERA_ID_PATTERN, MAX_WEBCAM_FRAME_BYTES, get_storage
from ..schemas import CameraConfigRequest, CameraConnectRequest, frame_exceeds_limits
from ..security import require_api_authorization
from ..services.live import (
    IP_CAMERA,
    WEBCAM,
    IpCameraSession,
    bump_camera_config_revision,
    get_live_analyzer,
    load_camera_config,
    persist_live_events,
    require_ai_runtime,
)
from ..services.media import file_inside_uploads

router = APIRouter(dependencies=[Depends(require_api_authorization)])


@router.get("/api/camera/config")
def get_camera_config(camera_id: str = Query(min_length=1, max_length=128, pattern=CAMERA_ID_PATTERN)):
    return load_camera_config(camera_id)


@router.put("/api/camera/config")
def save_camera_config(request: CameraConfigRequest):
    updated_at = datetime.now().isoformat(timespec="seconds")
    get_storage().save_camera_config(
        request.camera_id,
        request.direction_zones,
        request.light_roi,
        updated_at,
        lane_zones=request.lane_zones,
        direction_settings=request.direction_settings,
    )
    # Analyzer đang chạy (webcam, camera IP, Screen Capture) nhận cấu hình mới ở khung hình kế tiếp.
    bump_camera_config_revision(request.camera_id)
    return load_camera_config(request.camera_id)


# --------------------------------------------------------------------------- camera IP
@router.post("/api/camera/connect")
def connect_camera(request: CameraConnectRequest):
    parsed_url = urlparse(request.source_url)
    if parsed_url.scheme not in {"rtsp", "rtsps", "http", "https"} or not parsed_url.hostname:
        raise HTTPException(status_code=422, detail="Nhập URL RTSP/HTTP hợp lệ của camera.")
    require_ai_runtime()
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

    IP_CAMERA.replace(IpCameraSession(capture, request.camera_id, request.direction_zones, request.light_roi))
    return {"connected": True, "message": "Đã kết nối luồng camera.", "source_type": "video"}


@router.post("/api/camera/disconnect")
def disconnect_camera():
    IP_CAMERA.replace(None)
    WEBCAM.stop()
    return {"connected": False}


@router.get("/api/camera/frame")
def get_camera_frame():
    """Khung hình mới nhất do luồng nền phân tích (không còn chạy YOLO trong GET)."""
    session = IP_CAMERA.current()
    if session is None:
        raise HTTPException(status_code=409, detail="Chưa kết nối camera.")
    jpeg, metrics, generated_at = session.latest()
    return Response(
        content=jpeg,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Vehicle-Count": str(metrics["vehicle_count"]),
            "X-Track-Count": str(metrics["track_count"]),
            "X-Fps": str(metrics["fps"]),
            "X-Violation-Count": str(metrics["violation_count"]),
            "X-Generated-At": generated_at or "",
        },
    )


# --------------------------------------------------------------------------- webcam
def _analyze_webcam_frame(image_bytes: bytes, camera_id: str) -> dict:
    import cv2
    import numpy as np

    image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise HTTPException(status_code=400, detail="Không thể giải mã khung hình camera.")
    if frame_exceeds_limits(image):
        raise HTTPException(status_code=413, detail="Kích thước khung hình vượt quá giới hạn xử lý.")
    analyzer, analyzer_lock = get_live_analyzer(camera_id)
    with analyzer_lock:
        annotated, metrics = analyzer.process_frame(image)
    recorder = WEBCAM.recorder_for(camera_id)
    recorder.write(annotated)
    persist_live_events(camera_id, f"Webcam · {camera_id}", metrics["events"], recorder, source_type="webcam")
    return {
        "width": annotated.shape[1],
        "height": annotated.shape[0],
        "detections": metrics["detections"],
        "events": metrics["events"],
        "violation_count": metrics["violation_count"],
        "wrong_way_count": metrics["wrong_way_count"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


@router.post("/api/camera/analyze")
async def analyze_camera_frame(
    frame: UploadFile = File(...),
    camera_id: str = Form(default="camera-01", min_length=1, max_length=128, pattern=CAMERA_ID_PATTERN),
):
    require_ai_runtime()
    image_bytes = await frame.read(MAX_WEBCAM_FRAME_BYTES)
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Khung hình camera trống.")
    # YOLO chạy trong thread pool để không chặn event loop.
    return await asyncio.to_thread(_analyze_webcam_frame, image_bytes, camera_id)


@router.post("/api/camera/webcam/stop")
def stop_webcam_recording():
    """Đóng file ghi webcam khi người dùng tắt camera trình duyệt."""
    WEBCAM.stop()
    return {"recording": False}


# --------------------------------------------------------------------------- video sự kiện live
@router.get("/api/live-events/{event_key:path}/video")
def live_event_video(event_key: str):
    event = get_storage().load_live_event(event_key)
    path = file_inside_uploads(event.get("video_path") if event else None)
    if path is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy video của sự kiện live.")
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Video live chưa sẵn sàng (phiên ghi có thể chưa kết thúc).",
        )
    return FileResponse(path, media_type="video/mp4")
