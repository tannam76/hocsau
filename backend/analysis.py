import os
import re
import subprocess
import time
import math
from collections import Counter, deque
from pathlib import Path
from typing import Callable

import imageio_ffmpeg


VEHICLE_CLASSES = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
DIRECTIONS = {"down": ("y", 1), "up": ("y", -1), "right": ("x", 1), "left": ("x", -1)}
VEHICLE_LABELS = {
    "car": "Ô tô",
    "motorcycle": "Xe máy",
    "bus": "Xe buýt",
    "truck": "Xe tải",
}


def _configured_json(name: str, default):
    import json

    raw_value = os.getenv(name)
    if not raw_value:
        return default
    try:
        return json.loads(raw_value)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{name} phải là JSON hợp lệ: {error}") from error


def _event(track_id: int, vehicle_type: str, kind: str, frame: int, fps: float, **details):
    return {
        "track_id": track_id,
        "vehicle": VEHICLE_LABELS.get(vehicle_type, vehicle_type),
        "type": kind,
        "review_required": True,
        "frame": frame,
        "time_seconds": round(frame / fps, 2),
        **details,
    }


def _red_signal_active(frame, roi, cv2) -> bool:
    import numpy as np

    height, width = frame.shape[:2]
    x1, y1, x2, y2 = roi
    crop = frame[
        max(0, int(y1 * height)):min(height, int(y2 * height)),
        max(0, int(x1 * width)):min(width, int(x2 * width)),
    ]
    if crop.size == 0:
        return False
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    red_low = cv2.inRange(hsv, np.array([0, 100, 100]), np.array([12, 255, 255]))
    red_high = cv2.inRange(hsv, np.array([168, 100, 100]), np.array([180, 255, 255]))
    red_ratio = cv2.countNonZero(cv2.bitwise_or(red_low, red_high)) / (crop.shape[0] * crop.shape[1])
    return red_ratio >= float(os.getenv("TRAFFIC_RED_SIGNAL_THRESHOLD", "0.08"))


def _detection_belongs_to_vehicle(detection_box, vehicle_box) -> bool:
    center_x = (detection_box[0] + detection_box[2]) / 2
    center_y = (detection_box[1] + detection_box[3]) / 2
    return (
        vehicle_box[0] <= center_x <= vehicle_box[2]
        and vehicle_box[1] <= center_y <= vehicle_box[3]
    )


def _predict_optional(model, frame, device=None):
    if model is None:
        return []
    return model.predict(
        frame,
        conf=0.3,
        imgsz=640,
        verbose=False,
        device=device,
    )[0]


def validate_direction_zones(zones):
    if not isinstance(zones, list) or len(zones) > 32:
        raise ValueError("direction_zones cần là danh sách tối đa 32 vùng.")

    normalized = []
    zone_ids = set()
    for zone in zones:
        if not isinstance(zone, dict):
            raise ValueError("Mỗi vùng cần là một đối tượng cấu hình.")
        zone_id = zone.get("id")
        name = zone.get("name", "Vùng lưu thông")
        polygon = zone.get("polygon")
        start = zone.get("direction_start")
        end = zone.get("direction_end")
        if not isinstance(zone_id, str) or not zone_id.strip() or len(zone_id) > 64:
            raise ValueError("Mỗi vùng cần có id không rỗng, tối đa 64 ký tự.")
        if zone_id in zone_ids:
            raise ValueError("id của mỗi vùng ROI phải duy nhất.")
        zone_ids.add(zone_id)
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError("Tên vùng cần có từ 1 đến 80 ký tự.")
        if not isinstance(polygon, list) or not 3 <= len(polygon) <= 100:
            raise ValueError("Mỗi polygon cần từ 3 đến 100 điểm.")

        points = []
        for point in polygon:
            if (
                not isinstance(point, (list, tuple))
                or len(point) != 2
                or any(
                    not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or not 0 <= value <= 1
                    for value in point
                )
            ):
                raise ValueError("Tọa độ polygon cần là các cặp số chuẩn hóa trong khoảng 0..1.")
            points.append([float(point[0]), float(point[1])])

        def validate_endpoint(endpoint):
            if (
                not isinstance(endpoint, (list, tuple))
                or len(endpoint) != 2
                or any(
                    not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or not 0 <= value <= 1
                    for value in endpoint
                )
            ):
                raise ValueError("Điểm vector cần là cặp số chuẩn hóa trong khoảng 0..1.")
            return [float(endpoint[0]), float(endpoint[1])]

        direction_start = validate_endpoint(start)
        direction_end = validate_endpoint(end)
        if direction_start == direction_end:
            raise ValueError("Vector hướng lưu thông cần có điểm đầu và điểm cuối khác nhau.")

        area = sum(
            points[index][0] * points[(index + 1) % len(points)][1]
            - points[(index + 1) % len(points)][0] * points[index][1]
            for index in range(len(points))
        )
        if abs(area) < 1e-6:
            raise ValueError("Polygon ROI không được suy biến thành một đường thẳng.")
        normalized.append({
            "id": zone_id,
            "name": name.strip(),
            "polygon": points,
            "direction_start": direction_start,
            "direction_end": direction_end,
        })
    return normalized


def _point_in_polygon(point, polygon):
    x, y = point
    inside = False
    previous = polygon[-1]
    for current in polygon:
        x1, y1 = previous
        x2, y2 = current
        cross = (x - x1) * (y2 - y1) - (y - y1) * (x2 - x1)
        if abs(cross) < 1e-9 and min(x1, x2) <= x <= max(x1, x2) and min(y1, y2) <= y <= max(y1, y2):
            return True
        if (y1 > y) != (y2 > y):
            intersection_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < intersection_x:
                inside = not inside
        previous = current
    return inside


def _cosine_similarity(first, second):
    first_length = math.hypot(*first)
    second_length = math.hypot(*second)
    if first_length == 0 or second_length == 0:
        return 0.0
    return (first[0] * second[0] + first[1] * second[1]) / (first_length * second_length)


class DirectionRuleTracker:
    def __init__(self, zones, width, height):
        self.zones = validate_direction_zones(zones)
        self.width = width
        self.height = height
        self.diagonal = math.hypot(width, height)
        self.minimum_step = max(1.5, self.diagonal * 0.0025)
        self.minimum_displacement = max(12.0, self.diagonal * 0.015)
        self.history = {}
        self.evidence = {}
        self.confirmed_tracks = set()

    def _matching_zone(self, point):
        normalized = (point[0] / self.width, point[1] / self.height)
        matches = [
            zone for zone in self.zones
            if _point_in_polygon(normalized, zone["polygon"])
        ]
        if not matches:
            return None
        return min(
            matches,
            key=lambda zone: abs(sum(
                zone["polygon"][index][0] * zone["polygon"][(index + 1) % len(zone["polygon"])][1]
                - zone["polygon"][(index + 1) % len(zone["polygon"])][0] * zone["polygon"][index][1]
                for index in range(len(zone["polygon"]))
            )),
        )

    def update(self, track_id, point, frame_index):
        path = self.history.setdefault(track_id, deque(maxlen=32))
        path.append(point)
        if track_id in self.confirmed_tracks:
            return "violation", None

        zone = self._matching_zone(point)
        if zone is None:
            self.evidence.pop(track_id, None)
            return "normal", None

        zone_id = zone["id"]
        evidence = self.evidence.get(track_id)
        if evidence is None or evidence["zone_id"] != zone_id:
            evidence = {
                "zone_id": zone_id,
                "last_point": point,
                "last_frame": frame_index,
                "wrong_points": deque(maxlen=9),
                "review_points": deque(maxlen=9),
                "last_motion_frame": frame_index,
                "allowed_motion_seen": False,
                "review": False,
            }
            self.evidence[track_id] = evidence
            return "normal", zone_id

        previous = evidence["last_point"]
        gap = frame_index - evidence["last_frame"]
        evidence["last_point"] = point
        evidence["last_frame"] = frame_index
        if gap > 3:
            evidence["wrong_points"].clear()
            evidence["review"] = False

        motion = (point[0] - previous[0], point[1] - previous[1])
        if math.hypot(*motion) < self.minimum_step:
            if frame_index - evidence["last_motion_frame"] > 4:
                evidence["wrong_points"].clear()
                evidence["review_points"].clear()
                evidence["review"] = False
            return ("review" if evidence["review"] else "normal"), zone_id
        evidence["last_motion_frame"] = frame_index

        start = zone["direction_start"]
        end = zone["direction_end"]
        allowed = ((end[0] - start[0]) * self.width, (end[1] - start[1]) * self.height)
        similarity = _cosine_similarity(motion, allowed)
        if similarity >= -0.25:
            if similarity > 0.35:
                evidence["allowed_motion_seen"] = True
            evidence["wrong_points"].clear()
            evidence["review_points"].clear()
            evidence["review"] = False
            return "normal", zone_id

        if similarity > -0.8:
            evidence["wrong_points"].clear()
            if evidence["review_points"] and gap <= 3:
                evidence["review_points"].append(point)
            else:
                evidence["review_points"].clear()
                evidence["review_points"].append(previous)
                evidence["review_points"].append(point)
            review_points = evidence["review_points"]
            is_review = (
                len(review_points) >= 5
                and math.dist(review_points[0], review_points[-1]) >= self.minimum_displacement
            )
            evidence["review"] = is_review
            return ("review" if is_review else "normal"), zone_id

        if evidence["wrong_points"] and gap <= 3:
            evidence["wrong_points"].append(point)
        else:
            evidence["wrong_points"].clear()
            evidence["wrong_points"].append(previous)
            evidence["wrong_points"].append(point)
        points = evidence["wrong_points"]
        evidence["review_points"].clear()
        if len(points) < 9 or evidence["allowed_motion_seen"]:
            is_review = (
                len(points) >= 5
                and math.dist(points[0], points[-1]) >= self.minimum_displacement
            )
            evidence["review"] = is_review
            return ("review" if is_review else "normal"), zone_id

        path_length = sum(
            math.dist(points[index - 1], points[index])
            for index in range(1, len(points))
        )
        displacement = math.dist(points[0], points[-1])
        straightness = displacement / path_length if path_length else 0.0
        net_motion = (points[-1][0] - points[0][0], points[-1][1] - points[0][1])
        if (
            displacement >= self.minimum_displacement
            and straightness >= 0.9
            and _cosine_similarity(net_motion, allowed) <= -0.8
        ):
            self.confirmed_tracks.add(track_id)
            return "violation", zone_id
        evidence["review"] = displacement >= self.minimum_displacement
        return ("review" if evidence["review"] else "normal"), zone_id

    def trajectory(self, track_id):
        return list(self.history.get(track_id, ()))

    def forget(self, track_ids):
        for track_id in track_ids:
            self.history.pop(track_id, None)
            self.evidence.pop(track_id, None)
            self.confirmed_tracks.discard(track_id)


def _draw_direction_zones(frame, zones, cv2, np):
    height, width = frame.shape[:2]
    for zone in zones:
        polygon = np.asarray([
            (int(x * width), int(y * height))
            for x, y in zone["polygon"]
        ], dtype="int32")
        start = tuple(int(value) for value in (
            zone["direction_start"][0] * width,
            zone["direction_start"][1] * height,
        ))
        end = tuple(int(value) for value in (
            zone["direction_end"][0] * width,
            zone["direction_end"][1] * height,
        ))
        cv2.polylines(frame, [polygon], True, (80, 190, 230), 2)
        cv2.arrowedLine(frame, start, end, (80, 230, 120), 3, tipLength=0.2)
        cv2.putText(
            frame,
            zone["name"],
            (polygon[0][0], max(18, polygon[0][1] - 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (80, 190, 230),
            2,
        )


class LiveTrafficAnalyzer:
    def __init__(self, allowed_direction: str, line_position: float, direction_zones=None, light_roi=None):
        import cv2
        import numpy as np
        import torch
        from ultralytics import YOLO

        self.cv2 = cv2
        self.np = np
        self.device = 0 if torch.cuda.is_available() else "cpu"
        self.device_label = "CUDA:0" if self.device != "cpu" else "CPU"
        self.model = YOLO(os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt"))
        helmet_path = os.getenv("TRAFFIC_HELMET_MODEL")
        plate_path = os.getenv("TRAFFIC_PLATE_MODEL")
        self.helmet_model = YOLO(helmet_path) if helmet_path else None
        self.plate_model = YOLO(plate_path) if plate_path else None
        self.ocr = None
        if self.helmet_model is not None:
            names = self.helmet_model.names
            names = names.values() if isinstance(names, dict) else names
            normalized = [
                re.sub(r"[^a-z0-9]+", " ", str(name).lower()).strip()
                for name in names
            ]
            if not any(
                term in name
                for name in normalized
                for term in ("no helmet", "without helmet", "nohelmet", "withouthelmet")
            ):
                raise RuntimeError("Model mũ bảo hiểm cần class no helmet/without helmet/nohelmet.")
        if self.plate_model is not None:
            try:
                import pytesseract

                if os.getenv("TESSERACT_CMD"):
                    pytesseract.pytesseract.tesseract_cmd = os.environ["TESSERACT_CMD"]
                pytesseract.get_tesseract_version()
                self.ocr = pytesseract
            except (ImportError, RuntimeError) as error:
                raise RuntimeError("Model biển số cần cài pytesseract và Tesseract OCR.") from error

        self.signal_roi = light_roi if light_roi is not None else _configured_json("TRAFFIC_LIGHT_ROI", None)
        self.lane_zones = _configured_json("TRAFFIC_LANE_ZONES", [])
        self.direction_zones = validate_direction_zones(direction_zones or [])
        if not isinstance(self.lane_zones, list):
            raise RuntimeError("TRAFFIC_LANE_ZONES phải là một JSON array.")
        for zone in self.lane_zones:
            polygon = zone.get("polygon") if isinstance(zone, dict) else None
            if not isinstance(polygon, list) or len(polygon) < 3 or any(
                not isinstance(point, list)
                or len(point) != 2
                or any(not isinstance(value, (int, float)) or not 0 <= value <= 1 for value in point)
                for point in polygon
            ):
                raise RuntimeError("Mỗi polygon làn cần ít nhất 3 cặp tọa độ chuẩn hóa 0..1.")
            allowed_classes = zone.get("allowed_classes", [])
            if not isinstance(allowed_classes, list) or any(
                vehicle_type not in VEHICLE_CLASSES.values()
                for vehicle_type in allowed_classes
            ):
                raise RuntimeError("allowed_classes chỉ nhận car, motorcycle, bus hoặc truck.")
            if zone.get("direction") is not None and (
                not isinstance(zone["direction"], str)
                or zone["direction"] not in DIRECTIONS
            ):
                raise RuntimeError("Hướng vùng làn chỉ nhận down, up, left hoặc right.")
        if self.signal_roi is not None and (
            not isinstance(self.signal_roi, list)
            or len(self.signal_roi) != 4
            or not all(isinstance(value, (int, float)) and 0 <= value <= 1 for value in self.signal_roi)
            or self.signal_roi[0] >= self.signal_roi[2]
            or self.signal_roi[1] >= self.signal_roi[3]
        ):
            raise RuntimeError("TRAFFIC_LIGHT_ROI phải là [x1,y1,x2,y2] chuẩn hóa trong khoảng 0..1.")

        self.allowed_direction = allowed_direction
        self.allowed_axis, self.allowed_sign = DIRECTIONS[allowed_direction]
        self.line_position = line_position
        self.previous_side = {}
        self.seen_tracks = {}
        self.track_last_seen = {}
        self.track_id_offset = 0
        self.track_id_high_water = 0
        self.total_tracks = 0
        self.crossed_tracks = set()
        self.total_crossed = 0
        self.event_keys = set()
        self.flagged_tracks = set()
        self.violation_count = 0
        self.events = []
        self.plate_reads = {}
        self.direction_tracker = None
        self.frame_times = deque(maxlen=30)
        self.frame_index = 0
        self.started_at = time.perf_counter()

    def reset_tracking(self):
        predictor = getattr(self.model, "predictor", None)
        for tracker in getattr(predictor, "trackers", []):
            reset = getattr(tracker, "reset", None)
            if callable(reset):
                reset()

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
        self.frame_times.clear()

    def _record_event(self, track_id: int, vehicle_type: str, event_type: str, **details):
        key = (track_id, event_type)
        if key in self.event_keys:
            return
        self.event_keys.add(key)
        elapsed = max(time.perf_counter() - self.started_at, 0.001)
        event_fps = max(self.frame_index / elapsed, 0.001)
        self.events.append(_event(track_id, vehicle_type, event_type, self.frame_index, event_fps, **details))
        if event_type != "Nhận diện biển số":
            self.flagged_tracks.add(track_id)
            self.violation_count += 1
        if len(self.events) > 200:
            del self.events[:-200]

    def process_frame(self, source_frame):
        cv2 = self.cv2
        np = self.np
        height, width = source_frame.shape[:2]
        scale = min(1.0, 1280 / max(width, height))
        width = max(2, int(width * scale) // 2 * 2)
        height = max(2, int(height * scale) // 2 * 2)
        frame = cv2.resize(source_frame, (width, height), interpolation=cv2.INTER_AREA) if scale < 1 else source_frame.copy()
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
        now = time.perf_counter()
        self.frame_times.append(now)
        self.frame_index += 1
        if self.frame_index % 30 == 0:
            stale_tracks = {
                track_id
                for track_id, last_seen in self.track_last_seen.items()
                if self.frame_index - last_seen > 300
            }
            if stale_tracks:
                self.track_last_seen = {
                    track_id: last_seen
                    for track_id, last_seen in self.track_last_seen.items()
                    if track_id not in stale_tracks
                }
                for track_id in stale_tracks:
                    self.seen_tracks.pop(track_id, None)
                    self.previous_side.pop(track_id, None)
                    self.crossed_tracks.discard(track_id)
                    self.flagged_tracks.discard(track_id)
                    self.plate_reads.pop(track_id, None)
                direction_tracker.forget(stale_tracks)
                self.event_keys = {key for key in self.event_keys if key[0] not in stale_tracks}
        line = int((height if self.allowed_axis == "y" else width) * self.line_position)
        red_signal = _red_signal_active(frame, self.signal_roi, cv2) if self.signal_roi else False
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
        _draw_direction_zones(frame, self.direction_zones, cv2, np)

        detections = []
        live_detections = []
        boxes = result.boxes
        if boxes is not None and boxes.id is not None:
            coords = boxes.xyxy.int().cpu().tolist()
            raw_track_ids = boxes.id.int().cpu().tolist()
            if raw_track_ids:
                self.track_id_high_water = max(self.track_id_high_water, max(raw_track_ids))
            track_ids = [
                track_id + self.track_id_offset
                for track_id in raw_track_ids
            ]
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
                axis_point = point[1] if self.allowed_axis == "y" else point[0]
                axis_size = height if self.allowed_axis == "y" else width
                margin = max(4, int(axis_size * 0.008))
                side = -1 if axis_point < line - margin else 1 if axis_point > line + margin else 0
                old_side = self.previous_side.get(track_id)
                if side and old_side is not None and old_side != side and track_id not in self.crossed_tracks:
                    self.crossed_tracks.add(track_id)
                    self.total_crossed += 1
                    if red_signal:
                        self._record_event(track_id, vehicle_type, "Vượt đèn đỏ")
                if side:
                    self.previous_side[track_id] = side

                direction_state, direction_zone_id = direction_tracker.update(
                    track_id, point, self.frame_index
                )
                if direction_state == "violation":
                    self._record_event(
                        track_id,
                        vehicle_type,
                        "Đi ngược chiều",
                        zone=direction_zone_id,
                        confidence="high",
                    )

                for zone in self.lane_zones:
                    polygon = np.array(
                        [[int(x * width), int(y * height)] for x, y in zone["polygon"]],
                        dtype="int32",
                    )
                    if cv2.pointPolygonTest(polygon, point, False) < 0:
                        continue
                    allowed_classes = zone.get("allowed_classes", [])
                    if allowed_classes and vehicle_type not in allowed_classes:
                        self._record_event(track_id, vehicle_type, "Đi sai làn")
                    cv2.polylines(frame, [polygon], True, (190, 160, 70), 2)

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
                    "direction_state": (
                        "violation" if flagged
                        else direction_state
                    ),
                    "zone_id": direction_zone_id,
                    "trajectory": track_history,
                })
                cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                label = f"{vehicle_type} #{track_id} {confidence:.2f}"
                if flagged:
                    label += " REVIEW"
                cv2.putText(frame, label, (x1, max(20, y1 - 7)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)

        if self.helmet_model is not None:
            helmet_result = _predict_optional(
                self.helmet_model, model_frame, self.device
            )
            labels = helmet_result.names
            for detection in helmet_result.boxes or []:
                class_name = re.sub(
                    r"[^a-z0-9]+",
                    " ",
                    str(labels[int(detection.cls.item())]).lower(),
                ).strip()
                if not any(
                    term in class_name
                    for term in ("no helmet", "without helmet", "nohelmet", "withouthelmet")
                ):
                    continue
                helmet_box = detection.xyxy[0].int().cpu().tolist()
                cv2.rectangle(frame, tuple(helmet_box[:2]), tuple(helmet_box[2:]), (40, 70, 235), 2)
                for vehicle_box, track_id, vehicle_type in detections:
                    if vehicle_type == "motorcycle" and _detection_belongs_to_vehicle(helmet_box, vehicle_box):
                        self._record_event(track_id, vehicle_type, "Không đội mũ bảo hiểm")
                        break

        if self.plate_model is not None and self.ocr is not None:
            plate_result = _predict_optional(
                self.plate_model, model_frame, self.device
            )
            for detection in plate_result.boxes or []:
                plate_box = detection.xyxy[0].int().cpu().tolist()
                cv2.rectangle(frame, tuple(plate_box[:2]), tuple(plate_box[2:]), (255, 220, 70), 2)
                for vehicle_box, track_id, vehicle_type in detections:
                    if not _detection_belongs_to_vehicle(plate_box, vehicle_box):
                        continue
                    crop = model_frame[max(0, plate_box[1]):plate_box[3], max(0, plate_box[0]):plate_box[2]]
                    if crop.size:
                        plate = re.sub(r"[^A-Z0-9]", "", self.ocr.image_to_string(crop, config="--psm 7").upper())
                        if 5 <= len(plate) <= 12:
                            reads = self.plate_reads.setdefault(track_id, Counter())
                            reads[plate] += 1
                            best, occurrences = reads.most_common(1)[0]
                            if occurrences >= 2:
                                event_key = (track_id, "Nhận diện biển số")
                                if event_key not in self.event_keys:
                                    self.event_keys.add(event_key)
                                    elapsed = max(time.perf_counter() - self.started_at, 0.001)
                                    event_fps = max(self.frame_index / elapsed, 0.001)
                                    self.events.append({
                                        **_event(track_id, vehicle_type, "Nhận diện biển số", self.frame_index, event_fps),
                                        "plate": best,
                                    })
                                    if len(self.events) > 200:
                                        del self.events[:-200]
                    break

        fps = (
            (len(self.frame_times) - 1) / (self.frame_times[-1] - self.frame_times[0])
            if len(self.frame_times) > 1 and self.frame_times[-1] > self.frame_times[0]
            else 0.0
        )
        cv2.putText(
            frame,
            f"YOLO26 {self.device_label} | FPS: {fps:.1f} | Vehicles: {len(detections)} | Tracks: {self.total_tracks}",
            (16, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (255, 255, 255),
            2,
        )
        return frame, {
            "vehicle_count": len(detections),
            "track_count": self.total_tracks,
            "vehicles_crossed": self.total_crossed,
            "violation_count": self.violation_count,
            "wrong_way_count": len(direction_tracker.confirmed_tracks),
            "fps": round(fps, 1),
            "inference_device": self.device_label,
            "detections": live_detections,
            "events": self.events[-20:],
            "status": "running",
        }


def analyze_video(
    source_path: Path,
    output_path: Path,
    allowed_direction: str,
    line_position: float,
    progress: Callable[[int], None],
    config: dict | None = None,
) -> dict:
    import cv2
    import numpy as np
    from ultralytics import YOLO

    config = config or {}
    model_name = os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt")
    helmet_model_path = os.getenv("TRAFFIC_HELMET_MODEL")
    plate_model_path = os.getenv("TRAFFIC_PLATE_MODEL")
    helmet_model = YOLO(helmet_model_path) if helmet_model_path else None
    plate_model = YOLO(plate_model_path) if plate_model_path else None
    if helmet_model is not None:
        helmet_names = helmet_model.names
        helmet_names = helmet_names.values() if isinstance(helmet_names, dict) else helmet_names
        normalized_names = [str(name).lower().replace("_", " ") for name in helmet_names]
        if not any(
            term in name
            for name in normalized_names
            for term in ("no helmet", "without helmet", "nohelmet")
        ):
            raise RuntimeError(
                "TRAFFIC_HELMET_MODEL cần có class không đội mũ tên no helmet/without helmet/nohelmet."
            )
    ocr = None
    if plate_model is not None:
        try:
            import pytesseract

            if os.getenv("TESSERACT_CMD"):
                pytesseract.pytesseract.tesseract_cmd = os.environ["TESSERACT_CMD"]
            pytesseract.get_tesseract_version()
            ocr = pytesseract
        except (ImportError, RuntimeError) as error:
            raise RuntimeError(
                "Đã cấu hình model biển số nhưng chưa cài pytesseract/Tesseract OCR."
            ) from error

    signal_roi = (
        config["light_roi"] if "light_roi" in config
        else _configured_json("TRAFFIC_LIGHT_ROI", None)
    )
    lane_zones = (
        config["lane_zones"] if "lane_zones" in config
        else _configured_json("TRAFFIC_LANE_ZONES", [])
    )
    direction_zones = validate_direction_zones(config.get("direction_zones", []))
    if not isinstance(lane_zones, list):
        raise RuntimeError("TRAFFIC_LANE_ZONES phải là một JSON array.")
    for zone in lane_zones:
        polygon = zone.get("polygon") if isinstance(zone, dict) else None
        if not isinstance(polygon, list) or len(polygon) < 3:
            raise RuntimeError("Mỗi vùng làn cần có polygon gồm ít nhất 3 điểm chuẩn hóa.")
        if any(
            not isinstance(point, list)
            or len(point) != 2
            or any(not isinstance(value, (int, float)) or not 0 <= value <= 1 for value in point)
            for point in polygon
        ):
            raise RuntimeError("Tọa độ polygon làn phải là cặp số chuẩn hóa trong khoảng 0..1.")
        allowed_classes = zone.get("allowed_classes", [])
        if not isinstance(allowed_classes, list) or any(
            vehicle_type not in VEHICLE_CLASSES.values() for vehicle_type in allowed_classes
        ):
            raise RuntimeError("allowed_classes chỉ nhận car, motorcycle, bus hoặc truck.")
        if zone.get("direction") is not None and (
            not isinstance(zone["direction"], str) or zone["direction"] not in DIRECTIONS
        ):
            raise RuntimeError("Hướng vùng làn chỉ nhận down, up, left hoặc right.")

    model = YOLO(model_name)
    capture = cv2.VideoCapture(str(source_path))
    if not capture.isOpened():
        raise RuntimeError("Không thể giải mã video. Hãy thử MP4 dùng H.264.")

    source_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    source_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = capture.get(cv2.CAP_PROP_FPS)
    fps = fps if fps and fps > 0 else 25.0
    if source_width <= 0 or source_height <= 0 or frame_count <= 0:
        capture.release()
        raise RuntimeError("Video không có khung hình hợp lệ.")
    scale = min(1.0, 1280 / max(source_width, source_height))
    width = max(2, int(source_width * scale) // 2 * 2)
    height = max(2, int(source_height * scale) // 2 * 2)
    if signal_roi is not None and (
        not isinstance(signal_roi, list) or len(signal_roi) != 4
        or not all(isinstance(value, (int, float)) and 0 <= value <= 1 for value in signal_roi)
        or signal_roi[0] >= signal_roi[2] or signal_roi[1] >= signal_roi[3]
    ):
        capture.release()
        raise RuntimeError("TRAFFIC_LIGHT_ROI phải là [x1,y1,x2,y2] chuẩn hóa trong khoảng 0..1.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    raw_output_path = output_path.with_name(f"{output_path.stem}-raw.mp4")
    writer = cv2.VideoWriter(
        str(raw_output_path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height)
    )
    if not writer.isOpened():
        capture.release()
        raise RuntimeError("Không tạo được video kết quả MP4 trên máy này.")

    started_at = time.perf_counter()
    axis, allowed_sign = DIRECTIONS[allowed_direction]
    axis_size = height if axis == "y" else width
    line = int(axis_size * line_position)
    margin = max(4, int(axis_size * 0.008))
    seen_tracks: dict[int, int] = {}
    previous_side: dict[int, int] = {}
    crossed_tracks: set[int] = set()
    wrong_way_tracks: set[int] = set()
    direction_review_tracks: set[int] = set()
    direction_tracker = DirectionRuleTracker(direction_zones, width, height)
    helmet_violations: set[int] = set()
    lane_violations: set[int] = set()
    red_light_violations: set[int] = set()
    plate_events: set[int] = set()
    plate_reads: dict[int, Counter] = {}
    crossings_by_class = {name: 0 for name in VEHICLE_CLASSES.values()}
    events = []
    processed_frames = 0

    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if frame.shape[1] != width or frame.shape[0] != height:
                frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
            frame_for_models = frame.copy()

            result = model.track(
                frame_for_models,
                persist=True,
                tracker="bytetrack.yaml",
                classes=list(VEHICLE_CLASSES),
                conf=0.3,
                imgsz=640,
                verbose=False,
            )[0]
            frame_index = processed_frames
            processed_frames += 1
            red_signal = _red_signal_active(frame, signal_roi, cv2) if signal_roi else False
            line_start = (0, line) if axis == "y" else (line, 0)
            line_end = (width, line) if axis == "y" else (line, height)
            cv2.line(frame, line_start, line_end, (255, 220, 70), 2)
            if signal_roi:
                roi_x1, roi_y1, roi_x2, roi_y2 = signal_roi
                cv2.rectangle(
                    frame,
                    (int(roi_x1 * width), int(roi_y1 * height)),
                    (int(roi_x2 * width), int(roi_y2 * height)),
                    (40, 70, 235) if red_signal else (90, 210, 135),
                    2,
                )
            _draw_direction_zones(frame, direction_zones, cv2, np)

            boxes = result.boxes
            vehicle_detections = []
            if boxes is not None and boxes.id is not None:
                coordinates = boxes.xyxy.int().cpu().tolist()
                track_ids = boxes.id.int().cpu().tolist()
                class_ids = boxes.cls.int().cpu().tolist()
                confidences = boxes.conf.cpu().tolist()

                for box, track_id, class_id, confidence in zip(
                    coordinates, track_ids, class_ids, confidences
                ):
                    vehicle_type = VEHICLE_CLASSES.get(class_id)
                    if vehicle_type is None:
                        continue
                    vehicle_detections.append((box, track_id, vehicle_type))
                    seen_tracks.setdefault(track_id, class_id)
                    x1, y1, x2, y2 = box
                    point = ((x1 + x2) // 2, (y1 + y2) // 2)
                    axis_point = point[1] if axis == "y" else point[0]
                    side = -1 if axis_point < line - margin else 1 if axis_point > line + margin else 0
                    old_side = previous_side.get(track_id)

                    if side and old_side is not None and old_side != side and track_id not in crossed_tracks:
                        crossed_tracks.add(track_id)
                        crossings_by_class[vehicle_type] += 1
                        if red_signal and track_id not in red_light_violations:
                            red_light_violations.add(track_id)
                            events.append(_event(track_id, vehicle_type, "Vượt đèn đỏ", frame_index, fps))

                    if side:
                        previous_side[track_id] = side
                    direction_state, direction_zone_id = direction_tracker.update(
                        track_id, point, frame_index
                    )
                    if direction_state == "violation" and track_id not in wrong_way_tracks:
                        wrong_way_tracks.add(track_id)
                        events.append(_event(
                            track_id,
                            vehicle_type,
                            "Đi ngược chiều",
                            frame_index,
                            fps,
                            zone=direction_zone_id,
                            confidence="high",
                        ))
                    if direction_state == "review":
                        direction_review_tracks.add(track_id)

                    for zone in lane_zones:
                        polygon = [
                            [int(float(x) * width), int(float(y) * height)]
                            for x, y in zone["polygon"]
                        ]
                        polygon_array = np.array(polygon, dtype="int32")
                        if cv2.pointPolygonTest(polygon_array, point, False) < 0:
                            continue
                        allowed_classes = zone.get("allowed_classes")
                        if allowed_classes and vehicle_type not in allowed_classes and track_id not in lane_violations:
                            lane_violations.add(track_id)
                            events.append(_event(
                                track_id, vehicle_type, "Đi sai làn", frame_index, fps,
                                lane=zone.get("name", "configured-lane"),
                            ))
                        cv2.polylines(frame, [polygon_array], True, (190, 160, 70), 2)

                    track_history = direction_tracker.trajectory(track_id)
                    if len(track_history) > 1:
                        cv2.polylines(
                            frame,
                            [np.asarray(track_history, dtype="int32")],
                            False,
                            (100, 170, 240),
                            2,
                        )
                    flagged = (
                        track_id in wrong_way_tracks
                        or track_id in helmet_violations
                        or track_id in lane_violations
                        or track_id in red_light_violations
                    )
                    color = (
                        (40, 70, 235) if flagged
                        else (50, 205, 255) if direction_state == "review"
                        else (90, 210, 135)
                    )
                    cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                    label = f"{vehicle_type} #{track_id} {confidence:.2f}"
                    if track_id in wrong_way_tracks:
                        label += " WRONG WAY"
                    elif direction_state == "review":
                        label += " REVIEW"
                    cv2.putText(frame, label, (x1, max(20, y1 - 7)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)

            if helmet_model is not None:
                helmet_result = _predict_optional(helmet_model, frame_for_models)
                labels = helmet_result.names
                for detection in helmet_result.boxes or []:
                    class_name = str(labels[int(detection.cls.item())]).lower().replace("_", " ")
                    if not any(term in class_name for term in ("no helmet", "without helmet", "nohelmet")):
                        continue
                    helmet_box = detection.xyxy[0].int().cpu().tolist()
                    cv2.rectangle(frame, tuple(helmet_box[:2]), tuple(helmet_box[2:]), (40, 70, 235), 2)
                    for vehicle_box, track_id, vehicle_type in vehicle_detections:
                        if vehicle_type == "motorcycle" and _detection_belongs_to_vehicle(helmet_box, vehicle_box):
                            if track_id not in helmet_violations:
                                helmet_violations.add(track_id)
                                events.append(_event(track_id, vehicle_type, "Không đội mũ bảo hiểm", frame_index, fps))
                            break

            if plate_model is not None and ocr is not None:
                plate_result = _predict_optional(plate_model, frame_for_models)
                for detection in plate_result.boxes or []:
                    plate_box = detection.xyxy[0].int().cpu().tolist()
                    cv2.rectangle(frame, tuple(plate_box[:2]), tuple(plate_box[2:]), (255, 220, 70), 2)
                    for vehicle_box, track_id, vehicle_type in vehicle_detections:
                        if not _detection_belongs_to_vehicle(plate_box, vehicle_box):
                            continue
                        crop = frame_for_models[max(0, plate_box[1]):plate_box[3], max(0, plate_box[0]):plate_box[2]]
                        if crop.size:
                            raw_plate = ocr.image_to_string(crop, config="--psm 7")
                            plate = re.sub(r"[^A-Z0-9]", "", raw_plate.upper())
                            if 5 <= len(plate) <= 12:
                                reads = plate_reads.setdefault(track_id, Counter())
                                reads[plate] += 1
                                best_plate, occurrences = reads.most_common(1)[0]
                                if occurrences >= 2 and track_id not in plate_events:
                                    plate_events.add(track_id)
                                    events.append(_event(
                                        track_id, vehicle_type, "Nhận diện biển số",
                                        frame_index, fps, plate=best_plate,
                                    ))
                        break

            total_crossings = len(crossed_tracks)
            cv2.putText(
                frame,
                f"YOLO26 | Crossings: {total_crossings} | Review: {len(events)}",
                (16, 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.75,
                (255, 255, 255),
                2,
            )
            writer.write(frame)

            if frame_index % max(1, int(fps)) == 0:
                progress(min(95, int(processed_frames * 95 / frame_count)))
    finally:
        capture.release()
        writer.release()

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    conversion = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_output_path),
            "-an",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    raw_output_path.unlink(missing_ok=True)
    if conversion.returncode != 0:
        output_path.unlink(missing_ok=True)
        raise RuntimeError(f"Không thể mã hóa video kết quả H.264: {conversion.stderr[-500:]}")

    return {
        "model": model_name,
        "tracker": "ByteTrack",
        "processed_frames": processed_frames,
        "duration_seconds": round(processed_frames / fps, 2),
        "processing_fps": round(processed_frames / max(time.perf_counter() - started_at, 0.001), 2),
        "vehicles_detected": len(seen_tracks),
        "vehicles_crossed": len(crossed_tracks),
        "crossings_by_class": crossings_by_class,
        "allowed_direction": allowed_direction,
        "line_position": line_position,
        "direction_zones": direction_zones,
        "wrong_way_vehicles": len(wrong_way_tracks),
        "direction_review_tracks": sorted(direction_review_tracks - wrong_way_tracks),
        "violation_candidates": events,
        "feature_status": {
            "wrong_way": "configured" if direction_zones else "requires_roi",
            "red_light": "configured" if signal_roi else "requires_roi",
            "wrong_lane": "configured" if lane_zones else "requires_lane_zones",
            "helmet": "configured" if helmet_model else "requires_model",
            "license_plate": "configured" if plate_model else "requires_model_and_ocr",
        },
        "review_required": True,
    }
