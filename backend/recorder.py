"""Ghi video đã chú thích từ các nguồn live."""
import logging
import os
import subprocess
import time
from threading import Lock

from .config import settings

logger = logging.getLogger("trafficmind")




class LiveMp4Recorder:
    """Ghi khung hình live đã chú thích, khi đóng thì chuyển sang H.264 phát được trên trình duyệt.

    OpenCV chỉ ghi ổn định bằng ``mp4v`` (đa số trình duyệt không phát được) và cần
    FPS cố định. Vì vậy ghi tạm ra ``*-live-raw.mp4`` ở FPS danh nghĩa, đo FPS thực
    theo đồng hồ, rồi dùng ffmpeg co giãn timestamp để video dài đúng thời gian thật.
    """

    NOMINAL_FPS = 20.0

    def __init__(self, session_id: str, source_label: str):
        self.session_id = session_id
        self.path = settings.uploads_dir / f"{session_id}-live.mp4"
        self.raw_path = settings.uploads_dir / f"{session_id}-live-raw.mp4"
        self.writer = None
        self.source_label = source_label
        self.size = None
        self.frame_count = 0
        self.first_frame_ts = None
        self.last_frame_ts = None
        self.closed = False
        self.lock = Lock()

    def write(self, frame) -> None:
        import cv2

        with self.lock:
            if self.closed:
                return
            height, width = frame.shape[:2]
            if self.writer is None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                # libx264 + yuv420p cần kích thước chẵn.
                self.size = (max(2, width // 2 * 2), max(2, height // 2 * 2))
                self.writer = cv2.VideoWriter(
                    str(self.raw_path),
                    cv2.VideoWriter_fourcc(*"mp4v"),
                    self.NOMINAL_FPS,
                    self.size,
                )
            if (width, height) != self.size:
                # Không mở writer mới (sẽ ghi đè file); co về kích thước ban đầu.
                frame = cv2.resize(frame, self.size, interpolation=cv2.INTER_AREA)
            if self.writer.isOpened():
                self.writer.write(frame)
                now = time.time()
                if self.first_frame_ts is None:
                    self.first_frame_ts = now
                self.last_frame_ts = now
                self.frame_count += 1

    def offset_seconds(self, timestamp: float | None) -> float | None:
        """Vị trí (giây) của một thời điểm thực trong video kết quả."""
        if timestamp is None or self.first_frame_ts is None:
            return None
        return max(0.0, timestamp - self.first_frame_ts)

    def close(self) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
            if self.writer is not None:
                self.writer.release()
                self.writer = None
            frame_count = self.frame_count
            duration = (
                self.last_frame_ts - self.first_frame_ts
                if self.first_frame_ts is not None and self.last_frame_ts is not None
                else 0.0
            )
        if frame_count == 0 or not self.raw_path.is_file():
            self.raw_path.unlink(missing_ok=True)
            return
        real_fps = (frame_count - 1) / duration if frame_count > 1 and duration > 0 else self.NOMINAL_FPS
        real_fps = min(60.0, max(0.5, real_fps))
        try:
            import imageio_ffmpeg

            conversion = subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(self.raw_path),
                    "-an",
                    "-vf", f"setpts={self.NOMINAL_FPS / real_fps:.6f}*PTS",
                    "-r", f"{real_fps:.3f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                    str(self.path),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=600,
            )
            if conversion.returncode != 0:
                raise RuntimeError(conversion.stderr[-500:])
            self.raw_path.unlink(missing_ok=True)
        except Exception as error:  # Giữ file gốc để không mất dữ liệu.
            logger.warning("Không chuyển được video live %s sang H.264: %s", self.session_id, error)
            self.path.unlink(missing_ok=True)
            os.replace(self.raw_path, self.path)
