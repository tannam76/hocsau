"""Nạp model YOLO và chọn thiết bị suy luận."""
import os
import threading
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def resolve_model_path(model_path: str | None = None) -> Path:
    configured_path = model_path or os.getenv("TRAFFIC_YOLO_MODEL", "yolo26n.pt")
    path = Path(configured_path).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(
            f"Không tìm thấy model weights '{configured_path}'. "
            "Đặt TRAFFIC_YOLO_MODEL tới file weights có sẵn."
        )
    return path


def load_yolo_model(model_path: str | None = None):
    from ultralytics import YOLO

    return YOLO(str(resolve_model_path(model_path)))


_SHARED_MODELS: dict[str, tuple[object, threading.Lock]] = {}
_SHARED_MODELS_LOCK = threading.Lock()


def load_shared_model(model_path: str):
    """Load a predict-only model once per process and return it with its lock.

    Only use this for models called with ``predict`` (helmet, plate). Detector
    models used with ``track(persist=True)`` keep tracker state on the model and
    must stay one instance per stream.
    """
    resolved = str(resolve_model_path(model_path))
    with _SHARED_MODELS_LOCK:
        cached = _SHARED_MODELS.get(resolved)
        if cached is None:
            cached = (load_yolo_model(resolved), threading.Lock())
            _SHARED_MODELS[resolved] = cached
        return cached


def detect_device():
    """Trả về (device, nhãn hiển thị); không bắt buộc cài torch."""
    try:
        import torch

        if torch.cuda.is_available():
            return 0, "CUDA:0"
    except ImportError:
        pass
    return "cpu", "CPU"


def predict_optional(model, frame, device=None):
    if model is None:
        return []
    return model.predict(
        frame,
        conf=0.3,
        imgsz=640,
        verbose=False,
        device=device,
    )[0]
