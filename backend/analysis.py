"""Phân tích video tải lên. Logic nhận diện/luật nằm trong ``backend.vision``.

Module này giữ lại các tên cũ (LiveTrafficAnalyzer, validate_direction_zones, ...) để
code và test hiện có không phải đổi import.
"""
import os
import subprocess
import time
from pathlib import Path
from typing import Callable

import imageio_ffmpeg

from .vision.models import load_shared_model, load_yolo_model, resolve_model_path  # noqa: F401
from .vision.pipeline import TrafficPipeline, configured_image_size, load_optional_models
from .vision.rules import (  # noqa: F401
    DIRECTIONS,
    VEHICLE_CLASSES,
    VEHICLE_LABELS,
    DirectionRuleTracker,
    configured_json,
    crossing_matches_direction,
    is_no_helmet_class,
    processing_size,
    validate_direction_zones,
    validate_signal_roi,
)


class LiveTrafficAnalyzer(TrafficPipeline):
    """Pipeline cho nguồn live (thời gian sự kiện theo đồng hồ thực)."""

    def __init__(
        self, allowed_direction: str, line_position: float, direction_zones=None, light_roi=None,
        lane_zones=None, **kwargs,
    ):
        super().__init__(allowed_direction, line_position, direction_zones, light_roi, lane_zones, **kwargs)



def analyze_video(
    source_path: Path,
    output_path: Path,
    allowed_direction: str,
    line_position: float,
    progress: Callable[[int], None],
    config: dict | None = None,
    *,
    model=None,
    optional_models=None,
) -> dict:
    import cv2

    config = config or {}
    model_name = os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt")
    capture = cv2.VideoCapture(str(source_path))
    if not capture.isOpened():
        raise RuntimeError("Không thể giải mã video. Hãy thử MP4 dùng H.264.")
    source_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    source_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = capture.get(cv2.CAP_PROP_FPS)
    fps = fps if fps and fps > 0 else 25.0
    if source_width <= 0 or source_height <= 0 or frame_count <= 0:
        capture.release()
        raise RuntimeError("Video không có khung hình hợp lệ.")

    try:
        pipeline = TrafficPipeline(
            allowed_direction,
            line_position,
            direction_zones=config.get("direction_zones", []),
            light_roi=config.get("light_roi"),
            lane_zones=config.get("lane_zones"),
            model=model if model is not None else load_yolo_model(model_name),
            optional_models=optional_models if optional_models is not None else load_optional_models(),
            video_fps=fps,
            max_events=None,
            direction_settings=config.get("direction_settings"),
            debug=bool(config.get("debug")),
            red_light_both_directions=bool(config.get("red_light_both_directions")),
            evidence_dir=config.get("evidence_dir"),
            # Phân tích video chạy nền nên ưu tiên độ chính xác cho xe máy/xe nhỏ.
            image_size=configured_image_size("TRAFFIC_VIDEO_IMGSZ", 960),
        )
    except Exception:
        capture.release()
        raise

    width, height = processing_size(source_width, source_height)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    raw_output_path = output_path.with_name(f"{output_path.stem}-raw.mp4")
    writer = cv2.VideoWriter(
        str(raw_output_path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height)
    )
    if not writer.isOpened():
        capture.release()
        raise RuntimeError("Không tạo được video kết quả MP4 trên máy này.")

    started_at = time.perf_counter()
    processed_frames = 0
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            annotated, _ = pipeline.process_frame(frame)
            if annotated.shape[1] != width or annotated.shape[0] != height:
                annotated = cv2.resize(annotated, (width, height), interpolation=cv2.INTER_AREA)
            writer.write(annotated)
            processed_frames += 1
            if (processed_frames - 1) % max(1, int(fps)) == 0:
                # progress có thể ném lỗi (ví dụ JobCancelled) để dừng job.
                progress(min(95, int(processed_frames * 95 / frame_count)))
    except BaseException:
        capture.release()
        writer.release()
        raw_output_path.unlink(missing_ok=True)
        output_path.unlink(missing_ok=True)
        raise
    finally:
        capture.release()
        writer.release()

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    conversion = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_output_path),
            "-an",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    raw_output_path.unlink(missing_ok=True)
    if conversion.returncode != 0:
        output_path.unlink(missing_ok=True)
        raise RuntimeError(f"Không thể mã hóa video kết quả H.264: {conversion.stderr[-500:]}")

    return {
        "model": model_name,
        "tracker": "ByteTrack",
        "processed_frames": processed_frames,
        "duration_seconds": round(processed_frames / fps, 2),
        "processing_fps": round(processed_frames / max(time.perf_counter() - started_at, 0.001), 2),
        **pipeline.summary(),
    }
