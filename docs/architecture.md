# Kintsugi architecture

*Squad 38 · detailed view · updated 15 Dec 2026*

Kintsugi reads a post-interaction survey reply (main trigger) or an inbound email (second trigger), gathers context with tools, decides a recovery action within tier limits, and replies. Above-limit actions wait for staff. This page shows every component, which ones are **customer data** and which are **agent memory** (see [memory.md](memory.md) for the why).

Legend: solid boxes are in the scaffold today; dashed boxes are planned.

## 1. Components

```mermaid
flowchart TB
  classDef built fill:#FFFDF8,stroke:#8A6A12,stroke-width:1.5px,color:#1C1B22
  classDef planned fill:#FFFFFF,stroke:#8A6A12,stroke-width:1.5px,stroke-dasharray:5 4,color:#4A4652
  classDef memory fill:#F6EBC8,stroke:#C9A227,stroke-width:2px,color:#1C1B22
  classDef memplanned fill:#FBF4DF,stroke:#C9A227,stroke-width:2px,stroke-dasharray:5 4,color:#1C1B22
  classDef data fill:#E8EEF6,stroke:#4A6A8A,stroke-width:1.5px,color:#1C1B22

  subgraph CH["1 · Channels"]
    SV["Survey reply<br/>main trigger"]:::built
    EM["Inbound email<br/>2nd trigger"]:::built
  end

  subgraph IN["2 · Intake"]
    SIM["Simulator / webhook<br/>events table"]:::built
    RG["Rules gate<br/>easy 4-5/5 → template"]:::planned
    GI["Input guardrail<br/>PII redact, injection block"]:::built
  end

  subgraph AG["3 · Agent loop (mock planner today, LangChain create_agent on Groq when live)"]
    direction LR
    S1["Signals → JSON<br/>sentiment, cause, wants,<br/>urgency, churn"]:::built
    S2["Gather context<br/>lookup tools + memory read"]:::built
    S3["Retrieve policy<br/>RAG"]:::built
    S4["Decide + act<br/>action tools"]:::built
    S5["Draft reply"]:::built
    S1 --> S2 --> S3 --> S4 --> S5
  end

  subgraph TL["4 · Tools"]
    LT["Lookup tools (read)<br/>customer, order, interactions,<br/>promises, repeat count"]:::built
    RAG["Policy RAG<br/>heading chunks, BM25 (mock)<br/>Qdrant hybrid + RRF (live)"]:::built
    AT["Action tools (write)<br/>refund, replace, credit,<br/>case, escalate, callback"]:::built
  end

  subgraph CT["5 · Control"]
    GATE["Limit gate<br/>tier limits + goodwill cap"]:::built
    AQ["Staff approval queue<br/>approve / reject + note"]:::built
    GO["Output guardrail<br/>only executed amounts"]:::built
    LANE["Lanes<br/>auto-resolved · actions · needs human"]:::built
  end

  subgraph DATA["6 · Customer data (system of record, NOT memory)"]
    DB[("SQLite<br/>customers, orders, interactions,<br/>promises, cases, actions, events")]:::data
    KB[("knowledge/policies.md<br/>incl. goodwill credits on<br/>business accounts (per profile)")]:::data
  end

  subgraph MEM["7 · Agent memory (written by Kintsugi)"]
    STM["Short-term<br/>WorkingMemory scratchpad<br/>for one run (one case)"]:::memory
    TR["Decision trace T-xxxx (audit log)<br/>scratchpad saved per case<br/>never sent to the model"]:::memory
    EPI["Long-term: episodic<br/>one line per case + trace ID<br/>kept per account, newest 3 read"]:::memory
    SEM["Semantic (later)<br/>customer facts"]:::memplanned
    PRO["Procedural (later)<br/>workflows learned from<br/>staff decisions"]:::memplanned
  end

  subgraph QA["8 · Quality"]
    EV["Evals: golden set, v1 vs v2,<br/>memory on vs off"]:::built
  end

  SV --> SIM
  EM --> SIM
  SIM --> RG --> GI --> S1
  S2 <--> LT
  S3 <--> RAG
  S4 --> AT
  LT --> DB
  RAG --> KB
  AT --> GATE
  GATE -- within limit --> DB
  GATE -- above limit --> AQ
  AQ -- decision --> DB
  S5 --> GO --> LANE

  STM <--> AG
  LANE -- run ends: save --> TR
  TR --> AQ
  TR --> EV
  LANE -- write episode --> EPI
  EPI -- next case reads --> S2
  EPI -. trace ID: human pulls full log .-> TR
  S2 <-.-> SEM
  PRO -.-> S2
```

## 2. Two cases in order (where each memory type is read and written)

The full walkthrough is in [memory.md](memory.md#the-story-one-account-two-people-in-order).

```mermaid
sequenceDiagram
  autonumber
  participant C as Account A-PEAK (Marcus, then Sara)
  participant K as Kintsugi run
  participant WM as Short-term (scratchpad)
  participant DB as Customer data
  participant TR as Decision trace
  participant EP as Episodic memory (per account)
  participant KB as Policy (RAG)
  participant S as Staff / evals

  Note over C,S: Case 1
  C->>K: Marcus: survey 1/5 "shoes late, $10 never applied"
  K->>WM: new empty scratchpad
  K->>DB: tier, order, call transcript (no promise record)
  K->>K: read transcript: "I'll add a $10 credit" (rules-only baseline misses this)
  K->>EP: read episodes
  EP-->>K: none yet
  K->>KB: retrieve policy (account has 2 profiles: account rule too)
  KB-->>K: late delivery, escalation, goodwill cap per profile
  K->>WM: note decisions + why ($10 promise from transcript, $5 top-up to Silver $15, escalate)
  K->>TR: run ends: save scratchpad (audit log, never sent to the model)
  K->>EP: write ONE line (~34 tokens) ending "Trace T-0001"
  S->>TR: read why, approve escalation
  S->>TR: later: follow T-0001 from a memory line to the full log
  Note over C,S: Case 2, a week later, another profile on the same account
  C->>K: Sara (same account): survey 2/5 "The socks arrived late."
  K->>WM: new empty scratchpad
  K->>EP: read the ACCOUNT's episodes
  EP-->>K: Marcus's case 1 line (context only)
  K->>DB: goodwill credits in the ledger for Sara (0)
  K->>KB: retrieve policy
  KB-->>K: "Goodwill credits on business accounts": cap per profile (Sara: 0)
  K->>WM: note: $15 credit for Sara (why: policy) + flag account pattern (why: episode)
  K->>TR: save scratchpad
  S->>TR: review + eval G09 grades the trace
```

## 3. What each memory layer gives the prompt (live mode)

| Prompt block | Source | Size cap |
|---|---|---|
| Working state for this run | Short-term scratchpad (the agent's own messages + tool results in this run's thread, `thread_id = case-<id>`) | one run |
| `Past recoveries` | Episodes: one line each (ends with its trace ID), newest 3 within 90 days | ~100 tokens max |
| Decision trace | Audit log for staff and evals | **never in a prompt** |
| Customer context (not memory) | Lookup tools | as today |
| `Policy` (not memory) | RAG over knowledge/policies.md: top 3 chunks, plus the business-account rule for multi-profile accounts | ~115 tokens per chunk |
| Learned workflows | Procedural (later) | not built |
| Customer facts | Semantic (later) | not built |

## 4. Hybrid: rules guard, the agent decides

| Layer | What it does | Example |
|---|---|---|
| Rules (code + policy docs) | Guardrails the agent can't override | Tier limits, goodwill cap (number in `config.py`, checked inside the `apply_credit` tool so it holds in mock and live; per profile on business accounts, from RAG), approval queue, output check |
| Agent (LLM; mock pattern-matcher offline) | Decides within the rules from messy input | Finds the $10 promise in a call transcript, reads churn risk in free text, writes the reply |
| Rules-only baseline | Comparison in evals (`--prompt rules`) | Structured fields only: 44.4% vs agent 88.9% |

## 4b. Customer email for every case (outbox)

Whatever the lane, each case ends with exactly one email to the customer, queued in the `outbox` table in the same database as the actions:

| Email | When | Body |
|---|---|---|
| `resolution` | Auto-resolved or Actions created | The agent's reply |
| `update` | Needs human, with a reply that passed the output check | The agent's reply: what was done, and what staff will do next |
| `acknowledgement` | No usable reply: blocked message, failed output check, or live error | A fixed message: received, the service centre is processing the request. It never repeats the customer's text |
| `follow_up` | Staff approve or reject a pending refund, credit or replacement | The decision, so the first email's promise is closed |

The `one_email` eval check grades this. In production a relay would publish each queued row to a queue (SQS or Kafka) for the mail service, which is the transactional outbox pattern: the email is written in the same transaction as the action, so neither is lost.

## 4c. Internal service tickets

Each case can open tickets for the internal teams, shown on the **🎫 Tickets** page (stored in the `cases` table with `team` and `source`):

| Opened by | Example | Team |
|---|---|---|
| The agent (`create_case`) | Carrier trace, repeated late deliveries on an account | Routed by wording, or the team the agent names |
| An escalation | Senior agent review | Customer Care |
| Routing in code, after the agent acts | Post a $10 credit, ship a replacement | Order to Cash, Logistics |
| Routing in code, from the root cause | Late delivery root cause, damaged item, promise not kept | Logistics, Quality, Customer Care |

Routing tickets are not agent decisions, so they don't change the lane. A pending refund opens its Order to Cash ticket only when staff approve it. Next step: create the tickets in a real ticketing system (a free ServiceNow developer instance) through an MCP server.

## 5. Mapping to the course

| Course concept | Where it shows up |
|---|---|
| Agent fundamentals | LLM + instructions + tools + memory in the agent loop |
| Prompt engineering | v1 vs v2 system prompt, JSON signals, memory block, write-side prompts |
| RAG + chunking | Policy RAG (heading chunks, hybrid search + RRF), incl. the per-profile goodwill rule for business accounts |
| Hybrid rules + agent | Rules as guardrails, agent decides within them; rules-only baseline in evals |
| Tools + guardrails + HITL | Lookup/action tools, limit gate, staff approval, input/output guardrails |
| Short-term memory | `WorkingMemory` scratchpad for one autonomous run (one case) |
| Tracing / HITL | Decision trace: the scratchpad saved with a reason per decision, shown to staff before approval |
| Long-term memory | Episodic (one line per case, per account); procedural (learned workflows) and semantic later |
| Evals | Golden set, v1 vs v2, episodic off and account-policy off ablations (G09), `trace_ok` check on every case, repeated runs |
