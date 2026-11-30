// Tham số nhúng YouTube cho màn hình giám sát: tự phát, tắt tiếng, ẩn thanh điều khiển,
// tắt phím tắt / toàn màn hình / chú thích / video gợi ý. enablejsapi cho phép gửi lệnh playVideo.
const EMBED_PARAMS = {
  autoplay: '1',
  mute: '1',
  controls: '0',
  disablekb: '1',
  fs: '0',
  rel: '0',
  iv_load_policy: '3',
  cc_load_policy: '0',
  playsinline: '1',
  modestbranding: '1',
  enablejsapi: '1',
};

export const YOUTUBE_ORIGIN = 'https://www.youtube.com';

export function youtubeVideoId(url) {
  const match = /\/embed\/([A-Za-z0-9_-]{6,})/.exec(String(url || ''));
  return match ? match[1] : '';
}

export function youtubeEmbedUrl(url, pageOrigin = '') {
  const videoId = youtubeVideoId(url);
  if (!videoId) return String(url || '');
  const params = new URLSearchParams(EMBED_PARAMS);
  if (/^https?:\/\//.test(pageOrigin)) params.set('origin', pageOrigin);
  return `${YOUTUBE_ORIGIN}/embed/${videoId}?${params}`;
}

// Lệnh của YouTube IFrame API gửi qua postMessage (không cần nạp script API).
export function youtubeCommand(func, args = []) {
  return JSON.stringify({ event: 'command', func, args });
}
