# Architecture Index

## Upstream Artifacts Consumed
- `.github/modernize/rearchitecture/artifacts/t1-pm.md` - existing observable behavior, API inventory and resource boundaries.
- `.github/modernize/rearchitecture/artifacts/project-profile.yaml` - project scope and LOC baseline.
- `.github/modernize/rearchitecture/artifacts/unit_graph.yaml` - prior unit boundary baseline.
- `.github/modernize/rearchitecture/artifacts/migration_boundary.yaml` - prior phased migration intent.
- `.github/modernize/rearchitecture/artifacts/wire_contracts.yaml` - prior external contract inventory.

## Evidence Mapping
- `t1-pm.md#Backend API Surface` -> `wire_contracts.yaml` route families and HTTP/WebSocket contracts.
- `project-profile.yaml#project.loc` -> independent source inventory did not alter the LOC fact.
- `unit_graph.yaml#units/backend-api` -> source route declarations in `backend/main.py:498-1543`.
- `migration_boundary.yaml#strategy` -> in-place phased modernization scope; no full rewrite committed.

## Implementation Guide

**This index is not the full contract. Do not implement from this file alone; follow the artifact paths below.**

### Global artifacts

- `unit_graph.yaml`
  - who reads: all implementation workers
  - use for: unit boundaries, entry points, dependencies and shared refs
  - consume: find the assigned unit, then follow its source anchors, dynamic entrypoints and depends_on
- `migration_boundary.yaml`
  - who reads: all implementation workers
  - use for: implementation scope
  - consume: modify only must_rewrite rows plus required copy-as-is dependencies; source_anchors are not rewrite targets
- `wire_contracts.yaml`
  - who reads: backend/frontend integration workers
  - use for: external REST/WebSocket/SQL contract fidelity and semantic divergence
  - consume: filter rows where unit matches the assigned unit
- `shared_modules.yaml`
  - who reads: workers touching shared modules
  - use for: field whitelists and migration strategy
  - consume: filter rows where used_by_units includes the assigned unit
- `cross_unit_state.yaml`
  - who reads: backend/AI/frontend workers
  - use for: implicit camera, job, screen and model state
  - consume: filter rows where writer.unit or reader.unit matches the assigned unit
- `seams.yaml`
  - who reads: frontend/backend integration workers
  - use for: frozen-side rules and bridge conversion
  - consume: filter seams whose cut_between touches the assigned unit

### Critical architecture defects

- **CRITICAL - no API authorization boundary:** all mutation, upload, analysis, training and screen-control routes are anonymous in `backend/main.py:498-1543`; deployment needs an explicit authenticated/authorized boundary before public exposure.
- **HIGH - process-memory-only job/session state:** `ANALYSIS_JOBS`, `TRAINING_JOBS`, `SCREEN_CAPTURE_STATE` and `LIVE_ANALYZERS` live in module globals (`backend/main.py:125-136`). Restart or multiple workers can lose status, output discovery or session ownership.
- **HIGH - one live camera/session slot:** `LIVE_CAMERA_CAPTURE`, `LIVE_CAMERA_ID` and `SCREEN_CAPTURE_STATE` are singleton globals (`backend/main.py:133-160`) and cannot represent independent concurrent camera sessions.
- **HIGH - reproducibility:** `package.json` dependency entries use `latest`; Node package resolution is not source-pinned.
- **MEDIUM - SQLite coupling:** route modules use direct `sqlite3` transactions and JSON text columns (`backend/main.py:275-341`) rather than a repository/ORM boundary.
- **MEDIUM - frontend concentration:** `src/App.jsx` owns dashboard, camera, upload, analysis, screen capture and history state; it is a migration split candidate, not a target unit commitment.

### Unit: frontend-app

- external trigger: React page at `/` with dashboard, camera, violations and statistics surfaces
- must read:
  - `units/frontend-app/behavior.yaml`
  - `units/frontend-app/bindings.yaml`
  - `units/frontend-app/unit_decomposition.yaml`
- relevant global rows:
  - `wire_contracts.yaml`: unit `frontend-app` and backend contracts it consumes
  - `shared_modules.yaml`: rows used by `frontend-app`
  - `cross_unit_state.yaml`: flows touching `frontend-app`
  - `seams.yaml`: cuts touching `frontend-app`
- before DONE: report artifact paths read, preserve hard contracts, centralized API config result, unresolved runtime checks and build/runtime evidence

### Unit: backend-api

- external trigger: FastAPI HTTP/WebSocket routes and background jobs
- must read:
  - `units/backend-api/behavior.yaml`
  - `units/backend-api/bindings.yaml`
  - `units/backend-api/unit_decomposition.yaml`
- relevant global rows:
  - `wire_contracts.yaml`: rows unit `backend-api`
  - `shared_modules.yaml`: rows used by `backend-api`
  - `cross_unit_state.yaml`: writer/reader `backend-api`
  - `seams.yaml`: cuts touching `backend-api`
- before DONE: report artifact paths read, all must-preserve API/SQLite/state contracts, unresolved resource features and build/test evidence

### Unit: ai-engine

- external trigger: live frame, uploaded video and screen capture jobs
- must read:
  - `units/ai-engine/behavior.yaml`
  - `units/ai-engine/bindings.yaml`
  - `units/ai-engine/unit_decomposition.yaml`
- relevant global rows:
  - `wire_contracts.yaml`: semantic divergence and SQL/API evidence used by AI
  - `shared_modules.yaml`: rows used by `ai-engine`
  - `cross_unit_state.yaml`: writer/reader `ai-engine`
  - `seams.yaml`: cuts touching `ai-engine`
- before DONE: report artifact paths read, preserve direction/track/optional-model behavior, mark unavailable weights/datasets/GPU explicitly, and provide test evidence
