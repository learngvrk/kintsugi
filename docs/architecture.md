# Kintsugi architecture

*Squad 38 · detailed view · 14 Dec 2026*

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
    FU["Customer follow-up<br/>reply on same case"]:::planned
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
    GATE["Limit gate<br/>tier limits"]:::built
    AQ["Staff approval queue<br/>approve / reject + note"]:::built
    GO["Output guardrail<br/>only executed amounts"]:::built
    LANE["Lanes<br/>auto-resolved · actions · needs human"]:::built
  end

  subgraph DATA["6 · Customer data (system of record, NOT memory)"]
    DB[("SQLite<br/>customers, orders, interactions,<br/>promises, cases, actions, events")]:::data
    KB[("knowledge/policies.md")]:::data
  end

  subgraph MEM["7 · Agent memory (written by Kintsugi)"]
    STM["Short-term<br/>checkpointer per case thread<br/>summary + last 4 messages"]:::memplanned
    EPI["Episodic<br/>past recoveries + outcomes"]:::memplanned
    SEM["Semantic<br/>customer facts + preferences"]:::memplanned
    PRO["Procedural<br/>staff-approved playbook lessons"]:::memplanned
  end

  subgraph QA["8 · Quality"]
    TR["Trace per case"]:::built
    EV["Evals: golden set, v1 vs v2,<br/>memory on vs off"]:::built
  end

  SV --> SIM
  EM --> SIM
  FU -.-> SIM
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

  STM <-.-> AG
  S2 <-.-> EPI
  S2 <-.-> SEM
  PRO -.-> S4
  LANE -. write episode + facts .-> EPI
  LANE -.-> SEM
  AQ -. note → proposed lesson .-> PRO

  AG --> TR
  TR --> EV
```

## 2. One case, end to end (where memory is read and written)

```mermaid
sequenceDiagram
  autonumber
  participant C as Customer
  participant K as Kintsugi agent
  participant CP as Checkpointer (short-term)
  participant DB as SQLite (customer data)
  participant LTM as Long-term memory
  participant P as Policy RAG
  participant S as Staff

  C->>K: Survey reply 1/5 "late again"
  K->>CP: load case thread (new thread)
  K->>DB: tier, order, interactions, promises
  K->>LTM: episodes (90 days), facts, lessons
  LTM-->>K: 2 goodwill credits in 30 days, email-only, lesson L1
  K->>P: search "late delivery goodwill"
  P-->>K: Compensation policy chunk
  K->>K: decide: no 3rd credit, escalate, email update (not call)
  K->>DB: escalate (pending approval), create case
  K->>CP: save step (paused for approval)
  S->>DB: approve + note
  DB-->>K: resume from checkpoint
  K->>C: reply that matches what was actually done
  K->>LTM: write episode, update facts
  S-->>LTM: approve proposed lesson (if any)
  C->>K: follow-up "thanks, when will it ship?"
  K->>CP: load same thread: knows what was promised
```

## 3. What each memory layer needs in the prompt

| Prompt block | Source | Size cap |
|---|---|---|
| `CASE THREAD` | Checkpointer: running summary + last 4 messages | ~600 tokens |
| `PAST RECOVERIES` | Episodes, last 3 within 90 days | 3 lines |
| `CUSTOMER FACTS` | Active facts, newest first | 5 facts |
| `PLAYBOOK LESSONS` | Approved lessons | 10 lessons |
| Customer context (not memory) | Lookup tools | as today |

## 4. Mapping to the course

| Course concept | Where it shows up |
|---|---|
| Agent fundamentals | LLM + instructions + tools + memory in the agent loop |
| Prompt engineering | v1 vs v2 system prompt, JSON signals, memory block, write-side prompts |
| RAG + chunking | Policy RAG (heading chunks, hybrid search + RRF) |
| Tools + guardrails + HITL | Lookup/action tools, limit gate, staff approval, input/output guardrails |
| Short-term memory | Checkpointer per case thread, summary + last few messages, approval resume |
| Long-term memory | Episodic (past recoveries), semantic (customer facts), procedural (lessons) |
| Evals | Golden set, v1 vs v2, memory on vs off, repeated runs, traces |
