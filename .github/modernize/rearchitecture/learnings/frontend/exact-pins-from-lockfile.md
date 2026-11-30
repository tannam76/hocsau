# Exact Frontend Pins From Lockfile

When pinning frontend packages for reproducibility without upgrading, use the exact versions already resolved by the lockfile.

## What Happened
TrafficMind task t2.3 found all five root frontend dependencies specified as `latest`, while the committed package lock already resolved concrete package versions. The manifest and lockfile root specs were changed to those same exact versions, avoiding a separate package upgrade and preserving current behavior.

## Takeaway
For a pin-only task, set every direct dependency to the existing `package-lock.json` resolved version, update the lockfile root dependency specs, and verify exact equality across the manifest, lock root, and resolved package entry. Keep the existing transitive lock graph intact. Recheck the final manifest and lock after install/dry-run validation or concurrent workspace activity.

## History
- 2026-11-28 (TrafficMind/t2.3): initial
