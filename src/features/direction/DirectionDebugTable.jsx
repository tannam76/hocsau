import { apiMediaUrl } from '../../api.js';

const STATE_LABELS = { violation: 'Vi phạm', review: 'Cần rà soát', normal: 'Bình thường' };

// Kết quả đi ngược chiều của một lần phân tích: ảnh bằng chứng + bảng debug từng track trong ROI.
export default function DirectionDebugTable({ result }) {
  if (!result) return null;
  const wrongWay = (result.violation_candidates || []).filter((event) => event.type === 'Đi ngược chiều');
  const tracks = result.direction_debug || [];
  const settings = result.direction_settings;
  return (
    <div className="direction-result">
      {settings && <div className="direction-result-settings">Đi ngược chiều: <strong>{result.wrong_way_vehicles || 0}</strong> xe · conf {settings.confidence} · góc ≥ {settings.angle_threshold}° · khoảng cách ≥ {settings.min_distance}% · {settings.confirm_frames} frame{result.detector ? ` · imgsz ${result.detector.image_size}` : ''}</div>}
      {wrongWay.length > 0 && <div className="direction-evidence-list">{wrongWay.map((event) => (
        <a className="direction-evidence" key={`${event.track_id}-${event.frame}`} href={event.evidence_url ? apiMediaUrl(event.evidence_url) : undefined} target="_blank" rel="noreferrer">
          {event.evidence_url && <img src={apiMediaUrl(event.evidence_url)} alt={`Ảnh bằng chứng ${event.vehicle} #${event.track_id} đi ngược chiều`} loading="lazy" />}
          <span>{event.vehicle} #{event.track_id} · {event.time_seconds}s · lệch {event.angle}°</span>
        </a>
      ))}</div>}
      {result.debug && <div className="direction-debug-table">
        <table>
          <thead><tr><th>Track</th><th>Xe</th><th>Trạng thái</th><th>Góc lệch</th><th>Vector (px/frame)</th><th>Frame ngược</th><th>Quãng đường</th><th>Nguyên nhân</th></tr></thead>
          <tbody>{tracks.map((track) => (
            <tr key={track.track_id} className={`direction-debug-${track.state}`}>
              <td>#{track.track_id}</td>
              <td>{track.vehicle}</td>
              <td>{STATE_LABELS[track.state] || track.state}</td>
              <td>{track.max_angle === null || track.max_angle === undefined ? '–' : `${track.max_angle}°`}</td>
              <td>{track.vector ? `(${track.vector[0]}, ${track.vector[1]})` : '–'}</td>
              <td>{track.max_wrong_frames}/{track.confirm_frames}</td>
              <td>{track.displacement}/{track.min_distance}px</td>
              <td>{track.last_roi_reason_text || track.reason_text}</td>
            </tr>
          ))}</tbody>
        </table>
        {tracks.length === 0 && <div className="video-roi-help">Không có track nào đi vào ROI. Kiểm tra lại vị trí polygon hoặc giảm Confidence để bắt được xe nhỏ.</div>}
      </div>}
    </div>
  );
}
