// Hình học thuần cho việc chỉnh ROI (tọa độ chuẩn hóa 0..1 theo khung hình gốc).

const clamp01 = (value) => Math.max(0, Math.min(1, value));

// Tọa độ chuẩn hóa của con trỏ so với vùng ảnh thật (đã trừ viền đen của object-fit: contain).
export function normalizedPoint(clientX, clientY, rect) {
  if (!rect || rect.width <= 0 || rect.height <= 0) return null;
  return [clamp01((clientX - rect.left) / rect.width), clamp01((clientY - rect.top) / rect.height)];
}

// Trả về danh sách vùng mới sau khi kéo một điểm điều khiển; các vùng khác giữ nguyên tham chiếu.
// handle: { zoneIndex, kind: 'vertex' | 'start' | 'end', index? }
export function moveZoneHandle(zones, handle, point) {
  return zones.map((zone, zoneIndex) => {
    if (zoneIndex !== handle.zoneIndex) return zone;
    if (handle.kind === 'vertex') {
      return { ...zone, polygon: zone.polygon.map((vertex, index) => (index === handle.index ? point : vertex)) };
    }
    if (handle.kind === 'start') return { ...zone, direction_start: point };
    if (handle.kind === 'end') return { ...zone, direction_end: point };
    return zone;
  });
}

// Xóa một đỉnh; polygon luôn giữ tối thiểu 3 đỉnh.
export function removeZoneVertex(zones, zoneIndex, vertexIndex) {
  return zones.map((zone, index) => (
    index === zoneIndex && zone.polygon.length > 3
      ? { ...zone, polygon: zone.polygon.filter((_, position) => position !== vertexIndex) }
      : zone
  ));
}

// Thêm một đỉnh vào giữa cạnh bắt đầu từ edgeIndex.
export function insertZoneVertex(zones, zoneIndex, edgeIndex, point) {
  return zones.map((zone, index) => {
    if (index !== zoneIndex) return zone;
    const polygon = [...zone.polygon];
    polygon.splice(edgeIndex + 1, 0, point);
    return { ...zone, polygon };
  });
}

// Backend từ chối vector có điểm đầu trùng điểm cuối và polygon suy biến thành đường thẳng.
export function zoneIsValid(zone) {
  const [startX, startY] = zone.direction_start || [];
  const [endX, endY] = zone.direction_end || [];
  if (zone.direction_start && startX === endX && startY === endY) return false;
  const area = zone.polygon.reduce((sum, [x, y], index) => {
    const [nextX, nextY] = zone.polygon[(index + 1) % zone.polygon.length];
    return sum + x * nextY - nextX * y;
  }, 0);
  return zone.polygon.length >= 3 && Math.abs(area) >= 1e-6;
}
