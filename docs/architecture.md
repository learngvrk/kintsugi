# Kintsugi architecture

*Squad 38 · updated 22 Dec 2026 · matches `main` after the authority model (PRs 32-33) ([review](reviews/2026-12-22-design-review.md)). The design pattern and how to build it from scratch: [design/pattern.md](design/pattern.md). Walkthrough with tool flows: [design/](design/README.md). The previous version (15 Dec) is in [archive/v1](archive/v1/architecture.md).*

Kintsugi takes a survey reply (main trigger) or an inbound email (second trigger) and runs every case through the same stages. **Code decides and acts**: a decision table runs every must-do action, and the money tools check tier limits, the goodwill cap, no stacking and "never twice" themselves. **Cases the table can't handle go to a bounded agent** (`KINTSUGI_AGENT=on`) that chooses its own read tools and proposes a plan; code proves each action from records before the same tools run it ([authority](design/authority.md)). **The LLM reads messy text** (the message and past transcripts) and, after the table has acted, gives **one checked answer** that can only add caution (higher priority, a callback, a human review), backed by a quote of the customer's words that code must find, and one personal sentence for the email. It never moves money and never undoes what the table did. Everything it says is checked by code before it is used. A survey of 4 or 5 with no comment skips the LLM entirely (D0).

The visual version of this page is the technical architecture diagram below ([interactive HTML](diagrams/architecture.html): download and open in a browser). The rules themselves are in [workflow.md](workflow.md).

![Kintsugi: one customer message, end to end](diagrams/archify/architecture.svg)

Generated from the code with Archify ([interactive HTML](diagrams/archify/architecture.html), [source JSON](diagrams/archify/architecture.json)). The older hand-made diagram: [architecture.png](diagrams/architecture.png).

> **The picture above is out of date** (it predates the agent behind the rules and the authority model). The Mermaid diagrams on this page and in [design/](design/README.md) are current.

## 1. The run, stage by stage

```mermaid
flowchart LR
  classDef code fill:#FFFFFF,stroke:#1C1B22,stroke-width:1.5px,color:#1C1B22
  classDef llm fill:#FFF4CC,stroke:#8A6A12,stroke-width:1.5px,color:#1C1B22
  classDef store fill:#E8EEF6,stroke:#4A6A8A,stroke-width:1.5px,color:#1C1B22

  IN["Survey reply<br/>or inbound email"]:::store
  S1["1 · Input guardrail<br/>redact PII, note injection<br/>(nothing blocked)"]:::code
  S2["2 · Context<br/>customer, account, order facts,<br/>promises, credit ledger, episodes"]:::code
  S2T["2b · Read transcripts<br/>frustration peak + quote,<br/>typed promises (checked)"]:::llm
  S3["3 · Signals<br/>sentiment, causes, wants, churn,<br/>date phrase (code resolves it);<br/>order record beats the label"]:::llm
  S3F["3b · Facts<br/>one typed record"]:::code
  S4["4 · Policy (RAG)<br/>top 3 sections"]:::code
  S5["5 · Decision table (YAML)<br/>D2 to D13, D6b, D7-reship<br/>handlers call the action tools"]:::code
  S5A["5b · Agent behind the rules (D10, D10-ask)<br/>6 read tools incl. billing, max 6 calls / 60 s;<br/>plan checked by code: records prove it,<br/>tools check the limit, else staff"]:::llm
  S6["6 · Judge: one checked answer<br/>priority, callback, human review,<br/>evidence quote, one sentence"]:::llm
  S7["7 · Output guardrail<br/>one sentence, no amounts, no commitments"]:::code
  S8["8 · Close<br/>tickets, fulfilment, email composed<br/>from the ledger, lane, trace, episode"]:::code

  IN --> S1 --> S2 --> S2T --> S3 --> S3F --> S4 --> S5 --> S6 --> S7 --> S8
  S1 -- "4-5 with no comment (D0)" --> S8
  S5 -- "no row acted, still needs something<br/>(KINTSUGI_AGENT=on)" --> S5A --> S6
```

Yellow stages call the LLM in live mode (offline stand-ins in mock mode). White stages are code. In the rules-only baseline (`--prompt rules`) stage 2b is skipped: it reads structured fields only.

| # | Stage | Who | Module |
|---|---|---|---|
| 1 | Input guardrail: redact card numbers, emails and phone numbers everywhere the LLM reads; note a possible injection in the trace (nothing is blocked). Then D0: a 4 or 5 with no comment goes straight to the thank-you | Code | `guardrails.check_input`, `agent.run` |
| 2 | Context: customer, account and profiles, order facts (promised and delivered dates, days late, carrier status), open promises, episodes | Code | `agent.build_context`, `tools.get_order_details`, `memory.recent_episodes` |
| 2b | Read transcripts: the customer's frustration (customer turns only, peak with the exact quote, plus start and end) and the agent's promises, typed | LLM checked by code (live); word list and fixed patterns (mock) | `agent.read_history`, `transcripts.py`, `promises.py` |
| 3 | Signals (plus a date the customer needs it by, information-only topics, and the closed risk question: dispute, fraud, legal, safety, other or none, each with a quote), checked against fixed lists; risks without a real quote are dropped, and holds are placed before the table acts ([risks.md](design/risks.md)); the order record overrides the cause label | LLM, then code (`signals.check`) | `signals.extract`, `workflow.normalize_causes`, `workflow.normalize_wants`, `workflow.reconcile_with_order` |
| 3b | Facts: one typed record the table reads | Code | `facts.build_facts` |
| 4 | Policy retrieval | Code (hybrid search) | `retrieval.search_policy` |
| 5 | Decision table: must-do actions | Code: the table is data | `rules/decision_table.yaml` → `rules.evaluate` → `handlers.py` → `tools.py` |
| 5b | Agent behind the rules, only for D10/D10-ask with `KINTSUGI_AGENT=on`: reads with six customer-scoped tools (orders, order details, payments, past contacts, policy, account history), submits a plan where every money action names a reason code; code checks evidence, order, refund window and amounts, then proves the reason from records ([authority.md](design/authority.md)): proven or goodwill inside the budget runs through the same tools, anything else waits for staff. Gives up or fails -> a human | LLM tool loop (live), plain logic (mock) | `agent_behind.py`, `handlers.agent_or_human` |
| 6 | Judge: one JSON answer (priority, callback, human review with a review topic, reason, sentence), checked by code and applied caution-only; a review on a case with nothing left open is dropped and logged | LLM (live), stand-in (mock) | `agent._live_judge`, `workflow.check_judgment`, `workflow.apply_judgment` |
| 7 | Output guardrail on that sentence | Code | `emails.check_personal` |
| 8 | Close: tickets and fulfilment requests, one email, lane, decision trace, episode | Code | `agent._close`, `tools.fulfilment_tickets`, `emails.build`, `workflow.lane`, `memory` |

Staff approve or reject a waiting action later (`tools.decide`), which sends one follow-up email. An action is decided once: a second click, or Approve after Reject, does nothing. Each event also runs once (`database.claim_event`): running it again returns the stored result and takes no action.

## 2. Components

```mermaid
flowchart TB
  classDef code fill:#FFFFFF,stroke:#1C1B22,stroke-width:1.5px,color:#1C1B22
  classDef store fill:#E8EEF6,stroke:#4A6A8A,stroke-width:1.5px,color:#1C1B22
  classDef memory fill:#F6EBC8,stroke:#C9A227,stroke-width:2px,color:#1C1B22
  classDef planned fill:#FFFFFF,stroke:#8A6A12,stroke-dasharray:5 4,color:#4A4652

  UI["Service centre console (Streamlit)<br/>Customer side · Lanes · Case view ·<br/>Tickets · Evals · Data"]:::code
  RUN["Case runner (agent.run)<br/>stages 1 to 8"]:::code

  subgraph EXT["Services"]
    LLM["Groq LLM via LangChain<br/>(one call per step, timeout + retries)"]:::store
    VEC["Qdrant hybrid search<br/>dense + BM25, RRF"]:::store
    LS["LangSmith traces"]:::store
  end

  subgraph DATA["Customer data: system of record (SQLite)"]
    DB[("customers, accounts, orders,<br/>money: payments in, refunds out,<br/>customer_transactions view,<br/>interactions + transcripts, promises (typed),<br/>events, actions ledger (incl. credits),<br/>tickets, outbox")]:::store
    KB[("knowledge/policies.md")]:::store
    TPL[("templates/emails.yaml")]:::store
  end

  subgraph MEM["Agent memory (written by Kintsugi)"]
    STM["Short-term: scratchpad for one case"]:::memory
    TR["Decision trace (audit log, never in a prompt)"]:::memory
    EPI["Episodic: one line per case, per account"]:::memory
    PRO["Procedural (later)"]:::planned
  end

  subgraph TOOLS["Action tools + guardrails"]
    T["apply_credit · issue_refund · refund_duplicate_charge ·<br/>send_replacement · create_case · escalate ·<br/>schedule_callback · record_promise<br/>tier limits, goodwill cap, no stacking, never twice"]:::code
  end

  AGT["Agent behind the rules (create_agent)<br/>6 read tools, call + time limits,<br/>structured plan → check_plan"]:::code

  UI --> RUN
  RUN --> LLM
  RUN --> VEC --> KB
  RUN --> T --> DB
  RUN -- "no row acted" --> AGT
  AGT --> LLM
  AGT -- "verified plan" --> T
  RUN --> DB
  RUN --> TPL
  RUN --> STM --> TR
  RUN --> EPI
  EPI -- next case on the account --> RUN
  RUN -.-> LS
```

## 3. What reaches the LLM (live mode)

| Prompt block | Source | Size cap |
|---|---|---|
| Past transcripts | One call per transcript to read frustration and promises (`TRANSCRIPT_PROMPT`); read once per app start | one transcript |
| The message | Signals prompt (`SIGNALS_PROMPT`) | one message |
| `Past recoveries` | Episodes: one line each with its trace ID, newest 3 within 90 days | ~100 tokens |
| Message (redacted), signals, order facts, policy, rows matched, actions already taken | Judge prompt (`JUDGE_PROMPT`) | as needed |
| Customer, order named, labels, the message; then each read tool result the agent asks for | Agent prompt (`agent_behind.AGENT_PROMPT`), only when the table can't handle the case | 6 tool calls |
| Decision trace | Audit log for staff and evals | **never in a prompt** |

## 4. Hybrid: a decision table in code, the LLM for the messy parts

| Layer | What it does | Example |
|---|---|---|
| Decision table (`rules/decision_table.yaml`, data walked by `rules.py`) | Runs every must-do action, in mock and live | Pay the $10 promise, top up to Silver $15, escalate + callback on high churn risk or on high frustration plus a broken promise (D6b), account case for a second late order |
| Tools + guardrails (code; numbers from `rules/policy.yaml`) | Limits the actions can't break | Tier limits, goodwill cap from the credit ledger, no stacking, approval queue for money above the limit |
| Agent behind the rules (`agent_behind.py`) | Only when no row acted: investigates with read tools, proposes a plan; code proves each action from records (billing, photo, a recorded failure) | Priya "charged twice for something": finds the open second charge, $39 refunded without staff; Diego's unprovable claim goes to staff |
| LLM (offline stand-ins in mock) | Reads messy input; one caution-only answer; one sentence | Root causes, churn and the customer's date from the message; frustration peak and promises from transcripts; raise priority, ask for a callback or a human review; the personal line |
| Rules-only baseline | Comparison in evals (`--prompt rules`) | Structured fields only |

The table is data: `rules/decision_table.yaml`, reviewed in pull requests like code. Conditions read the typed facts (`facts.py`) and what earlier rows did (`plan.*`); each row names one action handler (`handlers.py`) that calls the tools. The evaluator (`rules.py`) checks the table at load (unknown facts, operators or handlers fail fast) and reads it once per process. Every decision trace has a "Versions" line: prompt hash, model, `policy.yaml` hash and table hash, so a result can be tied to what produced it. Why YAML in git rather than a database table: see the [code audit](reviews/2026-12-19-code-audit.md).

### One source for the numbers

Every business number is written once, in `rules/`: tier limits, goodwill amounts, cap and window in `rules/policy.yaml`; the thresholds the table compares against at the top of `rules/decision_table.yaml`. `kintsugi/policy.py` loads both. Whether the goodwill cap counts per profile or per account on a business account is also here (`goodwill.business_account_scope`), not decided by which policy chunk was retrieved. The code enforces them, and the policy text the LLM retrieves (`knowledge/policies.md`) names them (`${goodwill.Gold}`) and is filled in when the search index is built, so the LLM reads exactly what the code enforces. `tests/test_policy.py` fails if the text types a dollar amount by hand or names a value that doesn't exist. Run settings from the environment (mode, keys, paths) are separate, in `kintsugi/settings.py`.

## 5. Customer email, tickets, lanes

- **Email**: exactly one per case, from `templates/emails.yaml`, every fact from the actions ledger ([communication.md](communication.md)). The only LLM text is one sentence; if the output guardrail fails, it is dropped and the email still goes out. In production a relay would publish each queued row to a queue for the mail service (transactional outbox).
- **Tickets**: work a person must do, with an owner and an ask ([workflow.md](workflow.md#tickets)). Posting a credit or shipping a replacement is a fulfilment request, kept apart. Next: a real ticketing system (ServiceNow) through an MCP server.
- **Lanes**: Needs human (something waits on a person), Actions created (a team has follow-up work), Waiting on customer (we asked for a photo and no team has work yet), Auto-resolved, checked in that order. Derived from the ledger, never chosen by the LLM.

## 6. Reading transcripts

- **Frustration**: one score for a whole conversation hides the angry middle behind "Hi" and "Thanks, bye", and the agent's turns are polite by design. So `transcripts.read` scores the customer's turns only, one at a time, and keeps the peak (none, mild, high) with the customer's exact words, plus the level at the first and last customer turn. Live: the LLM answers in JSON and code checks it (fixed labels; the quote must be the customer's own words). Mock: a word list with word boundaries.
- **Promises**: `promises.py` gives every promise a kind (credit, callback, conditional replacement, team follow-up), an amount or due date, and the agent's quote. Live: the LLM's promises are checked (quote in the transcript, amount in the quote) and the fixed patterns stay as a safety net.
- **Use**: frustration on its own raises the priority of the cases the table opens; frustration plus a broken promise books a callback (D6b).

## 7. Quality

- **Unit tests**: `pytest`, offline, about 692 tests in about 20 seconds; the live agent loop is tested with a scripted fake model ([testing.md](testing.md)).
- **Golden evals**: `evals.py` over `golden/cases.yaml` ([golden-cases.md](golden-cases.md)), Kintsugi vs rules-only, memory and account-policy ablations; agent metrics (routed, plan, steps, dropped, paid without staff). Mock scores only prove the code path; the LLM's value is measured live (`--messages live_tests/messages.yaml`, results in `eval-results/`).
- **CI**: GitHub Actions runs both on every pull request (`.github/workflows/tests.yml`).

## 8. Mapping to the course

| Course concept | Where it shows up |
|---|---|
| Agent fundamentals | Rules in front, agent behind: a bounded tool loop (`create_agent`) where the path is unknown, a decision table where it is known; propose, verify, execute |
| Prompt engineering | JSON signals, judge and transcript prompts, each checked by code; prompt hash in every trace |
| RAG + chunking | Policy RAG (heading chunks, hybrid search + RRF), incl. the per-profile goodwill rule for business accounts |
| Tools + guardrails + HITL | Read tools the agent chooses, action tools with limits inside, input/output guardrails, authority from records, staff approval queue |
| Short-term memory | `WorkingMemory` scratchpad for one autonomous run (one case) |
| Tracing | Decision trace with a reason per step; LangSmith in live mode |
| Long-term memory | Episodic (one line per case, per account); procedural and semantic later |
| Evals | Golden set, Kintsugi vs rules, ablations, `trace_ok` and `email_facts` checks, unit tests in CI |
