## [t1] Inventory TrafficMind user flows
- Codebase/domain discoveries: The UI exposes dashboard, camera, event history, and summary sections. Persisted dashboard/history/export records come from uploaded-video analyses; live camera events remain transient. Training and conditional Gradio are API/UI surfaces outside the main React dashboard.
- Non-obvious behavior: Root `requirements.txt` is absent; the backend manifest is `backend/requirements.txt`. The project has a YOLO baseline weight and CPU inference dependencies, but no datasets directory and no available CUDA device. Camera config uses browser `PUT` against a CORS method list that omits `PUT`; runtime verification is required.
- Wrong assumptions and corrections: Do not treat the public embedded player as inference, live detections as persisted history, “Thống kê” as a chart, or Settings/Profile controls as working admin features.
- Debugging dead-ends and what actually worked: Large source files exceeded one-view limits; bounded line ranges plus targeted route/control searches exposed the relevant behavior.
- Techniques/patterns worth reusing: Trace visible controls to API routes, then inspect persistence/result handlers to distinguish transient UI state from durable product records. Do not inspect user databases when a source-level behavior baseline is sufficient.
- Learnings consumed: [(none)]

## [t1-redispatch] Revalidate the behavior inventory
- Codebase/domain discoveries: Redispatched inventory was already well captured in `t1-pm.md`; the independent update was to ground upstream dependencies and confirm the current dirty/staged Git state.
- Wrong assumptions and corrections: Existing pre-research source evidence must be mapped to project-structure, data-model, tech-stack, and architecture-index artifacts rather than being represented as new dependency findings.
- Debugging dead-ends and what actually worked: A no-change `git status --porcelain=v1 -b` recheck confirmed staged and unstaged user work without resetting or deleting anything.
- Techniques/patterns worth reusing: Preserve a PM artifact as the baseline and use independent repository-state verification for redispatches; do not rewrite the board or source files.
- Learnings consumed: [pm/flow-inventory-baseline]
