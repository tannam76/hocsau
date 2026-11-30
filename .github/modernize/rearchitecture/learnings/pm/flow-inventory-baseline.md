# Flow Inventory Baseline

When documenting a brownfield UI, distinguish what is visibly clickable from what is actually persisted or exposed by the backend.

## What Happened

For TrafficMind task t1, source inspection showed that the React dashboard lists saved uploaded-video results, while camera and screen-capture detections are transient. Training exists only through API routes, Gradio is conditional, and visible Settings/Profile controls do not implement administration. A public embedded player is not itself an inference source. These distinctions prevent parity checks from treating a label or live preview as a delivered workflow.

## Takeaway

Trace each visible UI action into the API handler and storage/result path. Explicitly classify a behavior as persisted, session-only, conditional on resources, placeholder, or unverified. Keep the report grounded in real data and do not infer runtime success from source declarations alone.

## History
- 2026-11-28 (TrafficMind/t1): initial
