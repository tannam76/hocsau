"""Huấn luyện model YOLO trên dataset trong thư mục datasets."""
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from ..config import get_storage, settings
from ..schemas import TrainingRequest
from ..security import require_api_authorization
from ..services.jobs import TRAINING_JOBS, queue_training_job
from ..services.live import require_ai_runtime

router = APIRouter(dependencies=[Depends(require_api_authorization)])


@router.post("/api/training", status_code=202)
def start_training(request: TrainingRequest):
    require_ai_runtime()
    datasets_dir = settings.datasets_dir
    dataset_path = (datasets_dir / request.data_yaml).resolve()
    try:
        dataset_path.relative_to(datasets_dir)
    except ValueError:
        raise HTTPException(status_code=400, detail="Dataset phải nằm bên trong thư mục datasets đã cấu hình.")
    if dataset_path.suffix.lower() not in {".yaml", ".yml"} or not dataset_path.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy file YAML dataset trong thư mục datasets.")
    job_id = str(uuid4())
    queue_training_job(job_id, dataset_path, request)
    return {"job_id": job_id, "status": "queued"}


def _load_training_job(job_id: str) -> dict | None:
    job = TRAINING_JOBS.get(job_id)
    if job is None:
        job = get_storage().load_training_job(job_id)
    return job


@router.get("/api/training/{job_id}")
def training_status(job_id: str):
    job = _load_training_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ huấn luyện.")
    return {key: value for key, value in job.items() if key != "weights_path"} | {
        "weights_ready": bool(job.get("weights_path")),
    }


@router.get("/api/training/{job_id}/weights")
def download_trained_weights(job_id: str):
    job = _load_training_job(job_id)
    if job is None or job.get("status") != "completed" or not job.get("weights_path"):
        raise HTTPException(status_code=404, detail="Weights tốt nhất chưa sẵn sàng.")
    weights_path = Path(job["weights_path"])
    if not weights_path.is_file():
        raise HTTPException(status_code=404, detail="Tệp weights tốt nhất không còn tồn tại.")
    return FileResponse(
        weights_path,
        media_type="application/octet-stream",
        filename=f"traffic-{job_id[:8]}-best.pt",
    )
