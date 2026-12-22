# AI assistance log

## Milestone 0.1

Codex inspected the supplied documents and analyzed 2,000 events and 300 conversations locally with Python. It summarized findings and highlighted opt-out ambiguity. The developer approved discovery and supplied stack, policy and evaluation decisions.

## Milestone 0.2

Codex drafted documentation, initialized uv, selected foundation dependencies, wrote settings, logging, health route and tests. Four pytest cases passed. Starlette warned about future HTTPX TestClient compatibility. A three-second startup probe was premature. A readiness retry verified Uvicorn on loopback and the server was stopped. No external TMS or model integration was exercised. Code and assumptions await developer review.

## M1

Codex inspected official sandbox documentation, provisioned a development tenant, inspected field names and status effects, and exercised all five writes on fresh synthetic NDRs. Two pincode probes returned 500 and one test pin failed the serviceability guard. The final smoke run used the fresh fixture pincode, verified correction and observed one booking event after replay. Codex implemented the async adapter, settings, tests and documentation. Mock tests cover throttling and response loss without flooding the sandbox. Persistence and production approval remain outstanding.
