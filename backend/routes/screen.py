"""Screen Capture: chụp màn hình bằng MSS (luồng nền) hoặc nhận khung crop từ trình duyệt qua WebSocket.

Chỉ cho phép truy cập từ chính máy chạy backend (loopback) và giao diện đã cấu hình.
Cả server chỉ có một phiên Screen Capture tại một thời điểm.
"""
import asyncio
import json
import time
from importlib.util import find_spec
from threading import Event, Lock, Thread
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import ValidationError

from ..analysis import LiveTrafficAnalyzer
from ..config import MAX_SCREEN_FRAME_BYTES, SCREEN_TRACK_GAP_RESET_SECONDS
from ..recorder import LiveMp4Recorder
from ..schemas import (
    AnalysisRequest,
    ScreenCaptureRegionUpdate,
    ScreenCaptureRequest,
    ScreenCaptureStopRequest,
    ScreenLocateRequest,
    frame_exceeds_limits,
)
from ..security import (
    connection_is_authorized,
    require_api_authorization,
    require_local_screen_client,
    require_physical_screen_coordinates,
)
from ..vision.screen_locator import find_marker_rect
from ..services.live import (
    ai_runtime_available,
    apply_saved_camera_config,
    camera_config_revision,
    persist_live_events,
    require_ai_runtime,
    live_evidence_dir,
    resolve_camera_rules,
    resolve_direction_settings,
)

router = APIRouter(dependencies=[Depends(require_api_authorization)])
ws_router = APIRouter()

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


def stop_active_capture() -> None:
    """Dừng luồng MSS khi tắt backend."""
    stop_event = SCREEN_CAPTURE_STOP_EVENT
    if stop_event is not None:
        stop_event.set()


def run_screen_capture(session_id: str, region: dict, request: ScreenCaptureRequest, stop_event: Event):
    recorder = None
    try:
        import cv2
        import mss
        import numpy as np

        zones, light_roi, lane_zones = resolve_camera_rules(
            request.camera_id, request.direction_zones, request.light_roi
        )
        analyzer = LiveTrafficAnalyzer(
            request.allowed_direction,
            request.line_position,
            direction_zones=zones,
            light_roi=light_roi,
            lane_zones=lane_zones,
            direction_settings=resolve_direction_settings(request.camera_id),
            evidence_dir=live_evidence_dir(request.camera_id),
        )
        recorder = LiveMp4Recorder(
            session_id,
            f"Screen Capture · {request.camera_id}",
        )
        last_frame_received_at = None
        config_revision = camera_config_revision(request.camera_id)
        with mss.mss() as capture:
            while not stop_event.is_set():
                if camera_config_revision(request.camera_id) != config_revision:
                    # Người dùng vừa lưu ROI/tham số mới cho camera này: áp dụng ngay.
                    config_revision = camera_config_revision(request.camera_id)
                    apply_saved_camera_config(
                        analyzer, request.camera_id, request.allowed_direction, request.line_position,
                    )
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
                recorder.write(annotated)
                persist_live_events(
                    request.camera_id,
                    f"Screen Capture · {request.camera_id}",
                    metrics["events"],
                    recorder,
                    session_id,
                    source_type="screen",
                )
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
        if recorder is not None:
            recorder.close()
        with SCREEN_CAPTURE_LOCK:
            if SCREEN_CAPTURE_STATE["session_id"] == session_id and SCREEN_CAPTURE_STATE["status"] != "failed":
                SCREEN_CAPTURE_STATE["status"] = "stopped"


@router.get("/api/screen/monitors")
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


@router.get("/api/screen/snapshot")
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


@router.post("/api/screen/locate")
def locate_screen_marker(request: ScreenLocateRequest, http_request: Request):
    """Tìm lớp màu đánh dấu (giao diện phủ lên player YouTube) trên mọi màn hình.

    Trả về tọa độ pixel vật lý tương đối với từng màn hình, cùng quy ước với /api/screen/start.
    """
    require_local_screen_client(http_request)
    require_physical_screen_coordinates()
    if find_spec("mss") is None:
        raise HTTPException(status_code=503, detail="Chưa cài MSS. Cài dependency từ backend/requirements.txt.")
    matches = []
    try:
        import cv2
        import mss
        import numpy as np

        with mss.mss() as capture:
            for index, monitor in enumerate(capture.monitors[1:], start=1):
                frame = cv2.cvtColor(np.asarray(capture.grab(monitor)), cv2.COLOR_BGRA2BGR)
                rect = find_marker_rect(frame, tuple(request.color), cv2, np)
                if rect is not None:
                    matches.append({
                        "monitor_index": index,
                        **rect,
                        "monitor": {
                            "left": monitor["left"],
                            "top": monitor["top"],
                            "width": frame.shape[1],
                            "height": frame.shape[0],
                        },
                    })
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Không thể chụp màn hình để tìm khung player: {error}") from error
    matches.sort(key=lambda match: match["width"] * match["height"], reverse=True)
    return {"matches": matches}


@router.post("/api/screen/start")
def start_screen_capture(request: ScreenCaptureRequest, http_request: Request):
    require_local_screen_client(http_request)
    require_physical_screen_coordinates()
    global SCREEN_CAPTURE_THREAD, SCREEN_CAPTURE_STOP_EVENT
    if find_spec("mss") is None:
        raise HTTPException(status_code=503, detail="Chưa cài MSS. Cài dependency từ backend/requirements.txt.")
    require_ai_runtime()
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
        # Chỉ coi là bận khi thật sự còn luồng MSS hoặc WebSocket đang sống. Trạng thái
        # "running/stopping" còn sót lại sau khi luồng đã chết không được khóa phiên mới.
        if (
            SCREEN_CAPTURE_WEBSOCKET is not None
            or SCREEN_CAPTURE_THREAD is not None and SCREEN_CAPTURE_THREAD.is_alive()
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


@router.post("/api/screen/region")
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


@ws_router.websocket("/api/screen/ws")
async def screen_capture_websocket(websocket: WebSocket):
    global SCREEN_CAPTURE_WEBSOCKET
    recorder = None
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
        # Token ưu tiên trong thông điệp start (không lộ qua URL/log); vẫn nhận ?access_token= cũ.
        # Phiên đăng nhập (cookie gửi kèm khi mở WebSocket) hoặc token API.
        if not connection_is_authorized(websocket, start_message.get("access_token")):
            await websocket.send_json({"type": "error", "error": "Yêu cầu xác thực bằng TRAFFIC_API_TOKEN."})
            await websocket.close(code=1008)
            return
        if not ai_runtime_available():
            await websocket.send_json({
                "type": "error",
                "error": "Ultralytics hoặc model weights chưa sẵn sàng.",
            })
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

        direction_zones, light_roi, lane_zones = resolve_camera_rules(
            request.camera_id, request.direction_zones, request.light_roi
        )
        analyzer = await asyncio.to_thread(
            LiveTrafficAnalyzer,
            request.allowed_direction,
            request.line_position,
            direction_zones,
            light_roi,
            lane_zones,
            direction_settings=resolve_direction_settings(request.camera_id),
            evidence_dir=live_evidence_dir(request.camera_id),
        )
        recorder = LiveMp4Recorder(
            session_id,
            f"YouTube · Region Capture · {request.camera_id}",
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
        config_revision = camera_config_revision(request.camera_id)
        while True:
            message = await websocket.receive()
            if camera_config_revision(request.camera_id) != config_revision:
                config_revision = camera_config_revision(request.camera_id)
                await asyncio.to_thread(
                    apply_saved_camera_config,
                    analyzer, request.camera_id, request.allowed_direction, request.line_position,
                )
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
            if frame_exceeds_limits(frame):
                await websocket.send_json({
                    "type": "frame_error",
                    "error": "Kích thước khung hình vượt quá giới hạn xử lý.",
                })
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
            recorder.write(annotated)
            await asyncio.to_thread(
                persist_live_events,
                request.camera_id,
                f"YouTube · Region Capture · {request.camera_id}",
                metrics["events"],
                recorder,
                session_id,
                source_type="screen",
            )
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
        if recorder is not None:
            await asyncio.to_thread(recorder.close)
        with SCREEN_CAPTURE_LOCK:
            if SCREEN_CAPTURE_WEBSOCKET is websocket:
                SCREEN_CAPTURE_WEBSOCKET = None
            if (
                session_id is not None
                and SCREEN_CAPTURE_STATE["session_id"] == session_id
                and SCREEN_CAPTURE_STATE["status"] != "failed"
            ):
                SCREEN_CAPTURE_STATE["status"] = "stopped"


@router.post("/api/screen/stop")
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


@router.get("/api/screen/status")
def get_screen_capture_status(request: Request):
    require_local_screen_client(request)
    with SCREEN_CAPTURE_LOCK:
        return {
            key: value
            for key, value in SCREEN_CAPTURE_STATE.items()
            if key != "latest_frame"
        }


@router.get("/api/screen/frame")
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
