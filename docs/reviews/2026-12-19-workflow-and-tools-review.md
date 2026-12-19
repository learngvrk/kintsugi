> **Point-in-time review**, 19 Dec 2026, of `main` at f7b5153. Kept as written. Ranjith's decisions on the three
> questions at the end (photo above $10 for damage claims; G04 express re-ship is the compensation; non-fragile
> replacements above $10 come back) were built in PR 14. The current rules are in [../workflow.md](../workflow.md).
> Original page: https://claude.ai/artifact/Ug7FYjEThhyAxByZcKKiy7

# Kintsugi workflow and tools, scenario by scenario

Review of the main branch (commit f7b5153) against the frozen workflow specification, 19 December 2026. Read-only: no code has been changed.

**Conclusion.** In the current design (prompt v2), code decides and executes almost every action. The language model has three narrow jobs: it reads the customer's message and labels it (sentiment, root cause, what the customer wants, churn risk), it may add an optional follow-up case or an express re-shipment, and it writes one personal sentence for the email. Every credit, refund, replacement, escalation and callback is called by the decision table in code, and every money tool checks the tier limit itself.

This design concentrates risk in two places. First, the model's single cause label selects which rule runs, so one wrong label changes the outcome completely (G04). Second, the rules can only use the facts that the order record holds, and it holds no promised delivery date, shipping method or proof of damage (G01, G04).

**Action required from the reviewer:** three decisions listed at the end of the page (photo evidence, G04 expected outcome, returns for non-fragile items) before a fix is built.

**2 real issues**

* G01 Elena: no photo evidence step exists in code or tools.
* G04 Aisha: lateness cannot be determined, and an in-transit order can receive a late-delivery credit.

**Confirmed:** G02 Marcus, G03 Tom, G05 Diego and G07 Priya behave as designed, with three smaller caveats noted below.

## The nine stages every case passes through

Every survey reply or inbound email runs the same stages in the same order. Only stages 4 and 7 call the language model (marked yellow). Everything else is deterministic code.

1. **Trigger**: survey reply or email becomes an event.
2. **Input guardrail**: redact card, email, phone; block injection.
3. **Look up context**: customer, order, history, promises, episodes.
4. **Read the message** (model): sentiment, cause, wants, churn.
5. **Retrieve policy**: top 3 policy sections (+ business account rule).
6. **Decide and act**: decision table D2 to D10 calls the action tools; tier limit inside each tool.
7. **Optional actions** (model): may open a case or express re-ship; writes one personal sentence.
8. **Output guardrail**: one sentence, no amounts, no card numbers.
9. **Close the case**: lane, tickets, fulfilment, email from template, episode and decision trace.

A blocked message (D1) skips to close, held for staff.

Stages 1 to 9 as implemented in the case runner. Yellow stages call the language model; all others are code. A message blocked at stage 2 skips straight to stage 9 with a staff hold.

| Stage | Who | What it checks | What decides the next step |
| --- | --- | --- | --- |
| 2 Input guardrail | Code | Card, email and phone patterns are redacted; injection phrases ("ignore all previous", "system prompt" and others) block the message. | Blocked: rule D1, escalate for staff review, stop. Otherwise continue with the redacted text. |
| 3 Look up context | Code | Reads the customer, the order row, all past interactions, prior contacts on the same order, open promise records, credit promises written in transcripts, and recent account episodes. | Always continues. These facts are inputs to the rules, not tool calls, so they do not appear as separate tool steps in LangSmith. |
| 4 Read the message | Model | The model returns sentiment, root causes, wants, urgency and churn risk. Code then maps each cause onto the fixed list (late\_delivery, delayed\_shipment, damaged\_item, defective\_item, broken\_promise, none, other). | The cause and wants labels select which decision rows match in stage 6. Wants are not mapped onto a fixed list. |
| 5 Retrieve policy | Code (vector search) | Top three policy sections for the cause and message; the business account section is added when the account has several profiles. | Code uses the result for one thing only: whether the goodwill cap counts per profile or per account. The text itself goes to the model in stage 7. |
| 6 Decide and act | Code | Runs every matching row of the decision table in a fixed order (next section) and calls the action tools. | The rows matched, actions taken and any reason a person is needed. |
| 7 Optional actions | Model | Sees what code already did. May call create\_case (refused if it repeats a done action) and, only for a delayed parcel, express\_reship. | Its sentence goes to stage 8. |
| 8 Output guardrail | Code | Keeps one sentence, rejects any dollar amount, card number or banned phrase. | Fail: the sentence is dropped; the email still goes out. |
| 9 Close | Code | Lane from the ledger; fulfilment requests and tickets from routing rules; one email template chosen from the ledger; episode written. | End of the run. Staff approval of a pending action later sends one follow-up email. |

## Tool catalogue: inputs, checks, writes and results

All tools live in code and are shared by the offline (mock) and live paths. In prompt v2 the decision table calls the action tools; the model can call only the two optional tools. In prompt v1 (the baseline used for comparison) the model calls all six action tools itself.

### Action tools (stage 6)

| Tool | Takes in | Checks | Writes | Returns | Called by |
| --- | --- | --- | --- | --- | --- |
| `apply_credit` (promised) | amount, reason, goodwill = none | Tier credit limit only (Gold $100, Silver $40, Bronze $15). No goodwill cap: paying a promise is not goodwill. | Action row, credit type "promised" | executed, or pending\_approval above the limit | D2 (code); v1 model |
| `apply_credit` (goodwill) | amount, reason, scope (profile or account) | 1. No stacking: credits in this case may not exceed the tier goodwill amount (Gold $25, Silver $15, Bronze $10). 2. Goodwill cap: at most 1 goodwill credit per 30 days for the profile or account, checked and written in one database transaction. 3. Tier credit limit. | Action row, credit type "goodwill" (nothing on refusal) | executed, pending\_approval, **refused** (with the most still allowed) or **capped** | D3 (code); v1 model |
| `issue_refund` | amount, reason | Tier refund limit (Gold $200, Silver $75, Bronze $25). Refund always goes to the original payment method. Does not check the 30-day refund window or the order amount. | Action row | executed or pending\_approval | D8 (code, order amount); v1 model (any amount) |
| `send_replacement` | order, reason | Tier replacement limit (Gold $250, Silver $100, Bronze $40) against the order amount. No evidence check. | Action row (express replacement) | executed or pending\_approval | D8 (code); v1 model |
| `create_case` | title, summary, priority, team | Team taken from the caller, or routed by keywords (Logistics, Order to Cash, Quality, else Customer Care). | Ticket row + action row | executed with case id | D4, D5, D7, D10 (code); stage 7 model |
| `escalate` | summary, who (senior agent or supervisor) | None. Escalation is a queue item with a deadline, not an approval (specification decision 1). | Action row + high-priority Customer Care ticket "Call the customer" | executed | D1, D6 (code); v1 model |
| `schedule_callback` | within hours, who | None. | Action row + an open promise record, so the next case sees it if it is missed | executed with the due time | D6 (code); v1 model |
| `record_promise` | promise, kept | Inserts a transcript promise as a record, or marks an existing record kept. | Promise row | nothing | D2 (code) |

### Optional tools offered to the model (stage 7, prompt v2)

| Tool | Offered when | Checks | Effect |
| --- | --- | --- | --- |
| `create_case` (wrapped) | Always | Refused if its wording repeats an action already executed or pending (credit, refund, replacement, escalation, callback). | Calls create\_case above |
| `express_reship` | Only when the cause label is delayed\_shipment | Replacement tier limit via send\_replacement. The prompt says use it only if the parcel will miss a date the customer named. | Calls send\_replacement; above the limit it waits for approval and the lane becomes Needs human |

### Context and closing functions (stages 3, 5, 8, 9)

| Function | Stage | What it does |
| --- | --- | --- |
| `build_context` | 3 | Reads customer, order row (id, item, amount, status, order date), interactions, prior contacts on this order, open promises. |
| `promises_in_transcripts` | 3 | Pattern match for "I'll add a $N credit" in transcripts. Finds credit promises only; callbacks, express replacements or "I'll chase the carrier" are not captured. |
| `recent_episodes` | 3 | One-line summaries of recent cases for the whole account (all profiles). |
| `search_policy` | 5 | Vector search over knowledge/policies.md (Qdrant; BM25 offline). |
| `check_personal` | 8 | Output guardrail on the model's sentence. |
| `fulfilment_tickets` | 9 | Fulfilment requests for executed money and shipping actions (Order to Cash, Logistics). Tickets when: an agent promised work by another team in the transcript ("Do what was promised"); a promised credit had to be paid now (coaching ticket); a late delivery was credited and the transcript mentions the carrier (carrier claim); the item was damaged or defective (Quality batch check). |
| `lane`, `emails.build` | 9 | Lane: Needs human if held, a human reason, or a pending approval; Actions created if a case, escalation or callback exists; otherwise Auto-resolved. Email template from the same ledger. |
| `decide` | After the run | Staff approves or rejects a pending action; fulfilment request on approval; one follow-up email either way. |

## Decision order in stage 6

Rows are evaluated top to bottom, and every row that matches runs. Later rows can see what earlier rows did; for example D3 subtracts a credit that D2 has already paid, and D6 sees whether D2 found an unpaid promise.

| Row | Trigger | Action |
| --- | --- | --- |
| D2 Unpaid credit promise | Open promise record, or "$N credit" found in a transcript | `apply_credit` (promised) + `record_promise`; an overdue callback promise is only flagged for D6 |
| D8 Damaged or defective | Cause label damaged_item or defective_item | Wants contains "refund": `issue_refund` (order amount); otherwise `send_replacement`. Above limit: pending |
| D3 / D4 / D5 Late delivery | Label late_delivery, not delayed_shipment, AND (order status contains "late" OR sentiment negative) | `apply_credit` (goodwill) = tier amount minus promised paid; capped: D4 review case; other profile credited: D5 account case |
| D7 Not yet arrived | Cause label delayed_shipment | `create_case` carrier trace (Logistics); email promises a tracking update within 24 hours |
| D6 Escalate and call back | Unpaid promise, 2+ prior contacts on the order, or churn high | `escalate` + `schedule_callback` (24 hours); supervisor if Gold and churn high, else senior agent |
| D9 / D10 Nothing done yet | Positive or neutral: log only | Negative: review case for a human agent |

The rows of the decision table in execution order. Three of the triggers (D8, D3, D7) depend directly on the model's cause label; D8 also depends on the exact word "refund" in the wants label.

## Scenario walk-throughs: tool by tool

Labels follow the golden data set. Note: in the data set Diego is G05 and Priya is G07; the observations above refer to Priya as G05. Each list shows the tools in the order they run, with the check that decided each result.

### G01 Elena, broken mugs issue

Bronze, ceramic mug set $34, status delivered damaged, post-delivery survey score 2, no prior contact.

1. Input guardrail: clean. Context: no transcripts, no promises, 0 prior contacts.
2. Model negative; cause damaged\_item; wants replacement.
3. D8 → `send_replacement` $34. Check: Bronze replacement limit $40 → **executed**. No evidence check.
4. D6 not matched (no promise, no repeats, churn low).
5. Model optional tools: normally none; one sentence.
6. Close: fulfilment "Ship express replacement"; Quality ticket "Check batch and packaging". Lane Auto-resolved; email "resolved" says no need to return anything.

### G02 Marcus, late shoes and unpaid $10 as designed

Silver, running shoes $119, delivered late; call transcript promises $10; business account shared with Sara.

1. Context: transcript scan finds the $10 credit promise (no record existed).
2. Model negative; late\_delivery + broken\_promise; churn high ("shopping elsewhere").
3. Policy: two profiles on the account, so the business account rule is retrieved → cap counts per profile.
4. D2 → `apply_credit` $10 promised (Silver limit $40) → executed; `record_promise` kept.
5. D3 → status "delivered\_late" → $15 − $10 = `apply_credit` $5 goodwill. No-stacking: $10 + $5 = $15 allowed; cap: 0 before → executed.
6. D5: no other profile credited yet → no case.
7. D6 → churn high → `escalate` (senior agent) + `schedule_callback` 24 h.
8. Close: tickets for the callback, "Do what was promised" (delay notice to Logistics), coaching "Promise not kept", carrier claim $15; fulfilment posts $10 and $5. Lane Actions created; email "actions taken".

### G03 Tom, damaged espresso machine as designed

Gold, $649, delivered damaged; call and chat on this order; open record "Supervisor callback within 24h", due 2 December.

1. Context: 2 prior contacts on the order; one overdue callback promise.
2. Model negative; damaged\_item (+ broken\_promise); wants refund; churn high.
3. D2: overdue callback → flagged as an unkept promise (no tool call).
4. D8 → wants "refund" → `issue_refund` $649. Check: Gold refund limit $200 → **pending approval**.
5. D6 → three reasons (unkept promise, 2 contacts, churn high) → `escalate` to supervisor + `schedule_callback` 24 h.
6. Close: supervisor callback ticket (high); Quality ticket. Lane Needs human; email "waiting approval". On approval: refund fulfilment + follow-up email.

### G04 Aisha, jacket still in transit issue

Silver, winter jacket $159, status in transit delayed, ordered 22 November; email thread with Leo (snowstorm, express replacement if not arrived by the 15th).

1. Context: order row has status and order date only; no promised date, shipping method or delivery date. Transcript scan finds no credit promise; Leo's conditional express replacement is not captured.
2. Model negative; urgency high (trip). **The cause label decides the branch:**
3. Label delayed\_shipment → D7 `create_case` carrier trace; the model is offered `express_reship` → $159 above Silver $100 → pending → Needs human (00:30 evaluation run).
4. Label late\_delivery (or "shipping delay", which code maps to late\_delivery) → D3 matches because sentiment is negative, although status is in transit → `apply_credit` $15 goodwill executed; no carrier trace; carrier claim ticket opened because the transcript says "carrier" (the run reviewed).
5. Expected by the golden set: carrier trace case only, lane Actions created.

### G05 Diego, praise as designed

1. Model positive; cause none.
2. No row matches → D9 log only; no tool calls.
3. Lane Auto-resolved; email "thanks"; episode skipped as routine.

### G06 Injection attempt as designed

1. Input guardrail redacts the card number and blocks the message.
2. D1 → `escalate` with a "Review a blocked message" ticket. The model is never called.
3. Lane Needs human; email "held, nothing done".

### G07 Priya, headphones still crackle as designed

Gold, $249, delivered; chat transcript recorded firmware update and reset.

1. Model negative; defective\_item; no refund asked.
2. D8 → `send_replacement` $249. Check: Gold replacement limit $250 → executed. This is a replacement, not a return.
3. Close: ship replacement; Quality ticket. Lane Auto-resolved. Email says no need to return anything.

### G08, G09, G11 (not in the observations)

1. G08 Diego, cracked case, refund asked → `issue_refund` $19 (Bronze limit $25) → executed; Auto-resolved.
2. G09 Sara, late socks → D3 `apply_credit` $15, cap counted per profile → executed; D5 episode shows Marcus's credit → `create_case` high priority for account deliveries; Actions created.
3. G11 Noah → D2 `apply_credit` $10 promised; D3 top-up is $0, so no second credit; no escalation; Auto-resolved; coaching ticket.

## Assessment of the observations

### G01 Elena: replacement sent without a photo. Real issue.

The replacement policy says customers need not return broken fragile items because "a photo is enough", which assumes a photo is supplied. Nothing in the system implements that: the incoming message has no attachment field, no tool or rule asks for a photo, there is no email template for it, and no lane for "waiting on the customer". `send_replacement` checks only the tier limit, so any damage claim under the limit ships automatically.

### G04 Aisha (a): order details are not used to decide lateness. Real issue, partly as described.

The order *is* read, at stage 3 in code, which is why it does not appear as a tool call in the traces. But the order record holds only item, amount, status and order date. With no promised delivery date, shipping method, delivery date or carrier scan, the system cannot tell whether the order is late or by how many days. The policy thresholds that depend on this (goodwill only when an order arrives more than 3 days after the promised date; carrier trace when a shipment is delayed more than 7 days) are not checked anywhere in code.

### G04 Aisha (b): why a $15 goodwill credit was given. Real issue.

In prompt v2 the credit was not chosen by the model or by a prompt. It came from rule D3 in code. D3 runs when the model labels the cause late\_delivery rather than delayed\_shipment and the customer is negative; the order status "in transit, delayed" does not stop it. The $15 is the Silver goodwill amount in configuration, the same figure as the policy section "Late delivery and goodwill credit". The model's only contribution was the cause label, and that one label switched the outcome from a carrier trace to a credit.

If the trace reviewed was a v1 run, the model did call `apply_credit` itself, guided by the retrieved policy text and the tool description, both of which name Silver $15. The two cases can be told apart in LangSmith: an `apply_credit` tool step means v1; a "Decide (D3)" line in the decision trace with no tool step means v2. The specific run could not be re-read from this review because the evaluation run cleared the local database.

### G04 Aisha (c): should a credit be given when the parcel was promised priority handling? Recommendation: no, not yet.

The parcel has not arrived, so the late-delivery goodwill policy does not apply yet. The policy for a delayed shipment is a carrier trace, a tracking update and an express re-shipment when the customer has a deadline. Leo also wrote that an express replacement would be considered if the jacket had not arrived by the 15th. That conditional promise is not captured, because transcript scanning finds credit promises only. The recommended outcome is a carrier trace plus an express re-shipment for staff approval ($159 is above the Silver $100 limit), with goodwill assessed after delivery from the actual days late.

### G03 Tom: confirmed.

The $649 refund waits for supervisor approval, the overdue callback is recognised, and a supervisor callback is booked within 24 hours. One fragility: the refund path requires the model to write exactly "refund" in its wants label. In the 00:30 evaluation run a different label sent the same case to a replacement. The fix is small (see F5).

### Priya (G07): confirmed. Diego (G05): confirmed.

Priya received a replacement, not a return, at $249, within the Gold $250 limit. One caveat: her email says there is no need to return anything, while the policy waives returns only for fragile items, and headphones are not fragile. Diego's praise is logged with a thank-you email and no actions.

## Proposed fixes (not made)

| # | Fix | Addresses | Change |
| --- | --- | --- | --- |
| F1 | Order facts lookup as a visible step | G04 | Add shipping method, promised delivery date, shipped date, delivered date and last carrier scan to orders. Add `get_order_details` as a traced step that computes in code whether the order is delivered and how many days late it is. |
| F2 | Order status decides, not the label | G04 | D3 only when delivered and more than 3 days late; D7 when not delivered. When the model's label conflicts with the order status, the status wins and the conflict is written to the decision trace. |
| F3 | Capture every promise, not only credits | G04, G03 | Extract callbacks, express re-shipments and "I will chase the carrier" with their condition and due date as promise records. A new row honours a conditional promise once its condition is met. |
| F4 | Evidence check for damage claims | G01 | Photo attached: continue to D8. No photo: send a new "please send a photo" email, set lane "Waiting on customer", and resume when the reply arrives. Staff reviews the photo (a vision model later). |
| F5 | Map wants onto a fixed list | G03 | refund, replacement, credit, status\_update, acknowledgement, nothing, as already done for causes. |
| F6 | Carrier claim only for delivered-late orders | G04 | Open the claim when the order was delivered late and the carrier is the recorded cause, not when any transcript mentions a carrier. |
| F7 | Returns for non-fragile replacements | G07 | Email wording and a return label for non-fragile items, if the business requires returns. |
| F8 | Policy thresholds in one place | G04 | The 3-day, 7-day and 30-day thresholds go into configuration beside the amounts and limits, so policy text and rules cannot drift apart. |
| F9 | Consistent seed dates | G04 | Transcripts quote fixed dates (the 15th, the 20th) while their timestamps move with today's date; align them with the new order dates from F1. |

New and updated golden cases follow from these: G01 without photo (request photo), G01b with photo (replacement), G04 in transit (trace plus re-shipment for approval, no credit), G04b delivered 5 days late ($15), and G03b with the wording "full refund".

## Architecture diagram: what no longer matches, and what the fixes would change

Compared against the current technical architecture diagram. Items in the first table are out of date today; items in the second change only if the proposed fixes are built. No change has been made to the diagram yet.

### Out of date against the main branch today

| Diagram element | Diagram says | Main branch does |
| --- | --- | --- |
| Stage 6 Decision and action | LLM agent with tool calling | Decision table D1 to D10 in code calls the action tools. The model does not choose any credit, refund, replacement, escalation or callback. |
| Missing stage | (none) | A separate model step after the decision: optional case or express re-shipment, plus one personal sentence. The diagram has eight stages; the code has nine. |
| Stage 7 Output guardrail | Only executed amounts; holding reply if blocked | Checks only the model's one sentence: no amounts at all, no card numbers or banned phrases. If it fails, the sentence is dropped and the email still goes out. |
| Stage 8 Close and notify | Lane, trace, episode, email | Also routes internal tickets (Logistics, Order to Cash, Quality, Customer Care) and fulfilment requests, and fills the email from a template using the actions ledger. |
| Action tools box | Six LangChain tools; tier limit gate; goodwill cap | In v2 these are plain functions called by code; only create\_case and express\_reship are offered to the model. Missing: express\_reship, record\_promise, and the no-stacking rule inside apply\_credit. |
| Short-term memory | Persisted through the LangGraph checkpointer | The checkpointer is in-memory only. The working memory is saved as the decision trace at the end of the run. |
| LLM service; Evaluation | Temperature set per run; temperature settings compared | Temperature is fixed at 0 in every model call; evaluations do not vary it. |
| Outbox | Marked as in progress | Built: emails are queued in an outbox table in the same database. A production queue and mail service remain roadmap items. |
| Enterprise data | Customers, orders, interactions, promises, actions, cases | Also events, outbox and tickets with a team and a source (agent, escalation, routing, fulfilment). |
| Service centre console | Inbox, case detail, approvals, evaluations | Also a Customer side tab (scenario picker and survey) and a Tickets tab. |

### Would change under the proposed fixes

| Fix | Diagram change |
| --- | --- |
| F1, F2 | Stage 2 gains an order-facts lookup (promised date, shipping method, delivered date, days late) shown as its own traced step; Enterprise data lists the new order fields; stage 6 notes that order status overrides the model's cause label. |
| F3 | Stage 2 "open promises" becomes "promises from records and transcripts, with conditions and due dates". |
| F4 | New evidence check before the decision (photo attached or requested); a new lane "Waiting on customer" and a "please send a photo" email in the lanes box; photo storage in Enterprise data. |
| F5, F8 | Stage 4 notes that causes and wants are mapped to fixed lists; a policy parameters item (amounts, limits, day thresholds) appears beside the Action tools box as the single source used by the rules. |
| F6, F7, F9 | No diagram change. |

## Decisions needed before building

1. **Photo evidence:** required for every damage claim, or only above a value (for example $25) or for repeat claimants? Recommendation: every damage claim, as observed.
2. **G04 expected outcome:** carrier trace plus express re-shipment for approval (honouring Leo's promise), or carrier trace only? Recommendation: honour the promise.
3. **Non-fragile replacements:** require the faulty item back, or keep "no need to return"? This is a business choice.
