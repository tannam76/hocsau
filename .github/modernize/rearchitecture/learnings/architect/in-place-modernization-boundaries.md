# In-Place Modernization Boundaries

Preserve the existing runtime and contracts for brownfield modernization unless cleanup is explicitly required.

## What Happened
For TrafficMind task t2, the repository is already a working React/FastAPI/SQLite application. A full rewrite would over-expand scope and invent target architecture not requested. The discovery artifacts therefore use a phased migration boundary and freeze existing HTTP/WebSocket/SQLite contracts while split candidates remain advisory.

## Takeaway
Use `migration_boundary.yaml::strategy: phased` for maintainability work in an existing stack. Put implementation scope in `must_rewrite`, not `source_anchors`. Preserve environment-variable model configuration and mark unavailable weights/datasets/GPU features incomplete rather than generating fake evidence.

## History
- 2026-11-28 (TrafficMind/t2): initial
- 2026-11-28 (TrafficMind/t2 rediscovery): revalidated the phased in-place boundary; external API, SQLite and resource absence contracts remain frozen/must-preserve, while auth, process-state durability and single-session capture are explicit phased defect findings rather than rewrite scope.
