// Tham số phát hiện đi ngược chiều (khớp validate_direction_settings của backend).
export const DEFAULT_DIRECTION_SETTINGS = {
  confidence: 0.25,
  angle_threshold: 135,
  min_distance: 2,
  confirm_frames: 6,
};

export const DIRECTION_SETTING_FIELDS = [
  { key: 'confidence', label: 'Confidence', min: 0.05, max: 0.9, step: 0.05, unit: '', hint: 'Ngưỡng tin cậy để tạo track. Giảm khi xe máy/xe nhỏ bị bỏ sót.' },
  { key: 'angle_threshold', label: 'Ngưỡng góc', min: 95, max: 175, step: 5, unit: '°', hint: 'Góc lệch so với vector cho phép từ đó coi là ngược chiều.' },
  { key: 'min_distance', label: 'Khoảng cách', min: 0.5, max: 20, step: 0.5, unit: '%', hint: 'Quãng đường ngược chiều tối thiểu, tính theo % đường chéo khung hình.' },
  { key: 'confirm_frames', label: 'Số frame xác nhận', min: 3, max: 60, step: 1, unit: '', hint: 'Số khung liên tiếp đi ngược chiều trước khi ghi nhận. Giảm cho video ngắn.' },
];

// Giữ giá trị trong khoảng backend chấp nhận; giá trị hỏng quay về mặc định.
export function normalizeDirectionSettings(settings) {
  const normalized = { ...DEFAULT_DIRECTION_SETTINGS };
  for (const field of DIRECTION_SETTING_FIELDS) {
    const value = Number(settings?.[field.key]);
    if (settings?.[field.key] === null || settings?.[field.key] === undefined || !Number.isFinite(value)) continue;
    const clamped = Math.min(field.max, Math.max(field.min, value));
    normalized[field.key] = field.key === 'confirm_frames' ? Math.round(clamped) : clamped;
  }
  return normalized;
}

// Người dùng thường bấm lại gần điểm đầu để "đóng" polygon: bỏ đỉnh trùng đó.
export function closePolygon(points, tolerance = 0.02) {
  if (points.length < 4) return points;
  const [firstX, firstY] = points[0];
  const [lastX, lastY] = points[points.length - 1];
  return Math.hypot(firstX - lastX, firstY - lastY) <= tolerance ? points.slice(0, -1) : points;
}

// ROI trống trên giao diện => gửi null để backend dùng cấu hình đã lưu của camera.
export function zonesForRequest(zones) {
  return Array.isArray(zones) && zones.length > 0 ? zones : null;
}
