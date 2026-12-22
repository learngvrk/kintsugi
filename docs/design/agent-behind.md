# Design: rules in front, agent behind

*Draft for review, 22 Dec 2026. Nothing here is built yet. Decided: Ranjith chose this direction on 22 Dec (the
original spec's point 1). Open questions for him are in section 9.*

## 1. Why

Today Kintsugi is a workflow: the path is written in code and the LLM only reads text. That is right for the cases
we can describe in advance (a promised credit, a damaged item, a late parcel). It is wrong for the rest: when no
decision-table row acts, the case goes straight to staff with a one-line review case. Those are exactly the cases
where the path can't be known in advance, so they are where an agent earns its cost.

**The rule we keep:** an agent is used only where a fixed path can't be written. Known cases stay in the table.

## 2. What goes to the agent (the router)

The router is **logic, not a list of cases**. It is the decision table's own last rows (D10 and D10-ask in
`rules/decision_table.yaml`, handler `agent_or_human`). After every other row has had its chance, it asks one
question: *did the table fall short on a case that still needs something?*

1. **No row acted** (`plan.nothing_done`): nothing paid, replaced, opened or booked, no photo asked, no tracking shared.
2. **And the case still needs something:** the message is negative (D10), or the customer asks for money or a fix
   (D10-ask). A message that names no order, or the wrong one, lands here too, because every money row needs a
   matching order.

| Message | What happens |
|---|---|
| "The mugs arrived broken" | a row matches (damage) -> table, no agent |
| "Refund me, the colour is nothing like the photo" | no row covers "not as described" -> **agent** |
| "Great service, thanks!" | no row acted, but nothing is needed -> D9 thank-you, no agent |

When a new table row is added for a kind of case, those cases stop reaching the agent on their own: nobody keeps a
list of "agent cases". With the agent off (`KINTSUGI_AGENT=off`, the default), D10/D10-ask route to a human as before.

**Known limit (decided scope, 2026-12-22):** the router reads two LLM labels, sentiment and `wants`. A neutral
question that asks for help but not for money ("Can you check a charge on my card?") gets the D9 thank-you today,
with or without the agent. This is failure class 5 again (a label decides routing); it goes to the squad-data round.

## 3. The loop

```mermaid
flowchart LR
  classDef code fill:#FFFFFF,stroke:#1C1B22,color:#1C1B22
  classDef llm fill:#FFF4CC,stroke:#8A6A12,color:#1C1B22
  classDef tool fill:#E8EEF6,stroke:#4A6A8A,color:#1C1B22

  T["Decision table:<br/>no row acted"]:::code --> R{"Router"}:::code
  R -- known case --> CL["Close"]:::code
  R -- unknown --> A["Agent loop<br/>max 6 tool calls, 60 s"]:::llm
  A -.-> RT(["Read tools<br/>scoped to this customer"]):::tool
  A --> P["submit_plan<br/>diagnosis, evidence quotes,<br/>proposed actions"]:::llm
  P --> V["Validate in code<br/>allowed actions, evidence found,<br/>tool guards"]:::code
  V --> X(["Write tools<br/>same guards + approval queue"]):::tool
  V --> CL
  A -- budget spent / gives up --> H["Hand to staff<br/>with the agent's summary"]:::code --> CL
```

- **Framework:** LangChain `create_agent` on Groq, as in the course stack, with typed tools. One thread per case.
- **Budget:** at most 6 tool calls and 60 seconds per case, then it stops and hands over with what it found.
- **Stop condition:** the agent must end by calling `submit_plan`. A final text answer without a plan counts as
  giving up, which removes the "report instead of acting" failure we saw in December.
- **Mock mode:** a scripted stand-in that calls the read tools and submits a fixed plan per case, so tests and CI
  stay offline.

## 4. Tools the agent gets

**Read (it chooses these freely).** Each is bound to the case's customer and account when the run starts: the agent
can't pass another customer's id.

| Tool | Returns |
|---|---|
| `list_orders` | The customer's orders: item, price, dates, status |
| `order_details(order_id)` | Facts for one of those orders (delivered, days late, carrier status) |
| `past_contacts(order_id?)` | Summaries of earlier calls, chats and emails, transcripts redacted |
| `search_policy(query)` | Top policy sections for the agent's own query (the RAG we already have) |
| `account_history` | Episodes for the account (what earlier cases did) |

**Write (only through the plan).** The agent never calls a write tool directly. Its plan lists actions from a fixed
menu: credit, refund, replacement, case, callback, or hand to staff. Each action carries an evidence quote and a
reason. Code checks each action, then calls the same tools as the table: tier limits, the goodwill cap, no
stacking, order ownership and the approval queue all still apply.

## 5. What it may do on its own (proposed v1)

| Action in the plan | v1 |
|---|---|
| Case for a team, callback, hand to staff | Executed |
| Credit, refund, replacement | **Always waits for staff approval, even under the tier limit** |

Money from the agent starts behind approval because we have no evidence yet about its judgement. The approval
rate becomes the evidence: if staff approve almost all of its money proposals, we relax this to "within the tier
limit", as for the table. Question 1 in section 9.

## 6. What the customer gets

The same email builder: the ledger lists what was done, and "what happens next" lists what waits, including
anything waiting for approval. The agent's diagnosis goes to staff, never to the customer. The one personal
sentence keeps its guardrail.

## 7. Safety

- **Prompt injection:** the agent reads untrusted text, so its tools are the defence. Reads are scoped to the
  customer, every write goes through code checks, and money waits for staff. A message that talks the agent into a
  refund produces a proposal a person rejects.
- **Evidence:** every proposed action must quote the message or a transcript. Code finds the quote or drops the
  action, as for the judge today.
- **Trace:** every step (tool, arguments, result size, time) goes into the decision trace and LangSmith.

## 8. How we'll know it works

- **New golden cases for the long tail,** 6 to start: unclear order, wrong order, out-of-policy ask, rude courier
  (`other`), two issues in one message, and an injection asking for money. Each has expected tools and an expected
  plan.
- **Metrics in every eval run:**
  - share of cases routed to the agent;
  - plan submitted vs gave up;
  - expected tools used (tool-call accuracy);
  - actions dropped by validation;
  - steps, time and tokens per case.
- **After the squad's run:** the share of their messages that reach the agent, and staff accept/reject on its
  proposals.

## 9. Decisions (Ranjith, 2026-12-22)

1. **Money from the agent always waits for staff in v1**, even under the tier limit. *Superseded the same day
   (18:29) by [authority.md](authority.md): agent money goes through without staff only when records prove it and it
   is within the limit (tier limit for what is owed, goodwill budget for goodwill); everything else waits for staff.
   Being built in the next PR; until then the v1 rule holds in code.*
2. **An unclear order goes to staff in v1.** The agent sends the customer no clarifying question.
3. **Router scope:** the triggers in section 2 only. "Several issues in one message" comes later, if the squad's
   data shows it.

## 10. Plan

1. **Built:** router + read tools + plan checks + mock agent + 6 golden cases (A01-A06), behind
   `KINTSUGI_AGENT` (off by default). The live loop (Groq, tool calling, budget) is written but has not run live yet.
2. Live agent on Groq, the plan validator, the trace and metrics.
3. Run the squad's messages; compare with the setting on and off; then decide on question 1 from the approval
   rate.

## 11. What step 1 built (where to look)

| Piece | Where | Checked by |
|---|---|---|
| Router | `rules/decision_table.yaml` D10, D10-ask -> `handlers.agent_or_human` | `tests/test_agent_behind.py`, golden A05 (not routed) |
| Read tools, customer-scoped | `agent_behind.ReadTools` | tests: another customer's order is refused |
| Loop and budget (6 tool calls, 60 s, must call `submit_plan`) | `agent_behind._live_loop`, `_mock_loop` | test: out of budget -> gave up -> human |
| Plan checks | `agent_behind.check_plan` | evidence found in sources; order is the customer's; delivered and within the 30-day window; order not already paid back; injection drops money; amounts from records; max 3 actions |
| Writes | `agent_behind.execute` -> the same tools as the table, money with `needs_approval=True` | test: Gold $79 refund under the limit still waits |
| No paying an order back twice (any caller) | `tools.paid_for_order`, `tools._check_order` | tests |
| Trace | one line per agent step + "Agent plan (checked by code)" | test |
| Metrics | `evals.summary`: `agent_routed_rate`, `agent_plan_rate`, `agent_avg_steps`, `agent_dropped_total` | golden run |

The mock agent uses the real read tools, budget and checks with plain general logic (find the order from the item
words, look up policy and contacts, propose what the customer asked for plus a follow-up case). It is there to
test the plumbing, not to show judgement. `account_history` is not reached by any golden case yet.
