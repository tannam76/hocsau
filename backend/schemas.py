"""Mô hình dữ liệu request (pydantic) và kiểm tra kích thước khung hình."""
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .config import CAMERA_ID_PATTERN, MAX_FRAME_DIMENSION, MAX_FRAME_PIXELS
from .vision.screen_locator import validate_marker_color
from .vision.rules import validate_direction_settings, validate_direction_zones, validate_lane_zones


def validate_light_roi_value(value):
    if value is not None and (
        any(not isinstance(coordinate, (int, float)) or not 0 <= coordinate <= 1 for coordinate in value)
        or value[0] >= value[2]
        or value[1] >= value[3]
    ):
        raise ValueError("Vùng đèn cần tọa độ chuẩn hóa [x1,y1,x2,y2] tăng dần trong khoảng 0..1.")
    return value


def frame_exceeds_limits(frame) -> bool:
    height, width = frame.shape[:2]
    return (
        width > MAX_FRAME_DIMENSION
        or height > MAX_FRAME_DIMENSION
        or width * height > MAX_FRAME_PIXELS
    )


class AnalysisRequest(BaseModel):
    camera_id: str = Field(default="camera-01", min_length=1, max_length=128, pattern=CAMERA_ID_PATTERN)
    allowed_direction: Literal["down", "up", "left", "right"] = "down"
    line_position: float = Field(default=0.6, ge=0.1, le=0.9)
    light_roi: list[float] | None = Field(default=None, min_length=4, max_length=4)
    direction_zones: list[dict] | None = None
    lane_zones: list[dict] | None = Field(default=None, max_length=32)
    # True (mặc định, tương thích cũ): trường nào để None thì lấy từ cấu hình đã lưu của camera.
    # False: chỉ dùng đúng các vùng gửi kèm request; vùng không gửi coi như không có.
    use_saved_config: bool = True
    # None = dùng tham số đã lưu của camera (hoặc mặc định).
    direction_settings: dict | None = None
    debug: bool = False
    # Đèn đỏ áp dụng cho cả hai chiều cắt vạch (mặc định chỉ chiều xe chạy đã chọn).
    red_light_both_directions: bool = False

    @field_validator("lane_zones")
    @classmethod
    def validate_lanes(cls, value):
        if value is None:
            return None
        try:
            return validate_lane_zones(value)
        except RuntimeError as error:
            raise ValueError(str(error)) from error

    @field_validator("light_roi")
    @classmethod
    def validate_light_roi(cls, value):
        return validate_light_roi_value(value)

    @field_validator("direction_zones")
    @classmethod
    def validate_zones(cls, value):
        return validate_direction_zones(value) if value is not None else None

    @field_validator("direction_settings")
    @classmethod
    def validate_settings(cls, value):
        return validate_direction_settings(value) if value is not None else None


class CameraConfigRequest(BaseModel):
    camera_id: str = Field(min_length=1, max_length=128, pattern=CAMERA_ID_PATTERN)
    direction_zones: list[dict] = Field(default_factory=list)
    light_roi: list[float] | None = Field(default=None, min_length=4, max_length=4)
    # None = giữ nguyên tham số ngược chiều đã lưu.
    direction_settings: dict | None = None

    @field_validator("direction_settings")
    @classmethod
    def validate_settings(cls, value):
        return validate_direction_settings(value) if value is not None else None
    # None = giữ nguyên vùng làn đã lưu; [] = xóa vùng làn của camera.
    lane_zones: list[dict] | None = Field(default=None, max_length=32)

    @field_validator("lane_zones")
    @classmethod
    def validate_lanes(cls, value):
        if value is None:
            return None
        try:
            return validate_lane_zones(value)
        except RuntimeError as error:
            raise ValueError(str(error)) from error

    @field_validator("direction_zones")
    @classmethod
    def validate_zones(cls, value):
        return validate_direction_zones(value)

    @field_validator("light_roi")
    @classmethod
    def validate_light_roi(cls, value):
        return validate_light_roi_value(value)


class CameraConnectRequest(BaseModel):
    source_url: str = Field(min_length=8, max_length=2048)
    camera_id: str = Field(default="camera-01", min_length=1, max_length=128, pattern=CAMERA_ID_PATTERN)
    direction_zones: list[dict] | None = None
    light_roi: list[float] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("direction_zones")
    @classmethod
    def validate_zones(cls, value):
        return validate_direction_zones(value) if value is not None else None

    @field_validator("light_roi")
    @classmethod
    def validate_light_roi(cls, value):
        return validate_light_roi_value(value)


class ScreenCaptureRequest(BaseModel):
    camera_id: str = Field(default="camera-01", min_length=1, max_length=128, pattern=CAMERA_ID_PATTERN)
    monitor_index: int = Field(ge=1)
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(ge=64)
    height: int = Field(ge=64)
    allowed_direction: Literal["down", "up", "left", "right"] = "down"
    line_position: float = Field(default=0.6, ge=0.1, le=0.9)
    direction_zones: list[dict] | None = None
    light_roi: list[float] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("direction_zones")
    @classmethod
    def validate_zones(cls, value):
        return validate_direction_zones(value) if value is not None else None

    @field_validator("light_roi")
    @classmethod
    def validate_light_roi(cls, value):
        return validate_light_roi_value(value)


class ScreenLocateRequest(BaseModel):
    # Màu lớp đánh dấu mà giao diện đang phủ lên player (RGB).
    color: list[int] = Field(min_length=3, max_length=3)

    @field_validator("color")
    @classmethod
    def validate_color(cls, value):
        return list(validate_marker_color(value))


class ScreenCaptureRegionUpdate(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=1)
    monitor_index: int = Field(ge=1)
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(ge=64)
    height: int = Field(ge=64)
    visible: bool


class ScreenCaptureStopRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


class TrainingRequest(BaseModel):
    data_yaml: str = Field(min_length=1, max_length=512)
    epochs: int = Field(default=50, ge=1, le=500)
    image_size: int = Field(default=640, ge=64, le=1280)
