"""Tìm file video đã tải lên."""
from pathlib import Path
from uuid import UUID

from ..config import VIDEO_EXTENSIONS, settings


def find_video(video_id: str) -> Path | None:
    try:
        normalized_id = str(UUID(video_id))
    except ValueError:
        return None
    for extension in VIDEO_EXTENSIONS:
        candidate = settings.uploads_dir / f"{normalized_id}{extension}"
        if candidate.is_file():
            return candidate
    return None


def file_inside_uploads(path_value: str | None) -> Path | None:
    """Đường dẫn đã lưu trong DB, chỉ chấp nhận nếu nằm trong thư mục uploads."""
    if not path_value:
        return None
    path = Path(path_value).resolve()
    try:
        path.relative_to(settings.uploads_dir.resolve())
    except ValueError:
        return None
    return path
