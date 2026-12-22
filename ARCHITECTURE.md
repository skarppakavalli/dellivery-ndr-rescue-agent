# Architecture

Today backend/main.py builds FastAPI, loads backend/config.py settings during startup and mounts backend/api.py for GET /health. M1 adds a lifespan-scoped TMS adapter in app.state.tms. The surrounding workflows and storage are proposed.

## Modular monolith

```text
React customer chat + ops console       Evaluation driver
                 |                            |
                 +--------- FastAPI ----------+
                              |
                    Consent and ownership
                              |
              LangGraph conversation workflow
                  |                       |
        Local privacy checks       Deterministic rules
                  |                       |
        Groq candidates only       Confirmed action
                                          |
PostgreSQL <---- state, jobs, audit ------+---- TMS adapter
     |                                             |
     +---- worker for polling, timers, retries ----+
```

- **api / evaluation** share the same application workflow. React, TypeScript and Tailwind provide a WhatsApp-style web chat and operator takeover later.
- **agent / privacy** use LangGraph for multi-turn state. Isolate sensitive data locally before Groq handles multilingual intent and structured candidate extraction. Model undecided. Fail closed on uncertain redaction. No model write tools.
- **rules** enforce authorization, consent, ownership, confirmation, IST dates and address checks. Recheck before sending or writing to catch takeover races.
- **tms** centralizes HTTPX requests, Tenacity retry policy and a shared per-key budget. Honor Retry-After on 429. Reuse persisted keys after 500s and uncertain responses. Test with RESPX.
- **jobs** polls the paginated feed and schedules reminders, escalation and retries. Forty pages of 50 consume more than one minute of sustained capacity at 30 requests/minute. Avoid redundant reads. Webhooks can reduce latency but may drop events.
- **db** uses SQLAlchemy 2.0 and Alembic. One PostgreSQL store simplifies transactions and deployment. Workers must claim jobs atomically and recover abandoned work. A shared codebase reduces operational overhead but requires coordination between workers and requests.

## Conceptual data model

Tenant → shipment (AWB) → NDR (unique tenant and NDR ID) → conversation → messages. Keep consent and operator ownership separate from workflow progress. Store one pending proposal with its confirmation state per conversation. Preserve sequential action records with immutable payload, key, status and TMS result. Persist scheduled work and audit events with tenant references. Track usage cost and final delivery independently of TMS acceptance. These are logical records, not a fixed table count.

## Mandatory evaluation contract (unimplemented)

Enable only under EVAL_ENABLED. Bind creation to the supplied key’s tenant. Never log the key or substitute a default sandbox key. Resolve subsequent turns through that binding.

**POST /api/eval/conversations**

```json
{"awb": "...", "tms_api_key": "..."}
```
Response
```json
{"conversation_id": "...", "messages": [{"text": "..."}]}
```

**POST /api/eval/conversations/{id}/messages**

```json
{"text": "..."}
```
Response
```json
{"messages": [{"text": "..."}]}
```

Wait for agent processing including required TMS write-back before returning replies. This adds latency. A queued write cannot be reported as completed.

## M1 transport

See [contract observations](docs/tms_contract.md). One AsyncClient and rolling 60-second limiter serve all tasks on one event loop. A digest identifies each key budget. The limiter checks capacity and records admission without yielding, then sleeps asynchronously only when blocked. Cooldowns are shared per key. Use a single TMS execution process and one shared adapter. Separate workers, replicas or independent adapters need coordination before sharing keys. Budget state is volatile and retained per key until shutdown.

Request-local Bearer headers and no outgoing cookies isolate tenants. Validate payloads, serialize once, acquire capacity on every attempt and parse typed responses. Retry transport failures, 408, 429, 500, 502, 503 and 504 with Tenacity full jitter (0.5 second exponential multiplier, 5 second cap). Retry-After accepts seconds or HTTP dates, with a conservative 60-second fallback for malformed 429 values. Three attempts by default. Timeouts apply per connection and I/O phase, excluding limiter waits.

Permanent denotes rejection or invalid data. Transient denotes exhausted temporary failures. UncertainWrite means a write may have committed, including malformed success or earlier response loss. Reconcile before creating a different action. M2 must persist payloads and keys before dispatch.
