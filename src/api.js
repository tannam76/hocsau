const configuredApiBase = import.meta.env?.VITE_API_BASE_URL?.trim();
const configuredApiToken = import.meta.env?.VITE_API_TOKEN?.trim();

// Mặc định gọi API cùng origin với giao diện (Vite proxy khi dev, backend phục vụ dist khi
// triển khai) để cookie phiên đăng nhập được gửi kèm. Ngoài trình duyệt (test) dùng 127.0.0.1:8000.
const defaultApiBase = typeof window !== 'undefined' && window.location?.origin?.startsWith('http')
  ? window.location.origin
  : 'http://127.0.0.1:8000';

export const API_BASE_URL = (configuredApiBase || defaultApiBase)
  .replace(/\/+$/, '');

export const UNAUTHORIZED_EVENT = 'trafficmind:unauthorized';

export function apiUrl(path) {
  return `${API_BASE_URL}/${String(path).replace(/^\/+/, '')}`;
}

export const API_TOKEN = configuredApiToken || '';

// <video src>, <a href>: trình duyệt không gửi được header nên token đi qua ?access_token=.
export function apiMediaUrl(path, token = configuredApiToken) {
  if (!path) return '';
  const url = new URL(apiUrl(path));
  if (token) {
    url.searchParams.set('access_token', token);
  }
  return url.toString();
}

export function apiWebSocketUrl(path, token = configuredApiToken) {
  const url = new URL(apiUrl(path));
  if (token) {
    url.searchParams.set('access_token', token);
  }
  return url.toString().replace(/^http(s?):/i, (_, secure) => (secure ? 'wss:' : 'ws:'));
}

export function apiHeaders(headers = {}, token = configuredApiToken) {
  const merged = new Headers(headers);
  if (token) {
    merged.set('X-API-Token', token);
  }
  return merged;
}

export async function apiFetch(path, init = {}) {
  const response = await fetch(apiUrl(path), {
    credentials: 'include',
    ...init,
    headers: apiHeaders(init.headers),
  });
  if (response.status === 401 && typeof window !== 'undefined' && !String(path).includes('/api/auth/')) {
    // Phiên hết hạn hoặc chưa đăng nhập: báo cho AuthGate hiện lại màn hình đăng nhập.
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  }
  return response;
}
