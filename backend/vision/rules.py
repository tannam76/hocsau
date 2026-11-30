"""Luật giao thông dùng chung cho phân tích video và nguồn live."""
import json
import math
import os
import re
from collections import deque


VEHICLE_CLASSES = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
DIRECTIONS = {"down": ("y", 1), "up": ("y", -1), "right": ("x", 1), "left": ("x", -1)}
VEHICLE_LABELS = {
    "car": "Ô tô",
    "motorcycle": "Xe máy",
    "bus": "Xe buýt",
    "truck": "Xe tải",
}


NO_HELMET_TERMS = ("no helmet", "without helmet", "nohelmet", "withouthelmet")


def is_no_helmet_class(name) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", str(name).lower()).strip()
    compact = normalized.replace(" ", "")
    return any(term in normalized or term.replace(" ", "") in compact for term in NO_HELMET_TERMS)


def crossing_matches_direction(old_side: int, new_side: int, allowed_sign: int) -> bool:
    """True when a track crossed the line moving in the allowed direction.

    Sides are -1 (before the line on the axis) and 1 (after). Moving from -1 to 1
    means increasing x/y, which matches ``allowed_sign == 1``.
    """
    return (new_side - old_side) * allowed_sign > 0


def validate_signal_roi(roi):
    if roi is not None and (
        not isinstance(roi, list)
        or len(roi) != 4
        or not all(isinstance(value, (int, float)) and 0 <= value <= 1 for value in roi)
        or roi[0] >= roi[2]
        or roi[1] >= roi[3]
    ):
        raise RuntimeError("TRAFFIC_LIGHT_ROI phải là [x1,y1,x2,y2] chuẩn hóa trong khoảng 0..1.")
    return roi


def configured_json(name: str, default):
    raw_value = os.getenv(name)
    if not raw_value:
        return default
    try:
        return json.loads(raw_value)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{name} phải là JSON hợp lệ: {error}") from error


def make_event(track_id: int, vehicle_type: str, kind: str, frame: int, fps: float, **details):
    return {
        "track_id": track_id,
        "vehicle": VEHICLE_LABELS.get(vehicle_type, vehicle_type),
        "type": kind,
        "review_required": True,
        "frame": frame,
        "time_seconds": round(frame / fps, 2),
        **details,
    }


def red_signal_active(frame, roi, cv2) -> bool:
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


def detection_belongs_to_vehicle(detection_box, vehicle_box) -> bool:
    center_x = (detection_box[0] + detection_box[2]) / 2
    center_y = (detection_box[1] + detection_box[3]) / 2
    return (
        vehicle_box[0] <= center_x <= vehicle_box[2]
        and vehicle_box[1] <= center_y <= vehicle_box[3]
    )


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
            evidence["review_points"].clear()
            evidence["review"] = False
            evidence["allowed_motion_seen"] = False
            evidence["last_motion_frame"] = frame_index
            return "normal", zone_id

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


def draw_direction_zones(frame, zones, cv2, np):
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


def validate_lane_zones(lane_zones):
    """Kiểm tra vùng làn (polygon chuẩn hóa + loại xe được phép)."""
    if not isinstance(lane_zones, list):
        raise RuntimeError("TRAFFIC_LANE_ZONES phải là một JSON array.")
    for zone in lane_zones:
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
            vehicle_type not in VEHICLE_CLASSES.values() for vehicle_type in allowed_classes
        ):
            raise RuntimeError("allowed_classes chỉ nhận car, motorcycle, bus hoặc truck.")
        if zone.get("direction") is not None and (
            not isinstance(zone["direction"], str) or zone["direction"] not in DIRECTIONS
        ):
            raise RuntimeError("Hướng vùng làn chỉ nhận down, up, left hoặc right.")
    return lane_zones


def processing_size(width: int, height: int, max_side: int = 1280):
    """Kích thước xử lý: tối đa 1280px cạnh dài, luôn chẵn (cho H.264)."""
    scale = min(1.0, max_side / max(width, height))
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)
