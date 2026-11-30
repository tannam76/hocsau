# Backend Session Log

## [t2.1] Remediate API authorization and capture/job lifecycle findings
- Added opt-in bearer/X-API-Token protection for state-changing routes while preserving local unauthenticated development mode.
- Persisted analysis/training job state in SQLite additive migration 3 and reconciled queued/running jobs to failed after restart.
- Preserved all existing route shapes and session-ID mismatch behavior for capture operations.
- Verified 17 backend tests, 2 frontend tests, backend compilation, and runtime health/401 probes.
- Learnings consumed: none; cross-role architecture and PM artifacts used.
