// Tiện ích DOM / WebSocket cho Screen Capture và vẽ ROI trên video.

export function waitForWebSocketOpen(socket, timeoutMs = 10000) {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(() => finish(new Error('Hết thời gian kết nối WebSocket.')), timeoutMs);
    const cleanup = () => {
      window.clearTimeout(timer);
      socket.removeEventListener('open', onOpen);
      socket.removeEventListener('error', onError);
      socket.removeEventListener('close', onClose);
    };
    const finish = (error) => {
      cleanup();
      if (error) reject(error);
      else resolve();
    };
    const onOpen = () => finish();
    const onError = () => finish(new Error('Không thể kết nối WebSocket Screen Capture.'));
    const onClose = () => finish(new Error('Backend đã đóng WebSocket trước khi bắt đầu.'));
    socket.addEventListener('open', onOpen, { once: true });
    socket.addEventListener('error', onError, { once: true });
    socket.addEventListener('close', onClose, { once: true });
  });
}

export function waitForScreenCaptureReady(socket, timeoutMs = 30000) {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(() => finish(new Error('Backend chưa sẵn sàng nhận frame.')), timeoutMs);
    const cleanup = () => {
      window.clearTimeout(timer);
      socket.removeEventListener('message', onMessage);
      socket.removeEventListener('error', onError);
      socket.removeEventListener('close', onClose);
    };
    const finish = (error, message) => {
      cleanup();
      if (error) reject(error);
      else resolve(message);
    };
    const onMessage = (event) => {
      if (typeof event.data !== 'string') return;
      let message;
      try {
        message = JSON.parse(event.data);
      } catch {
        finish(new Error('Backend trả về thông điệp WebSocket không hợp lệ.'));
        return;
      }
      if (message.type === 'ready') finish(null, message);
      else if (message.type === 'error') finish(new Error(message.error || 'Backend không thể khởi tạo Screen Capture.'));
    };
    const onError = () => finish(new Error('WebSocket Screen Capture gặp lỗi kết nối.'));
    const onClose = () => finish(new Error('Backend đã đóng kết nối trước khi khởi tạo AI xong.'));
    socket.addEventListener('message', onMessage);
    socket.addEventListener('error', onError, { once: true });
    socket.addEventListener('close', onClose, { once: true });
  });
}

export function isElementFullyVisible(element) {
  if (!element?.isConnected || document.visibilityState !== 'visible') return false;
  const rect = element.getBoundingClientRect();
  const visualContainer = element.closest('.camera-frame') || element;
  const viewportWidth = document.documentElement.clientWidth;
  const viewportHeight = document.documentElement.clientHeight;
  if (
    rect.width < 64
    || rect.height < 64
    || rect.left < 0
    || rect.top < 0
    || rect.right > viewportWidth
    || rect.bottom > viewportHeight
  ) return false;

  for (const xRatio of [0.2, 0.5, 0.8]) {
    for (const yRatio of [0.2, 0.5, 0.8]) {
      const elementAtPoint = document.elementFromPoint(
        rect.left + rect.width * xRatio,
        rect.top + rect.height * yRatio,
      );
      if (elementAtPoint !== element && !visualContainer.contains(elementAtPoint)) return false;
    }
  }
  return true;
}

export function getElementLayout(element) {
  if (!element?.isConnected) return null;
  const rect = element.getBoundingClientRect();
  return {
    left: rect.left,
    top: rect.top,
    width: rect.width,
    height: rect.height,
    screenX: window.screenX,
    screenY: window.screenY,
    devicePixelRatio: window.devicePixelRatio || 1,
  };
}

export function getVideoContentRect(video) {
  if (!video?.videoWidth || !video?.videoHeight) return null;
  const bounds = video.getBoundingClientRect();
  const scale = Math.min(bounds.width / video.videoWidth, bounds.height / video.videoHeight);
  const width = video.videoWidth * scale;
  const height = video.videoHeight * scale;
  return {
    left: bounds.left + (bounds.width - width) / 2,
    top: bounds.top + (bounds.height - height) / 2,
    width,
    height,
  };
}
