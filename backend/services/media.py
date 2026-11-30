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


def evidence_reference(path_value) -> str | None:
    """Đường dẫn ảnh bằng chứng tương đối so với uploads (không lưu đường dẫn máy chủ vào kết quả)."""
    if not path_value:
        return None
    try:
        return Path(path_value).resolve().relative_to(settings.uploads_dir.resolve()).as_posix()
    except ValueError:
        return None


def evidence_file(reference) -> Path | None:
    """File ảnh bằng chứng từ tham chiếu đã lưu; chỉ chấp nhận file có thật nằm trong uploads."""
    if not reference or not isinstance(reference, str):
        return None
    path = Path(reference)
    if not path.is_absolute():
        path = settings.uploads_dir / path
    path = file_inside_uploads(str(path))
    return path if path is not None and path.is_file() else None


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
