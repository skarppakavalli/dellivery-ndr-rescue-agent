# Implementation sequence

1. **0.1 discovery** — approved. Keep both JSONL fixtures outside Git.
2. **0.2 foundation** — configuration, health, documentation and tests only.
3. **TMS contract** — verify schemas and pagination before implementing HTTPX. Mock reads, serviceability, writes, 429, 500 and uncertain results with RESPX. M1 complete with authorized synthetic sandbox probes only. Gate operational writes on M2 durable action storage.
4. **Persistence and jobs** — introduce PostgreSQL, SQLAlchemy 2.0 and Alembic. Test tenant isolation, deduplication, retry key reuse, restart recovery and timer cancellation with a controlled clock.
5. **Dedicated privacy milestone** — extract free-text address components locally. Test mixed scripts, names, phone numbers, logs and outbound model payloads with synthetic cases. Block unsafe requests before enabling Groq.
6. **Conversation workflow** — implement LangGraph, structured candidates and deterministic rules. Test all nine outcomes, Sunday and midnight boundaries, consent, corrected confirmations and takeover races.
7. **Evaluation and UI** — implement the flagged synchronous contracts in ARCHITECTURE.md. Replay 300 local conversations with intermediate checks. Build customer chat and operator inbox with takeover and cost reporting.
8. **Walkthrough** — demonstrate recovery, failed writes, no-response handoff and privacy safeguards. Report measured results separately from targets.

Steps after M1 are proposed and unimplemented. Resolve API uncertainties and production consent approval before relying on those behaviours.
