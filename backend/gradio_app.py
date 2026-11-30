"""Giao diện Gradio tại /gradio (tùy chọn, chỉ khi đã cài gradio)."""
import hmac
import json
import logging
import os
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path
from uuid import uuid4

from .analysis import analyze_video
from .auth import check_credentials, password_login_configured
from .config import get_storage, settings
from .security import auth_required
from .services.jobs import JOB_QUEUE

logger = logging.getLogger("trafficmind")


def _gradio_supports(callable_, parameter: str) -> bool:
    import inspect

    try:
        return parameter in inspect.signature(callable_).parameters
    except (TypeError, ValueError):
        return False


def mount_gradio(app):
    if find_spec("gradio") is None:
        return app
    import gradio as gr

    def process_gradio_video(video_path, direction, line_position):
        if not video_path:
            raise ValueError("Hãy chọn video cần phân tích.")
        job_id = str(uuid4())
        output_path = settings.uploads_dir / f"gradio-{job_id}.mp4"
        source_name = f"Gradio · {Path(video_path).name}"
        # Chạy qua hàng đợi job chung để không tranh tài nguyên với phân tích khác.
        result = JOB_QUEUE.run_sync(
            job_id,
            lambda: analyze_video(
                Path(video_path),
                output_path,
                direction,
                line_position,
                lambda progress: progress,
            ),
        )
        # Lưu như một lần phân tích thật để Dashboard/lịch sử/Excel thấy được.
        storage = get_storage()
        created_at = datetime.now().isoformat(timespec="seconds")
        storage.save_analysis_run(job_id, job_id, source_name, created_at, result, source_type="gradio")
        storage.save_analysis_job(
            job_id,
            job_id,
            "completed",
            progress=100,
            result=result,
            output_path=str(output_path),
        )
        return str(output_path), json.dumps(result, ensure_ascii=False, indent=2)

    interface_kwargs = {}
    if _gradio_supports(gr.Interface, "flagging_mode"):
        interface_kwargs["flagging_mode"] = "never"
    elif _gradio_supports(gr.Interface, "allow_flagging"):
        interface_kwargs["allow_flagging"] = "never"

    gradio_interface = gr.Interface(
        fn=process_gradio_video,
        inputs=[
            gr.Video(label="Video giao thông"),
            gr.Dropdown(choices=list(("down", "up", "left", "right")), value="down", label="Hướng hợp lệ"),
            gr.Slider(minimum=0.1, maximum=0.9, value=0.6, step=0.01, label="Vị trí vạch"),
        ],
        outputs=[gr.Video(label="Video đã xử lý"), gr.Code(label="Kết quả phân tích", language="json")],
        title="TrafficMind · Phân tích video",
        api_name=False,
        **interface_kwargs,
    )
    if not auth_required():
        return gr.mount_gradio_app(app, gradio_interface, path="/gradio")
    if not _gradio_supports(gr.mount_gradio_app, "auth"):
        logger.warning("Bản Gradio này không hỗ trợ auth khi mount; tắt /gradio vì đã bật xác thực.")
        return app

    def gradio_login(username: str, password: str) -> bool:
        if password_login_configured():
            return check_credentials(username, password)
        token = os.getenv("TRAFFIC_API_TOKEN", "")
        return username == "admin" and bool(token) and hmac.compare_digest(password, token)

    return gr.mount_gradio_app(
        app,
        gradio_interface,
        path="/gradio",
        auth=gradio_login,
        auth_message=(
            "Đăng nhập bằng tài khoản quản trị TrafficMind."
            if password_login_configured()
            else "Đăng nhập: tên admin, mật khẩu là TRAFFIC_API_TOKEN."
        ),
    )
