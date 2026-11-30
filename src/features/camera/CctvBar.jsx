import { useEffect, useState } from 'react';

function useClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

const pad = (value) => String(value).padStart(2, '0');

// Thanh tiêu đề kiểu CCTV nằm PHÍA TRÊN khung hình (không đè lên video): nhờ vậy nhãn, đồng hồ
// và các nút không lọt vào khung hình mà Screen Capture gửi cho YOLO.
export default function CctvBar({ channel, name, tone = 'live', status, children }) {
  const now = useClock();
  const stamp = `${pad(now.getDate())}-${pad(now.getMonth() + 1)}-${now.getFullYear()} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
  return (
    <div className={`cctv-bar cctv-bar-${tone}`}>
      <span className="cctv-dot" aria-hidden="true" />
      <strong className="cctv-channel">{channel}</strong>
      <span className="cctv-name" title={name}>{name}</span>
      {status && <span className="cctv-status">{status}</span>}
      <span className="cctv-spacer" />
      {children}
      <time className="cctv-clock">{stamp}</time>
    </div>
  );
}
