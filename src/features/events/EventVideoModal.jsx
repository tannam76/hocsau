import { X } from 'lucide-react';
import { useState } from 'react';
import { apiMediaUrl } from '../../api.js';

function eventOffsetSeconds(event) {
  if (Number.isFinite(event.video_offset_seconds)) return event.video_offset_seconds;
  const [hours, minutes, seconds] = String(event.time || '').split(':').map(Number);
  const total = hours * 3600 + minutes * 60 + seconds;
  return Number.isFinite(total) ? total : 0;
}

const VIDEO_KIND_LABELS = {
  original: 'Video gốc',
  live: 'Video ghi trực tiếp',
  analysis_result: 'Video đã phân tích',
};

// Cửa sổ phát video của một sự kiện, tua tới đúng thời điểm xảy ra.
export default function EventVideoModal({ event, onClose }) {
  const [error, setError] = useState('');
  if (!event) return null;
  return (
    <div className="video-modal-backdrop" onMouseDown={(mouseEvent) => { if (mouseEvent.target === mouseEvent.currentTarget) onClose(); }}>
      <section className="video-modal" role="dialog" aria-modal="true" aria-labelledby="violation-video-title">
        <div className="video-modal-heading">
          <div><h2 id="violation-video-title">{VIDEO_KIND_LABELS[event.video_kind] || 'Video'} · {event.camera}</h2><p>{event.type} · {event.time} · {event.vehicle}</p></div>
          <button type="button" className="screen-selection-close" aria-label="Đóng video" onClick={onClose}><X size={18} /></button>
        </div>
        {event.video_url ? <video
          className="violation-video-player"
          src={apiMediaUrl(event.video_url)}
          controls
          autoPlay
          onLoadedMetadata={(loadEvent) => {
            const offset = eventOffsetSeconds(event);
            if (offset < loadEvent.currentTarget.duration) loadEvent.currentTarget.currentTime = offset;
          }}
          onError={() => setError('Không tải được video. Tệp có thể đã bị xóa khỏi thư mục uploads hoặc phiên ghi chưa kết thúc.')}
        /> : <div className="video-modal-error">Không có đường dẫn video cho sự kiện này.</div>}
        {error && <div className="video-modal-error" role="alert">{error}</div>}
      </section>
    </div>
  );
}
