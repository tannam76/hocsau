# syntax=docker/dockerfile:1

# ---------- 1. Build giao diện ----------
FROM node:20-alpine AS frontend
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY index.html vite.config.js ./
COPY src ./src
RUN npm run build

# ---------- 2. Backend ----------
FROM python:3.11-slim

# INSTALL_TESSERACT=1 để có OCR biển số (cần thêm TRAFFIC_PLATE_MODEL).
ARG INSTALL_TESSERACT=0
# Mặc định cài PyTorch bản CPU (nhẹ hơn nhiều so với bản CUDA mặc định trên PyPI).
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TRAFFIC_UPLOADS_DIR=/app/uploads \
    TRAFFIC_TRAINING_DIR=/app/uploads/train-runs \
    TRAFFIC_DATASETS_DIR=/app/datasets

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && if [ "$INSTALL_TESSERACT" = "1" ]; then apt-get install -y --no-install-recommends tesseract-ocr; fi \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./backend/requirements.txt
RUN python -m pip install --index-url "$TORCH_INDEX_URL" torch torchvision \
    && python -m pip install -r backend/requirements.txt

COPY backend ./backend
COPY yolo26n.pt ./yolo26n.pt
COPY --from=frontend /app/dist ./dist

# Chạy bằng user thường; chỉ thư mục uploads cần ghi.
RUN useradd --create-home --uid 10001 trafficmind \
    && mkdir -p /app/uploads \
    && chown -R trafficmind:trafficmind /app/uploads
USER trafficmind

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
