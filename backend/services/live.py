"""Dịch vụ cho nguồn live: cache analyzer theo camera, lưu sự kiện, phiên camera IP chạy nền."""
import json
import logging
from datetime import datetime
from importlib.util import find_spec
from threading import Event, Lock, Thread
from uuid import uuid4

from fastapi import HTTPException

from ..analysis import LiveTrafficAnalyzer
from ..config import get_storage, settings
from ..recorder import LiveMp4Recorder
from ..vision.models import resolve_model_path
from .media import evidence_reference
from ..vision.rules import validate_direction_settings, validate_direction_zones

logger = logging.getLogger("trafficmind")

LIVE_ANALYZERS: dict[str, tuple[str, LiveTrafficAnalyzer, Lock]] = {}
LIVE_ANALYZERS_LOCK = Lock()


# --------------------------------------------------------------------------- runtime
def ai_runtime_available() -> bool:
    if find_spec("ultralytics") is None:
        return False
    try:
        resolve_model_path()
    except (OSError, ValueError):
        return False
    return True


def require_ai_runtime():
    if not ai_runtime_available():
        raise HTTPException(
            status_code=503,
            detail="Ultralytics hoặc model weights chưa sẵn sàng. Kiểm tra TRAFFIC_YOLO_MODEL.",
        )


# --------------------------------------------------------------------------- cấu hình & sự kiện
def load_camera_config(camera_id: str):
    return get_storage().load_camera_config(camera_id)


def resolve_camera_rules(camera_id: str, direction_zones=None, light_roi=None):
    """Ưu tiên giá trị gửi kèm request, nếu không thì lấy cấu hình đã lưu của camera.

    Trả về (direction_zones, light_roi, lane_zones); lane_zones = None nghĩa là camera
    chưa cấu hình làn nên dùng mặc định TRAFFIC_LANE_ZONES.
    """
    saved_config = load_camera_config(camera_id)
    zones = validate_direction_zones(
        direction_zones if direction_zones is not None else saved_config["direction_zones"]
    )
    signal_roi = light_roi if light_roi is not None else saved_config["light_roi"]
    lane_zones = saved_config.get("lane_zones") or None
    return zones, signal_roi, lane_zones


# Mỗi lần lưu cấu hình camera tăng số phiên bản; phiên Screen Capture đang chạy dựa vào đó
# để áp dụng ROI/vector/tham số mới mà không phải dừng rồi bắt đầu lại.
CAMERA_CONFIG_REVISIONS: dict[str, int] = {}


def bump_camera_config_revision(camera_id: str) -> int:
    with LIVE_ANALYZERS_LOCK:
        CAMERA_CONFIG_REVISIONS[camera_id] = CAMERA_CONFIG_REVISIONS.get(camera_id, 0) + 1
        return CAMERA_CONFIG_REVISIONS[camera_id]


def camera_config_revision(camera_id: str) -> int:
    return CAMERA_CONFIG_REVISIONS.get(camera_id, 0)


def apply_saved_camera_config(analyzer, camera_id: str, allowed_direction: str, line_position: float) -> None:
    """Áp dụng cấu hình đã lưu của camera cho một analyzer đang chạy (giữ nguyên model)."""
    zones, signal_roi, lane_zones = resolve_camera_rules(camera_id)
    analyzer.update_config(
        allowed_direction,
        line_position,
        direction_zones=zones,
        light_roi=signal_roi,
        lane_zones=lane_zones,
        direction_settings=resolve_direction_settings(camera_id),
    )


def resolve_direction_settings(camera_id: str, direction_settings=None) -> dict:
    """Tham số ngược chiều: ưu tiên request, sau đó cấu hình đã lưu của camera, cuối cùng mặc định."""
    if direction_settings is None:
        direction_settings = load_camera_config(camera_id).get("direction_settings")
    try:
        return validate_direction_settings(direction_settings)
    except ValueError:
        # Cấu hình đã lưu bị hỏng: dùng mặc định thay vì làm sập luồng live.
        return validate_direction_settings(None)


def live_evidence_dir(camera_id: str):
    return settings.uploads_dir / "evidence" / f"live-{camera_id}"


def persist_live_events(
    camera_id: str,
    source_name: str,
    events: list[dict],
    recorder: LiveMp4Recorder | None = None,
    session_id: str | None = None,
    source_type: str | None = None,
) -> None:
    if not events:
        return
    prepared = []
    for event in events:
        event = dict(event)
        if "evidence_image" in event:
            event["evidence_image"] = evidence_reference(event["evidence_image"])
        offset = recorder.offset_seconds(event.get("detected_ts")) if recorder else None
        if offset is not None:
            # time_seconds của sự kiện live = vị trí trong video ghi lại.
            event["time_seconds"] = round(offset, 2)
        prepared.append(event)
    get_storage().save_live_events(
        camera_id,
        source_name,
        prepared,
        video_path=str(recorder.path) if recorder else None,
        session_id=session_id or (recorder.session_id if recorder else None),
        source_type=source_type,
    )


def get_live_analyzer(
    camera_id: str,
    direction_zones=None,
    light_roi=None,
    allowed_direction="down",
    line_position=0.6,
):
    zones, signal_roi, lane_zones = resolve_camera_rules(camera_id, direction_zones, light_roi)
    direction_settings = resolve_direction_settings(camera_id)
    signature = json.dumps(
        [zones, signal_roi, lane_zones, allowed_direction, line_position, direction_settings], sort_keys=True,
    )
    with LIVE_ANALYZERS_LOCK:
        cached = LIVE_ANALYZERS.get(camera_id)
        if cached is None:
            analyzer = LiveTrafficAnalyzer(
                allowed_direction,
                line_position,
                direction_zones=zones,
                light_roi=signal_roi,
                lane_zones=lane_zones,
                direction_settings=direction_settings,
                evidence_dir=live_evidence_dir(camera_id),
            )
            LIVE_ANALYZERS[camera_id] = (signature, analyzer, Lock())
        elif cached[0] != signature:
            # Cấu hình đổi: áp dụng luật mới, giữ nguyên model YOLO đã nạp.
            _, analyzer, analyzer_lock = cached
            with analyzer_lock:
                analyzer.update_config(
                    allowed_direction,
                    line_position,
                    direction_zones=zones,
                    light_roi=signal_roi,
                    lane_zones=lane_zones,
                    direction_settings=direction_settings,
                )
            LIVE_ANALYZERS[camera_id] = (signature, analyzer, analyzer_lock)
        return LIVE_ANALYZERS[camera_id][1], LIVE_ANALYZERS[camera_id][2]


def forget_live_analyzer(camera_id: str) -> None:
    with LIVE_ANALYZERS_LOCK:
        LIVE_ANALYZERS.pop(camera_id, None)


# --------------------------------------------------------------------------- webcam
class WebcamRecording:
    """File ghi cho webcam trình duyệt (khung hình đến qua POST /api/camera/analyze)."""

    def __init__(self):
        self._lock = Lock()
        self._recorder: LiveMp4Recorder | None = None

    def recorder_for(self, camera_id: str) -> LiveMp4Recorder:
        with self._lock:
            if self._recorder is None:
                self._recorder = LiveMp4Recorder(str(uuid4()), f"Webcam · {camera_id}")
            return self._recorder

    @property
    def active(self) -> bool:
        return self._recorder is not None

    def stop(self) -> None:
        with self._lock:
            recorder, self._recorder = self._recorder, None
        if recorder is not None:
            recorder.close()  # chuyển mã ffmpeg ngoài khóa


WEBCAM = WebcamRecording()


# --------------------------------------------------------------------------- camera IP
class IpCameraSession:
    """Đọc và phân tích camera RTSP/HTTP liên tục trong luồng nền.

    Trước đây mỗi lần frontend gọi GET /api/camera/frame thì backend mới đọc 1 khung
    và chạy YOLO (GET có tác dụng phụ, tốc độ phụ thuộc tần suất poll). Giờ luồng nền
    xử lý theo tốc độ camera, GET chỉ trả khung mới nhất.
    """

    MAX_CONSECUTIVE_FAILURES = 25

    def __init__(self, capture, camera_id: str, direction_zones=None, light_roi=None):
        self.capture = capture
        self.camera_id = camera_id
        self.direction_zones = direction_zones
        self.light_roi = light_roi
        self.session_id = str(uuid4())
        self.source_name = f"Camera trực tiếp · {camera_id}"
        self.recorder = LiveMp4Recorder(self.session_id, self.source_name)
        self._lock = Lock()
        self._stop = Event()
        self._first_frame = Event()
        self._latest_jpeg: bytes | None = None
        self._latest_metrics: dict | None = None
        self._generated_at: str | None = None
        self._error: str | None = None
        self._thread = Thread(target=self._run, daemon=True, name=f"ip-camera-{self.session_id}")

    def start(self) -> None:
        self._thread.start()

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        import cv2

        failures = 0
        try:
            while not self._stop.is_set():
                ok, image = self.capture.read()
                if not ok:
                    failures += 1
                    if failures >= self.MAX_CONSECUTIVE_FAILURES:
                        raise RuntimeError("Mất tín hiệu camera hoặc không thể đọc khung hình.")
                    self._stop.wait(0.2)
                    continue
                failures = 0
                analyzer, analyzer_lock = get_live_analyzer(
                    self.camera_id, self.direction_zones, self.light_roi
                )
                with analyzer_lock:
                    annotated, metrics = analyzer.process_frame(image)
                self.recorder.write(annotated)
                persist_live_events(
                    self.camera_id, self.source_name, metrics["events"], self.recorder, self.session_id,
                    source_type="ip_camera",
                )
                ok, encoded = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 78])
                if not ok:
                    raise RuntimeError("Không thể mã hóa khung hình camera.")
                with self._lock:
                    self._latest_jpeg = encoded.tobytes()
                    self._latest_metrics = metrics
                    self._generated_at = datetime.now().isoformat(timespec="seconds")
                    self._error = None
                self._first_frame.set()
        except Exception as error:  # luồng nền: lưu lỗi để GET trả về
            logger.warning("Phiên camera IP %s dừng: %s", self.session_id, error)
            with self._lock:
                self._error = str(error)[:500]
            self._first_frame.set()

    def latest(self, wait_seconds: float = 5.0):
        """Trả về (jpeg, metrics, generated_at). Ném HTTPException nếu chưa có/lỗi."""
        self._first_frame.wait(wait_seconds)
        with self._lock:
            jpeg, metrics, generated_at, error = (
                self._latest_jpeg, self._latest_metrics, self._generated_at, self._error,
            )
        if error and (jpeg is None or not self.running):
            raise HTTPException(status_code=502, detail=f"Không thể phân tích khung hình camera: {error}")
        if jpeg is None:
            raise HTTPException(status_code=504, detail="Camera chưa gửi khung hình đầu tiên.")
        return jpeg, metrics, generated_at

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=8)
        try:
            self.capture.release()
        except Exception:  # pragma: no cover - phụ thuộc OpenCV
            pass
        self.recorder.close()


class IpCameraManager:
    def __init__(self):
        self._lock = Lock()
        self.session: IpCameraSession | None = None

    def replace(self, session: IpCameraSession | None) -> None:
        with self._lock:
            previous, self.session = self.session, session
        if previous is not None:
            previous.stop()
            # Nguồn mới: bắt đầu tracking mới (không nối track của luồng cũ).
            forget_live_analyzer(previous.camera_id)
        if session is not None:
            forget_live_analyzer(session.camera_id)
            session.start()

    def current(self) -> IpCameraSession | None:
        with self._lock:
            return self.session


IP_CAMERA = IpCameraManager()


def close_all_live_sessions() -> None:
    IP_CAMERA.replace(None)
    WEBCAM.stop()
