import { useEffect, useRef, useState } from 'react';
import { getVideoContentRect } from '../../utils/dom.js';
import { insertZoneVertex, moveZoneHandle, normalizedPoint, removeZoneVertex } from './roiGeometry.js';

const HANDLE_RADIUS_PX = 7;
const toPoints = (polygon) => polygon.map(([x, y]) => `${x * 1000},${y * 1000}`).join(' ');

// Lớp ROI phủ lên <video> hoặc <img> (video tải lên, Screen Capture, camera IP).
// - Đang vẽ (drawStage): mỗi lần bấm gửi một điểm chuẩn hóa qua onDrawPoint.
// - Không vẽ: kéo đỉnh polygon / hai đầu mũi tên để chỉnh; bấm đúp đỉnh để xóa, bấm đúp cạnh để thêm đỉnh.
export default function RoiOverlay({
  targetRef, zones, laneZones = [], draft, drawStage, onDrawPoint, onDrawMove, onZonesChange, onEditEnd,
}) {
  const svgRef = useRef(null);
  const dragRef = useRef(null);
  const [box, setBox] = useState(null);

  useEffect(() => {
    let frame = 0;
    const measure = () => {
      const target = targetRef.current;
      const content = getVideoContentRect(target);
      const parent = target?.parentElement?.getBoundingClientRect();
      const next = content && parent
        ? {
            left: Math.round(content.left - parent.left), top: Math.round(content.top - parent.top),
            width: Math.round(content.width), height: Math.round(content.height),
          }
        : null;
      setBox((current) => (JSON.stringify(current) === JSON.stringify(next) ? current : next));
    };
    const schedule = () => { window.cancelAnimationFrame(frame); frame = window.requestAnimationFrame(measure); };
    const target = targetRef.current;
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(schedule);
    if (target) observer?.observe(target);
    target?.addEventListener('load', schedule);
    target?.addEventListener('loadedmetadata', schedule);
    window.addEventListener('resize', schedule);
    // Khung live đầu tiên đến sau khi component mount, và khung ghim đổi bố cục: đo lại định kỳ.
    const timer = window.setInterval(measure, 500);
    measure();
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearInterval(timer);
      observer?.disconnect();
      target?.removeEventListener('load', schedule);
      target?.removeEventListener('loadedmetadata', schedule);
      window.removeEventListener('resize', schedule);
    };
  });

  if (!box || box.width < 8 || box.height < 8) return null;
  const hasShapes = zones.length > 0 || laneZones.length > 0 || draft.polygon.length > 0 || draft.directionStart;
  if (!hasShapes && !drawStage) return null;

  const pointOf = (event) => normalizedPoint(event.clientX, event.clientY, svgRef.current?.getBoundingClientRect());
  const radiusX = HANDLE_RADIUS_PX * 1000 / box.width;
  const radiusY = HANDLE_RADIUS_PX * 1000 / box.height;
  const editable = !drawStage && typeof onZonesChange === 'function';

  const startDrag = (event, handle) => {
    if (!editable || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    dragRef.current = { ...handle, moved: false };
  };
  const drag = (event) => {
    const handle = dragRef.current;
    const point = handle && pointOf(event);
    if (!point) return;
    handle.moved = true;
    onZonesChange(moveZoneHandle(zones, handle, point));
  };
  const endDrag = () => {
    const handle = dragRef.current;
    if (!handle) return;
    dragRef.current = null;
    // Chỉ bấm (không kéo) thì không có gì thay đổi để lưu.
    if (handle.moved) onEditEnd?.(zones);
  };
  const handleProps = (handle) => ({
    rx: radiusX,
    ry: radiusY,
    onPointerDown: (event) => startDrag(event, handle),
    onPointerMove: drag,
    onPointerUp: endDrag,
    onPointerCancel: endDrag,
  });

  return (
    <svg
      ref={svgRef}
      className={`direction-overlay ${drawStage ? 'direction-overlay-drawing' : ''}`}
      viewBox="0 0 1000 1000"
      preserveAspectRatio="none"
      style={{ left: `${box.left}px`, top: `${box.top}px`, width: `${box.width}px`, height: `${box.height}px` }}
      onPointerDown={drawStage ? (event) => {
        const point = event.button === 0 && pointOf(event);
        if (point) { event.preventDefault(); onDrawPoint(point); }
      } : undefined}
      onPointerMove={drawStage ? (event) => { const point = pointOf(event); if (point) onDrawMove?.(point); } : undefined}
    >
      <defs><marker id="direction-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto"><path d="M0,0 L0,6 L7,3 z" /></marker></defs>
      {laneZones.map((zone, index) => <g className="lane-zone-shape" key={`lane-shape-${index}`}>
        <polygon points={toPoints(zone.polygon)} />
        <text x={zone.polygon[0][0] * 1000} y={zone.polygon[0][1] * 1000}>{zone.name}</text>
      </g>)}
      {zones.map((zone, zoneIndex) => <g className="direction-zone-shape" key={zone.id}>
        <polygon points={toPoints(zone.polygon)} />
        {editable && zone.polygon.map(([x, y], index) => {
          const [nextX, nextY] = zone.polygon[(index + 1) % zone.polygon.length];
          return <line
            key={`edge-${index}`}
            className="direction-edge-hit"
            x1={x * 1000} y1={y * 1000} x2={nextX * 1000} y2={nextY * 1000}
            onDoubleClick={(event) => {
              const point = pointOf(event);
              if (point) {
                const next = insertZoneVertex(zones, zoneIndex, index, point);
                onZonesChange(next);
                onEditEnd?.(next);
              }
            }}
          ><title>Bấm đúp để thêm đỉnh</title></line>;
        })}
        <line className="direction-vector" x1={zone.direction_start[0] * 1000} y1={zone.direction_start[1] * 1000} x2={zone.direction_end[0] * 1000} y2={zone.direction_end[1] * 1000} markerEnd="url(#direction-arrow)" />
        <text x={zone.polygon[0][0] * 1000} y={zone.polygon[0][1] * 1000}>{zone.name}</text>
        {editable && <>
          {zone.polygon.map(([x, y], index) => <ellipse
            key={`vertex-${index}`}
            className="direction-handle"
            cx={x * 1000} cy={y * 1000}
            {...handleProps({ zoneIndex, kind: 'vertex', index })}
            onDoubleClick={() => {
              const next = removeZoneVertex(zones, zoneIndex, index);
              onZonesChange(next);
              onEditEnd?.(next);
            }}
          ><title>Kéo để di chuyển đỉnh · bấm đúp để xóa</title></ellipse>)}
          <ellipse className="direction-handle direction-handle-vector" cx={zone.direction_start[0] * 1000} cy={zone.direction_start[1] * 1000} {...handleProps({ zoneIndex, kind: 'start' })}><title>Kéo điểm đầu mũi tên</title></ellipse>
          <ellipse className="direction-handle direction-handle-vector" cx={zone.direction_end[0] * 1000} cy={zone.direction_end[1] * 1000} {...handleProps({ zoneIndex, kind: 'end' })}><title>Kéo điểm cuối mũi tên (chiều được phép)</title></ellipse>
        </>}
      </g>)}
      {draft.polygon.length > 0 && <g className="direction-zone-draft">
        <polyline points={toPoints(draft.polygon)} />
        {draft.polygon.map(([x, y], index) => <ellipse key={`polygon-${index}`} cx={x * 1000} cy={y * 1000} rx={radiusX} ry={radiusY} />)}
      </g>}
      {draft.directionStart && <g className="direction-vector-draft">
        <ellipse cx={draft.directionStart[0] * 1000} cy={draft.directionStart[1] * 1000} rx={radiusX * 1.3} ry={radiusY * 1.3} />
        {draft.directionEnd && <line x1={draft.directionStart[0] * 1000} y1={draft.directionStart[1] * 1000} x2={draft.directionEnd[0] * 1000} y2={draft.directionEnd[1] * 1000} markerEnd="url(#direction-arrow)" />}
      </g>}
    </svg>
  );
}
