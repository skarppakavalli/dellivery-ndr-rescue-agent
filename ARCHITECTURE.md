# Architecture

Today backend/main.py builds FastAPI, loads backend/config.py settings during startup and mounts backend/api.py for GET /health. Everything below is proposed.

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

## Unverified TMS behaviour

Verify pagination parameters, response schemas, eligible statuses, opt-out scope, idempotency lifetime, conflict handling, payment and address side effects, slot cutoffs and final delivery visibility. Gold data describes evaluation expectations only.
