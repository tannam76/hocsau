# Tech Stack

## Frontend

- JavaScript ES modules
- React (unversioned `latest` in `package.json`)
- Vite (unversioned `latest`)
- lucide-react (unversioned `latest`)
- Browser APIs: Fetch, WebSocket, getDisplayMedia, CropTarget, canvas/video elements

## Backend

- Python with FastAPI
- Uvicorn
- Pydantic v2 field validation
- SQLite3 standard library
- Ultralytics YOLO/ByteTrack
- OpenCV
- imageio-ffmpeg
- OpenPyXL
- optional Gradio
- optional MSS screen capture
- optional pytesseract/Tesseract

## Declared Dependency Constraints

- Node.js 20+ documented in README
- Python 3.11+ documented in README
- `backend/requirements.txt` uses lower/upper-compatible ranges for FastAPI, Starlette, Uvicorn, Ultralytics, Gradio and utility packages.
- Frontend dependencies are pinned only as `latest`; this is a reproducibility and peer-compatibility blocker.
- `yolo26n.pt` exists in the workspace root, but source or checksum provenance is not recorded.
- A CUDA/GPU is optional; the implementation code selects CUDA when available and otherwise CPU.

## Configuration and Resource Blockers

- `TRAFFIC_HELMET_MODEL` and `TRAFFIC_PLATE_MODEL` require separately supplied compatible weights.
- Plate recognition additionally requires pytesseract plus a Tesseract executable.
- Training requires a valid Ultralytics dataset YAML and labeled dataset; no fake or generated training data is permitted.
- MSS screen capture requires a local desktop session and Windows DPI configuration.
- Red-light/lane/direction detection depends on configured ROI/polygon assets and valid camera geometry.
