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


DEFAULT_DIRECTION_SETTINGS = {
    "confidence": 0.25,       # ngưỡng tin cậy để tạo/giữ track
    "angle_threshold": 135.0,  # độ: góc lệch so với vector cho phép từ đó coi là ngược chiều
    "min_distance": 2.0,       # % đường chéo khung hình: quãng đường ngược chiều tối thiểu
    "confirm_frames": 6,       # số khung liên tiếp ngược chiều để xác nhận
}
DIRECTION_SETTING_LIMITS = {
    "confidence": (0.05, 0.9),
    "angle_threshold": (95.0, 175.0),
    "min_distance": (0.5, 20.0),
    "confirm_frames": (3, 60),
}
DIRECTION_REASONS = {
    "outside_roi": "Ngoài ROI",
    "collecting": "Đang thu thập lịch sử tọa độ",
    "track_gap": "Mất dấu quá lâu, tính lại từ đầu",
    "stationary": "Đứng yên hoặc di chuyển quá ít",
    "direction_ok": "Đi đúng chiều",
    "ambiguous_angle": "Góc lệch chưa vượt ngưỡng",
    "confirming": "Chưa đủ số khung xác nhận",
    "distance_short": "Quãng đường ngược chiều chưa đủ",
    "not_straight": "Quỹ đạo ngược chiều không ổn định",
    "allowed_motion_seen": "Đã đi đúng chiều trước đó (quay đầu/lùi xe), cần rà soát",
    "confirmed": "Đã xác nhận đi ngược chiều",
}


def validate_direction_settings(settings=None) -> dict:
    """Chuẩn hóa tham số phát hiện ngược chiều; thiếu trường nào dùng mặc định trường đó."""
    if settings is None:
        return dict(DEFAULT_DIRECTION_SETTINGS)
    if not isinstance(settings, dict):
        raise ValueError("direction_settings cần là một đối tượng cấu hình.")
    unknown = set(settings) - set(DEFAULT_DIRECTION_SETTINGS)
    if unknown:
        raise ValueError(f"direction_settings có trường không hỗ trợ: {', '.join(sorted(unknown))}.")
    normalized = dict(DEFAULT_DIRECTION_SETTINGS)
    for key, value in settings.items():
        if value is None:
            continue
        low, high = DIRECTION_SETTING_LIMITS[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"direction_settings.{key} cần là một số.")
        if not low <= value <= high:
            raise ValueError(f"direction_settings.{key} cần nằm trong khoảng {low}..{high}.")
        normalized[key] = int(round(value)) if key == "confirm_frames" else float(value)
    return normalized


def _polygon_area(polygon):
    return abs(sum(
        polygon[index][0] * polygon[(index + 1) % len(polygon)][1]
        - polygon[(index + 1) % len(polygon)][0] * polygon[index][1]
        for index in range(len(polygon))
    ))


class DirectionRuleTracker:
    """Phát hiện đi ngược chiều theo ROI polygon + vector hướng cho phép.

    Hướng di chuyển thực tế được tính từ lịch sử tọa độ của track (vector từ vị trí
    cách đây vài khung tới vị trí hiện tại) rồi so với vector cho phép bằng cosine
    similarity. Luật này không phụ thuộc vạch đếm hay vùng đèn tín hiệu.
    """

    SMOOTHING_STEPS = 4   # số bước lịch sử dùng để làm mượt vector chuyển động
    MAX_GAP_FRAMES = 5    # mất dấu lâu hơn thì bỏ bằng chứng cũ
    REVIEW_BAND_DEGREES = 30.0

    def __init__(self, zones, width, height, settings=None):
        self.zones = validate_direction_zones(zones)
        self.settings = validate_direction_settings(settings)
        self.width = width
        self.height = height
        self.diagonal = math.hypot(width, height)
        self.minimum_step = max(1.5, self.diagonal * 0.0025)
        self.minimum_displacement = max(12.0, self.diagonal * self.settings["min_distance"] / 100)
        self.confirm_frames = self.settings["confirm_frames"]
        self.angle_threshold = self.settings["angle_threshold"]
        self.review_angle = max(90.0, self.angle_threshold - self.REVIEW_BAND_DEGREES)
        self.history = {}
        self.evidence = {}
        self.debug_info = {}
        self.confirmed_tracks = set()

    def _matching_zone(self, point):
        normalized = (point[0] / self.width, point[1] / self.height)
        matches = [
            zone for zone in self.zones
            if _point_in_polygon(normalized, zone["polygon"])
        ]
        if not matches:
            return None
        return min(matches, key=lambda zone: _polygon_area(zone["polygon"]))

    def _allowed_vector(self, zone):
        start = zone["direction_start"]
        end = zone["direction_end"]
        return ((end[0] - start[0]) * self.width, (end[1] - start[1]) * self.height)

    def _note(self, track_id, zone_id, state, reason, evidence=None, **values):
        previous = self.debug_info.get(track_id, {})
        info = {
            "track_id": track_id,
            "zone_id": zone_id,
            "state": state,
            "reason": reason,
            "reason_text": DIRECTION_REASONS[reason],
            "vector": None,
            "angle": None,
            "cosine": None,
            "displacement": 0.0,
            "wrong_frames": evidence["wrong_streak"] if evidence else 0,
            "confirm_frames": self.confirm_frames,
            "min_distance": round(self.minimum_displacement, 1),
            "angle_threshold": self.angle_threshold,
            "frames_in_roi": previous.get("frames_in_roi", 0) + (1 if zone_id else 0),
            "max_wrong_frames": previous.get("max_wrong_frames", 0),
            "max_angle": previous.get("max_angle"),
            # Lý do gần nhất khiến track (đang ở trong ROI) chưa bị xác nhận.
            "last_roi_reason": previous.get("last_roi_reason"),
            "last_roi_zone_id": previous.get("last_roi_zone_id"),
        }
        info.update(values)
        info["max_wrong_frames"] = max(info["max_wrong_frames"], info["wrong_frames"])
        if info["angle"] is not None:
            info["max_angle"] = max(info["max_angle"] or 0.0, info["angle"])
        if zone_id:
            info["last_roi_reason"] = reason
            info["last_roi_zone_id"] = zone_id
        self.debug_info[track_id] = info
        return state, zone_id

    def update(self, track_id, point, frame_index):
        path = self.history.setdefault(track_id, deque(maxlen=64))
        path.append(point)
        if track_id in self.confirmed_tracks:
            previous = self.debug_info.get(track_id, {})
            zone = self._matching_zone(point)
            self._note(
                track_id, zone["id"] if zone else None, "violation", "confirmed",
                **{key: previous.get(key) for key in ("vector", "angle", "cosine")},
                displacement=previous.get("displacement", 0.0), wrong_frames=previous.get("wrong_frames", 0),
            )
            return "violation", None

        zone = self._matching_zone(point)
        if zone is None:
            self.evidence.pop(track_id, None)
            return self._note(track_id, None, "normal", "outside_roi")

        zone_id = zone["id"]
        evidence = self.evidence.get(track_id)
        if evidence is None or evidence["zone_id"] != zone_id:
            evidence = {
                "zone_id": zone_id,
                "points": deque([point], maxlen=64),
                "last_frame": frame_index,
                "last_motion_frame": frame_index,
                "wrong_streak": 0,
                "wrong_start": None,
                "wrong_path": 0.0,
                "review_streak": 0,
                "review_start": None,
                "allowed_motion_seen": False,
                "review": False,
            }
            self.evidence[track_id] = evidence
            return self._note(track_id, zone_id, "normal", "collecting", evidence)

        def clear_streaks():
            evidence["wrong_streak"] = 0
            evidence["wrong_start"] = None
            evidence["wrong_path"] = 0.0
            evidence["review_streak"] = 0
            evidence["review_start"] = None
            evidence["review"] = False

        gap = frame_index - evidence["last_frame"]
        evidence["last_frame"] = frame_index
        points = evidence["points"]
        if gap > self.MAX_GAP_FRAMES:
            clear_streaks()
            points.clear()
            points.append(point)
            evidence["allowed_motion_seen"] = False
            evidence["last_motion_frame"] = frame_index
            return self._note(track_id, zone_id, "normal", "track_gap", evidence)

        previous_point = points[-1]
        points.append(point)
        steps = min(len(points) - 1, self.SMOOTHING_STEPS)
        reference = points[-1 - steps]
        motion = (point[0] - reference[0], point[1] - reference[1])
        if math.hypot(*motion) < self.minimum_step:
            if frame_index - evidence["last_motion_frame"] > 4:
                clear_streaks()
            return self._note(
                track_id, zone_id, "review" if evidence["review"] else "normal", "stationary", evidence,
            )
        evidence["last_motion_frame"] = frame_index

        allowed = self._allowed_vector(zone)
        similarity = max(-1.0, min(1.0, _cosine_similarity(motion, allowed)))
        angle = math.degrees(math.acos(similarity))
        measured = {
            "vector": [round(motion[0] / steps, 2), round(motion[1] / steps, 2)],
            "angle": round(angle, 1),
            "cosine": round(similarity, 3),
        }

        if angle < self.review_angle:
            if similarity > 0.35:
                evidence["allowed_motion_seen"] = True
            clear_streaks()
            return self._note(track_id, zone_id, "normal", "direction_ok", evidence, **measured)

        if angle < self.angle_threshold:
            evidence["wrong_streak"] = 0
            evidence["wrong_start"] = None
            evidence["wrong_path"] = 0.0
            if evidence["review_streak"] == 0:
                evidence["review_start"] = previous_point
            evidence["review_streak"] += 1
            displacement = math.dist(evidence["review_start"], point)
            evidence["review"] = (
                evidence["review_streak"] >= 4 and displacement >= self.minimum_displacement
            )
            return self._note(
                track_id, zone_id, "review" if evidence["review"] else "normal", "ambiguous_angle",
                evidence, displacement=round(displacement, 1), **measured,
            )

        evidence["review_streak"] = 0
        evidence["review_start"] = None
        if evidence["wrong_streak"] == 0:
            evidence["wrong_start"] = previous_point
            evidence["wrong_path"] = 0.0
        evidence["wrong_streak"] += 1
        evidence["wrong_path"] += math.dist(previous_point, point)
        start = evidence["wrong_start"]
        displacement = math.dist(start, point)
        net_motion = (point[0] - start[0], point[1] - start[1])
        straightness = displacement / evidence["wrong_path"] if evidence["wrong_path"] else 0.0
        net_angle = math.degrees(math.acos(max(-1.0, min(1.0, _cosine_similarity(net_motion, allowed)))))
        far_enough = displacement >= self.minimum_displacement
        evidence["review"] = evidence["wrong_streak"] >= max(3, self.confirm_frames // 2) and far_enough
        state = "review" if evidence["review"] else "normal"
        measured["displacement"] = round(displacement, 1)

        if evidence["wrong_streak"] < self.confirm_frames:
            reason = "confirming"
        elif not far_enough:
            reason = "distance_short"
        elif straightness < 0.8 or net_angle < self.angle_threshold:
            reason = "not_straight"
        elif evidence["allowed_motion_seen"]:
            reason = "allowed_motion_seen"
        else:
            self.confirmed_tracks.add(track_id)
            return self._note(track_id, zone_id, "violation", "confirmed", evidence, **measured)
        return self._note(track_id, zone_id, state, reason, evidence, **measured)

    def trajectory(self, track_id):
        return list(self.history.get(track_id, ()))

    def debug(self, track_id):
        """Thông tin gỡ lỗi của lần cập nhật gần nhất (vector, góc lệch, lý do)."""
        return dict(self.debug_info.get(track_id, {}))

    def forget(self, track_ids):
        for track_id in track_ids:
            self.history.pop(track_id, None)
            self.evidence.pop(track_id, None)
            self.debug_info.pop(track_id, None)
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
