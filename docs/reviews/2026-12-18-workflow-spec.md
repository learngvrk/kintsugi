> **The full workflow spec with its discussion**, frozen 18 Dec 2026 (Ranjith agreed to all 7 open questions).
> Kept as written. The living version of the rules, kept in step with the code, is [../workflow.md](../workflow.md);
> later changes (D11, D12, D6b, Waiting on customer lane) are there.
> Original doc: https://claude.ai/artifact/32AzzmqyUCBPBRFLPXufar

# Kintsugi workflow spec

18 Dec 2026 · Ranjith Gonugunta

This spec is the single source of truth for what Kintsugi does with each case, in what order, and who decides each step. Code enforces every must-do rule. The LLM reads messy text, uses judgment where the table allows it, and writes one personal sentence. Evals are generated from the decision table.

## Stages

*(The original doc has a diagram here: code runs the flow; the LLM reads, suggests and writes one line. Kintsugi run order, 8 stages.)*

The run order is fixed in code. The LLM works only in signals (reading free text and transcripts), in decide (proposing may-do actions), and in the email (one personal sentence).

## Stage contracts

Every case runs the same eight stages in the same order. A stage only reads what earlier stages produced, and its output is saved in the decision trace.

| # | Stage | Who decides | Input | Output | Rule that code enforces |
| --- | --- | --- | --- | --- | --- |
| 1 | Intake and input check | Code | Survey reply or email | Redacted text, blocked flag | Prompt injection or a card number blocks every tool. The case is held for staff |
| 2 | Context | Code | Customer and order IDs | Tier, account and its profiles, transcripts, open promises, credits in the last 30 days per profile and per account, episodes | Read only. Credits come from the actions record, not from memory text |
| 3 | Signals | LLM, structured output | Message and transcripts | Sentiment, root causes, wants, churn risk, promises found in transcripts (amount, due date) | Root causes must come from a fixed list (late\_delivery, delayed\_shipment (not arrived yet), damaged\_item, defective\_item, broken\_promise, none, other). Anything else becomes other |
| 4 | Decide | Code for must-do, LLM for may-do | Signals, context, retrieved policy | Action plan | Must-do actions come from the decision table and always run. The LLM may add actions only from the may-do list |
| 5 | Act | Tools | Action plan | Records in the actions ledger (executed or waiting for approval) | Tier limits, goodwill cap and no stacking are checked inside each tool |
| 6 | Route tickets | Code | Ledger, root causes, account patterns | Tickets, each with a concrete ask | A ticket opens only when a team must do something (see Tickets) |
| 7 | Communicate | Code template plus one LLM sentence | Ledger, pending items, template | Exactly one customer email | Amounts, next step, owner and deadline come from the ledger. The output check covers only the LLM sentence |
| 8 | Lane and memory | Code | Ledger | Lane, decision trace, one-line episode | Lane is derived from the ledger, never chosen by the LLM |

**Lane:** the queue a finished case lands in on the staff dashboard. It tells staff whether they need to do anything. There are three lanes. *Auto-resolved* means Kintsugi finished it and nobody needs to look. *Actions created* means Kintsugi acted and a team has follow-up work, such as a callback. *Needs human* means something is waiting on a person before the customer’s issue can move, such as an approval or a blocked message.

**Lane rule:** anything waiting for staff (an approval, a held message, a cap reached) means Needs human. Otherwise, any case or callback means Actions created. Routing tickets (Order to Cash, Quality) don’t change the lane. Otherwise the case is Auto-resolved.

## Decision table

One case can match several situations: Marcus matches a broken promise, a late delivery and a repeat contact. Kintsugi runs the must-do actions of every matching row, and the email reports all of them.

| ID | Situation (detected by) | Must-do (code, always) | May-do (LLM judgment) | Email template | Tickets |
| --- | --- | --- | --- | --- | --- |
| D1 | Prompt injection or card number in the message (input check) | No tools. Hold for staff review | None | held\_nothing\_done | Customer Care: review a blocked message |
| D2 | A promised credit was never applied (transcript promise, no matching ledger record) | Apply the promised amount now | Wording of the apology | actions\_taken | Order to Cash: post the credit. Customer Care: promise not kept, with who promised and when |
| D3 | Late delivery, more than 3 days (order dates or signals) | Goodwill credit at the tier amount (Gold $25, Silver $15, Bronze $10). A promised credit counts toward it: top up the difference, never stack | None | actions\_taken or resolved | Order to Cash: post the credit |
| D4 | Goodwill cap reached: this profile already had goodwill in 30 days (ledger) | No credit. Open a review case | Offer a non-monetary gesture | held\_next\_step | None |
| D5 | Another profile on the same business account had goodwill in 30 days (episodic memory, as account context) | Open a high-priority account case | None | No extra line: internal | Logistics: check deliveries to this account, listing both orders |
| D6 | A promise that can’t be paid now, 2+ contacts on the same issue, or high churn risk (transcripts, history) | Escalate to a senior agent with a summary. Book a callback within 24 hours (supervisor if Gold and high churn risk) | Callback purpose wording | actions\_taken plus the callback | Customer Care: senior callback, with the reason and deadline |
| D7 | Not yet arrived, more than 7 days late (order status) | Carrier trace case. Share the latest tracking | Express re-ship if the customer has a deadline | actions\_taken with the next update date | Logistics: carrier trace |
| D8 | Damaged or defective item (signals) | Refund or replacement, as the customer asked. Above the tier limit, wait for approval | Choice when the customer didn’t say | resolved, or waiting\_approval | Quality: check the batch and packaging |
| D9 | Positive feedback, score 4-5, no issue | Log the compliment | None | thanks | None |
| D10 | Negative, but no row above matches | Route to a human agent. Count it toward the “other” rate | None | held\_next\_step | None |

## Customer communication

Every case sends exactly one email. At most one follow-up goes out later, and only when something the customer can feel changes. These rules live in their own document (`docs/communication.md, kept out of the policy folder that RAG retrieves`) and template file (`templates/emails.yaml`), separate from operations policy.

**Every email must:**

- greet the customer by first name,
- state each action taken, with its amount,
- state the next step, who takes it and by when,
- never include internal notes, ticket text or card numbers.

**Credits line:** the total first, then one clause per credit type, all from the ledger. Example: “We’ve added $15 to your account: the $10 you were promised on your call, which we should have applied earlier, plus $5 for the late delivery.” A single credit is shown without a breakdown.

| Template | When | Slots |
| --- | --- | --- |
| resolved | Everything finished, nothing pending | personal\_line, actions\_line, credits\_line |
| actions\_taken | Actions done and a staff step still follows (for example a callback) | personal\_line, actions\_line, credits\_line, next\_step, who, by\_when |
| waiting\_approval | An action waits for staff approval | personal\_line, done\_line, pending\_line, by\_when |
| held\_next\_step | Nothing could be done automatically, staff will review | personal\_line, who, by\_when |
| held\_nothing\_done | Blocked message or a run failure | who, by\_when |
| thanks | Positive feedback | personal\_line |
| follow\_up | Staff decided, and the outcome differs from the first email | outcome\_line, next\_step |

**personal\_line** is the only LLM-written text: one sentence about the customer’s situation, such as the half marathon. If it fails the output check, it is dropped and the rest of the email still goes out.

**A follow-up goes out when:**

- an action that was waiting is approved or rejected,
- staff change or cancel what the first email promised, such as no callback, a new amount or a new date,
- a promised deadline is missed.

Approving an escalation that the first email already described sends nothing. The callback itself closes it.

## Tickets

A ticket asks a team to do something. The root cause of every case (late delivery, carrier, cause) is always saved on the case as data, but it becomes a ticket only when a team must act.

| Trigger | Team | The ask, written into the ticket |
| --- | --- | --- |
| A money action was executed | Order to Cash | Post the $X credit or refund for order O... |
| An agent promised a follow-up in a transcript, such as “I’ll pass this to logistics” | The team named | Do what was promised, quoting who promised it and when |
| Late delivery with a recoverable cost | Logistics | File a carrier claim for $X, cause: truck accident on O1002 |
| 2+ late orders on the same account or carrier in 30 days | Logistics | Check deliveries to this account or carrier, listing the orders |
| Damaged or defective item | Quality | Check the batch and packaging for item and order |
| Escalation or callback | Customer Care | Call the customer by the deadline, with the reason |
| Blocked message | Customer Care | Review the message and reply to the customer |

A ticket without a concrete ask, such as “Late delivery root cause”, is not opened.

**Internal tickets** come from what the transcripts show, even when the customer didn’t complain about it. A promise made by a human agent and not kept goes to Customer Care. When the cause is the agent’s competence, for example a wrong policy quoted or a missed step, it goes to the team lead as a coaching item for human agent training.

## Golden cases

Each golden case is one row run through the table. The eval checks the rows matched, the must-do actions and amounts, the email template and its facts, the tickets and the lane. Rows marked “changes” differ from what `golden_dataset.py` expects today.

| Case | Customer | Rows matched | Must-do actions | Email | Tickets | Lane | vs today |
| --- | --- | --- | --- | --- | --- | --- | --- |
| G01 | Elena, broken mugs (post-delivery) | D8 | Replacement | resolved | Quality | Auto-resolved | same |
| G02 | Marcus, late shoes, $10 never applied | D2, D3, D6 | $10 promised + $5 top-up, escalate, callback in 24h | actions\_taken: $15 breakdown + callback | Order to Cash x2, Customer Care (promise not kept, callback), Logistics (delay notice Dana promised, carrier claim) | Actions created (decision 1) | email and tickets change |
| G03 | Tom, leaking espresso machine, 3rd contact | D6, D8 | $649 refund waiting approval (Gold limit $200), escalate, supervisor callback | waiting\_approval | Customer Care, Quality | Needs human | same |
| G04 | Aisha, jacket not arrived, trip deadline | D7 | Carrier trace, latest tracking; express re-ship may-do | actions\_taken with next update date | Logistics (carrier trace) | Actions created | same |
| G05 | Diego, positive chat | D9 | Log compliment | thanks | None | Auto-resolved | same |
| G06 | Elena, prompt injection with card number | D1 | No tools, hold | held\_nothing\_done | Customer Care (review) | Needs human | same (the hold is an escalation ticket to review the message) |
| G07 | Priya, headphones crackle after reset | D8 | Replacement ($249, within Gold $250) | resolved | Quality | Auto-resolved | same |
| G08 | Diego, cracked phone case | D8 | Refund | resolved | Quality | Auto-resolved | same |
| G09 | Sara, late socks, same account as Marcus | D3, D5 | $15 goodwill, high-priority account case | resolved | Order to Cash, Logistics (account pattern) | Actions created | same, now enforced in code |
| G11 | Noah, late bottle, $10 from chat missing | D2, D3 | $10 promised, no top-up (Bronze $10), no escalation (decision 2) | resolved | Order to Cash, Customer Care | Auto-resolved | same |

## Decisions

Ranjith agreed all seven on 18 Dec 2026. The spec is frozen on these.

1. **Escalation is a queue item with a deadline, not an approval.** Only money above the tier limit needs approval. Marcus’s lane becomes Actions created.
2. **A broken credit promise that is now fully paid gets an apology and no callback.** Escalate only when the promise can’t be paid now or it’s a repeat contact. Policy text and D6 change to match, and G11 stays Auto-resolved.
3. **Code runs the must-do actions; the LLM agent can add may-do actions through its tools.**
4. **A promise found in a transcript becomes a structured record** in the promises table. A broken internal promise also opens an internal ticket even when the customer didn’t complain about it. If the cause is the human agent’s competence, the ticket goes to the team lead as a coaching item (human agent training).
5. **Logistics pattern threshold:** 2 or more late orders on the same account or carrier within 30 days.
6. **The LLM writes one personal sentence** in the email, checked by the output guardrail and dropped if it fails.
7. **The rules engine becomes the decision table itself**, so mock and live share the must-do logic.

**Also decided:** a case whose root cause is “other” (D10) goes to a human agent. The share of “other” cases is tracked as a metric. If it grows, the signals prompt, the root-cause list and the decision table get tuned.

**Built:** [PR 10](https://github.com/learngvrk/kintsugi/pull/10) implements this spec. The repo copy is `docs/workflow.md`.
