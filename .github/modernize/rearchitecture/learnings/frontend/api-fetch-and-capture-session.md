# Frontend API Fetch and Capture Sessions

Use a shared API wrapper for REST authentication and require backend-issued capture session IDs before activating capture state.

## What Happened

TrafficMind task t2.1.1 found direct frontend `fetch()` calls could not consistently add the backend API token, and capture flows could activate without validating the session ID returned by the backend.

## Takeaway

Use `apiFetch()` for frontend REST calls and `apiHeaders()` for caller-provided headers. Configure the browser token from `VITE_API_TOKEN`; the backend remains authoritative via `TRAFFIC_API_TOKEN`. Validate `session_id` on both MSS start and WebSocket ready responses, then include the ID in region and stop requests. Do not synthesize or reuse a fallback session ID.

## History
- 2026-11-28 (TrafficMind/t2.1.1): initial
