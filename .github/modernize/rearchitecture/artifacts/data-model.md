# Data Model

The application uses one SQLite database file: `uploads/trafficmind.sqlite3`.

## analysis_runs

| Field | Type | Mapping |
|---|---|---|
| job_id | TEXT | PRIMARY KEY |
| video_id | TEXT | NOT NULL |
| source_name | TEXT | NOT NULL |
| created_at | TEXT | NOT NULL |
| result_json | TEXT | NOT NULL, serialized analysis result |

Source: `backend/main.py:238`

## uploaded_videos

| Field | Type | Mapping |
|---|---|---|
| video_id | TEXT | PRIMARY KEY |
| filename | TEXT | NOT NULL |

Source: `backend/main.py:247`

## camera_configs

| Field | Type | Mapping |
|---|---|---|
| camera_id | TEXT | PRIMARY KEY |
| direction_zones_json | TEXT | NOT NULL |
| light_roi_json | TEXT | nullable |
| updated_at | TEXT | NOT NULL |

Source: `backend/main.py:253`

## Relationships

No foreign key constraints are declared. `uploaded_videos.video_id` is logically paired with `analysis_runs.video_id`, and `camera_configs.camera_id` is logically paired with analysis/live configuration values. There is no ORM mapping layer.

## schema_migrations

| Field | Type | Mapping |
|---|---|---|
| version | INTEGER | PRIMARY KEY |
| applied_at | TEXT | NOT NULL |

Source: `backend/main.py:275`

## Key Entities

1. `analysis_runs` — persisted completed result and report source.
2. `uploaded_videos` — uploaded video identity and original filename.
3. `camera_configs` — per-camera direction polygons and light ROI.
4. `ANALYSIS_JOBS` — process-memory-only analysis status.
5. `TRAINING_JOBS` — process-memory-only training status.
6. `SCREEN_CAPTURE_STATE` — process-memory-only live capture session and latest frame.
