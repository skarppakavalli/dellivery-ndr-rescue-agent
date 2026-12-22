# Architecture

Today backend/main.py builds FastAPI, loads backend/config.py settings during startup and mounts backend/api.py for GET /health. M1 adds a lifespan-scoped TMS adapter in app.state.tms. M2 implements the persistence and polling subset described below. Agent and UI flows remain proposed.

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

Permanent denotes rejection or invalid data. Transient denotes exhausted temporary failures. UncertainWrite means a write may have committed, including malformed success or earlier response loss. Reconcile before creating a different action. M2 persists payloads and keys before dispatch.

## M2 implemented persistence

```mermaid
erDiagram
    tenants ||--o{ shipments : owns
    shipments ||--o{ ndr_events : receives
    shipments ||--o{ opt_outs : suppresses
    ndr_events ||--o| conversations : starts
    conversations ||--o{ messages : contains
    conversations ||--o{ tms_actions : authorizes
    shipments ||--o{ tms_actions : targets
    conversations ||--o{ scheduled_jobs : schedules
    conversations ||--o{ usage_events : measures
    conversations o|--o{ audit_events : records
    shipments o|--o{ audit_events : records
```

Tenant UUID is carried on every owned record. Composite foreign keys enforce tenant and action shipment associations. UTC timestamptz created_at records first detection on NDRs and suppression time on opt-outs. Nullable shipment status means unknown. Ownership, workflow, suppression and action status are independent.

Store manages a pre-ping asyncpg pool (5 connections plus 5 overflow) and short SQLAlchemy sessions. Fernet protects credentials, customer/address snapshots, remarks, messages and action bodies. Pending JSONB holds a kind and sealed body. HMAC fingerprints support key and normalized Indian phone lookup. No raw credentials in job metadata. API responses are reduced to status, payment mode, opt-out and next attempt. Audit and usage records are schema foundations, with action completion auditing implemented. Only write allowlisted metadata. No model usage collection yet.

### Authorization and recovery

1. stage replaces a proposal under a conversation lock and increments its version. Explicit opt-out suppresses locally here. The trusted caller invokes authorize immediately for consent withdrawal, without asking for confirmation.
2. authorize checks the current version, locks the shipment and commits one action per tenant, conversation and version. Duplicate confirmation returns its original UUID. A trigger protects the stored payload, identifiers and idempotency key. Only subsequent separately authorized actions may book delivery after address or payment changes.
3. execute claims under lock, increments the attempt counter and commits a five-minute lease. Credential retrieval closes before HTTP. Submit through app.state.tms with the persisted key and body. Save the result in a separate transaction, checking claim state and attempt count.
4. Proposed durable policy allows two retries after 30 and 120 seconds for transient failures, three executions total including the first. Each execution uses the M1 immediate retry policy. Permanent rejection or exhausted transient attempts fail. Uncertain responses, expired leases and actions aged 15 minutes before dispatch enter UNKNOWN_RESULT for manual reconciliation. These thresholds are local safeguards, not a TMS retention guarantee. Never invent a new key for an ambiguous booking.
5. resume_due performs a bounded tenant-scoped recovery pass when called. It can resume committed pending work after restart. No unattended write loop or manual review UI runs yet. Caller authorization, role checks, calendar policy and final eligibility checks belong to future trusted workflows. No public action endpoint exists.

### Polling and jobs

One lifespan poller scans the configured development key only. An in-process guard rejects overlap. Each event commits independently. Restart at page one after interruption. Tenant/external ID upserts refresh last-seen and preserve original detection and existing conversations. Never close by omission. Feed snapshots do not overwrite verified payment/address changes. Prepare NEW records for unknown or NDR status unless suppressed. No outreach or per-event shipment GET. Check eligibility and consent again before future contact.

Wait three seconds between feed pages and yield between records. This targets about 20 ordinary page reads/minute, leaving room under the default 30/minute limit. Forty pages require at least 117 seconds of inter-page waits plus processing, then the configured delay. Retries share the budget. No strict fairness or cross-process guard. Shutdown cancels polling before closing HTTP and database resources.

Jobs deduplicate by tenant and caller-supplied identity. Claim due or expired rows using FOR UPDATE SKIP LOCKED and a two-minute lease. The incrementing attempt count fences stale completion. finish completes or schedules a retry. cancel blocks later completion. Reminder, escalation and reconciliation handlers remain unimplemented.
