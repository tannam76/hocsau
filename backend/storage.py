from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from threading import Lock
from typing import Any

_INITIALIZED_DATABASES: set[str] = set()
_INITIALIZE_LOCK = Lock()

# Tính năng nhận diện biển số đã bị gỡ. Hằng số chỉ còn dùng để ẩn các dòng cũ trong DB;
# cột `plate` được giữ nguyên (không xóa dữ liệu cũ) nhưng không còn được ghi hay hiển thị.
PLATE_EVENT = "Nhận diện biển số"
WRONG_WAY_EVENT = "Đi ngược chiều"
RUN_SOURCE_TYPES = ("upload", "gradio")
REVIEW_STATUSES = ("pending", "confirmed", "rejected")

EVENT_COLUMNS = (
    "id", "event_key", "source_type", "session_id", "job_id", "video_id", "camera_id",
    "source_name", "event_type", "track_id", "vehicle", "plate", "frame",
    "video_offset_seconds", "detected_at", "video_path", "review_status",
    "reviewer_note", "reviewed_at", "analysis_stale", "details_json", "created_at",
)


def _event_row_to_dict(row) -> dict[str, Any]:
    event = dict(zip(EVENT_COLUMNS, row))
    event["event_id"] = event.pop("id")
    event["analysis_stale"] = bool(event["analysis_stale"])
    try:
        event["details"] = json.loads(event.pop("details_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        event["details"] = {}
    return event


def _run_event_rows(job_id, video_id, source_name, created_at, result, source_type):
    """Chuyển violation_candidates của một lần phân tích thành các dòng bảng events."""
    rows = []
    candidates = result.get("violation_candidates", []) if isinstance(result, dict) else []
    has_direction_zones = bool(result.get("direction_zones")) if isinstance(result, dict) else False
    for index, event in enumerate(candidates if isinstance(candidates, list) else []):
        if not isinstance(event, dict):
            continue
        event_type = str(event.get("type") or "Sự kiện AI")
        known = {"type", "track_id", "vehicle", "plate", "frame", "time_seconds", "review_required", "detected_ts"}
        details = {key: value for key, value in event.items() if key not in known}
        try:
            track_id = int(event.get("track_id", 0))
            frame = int(event.get("frame", 0))
            offset = float(event.get("time_seconds", 0))
        except (TypeError, ValueError):
            track_id, frame, offset = 0, 0, 0.0
        rows.append((
            f"run:{job_id}:{index}:{track_id}:{event_type}",
            source_type, None, job_id, video_id,
            str(result.get("camera_id") or "") or None,
            source_name, event_type, track_id,
            str(event.get("vehicle") or "Không xác định"), event.get("plate"),
            frame, offset, created_at, None,
            # Sự kiện ngược chiều từ logic cũ (không có ROI) cần phân tích lại.
            int(event_type == WRONG_WAY_EVENT and not has_direction_zones),
            json.dumps(details, ensure_ascii=False), created_at,
        ))
    return rows


_INSERT_EVENT_SQL = """INSERT OR IGNORE INTO events
    (event_key, source_type, session_id, job_id, video_id, camera_id, source_name,
     event_type, track_id, vehicle, plate, frame, video_offset_seconds, detected_at,
     video_path, analysis_stale, details_json, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""


def _backfill_events(connection) -> None:
    """Migration 7: chép sự kiện cũ (analysis_runs + live_events) sang bảng events."""
    for job_id, video_id, source_name, created_at, result_json in connection.execute(
        "SELECT job_id, video_id, source_name, created_at, result_json FROM analysis_runs"
    ).fetchall():
        try:
            result = json.loads(result_json)
        except (json.JSONDecodeError, TypeError):
            continue
        source_type = "gradio" if str(source_name).startswith("Gradio") else "upload"
        connection.executemany(
            _INSERT_EVENT_SQL,
            _run_event_rows(job_id, video_id, source_name, created_at, result, source_type),
        )
    for row in connection.execute(
        """SELECT event_key, camera_id, source_name, track_id, vehicle, plate, event_type,
                  time_seconds, frame, detected_at, video_path FROM live_events"""
    ).fetchall():
        event_key, camera_id, source_name, track_id, vehicle, plate, event_type, offset, frame, detected_at, video_path = row
        connection.execute(_INSERT_EVENT_SQL, (
            event_key, _live_source_type(source_name), None,
            None, None, camera_id, source_name, event_type, track_id, vehicle, plate, frame,
            offset, detected_at, video_path, 0, "{}", detected_at,
        ))


def _live_source_type(source_name: str) -> str:
    name = str(source_name or "")
    if name.startswith("Webcam"):
        return "webcam"
    if name.startswith("Camera trực tiếp"):
        return "ip_camera"
    if "Capture" in name:
        return "screen"
    return "live"


class SQLiteStorage:
    def __init__(self, database_path: Path):
        self.database_path = Path(database_path)

    def connect(self):
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.database_path), timeout=5.0)
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _ensure_initialized(self) -> None:
        """Chạy schema/migration một lần cho mỗi file DB trong process.

        Trước đây mọi thao tác đều gọi initialize() (CREATE TABLE + kiểm tra migration),
        kể cả ở mỗi khung hình live.
        """
        key = str(self.database_path.resolve())
        if key in _INITIALIZED_DATABASES and self.database_path.exists():
            return
        with _INITIALIZE_LOCK:
            if key in _INITIALIZED_DATABASES and self.database_path.exists():
                return
            self.initialize()
            _INITIALIZED_DATABASES.add(key)

    def initialize(self) -> None:
        with closing(self.connect()) as connection:
            # WAL: đọc (dashboard/lịch sử) không bị chặn bởi ghi sự kiện live.
            connection.execute("PRAGMA journal_mode = WAL")
            with connection:
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS analysis_runs (
                        job_id TEXT PRIMARY KEY,
                        video_id TEXT NOT NULL,
                        source_name TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        result_json TEXT NOT NULL
                    )"""
                )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS uploaded_videos (
                        video_id TEXT PRIMARY KEY,
                        filename TEXT NOT NULL
                    )"""
                )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS camera_configs (
                        camera_id TEXT PRIMARY KEY,
                        direction_zones_json TEXT NOT NULL,
                        light_roi_json TEXT,
                        updated_at TEXT NOT NULL
                    )"""
                )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS schema_migrations (
                        version INTEGER PRIMARY KEY,
                        applied_at TEXT NOT NULL
                    )"""
                )

                self._apply_migration(
                    connection,
                    1,
                    [
                        "CREATE INDEX IF NOT EXISTS idx_analysis_runs_created_at "
                        "ON analysis_runs(created_at DESC)",
                        "CREATE INDEX IF NOT EXISTS idx_analysis_runs_video_id "
                        "ON analysis_runs(video_id)",
                    ],
                )
                self._apply_migration(
                    connection,
                    2,
                    [
                        "CREATE INDEX IF NOT EXISTS idx_camera_configs_updated_at "
                        "ON camera_configs(updated_at DESC)",
                        "CREATE INDEX IF NOT EXISTS idx_uploaded_videos_filename "
                        "ON uploaded_videos(filename)",
                    ],
                )
                self._apply_migration(
                    connection,
                    3,
                    [
                        """CREATE TABLE IF NOT EXISTS analysis_jobs (
                            job_id TEXT PRIMARY KEY,
                            video_id TEXT NOT NULL,
                            status TEXT NOT NULL,
                            progress INTEGER NOT NULL DEFAULT 0,
                            result_json TEXT,
                            output_path TEXT,
                            error TEXT,
                            updated_at TEXT NOT NULL
                        )""",
                        """CREATE TABLE IF NOT EXISTS training_jobs (
                            job_id TEXT PRIMARY KEY,
                            status TEXT NOT NULL,
                            weights_path TEXT,
                            error TEXT,
                            updated_at TEXT NOT NULL
                        )""",
                    ],
                )
                self._apply_migration(
                    connection,
                    4,
                    [
                        "CREATE INDEX IF NOT EXISTS idx_analysis_jobs_status_updated "
                        "ON analysis_jobs(status, updated_at DESC)",
                        "CREATE INDEX IF NOT EXISTS idx_training_jobs_status_updated "
                        "ON training_jobs(status, updated_at DESC)",
                    ],
                )
                self._apply_migration(
                    connection,
                    5,
                    [
                        """CREATE TABLE IF NOT EXISTS live_events (
                            event_key TEXT PRIMARY KEY,
                            camera_id TEXT NOT NULL,
                            source_name TEXT NOT NULL,
                            track_id INTEGER NOT NULL,
                            vehicle TEXT NOT NULL,
                            plate TEXT,
                            event_type TEXT NOT NULL,
                            time_seconds REAL NOT NULL DEFAULT 0,
                            frame INTEGER NOT NULL DEFAULT 0,
                            detected_at TEXT NOT NULL
                        )""",
                        "CREATE INDEX IF NOT EXISTS idx_live_events_detected_at "
                        "ON live_events(detected_at DESC)",
                        "CREATE INDEX IF NOT EXISTS idx_live_events_camera_id "
                        "ON live_events(camera_id)",
                    ],
                )
                self._apply_migration(
                    connection,
                    6,
                    [
                        "ALTER TABLE live_events ADD COLUMN video_path TEXT",
                    ],
                )
                self._apply_migration(
                    connection,
                    7,
                    [
                        """CREATE TABLE IF NOT EXISTS events (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            event_key TEXT NOT NULL UNIQUE,
                            source_type TEXT NOT NULL,
                            session_id TEXT,
                            job_id TEXT,
                            video_id TEXT,
                            camera_id TEXT,
                            source_name TEXT NOT NULL,
                            event_type TEXT NOT NULL,
                            track_id INTEGER NOT NULL DEFAULT 0,
                            vehicle TEXT NOT NULL,
                            plate TEXT,
                            frame INTEGER NOT NULL DEFAULT 0,
                            video_offset_seconds REAL NOT NULL DEFAULT 0,
                            detected_at TEXT NOT NULL,
                            video_path TEXT,
                            review_status TEXT NOT NULL DEFAULT 'pending',
                            reviewer_note TEXT,
                            reviewed_at TEXT,
                            analysis_stale INTEGER NOT NULL DEFAULT 0,
                            details_json TEXT NOT NULL DEFAULT '{}',
                            created_at TEXT NOT NULL
                        )""",
                        "CREATE INDEX IF NOT EXISTS idx_events_detected_at ON events(detected_at DESC, id DESC)",
                        "CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type)",
                        "CREATE INDEX IF NOT EXISTS idx_events_camera ON events(camera_id)",
                        "CREATE INDEX IF NOT EXISTS idx_events_review ON events(review_status)",
                        "CREATE INDEX IF NOT EXISTS idx_events_job ON events(job_id)",
                        "CREATE INDEX IF NOT EXISTS idx_events_video ON events(video_id)",
                        _backfill_events,
                    ],
                )
                self._apply_migration(
                    connection,
                    8,
                    [
                        "ALTER TABLE camera_configs ADD COLUMN lane_zones_json TEXT",
                        "ALTER TABLE uploaded_videos ADD COLUMN sha256 TEXT",
                        "ALTER TABLE uploaded_videos ADD COLUMN size_bytes INTEGER",
                        "ALTER TABLE uploaded_videos ADD COLUMN created_at TEXT",
                        "CREATE INDEX IF NOT EXISTS idx_uploaded_videos_sha256 ON uploaded_videos(sha256)",
                    ],
                )
                self._apply_migration(
                    connection,
                    9,
                    ["ALTER TABLE camera_configs ADD COLUMN direction_settings_json TEXT"],
                )

    @staticmethod
    def _apply_migration(connection, version: int, statements: list) -> None:
        applied = connection.execute(
            "SELECT version FROM schema_migrations WHERE version = ?", (version,)
        ).fetchone()
        if applied is not None:
            return
        for statement in statements:
            if callable(statement):
                statement(connection)  # migration dữ liệu viết bằng Python
            else:
                connection.execute(statement)
        connection.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (version, datetime.now().isoformat(timespec="seconds")),
        )

    def load_analysis_runs(self) -> list[dict[str, Any]]:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            rows = connection.execute(
                "SELECT job_id, video_id, source_name, created_at, result_json "
                "FROM analysis_runs ORDER BY created_at DESC"
            ).fetchall()
        runs = []
        for job_id, video_id, source_name, created_at, result_json in rows:
            try:
                result = json.loads(result_json)
                if not isinstance(result, dict):
                    result = {}
            except (json.JSONDecodeError, TypeError):
                result = {}
            runs.append({
                "job_id": job_id,
                "video_id": video_id,
                "source_name": source_name,
                "created_at": created_at,
                "result": result,
            })
        return runs

    def load_camera_config(self, camera_id: str) -> dict[str, Any]:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT direction_zones_json, light_roi_json, updated_at, lane_zones_json, "
                "direction_settings_json FROM camera_configs WHERE camera_id = ?",
                (camera_id,),
            ).fetchone()
        if row is None:
            return {
                "camera_id": camera_id,
                "direction_zones": [],
                "light_roi": None,
                "lane_zones": [],
                "direction_settings": None,
                "updated_at": None,
            }
        direction_zones = self._decode_json_list(row[0])
        light_roi = self._decode_json_list(row[1])
        if light_roi is not None and len(light_roi) != 4:
            light_roi = None
        return {
            "camera_id": camera_id,
            "direction_zones": direction_zones,
            "light_roi": light_roi,
            "lane_zones": self._decode_json_list(row[3]) or [],
            "direction_settings": self._decode_json_dict(row[4]),
            "updated_at": row[2],
        }

    @staticmethod
    def _decode_json_dict(value):
        try:
            decoded = json.loads(value) if value else None
        except (json.JSONDecodeError, TypeError):
            return None
        return decoded if isinstance(decoded, dict) else None

    @staticmethod
    def _decode_json_list(value):
        if value is None:
            return None
        try:
            decoded = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
        if isinstance(decoded, list):
            return decoded
        return []

    def save_camera_config(
        self,
        camera_id: str,
        direction_zones: list[dict],
        light_roi: list[float] | None,
        updated_at: str,
        lane_zones: list[dict] | None = None,
        direction_settings: dict | None = None,
    ) -> None:
        """lane_zones / direction_settings = None giữ nguyên giá trị đã lưu."""
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            with connection:
                connection.execute(
                    """INSERT INTO camera_configs
                    (camera_id, direction_zones_json, light_roi_json, updated_at, lane_zones_json,
                     direction_settings_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(camera_id) DO UPDATE SET
                        direction_zones_json = excluded.direction_zones_json,
                        light_roi_json = excluded.light_roi_json,
                        updated_at = excluded.updated_at,
                        lane_zones_json = COALESCE(excluded.lane_zones_json, camera_configs.lane_zones_json),
                        direction_settings_json = COALESCE(
                            excluded.direction_settings_json, camera_configs.direction_settings_json)""",
                    (
                        camera_id,
                        json.dumps(direction_zones, ensure_ascii=False),
                        json.dumps(light_roi) if light_roi is not None else None,
                        updated_at,
                        json.dumps(lane_zones, ensure_ascii=False) if lane_zones is not None else None,
                        json.dumps(direction_settings) if direction_settings is not None else None,
                    ),
                )

    def list_camera_ids(self) -> list[str]:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """SELECT camera_id FROM camera_configs
                   UNION SELECT camera_id FROM events WHERE camera_id IS NOT NULL AND camera_id != ''
                   ORDER BY 1"""
            ).fetchall()
        return [row[0] for row in rows]

    # ------------------------------------------------------------------ video tải lên
    def save_uploaded_video(
        self,
        video_id: str,
        filename: str,
        sha256: str | None = None,
        size_bytes: int | None = None,
    ) -> None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            with connection:
                connection.execute(
                    """INSERT INTO uploaded_videos (video_id, filename, sha256, size_bytes, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (video_id, filename, sha256, size_bytes, datetime.now().isoformat(timespec="seconds")),
                )

    def load_uploaded_video_filename(self, video_id: str) -> str | None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT filename FROM uploaded_videos WHERE video_id = ?",
                (video_id,),
            ).fetchone()
        return row[0] if row else None

    def find_uploaded_video_by_hash(self, sha256: str) -> list[str]:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            rows = connection.execute(
                "SELECT video_id FROM uploaded_videos WHERE sha256 = ? ORDER BY created_at",
                (sha256,),
            ).fetchall()
        return [row[0] for row in rows]

    def list_uploaded_videos(self) -> list[dict[str, Any]]:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """SELECT v.video_id, v.filename, v.size_bytes, v.created_at,
                          COUNT(r.job_id), MAX(r.created_at)
                   FROM uploaded_videos v
                   LEFT JOIN analysis_runs r ON r.video_id = v.video_id
                   GROUP BY v.video_id
                   ORDER BY COALESCE(v.created_at, MAX(r.created_at)) DESC"""
            ).fetchall()
        return [
            {
                "id": row[0],
                "filename": row[1],
                "size_bytes": row[2],
                "uploaded_at": row[3],
                "analysis_runs": row[4],
                "last_analyzed_at": row[5],
            }
            for row in rows
        ]

    def delete_video_records(self, video_id: str) -> list[str]:
        """Xóa video, các lần phân tích, job và sự kiện liên quan. Trả về đường dẫn file kết quả."""
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            with connection:
                output_paths = [
                    row[0] for row in connection.execute(
                        "SELECT output_path FROM analysis_jobs WHERE video_id = ? AND output_path IS NOT NULL",
                        (video_id,),
                    )
                ]
                connection.execute("DELETE FROM events WHERE video_id = ?", (video_id,))
                connection.execute("DELETE FROM analysis_runs WHERE video_id = ?", (video_id,))
                connection.execute("DELETE FROM analysis_jobs WHERE video_id = ?", (video_id,))
                connection.execute("DELETE FROM uploaded_videos WHERE video_id = ?", (video_id,))
        return output_paths

    def referenced_media_paths(self) -> set[str]:
        """Mọi file video mà DB còn trỏ tới (dùng khi dọn file mồ côi)."""
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """SELECT output_path FROM analysis_jobs WHERE output_path IS NOT NULL
                   UNION SELECT video_path FROM events WHERE video_path IS NOT NULL"""
            ).fetchall()
        return {str(Path(row[0]).resolve()) for row in rows}

    # ------------------------------------------------------------------ phân tích video
    def save_analysis_run(
        self,
        job_id: str,
        video_id: str,
        source_name: str,
        created_at: str,
        result: dict[str, Any],
        source_type: str = "upload",
    ) -> None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            with connection:
                connection.execute(
                    """INSERT OR REPLACE INTO analysis_runs
                    (job_id, video_id, source_name, created_at, result_json)
                    VALUES (?, ?, ?, ?, ?)""",
                    (
                        job_id,
                        video_id,
                        source_name,
                        created_at,
                        json.dumps(result, ensure_ascii=False),
                    ),
                )
                # Ghi lại thì thay toàn bộ sự kiện của lần phân tích này.
                connection.execute("DELETE FROM events WHERE job_id = ?", (job_id,))
                connection.executemany(
                    _INSERT_EVENT_SQL,
                    _run_event_rows(job_id, video_id, source_name, created_at, result, source_type),
                )

    def run_totals(self) -> dict[str, int]:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            row = connection.execute(
                """SELECT COUNT(*),
                          COALESCE(SUM(CASE WHEN json_valid(result_json)
                                THEN CAST(json_extract(result_json, '$.vehicles_detected') AS INTEGER) END), 0),
                          COALESCE(SUM(CASE WHEN json_valid(result_json)
                                THEN CAST(json_extract(result_json, '$.vehicles_crossed') AS INTEGER) END), 0)
                   FROM analysis_runs"""
            ).fetchone()
        return {"analysis_runs": row[0], "vehicles": row[1], "vehicles_crossed": row[2]}

    # ------------------------------------------------------------------ sự kiện live
    def save_live_events(
        self,
        camera_id: str,
        source_name: str,
        events: list[dict[str, Any]],
        video_path: str | None = None,
        session_id: str | None = None,
        source_type: str | None = None,
    ) -> int:
        if not events:
            return 0
        self._ensure_initialized()
        source_type = source_type or _live_source_type(source_name)
        fallback_detected_at = datetime.now().isoformat(timespec="seconds")
        rows = []
        for event in events:
            event_type = event.get("type", "Sự kiện AI")
            if event_type == PLATE_EVENT:
                continue
            track_id = int(event.get("track_id", 0))
            frame = int(event.get("frame", 0))
            time_seconds = float(event.get("time_seconds", 0))
            detected_ts = event.get("detected_ts")
            detected_at = (
                datetime.fromtimestamp(float(detected_ts)).isoformat(timespec="seconds")
                if isinstance(detected_ts, (int, float))
                else fallback_detected_at
            )
            known = {"type", "track_id", "vehicle", "plate", "frame", "time_seconds", "review_required", "detected_ts"}
            details = {key: value for key, value in event.items() if key not in known}
            rows.append((
                f"{camera_id}:{session_id or 'live'}:{track_id}:{event_type}:{frame}",
                source_type, session_id, None, None, camera_id, source_name, event_type,
                track_id, event.get("vehicle", "Không xác định"), event.get("plate"), frame,
                time_seconds, detected_at, str(video_path) if video_path else None, 0,
                json.dumps(details, ensure_ascii=False), fallback_detected_at,
            ))
        with closing(self.connect()) as connection:
            with connection:
                before = connection.total_changes
                connection.executemany(_INSERT_EVENT_SQL, rows)
                return connection.total_changes - before

    def load_live_events(self) -> list[dict[str, Any]]:
        """Dạng cũ (tương thích): sự kiện live, mới nhất trước."""
        items, _ = self.list_events(exclude_sources=RUN_SOURCE_TYPES, size=None)
        return [
            {
                "event_key": item["event_key"],
                "camera_id": item["camera_id"],
                "source_name": item["source_name"],
                "track_id": item["track_id"],
                "vehicle": item["vehicle"],
                "plate": item["plate"],
                "event_type": item["event_type"],
                "time_seconds": item["video_offset_seconds"],
                "frame": item["frame"],
                "detected_at": item["detected_at"],
                "video_path": item["video_path"],
            }
            for item in items
        ]

    def load_live_event(self, event_key: str) -> dict[str, Any] | None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            row = connection.execute(
                f"SELECT {', '.join(EVENT_COLUMNS)} FROM events WHERE event_key = ?",
                (event_key,),
            ).fetchone()
        return _event_row_to_dict(row) if row else None

    # ------------------------------------------------------------------ sự kiện (chung)
    def list_events(
        self,
        *,
        event_type: str | None = None,
        camera_id: str | None = None,
        review_status: str | None = None,
        source_type: str | None = None,
        exclude_sources: tuple[str, ...] = (),
        date_from: str | None = None,
        date_to: str | None = None,
        search: str | None = None,
        page: int = 1,
        size: int | None = 50,
    ) -> tuple[list[dict[str, Any]], int]:
        self._ensure_initialized()
        conditions, parameters = ["event_type != ?"], [PLATE_EVENT]
        for column, value in (
            ("event_type", event_type),
            ("camera_id", camera_id),
            ("review_status", review_status),
            ("source_type", source_type),
        ):
            if value:
                conditions.append(f"{column} = ?")
                parameters.append(value)
        if exclude_sources:
            conditions.append(f"source_type NOT IN ({', '.join('?' for _ in exclude_sources)})")
            parameters.extend(exclude_sources)
        if date_from:
            conditions.append("detected_at >= ?")
            parameters.append(date_from)
        if date_to:
            conditions.append("detected_at <= ?")
            parameters.append(date_to)
        if search:
            conditions.append("(source_name LIKE ? OR vehicle LIKE ? OR event_type LIKE ?)")
            parameters.extend([f"%{search}%"] * 3)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        with closing(self.connect()) as connection:
            total = connection.execute(f"SELECT COUNT(*) FROM events {where}", parameters).fetchone()[0]
            query = f"SELECT {', '.join(EVENT_COLUMNS)} FROM events {where} ORDER BY detected_at DESC, id DESC"
            query_parameters = list(parameters)
            if size is not None:
                query += " LIMIT ? OFFSET ?"
                query_parameters += [size, max(0, page - 1) * size]
            rows = connection.execute(query, query_parameters).fetchall()
        return [_event_row_to_dict(row) for row in rows], total

    def load_event(self, event_id: int) -> dict[str, Any] | None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            row = connection.execute(
                f"SELECT {', '.join(EVENT_COLUMNS)} FROM events WHERE id = ?", (event_id,)
            ).fetchone()
        return _event_row_to_dict(row) if row else None

    def update_event_review(self, event_id: int, review_status: str, reviewer_note: str | None) -> dict[str, Any] | None:
        if review_status not in REVIEW_STATUSES:
            raise ValueError("review_status chỉ nhận pending, confirmed hoặc rejected.")
        self._ensure_initialized()
        reviewed_at = None if review_status == "pending" else datetime.now().isoformat(timespec="seconds")
        with closing(self.connect()) as connection:
            with connection:
                cursor = connection.execute(
                    "UPDATE events SET review_status = ?, reviewer_note = ?, reviewed_at = ? WHERE id = ?",
                    (review_status, reviewer_note, reviewed_at, event_id),
                )
        return self.load_event(event_id) if cursor.rowcount else None

    def data_version(self) -> str:
        """Dấu vết rẻ của dữ liệu: đổi khi có sự kiện mới, rà soát, lần phân tích hay video mới."""
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            row = connection.execute(
                """SELECT
                       (SELECT COUNT(*) FROM events),
                       (SELECT COALESCE(MAX(id), 0) FROM events),
                       (SELECT COALESCE(SUM(CASE review_status WHEN 'confirmed' THEN id * 2
                                                               WHEN 'rejected' THEN id * 3 ELSE 0 END), 0)
                          FROM events),
                       (SELECT COUNT(*) FROM analysis_runs),
                       (SELECT COUNT(*) FROM uploaded_videos),
                       (SELECT COALESCE(MAX(updated_at), '') FROM camera_configs)"""
            ).fetchone()
        return "-".join(str(value) for value in row)

    def event_counts(self) -> dict[str, Any]:
        """Số sự kiện (không tính nhận diện biển số) theo trạng thái rà soát và loại."""
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            by_status = dict(connection.execute(
                "SELECT review_status, COUNT(*) FROM events WHERE event_type != ? GROUP BY review_status",
                (PLATE_EVENT,),
            ).fetchall())
            by_type = dict(connection.execute(
                "SELECT event_type, COUNT(*) FROM events WHERE event_type != ? GROUP BY event_type",
                (PLATE_EVENT,),
            ).fetchall())
        return {
            "total": sum(by_status.values()),
            "by_status": {status: by_status.get(status, 0) for status in REVIEW_STATUSES},
            "by_type": by_type,
        }

    def save_analysis_job(self, job_id: str, video_id: str, status: str, progress: int = 0,
                          result: dict[str, Any] | None = None, output_path: str | None = None,
                          error: str | None = None) -> None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            with connection:
                connection.execute(
                    """INSERT INTO analysis_jobs
                    (job_id, video_id, status, progress, result_json, output_path, error, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        status = excluded.status,
                        progress = excluded.progress,
                        result_json = COALESCE(excluded.result_json, analysis_jobs.result_json),
                        output_path = COALESCE(excluded.output_path, analysis_jobs.output_path),
                        error = excluded.error,
                        updated_at = excluded.updated_at""",
                    (
                        job_id,
                        video_id,
                        status,
                        progress,
                        json.dumps(result, ensure_ascii=False) if result is not None else None,
                        output_path,
                        error,
                        datetime.now().isoformat(timespec="seconds"),
                    ),
                )

    def load_analysis_job(self, job_id: str) -> dict[str, Any] | None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            row = connection.execute(
                """SELECT job_id, video_id, status, progress, result_json, output_path, error
                FROM analysis_jobs WHERE job_id = ?""",
                (job_id,),
            ).fetchone()
        if row is None:
            return None
        result = json.loads(row[4]) if row[4] else None
        job = {
            "job_id": row[0],
            "video_id": row[1],
            "status": row[2],
            "progress": row[3],
        }
        if result is not None:
            job["result"] = result
        if row[5]:
            job["output_path"] = row[5]
        if row[6]:
            job["error"] = row[6]
        return job

    def save_training_job(self, job_id: str, status: str,
                           weights_path: str | None = None, error: str | None = None) -> None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            with connection:
                connection.execute(
                    """INSERT INTO training_jobs
                    (job_id, status, weights_path, error, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        status = excluded.status,
                        weights_path = COALESCE(excluded.weights_path, training_jobs.weights_path),
                        error = excluded.error,
                        updated_at = excluded.updated_at""",
                    (
                        job_id,
                        status,
                        weights_path,
                        error,
                        datetime.now().isoformat(timespec="seconds"),
                    ),
                )

    def load_training_job(self, job_id: str) -> dict[str, Any] | None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT job_id, status, weights_path, error FROM training_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        if row is None:
            return None
        job = {"job_id": row[0], "status": row[1]}
        if row[2]:
            job["weights_path"] = row[2]
        if row[3]:
            job["error"] = row[3]
        return job

    def reconcile_interrupted_jobs(self) -> None:
        self._ensure_initialized()
        with closing(self.connect()) as connection:
            with connection:
                now = datetime.now().isoformat(timespec="seconds")
                connection.execute(
                    """UPDATE analysis_jobs
                    SET status = 'failed', error = 'Tác vụ bị gián đoạn khi backend khởi động lại.',
                        updated_at = ?
                    WHERE status IN ('queued', 'running')""",
                    (now,),
                )
                connection.execute(
                    """UPDATE training_jobs
                    SET status = 'failed', error = 'Tác vụ bị gián đoạn khi backend khởi động lại.',
                        updated_at = ?
                    WHERE status IN ('queued', 'running')""",
                    (now,),
                )
