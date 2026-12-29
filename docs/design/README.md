# Kintsugi design walkthrough

*22 Dec 2026 · matches `main` after the authority model (PRs 32-33). For the pattern behind all of this, and how you would build it from scratch, start with [pattern.md](pattern.md). For the
full architecture see [architecture.md](../architecture.md); for the rules, [workflow.md](../workflow.md).*

This page answers three questions: **when does a case reach a tool, which tools exist, and what takes a case to
each one.** [case-flows.md](case-flows.md) then shows every golden case as a flow diagram, generated from a real
run of the code.

**Agent behind the rules:** cases the table can't handle go to a bounded agent when `KINTSUGI_AGENT=on` (off by default). See [agent-behind.md](agent-behind.md). There the LLM chooses which read tools to call; write tools stay with code (section 1).

**Who can approve what:** every refund, replacement or credit follows one rule: records prove it, code checks the limit, staff handle the rest. See [authority.md](authority.md).

**What stops or holds an action:** a closed risk question (payment dispute, fraud, legal, safety) checked inside the money tools, and the rule that a request for a person must leave something for the person to decide. See [risks.md](risks.md).

**Which problem and which request belong to which order:** the issue list, approved on 29 Dec 2026 and not used by the agent yet. See [issues.md](issues.md).

## 1. The one idea to explain first

**There are two kinds of tools, chosen by different actors.**

- **Read tools** (`list_orders`, `order_details`, `payments`, `past_contacts`, `search_policy`, `account_history`)
  and `submit_plan` are **chosen by the LLM** in the agent loop (cases the table can't handle). Their names,
  descriptions and parameter schemas are sent to the model, so they are prompts: their wording decides what the agent
  looks at. Live traces show different paths for different messages (billing for a double charge, policy search for
  a wrong item).
- **Write tools** (refund, credit, replacement, case, escalation, callback) are **called by code only**: by the
  decision table, or by `agent_behind.execute` after code has verified the agent's plan. The agent proposes; it never
  calls a write tool (propose, verify, execute: P4 in [pattern.md](pattern.md)).

| Who | Does | Never |
|---|---|---|
| Code: decision table (`rules/decision_table.yaml`) + handlers | Every action: money, cases, escalations, callbacks | Reads free text itself |
| Tools (`kintsugi/tools.py`) | Carry out one action, enforcing tier limits, the goodwill cap, no stacking, order ownership | Decide *whether* to act |
| LLM | Labels the message, reads transcripts, copies the customer's date phrase, answers a caution-only form, writes one sentence; in the agent loop, chooses read tools and proposes a plan | Calls a write tool, moves money, lowers anything code did |

So the two kinds are reviewed differently (section 5): **read tool descriptions are prompts** (judge them by whether
the model picks the right tool, measured as tool-call accuracy in live runs); **write tool descriptions are
contracts for engineers** (clear names, one job, guards inside, a stable result shape).

## 2. When does a case reach a tool?

At exactly four points, always from code:

```mermaid
flowchart LR
  classDef code fill:#FFFFFF,stroke:#1C1B22,color:#1C1B22
  classDef llm fill:#FFF4CC,stroke:#8A6A12,color:#1C1B22
  classDef tool fill:#E8EEF6,stroke:#4A6A8A,color:#1C1B22

  IN["Survey reply<br/>or email"]:::code --> G["Input guard<br/>redact PII"]:::code
  G --> C["① Context"]:::code
  C -.-> T1(["get_order_details<br/>(read)"]):::tool
  C --> D0{"4-5 and<br/>no comment?"}:::code
  D0 -- yes --> CL
  D0 -- no --> S["Signals<br/>labels + date phrase"]:::llm
  S --> F["Facts<br/>one typed record;<br/>code resolves the date"]:::code
  F --> R["② Decision table<br/>each row: when / unless<br/>→ one handler"]:::code
  R -.-> T2(["apply_credit · issue_refund ·<br/>send_replacement · create_case ·<br/>escalate · schedule_callback ·<br/>record_promise"]):::tool
  R --> J["Judge (one form)<br/>priority · callback · review<br/>+ evidence quote"]:::llm
  J --> JC["③ Apply judgment<br/>only if the quote is found;<br/>caution only"]:::code
  JC -.-> T3(["escalate + schedule_callback<br/>create_case"]):::tool
  JC --> CL["④ Close"]:::code
  CL -.-> T4(["fulfilment_tickets → open_ticket<br/>(when a team must act)"]):::tool
  CL --> E["Email from the ledger,<br/>lane, trace, episode"]:::code
```

1. **Context (read).** `get_order_details` turns the order record into facts: delivered or not, promised and
   delivered dates, days late, carrier status.
2. **Decision table (write).** Rows are checked in order against the facts. Every row that matches runs its one
   handler, and the handler calls the tools. Several rows can match one case.
3. **Apply judgment (write, caution only).** The judge's form can add an escalation with a callback, or a review
   case. It runs only if the judge quoted the customer's words and code found the quote.
4. **Close (write).** Tickets go to a team only when a team must act; the email, lane, trace and episode are
   built from the ledger.

Staff decisions on a waiting action (`tools.decide`) are a fifth entry point, outside a run.

## 3. The tools

| Tool | What it does | Kind | Guards inside the tool | Called from |
|---|---|---|---|---|
| `get_order_details` | Order record → facts (delivered, days late, carrier status) | read | none needed | Context, every case |
| `apply_credit` | Store credit: a promised credit (`goodwill=None`) or goodwill (`goodwill={"scope": ...}`) | write, money | positive amount; tier limit → approval queue; no stacking above the tier amount; goodwill cap from the credit ledger, checked and written in one transaction | D2, D3 |
| `refund_duplicate_charge` | Reverses one second charge from the billing records (not the order) | write, money | the charge must be this customer's and still open (not refunded or queued); tier limit → approval queue; once per charge (`actions.ref`) | D13, agent plan (reason `duplicate_charge`) |
| `issue_refund` | Refund to the original payment method | write, money | positive amount; the order must be this customer's; at most the order price; tier limit → approval queue | D8-refund |
| `send_replacement` | Replacement by express, with or without a return label | write, money | the order must be this customer's; tier limit → approval queue | D8-replace, D8-replace-return, D11, D7-reship |
| `create_case` | A case for a team (routed by wording) plus a ledger row | write | team must be known, else routed | D7-trace, D3 (D5 account pattern, D4 cap), D10, D10-ask, judge review |
| `escalate` | Senior-team queue item (not an approval) + a high-priority Customer Care ticket | write | none | D6, judge callback |
| `schedule_callback` | Books a callback and records it as an open promise | write | none | D6, judge callback |
| `record_promise` | Marks a transcript promise kept or open | write | none | D2, D11 |
| `fulfilment_tickets` → `open_ticket` | At close: tickets only when a team must act; fulfilment requests for executed money actions | write | none | Close, every case |
| `decide` | Staff approve or reject a waiting action, once | write, money | decided once (`status='pending_approval'` in the update) | Staff console, outside a run |

**Agent read tools** (`agent_behind.ReadTools`, only for D10/D10-ask with the agent on; every one is limited to the case's customer):

| Read tool | Returns |
|---|---|
| `list_orders` | The customer's orders: id, item, amount, status, dates |
| `order_details(order_id)` | Order facts (as `get_order_details`) |
| `payments(order_id)` | Every money movement on the order from the `customer_transactions` view (charges in; refunds, credits, replacements out, with status and source), plus open duplicate charges |
| `past_contacts` | Earlier chats, calls and emails, with transcripts |
| `search_policy(query)` | Top policy sections |
| `account_history` | Episodes and open promises for the account |

Every write is checked by code before it happens; none is chosen by the LLM. [case-flows.md](case-flows.md#which-rows-reach-which-tools)
lists which rows actually reached each tool in the golden set: all of them are reached.

## 4. What takes a case to each tool

The rows, in the order they are checked. "Facts" come from the order record and the ledger; the only LLM inputs are
the labels marked *(label)*.

| Row | Takes the case there when | Handler | Tools |
|---|---|---|---|
| D0 | Survey 4 or 5 with no comment | (fast path) | none |
| D2 | A credit was promised (promises table or a transcript) and never paid | `pay_promised_credit` | `apply_credit` (promised), `record_promise` |
| D6-overdue | A callback we promised is overdue | `note_overdue_callback` | none (feeds D6) |
| D11 | A transcript promised a replacement "if not delivered by …", the date passed, still not delivered | `keep_conditional_replacement` | `send_replacement`, `record_promise` |
| D12 | Damage claim *(label)* on an item above $10 with no photo | `ask_for_photo` | none (email asks for the photo) |
| D8-refund | Damaged or defective *(label)*, wants a refund *(label)*, photo or ≤ $10 | `refund_order` | `issue_refund` |
| D8-replace(-return) | Damaged or defective *(label)*, no refund asked; return label if non-fragile above $10 | `replace_item` | `send_replacement` |
| D3-not-late-enough | Customer says late *(label)*, but the record shows ≤ 3 days late | `explain_no_goodwill` | none |
| D3 | Late *(label)* and delivered more than 3 days late (record) | `late_goodwill` | `apply_credit` (goodwill); D4: cap reached → `create_case`; D5: account pattern → `create_case` |
| D7-reship | Not delivered (record), already late, the customer's date within 10 days, nothing replaced yet | `express_reship` | `send_replacement` |
| D7-tracking / D7-trace | Not delivered (record); trace if more than 7 days past the promised date | `share_tracking` / `carrier_trace` | none / `create_case` |
| D6 | Promise we can't pay now, 2+ contacts, high churn *(label)*, or high earlier frustration + a broken promise (D6b) | `escalate_and_callback` | `escalate`, `schedule_callback` |
| D13 | Billing records show a second charge on the order that no refund reversed | `refund_duplicate_charges` | `refund_duplicate_charge` |
| D10 | Negative *(label)* and no row acted | `agent_or_human` (agent if on, else a human) | `create_case`; with the agent: its read tools, then the checked plan's tools |
| D10-ask | No row acted but the customer asks for money *(label)* | `agent_or_human` | as D10 |
| D9 | Positive or neutral, nothing asked | `log_feedback` | none |

Two open failure classes live in this table (review doc, classes 4 and 5): rows marked *(label)* depend on the LLM's
reading, which can vary run to run, and D3 needs the *late* label even when the record already shows a late
delivery. They are waiting for the squad's messages before a fix is chosen.

## 5. Review of the tool contracts

These findings are about the **write tools**, which code calls, so the questions are: one job per tool, names that
say what happens, guards inside, and one result shape. (The agent's read tool descriptions are prompts; their test
is whether live runs pick the right tool, tracked per run in the agent's steps.) Findings, none applied yet:

| # | Finding | Why it matters | Proposed change |
|---|---|---|---|
| T1 | `escalate` and `schedule_callback` are always called together (D6, the judge) | Two calls for one business act; a future caller can do one without the other | One tool, `hand_to_senior(who, within_hours, reason)` |
| T2 | `apply_credit(goodwill=None or {...})` is two business acts behind one flag | The flag decides which rules apply (cap and no stacking, or none); easy to call wrongly | Split: `pay_promised_credit` and `grant_goodwill` |
| T3 | `record_promise` is bookkeeping that must follow a payment | A handler can pay and forget to record, so the promise looks broken next time | Fold into the paying tools (they take the promise and mark it kept) |
| T4 | `create_case` vs `open_ticket`: same table, one adds a ledger row | Two ways to make a ticket; only one shows in the customer's actions | Keep `create_case` as the only tool; `open_ticket` becomes private |
| T5 | Results are dicts of different shapes (`status`, `amount`, `when`, `case_id`, `max_allowed`...) | Every caller and the email builder guess keys | One `ToolResult` (kind, status, amount, detail, ids) |
| T6 | `fulfilment_tickets` is routing logic named like a tool | Readers look for a side effect it doesn't own | Rename `route_tickets`, move next to the handlers |
| T7 | Only `get_order_details` has a tracing span | A money action can't be seen on its own in LangSmith | `@traceable` on every write tool |
| T8 | Docstrings still mention "the live LLM" calling tools (`apply_credit`) | Describes a design we removed | Update the wording when T2 lands |

T1-T4 shrink the surface from 10 tools to 7 with no behaviour change; the golden set and the flow diagrams would
show any change. The agent's own description (the judge prompt's role and context) matches the current design.
