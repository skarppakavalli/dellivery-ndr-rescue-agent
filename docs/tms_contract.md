# M1 TMS sandbox contract

[Official sandbox documentation](https://d2fx6o52qv8n2b.cloudfront.net/) lists routes, request fields, the 30/minute limit per Bearer key, 429 with Retry-After, flaky 5xx, nullable next_page and Idempotency-Key. The observations below are development probes, not production guarantees. No customer records are reproduced.

## Reads

- GET /v1/ndr accepts status=open or closed, page (one-based), per_page (documented example 50) and awb. Observed open and closed pages with per_page=1 and next_page=2. AWB lookup also returns an envelope, including a single result after scheduling when status was omitted. Use page(key, awb=...) without status for lookup. The events iterator defaults to open. No stable ordering or snapshot guarantee verified.
- Envelope shape is `{"data":[],"page":1,"per_page":50,"total":0,"next_page":null}` (illustrative empty result). Stop on null. The client requires consecutive positive page numbers and matching returned page, and rejects empty nonterminal pages.
- Each event includes string ndr_id, awb, brand, reason_code, courier_remark, payment_mode, timestamp attempted_at, integer attempt_no and cod_amount, customer {name, phone, preferred_language nullable}, address {line1, city, pincode}, items [{sku, name, qty}]. No explicit NDR status in either observed feed. Do not infer all closure rules.
- GET /v1/shipments/{awb} returns awb, brand, status, payment_mode, cod_amount, address, next_attempt (null or {date, slot}), opted_out boolean and timeline [{at timestamp, event string, detail string}]. Observed NDR, DELIVERY_FAILED timeline entry and REATTEMPT_SCHEDULED after booking. Payment link absent from shipment read. No delivered event or final success metric verified.
- GET /v1/pincodes/{pincode} returns pincode string, valid and serviceable booleans. Require both before correction. Observed server failures as well as negative and positive checks. Treat technical failure separately from a negative check.
- Missing shipment returned 404 with error {code, message}. A 500 had an error envelope. Other error shapes and Retry-After format are unverified. Discard error bodies.

## Shipment writes

POST under /v1/shipments/{awb}/. All five returned 200 with awb, status, next_attempt, address, payment_mode, payment_link (nullable), opted_out. Protect payment links like credentials.

| Suffix | Request fields | Observed effect on fresh test NDR |
|---|---|---|
| reattempt | date YYYY-MM-DD, slot morning/afternoon/evening, note | REATTEMPT_SCHEDULED with date and slot. Same-key same-body replay returned equivalent data and one scheduling event. |
| address | line1, landmark, city, pincode | NDR with no next attempt. Follow-up GET confirmed changed line1 and no booking. |
| payment-mode | mode prepaid | NDR, PREPAID_PENDING with link and no next attempt in response. No evidence of payment completion. |
| rto | reason | RTO_CONFIRMED |
| opt-out | empty JSON object | opted_out true with NDR status. Cross-shipment scope unknown. |

No immediate automatic booking was observed for correction or conversion. Later asynchronous effects are unknown. Re-attempt dates must be today through day +3 in IST excluding Sundays. Workflow-level calendar validation and confirmation remain future work.

The docs specify header support only. Retention, key namespace, concurrent duplicates, changed-body conflicts and error caching are unknown. Never recycle a logical key for another operation. An uncertain write requires reconciliation using its original key and payload. M1 does not persist either.

## Sandbox-only setup

POST /v1/sandbox/tenants with name returned 201 {tenant_id, api_key, ndr_events}. POST /v1/sandbox/ndr with reason_code, language and customer_name returned 201 with a full NDR. No automatic retries for fixture creation. POST /v1/webhooks with url for ndr.created is documented only and deferred.
