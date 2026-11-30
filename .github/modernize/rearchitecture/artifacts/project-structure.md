# Project Structure

TrafficMind is a full-stack local application with:

- Frontend runtime: Vite/React entrypoint `src/main.jsx`; primary application in `src/App.jsx`; global CSS in `src/styles.css`.
- Backend runtime: FastAPI entrypoint and routes in `backend/main.py`; AI and rule engine in `backend/analysis.py`.
- Persistence: SQLite file at `uploads/trafficmind.sqlite3`, initialized directly with `sqlite3` in `backend/main.py`.
- Tests: `backend/tests/test_direction_rules.py`.
- Runtime media: `uploads/` and `videos/`; dataset/training assets are external/configured through environment variables.
- Static/build artifact: `dist/`.

Major functional areas:

- Dashboard and aggregation
- Violation/event history
- Camera configuration and live camera capture
- Uploaded video analysis and annotated output
- Browser/desktop screen capture
- Excel report export
- YOLO/ByteTrack inference and directional/lane/red-light rules
- Optional model training and helmet/license-plate capabilities

Project type: full-stack monolithic application; no separate service/deployment modules are present.
