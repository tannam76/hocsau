## [t2.3] Pin frontend dependencies
- Codebase/domain discoveries: all five direct frontend dependencies were declared as `latest`; `package-lock.json` already resolved each to a concrete version. Matching manifest pins to those existing lock resolutions avoids an unnecessary runtime upgrade.
- Wrong assumptions and corrections: npm is invoked as `npm.cmd` on this Windows shell because the PowerShell `npm.ps1` shim is blocked by execution policy. The project already had an uncommitted `test` script and an untracked frontend API test; both were preserved and used for verification.
- Debugging dead-ends and what actually worked: a dry-run `npm.cmd ci --dry-run --ignore-scripts` validated package/lock agreement without replacing existing `node_modules`; build output was sent outside the repo to avoid overwriting existing `dist/`. A final post-validation inspection found the lockfile root declarations had returned to `latest`; reapplied the exact pins and rechecked the final state rather than relying on an earlier validation snapshot.
- Techniques/patterns worth reusing for future tasks: use each resolved direct version from the existing package lock as the pin when the goal is reproducibility without dependency upgrades; validate exact manifest/root-lock/resolved equality.
- Learnings consumed: []

## [t2.1.1] Integrate frontend API token and capture-session handling
- Codebase/domain discoveries: backend mutations accept `X-API-Token` or bearer auth, while capture start responses provide the session ID that must accompany region updates and stop requests.
- Wrong assumptions and corrections: the frontend needs a shared REST wrapper because direct `fetch()` calls bypassed the backend token boundary; browser WebSocket headers are not needed because WebSocket capture retains loopback/local-origin enforcement.
- Debugging dead-ends and what actually worked: independent runtime probes confirmed 401 without the token and 200 with `X-API-Token` while health remained 200.
- Techniques/patterns worth reusing for future tasks: use `apiFetch()` for every REST call and validate capture `session_id` immediately after start/ready before activating session UI state.
- Learnings consumed: [frontend/exact-pins-from-lockfile]
