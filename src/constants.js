// Hằng số dùng chung cho giao diện.
import {
  BadgeAlert, Camera, ChartNoAxesCombined, FileVideo2, LayoutDashboard,
} from 'lucide-react';

export const CAMERA_ID_PATTERN = /^[A-Za-z0-9._:-]{1,128}$/;

export const navItems = [
  { label: 'Phân tích video', icon: FileVideo2, target: 'video-analysis' },
  { label: 'Tổng quan', icon: LayoutDashboard, target: 'overview' },
  { label: 'Camera', icon: Camera, target: 'camera-workspace' },
  { label: 'Vi phạm', icon: BadgeAlert, target: 'event-history' },
  { label: 'Thống kê', icon: ChartNoAxesCombined, target: 'traffic-stats' },
];

export const eventColors = {
  'Vượt đèn đỏ': '#e56450',
  'Không đội mũ bảo hiểm': '#efa64f',
  'Đi sai làn': '#72a88b',
  'Đi ngược chiều': '#778ac1',
  'Cần phân tích lại hướng': '#d6a542',
};

export const publicCameraSources = [
  { name: 'Camera PTZ · Phương Trần', url: 'https://www.youtube.com/embed/G_G8A6JU_LI?autoplay=1&mute=1&controls=1&rel=0', type: 'embed', provider: '0511.vn', sourcePage: 'https://camera.0511.vn/camera.html' },
  { name: 'Cổng trường Nguyễn Huệ', url: 'https://www.youtube.com/embed/sJvEFrG0wq0?autoplay=1&mute=1&controls=1&rel=0', type: 'embed', provider: '0511.vn', sourcePage: 'https://camera.0511.vn/camera.html' },
  { name: 'Cổng sau Bệnh viện C', url: 'https://www.youtube.com/embed/oif_zZFIfB4?autoplay=1&mute=1&controls=1&rel=0', type: 'embed', provider: '0511.vn', sourcePage: 'https://camera.0511.vn/camera.html' },
  { name: 'Nút giao phía tây Cầu Rồng', url: 'https://www.youtube.com/embed/beyHoeJZlAI?autoplay=1&mute=1&controls=1&rel=0', type: 'embed', provider: '0511.vn', sourcePage: 'https://camera.0511.vn/camera.html' },
  { name: 'Công trình Bệnh viện Đà Nẵng', url: 'https://www.youtube.com/embed/x8tUUv-NGXs?autoplay=1&mute=1&controls=1&rel=0', type: 'embed', provider: '0511.vn', sourcePage: 'https://camera.0511.vn/camera.html' },
  { name: 'Cổng trường Lý Tự Trọng', url: 'https://www.youtube.com/embed/RUrUS1JluRs?autoplay=1&mute=1&controls=1&rel=0', type: 'embed', provider: '0511.vn', sourcePage: 'https://camera.0511.vn/camera.html' },
  { name: 'Camera PTZ Khách sạn Hải Triều', url: 'https://www.youtube.com/embed/MeimXMs6t1o?autoplay=1&mute=1&controls=1&rel=0', type: 'embed', provider: '0511.vn', sourcePage: 'https://camera.0511.vn/camera.html' },
  { name: 'Góc nhìn Cầu Trần Thị Lý', url: 'https://www.youtube.com/embed/qv_qe9n1Gx4?autoplay=1&mute=1&controls=1&rel=0', type: 'embed', provider: '0511.vn', sourcePage: 'https://camera.0511.vn/camera.html' },
];

// Loại xe cho vùng làn (khớp VEHICLE_CLASSES của backend).
export const LANE_CLASS_OPTIONS = [
  { value: 'car', label: 'Ô tô' },
  { value: 'motorcycle', label: 'Xe máy' },
  { value: 'bus', label: 'Xe buýt' },
  { value: 'truck', label: 'Xe tải' },
];

// Mã camera riêng cho từng nguồn YouTube (ví dụ yt-G_G8A6JU_LI) để cấu hình ROI không dùng chung.
export function cameraIdForSource(source) {
  const videoId = source?.url?.split('/embed/')[1]?.split('?')[0] || '';
  const safe = videoId.replace(/[^A-Za-z0-9._:-]/g, '').slice(0, 100);
  return safe ? `yt-${safe}` : 'camera-01';
}
