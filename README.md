# Dellivery NDR Rescue Agent

India AI Open Round 2 · FDE Build

M1 includes the async TMS adapter, FastAPI liveness endpoint and validated configuration. The recovery workflows, LLM integration, database, jobs, evaluation routes and UI are planned.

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

## M1 verification

See [TMS contract](docs/tms_contract.md). The normal pytest command uses RESPX and requires no key. Startup creates the pool without sending requests. Use app.state.tms for all tenants and pass the appropriate SecretStr per call. No public TMS routes or worker yet.

Only on the provisioned development machine, run `uv run python smoke_tms.py --development-writes` separately. This creates two fresh synthetic NDRs and writes an address and a replayed booking. The script checks the ignored .env key against the locally pinned .env.dev-fingerprint. Never pin evaluator credentials. Stop other TMS callers first and allow a fresh minute of capacity. A nonserviceable fixture may prevent the address test.
