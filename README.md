# Dellivery NDR Rescue Agent

India AI Open Round 2 · FDE Build

Milestone 0.2 provides a FastAPI liveness endpoint and validated configuration. The recovery workflows, external clients, database, jobs, evaluation routes and UI are planned.

## Run locally

Install uv and use Python 3.12. From the repository root in PowerShell run

```powershell
uv sync --locked
uv run python -m pytest -q
uv run uvicorn backend.main:app --no-access-log
```

In another terminal run `Invoke-RestMethod http://127.0.0.1:8000/health`. Expect `{"status":"ok"}`. This checks process liveness only. Stop with Ctrl+C.

No credentials or database are needed. Optionally copy .env.example to .env and edit locally. Environment variables take precedence. Empty secrets are optional. The timing and rate settings are validated at startup. Polling and EVAL_ENABLED have no runtime effect yet.

See [discovery](docs/discovery.md), [business rules](docs/business_rules.md), [architecture and evaluation contracts](ARCHITECTURE.md), [plan](docs/implementation_plan.md) and [AI usage](docs/ai_usage_log.md).
