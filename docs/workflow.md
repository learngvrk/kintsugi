# Kintsugi workflow spec

This is the single source of truth for what Kintsugi does with each case, in what order, and who decides each step. Code enforces every must-do rule. The LLM reads messy text and, after the table has acted, gives one checked answer that can only add caution, plus one personal sentence. It never moves money. When no row acts and the case still needs something, a bounded agent can investigate and propose a plan that code checks ([agent-behind](design/agent-behind.md), [authority](design/authority.md)). The evals come from the decision table. Agreed with Ranjith on 18 Dec 2026, extended 22 Dec 2026 ([full spec with discussion](https://claude.ai/artifact/32AzzmqyUCBPBRFLPXufar)).

## Stages

| # | Stage | Who decides | Code |
|---|---|---|---|
| 1 | Intake and input check: redact PII, note a possible injection (nothing blocked). **D0:** a survey of 4 or 5 with no comment gets the thank-you, no LLM | Code | `guardrails.check_input`, `agent.run` |
| 2 | Context: customer, account, order facts (promised and delivered dates, days late, shipping method, carrier status), credit ledger, episodes. Transcripts are read for the customer's frustration (customer turns only, peak with the exact quote, plus start and end) and for typed promises (credit, conditional replacement, team follow-up) | Code; transcripts: LLM (live) checked by code, word list and fixed patterns (mock) | `agent.build_context`, `tools.get_order_details`, `agent.read_history`, `transcripts.read`, `promises.py`, `memory.recent_episodes` |
| 3 | Signals: sentiment, root causes and wants (fixed lists), churn risk, and the customer's own words for when they need it (`deadline_phrase`). Code turns the words into a date (`kintsugi/dates.py`; kept only if within 90 days); the LLM never computes a date. The order record overrides the cause label: not delivered = `delayed_shipment`, delivered = `late_delivery`. Everything is then put into one typed record of facts | LLM, mapped to the fixed lists and checked against the order in code | `signals.extract`, `workflow.normalize_causes`, `workflow.normalize_wants`, `workflow.reconcile_with_order`, `facts.build_facts` |
| 4 | Decide: decision table rows (D10/D10-ask: the agent behind the rules when `KINTSUGI_AGENT=on`), then the judge | Code decides and acts (the agent only proposes; code proves each action from records); then one LLM answer (priority, callback, human review, sentence) that code checks and applies caution-only | `rules/decision_table.yaml` walked by `rules.evaluate`, actions in `handlers.py`; `agent._live_judge`, `workflow.apply_judgment` |
| 5 | Act through tools: tier limits, goodwill cap, no stacking, never twice checked inside | Tools | `tools.py` |
| 6 | Route tickets, only when a team must act | Code | `tools.fulfilment_tickets` |
| 7 | Email the customer: one template, facts from the ledger, one LLM sentence | Code + LLM | `emails.build`, `templates/emails.yaml` |
| 8 | Lane, decision trace, episode | Code | `workflow.lane`, `memory` |

Root causes come from a fixed list: `late_delivery`, `delayed_shipment` (not arrived yet), `damaged_item`, `defective_item`, `broken_promise`, `none`, `other`. Anything else the LLM writes is mapped onto it, or becomes `other`. Wants come from a fixed list too: `refund`, `replacement`, `credit`, `status_update`, `acknowledgement`, `nothing`.

Thresholds are listed at the top of [`rules/decision_table.yaml`](../rules/decision_table.yaml) (tier limits, goodwill amounts and the cap are in [`rules/policy.yaml`](../rules/policy.yaml); the policy text the LLM reads is filled in from both files): goodwill after more than 3 days late (delivered orders only), carrier trace after more than 7 days past the promised date, photo for damage claims above $10, return label for non-fragile replacements above $10.

**Lane** is the queue a finished case lands in on the staff dashboard. *Needs human*: something waits on a person before the customer's issue can move (money above the tier limit, the goodwill cap, nothing matched, the judge asked for a human review). *Actions created*: a team has follow-up work (a case, an escalation, a callback). *Waiting on customer*: we asked the customer for something (a photo), nothing ships until it arrives, and no team has work yet (a photo request with an escalation is Actions created). *Auto-resolved*: nothing else to do. Routing tickets (Order to Cash, Quality) don't change the lane.

## Decision table

Several rows can match one case; all their must-do actions run, and the email reports all of them.

A message can be about several orders. Then the order rows (D3, D7, D8, D11, D12, D13; `scope: order` in the YAML) run once for each order, with the causes and requests of that order only ([issue list](design/issues.md)). The other rows run once for the message. The tier limit is for the total of the full message, for each kind of action. One photo with two or more damaged orders: staff approve.

The must-do half of this table is data: [`rules/decision_table.yaml`](../rules/decision_table.yaml). Each row there has conditions on the case's facts and one action handler; `kintsugi/rules.py` walks the rows in order and `kintsugi/handlers.py` holds one small function per action. Every decision trace records the table's version, and the console shows the table under Data. To change a rule, edit the YAML and run `pytest` (`tests/test_decision_table.py` has a test per row).

| ID | Situation | Must-do (code) | Judge (LLM, caution only) |
|---|---|---|---|
| D0 | Survey 4 or 5 with no comment | Thank-you email, no LLM call | not called |
| ~~D1~~ | Removed 22 Dec 2026: a possible injection is noted in the trace, not blocked. Card numbers are redacted. The LLM can't move money, and an unmatched demand goes to D10-ask | | |
| D2 | A promised credit was never applied (promise row, or found in a transcript) | Pay the promised amount now; record the promise as kept | none |
| D3 | Delivered more than 3 days after the promised date (order record) | Goodwill at the tier amount (Gold $25, Silver $15, Bronze $10). A promised credit counts toward it: top up, never stack | none |
| D4 | Goodwill cap reached for this profile (credit ledger) | No credit; review case; Needs human | non-monetary gesture |
| D5 | Another person on the same business account had goodwill in 30 days (episodic memory) | High-priority Logistics case to check deliveries to the account | none |
| D6 | A promise that can't be paid now, 2+ contacts on the same issue, or high churn risk | Escalate (a queue item, not an approval) and book a callback within 24 hours; supervisor if Gold with high churn risk | none |
| D6b | High frustration in an earlier contact on this order (peak of the customer's turns, with the quote) AND a promise from then that we broke (credit never applied, callback overdue, conditional replacement due) | Same as D6: escalate and callback within 24 hours, the quote in the reason; supervisor if Gold. High frustration on its own books no callback: it only raises the priority of the cases the table opens | none |
| D7-reship | Not arrived, already late, and the customer needs it by a date within 10 days (`EXPRESS_RESHIP_WITHIN_DAYS`), nothing replaced yet | Express re-ship (above the tier limit: waits for approval). The LLM only reads the date; the rule decides | may raise priority |
| D7 | Not arrived (order record) | More than 7 days past the promised date: carrier trace case and tracking update within 24 hours. Otherwise: the email shares the latest carrier status | may raise priority |
| D8 | Damaged or defective item (damage with a photo, or at most $10) | Refund if asked, else replacement. A non-fragile item above $10 comes back with a prepaid return label. Above the tier limit: waits for approval | may ask for a human review |
| D13 | The billing records show a second charge on the order that no refund reversed | Refund that charge (not the order), once, up to the tier refund limit; above it, waits for approval | none |
| D10-ask | No row acted, but the customer asks for a refund, replacement or credit | Agent on: the agent investigates and proposes; code proves each action (billing, photo, a recorded failure) and runs what is proven within limits; the rest waits for staff. Agent off: route to a human agent (review case). The amount the customer names is never used | none |
| D9 | Positive or neutral, no issue, no request | Log it | none |
| D10 | Negative, but no row matches (root cause `other`) | Agent on: as D10-ask. Agent off: route to a human agent (review case). Counts toward the `other` rate | none |
| D11 | A transcript promise with a condition ("if it hasn't arrived in 3 days, we'll send a replacement by express") whose date has passed, order still not delivered | Send the express replacement; record the promise as kept. It is the compensation: no goodwill credit. Above the tier limit: waits for approval | none |
| D12 | Damage claim on an item above $10 with no photo attached | Nothing ships; the email asks for a photo (`need_photo`); lane Waiting on customer (Actions created if D6 also escalates). The reply with the photo is a new case that goes through D8 | none |

**Transcript frustration.** One score for a whole conversation hides the angry middle behind "Hi" at the start and "Thanks, bye" at the end, and the agent's turns are polite by design. So only the customer's turns are scored, one by one, and the highest level is kept with the customer's exact words. In live mode the LLM gives the levels and the quote; code drops the answer if a label is not in the list or the quote is not something the customer wrote, and a credit promise whose amount is not in the agent's quoted words. Agreed with Ranjith on 19 Dec 2026: frustration alone raises priority; frustration plus a broken promise books a callback (D6b). G12 tests it, G11 is the contrast (mild annoyance, promise broken: credit only).

**The request list** (decided 28 Dec 2026). The first read lists each customer request with the customer's own words. After the table and the agent, code gives each request one state. A case closes on its own only when each request has an answer; the open ones go to staff in one case, and the email names them ([requests.md](design/requests.md)).

**The judge** (decided 22 Dec 2026). After the table acts, the LLM answers one JSON form: `priority` (normal/high), `callback` (yes/no), `human_review` (yes/no), `reason`, `personal_line`. Code checks it (`workflow.check_judgment`) and applies it caution-only (`workflow.apply_judgment`): high priority raises the cases the table opened; a callback is booked only if none is; a human review opens a review case (lane Needs human), but only if something is left for a person: when each customer request has an answer, the review is dropped and logged (`caution_dropped`). A `review_topic` naming a listed risk (dispute, fraud, legal, safety) applies that risk's effect instead ([risks.md](design/risks.md)). A request that is not on the list (`missed_request`) goes on it as open, and staff get it; the case is not routed again. It can't lower a priority, cancel an action or touch money. If the answer is missing or fails the check, the table's actions and email stand and the case gets a human review, with the reason in the trace. **Every flag needs evidence** (`workflow.ground_judgment`): the answer quotes the customer's own words, and code looks for that quote in the message and the transcripts it was shown. No quote, or a quote that isn't there, and all flags are dropped (the sentence is kept). Evals report how often the judge flags a case and how often its flags are dropped (`judge_flagged_rate`, `judge_dropped_rate`).

The share of cases with root cause `other` is reported by `evals.py` as `other_rate`. If it grows, tune the signals prompt, the root-cause list or this table.

## Customer communication

See [communication.md](communication.md). One email per case from `templates/emails.yaml`; at most one follow-up, only when an outcome changes.

## Tickets

A **ticket** is work a person on an internal team must do, with an owner and a concrete ask. An **action** is what Kintsugi does for the customer (credit, refund, replacement, callback), recorded in the actions ledger; not every action becomes a ticket. A **fulfilment request** is how an executed action reaches the system that carries it out (billing posts a credit, the warehouse ships a replacement): no person decides, so it is not a ticket (`cases.source = 'fulfilment'`, shown apart in the app; in production an API call or a queue event). The root cause is always kept on the case as data.

| Trigger | Team | Ask |
|---|---|---|
| An agent promised a follow-up to a team in a transcript ("I'll pass this to our logistics team") | That team | Do what was promised, quoting the line, channel and date |
| A promised credit was never applied | Customer Care | Coaching item for the agent's team lead (human agent training) |
| Delivered late (order record), caused by the carrier, with a credit paid | Logistics | File a carrier claim for the amount credited |
| Second late order on the same account in 30 days (D5) | Logistics | Check deliveries to the account |
| Damaged or defective item, once a refund or replacement is made | Quality | Check the batch and packaging |
| Escalation | Customer Care | Call the customer within 24 hours, with the reason |

## Evals

`golden/cases.yaml` gives each case its expected lane, actions, credit amounts and email template (`expect_email`). `evals.py` checks them, plus `email_facts`: every amount in the email is in the actions ledger (a single action or the credit total), and a booked callback is named in the email.
