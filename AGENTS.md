# Working agreements

Work one approved milestone at a time. Keep changes inside this repository, batch related tests and explain decisions for the technical walkthrough. Stop for approval before committing or pushing.

Use Python 3.12 and uv from the repository root. Run `uv run python -m pytest -q` and inspect `git status --short -uall` before handoff. Record AI assistance and verification in docs/ai_usage_log.md.

Read ARCHITECTURE.md and docs/business_rules.md before changing behaviour. Keep a modular monolith with PostgreSQL jobs. Avoid distributed infrastructure, RAG and multi-agent systems. Add modules when they have work to do.

Keep the pilot pack outside Git. Use synthetic fixtures. Never log credentials or raw customer identity, contact or address data. Keep those fields away from external models. Use mocked TMS tests unless live access is explicitly approved. Preserve tenant isolation and the exact evaluation contracts.
