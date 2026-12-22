# Dellivery NDR Rescue Agent

India AI Open Round 2 · FDE Build

M2 includes the async TMS adapter, PostgreSQL persistence, durable action and job services, and optional development polling. Chat, agent, evaluation routes and UI remain planned.

## Run locally

Install uv and use Python 3.12. From the repository root in PowerShell run

```powershell
uv sync --locked
uv run python -m pytest -q
uv run uvicorn backend.main:app --no-access-log
```

In another terminal run `Invoke-RestMethod http://127.0.0.1:8000/health`. Expect `{"status":"ok"}`. This checks process liveness only. Stop with Ctrl+C.

Liveness works without database credentials. GET /ready checks database access to the migrated tenants table and returns 503 when unavailable. It never calls TMS. EVAL_ENABLED remains reserved.

See [discovery](docs/discovery.md), [business rules](docs/business_rules.md), [architecture and evaluation contracts](ARCHITECTURE.md), [plan](docs/implementation_plan.md) and [AI usage](docs/ai_usage_log.md).

## M1 verification

See [TMS contract](docs/tms_contract.md). The normal pytest command uses RESPX and requires no key. Startup creates the pool without sending requests. Use app.state.tms for all tenants and pass the appropriate SecretStr per call. No public TMS routes or worker yet.

Only on the provisioned development machine, run `uv run python smoke_tms.py --development-writes` separately. This creates two fresh synthetic NDRs and writes an address and a replayed booking. The script checks the ignored .env key against the locally pinned .env.dev-fingerprint. Never pin evaluator credentials. Stop other TMS callers first and allow a fresh minute of capacity. A nonserviceable fixture may prevent the address test.

## M2 PostgreSQL

Use two separate databases. On this development machine an isolated PostgreSQL 18 cluster lives in ignored .pgdata on loopback port 55482. Its local bootstrap account is for development only. From the repository root, start it only if stopped.

```powershell
$pg = "C:\Program Files\PostgreSQL\18\bin\pg_ctl.exe"
& $pg -D .pgdata status
& $pg -D .pgdata -l .pgdata/server.log start
uv run alembic upgrade head
uv run alembic current
uv run alembic check
uv run python -m pytest -q
uv run uvicorn backend.main:app --workers 1 --no-access-log
```

After stopping the app, optionally stop this cluster with `& $pg -D .pgdata stop`. No Windows service was installed.

For another machine create empty ndr_dev and ndr_test databases with dedicated PostgreSQL roles and schema privileges. Set DATABASE_URL and TEST_DATABASE_URL in ignored .env using postgresql+asyncpg://USER:PASSWORD@HOST:PORT/DB with URL-encoded credentials. Set ENCRYPTION_KEY to a securely generated Fernet key (32 random bytes encoded with URL-safe base64). For a new .env without that setting, append it locally without displaying it.

```powershell
uv run python -c "from cryptography.fernet import Fernet; open('.env','a').write('\nENCRYPTION_KEY='+Fernet.generate_key().decode()+'\n')"
```

Keep the original key backed up privately. Replacing it breaks both decryption and identity matching. Run migrations explicitly. Tests upgrade only a separately configured ndr_test and use synthetic tenants without truncating tables. Without TEST_DATABASE_URL PostgreSQL tests skip.

POLLING_ENABLED defaults to false. Enable only with a dedicated development TMS_API_KEY and migrated database. POLL_INTERVAL_SECONDS is the pause after each completed or interrupted scan. Keep a single process. There is no automatic write worker. See ARCHITECTURE.md for recovery and job APIs.
