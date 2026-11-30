# t1 — TrafficMind Current User-Flow and Behavior Inventory

**Role:** PM  
**Project:** TrafficMind (`D:\hoccccsauu`)  
**Observed:** 2026-11-28 (read-only source inventory)  
**Status:** Baseline captured for downstream design, implementation, and parity validation.

## Scope Baseline

- **Discovery method:** Read the project README, package metadata and HTML entry point; enumerate the `src/` and `backend/` trees; inspect the React navigation, controls and API calls, FastAPI route handlers, analysis results, backend tests, and backend requirements. The checked-in test scope is also noted below.
- **Items discovered:** 3 frontend source files, 4 backend source/test/dependency files, and the project README, package manifest, and HTML entry point (10 files total).
- **Items in scope:** 9 files were directly read for behavior evidence: README, package manifest, HTML entry point, `App.jsx`, `main.jsx`, both backend modules, backend tests, and backend requirements. `styles.css` was enumerated but not used as behavior evidence. Generated `dist/`, dependencies, uploads, videos, and the existing SQLite database were not inspected as user data and were not modified.
- **Explicitly absent:** Root `requirements.txt`; dependencies are listed at `backend/requirements.txt`. No `context.md`, `decisions.md`, clarification, constitution, PM log/inbox, or topology fanout artifact was present at preflight. The coordinator's `board.md` and `project-profile.yaml` were read; `board.md` remains unchanged.
- **Git baseline:** `git status --short --branch` returned `## main...origin/main` and `?? .github/`. This inventory preserves that pre-existing untracked tree. No source, data, or Git state was changed.
- **Boundary:** This is a description of the current observable product, not a modernization design or sign-off. Priorities rank existing user journeys for coverage; they do not represent the separate P0/P1/P2 implementation plan.

## User Scenarios & Testing

The visible product presents an “administrator/operator” persona, but no sign-in, role management, or authenticated account flow was found. All visible screens are within one dashboard.

### User Story 1 — Review real dashboard totals (Priority: P1)

As an operator, I want to see recorded traffic and event totals so I can review what completed analyses actually produced.

**Why this priority:** This is the dashboard’s primary purpose and is the first visible surface.

**Independent test:** Start the API and open the dashboard with an empty database, then with one completed analysis; compare displayed totals to the persisted result without adding synthetic records.

**Acceptance Scenarios:**
1. **Given** there are no saved analysis runs, **when** the dashboard loads, **then** totals show zero/empty states and the traffic panel asks the operator to analyze a video.
2. **Given** completed video analyses exist, **when** the dashboard loads or an analysis completes, **then** summary metrics and event categories reflect saved results.
3. **Given** the backend is unavailable, **when** the dashboard loads, **then** it indicates API offline/not connected and does not present demo totals as actual data.

### User Story 2 — Inspect a live camera source (Priority: P1)

As an operator, I want to open a webcam, IP/RTSP feed, public embedded camera, or screen-captured player and see the applicable live view and detections.

**Why this priority:** Live monitoring is a central navigation destination and provides the live traffic context.

**Independent test:** Use an explicitly authorized real camera/source and verify its live view; separately exercise a browser camera permission denial and an unavailable source. Do not substitute fabricated frames.

**Acceptance Scenarios:**
1. **Given** a supported browser camera and permission, **when** the operator starts Webcam, **then** the camera preview displays and live vehicle detections/track overlays update.
2. **Given** a valid RTSP/RTSPS/HTTP(S) source, **when** the operator connects it, **then** the backend reads frames and displays the annotated feed; invalid or unreachable sources produce an error.
3. **Given** a public camera option is selected, **when** the operator opens it, **then** an embedded public player is shown; the player alone is not represented as YOLO inference.
4. **Given** browser Region Capture is supported and the operator grants display capture, **when** automatic recognition starts, **then** only the visible embedded player is cropped and sent for analysis, with a separate annotated result preview.
5. **Given** Region Capture is unavailable but MSS/desktop capture is ready, **when** the operator selects a monitor and draws a region at least 64×64 pixels, **then** the chosen region is captured until stopped or invalidated. An invalid/stale region requires reselection.
6. **Given** a captured player is hidden, obscured, or outside the selected monitor, **when** visibility is lost, **then** MSS pauses capture while retaining the session; after a frame gap over five seconds, tracking is reset before processing resumes.
7. **Given** the operator stops a live session, **when** stop succeeds, **then** the UI returns to the disconnected state. Ending browser display permission also terminates Region Capture.

### User Story 3 — Analyze an uploaded traffic video (Priority: P1)

As an operator, I want to upload a real video, configure counting/rule regions, and review an annotated result.

**Why this priority:** This is the implemented source of persisted dashboard totals, history, and downloadable reports.

**Independent test:** Use an operator-supplied supported video, upload it, configure the count line and optional regions, run analysis, and verify job status, results, and output video. Do not use a generated substitute.

**Acceptance Scenarios:**
1. **Given** a selected file whose browser MIME type begins with `video/`, **when** the operator selects it, **then** a local preview is shown. Other MIME types are rejected with an explanatory notice.
2. **Given** a supported video file (MP4, MOV, AVI, MKV, or WEBM) up to 200 MB, **when** upload completes, **then** it is stored locally and becomes eligible for analysis. Unsupported type, missing video MIME, or oversize upload returns an error.
3. **Given** a stored video and available Ultralytics/model dependencies, **when** the operator starts analysis, **then** a queued/running progress indicator is shown and completion displays counts, review candidates, and an annotated MP4 link.
4. **Given** the uploaded video cannot be decoded, contains no valid frames, or analysis fails, **when** the job is processed, **then** its failure is exposed instead of fabricated results.
5. **Given** no configured light ROI or direction ROI, **when** results are shown, **then** the UI states that the corresponding rule was not checked/configured.

### User Story 4 — Configure camera-specific rule regions (Priority: P1)

As an operator, I want to load/save a named camera’s rule configuration so future analyses use the correct regions and permitted direction.

**Independent test:** Load an unconfigured camera ID, draw a polygon with at least three points and its allowed-direction vector against a real video preview, save, reload, and compare the saved values. Also validate an invalid camera ID and incomplete drawing.

**Acceptance Scenarios:**
1. **Given** a valid camera ID (letters, digits, dot, underscore, hyphen, colon; at most 128 characters), **when** the operator loads its settings, **then** saved zones/light ROI are displayed or the UI reports that none are saved.
2. **Given** a loaded video preview, **when** the operator draws a direction polygon, completes it, chooses vector start and end, and saves, **then** the zone is associated with that camera ID and can be reloaded.
3. **Given** a zone being drawn has fewer than three polygon points or no distinct vector endpoints, **when** completion/save is attempted, **then** the operator is asked to finish or cancel rather than treating an incomplete zone as saved.
4. **Given** an existing zone, **when** the operator removes it and saves, **then** the changed configuration is used for later analysis; previously saved analysis results are not silently rewritten.
5. **Given** the operator draws a light ROI around a signal on the video, **when** analysis runs with that ROI, **then** a red-light event is only considered when a vehicle crosses the configured count line while the ROI appears red. The UI warns that this is a review candidate.

### User Story 5 — Review and filter saved events (Priority: P1)

As an operator, I want to search and filter the recorded events so I can locate an item for human review.

**Independent test:** Use events created by a real completed analysis; verify the latest-event panel, search, type filter, empty result state, and event detail notice.

**Acceptance Scenarios:**
1. **Given** saved analysis events, **when** the history is shown, **then** each row displays an event ID, vehicle, plate value (or “Chưa nhận diện”), event type, source video, video time, and a detail action.
2. **Given** a search term, **when** the operator enters it, **then** matching vehicle, plate, type, source/camera, or event ID rows remain; clearing the query restores matches.
3. **Given** an event category, **when** the operator selects it, **then** only events of that type remain; if nothing matches, an empty-state message is shown.
4. **Given** an event row is opened, **when** its detail action is selected, **then** a notice summarizes its ID/type/source/time and reminds the operator that it needs review.
5. **Given** no saved analysis events exist, **when** recent activity/history loads, **then** empty-state text is shown rather than placeholder incidents.

### User Story 6 — Export a report (Priority: P2)

As an operator, I want to download a spreadsheet of saved analysis runs and their event candidates.

**Independent test:** Export with an empty and a populated store; verify the workbook has analysis and event sheets and contains only saved results. Verify a missing spreadsheet dependency returns an error.

**Acceptance Scenarios:**
1. **Given** saved runs, **when** the operator chooses either Excel export control, **then** a workbook download includes run totals and event fields, including whether review is required.
2. **Given** no runs exist, **when** export succeeds, **then** the workbook contains headers but no invented records.
3. **Given** the workbook dependency is unavailable, **when** export is requested, **then** the UI surfaces the backend error.

### User Story 7 — Use backend-only analysis/training tools (Priority: P2)

As an operator/integrator, I want the documented API tools to report real job states and results without claiming a UI flow that does not exist.

**Independent test:** With actual local dataset/model resources, call the documented training API and optional Gradio page. If resources are absent, verify the documented setup prerequisite and leave this flow unvalidated.

**Acceptance Scenarios:**
1. **Given** a valid dataset YAML under the configured dataset directory and an available training runtime, **when** training is requested, **then** the API returns a job ID; status reports queued/running/completed/failed, and best weights are downloadable only after completion.
2. **Given** the dataset is missing/outside the configured directory or Ultralytics is unavailable, **when** training is requested, **then** the API rejects it; it does not fabricate a training result.
3. **Given** Gradio is installed, **when** `/gradio` is opened, **then** it exposes a video, allowed-direction, and count-line analysis form with annotated-video and JSON outputs. The route is not guaranteed when Gradio is absent.

## Functional Behavior Inventory

| ID | Priority | Observable baseline behavior | Evidence |
|---|---|---|---|
| REQ-001 | P1 | The dashboard shows real saved-run vehicle totals, crossings, event count, run count, and camera status. Empty storage is displayed as zero/empty, not demo metrics. | `src/App.jsx` (166-279, 1620-1665); `backend/main.py` (1199-1265); README |
| REQ-002 | P1 | Navigation switches the dashboard heading and scrolls to overview, camera, event history, or traffic-stat summary. The stats surface currently shows a single aggregate count and explanatory text, not a time-series chart. | `src/App.jsx` (17-22, 1590-1630, 1660-1675) |
| REQ-003 | P1 | A public camera selection opens an embedded player; a separate action can open YouTube. Displaying an embed alone is explicitly not AI analysis. | `src/App.jsx` (34-41, 1188-1203, 1640-1688); README “Screen Capture” |
| REQ-004 | P1 | Webcam access requires browser camera permission; accepted frames are analyzed and shown with vehicle labels, confidence, track IDs, trajectories, and direction-state overlays. Denial/unsupported browser is reported. | `src/App.jsx` (1246-1329); `backend/main.py` (1267-1301); `backend/analysis.py` (359-734) |
| REQ-005 | P1 | Operator-supplied RTSP/RTSPS/HTTP(S) feeds connect through the API. Invalid URL, OpenCV unavailability, open failure, missing frames, and later read/inference errors are surfaced; a failed polling feed is disconnected. | `src/App.jsx` (1188-1244); `backend/main.py` (525-612) |
| REQ-006 | P1 | Region Capture requires explicit display permission and browser Region Capture support; it crops the iframe, streams JPEG frames over a local WebSocket, shows metrics/result frames, and handles denied permission, missing frame, malformed/error messages, socket close, and stop. | `src/App.jsx` (932-1151); `backend/main.py` (939-1120) |
| REQ-007 | P1 | MSS capture lists local monitors, offers a full-monitor snapshot for region selection, enforces a 64×64 minimum, locks the selection until reselection, reports coordinate/monitor errors, and can pause when a selected embedded player is hidden/outside its monitor. Windows physical coordinates depend on Per-Monitor DPI awareness. | `src/App.jsx` (279-293, 706-911, 1794-1837); `backend/main.py` (614-937, 1122-1197); README “Screen Capture” |
| REQ-008 | P1 | Camera configs are keyed by camera ID and can store normalized direction polygons/vectors and a normalized signal ROI. Drawing requires a video preview; zones can be removed, then saved/reloaded. Saved configuration does not rewrite previous results. | `src/App.jsx` (1399-1520); `backend/main.py` (138-171, 233-285, 456-484); `backend/analysis.py` (86-159); README |
| REQ-009 | P1 | The operator selects a local video preview, uploads it to the API, and sees upload state. The browser checks `video/*`; the server accepts MP4/MOV/AVI/MKV/WEBM video MIME up to 200 MB and reports unsupported/oversized inputs. | `src/App.jsx` (1333-1347, 1523-1538); `backend/main.py` (1304-1342) |
| REQ-010 | P1 | Uploaded video analysis returns a job ID and progress; completion provides actual counts, review candidates, feature-configuration notices, and an annotated MP4. Failure/unknown job/not-ready output have explicit errors. | `src/App.jsx` (606-660, 1541-1567, 1730-1768); `backend/main.py` (331-383, 1345-1379); `backend/analysis.py` (735-1107) |
| REQ-011 | P1 | Vehicle classes are car, motorcycle, bus, and truck. ByteTrack assigns tracks; a count line records crossings. In the UI, count-axis choices collapse to down/right; polygon/vector rules are camera-specific. Opposite sustained movement may be confirmed as wrong-way; ambiguous turns/motion remain review/normal. | `src/App.jsx` (1404-1467, 1670-1730); `backend/analysis.py` (23-24, 187-330, 359-734); README |
| REQ-012 | P1 | Red-light, wrong-lane, helmet, and plate events are conditional: signal region/color threshold; lane-zone environment configuration; helmet weights with expected class labels; plate weights plus Tesseract OCR. Results are candidates for human review. Live-only events are not the saved video history. | `backend/analysis.py` (47-63, 359-734, 735-1107); `backend/main.py` (413-454, 1199-1265); README |
| REQ-013 | P1 | `/api/violations` is built from persisted video analysis runs. Old wrong-way results with no direction zones are relabeled “Cần phân tích lại hướng”; Excel and dashboard totals use saved runs. | `backend/main.py` (1199-1265); README |
| REQ-014 | P1 | The history search is case-insensitive and searches vehicle, plate, type, camera/source, and event ID; category filtering uses available event types; event detail is a review reminder. Recent activity shows at most four items. | `src/App.jsx` (663-680, 1775-1790) |
| REQ-015 | P2 | Excel export is available from the page heading and history table. The workbook contains analysis-run and event sheets; lack of `openpyxl` returns service unavailable. | `src/App.jsx` (1570-1583, 1785-1788); `backend/main.py` (1381-1418) |
| REQ-016 | P2 | Training is API-only: a dataset YAML must be within `TRAFFIC_DATASETS_DIR`; epochs and image size are bounded; job status and best weights are exposed after completion. No training UI exists in `src/App.jsx`. | `backend/main.py` (227-231, 385-411, 1420-1455); README “Huấn luyện” |
| REQ-017 | P2 | If Gradio is installed, `/gradio` offers a separate video-analysis form and output; otherwise this route is absent. | `backend/main.py` (1458-1486); `backend/requirements.txt` |
| REQ-018 | P2 | The visible “Cấu hình” action only announces future availability; the profile control has no action handler. No authentication, account, or user administration flow was found. | `src/App.jsx` (1590-1607) |

## Backend API Surface (Not all routes have a UI)

The UI consumes `GET /api/health`, `/api/dashboard`, `/api/violations`; `GET/PUT /api/camera/config`; camera connect/disconnect/frame/analyze routes; video upload and analysis start/status/result routes; Excel export; and MSS/Region Capture monitor, snapshot, start/region/status/frame/stop plus `/api/screen/ws`.

Additional backend-only routes are `POST /api/training`, `GET /api/training/{job_id}`, and `GET /api/training/{job_id}/weights`. `/gradio` is conditional on its package being installed. Error responses include unavailable AI/OCR/report/screen dependencies, invalid or missing resources, camera connection/read failures, invalid frame/upload, missing jobs/results, and conflicting/stale screen sessions.

**Runtime integration risk for architect verification:** The UI saves camera configuration with `PUT /api/camera/config`, while the API CORS middleware currently lists only `GET` and `POST` as allowed methods (`backend/main.py`, lines 67-80 and 461-484). Because the development UI and API use different origins, the browser may reject the preflight and make Save fail. This is source-inspection evidence, not a runtime test result; tester should verify it explicitly.

## Resource and Data Boundaries

- The project contains `yolo26n.pt`; the inspected project virtual environment resolves `torch`, `ultralytics`, `cv2`, `mss`, `pytesseract`, `openpyxl`, and `gradio`.
- `torch.cuda.is_available()` returned `False`. The inference path selects CPU when CUDA is unavailable, so GPU absence does not itself block the baseline inference flow; performance is unverified.
- No project `datasets/` directory was present. Training remains **incomplete/unverified** until the operator supplies a real labeled Ultralytics dataset and YAML under `TRAFFIC_DATASETS_DIR` (default project `datasets/`), then runs the training API. No dataset or fake metrics were created.
- Helmet/plate model paths and Tesseract executable readiness were not established by this source inventory. Treat those detection modes as incomplete until the operator supplies compatible weights; helmet class labels must match the documented expected names. Plate recognition additionally needs the Tesseract binary and, if not on `PATH`, `TESSERACT_CMD`.
- Red-light detection requires a valid ROI; wrong-way requires a saved direction polygon/vector; lane detection requires configured `TRAFFIC_LANE_ZONES`. These modes must report missing setup rather than imply they were checked.
- SQLite is the local history source for uploaded-video metadata, analysis results, and per-camera configs. Existing database contents were not read or altered.
- Inference events are review candidates, not legal determinations. Video upload, live camera, screen capture, training, and Gradio output are distinct flows; live-session counts/events are not evidence of persisted video history.

## Observable Gaps and Edge Cases to Preserve

1. The dashboard event count excludes informational plate-recognition events; the history can display plate recognition as an event.
2. Live camera detections are transient; the persisted dashboard/event/export flows are populated by completed uploaded-video analysis.
3. The video analysis count axis UI offers the down/right representatives, while API internals accept up/down/left/right. Verify intended directional parity before changing the control.
4. Camera config requires a working CORS preflight for `PUT`; this must be validated before declaring the save/load journey complete.
5. “Thống kê” is a summary panel, not a chart. Settings/profile labels are not functional account/configuration flows.
6. Public camera iframe availability and browser Region Capture compatibility depend on external providers/browser support and were not runtime-tested.
7. No frontend `test` script exists in `package.json`; current backend tests focus on direction-rule cases and camera-config persistence. They do not cover the full user-flow inventory.

## Success Criteria

- **SC-001:** Every visible navigation destination and interactive control is mapped to a current journey or explicitly labeled as inert/placeholder; no unmapped product feature is silently assumed.
- **SC-002:** 100% of dashboard/history/export claims in the baseline are traceable to saved video-analysis data; transient live observations are distinguished from persisted records.
- **SC-003:** Each primary journey above has at least one independently verifiable acceptance scenario, including empty/error/resource-limited cases.
- **SC-004:** No acceptance evidence requires synthetic traffic, incidents, model outputs, or dataset contents.
- **SC-005:** Any resource-dependent rule is marked unavailable until its actual model/configuration is supplied and a real run proves output.

## Key User-Facing Entities

- **Uploaded video:** Operator-supplied video plus its local upload identity and original filename.
- **Analysis run:** A completed/failed processing attempt with actual counts, configuration status, and optional annotated video.
- **Event candidate:** A track-associated rule/recognition observation with type, video time, and review-required status.
- **Camera configuration:** Camera identifier plus direction zones/vector and optional signal region.
- **Live session:** A temporary webcam, IP feed, or screen-capture connection and its current detections/metrics.
- **Training job:** A queued/running/completed/failed request based on an operator-provided dataset.

## Requirements Quality Checklist

- [x] Inventory identifies the operator and the lack of authenticated admin flows.
- [x] Every primary user journey has a priority and observable acceptance cases.
- [x] Requirement IDs are unique and sequential (18 IDs total).
- [x] User-facing empty, error, and resource-dependent behaviors are included.
- [x] Source evidence is cited without duplicating implementation code.
- [x] Current behavior is distinguished from modernization requirements and unverified assumptions.
- [x] No fake data, database changes, source changes, or runtime claims were introduced.

## Verification

- Source cross-check: frontend UI/actions, backend routes, analysis outputs, README instructions, package scripts, requirements, and existing backend test coverage were inspected.
- Environment check: baseline weight/model dependencies and dataset/GPU availability were checked without modifying files or data.
- Runtime/build tests: not run; this assignment is a read-only behavior inventory, not implementation or runtime validation.
- Redispatched 2026-11-28: repository state was rechecked independently with `git status --porcelain=v1 -b`. The existing staged project-profile addition and source/user modifications remained unchanged. No checkout, reset, database operation, push, or file deletion was performed.

## Upstream Artifacts Consumed

- `.github/modernize/rearchitecture/artifacts/project-structure.md` — functional domains, runtimes, persistence, tests, and resource groups.
- `.github/modernize/rearchitecture/artifacts/tech-stack.md` — technology inventory, dependency constraints, and unavailable resource boundaries.
- `.github/modernize/rearchitecture/artifacts/data-model.md` — persisted and process-memory entities.
- `.github/modernize/rearchitecture/artifacts/architecture_index.md` — unit and contract index used to confirm scope boundaries.
- `.github/modernize/rearchitecture/board.md` — current phase/task status; read-only and unchanged.
- `.github/modernize/rearchitecture/learnings/pm/flow-inventory-baseline.md` — prior PM evidence-classification guidance.

## Evidence Mapping

- `project-structure.md#Major functional areas` → Dashboard, history, camera, upload, capture, export, inference, and training journeys in this inventory.
- `project-structure.md#Persistence` → REQ-001, REQ-013, REQ-015 and the distinction between saved analysis records and transient live sessions.
- `tech-stack.md#Frontend/Backend` → Supported API/browser surfaces and resource-dependent flows.
- `tech-stack.md#Configuration and Resource Blockers` → Edge cases and REQ-012, REQ-016, REQ-017 boundaries.
- `data-model.md#Key Entities` → Analysis-run, uploaded-video, camera-config, live-session, training-job, and event-candidate entities.
- `architecture_index.md#Unit: frontend-app` → User-facing scope and frontend behavior evidence boundary.
- `architecture_index.md#Unit: backend-api` / `Unit: ai-engine` → API-backed and resource-dependent behavior boundaries.
- `board.md#Phase: Discovery` → t1 redispatch scope and downstream dependency context.
