"""Trạng thái hệ thống, dashboard, lịch sử sự kiện và báo cáo Excel."""
import os
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import quote

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..config import get_storage, windows_dpi_error
from ..security import require_api_authorization
from ..services.live import IP_CAMERA, WEBCAM, ai_runtime_available
from ..storage import RUN_SOURCE_TYPES
from ..services.maintenance import cleanup_media
from ..services.media import evidence_file, find_video
from ..vision.models import resolve_model_path

public_router = APIRouter()
router = APIRouter(dependencies=[Depends(require_api_authorization)])


@public_router.get("/api/health")
def health():
    ai_available = ai_runtime_available()

    def configured_model_exists(variable: str) -> bool:
        value = os.getenv(variable)
        if not value:
            return False
        try:
            resolve_model_path(value)
        except (OSError, ValueError):
            return False
        return True

    return {
        "status": "ok",
        "mode": "local-ai" if ai_available else "unavailable",
        "ai_enabled": ai_available,
        "model": os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt") if ai_available else None,
        "features": {
            "api_authorization": bool(os.getenv("TRAFFIC_API_TOKEN")),
            "vehicle_detection": ai_available,
            "bytetrack": ai_available,
            "screen_capture": (
                ai_available
                and find_spec("mss") is not None
                and windows_dpi_error() is None
            ),
            "helmet_detection": ai_available and configured_model_exists("TRAFFIC_HELMET_MODEL"),
            "red_light_detection": bool(os.getenv("TRAFFIC_LIGHT_ROI")),
            "lane_rules": bool(os.getenv("TRAFFIC_LANE_ZONES")),
            "excel_report": find_spec("openpyxl") is not None,
            "gradio": find_spec("gradio") is not None,
            "model_training": ai_available,
        },
    }


EVENT_COLORS = {
    "Vượt đèn đỏ": "red",
    "Đi sai làn": "orange",
    "Không đội mũ bảo hiểm": "yellow",
    "Đi ngược chiều": "blue",
    "Cần phân tích lại hướng": "yellow",
}
STALE_DIRECTION_LABEL = "Cần phân tích lại hướng"


def _format_offset(seconds) -> str:
    seconds = int(seconds or 0)
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


def _event_video(event: dict, job_cache: dict) -> tuple[str | None, str | None]:
    """Link phát video cho sự kiện: video kết quả > video gốc (upload) / file ghi (live)."""
    if event["job_id"]:
        job_id = event["job_id"]
        if job_id not in job_cache:
            job_cache[job_id] = get_storage().load_analysis_job(job_id)
        job = job_cache[job_id]
        output = Path(job["output_path"]) if job and job.get("output_path") else None
        if job and job.get("status") == "completed" and output and output.is_file():
            return f"/api/analysis/{job_id}/video", "analysis_result"
        if event["video_id"] and find_video(event["video_id"]) is not None:
            return f"/api/videos/{event['video_id']}/file", "original"
        return None, None
    if event["video_path"] and Path(event["video_path"]).is_file():
        return f"/api/live-events/{quote(event['event_key'], safe='')}/video", "live"
    return None, "live"


def present_event(event: dict, job_cache: dict) -> dict:
    """Định dạng một sự kiện cho giao diện (giữ các trường của /api/violations cũ)."""
    event_type = STALE_DIRECTION_LABEL if event["analysis_stale"] else event["event_type"]
    video_url, video_kind = _event_video(event, job_cache)
    is_run = event["source_type"] in RUN_SOURCE_TYPES
    display_id = (
        f"EV-{event['job_id'][:8]}-{event['event_id']:04d}" if is_run
        else f"LIVE-{event['event_key'][-12:].upper()}"
    )
    return {
        "id": display_id,
        "event_id": event["event_id"],
        "vehicle": event["vehicle"],
        "type": event_type,
        "original_type": event["event_type"],
        "time": _format_offset(event["video_offset_seconds"]),
        "video_offset_seconds": event["video_offset_seconds"],
        "camera": event["source_name"],
        "camera_id": event["camera_id"],
        "source_type": event["source_type"],
        "video_url": video_url,
        "video_kind": video_kind,
        "created_at": event["detected_at"],
        "color": EVENT_COLORS.get(event_type, "green"),
        "review_required": event["review_status"] == "pending",
        "review_status": event["review_status"],
        "reviewer_note": event["reviewer_note"],
        "reviewed_at": event["reviewed_at"],
        "analysis_stale": event["analysis_stale"],
        "details": {key: value for key, value in event["details"].items() if key != "evidence_image"},
        "evidence_url": (
            f"/api/events/{event['event_id']}/evidence"
            if _evidence_path(event) is not None else None
        ),
    }


def _evidence_path(event: dict) -> Path | None:
    """Ảnh bằng chứng của sự kiện (chỉ chấp nhận file nằm trong thư mục uploads)."""
    details = event.get("details") or {}
    return evidence_file(details.get("evidence_image") if isinstance(details, dict) else None)


@router.get("/api/events/{event_id}/evidence")
def event_evidence(event_id: int):
    event = get_storage().load_event(event_id)
    path = _evidence_path(event) if event else None
    if path is None:
        raise HTTPException(status_code=404, detail="Sự kiện này không có ảnh bằng chứng.")
    return FileResponse(path, media_type="image/jpeg")


@router.get("/api/events")
def list_events(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=500),
    type: str | None = Query(default=None, max_length=80),
    camera_id: str | None = Query(default=None, max_length=128),
    status: Literal["pending", "confirmed", "rejected"] | None = None,
    source: str | None = Query(default=None, max_length=32),
    date_from: str | None = Query(default=None, alias="from", max_length=32),
    date_to: str | None = Query(default=None, alias="to", max_length=32),
    q: str | None = Query(default=None, max_length=80),
):
    items, total = get_storage().list_events(
        event_type=type,
        camera_id=camera_id,
        review_status=status,
        source_type=source,
        date_from=date_from,
        date_to=date_to,
        search=q,
        page=page,
        size=size,
    )
    job_cache: dict = {}
    return {
        "items": [present_event(item, job_cache) for item in items],
        "total": total,
        "page": page,
        "size": size,
        "pages": (total + size - 1) // size,
    }


class EventReviewRequest(BaseModel):
    review_status: Literal["pending", "confirmed", "rejected"]
    reviewer_note: str | None = Field(default=None, max_length=1000)


@router.patch("/api/events/{event_id}")
def review_event(event_id: int, request: EventReviewRequest):
    event = get_storage().update_event_review(event_id, request.review_status, request.reviewer_note)
    if event is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy sự kiện.")
    return present_event(event, {})


@router.get("/api/violations")
def violations(limit: int = Query(default=500, ge=1, le=5000)):
    """Tương thích giao diện cũ: các sự kiện mới nhất (không còn đọc toàn bộ dữ liệu)."""
    items, total = get_storage().list_events(size=limit)
    job_cache: dict = {}
    return {
        "mode": "local-ai",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "items": [present_event(item, job_cache) for item in items],
        "total": total,
    }


def _cameras_online() -> int:
    from .screen import SCREEN_CAPTURE_STATE

    online = 1 if IP_CAMERA.current() is not None else 0
    online += 1 if WEBCAM.active else 0
    online += 1 if SCREEN_CAPTURE_STATE.get("status") in {"starting", "running"} else 0
    return online


@router.get("/api/events/version")
def events_version():
    """Giao diện hỏi endpoint rẻ này định kỳ và chỉ tải lại dashboard/lịch sử khi giá trị đổi."""
    return {"version": f"{get_storage().data_version()}-{_cameras_online()}"}


@router.get("/api/dashboard")
def dashboard():
    storage = get_storage()
    runs = storage.run_totals()
    counts = storage.event_counts()
    ai_available = ai_runtime_available()
    camera_ids = storage.list_camera_ids()
    online = _cameras_online()
    return {
        "mode": "local-ai" if ai_available else "unavailable",
        "ai_enabled": ai_available,
        "summary": {
            "vehicles": runs["vehicles"],
            "vehicles_crossed": runs["vehicles_crossed"],
            "violations": counts["total"],
            "analysis_runs": runs["analysis_runs"],
            "cameras_online": online,
            "cameras_total": max(len(camera_ids), online),
            "review": counts["by_status"],
            "events_by_type": counts["by_type"],
        },
    }


@router.get("/api/reports.xlsx")
def export_excel_report():
    if find_spec("openpyxl") is None:
        raise HTTPException(status_code=503, detail="Chưa cài openpyxl trong môi trường backend.")
    from io import BytesIO

    from openpyxl import Workbook

    storage = get_storage()
    workbook = Workbook()
    run_sheet = workbook.active
    run_sheet.title = "Phan tich"
    run_sheet.append(["Tác vụ", "Video", "Thời gian phân tích", "Track phương tiện", "Qua vạch", "Số sự kiện"])
    events, _ = storage.list_events(size=None)
    events_per_job: dict[str, int] = {}
    for event in events:
        if event["job_id"]:
            events_per_job[event["job_id"]] = events_per_job.get(event["job_id"], 0) + 1
    for run in storage.load_analysis_runs():
        result = run["result"]
        run_sheet.append([
            run["job_id"], run["source_name"], run["created_at"], result.get("vehicles_detected", 0),
            result.get("vehicles_crossed", 0), events_per_job.get(run["job_id"], 0),
        ])

    event_sheet = workbook.create_sheet("Su kien")
    event_sheet.append([
        "Mã", "Nguồn", "Camera / video", "Loại sự kiện", "Phương tiện",
        "Thời điểm phát hiện", "Vị trí trong video (giây)", "Track ID",
        "Trạng thái rà soát", "Ghi chú", "Tác vụ",
    ])
    status_labels = {"pending": "Chờ rà soát", "confirmed": "Đã xác nhận", "rejected": "Đã bác bỏ"}
    for event in events:
        event_sheet.append([
            event["event_id"], event["source_type"], event["source_name"],
            STALE_DIRECTION_LABEL if event["analysis_stale"] else event["event_type"],
            event["vehicle"], event["detected_at"],
            event["video_offset_seconds"], event["track_id"],
            status_labels.get(event["review_status"], event["review_status"]),
            event["reviewer_note"] or "", event["job_id"] or "",
        ])

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="traffic-analysis.xlsx"'},
    )


class CleanupRequest(BaseModel):
    older_than_days: int = Field(default=30, ge=0, le=3650)
    dry_run: bool = True
    include_originals: bool = False


@router.post("/api/maintenance/cleanup")
def cleanup(request: CleanupRequest):
    """Mặc định chỉ liệt kê file sẽ bị xóa; gửi dry_run=false để xóa thật."""
    return cleanup_media(request.older_than_days, request.dry_run, request.include_originals)
