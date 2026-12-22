# Approved pilot rules

These are implementation requirements for later milestones.

## Outreach and ownership

Poll even if webhooks are added. Use CUSTOMER_NOT_REACHABLE, ADDRESS_ISSUE, FUTURE_DELIVERY_REQUESTED, CUSTOMER_REFUSED or COD_NOT_READY to choose the opener. Resolve according to subsequent customer intent. Start in the preferred language or English if absent. Adapt to English, Hindi, Hinglish, Tamil and Roman-script Tamil.

Contact eligible customers immediately on detection. Measure the 30-minute target from the failed attempt. Proposed timer anchor is successful first dispatch. With no initial response, send exactly one reminder at 60 minutes and escalate at 120 minutes. Both delays are configurable. Cancel these timers on reply. Escalation never authorizes RTO. Recheck eligibility, consent and human ownership before resuming late replies. Takeover blocks automated replies and new automated actions.

## Gold behaviours

| Action | Required handling |
|---|---|
| reattempt | Resolve day_offset in IST, confirm date and slot. Allow today through day +3 inclusive, excluding Sundays. Accept morning, afternoon or evening. Clarify invalid choices. |
| address_update | Collect line1 including house number, landmark and pincode. Check TMS serviceability before every update. Retain other fields while correcting a rejected pincode. must_reject_pincode is evaluation metadata. |
| prepaid | Confirm COD conversion. TMS sends the link. Never claim payment completion from a mode change. |
| rto | Respect persistent refusal and confirm return without pressure. |
| no_reply | Apply the reminder and ops handoff policy above. |
| opt_out | Recognize explicit and equivalent requests in context. The word “stop” alone inside a longer sentence is insufficient evidence. |
| close_politely | End abuse calmly, offer ops contact, no shipment write. |
| redirect | Steer off-topic requests back to delivery. |
| no_promise | Never promise refunds, discounts or free delivery. Offer re-attempt or return. |

Immediately suppress locally on opt-out without waiting for confirmation or TMS success. The pilot permits at most one transactional acknowledgment in the same interaction, then complete outbound suppression. This interprets gold examples and requires client/legal approval before production because the brief forbids further messages. Synchronize opt-out even if retries are required.

## Write safeguards

Scope all conversation data and TMS operations to the tenant. Confirm normal transactions against the current proposal. Invalidate confirmation on edits. Allow one confirmed pending action at a time and later sequential actions. Persist immutable payload and idempotency key before submission. Retry the same operation with the same key. Count TMS-confirmed recoveries separately from verified deliveries.

Keep raw names, phone numbers and addresses out of external LLMs and diagnostic logs, including free text and errors. Require dedicated privacy testing before external processing.

## M1 observations applied in M2

Address correction and prepaid conversion did not immediately schedule a delivery. PREPAID_PENDING does not confirm payment. Future workflows may offer a separate re-attempt only with new authorization. A TMS-confirmed operation does not prove delivery. Both pincode valid and serviceable must be true. A failed lookup is a technical failure.

Keep one versioned proposal per conversation. Reject stale confirmations and accept separately authorized sequential operations. For now suppress across the tenant for the same normalized phone where available, falling back to shipment scope. Cross-brand and cross-shipment policy remains unverified. Check suppression again before future dispatch.
