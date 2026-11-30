"""Tự tìm vùng đèn đỏ trong video: YOLO (class traffic light của COCO) + màu đỏ theo thời gian.

1. Lấy mẫu một số khung trải đều video, tìm các hộp "traffic light".
2. Gom các hộp trùng vị trí qua nhiều khung; chọn cụm đèn xuất hiện ổn định và lớn nhất.
3. Trong hộp đèn đó, tìm khung có nhiều điểm đỏ nhất; vùng đèn = khối đỏ lớn nhất (bóng đỏ).
   Nếu video không có lúc nào đèn đỏ thì đoán bóng trên cùng (đèn dọc) hoặc ngoài cùng bên trái.
"""
import os

TRAFFIC_LIGHT_CLASS = 9  # COCO
SAMPLE_FRAMES = 16
MIN_RED_FRACTION = 0.02


def _red_mask(crop, cv2, np):
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    low = cv2.inRange(hsv, np.array([0, 100, 100]), np.array([12, 255, 255]))
    high = cv2.inRange(hsv, np.array([168, 100, 100]), np.array([180, 255, 255]))
    return cv2.bitwise_or(low, high)


def _iou(first, second):
    x1, y1 = max(first[0], second[0]), max(first[1], second[1])
    x2, y2 = min(first[2], second[2]), min(first[3], second[3])
    overlap = max(0, x2 - x1) * max(0, y2 - y1)
    union = (first[2] - first[0]) * (first[3] - first[1]) + (second[2] - second[0]) * (second[3] - second[1]) - overlap
    return overlap / union if union > 0 else 0.0


def sample_video_frames(path, cv2, count: int = SAMPLE_FRAMES):
    capture = cv2.VideoCapture(str(path))
    try:
        total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if not capture.isOpened() or total <= 0:
            return []
        wanted = sorted({int(index * (total - 1) / max(1, count - 1)) for index in range(count)})
        frames, position = [], 0
        for target in wanted:
            # Đọc tuần tự (grab) thay vì seek: seek theo khung không chính xác với nhiều codec.
            while position < target and capture.grab():
                position += 1
            ok, frame = capture.read()
            position += 1
            if ok:
                frames.append(frame)
        return frames
    finally:
        capture.release()


def detect_light_boxes(frames, model, lock, device):
    """Hộp traffic light [x1, y1, x2, y2, conf] của từng khung."""
    per_frame = []
    for frame in frames:
        with lock:
            result = model.predict(
                frame, classes=[TRAFFIC_LIGHT_CLASS], conf=0.2, imgsz=960, verbose=False, device=device,
            )[0]
        boxes = result.boxes
        rows = []
        if boxes is not None and len(boxes):
            for box, confidence in zip(boxes.xyxy.int().cpu().tolist(), boxes.conf.cpu().tolist()):
                rows.append([*box, float(confidence)])
        per_frame.append(rows)
    return per_frame


def locate_light_roi(frames, boxes_per_frame, cv2, np):
    """Trả về dict {light_roi, box, red_seen, frames_with_light, red_frames} hoặc None nếu không thấy đèn."""
    if not frames:
        return None
    height, width = frames[0].shape[:2]
    clusters = []  # mỗi cụm: danh sách hộp cùng một cột đèn qua các khung
    for rows in boxes_per_frame:
        for row in rows:
            for cluster in clusters:
                if _iou(cluster[0], row) >= 0.4:
                    cluster.append(row)
                    break
            else:
                clusters.append([row])
    # Đèn thật xuất hiện ở nhiều khung; trong số đó ưu tiên đèn lớn (gần camera) nhất.
    # Đèn thật đứng yên nên xuất hiện ở phần lớn các khung; nhận diện lác đác là nhầm (biển, đèn xe).
    stable = [cluster for cluster in clusters if len(cluster) >= max(2, len(frames) // 2)]
    if not stable:
        return None

    def area(cluster):
        return float(np.median([(row[2] - row[0]) * (row[3] - row[1]) for row in cluster]))

    best = max(stable, key=lambda cluster: len(cluster) * area(cluster))
    x1, y1, x2, y2 = (int(np.median([row[index] for row in best])) for index in range(4))
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(width, x2), min(height, y2)
    if x2 - x1 < 10 or y2 - y1 < 16:
        return None  # quá nhỏ để đọc màu bóng đèn một cách tin cậy

    threshold = float(os.getenv("TRAFFIC_RED_SIGNAL_THRESHOLD", "0.08"))
    masks = [_red_mask(frame[y1:y2, x1:x2], cv2, np) for frame in frames]
    # Gộp khối đỏ lớn nhất của mọi khung có đèn đỏ: bóng đỏ có thể lệch vài pixel giữa các khung.
    red_boxes = []
    for mask in masks:
        if cv2.countNonZero(mask) < MIN_RED_FRACTION * mask.size:
            continue
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        blob = max(range(1, count), key=lambda label: stats[label, cv2.CC_STAT_AREA])
        left, top = int(stats[blob, cv2.CC_STAT_LEFT]), int(stats[blob, cv2.CC_STAT_TOP])
        red_boxes.append((left, top, left + int(stats[blob, cv2.CC_STAT_WIDTH]), top + int(stats[blob, cv2.CC_STAT_HEIGHT])))
    red_seen = bool(red_boxes)
    if red_seen:
        bx1, by1 = min(box[0] for box in red_boxes), min(box[1] for box in red_boxes)
        bx2, by2 = max(box[2] for box in red_boxes), max(box[3] for box in red_boxes)
        pad_x, pad_y = max(1, int((bx2 - bx1) * 0.1)), max(1, int((by2 - by1) * 0.1))
        rx1, ry1 = max(0, bx1 - pad_x), max(0, by1 - pad_y)
        rx2, ry2 = min(x2 - x1, bx2 + pad_x), min(y2 - y1, by2 + pad_y)
    elif (y2 - y1) >= (x2 - x1):
        rx1, ry1, rx2, ry2 = 0, 0, x2 - x1, (y2 - y1) // 3      # đèn dọc: bóng đỏ ở trên cùng
    else:
        rx1, ry1, rx2, ry2 = 0, 0, (x2 - x1) // 3, y2 - y1      # đèn ngang: bóng đỏ bên trái
    red_frames = sum(
        1 for mask in masks
        if cv2.countNonZero(mask[ry1:ry2, rx1:rx2]) >= threshold * max(1, (ry2 - ry1) * (rx2 - rx1))
    )
    return {
        "light_roi": [
            round((x1 + rx1) / width, 4), round((y1 + ry1) / height, 4),
            round((x1 + rx2) / width, 4), round((y1 + ry2) / height, 4),
        ],
        "box": [round(x1 / width, 4), round(y1 / height, 4), round(x2 / width, 4), round(y2 / height, 4)],
        "red_seen": bool(red_seen),
        "frames_with_light": len(best),
        "sampled_frames": len(frames),
        "red_frames": red_frames,
    }
