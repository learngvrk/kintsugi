# Design: rules in front, agent behind

*22 Dec 2026 · built and on `main`, off by default (`KINTSUGI_AGENT=on` to use it). Ranjith chose this direction on
22 Dec (the original spec's point 1); his decisions are in section 9. Who may approve the agent's money:
[authority.md](authority.md).*

## 1. Why

Before this, Kintsugi was only a workflow: the path is written in code and the LLM only reads text. That is right for the cases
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
  P --> V["Validate in code<br/>allowed actions, evidence found,<br/>reason proven from records"]:::code
  V --> X(["Write tools<br/>same guards + approval queue"]):::tool
  V --> CL
  A -- budget spent / gives up --> H["Hand to staff<br/>with the agent's summary"]:::code --> CL
```

- **Framework:** LangChain `create_agent` (a LangGraph tool loop) on Groq, as in the course stack
  (`agent_behind._live_loop`). The read tools are typed `StructuredTool`s; their descriptions are what the model
  reads to choose one.
- **Budget, in middleware:** `ToolCallLimitMiddleware` (6 tool calls), `ModelCallLimitMiddleware` (8 model calls) and
  a small time-budget middleware (60 s, checked before each model call). Then it stops and hands over with what it
  found. The backup Groq key, if set, is used through `ModelFallbackMiddleware`.
- **Stop condition:** the agent must end with a structured `submit_plan` (LangChain `response_format`,
  `ToolStrategy`). A final text answer without a plan counts as giving up, which removes the "report instead of
  acting" failure we saw in December.
- **Mock mode:** a stand-in with plain generic logic that calls the same read tools and submits a plan, so tests and
  CI stay offline. The live loop itself is tested with a scripted fake chat model (`tests/test_live_agent_loop.py`).

- **Requests:** the agent gets the request list of the first read and returns one row per request (order, reason,
  record). It can add a request, not remove one. If it only asks for a person, code prepares the refund or replacement
  for staff to approve ([requests.md](requests.md)).

## 4. Tools the agent gets

**Read (it chooses these freely).** Each is bound to the case's customer and account when the run starts: the agent
can't pass another customer's id.

| Tool | Returns |
|---|---|
| `list_orders` | The customer's orders: item, price, dates, status |
| `order_details(order_id)` | Facts for one of those orders (delivered, days late, carrier status) |
| `payments(order_id)` | Every money movement on the order (`customer_transactions` view: charges, refunds, credits, replacements, with status), and any open duplicate charge |
| `past_contacts(order_id?)` | Summaries of earlier calls, chats and emails, transcripts redacted |
| `search_policy(query)` | Top policy sections for the agent's own query (the RAG we already have) |
| `account_history` | Episodes for the account (what earlier cases did) |

**Write (only through the plan).** The agent never calls a write tool directly. Its plan lists actions from a fixed
menu: credit, refund, replacement, case, callback, or hand to staff. Each action carries an evidence quote, a
reason and, for money, a `reason_code`. Code checks each action and proves the reason from records, then calls the
same tools as the table: tier limits, the goodwill cap, no stacking, order ownership, "never twice" and the
approval queue all still apply.

## 5. What it may do on its own

| Action in the plan | What happens |
|---|---|
| Case for a team, callback, hand to staff | Executed |
| Refund of a duplicate charge the billing records show; replacement or refund for damage with a photo | Executed up to the tier limit (proven by records) |
| Goodwill credit where the records show a service failure (late per order dates, repeat contacts, a broken promise, frustration quoted from a past contact) | Executed inside the goodwill budget (tier amount, once per 30 days, no stacking) |
| Anything else (not as described, wrong item, an unproven claim) or above a limit | Waits for staff |

This replaced the first rule, "agent money always waits for staff", on 22 Dec: see [authority.md](authority.md).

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
   Built in PR 33.*
2. **An unclear order goes to staff in v1.** The agent sends the customer no clarifying question.
3. **Router scope:** the triggers in section 2 only. "Several issues in one message" comes later, if the squad's
   data shows it.

## 10. Plan

1. **Built:** router + read tools + plan checks + mock agent + golden cases A01-A08, behind `KINTSUGI_AGENT` (off by
   default). The live loop has run live (22 Dec): bounded at 2-4 tool calls, 19-42 s per case.
2. **Built:** the authority model (billing tool, reason codes proven from records, D13); the loop moved to
   `create_agent` with middleware limits.
3. **Next:** run the squad's messages, 3 times each where Groq's limits allow; compare the setting on and off; track
   "paid without staff" and staff accept/reject on what waits.

## 11. What step 1 built (where to look)

| Piece | Where | Checked by |
|---|---|---|
| Router | `rules/decision_table.yaml` D10, D10-ask -> `handlers.agent_or_human` | `tests/test_agent_behind.py`, golden A05 (not routed) |
| Read tools, customer-scoped | `agent_behind.ReadTools` | tests: another customer's order is refused |
| Loop and budget (6 tool calls, 60 s, must end with `submit_plan`) | `agent_behind._live_loop` (`create_agent` + middleware), `_mock_loop` | `tests/test_live_agent_loop.py` (fake model: plan, text answer, tool and time budgets); test: out of budget -> gave up -> human |
| Plan checks | `agent_behind.check_plan` | evidence found in sources; order is the customer's; delivered (after the 30-day window: staff decide); order not already paid back; injection drops money; amounts from records; max 3 actions |
| Proof and writes | `agent_behind.check_plan` (authority: proven, budget, staff) -> `execute` -> the same tools as the table | tests: duplicate charge refunded without staff, unproven claim waits, goodwill needs a recorded failure, once per failure |
| No paying an order back twice (any caller) | `tools.paid_for_order`, `tools._check_order` | tests |
| Trace | one line per agent step + "Agent plan (checked by code)" | test |
| Metrics | `evals.summary`: `agent_routed_rate`, `agent_plan_rate`, `agent_avg_steps`, `agent_dropped_total`, `agent_paid_without_staff_total` | golden run |

The mock agent uses the real read tools, budget and checks with plain general logic (find the order from the item
words or, for a charge complaint, the order with a second charge; look up policy and contacts; propose what the
customer asked for with a reason code, plus a follow-up case). It is there to
test the plumbing, not to show judgement. `account_history` is not reached by any golden case yet.
