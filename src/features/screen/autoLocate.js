// Tự tìm khung player YouTube cho chế độ MSS: giao diện phủ lần lượt hai lớp màu đánh dấu
// lên iframe, backend chụp màn hình và trả về hình chữ nhật có màu đó (pixel vật lý).

// Hai màu bão hòa khác hẳn nhau: vùng nào chỉ khớp một màu là nội dung trùng màu ngẫu nhiên.
export const MARKER_COLORS = [[255, 0, 200], [0, 229, 255]];

const SAME_RECT_TOLERANCE_PX = 3;

function sameRect(first, second) {
  return first.monitor_index === second.monitor_index
    && ['x', 'y', 'width', 'height'].every((key) => Math.abs(first[key] - second[key]) <= SAME_RECT_TOLERANCE_PX);
}

// Kích thước tìm được phải khớp kích thước iframe (CSS px × DPR); lệch nhiều nghĩa là lớp
// đánh dấu bị che một phần hoặc backend bắt nhầm vùng khác.
function matchesLayout(rect, layout) {
  if (!layout?.width || !layout?.height) return true;
  const dpr = layout.devicePixelRatio || 1;
  return [['width', layout.width * dpr], ['height', layout.height * dpr]].every(
    ([key, expected]) => Math.abs(rect[key] - expected) <= Math.max(8, expected * 0.04),
  );
}

// Chọn vùng xuất hiện ở cả hai lần quét (cùng màn hình, cùng vị trí) và khớp kích thước iframe.
export function pickMarkerRegion(firstMatches, secondMatches, layout = null) {
  const candidates = (firstMatches || []).filter((first) => (
    (secondMatches || []).some((second) => sameRect(first, second)) && matchesLayout(first, layout)
  ));
  if (candidates.length === 0) return null;
  const best = candidates.reduce((largest, item) => (
    item.width * item.height > largest.width * largest.height ? item : largest
  ));
  return {
    monitorIndex: best.monitor_index,
    monitor: best.monitor,
    region: { x: best.x, y: best.y, width: best.width, height: best.height },
  };
}
