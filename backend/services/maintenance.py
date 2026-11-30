"""Dọn file video cũ / mồ côi trong thư mục uploads. Mặc định chỉ liệt kê (dry run)."""
import logging
import os
import time
from pathlib import Path

from ..config import VIDEO_EXTENSIONS, get_storage, settings

logger = logging.getLogger("trafficmind")

RAW_TEMP_MIN_AGE_SECONDS = 3600


def _classify(path: Path) -> str:
    stem = path.stem
    if stem.endswith("-raw"):
        return "temporary"
    if stem.endswith("-live"):
        return "live_recording"
    if stem.endswith("-annotated") or stem.startswith("gradio-"):
        return "analysis_output"
    return "original"


def cleanup_media(older_than_days: int, dry_run: bool = True, include_originals: bool = False) -> dict:
    """Tìm (và xóa nếu dry_run=False) file video trong uploads.

    - File tạm ``*-raw.mp4`` cũ hơn 1 giờ: luôn được dọn (do phiên bị ngắt giữa chừng).
    - Video ghi live / video kết quả cũ hơn ``older_than_days``.
    - Video gốc chỉ khi ``include_originals`` và cũ hơn ``older_than_days``.
    Sự kiện trong DB được giữ lại; chỉ là không còn video để xem.
    """
    uploads = settings.uploads_dir
    if not uploads.is_dir():
        return {"dry_run": dry_run, "files": [], "total_bytes": 0}
    referenced = get_storage().referenced_media_paths()
    now = time.time()
    cutoff = now - older_than_days * 86400
    candidates = []
    for path in sorted(uploads.iterdir()):
        if not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        stat = path.stat()
        kind = _classify(path)
        reason = None
        if kind == "temporary":
            if now - stat.st_mtime > RAW_TEMP_MIN_AGE_SECONDS:
                reason = "file tạm còn sót"
        elif stat.st_mtime < cutoff:
            if kind in {"live_recording", "analysis_output"}:
                orphan = str(path.resolve()) not in referenced
                reason = "không còn được tham chiếu" if orphan else f"cũ hơn {older_than_days} ngày"
            elif kind == "original" and include_originals:
                reason = f"video gốc cũ hơn {older_than_days} ngày"
        if reason:
            candidates.append({"file": path.name, "kind": kind, "bytes": stat.st_size, "reason": reason})

    if not dry_run:
        for item in candidates:
            try:
                (uploads / item["file"]).unlink()
            except OSError as error:
                item["error"] = str(error)
                logger.warning("Không xóa được %s: %s", item["file"], error)
    return {
        "dry_run": dry_run,
        "files": candidates,
        "total_bytes": sum(item["bytes"] for item in candidates if "error" not in item),
    }


def apply_retention_policy() -> None:
    """Nếu đặt TRAFFIC_RETENTION_DAYS > 0: dọn video ghi live / kết quả cũ lúc khởi động."""
    raw = os.getenv("TRAFFIC_RETENTION_DAYS", "").strip()
    if not raw:
        return
    try:
        days = int(raw)
    except ValueError:
        logger.warning("TRAFFIC_RETENTION_DAYS phải là số nguyên; bỏ qua.")
        return
    if days <= 0:
        return
    result = cleanup_media(days, dry_run=False, include_originals=False)
    logger.info("Đã dọn %d file (%d byte) theo TRAFFIC_RETENTION_DAYS=%d", len(result["files"]), result["total_bytes"], days)
