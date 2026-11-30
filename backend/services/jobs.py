"""Hàng đợi tác vụ nặng (phân tích video, huấn luyện) chạy tuần tự trên một worker.

Thay cho BackgroundTasks + một khóa toàn cục: job xếp hàng không chiếm thread của
server, có thể hủy, và Gradio dùng chung hàng đợi thay vì tranh khóa.
"""
import logging
import os
import queue
import shutil
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from threading import Lock, Thread
from typing import Callable

from ..analysis import analyze_video, load_yolo_model
from ..config import get_storage, settings
from ..schemas import AnalysisRequest, TrainingRequest
from .live import resolve_camera_rules, resolve_direction_settings
from .media import evidence_reference

logger = logging.getLogger("trafficmind")


class JobCancelled(Exception):
    pass


class JobQueue:
    def __init__(self):
        self._queue: "queue.Queue[tuple[str, Callable[[], object], Future]]" = queue.Queue()
        self._lock = Lock()
        self._thread: Thread | None = None
        self._cancelled: set[str] = set()
        self._pending: set[str] = set()
        self._running: str | None = None

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = Thread(target=self._work, daemon=True, name="trafficmind-jobs")
                self._thread.start()

    def submit(self, job_id: str, function: Callable[[], object]) -> Future:
        future: Future = Future()
        with self._lock:
            self._pending.add(job_id)
        self._queue.put((job_id, function, future))
        self._ensure_worker()
        return future

    def run_sync(self, job_id: str, function: Callable[[], object]):
        """Xếp hàng và chờ kết quả (dùng cho Gradio)."""
        return self.submit(job_id, function).result()

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            if job_id in self._pending or job_id == self._running:
                self._cancelled.add(job_id)
                return True
        return False

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._cancelled

    def _work(self) -> None:
        while True:
            job_id, function, future = self._queue.get()
            with self._lock:
                self._pending.discard(job_id)
                self._running = job_id
            try:
                if future.set_running_or_notify_cancel():
                    future.set_result(function())
            except BaseException as error:  # noqa: BLE001 - chuyển lỗi cho người chờ
                future.set_exception(error)
            finally:
                with self._lock:
                    self._running = None
                    self._cancelled.discard(job_id)
                self._queue.task_done()


JOB_QUEUE = JobQueue()

# Trạng thái trong bộ nhớ (nhanh hơn đọc DB khi poll); DB là nguồn bền vững.
ANALYSIS_JOBS: dict[str, dict] = {}
TRAINING_JOBS: dict[str, dict] = {}


def analysis_output_path(job_id: str) -> Path:
    return settings.uploads_dir / f"{job_id}-annotated.mp4"


def analysis_evidence_dir(job_id: str) -> Path:
    return settings.uploads_dir / "evidence" / job_id


def queue_analysis_job(video_id: str, source_path: Path, request: AnalysisRequest, job_id: str) -> None:
    output_path = analysis_output_path(job_id)
    ANALYSIS_JOBS[job_id] = {"job_id": job_id, "video_id": video_id, "status": "queued", "progress": 0}
    get_storage().save_analysis_job(job_id, video_id, "queued", progress=0, output_path=str(output_path))
    JOB_QUEUE.submit(job_id, lambda: run_analysis_job(job_id, video_id, source_path, request))


def run_analysis_job(job_id: str, video_id: str, source_path: Path, request: AnalysisRequest) -> None:
    storage = get_storage()
    output_path = analysis_output_path(job_id)
    job = ANALYSIS_JOBS.setdefault(job_id, {"job_id": job_id, "video_id": video_id, "progress": 0})
    try:
        if JOB_QUEUE.is_cancelled(job_id):
            raise JobCancelled()
        job["status"] = "running"
        storage.save_analysis_job(job_id, video_id, "running", progress=0)

        def update_progress(progress: int):
            if JOB_QUEUE.is_cancelled(job_id):
                raise JobCancelled()
            job["progress"] = progress
            storage.save_analysis_job(job_id, video_id, "running", progress=progress)

        if request.use_saved_config:
            direction_zones, light_roi, lane_zones = resolve_camera_rules(
                request.camera_id, request.direction_zones, request.light_roi
            )
            if request.lane_zones is not None:
                lane_zones = request.lane_zones
        else:
            # Vùng vẽ riêng cho video này: không trộn với cấu hình đã lưu của camera.
            direction_zones = request.direction_zones or []
            light_roi = request.light_roi
            lane_zones = request.lane_zones or []
        analysis_config = {
            "camera_id": request.camera_id,
            "direction_zones": direction_zones,
            "direction_settings": resolve_direction_settings(request.camera_id, request.direction_settings),
            "debug": request.debug,
            "red_light_both_directions": request.red_light_both_directions,
            "evidence_dir": analysis_evidence_dir(job_id),
        }
        if light_roi is not None:
            analysis_config["light_roi"] = light_roi
        if lane_zones is not None:
            analysis_config["lane_zones"] = lane_zones
        result = analyze_video(
            source_path,
            output_path,
            request.allowed_direction,
            request.line_position,
            update_progress,
            config=analysis_config,
        )
        result["camera_id"] = request.camera_id
        for event in result.get("violation_candidates", []):
            reference = evidence_reference(event.get("evidence_image"))
            if reference:
                event["evidence_image"] = reference
                event["evidence_url"] = f"/api/analysis/{job_id}/evidence/{Path(reference).name}"
            else:
                event.pop("evidence_image", None)
        source_name = storage.load_uploaded_video_filename(video_id) or source_path.name
        created_at = datetime.now().isoformat(timespec="seconds")
        storage.save_analysis_run(job_id, video_id, source_name, created_at, result)
        job.update({
            "status": "completed",
            "progress": 100,
            "result": result,
            "created_at": created_at,
            "annotated_video_url": f"/api/analysis/{job_id}/video",
        })
        storage.save_analysis_job(
            job_id, video_id, "completed", progress=100, result=result, output_path=str(output_path),
        )
    except JobCancelled:
        output_path.unlink(missing_ok=True)
        shutil.rmtree(analysis_evidence_dir(job_id), ignore_errors=True)
        job.update({"status": "cancelled", "error": "Tác vụ đã bị hủy."})
        storage.save_analysis_job(
            job_id, video_id, "cancelled", progress=job.get("progress", 0), error="Tác vụ đã bị hủy.",
        )
    except Exception as error:
        logger.exception("Phân tích video %s thất bại", job_id)
        output_path.unlink(missing_ok=True)
        shutil.rmtree(analysis_evidence_dir(job_id), ignore_errors=True)
        job.update({"status": "failed", "error": str(error)[:500]})
        storage.save_analysis_job(
            job_id, video_id, "failed", progress=job.get("progress", 0), error=str(error)[:500],
        )


def queue_training_job(job_id: str, data_yaml: Path, request: TrainingRequest) -> None:
    TRAINING_JOBS[job_id] = {"job_id": job_id, "status": "queued"}
    get_storage().save_training_job(job_id, "queued")
    JOB_QUEUE.submit(job_id, lambda: run_training_job(job_id, data_yaml, request))


def run_training_job(job_id: str, data_yaml: Path, request: TrainingRequest) -> None:
    storage = get_storage()
    job = TRAINING_JOBS.setdefault(job_id, {"job_id": job_id})
    if JOB_QUEUE.is_cancelled(job_id):
        job.update({"status": "cancelled", "error": "Tác vụ đã bị hủy."})
        storage.save_training_job(job_id, "cancelled", error="Tác vụ đã bị hủy.")
        return
    job["status"] = "running"
    storage.save_training_job(job_id, "running")
    try:
        model = load_yolo_model(os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt"))
        output_dir = settings.training_dir / job_id
        model.train(
            data=str(data_yaml),
            epochs=request.epochs,
            imgsz=request.image_size,
            project=str(output_dir.parent),
            name=output_dir.name,
            exist_ok=True,
        )
        best_weights = output_dir / "weights" / "best.pt"
        if not best_weights.is_file():
            raise RuntimeError("Huấn luyện kết thúc nhưng không tạo được weights best.pt.")
        job.update({"status": "completed", "weights_path": str(best_weights)})
        storage.save_training_job(job_id, "completed", weights_path=str(best_weights))
    except Exception as error:
        logger.exception("Huấn luyện %s thất bại", job_id)
        job.update({"status": "failed", "error": str(error)[:500]})
        storage.save_training_job(job_id, "failed", error=str(error)[:500])
