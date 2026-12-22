# Design proposal: rules in front, agent behind

*Draft for review, 22 Dec 2026. Nothing here is built yet. Decided: Ranjith chose this direction on 22 Dec (the
original spec's point 1). Open questions for him are in section 9.*

## 1. Why

Today Kintsugi is a workflow: the path is written in code and the LLM only reads text. That is right for the cases
we can describe in advance (a promised credit, a damaged item, a late parcel). It is wrong for the rest: when no
decision-table row acts, the case goes straight to staff with a one-line review case. Those are exactly the cases
where the path can't be known in advance, so they are where an agent earns its cost.

**The rule we keep:** an agent is used only where a fixed path can't be written. Known cases stay in the table.

## 2. What goes to the agent (the router)

The router is code, checked after the decision table has run:

| Goes to the agent when | Today | Example |
|---|---|---|
| No row acted and the message is negative (D10) | review case for staff | "This is the third time I've written and still nothing." |
| No row acted and the customer asks for money or a fix (D10-ask) | review case for staff | "Refund me, the colour is nothing like the photo." |
| The message names no order, or an order that isn't the one on the event | not handled | "The thing I bought last month stopped working." |
| Root cause `other` | review case for staff | "Your courier was rude and left it in the rain." |

Everything else stays in the table, unchanged. Later candidates, only if the squad's messages show them: several
issues in one message where rows conflict, and labels with low agreement across repeated runs (failure class 4).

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

## 9. Open questions

1. **Money from the agent:** always wait for staff in v1 (proposed), or allow up to the tier limit like the table?
2. **Clarifying questions:** when it can't tell which order the customer means, may the agent email them one
   question and wait (multi-turn, a new "waiting on customer" reason), or hand to staff in v1?
3. **Scope of the router:** the four triggers in section 2, or also messages with several issues now?

## 10. Plan

1. Router + read tools + mock agent + the 6 golden cases, behind a setting that is off by default.
2. Live agent on Groq, the plan validator, the trace and metrics.
3. Run the squad's messages; compare with the setting on and off; then decide on question 1 from the approval
   rate.
