# API

Admin keys can call everything. Reviewer keys can only call `/v1/review-queue*` and `/v1/leaderboard*`.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/healthz` | Liveness check (no auth) |
| GET | `/readyz` | Readiness: Postgres + Redis + broker (no auth) |
| GET | `/metrics` | Prometheus metrics (no auth) |
| POST | `/v1/api-keys` | Create API key (admin); raw key returned once |
| GET | `/v1/api-keys` | List API keys (admin) |
| DELETE | `/v1/api-keys/{id}` | Revoke API key (admin) |
| POST | `/v1/task-sets` | Create task set (admin) |
| GET | `/v1/task-sets` | List task sets (admin) |
| GET | `/v1/task-sets/{id}` | Get task set (admin) |
| POST | `/v1/task-sets/{id}/tasks` | Add task (prompt, capability, grader) (admin) |
| POST | `/v1/models` | Register model endpoint (admin) |
| GET | `/v1/models` | List model endpoints (admin) |
| GET | `/v1/models/{id}` | Get model endpoint (admin) |
| POST | `/v1/eval-runs` | Start run; fans out task x model items, enqueues to Celery, 202 (admin) |
| GET | `/v1/eval-runs/{id}` | Status + per-model aggregates (counts, mean latency, cost) (admin) |
| POST | `/v1/eval-runs/{id}/cancel` | Cancel run; workers check before executing (admin) |
| GET | `/v1/eval-runs/{id}/dead-letters` | List dead-lettered items (admin) |
| POST | `/v1/dead-letters/{run_item_id}/replay` | Requeue a dead-lettered item (idempotent cost rollup) (admin) |
| GET | `/v1/review-queue?status=&capability=&limit=` | Review items, oldest first, with prompt, model output, grades (admin/reviewer) |
| POST | `/v1/review-queue/{id}/claim` | Atomically claim an open review item (409 on conflict) (admin/reviewer) |
| POST | `/v1/review-queue/{id}/resolve` | Resolve with `{label: 0..1, notes}`; label is authoritative (admin/reviewer) |
| GET | `/v1/review-queue/stats` | Open/claimed/resolved counts, mean time-to-resolve (admin/reviewer) |
| GET | `/v1/leaderboard?task_set_id=&capability=` | Per-model mean score, pass rate, n, mean/p95 latency, cost (admin/reviewer) |
| GET | `/v1/leaderboard/history?model_name=` | Score per model_version over eval runs (regression view) (admin/reviewer) |
| GET | `/v1/leaderboard/capabilities?model_endpoint_id=` | Score breakdown by capability (admin/reviewer) |
