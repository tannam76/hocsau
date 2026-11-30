"""Pipeline xử lý khung hình dùng chung cho video tải lên và mọi nguồn live.

Trước đây ``analyze_video`` và ``LiveTrafficAnalyzer`` là hai bản sao ~250 dòng và đã
lệch nhau. ``TrafficPipeline`` là nguồn logic duy nhất: phân tích video chỉ là vòng
lặp đọc file rồi gọi ``process_frame``; live gọi ``process_frame`` theo từng khung.

Khác biệt duy nhất giữa hai chế độ là đồng hồ thời gian của sự kiện:
- ``video_fps`` được đặt: thời gian = số khung / FPS của video (vị trí trong video).
- ``video_fps`` = None: thời gian thực kể từ khi bắt đầu, kèm ``detected_ts`` (epoch).
"""
import os
import re
import time
from collections import Counter, deque

from .models import detect_device, load_shared_model, load_yolo_model, predict_optional
from .rules import (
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
    validate_direction_zones,
    validate_lane_zones,
    validate_signal_roi,
)

PLATE_EVENT = "Nhận diện biển số"
STALE_TRACK_FRAMES = 300
PLATE_OCR_INTERVAL_FRAMES = 5


def load_optional_models():
    """Nạp model mũ bảo hiểm / biển số (dùng chung) và OCR theo biến môi trường."""
    helmet_path = os.getenv("TRAFFIC_HELMET_MODEL")
    plate_path = os.getenv("TRAFFIC_PLATE_MODEL")
    helmet = load_shared_model(helmet_path) if helmet_path else (None, None)
    plate = load_shared_model(plate_path) if plate_path else (None, None)
    if helmet[0] is not None:
        names = helmet[0].names
        names = names.values() if isinstance(names, dict) else names
        if not any(is_no_helmet_class(name) for name in names):
            raise RuntimeError("Model mũ bảo hiểm cần class no helmet/without helmet/nohelmet.")
    ocr = None
    if plate[0] is not None:
        try:
            import pytesseract

            if os.getenv("TESSERACT_CMD"):
                pytesseract.pytesseract.tesseract_cmd = os.environ["TESSERACT_CMD"]
            pytesseract.get_tesseract_version()
            ocr = pytesseract
        except (ImportError, RuntimeError) as error:
            raise RuntimeError("Model biển số cần cài pytesseract và Tesseract OCR.") from error
    return helmet, plate, ocr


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
        (self.helmet_model, self.helmet_lock), (self.plate_model, self.plate_lock), self.ocr = (
            optional_models if optional_models is not None else load_optional_models()
        )
        self.video_fps = video_fps
        self.max_events = max_events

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
        self.plate_reads = {}
        self.plate_attempts = {}
        self.direction_tracker = None
        self.frame_times = deque(maxlen=30)
        self.frame_index = 0
        self.started_at = time.perf_counter()
        self.allowed_direction = None
        self.line_position = None
        self.update_config(allowed_direction, line_position, direction_zones, light_roi, lane_zones)

    # ------------------------------------------------------------------ cấu hình
    def update_config(
        self, allowed_direction: str, line_position: float, direction_zones=None, light_roi=None, lane_zones=None,
    ):
        """Áp dụng luật camera mới mà không nạp lại model YOLO.

        light_roi / lane_zones = None: dùng giá trị mặc định từ biến môi trường.
        """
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
            )
        self.seen_tracks.clear()
        self.track_last_seen.clear()
        self.crossed_tracks.clear()
        self.flagged_tracks.clear()
        self.plate_reads.clear()
        self.plate_attempts.clear()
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
        if event_type != PLATE_EVENT:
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
            self.plate_reads.pop(track_id, None)
            self.plate_attempts.pop(track_id, None)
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
            self.direction_tracker = DirectionRuleTracker(self.direction_zones, width, height)
        direction_tracker = self.direction_tracker
        model_frame = frame.copy()
        result = self.model.track(
            model_frame,
            persist=True,
            tracker="bytetrack.yaml",
            classes=list(VEHICLE_CLASSES),
            conf=0.3,
            imgsz=640,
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
                detections.append((box, track_id, vehicle_type))
                if track_id not in self.seen_tracks:
                    self.total_tracks += 1
                self.seen_tracks[track_id] = class_id
                self.track_last_seen[track_id] = self.frame_index
                x1, y1, x2, y2 = box
                point = ((x1 + x2) // 2, (y1 + y2) // 2)

                # --- đếm qua vạch + vượt đèn đỏ (chỉ theo chiều cho phép)
                axis_point = point[1] if self.allowed_axis == "y" else point[0]
                axis_size = height if self.allowed_axis == "y" else width
                margin = max(4, int(axis_size * 0.008))
                side = -1 if axis_point < line - margin else 1 if axis_point > line + margin else 0
                old_side = self.previous_side.get(track_id)
                if side and old_side is not None and old_side != side and track_id not in self.crossed_tracks:
                    self.crossed_tracks.add(track_id)
                    self.total_crossed += 1
                    self.crossings_by_class[vehicle_type] += 1
                    if red_signal and crossing_matches_direction(old_side, side, self.allowed_sign):
                        self._record_event(track_id, vehicle_type, "Vượt đèn đỏ")
                if side:
                    self.previous_side[track_id] = side

                # --- đi ngược chiều theo ROI + vector
                direction_state, direction_zone_id = direction_tracker.update(
                    track_id, point, frame_number
                )
                if direction_state == "violation" and track_id not in self.wrong_way_tracks:
                    self.wrong_way_tracks.add(track_id)
                    self._record_event(
                        track_id,
                        vehicle_type,
                        "Đi ngược chiều",
                        zone=direction_zone_id,
                        confidence="high",
                    )
                if direction_state == "review":
                    self.direction_review_tracks.add(track_id)

                # --- sai làn
                for zone in self.lane_zones:
                    polygon = np.array(
                        [[int(float(x) * width), int(float(y) * height)] for x, y in zone["polygon"]],
                        dtype="int32",
                    )
                    if cv2.pointPolygonTest(polygon, point, False) < 0:
                        continue
                    allowed_classes = zone.get("allowed_classes", [])
                    if allowed_classes and vehicle_type not in allowed_classes:
                        self._record_event(
                            track_id, vehicle_type, "Đi sai làn",
                            lane=zone.get("name", "configured-lane"),
                        )
                    cv2.polylines(frame, [polygon], True, (190, 160, 70), 2)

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
                    (40, 70, 235) if flagged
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
                })
                cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                label = f"{vehicle_type} #{track_id} {confidence:.2f}"
                if track_id in self.wrong_way_tracks:
                    label += " WRONG WAY"
                elif flagged or direction_state == "review":
                    label += " REVIEW"
                cv2.putText(frame, label, (x1, max(20, y1 - 7)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)

        self._detect_helmets(frame, model_frame, detections)
        self._read_plates(frame, model_frame, detections)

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

    def _read_plates(self, frame, model_frame, detections):
        if self.plate_model is None or self.ocr is None:
            return
        # Chỉ chạy OCR cho track chưa có biển số, tối đa mỗi PLATE_OCR_INTERVAL_FRAMES khung.
        pending = [
            item for item in detections
            if (item[1], PLATE_EVENT) not in self.event_keys
            and self.frame_index - self.plate_attempts.get(item[1], -PLATE_OCR_INTERVAL_FRAMES)
            >= PLATE_OCR_INTERVAL_FRAMES
        ]
        if not pending:
            return
        with self.plate_lock:
            plate_result = predict_optional(self.plate_model, model_frame, self.device)
        for detection in plate_result.boxes or []:
            plate_box = detection.xyxy[0].int().cpu().tolist()
            self.cv2.rectangle(frame, tuple(plate_box[:2]), tuple(plate_box[2:]), (255, 220, 70), 2)
            for vehicle_box, track_id, vehicle_type in pending:
                if not detection_belongs_to_vehicle(plate_box, vehicle_box):
                    continue
                self.plate_attempts[track_id] = self.frame_index
                crop = model_frame[max(0, plate_box[1]):plate_box[3], max(0, plate_box[0]):plate_box[2]]
                if crop.size:
                    plate = re.sub(r"[^A-Z0-9]", "", self.ocr.image_to_string(crop, config="--psm 7").upper())
                    if 5 <= len(plate) <= 12:
                        reads = self.plate_reads.setdefault(track_id, Counter())
                        reads[plate] += 1
                        best, occurrences = reads.most_common(1)[0]
                        if occurrences >= 2:
                            self._record_event(track_id, vehicle_type, PLATE_EVENT, plate=best)
                break

    # ------------------------------------------------------------------ tổng kết
    def summary(self) -> dict:
        """Số liệu tổng hợp cho kết quả phân tích video."""
        return {
            "vehicles_detected": self.total_tracks,
            "vehicles_crossed": self.total_crossed,
            "crossings_by_class": dict(self.crossings_by_class),
            "allowed_direction": self.allowed_direction,
            "line_position": self.line_position,
            "direction_zones": self.direction_zones,
            "wrong_way_vehicles": len(self.wrong_way_tracks),
            "direction_review_tracks": sorted(self.direction_review_tracks - self.wrong_way_tracks),
            "violation_candidates": list(self.events),
            "feature_status": {
                "wrong_way": "configured" if self.direction_zones else "requires_roi",
                "red_light": "configured" if self.signal_roi else "requires_roi",
                "wrong_lane": "configured" if self.lane_zones else "requires_lane_zones",
                "helmet": "configured" if self.helmet_model else "requires_model",
                "license_plate": "configured" if self.plate_model else "requires_model_and_ocr",
            },
            "review_required": True,
        }
