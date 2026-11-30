# SQLite Persistence Repository

Keep SQLite schema evolution additive and route direct SQL through a repository for brownfield compatibility.

## What Happened

In TrafficMind/t2.2, direct `sqlite3` calls were spread across `backend/main.py` while the existing database shape was already used as a public/data contract. The remediation introduced `backend/storage.py` and migration versions that preserve table and column names and decode malformed JSON safely.

## Takeaway

Use `SQLiteStorage` for SQLite access. Add indexes and migration records idempotently, preserve existing JSON TEXT columns, and fail closed when legacy JSON is malformed. Do not rebuild or add constraints to existing tables without an explicitly validated migration and rollback plan.

## History

- 2026-11-28 (TrafficMind/t2.2): initial
