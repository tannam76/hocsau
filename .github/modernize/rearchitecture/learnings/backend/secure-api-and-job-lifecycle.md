# Secure API And Job Lifecycle

One-sentence description: For TrafficMind, authorization is opt-in by environment token and job lifecycle state must be persisted and reconciled across restarts.

## What Happened

TrafficMind task t2.1 found anonymous mutation routes and process-memory-only analysis/training jobs. The backend now accepts `TRAFFIC_API_TOKEN` through bearer or `X-API-Token` headers for mutations and sensitive downloads; when the variable is absent, local loopback development behavior remains unchanged.

## Takeaway

Keep REST route paths and response shapes intact. Add token protection without inventing account identities. Persist job status/output/weights paths in SQLite and reconcile queued/running rows to failed on restart. Never return synthetic results or weights.

## History
- 2026-11-28 (TrafficMind/t2.1): initial
