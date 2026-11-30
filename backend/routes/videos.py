"""Tải video lên, chạy phân tích (hàng đợi job), trạng thái, hủy và video kết quả."""
import hashlib
import os
import re
import shutil
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from ..config import MAX_UPLOAD_BYTES, VIDEO_EXTENSIONS, get_storage, settings
from ..schemas import AnalysisRequest
from ..security import require_api_authorization
from ..services.jobs import (
    ANALYSIS_JOBS, JOB_QUEUE, analysis_evidence_dir, analysis_output_path, queue_analysis_job,
)
from ..services.live import ai_runtime_available, require_ai_runtime
from ..services.media import file_inside_uploads, find_video

router = APIRouter(dependencies=[Depends(require_api_authorization)])

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


@router.post("/api/videos")
async def upload_video(file: UploadFile = File(...)):
    extension = Path(file.filename or "").suffix.lower()
    if file.content_type is None or not file.content_type.startswith("video/") or extension not in VIDEO_EXTENSIONS:
        raise HTTPException(status_code=415, detail="Chỉ chấp nhận tệp video MP4, MOV, AVI, MKV hoặc WEBM.")

    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    upload_id = str(uuid4())
    target = settings.uploads_dir / f"{upload_id}{extension}"
    original_name = Path(file.filename or target.name).name
    size_bytes = 0
    digest = hashlib.sha256()

    try:
        with target.open("wb") as destination:
            while chunk := await file.read(1024 * 1024):
                size_bytes += len(chunk)
                if size_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Dung lượng video vượt quá giới hạn 200 MB.")
                digest.update(chunk)
                destination.write(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    storage = get_storage()
    sha256 = digest.hexdigest()
    duplicate = False
    # Cùng nội dung đã tải lên trước đó (và file còn tồn tại): dùng lại, không lưu bản thứ hai.
    for existing_id in storage.find_uploaded_video_by_hash(sha256):
        if find_video(existing_id) is not None:
            target.unlink(missing_ok=True)
            upload_id, duplicate = existing_id, True
            original_name = storage.load_uploaded_video_filename(existing_id) or original_name
            break
    if not duplicate:
        storage.save_uploaded_video(upload_id, original_name, sha256=sha256, size_bytes=size_bytes)
    return {
        "id": upload_id,
        "filename": original_name,
        "size_bytes": size_bytes,
        "duplicate": duplicate,
        "status": "uploaded",
        "mode": "local-ai" if ai_runtime_available() else "unavailable",
        "ai_enabled": ai_runtime_available(),
        "message": (
            "Video đã lưu cục bộ; có thể chạy phân tích YOLO."
            if ai_runtime_available()
            else "Video đã lưu cục bộ; cần cài Ultralytics và model weights."
        ),
    }


@router.get("/api/videos")
def list_videos():
    videos = get_storage().list_uploaded_videos()
    for video in videos:
        video["file_available"] = find_video(video["id"]) is not None
    return {"items": videos}


@router.delete("/api/videos/{video_id}")
def delete_video(video_id: str):
    """Xóa video gốc, video kết quả, các lần phân tích và sự kiện của video đó."""
    active = [
        job_id for job_id, job in ANALYSIS_JOBS.items()
        if job.get("video_id") == video_id and job.get("status") in {"queued", "running"}
    ]
    if active:
        raise HTTPException(status_code=409, detail="Video đang được phân tích; hãy hủy tác vụ trước khi xóa.")
    storage = get_storage()
    original = find_video(video_id)
    known = storage.load_uploaded_video_filename(video_id) is not None
    if original is None and not known:
        raise HTTPException(status_code=404, detail="Không tìm thấy video đã tải lên.")
    removed_files = []
    for path_value in storage.delete_video_records(video_id):
        path = file_inside_uploads(path_value)
        if path is not None and path.stem.endswith("-annotated"):
            # Ảnh bằng chứng của lần phân tích đó cũng bị xóa theo video.
            shutil.rmtree(settings.uploads_dir / "evidence" / path.stem[: -len("-annotated")], ignore_errors=True)
        if path is not None and path.is_file():
            path.unlink()
            removed_files.append(path.name)
    if original is not None:
        original.unlink(missing_ok=True)
        removed_files.append(original.name)
    return {"deleted": True, "video_id": video_id, "removed_files": removed_files}


@router.get("/api/videos/{video_id}/file")
def uploaded_video_file(video_id: str):
    path = find_video(video_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy video gốc đã tải lên.")
    return FileResponse(path, media_type="video/mp4")


@router.post("/api/videos/{video_id}/detect-light")
def detect_light(video_id: str):
    """Tự tìm vùng đèn đỏ của video (YOLO nhận cột đèn + màu đỏ theo thời gian)."""
    require_ai_runtime()
    source_path = find_video(video_id)
    if source_path is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy video đã tải lên.")
    import cv2
    import numpy as np

    from ..vision.light_locator import detect_light_boxes, locate_light_roi, sample_video_frames
    from ..vision.models import detect_device, load_shared_model

    frames = sample_video_frames(source_path, cv2)
    if not frames:
        raise HTTPException(status_code=422, detail="Không đọc được khung hình nào từ video.")
    model, lock = load_shared_model(os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt"))
    found = locate_light_roi(frames, detect_light_boxes(frames, model, lock, detect_device()[0]), cv2, np)
    if found is None:
        raise HTTPException(
            status_code=404,
            detail="Không tìm thấy đèn tín hiệu đủ rõ trong video. Hãy khoanh vùng đèn bằng tay.",
        )
    return found


@router.post("/api/videos/{video_id}/analyze", status_code=202)
def start_analysis(video_id: str, request: AnalysisRequest):
    require_ai_runtime()
    source_path = find_video(video_id)
    if source_path is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy video đã tải lên.")
    job_id = str(uuid4())
    queue_analysis_job(video_id, source_path, request, job_id)
    return {
        "job_id": job_id,
        "status": "queued",
        "model": os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt"),
        "tracker": "ByteTrack",
    }


def _load_analysis_job(job_id: str) -> dict | None:
    job = ANALYSIS_JOBS.get(job_id)
    if job is None:
        job = get_storage().load_analysis_job(job_id)
    return job


@router.get("/api/analysis/{job_id}")
def analysis_status(job_id: str):
    job = _load_analysis_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ phân tích.")
    payload = {key: value for key, value in job.items() if not key.startswith("_") and key != "output_path"}
    if payload.get("status") == "completed":
        # Đọc lại từ DB sau khi khởi động lại backend vẫn có link video.
        payload.setdefault("annotated_video_url", f"/api/analysis/{job_id}/video")
    return payload


@router.post("/api/analysis/{job_id}/cancel")
def cancel_analysis(job_id: str):
    job = _load_analysis_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ phân tích.")
    if job.get("status") in TERMINAL_STATUSES:
        return {"job_id": job_id, "status": job["status"], "cancelled": False}
    cancelled = JOB_QUEUE.cancel(job_id)
    return {"job_id": job_id, "status": "cancelling" if cancelled else job.get("status"), "cancelled": cancelled}


@router.get("/api/analysis/{job_id}/evidence/{filename}")
def analysis_evidence(job_id: str, filename: str):
    """Ảnh bằng chứng (khung hình có box đỏ) của một vi phạm trong lần phân tích."""
    path = None
    if re.fullmatch(r"[A-Za-z0-9._-]+\.jpg", filename) and re.fullmatch(r"[A-Za-z0-9-]{1,64}", job_id):
        path = file_inside_uploads(str(analysis_evidence_dir(job_id) / filename))
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy ảnh bằng chứng.")
    return FileResponse(path, media_type="image/jpeg")


@router.get("/api/analysis/{job_id}/video")
def annotated_video(job_id: str):
    job = _load_analysis_job(job_id)
    path = Path(job["output_path"]) if job and job.get("output_path") else analysis_output_path(job_id)
    if job is None or job.get("status") != "completed" or not path.is_file():
        raise HTTPException(status_code=404, detail="Video kết quả chưa sẵn sàng.")
    return FileResponse(path, media_type="video/mp4")
