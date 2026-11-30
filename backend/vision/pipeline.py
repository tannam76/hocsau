"""Pipeline xử lý khung hình dùng chung cho video tải lên và mọi nguồn live.

Trước đây ``analyze_video`` và ``LiveTrafficAnalyzer`` là hai bản sao ~250 dòng và đã
lệch nhau. ``TrafficPipeline`` là nguồn logic duy nhất: phân tích video chỉ là vòng
lặp đọc file rồi gọi ``process_frame``; live gọi ``process_frame`` theo từng khung.

Khác biệt duy nhất giữa hai chế độ là đồng hồ thời gian của sự kiện:
- ``video_fps`` được đặt: thời gian = số khung / FPS của video (vị trí trong video).
- ``video_fps`` = None: thời gian thực kể từ khi bắt đầu, kèm ``detected_ts`` (epoch).
"""
import hashlib
import math
import os
import tempfile
import time
from collections import deque
from pathlib import Path

from .models import detect_device, load_shared_model, load_yolo_model, predict_optional
from .rules import (
    DIRECTION_REASONS,
    DIRECTIONS,
    VEHICLE_CLASSES,
    VEHICLE_LABELS,
    DirectionRuleTracker,
    configured_json,
    crossing_matches_direction,
    detection_belongs_to_vehicle,
    draw_direction_zones,
    is_no_helmet_class,
    make_event,
    processing_size,
    red_signal_active,
    validate_direction_settings,
    validate_direction_zones,
    validate_lane_zones,
    validate_signal_roi,
)

STALE_TRACK_FRAMES = 300
WRONG_WAY_EVENT = "Đi ngược chiều"
LANE_CONFIRM_FRAMES = 5
LINE_MARGIN_RATIO = 0.025
MIN_COUNTED_TRACK_FRAMES = 12
# Box phủ gần hết khung hình (ví dụ viền ống kính mắt cá bị nhận nhầm thành xe buýt) không phải phương tiện.
MAX_BOX_AREA_RATIO = 0.5
RED = (40, 70, 235)


def configured_image_size(variable: str, default: int) -> int:
    try:
        value = int(os.getenv(variable, "") or default)
    except ValueError:
        return default
    return min(1920, max(320, value // 32 * 32))


def bytetrack_config(confidence: float) -> tuple[str, float]:
    """Tạo file cấu hình ByteTrack theo ngưỡng tin cậy; trả về (đường dẫn, conf cho detector).

    Cấu hình mặc định của Ultralytics nhân IoU với điểm tin cậy (fuse_score) nên xe máy/xe nhỏ
    (box ~40px, điểm 0.3-0.5, dịch chuyển nhiều giữa hai khung) thường không được ghép sang
    khung kế tiếp và track không bao giờ được kích hoạt. Ở đây ghép thuần theo IoU, và giữ
    detection điểm thấp (>= low) để nối dài track đã có chứ không tạo track mới.
    """
    high = round(float(confidence), 3)
    low = round(max(0.05, min(0.1, high * 0.5)), 3)
    content = (
        "tracker_type: bytetrack\n"
        f"track_high_thresh: {high}\n"
        f"track_low_thresh: {low}\n"
        f"new_track_thresh: {high}\n"
        "track_buffer: 30\n"
        "match_thresh: 0.9\n"
        "fuse_score: False\n"
    )
    digest = hashlib.sha1(content.encode()).hexdigest()[:12]
    path = Path(tempfile.gettempdir()) / f"trafficmind-bytetrack-{digest}.yaml"
    if not path.is_file():
        path.write_text(content, encoding="utf-8")
    return str(path), low


def load_optional_models():
    """Nạp model mũ bảo hiểm (dùng chung) theo biến môi trường. Trả về tuple (helmet,)."""
    helmet_path = os.getenv("TRAFFIC_HELMET_MODEL")
    helmet = load_shared_model(helmet_path) if helmet_path else (None, None)
    if helmet[0] is not None:
        names = helmet[0].names
        names = names.values() if isinstance(names, dict) else names
        if not any(is_no_helmet_class(name) for name in names):
            raise RuntimeError("Model mũ bảo hiểm cần class no helmet/without helmet/nohelmet.")
    return (helmet,)


class TrafficPipeline:
    def __init__(
        self,
        allowed_direction: str,
        line_position: float,
        direction_zones=None,
        light_roi=None,
        lane_zones=None,
        *,
        model=None,
        optional_models=None,
        device=None,
        video_fps: float | None = None,
        max_events: int | None = 200,
        direction_settings=None,
        debug: bool = False,
        red_light_both_directions: bool = False,
        evidence_dir=None,
        image_size: int | None = None,
    ):
        import cv2
        import numpy as np

        self.cv2 = cv2
        self.np = np
        if device is None:
            self.device, self.device_label = detect_device()
        else:
            self.device = device
            self.device_label = "CPU" if device == "cpu" else f"CUDA:{device}"
        # Detector giữ trạng thái ByteTrack (persist=True) nên mỗi pipeline một instance.
        self.model = model if model is not None else load_yolo_model()
        # optional_models[0] = (model mũ bảo hiểm, khóa); phần tử thừa (định dạng cũ) được bỏ qua.
        self.helmet_model, self.helmet_lock = (
            optional_models if optional_models is not None else load_optional_models()
        )[0]
        self.video_fps = video_fps
        self.max_events = max_events
        self.debug = bool(debug)
        # True: xe cắt vạch theo cả hai chiều trong lúc đèn đỏ đều bị ghi nhận (hai chiều cùng pha đèn).
        self.red_light_both_directions = bool(red_light_both_directions)
        self.evidence_dir = Path(evidence_dir) if evidence_dir else None
        self.image_size = image_size or configured_image_size("TRAFFIC_LIVE_IMGSZ", 640)
        self.direction_settings = None
        self.tracker_config = None
        self.detector_confidence = None
        self.direction_debug = {}
        self.pending_evidence = []
        self.lane_streaks = {}
        # Số khung mỗi track được nhận là từng loại xe: dùng để đếm phương tiện theo loại.
        self.track_class_frames = {}

        self.previous_side = {}
        self.seen_tracks = {}
        self.track_last_seen = {}
        self.track_id_offset = 0
        self.track_id_high_water = 0
        self.total_tracks = 0
        self.crossed_tracks = set()
        self.total_crossed = 0
        self.crossings_by_class = {name: 0 for name in VEHICLE_CLASSES.values()}
        self.event_keys = set()
        self.flagged_tracks = set()
        self.wrong_way_tracks = set()
        self.direction_review_tracks = set()
        self.violation_count = 0
        self.events = []
        self.direction_tracker = None
        self.frame_times = deque(maxlen=30)
        self.frame_index = 0
        self.started_at = time.perf_counter()
        self.allowed_direction = None
        self.line_position = None
        self.update_config(
            allowed_direction, line_position, direction_zones, light_roi, lane_zones,
            direction_settings=direction_settings,
        )

    # ------------------------------------------------------------------ cấu hình
    def update_config(
        self, allowed_direction: str, line_position: float, direction_zones=None, light_roi=None, lane_zones=None,
        *, direction_settings=None, debug: bool | None = None,
    ):
        """Áp dụng luật camera mới mà không nạp lại model YOLO.

        light_roi / lane_zones = None: dùng giá trị mặc định từ biến môi trường.
        direction_settings = None: giữ tham số ngược chiều hiện tại (lần đầu: mặc định).
        """
        if direction_settings is not None or self.direction_settings is None:
            settings = validate_direction_settings(direction_settings)
            tracker_config, detector_confidence = bytetrack_config(settings["confidence"])
            if self.tracker_config is not None and tracker_config != self.tracker_config:
                # Ngưỡng tin cậy đổi: buộc Ultralytics dựng lại ByteTrack với cấu hình mới.
                predictor = getattr(self.model, "predictor", None)
                if predictor is not None and hasattr(predictor, "trackers"):
                    del predictor.trackers
                self.track_id_offset += self.track_id_high_water
                self.track_id_high_water = 0
            self.direction_settings = settings
            self.tracker_config = tracker_config
            self.detector_confidence = detector_confidence
        if debug is not None:
            self.debug = bool(debug)
        signal_roi = validate_signal_roi(
            light_roi if light_roi is not None else configured_json("TRAFFIC_LIGHT_ROI", None)
        )
        self.lane_zones = validate_lane_zones(
            lane_zones if lane_zones is not None else configured_json("TRAFFIC_LANE_ZONES", [])
        )
        zones = validate_direction_zones(direction_zones or [])
        axis, sign = DIRECTIONS[allowed_direction]
        if (allowed_direction, line_position) != (self.allowed_direction, self.line_position):
            # Vạch đổi: thông tin phía cũ không còn ý nghĩa.
            self.previous_side.clear()
        self.signal_roi = signal_roi
        self.direction_zones = zones
        self.direction_tracker = None
        self.allowed_direction = allowed_direction
        self.allowed_axis, self.allowed_sign = axis, sign
        self.line_position = line_position

    def reset_tracking(self):
        predictor = getattr(self.model, "predictor", None)
        for tracker in getattr(predictor, "trackers", None) or []:
            reset = getattr(tracker, "reset", None)
            if callable(reset):
                reset()

        # ByteTrack đánh số lại từ 1: cộng offset để không trùng track cũ.
        self.track_id_offset += self.track_id_high_water
        self.track_id_high_water = 0
        self.previous_side.clear()
        if self.direction_tracker is not None:
            self.direction_tracker = DirectionRuleTracker(
                self.direction_zones,
                self.direction_tracker.width,
                self.direction_tracker.height,
                self.direction_settings,
            )
        self.seen_tracks.clear()
        self.lane_streaks.clear()
        self.track_last_seen.clear()
        self.crossed_tracks.clear()
        self.flagged_tracks.clear()
        self.frame_times.clear()

    # ------------------------------------------------------------------ sự kiện
    def _current_frame_number(self) -> int:
        return max(0, self.frame_index - 1)

    def _record_event(self, track_id: int, vehicle_type: str, event_type: str, **details) -> bool:
        key = (track_id, event_type)
        if key in self.event_keys:
            return False
        self.event_keys.add(key)
        frame_number = self._current_frame_number()
        if self.video_fps:
            fps = self.video_fps
        else:
            elapsed = max(time.perf_counter() - self.started_at, 0.001)
            fps = max(frame_number / elapsed, 0.001) if frame_number else 1 / elapsed
            details = {"detected_ts": time.time(), **details}
        self.events.append(make_event(track_id, vehicle_type, event_type, frame_number, fps, **details))
        self.flagged_tracks.add(track_id)
        self.violation_count += 1
        if self.max_events is not None and len(self.events) > self.max_events:
            del self.events[:-self.max_events]
        return True

    def _forget_stale_tracks(self, direction_tracker):
        stale_tracks = {
            track_id
            for track_id, last_seen in self.track_last_seen.items()
            if self.frame_index - last_seen > STALE_TRACK_FRAMES
        }
        if not stale_tracks:
            return
        for track_id in stale_tracks:
            self.track_last_seen.pop(track_id, None)
            self.seen_tracks.pop(track_id, None)
            self.previous_side.pop(track_id, None)
            self.crossed_tracks.discard(track_id)
            self.flagged_tracks.discard(track_id)
            if not self.video_fps:
                # Video tải lên giữ lại để báo cáo cuối cùng; live thì giải phóng bộ nhớ.
                self.direction_debug.pop(track_id, None)
                self.track_class_frames.pop(track_id, None)
        self.lane_streaks = {key: value for key, value in self.lane_streaks.items() if key[0] not in stale_tracks}
        direction_tracker.forget(stale_tracks)
        self.event_keys = {key for key in self.event_keys if key[0] not in stale_tracks}

    # ------------------------------------------------------------------ xử lý khung
    def process_frame(self, source_frame):
        cv2 = self.cv2
        np = self.np
        width, height = processing_size(source_frame.shape[1], source_frame.shape[0])
        if (width, height) != (source_frame.shape[1], source_frame.shape[0]):
            frame = cv2.resize(source_frame, (width, height), interpolation=cv2.INTER_AREA)
        else:
            frame = source_frame.copy()
        if self.direction_tracker is None or (
            self.direction_tracker.width != width or self.direction_tracker.height != height
        ):
            self.direction_tracker = DirectionRuleTracker(
                self.direction_zones, width, height, self.direction_settings,
            )
        direction_tracker = self.direction_tracker
        model_frame = frame.copy()
        result = self.model.track(
            model_frame,
            persist=True,
            tracker=self.tracker_config,
            classes=list(VEHICLE_CLASSES),
            conf=self.detector_confidence,
            imgsz=self.image_size,
            device=self.device,
            verbose=False,
        )[0]
        self.frame_times.append(time.perf_counter())
        self.frame_index += 1
        frame_number = self._current_frame_number()
        if self.frame_index % 30 == 0:
            self._forget_stale_tracks(direction_tracker)

        line = int((height if self.allowed_axis == "y" else width) * self.line_position)
        red_signal = red_signal_active(frame, self.signal_roi, cv2) if self.signal_roi else False
        line_start = (0, line) if self.allowed_axis == "y" else (line, 0)
        line_end = (width, line) if self.allowed_axis == "y" else (line, height)
        cv2.line(frame, line_start, line_end, (255, 220, 70), 2)
        if self.signal_roi:
            x1, y1, x2, y2 = self.signal_roi
            cv2.rectangle(
                frame,
                (int(x1 * width), int(y1 * height)),
                (int(x2 * width), int(y2 * height)),
                (40, 70, 235) if red_signal else (90, 210, 135),
                2,
            )
        draw_direction_zones(frame, self.direction_zones, cv2, np)
        lane_polygons = [
            np.array([[int(float(x) * width), int(float(y) * height)] for x, y in zone["polygon"]], dtype="int32")
            for zone in self.lane_zones
        ]
        for zone, polygon in zip(self.lane_zones, lane_polygons):
            cv2.polylines(frame, [polygon], True, (190, 160, 70), 2)
            cv2.putText(
                frame, str(zone.get("name", "")), (int(polygon[:, 0].min()), max(18, int(polygon[:, 1].min()) - 6)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (190, 160, 70), 2,
            )

        detections = []
        live_detections = []
        boxes = result.boxes
        if boxes is not None and boxes.id is not None:
            coords = boxes.xyxy.int().cpu().tolist()
            raw_track_ids = boxes.id.int().cpu().tolist()
            if raw_track_ids:
                self.track_id_high_water = max(self.track_id_high_water, max(raw_track_ids))
            track_ids = [track_id + self.track_id_offset for track_id in raw_track_ids]
            class_ids = boxes.cls.int().cpu().tolist()
            confidences = boxes.conf.cpu().tolist()
            for box, track_id, class_id, confidence in zip(coords, track_ids, class_ids, confidences):
                vehicle_type = VEHICLE_CLASSES.get(class_id)
                if vehicle_type is None:
                    continue
                if (box[2] - box[0]) * (box[3] - box[1]) > MAX_BOX_AREA_RATIO * width * height:
                    continue
                detections.append((box, track_id, vehicle_type))
                if track_id not in self.seen_tracks:
                    self.total_tracks += 1
                self.seen_tracks[track_id] = class_id
                votes = self.track_class_frames.setdefault(track_id, {})
                votes[vehicle_type] = votes.get(vehicle_type, 0) + 1
                self.track_last_seen[track_id] = self.frame_index
                x1, y1, x2, y2 = box
                point = ((x1 + x2) // 2, (y1 + y2) // 2)

                # --- đếm qua vạch + vượt đèn đỏ (mặc định chỉ theo chiều cho phép)
                axis_point = point[1] if self.allowed_axis == "y" else point[0]
                axis_size = height if self.allowed_axis == "y" else width
                # Dải đệm quanh vạch: xe đang dừng ngay trên vạch (tâm box rung vài pixel) không
                # bị tính là "qua vạch"; chỉ tính khi tâm xe đi hẳn từ bên này sang bên kia dải.
                margin = max(4, int(axis_size * LINE_MARGIN_RATIO))
                side = -1 if axis_point < line - margin else 1 if axis_point > line + margin else 0
                old_side = self.previous_side.get(track_id)
                if side and old_side is not None and old_side != side and track_id not in self.crossed_tracks:
                    self.crossed_tracks.add(track_id)
                    self.total_crossed += 1
                    self.crossings_by_class[vehicle_type] += 1
                    if red_signal and (
                        self.red_light_both_directions
                        or crossing_matches_direction(old_side, side, self.allowed_sign)
                    ):
                        self._record_event(track_id, vehicle_type, "Vượt đèn đỏ")
                if side:
                    self.previous_side[track_id] = side

                # --- đi ngược chiều theo ROI + vector
                direction_state, direction_zone_id = direction_tracker.update(
                    track_id, point, frame_number
                )
                direction_debug = direction_tracker.debug(track_id)
                if direction_state == "violation" and track_id not in self.wrong_way_tracks:
                    self.wrong_way_tracks.add(track_id)
                    details = {
                        "zone": direction_zone_id,
                        "confidence": "high",
                        "angle": direction_debug.get("angle"),
                        "cosine": direction_debug.get("cosine"),
                        "wrong_frames": direction_debug.get("wrong_frames"),
                        "distance_px": direction_debug.get("displacement"),
                        "box": [x1, y1, x2, y2],
                    }
                    evidence_name = self._evidence_name(track_id)
                    if evidence_name:
                        details["evidence_image"] = evidence_name
                    if self._record_event(track_id, vehicle_type, WRONG_WAY_EVENT, **details) and evidence_name:
                        self.pending_evidence.append(evidence_name)
                if direction_state == "review":
                    self.direction_review_tracks.add(track_id)
                if direction_debug.get("frames_in_roi"):
                    self.direction_debug[track_id] = {
                        **direction_debug,
                        "vehicle": VEHICLE_LABELS.get(vehicle_type, vehicle_type),
                        "last_frame": frame_number,
                    }

                # --- sai làn: xét điểm tiếp đất (gần đáy box) và chỉ ghi nhận khi xe ở sai làn
                # liên tục LANE_CONFIRM_FRAMES khung, để box rung hoặc phân loại nhầm trong một
                # hai khung (ví dụ xe buýt bị nhận thành xe tải) không tạo vi phạm.
                ground_point = (point[0], int(y1 + (y2 - y1) * 0.8))
                for lane_index, (zone, polygon) in enumerate(zip(self.lane_zones, lane_polygons)):
                    key = (track_id, lane_index)
                    allowed_classes = zone.get("allowed_classes", [])
                    if (
                        cv2.pointPolygonTest(polygon, ground_point, False) < 0
                        or not allowed_classes
                        or vehicle_type in allowed_classes
                    ):
                        self.lane_streaks.pop(key, None)
                        continue
                    self.lane_streaks[key] = self.lane_streaks.get(key, 0) + 1
                    if self.lane_streaks[key] >= LANE_CONFIRM_FRAMES:
                        self._record_event(
                            track_id, vehicle_type, "Đi sai làn",
                            lane=zone.get("name", "configured-lane"),
                        )

                # --- vẽ
                track_history = direction_tracker.trajectory(track_id)
                if len(track_history) > 1:
                    cv2.polylines(
                        frame,
                        [np.asarray(track_history, dtype="int32")],
                        False,
                        (100, 170, 240),
                        2,
                    )
                flagged = track_id in self.flagged_tracks
                color = (
                    RED if flagged
                    else (50, 205, 255) if direction_state == "review"
                    else (90, 210, 135)
                )
                live_detections.append({
                    "x1": x1,
                    "y1": y1,
                    "x2": x2,
                    "y2": y2,
                    "track_id": track_id,
                    "vehicle": VEHICLE_LABELS.get(vehicle_type, vehicle_type),
                    "confidence": round(float(confidence), 3),
                    "direction_state": "violation" if flagged else direction_state,
                    "zone_id": direction_zone_id,
                    "trajectory": track_history,
                    "direction_debug": direction_debug if self.debug else None,
                })
                cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                label = f"{vehicle_type} #{track_id} {confidence:.2f}"
                if track_id in self.wrong_way_tracks:
                    label += " WRONG WAY"
                elif flagged or direction_state == "review":
                    label += " REVIEW"
                cv2.putText(frame, label, (x1, max(20, y1 - 7)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)
                if self.debug:
                    self._draw_direction_debug(frame, point, (x1, y1, x2, y2), direction_debug, color)

        if self.pending_evidence:
            self._save_evidence(frame)

        self._detect_helmets(frame, model_frame, detections)

        fps = (
            (len(self.frame_times) - 1) / (self.frame_times[-1] - self.frame_times[0])
            if len(self.frame_times) > 1 and self.frame_times[-1] > self.frame_times[0]
            else 0.0
        )
        if self.video_fps:
            overlay = f"YOLO26 | Crossings: {self.total_crossed} | Review: {len(self.events)}"
            scale = 0.75
        else:
            overlay = (
                f"YOLO26 {self.device_label} | FPS: {fps:.1f} | "
                f"Vehicles: {len(detections)} | Tracks: {self.total_tracks}"
            )
            scale = 0.65
        cv2.putText(frame, overlay, (16, 30), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), 2)
        return frame, {
            "vehicle_count": len(detections),
            "track_count": self.total_tracks,
            "vehicles_crossed": self.total_crossed,
            "violation_count": self.violation_count,
            "wrong_way_count": len(self.wrong_way_tracks),
            "fps": round(fps, 1),
            "inference_device": self.device_label,
            "detections": live_detections,
            "events": self.events[-20:],
            "status": "running",
        }

    # ------------------------------------------------------------------ bằng chứng + debug
    def _evidence_name(self, track_id: int) -> str | None:
        if self.evidence_dir is None:
            return None
        suffix = "" if self.video_fps else f"-{int(time.time())}"
        return str(self.evidence_dir / f"wrong-way-track{track_id}-frame{self._current_frame_number()}{suffix}.jpg")

    def _save_evidence(self, frame):
        """Lưu khung hình đã vẽ (box đỏ của xe vi phạm) làm ảnh bằng chứng."""
        names, self.pending_evidence = self.pending_evidence, []
        try:
            self.evidence_dir.mkdir(parents=True, exist_ok=True)
            for name in names:
                self.cv2.imwrite(name, frame, [self.cv2.IMWRITE_JPEG_QUALITY, 90])
        except (OSError, self.cv2.error):
            # Không lưu được ảnh thì sự kiện vẫn được ghi nhận; chỉ thiếu ảnh bằng chứng.
            pass

    def _draw_direction_debug(self, frame, point, box, info, color):
        cv2 = self.cv2
        x1, _, _, y2 = box
        vector = info.get("vector")
        if vector:
            length = math.hypot(*vector)
            if length > 0:
                scale = 45 / length
                tip = (int(point[0] + vector[0] * scale), int(point[1] + vector[1] * scale))
                cv2.arrowedLine(frame, point, tip, (255, 120, 255), 2, tipLength=0.3)
        if not info.get("zone_id") and info.get("state") != "violation":
            return
        lines = []
        if info.get("angle") is not None:
            lines.append(f"ang {info['angle']:.0f}/{info['angle_threshold']:.0f} cos {info['cosine']:.2f}")
        lines.append(
            f"{info.get('reason', '')} {info.get('wrong_frames', 0)}/{info.get('confirm_frames', 0)}f "
            f"{info.get('displacement', 0):.0f}/{info.get('min_distance', 0):.0f}px"
        )
        for index, text in enumerate(lines):
            origin = (x1, y2 + 16 + index * 16)
            cv2.putText(frame, text, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 4)
            cv2.putText(frame, text, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)

    def _detect_helmets(self, frame, model_frame, detections):
        if self.helmet_model is None:
            return
        with self.helmet_lock:
            helmet_result = predict_optional(self.helmet_model, model_frame, self.device)
        labels = helmet_result.names
        for detection in helmet_result.boxes or []:
            if not is_no_helmet_class(labels[int(detection.cls.item())]):
                continue
            helmet_box = detection.xyxy[0].int().cpu().tolist()
            self.cv2.rectangle(frame, tuple(helmet_box[:2]), tuple(helmet_box[2:]), (40, 70, 235), 2)
            for vehicle_box, track_id, vehicle_type in detections:
                if vehicle_type == "motorcycle" and detection_belongs_to_vehicle(helmet_box, vehicle_box):
                    self._record_event(track_id, vehicle_type, "Không đội mũ bảo hiểm")
                    break

    # ------------------------------------------------------------------ tổng kết
    def vehicles_by_class(self) -> dict:
        """Số phương tiện khác nhau theo loại.

        Mỗi track tính một lần theo loại xuất hiện nhiều khung nhất; track ngắn hơn
        MIN_COUNTED_TRACK_FRAMES khung (nhận diện chập chờn) không được tính.
        """
        counts = {name: 0 for name in VEHICLE_CLASSES.values()}
        for votes in self.track_class_frames.values():
            if sum(votes.values()) >= MIN_COUNTED_TRACK_FRAMES:
                counts[max(votes, key=votes.get)] += 1
        return counts

    def summary(self) -> dict:
        """Số liệu tổng hợp cho kết quả phân tích video."""
        by_class = self.vehicles_by_class()
        return {
            "vehicles_detected": self.total_tracks,
            "vehicles_counted": sum(by_class.values()),
            "vehicles_by_class": by_class,
            "vehicles_crossed": self.total_crossed,
            "crossings_by_class": dict(self.crossings_by_class),
            "allowed_direction": self.allowed_direction,
            "line_position": self.line_position,
            "direction_zones": self.direction_zones,
            "wrong_way_vehicles": len(self.wrong_way_tracks),
            "direction_review_tracks": sorted(self.direction_review_tracks - self.wrong_way_tracks),
            "direction_settings": dict(self.direction_settings),
            "detector": {
                "image_size": self.image_size,
                "detector_confidence": self.detector_confidence,
                "track_confidence": self.direction_settings["confidence"],
            },
            "debug": self.debug,
            # Mỗi track từng vào ROI: trạng thái cuối và lý do chưa (hoặc đã) xác nhận vi phạm.
            "direction_debug": [
                {key: info.get(key) for key in (
                    "track_id", "vehicle", "zone_id", "last_roi_zone_id", "state", "reason", "reason_text",
                    "last_roi_reason", "angle", "max_angle", "cosine", "vector", "displacement",
                    "min_distance", "wrong_frames", "max_wrong_frames", "confirm_frames",
                    "frames_in_roi", "last_frame",
                )}
                | {"last_roi_reason_text": DIRECTION_REASONS.get(info.get("last_roi_reason"))}
                for _, info in sorted(self.direction_debug.items())
            ],
            "violation_candidates": list(self.events),
            "feature_status": {
                "wrong_way": "configured" if self.direction_zones else "requires_roi",
                "red_light": "configured" if self.signal_roi else "requires_roi",
                "wrong_lane": "configured" if self.lane_zones else "requires_lane_zones",
                "helmet": "configured" if self.helmet_model else "requires_model",
            },
            "review_required": True,
        }
