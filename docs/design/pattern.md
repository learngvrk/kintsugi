# The design pattern behind Kintsugi, and how to build it from scratch

*22 Dec 2026 · matches `main` after the authority model (PRs 32-33). Read this first; then
[README.md](README.md) (tools and rows), [case-flows.md](case-flows.md) (every golden case as a flow),
[agent-behind.md](agent-behind.md) and [authority.md](authority.md).*

## 1. The pattern in one sentence

**Records and rules decide, the LLM reads and investigates, tools enforce the limits, and anything nothing can
prove goes to a person.**

Its common names: a *deterministic core with an LLM at the edges*; *routing, with a bounded agent as the fallback*
(workflow first, agent only where the path can't be known in advance); *propose, verify, execute* for anything the
agent wants to do; and a *policy enforcement point inside each tool*.

## 2. The shape

```mermaid
flowchart LR
  classDef code fill:#FFFFFF,stroke:#1C1B22,color:#1C1B22
  classDef llm fill:#FFF4CC,stroke:#8A6A12,color:#1C1B22
  classDef store fill:#E8EEF6,stroke:#4A6A8A,color:#1C1B22
  classDef human fill:#F3E8F6,stroke:#6A4A8A,color:#1C1B22

  IN["Event<br/>survey · email"]:::store --> G["Guard<br/>redact, run once"]:::code
  G --> C["Context<br/>from records"]:::code
  C --> U["Understand<br/>LLM fills a form;<br/>code checks it"]:::llm
  U --> F["Facts<br/>records win over labels"]:::code
  F --> T{"Decision table<br/>known cases"}:::code
  T -- "a row acts" --> AU
  T -- "nothing acts,<br/>still needs help" --> AG["Agent<br/>reads, then proposes"]:::llm
  AG --> V["Verify<br/>evidence, order,<br/>reason proven by records"]:::code
  V --> AU["Authorize<br/>tool checks limits"]:::code
  AU -- "within limit<br/>and proven" --> ACT["Act<br/>tools write the ledger"]:::store
  AU -- "over limit<br/>or unproven" --> H["Staff queue"]:::human
  H --> ACT
  ACT --> J["Judge<br/>caution only"]:::llm
  J --> COM["Communicate<br/>email from the ledger"]:::code
  COM --> REC["Record<br/>trace, episode, metrics"]:::store
```

Yellow boxes are the only places an LLM runs. Each one returns a form or a plan, never an action.

## 3. The seven principles

| # | Principle | In Kintsugi | What breaks without it |
|---|---|---|---|
| P1 | **Records over labels.** If a record has the fact, the rule reads the record, not the LLM's reading of the text. | Lateness from order dates, duplicates from `payments`, damage from a photo. | Entitlement depends on wording (class 5, still open in D3). |
| P2 | **The LLM reads, code decides.** The LLM fills fixed forms (labels, a date phrase, caution flags, a plan); code turns them into actions. | `signals.check`, `dates.py`, `check_judgment`, `check_plan`. | The LLM invents amounts, dates and reasons (classes 2, 3). |
| P3 | **Agency only where the path is unknown.** Known cases go through the table; the agent takes only what falls through, with a step and time budget. | D10/D10-ask → `agent_behind`, 6 calls, 60 s, must submit a plan. | Either a rigid workflow sending everything to staff, or an agent improvising on easy cases. |
| P4 | **Propose, verify, execute.** The agent never calls a write tool. It proposes; code verifies each action (evidence, order, window, reason); then the same guarded tools run. | `check_plan` → `execute`. | An agent that is "probably right" moves money (class 6). |
| P5 | **Authority = proof + limit.** Records prove it, the tool checks the limit, staff handle the rest. The customer's message is never proof. | `authority.md`: proven, budget, staff. | Every action waits for staff (no automation) or none does (no control). |
| P6 | **Guards live inside the tools.** Limits, caps, ownership, "never twice" and risk holds (an open payment dispute) are enforced where the write happens, so every caller (table, agent, staff) gets them. | `limit_gate`, `goodwill_gate`, `paid_for_order`, `refund_duplicate_charge`, `money_hold`. | A new caller forgets a check. |
| P7 | **The ledger is the single truth, and everything is traced and evaluated.** Emails, lanes, tickets and episodes are built from the actions ledger; every money action also writes its money-out record in the same transaction, and every money check reads one view of the customer's money; each step writes a trace; the golden set and live runs measure it. | `emails.build`, `database.insert_money_action`, `customer_transactions`, `decision_trace`, `evals.py`, `eval-results/`. | The email says one thing and the ledger another (class 1); the agent sees charges but not our own refunds and proposes a refund twice (live, 22 Dec); nobody can tell if a change helped. |

## 4. How to build it from scratch (in this order)

Each step is testable before the next exists, and the LLM arrives late, after the parts it depends on.

| Step | Build | Done when |
|---|---|---|
| 1 | **Domain records**: customers, orders with dates, money in (payments) and money out (refunds, with status) in one view, interactions, promises, the actions ledger. | Seed data covers each scenario, with the facts a rule needs. |
| 2 | **Write tools with their guards** (P6), and staff approval as a real queue. | Unit tests: limits, caps, ownership, once only, decided once. |
| 3 | **Facts from records and the decision table** (P1) as data, with handlers calling the tools. | Golden cases with hand-written facts pass, with no LLM at all. |
| 4 | **Communication from the ledger** (P7): email, lanes, tickets. | Every action combination appears in the email (combination test). |
| 5 | **Traces and the eval harness**: golden set, metrics, results files with versions. | One command says better or worse. |
| 6 | **The LLM as a reader** (P2): structured output for labels and dates, checked by code; the transcript reader. | Live golden run; label accuracy is measured, not assumed. |
| 7 | **The caution-only judge and the personal sentence**, with the evidence check. | Its flag rate is a metric; a dropped flag shows up. |
| 8 | **The agent behind the rules** (P3, P4): read tools, budget, plan, verifier. | Golden cases for fall-through; plan, gave-up and dropped rates. |
| 9 | **The authority model** (P5): reason codes, each with a check from records; automatic execution where proven. | A "paid without staff" metric, by level. |
| 10 | **Operations**: rate limits, retries, kill switch, rollout of prompt changes. | It survives a provider outage and the free tier. |

## 5. How Kintsugi was actually built, and what that cost

| Phase | What we did | What it taught |
|---|---|---|
| Agent first (Dec 12-17) | The LLM picked the tools and wrote the plan. | Live: no tool calls at all, a $10 + $15 credit stacked, a report instead of actions. Violated P2, P4, P6. |
| Rules in code (Dec 18-19) | A decision table, then the table as YAML, then guards moved into the tools. | Reliable, but every unusual case went straight to staff, so Kintsugi stopped being an agent. Missing P3. |
| Failure classes (Dec 22) | Email from the ledger, evidence-checked flags, code resolves dates. | Bugs from sample runs were really design gaps (P2, P7). |
| Agent behind the rules (Dec 22) | A bounded agent for fall-through, with plans checked by code. | First live run: it proposed a full order refund for a "double charge" it couldn't see. Missing P1 and P5. |
| Authority model (Dec 22) | Billing records, reason codes proven by records, automatic payment where proven. | Live: Priya refunded $39 automatically; Diego's unproven claim went to staff. |

The order in section 4 is the same work, but with the records and guards first. Most of the rework came from
building the LLM layer before the records it needed existed.

## 6. Where Kintsugi still doesn't follow the pattern

Open, recorded, not yet fixed (waiting for the squad's messages, so the fix follows the biggest failure class):

- **P1 in D3 (class 5):** the late-delivery goodwill rule needs the LLM's *late* label even when the order dates show
  a late delivery. Seen live 4 times (Marcus's missing $5 top-up).
- **Label stability (class 4):** labels such as churn risk vary run to run and some drive actions (D6).
- **The personal sentence can confirm an unproven claim** ("sorry you were charged twice"). P2 says it should
  acknowledge the claim, not confirm it.
- **Tool contracts** (README section 5, T1-T8): two business acts behind one flag, mixed result shapes.
- **Operations (step 10):** no pacing to Groq's tokens-per-minute limit; one live case failed on it.
