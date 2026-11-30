"""Tìm khung player trên ảnh chụp màn hình bằng lớp màu đánh dấu do giao diện phủ lên.

Giao diện phủ tạm một hình chữ nhật đặc một màu lên iframe YouTube; backend chụp màn hình
(pixel vật lý) và tìm hình chữ nhật có màu đó. Cách này không phụ thuộc DPR, thanh công cụ
trình duyệt hay vị trí cửa sổ, và hoạt động trên nhiều màn hình.
"""

MIN_REGION_SIZE = 64
COLOR_TOLERANCE = 60
MIN_FILL_RATIO = 0.85


def validate_marker_color(color) -> tuple[int, int, int]:
    if (
        not isinstance(color, (list, tuple))
        or len(color) != 3
        or any(isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255 for value in color)
    ):
        raise ValueError("Màu đánh dấu cần là [r, g, b] với giá trị nguyên 0..255.")
    if max(color) - min(color) < 120:
        # Màu xám/nhạt rất dễ trùng với nội dung thật trên màn hình.
        raise ValueError("Màu đánh dấu cần là màu bão hòa (chênh lệch kênh >= 120).")
    return tuple(color)


def find_marker_rect(frame_bgr, color_rgb, cv2, np, tolerance: int = COLOR_TOLERANCE):
    """Hình chữ nhật đặc lớn nhất có màu ``color_rgb`` trong ảnh BGR; None nếu không thấy.

    Trả về {"x", "y", "width", "height", "fill"} theo pixel của ảnh.
    """
    red, green, blue = color_rgb
    target = np.array([blue, green, red], dtype=np.int16)
    lower = np.clip(target - tolerance, 0, 255).astype(np.uint8)
    upper = np.clip(target + tolerance, 0, 255).astype(np.uint8)
    mask = cv2.inRange(frame_bgr, lower, upper)
    if cv2.countNonZero(mask) < MIN_REGION_SIZE * MIN_REGION_SIZE * MIN_FILL_RATIO:
        return None
    # Mở hình thái học: bỏ các điểm ảnh lẻ trùng màu dính vào mép khung (và giảm số vùng phải xét).
    cleaned = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), dtype=np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(cleaned, connectivity=4)
    if count < 2:
        return None
    stats = stats[1:]
    widths, heights, areas = stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT], stats[:, cv2.CC_STAT_AREA]
    solid = (
        (widths >= MIN_REGION_SIZE) & (heights >= MIN_REGION_SIZE)
        & (areas >= MIN_FILL_RATIO * widths * heights)
    )
    if not solid.any():
        return None
    index = int(np.argmax(np.where(solid, areas, 0)))
    x, y, width, height = (int(stats[index, key]) for key in (
        cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT,
    ))
    # Chốt mép theo hàng/cột có ít nhất nửa số điểm ảnh trùng màu (góc bo tròn không làm lệch khung).
    inside = cleaned[y:y + height, x:x + width] > 0
    rows = np.flatnonzero(inside.sum(axis=1) >= width / 2)
    columns = np.flatnonzero(inside.sum(axis=0) >= height / 2)
    if rows.size == 0 or columns.size == 0:
        return None
    x, width = x + int(columns[0]), int(columns[-1] - columns[0] + 1)
    y, height = y + int(rows[0]), int(rows[-1] - rows[0] + 1)
    if width < MIN_REGION_SIZE or height < MIN_REGION_SIZE:
        return None
    fill = float(inside[rows[0]:rows[-1] + 1, columns[0]:columns[-1] + 1].mean())
    return {"x": x, "y": y, "width": width, "height": height, "fill": round(fill, 3)}
