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
    STM["Short-term<br/>WorkingMemory scratchpad<br/>for one run (one case)"]:::memory
    TR["Decision trace<br/>scratchpad saved per case<br/>steps + why"]:::memory
    EPI["Long-term: episodic<br/>one episode per case<br/>goodwill cap"]:::memory
    SEM["Semantic (later)<br/>customer facts"]:::memplanned
    PRO["Procedural (later)<br/>staff-approved lessons"]:::memplanned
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
  S2 <-.-> SEM
  PRO -.-> S4
```

## 2. Two cases in order (where each memory type is read and written)

The full walkthrough is in [memory.md](memory.md#the-story-three-memory-types-in-order).

```mermaid
sequenceDiagram
  autonumber
  participant C as Customer (Marcus)
  participant K as Kintsugi run
  participant WM as Short-term (scratchpad)
  participant DB as Customer data
  participant TR as Decision trace
  participant EP as Episodic memory
  participant S as Staff / evals

  Note over C,S: Case 1
  C->>K: Survey 1/5 "shoes late, $10 never applied"
  K->>WM: new empty scratchpad
  K->>DB: tier, order, open promises
  K->>EP: read episodes
  EP-->>K: none yet
  K->>WM: note decisions + why ($10 promise, $15 goodwill, escalate)
  K->>TR: run ends: save scratchpad
  K->>EP: write episode (2 credits)
  S->>TR: read why, approve escalation
  Note over C,S: Case 2, a week later
  C->>K: Survey 2/5 "socks late too"
  K->>WM: new empty scratchpad
  K->>EP: read episodes
  EP-->>K: 2 goodwill credits in 30 days
  K->>WM: note: no 3rd credit, escalate (why: episodic memory)
  K->>TR: save scratchpad
  S->>TR: review + eval G09 grades the trace
```

## 3. What each memory layer gives the prompt (live mode)

| Prompt block | Source | Size cap |
|---|---|---|
| Working state for this run | Short-term scratchpad (the agent's own messages + tool results in this run's thread, `thread_id = case-<id>`) | one run |
| `Past recoveries` | Episodes, last 90 days | 3 lines |
| Customer context (not memory) | Lookup tools | as today |
| Customer facts, playbook lessons | Semantic / procedural (later) | not built |

## 4. Mapping to the course

| Course concept | Where it shows up |
|---|---|
| Agent fundamentals | LLM + instructions + tools + memory in the agent loop |
| Prompt engineering | v1 vs v2 system prompt, JSON signals, memory block, write-side prompts |
| RAG + chunking | Policy RAG (heading chunks, hybrid search + RRF) |
| Tools + guardrails + HITL | Lookup/action tools, limit gate, staff approval, input/output guardrails |
| Short-term memory | `WorkingMemory` scratchpad for one autonomous run (one case) |
| Tracing / HITL | Decision trace: the scratchpad saved with a reason per decision, shown to staff before approval |
| Long-term memory | Episodic (past recoveries, goodwill cap); semantic and procedural later |
| Evals | Golden set, v1 vs v2, memory on vs off (G09), `trace_ok` check on every case, repeated runs |
