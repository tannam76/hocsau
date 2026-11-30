import { defineConfig, loadEnv } from 'vite';

// Giao diện gọi /api cùng origin; khi chạy dev, Vite chuyển tiếp sang backend để cookie
// phiên đăng nhập (SameSite=Strict) hoạt động. Đổi đích bằng VITE_BACKEND_URL nếu cần.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const target = env.VITE_BACKEND_URL || 'http://127.0.0.1:8000';
  const proxy = {
    '/api': { target, ws: true },
    '/gradio': { target, ws: true },
  };
  return {
    server: { proxy },
    preview: { proxy },
  };
});
