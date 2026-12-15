# Kintsugi memory design

*Squad 38 · v2 · 15 Dec 2026 (replaces the 14 Dec draft)*

Kintsugi has no chat window. A survey reply or an email arrives, the agent runs on its own, acts, and finishes. So "short-term memory" here does **not** mean "the last few chat messages". It means the agent's **working memory for one run**. This page explains the three kinds of memory Kintsugi uses, then walks through one story, in order, where each step sets up the next.

## The three types at a glance

| | Short-term memory | Decision trace | Long-term (episodic) memory |
|---|---|---|---|
| **What it is** | The scratchpad for **one run** (one case): what came in, what was looked up, what memory said, what was decided and **why**, which tools ran | That scratchpad, **saved** when the run ends | One compact line per finished case: what Kintsugi did for this customer and what it cost |
| **Lifetime** | Starts empty when the case arrives, discarded when the run ends | Kept with the case (audit) | Kept 90 days per customer |
| **Who reads it** | The agent itself, step by step during the run | Staff in the review queue, evals, us when debugging | The agent, at the start of the **next** case for the same customer |
| **In the code** | `WorkingMemory` in `kintsugi/memory.py` | `decision_trace` table, Case view → 🧭 | `episodes` table, Case view → 7 · Memory |
| **Course concept** | Short-term memory (agent state / scratchpad) | Tracing + human-in-the-loop + evals | Long-term memory: episodic |

**Rule of thumb for the demo: data is what the shop recorded; memory is what Kintsugi wrote down for itself.**
Tier, spend, orders, past chat/call/email records and open promises are **customer data**. The agent reads them with lookup tools. They are not memory, and we shouldn't call them that on a slide.

## The story: three memory types, in order

Same customer, two cases, a week apart. Marcus Lee is a Silver customer (seed data `C002`). Each step uses what the previous step produced. You can run this exact story in the app: sidebar → **📖 Run the memory story**.

```mermaid
flowchart TB
  classDef st fill:#F6EBC8,stroke:#C9A227,stroke-width:2px,color:#1C1B22
  classDef tr fill:#E2ECF9,stroke:#1D4F8A,stroke-width:2px,color:#1C1B22
  classDef ep fill:#E3F4E6,stroke:#1D6B2C,stroke-width:2px,color:#1C1B22
  classDef ev fill:#FFFFFF,stroke:#6B6B6B,stroke-width:1.5px,color:#1C1B22
  classDef hu fill:#FBE3E1,stroke:#8A1F17,stroke-width:1.5px,color:#1C1B22

  subgraph C1["CASE 1 · Marcus · shoes late, promised $10 never applied"]
    direction LR
    A1["1. Survey reply arrives<br/>score 1/5"]:::ev
    B1["2. SHORT-TERM fills up<br/>data: Silver, open $10 promise<br/>episodes: none yet<br/>signals: late, churn risk high"]:::st
    D1["3. Decides, with reasons<br/>keep $10 promise<br/>$15 late goodwill<br/>escalate: churn risk"]:::st
    T1["4. DECISION TRACE saved<br/>17 steps, each with why"]:::tr
    H1["5. Staff reads trace<br/>approves escalation"]:::hu
    E1["6. EPISODE written<br/>Marcus: 2 goodwill credits"]:::ep
    A1 --> B1 --> D1 --> T1 --> H1
    T1 --> E1
  end

  subgraph C2["CASE 2 · a week later · socks late too"]
    direction LR
    A2["7. Survey reply arrives<br/>score 2/5"]:::ev
    B2["8. SHORT-TERM starts EMPTY<br/>reads EPISODE from case 1:<br/>2 credits in 30 days"]:::st
    D2["9. Decides differently<br/>no 3rd credit, cap is 2<br/>escalate: root-cause look"]:::st
    T2["10. DECISION TRACE saved<br/>why = episodic memory"]:::tr
    V2["11. Staff + evals read it<br/>G09 passes with memory,<br/>fails with memory off"]:::hu
    A2 --> B2 --> D2 --> T2 --> V2
  end

  E1 ==>|long-term memory carries over| B2
  style C1 fill:#FFFDF8,stroke:#8A6A12
  style C2 fill:#FFFDF8,stroke:#8A6A12
```

Colour key: 🟨 short-term (inside one run) · 🟦 decision trace (saved for review) · 🟩 episodic (across cases) · 🟥 human review / evals.

### Step by step

**Case 1: short-term memory builds the decision.**

1. **Trigger.** Marcus replies to the post-delivery survey with 1/5: *"Shoes came late AND I never got the $10 credit I was promised on the phone. Thinking of shopping elsewhere."*
2. **Short-term memory fills up.** A fresh `WorkingMemory` is created for this case. Each step adds to it: input guardrail (clean), customer data lookup (Silver, $1,210 spend, one open promise "Apply $10 goodwill credit"), episodic memory read (nothing yet), signals (negative, late delivery + broken promise, churn risk high), policy retrieved (late delivery and goodwill credit).
3. **The agent decides, using the scratchpad.** Each decision is written into the scratchpad *with its reason*:
   - keep the promise: $10 credit, *why: open promise was never kept*
   - $15 late-delivery goodwill, *why: late delivery, Silver goodwill, 1 credit so far, under the cap of 2*
   - escalate + callback, *why: high churn risk*

**Case 1 ends: short-term memory becomes the decision trace.**

4. **Saved as the decision trace.** When the run ends, the scratchpad is written to the `decision_trace` table: 17 ordered steps, each with detail and, for decisions, the reason. Nothing else is needed to explain the case later.
5. **Human review.** The escalation waits in the "Needs human" lane. The reviewer doesn't have to re-investigate: the card shows *Why: open promise was never kept · high churn risk*, and the Case view shows the full trace. They approve.
6. **Episode written (long-term memory).** One compact line goes to `episodes`: *"survey on O1002: broken_promise, late_delivery → credit $10, credit $15, escalate (pending), callback"*, with `credits = 2`. The scratchpad itself is discarded; only the trace (for audit) and the episode (for next time) remain.

**Case 2: long-term memory changes the next decision.**

7. **Trigger.** A week later Marcus replies 2/5: *"My socks arrived late too. That's two late orders in a row."*
8. **Short-term memory starts empty, then reads the episode.** This is a new run, so the scratchpad knows nothing about case 1. The "Read episodic memory" step loads case 1's episode: *2 goodwill credits in the last 30 days*.
9. **A different decision.** Without memory this is an easy $15 credit, auto-resolved. With memory the cap kicks in: *no third credit; escalate so someone looks at why his deliveries keep being late*. The reply says so honestly ("this is the second late order in a row, and that's not OK").
10. **The decision trace shows memory was the reason.** Step "Decide: no more goodwill", *why: episodic memory: 2 goodwill credits already in 30 days (cap 2)*.
11. **Review and evals read the trace.** The reviewer sees exactly why no credit was given. Golden case **G09** replays this (it runs after G02 on the same database). With memory on it passes; with `python evals.py --no-memory` it fails because the agent stacks a third credit. That gap is our proof that memory matters.

## Why the decision trace matters for an autonomous agent

Because nobody watches Kintsugi while it works, the trace is how a human checks it afterwards:

- **Human review queue.** Above-limit refunds and escalations show the "why" next to Approve/Reject.
- **Evals grade the trace, not just the answer.** New check `trace_ok`: the trace was saved, it records the episodic-memory read, and every `Decide` step has a reason (`evals.py`).
- **Debugging.** When an eval fails, the trace shows which step went wrong (signals, policy, or a planner rule).
- **Live mode.** When the LLM drives the tools, the same scratchpad records which tools it called. The LangGraph `thread_id` is now the case id (`case-<event id>`), not the customer id, so one run = one thread.

## What's in the code (15 Dec)

| File | Change |
|---|---|
| `kintsugi/memory.py` (new) | `WorkingMemory` (short-term scratchpad, `note()` with `why`, `save()` → trace), `recent_episodes`, `goodwill_given`, `write_episode`, `get_trace` |
| `kintsugi/database.py` | New tables `decision_trace` and `episodes`; order `O1008` (Marcus's socks) and the two-case `STORY` |
| `kintsugi/agent.py` | `run()` builds a `WorkingMemory`, reads episodes, notes every decision with a reason, saves the trace, writes the episode. Goodwill cap rule (2 credits in 30 days). `use_memory=False` for the ablation. `run_story()` |
| `app.py` | Sidebar: memory toggle + **📖 Run the memory story**. Lanes: "Why" on pending approvals. Case view: 7 · Memory + saved decision trace table. Evals: v1 vs v2 vs v2 memory off. Data tab: `episodes`, `decision_trace` |
| `golden_dataset.py`, `evals.py` | G09 (case 2 of the story, depends on G02), `trace_ok` check, `--no-memory` flag |

Current scores (mock mode): v2 88.9% pass, v2 with memory off 77.8% (G09 fails), v1 55.6%. G08 still fails on the "cracked" lexicon gap, as before.

## Mock data

- Already enough for the story: Marcus (`C002`), his open $10 promise, the late shoes (`O1002`) and the new late socks (`O1008`).
- Episodes are **not** seeded: they are created by running cases, which is the point of the story. Use "Reset demo data" to start again.
- Next: 2 to 3 more two-case stories (for example Priya: replacement in case 1, then "it crackles again" in case 2 → refund, not a second replacement), each with a golden case pair.

## Impact on prompts (live mode)

- The live agent's input already includes `Past recoveries (episodic memory)`: the episode summaries.
- To add to the v2 system prompt: *"If past recoveries show 2 or more goodwill credits in 30 days, do not add another credit: escalate. Explain each action in one line (this becomes the decision trace)."*

## Later (not in the three-type story)

The course also names two more long-term types. We keep them out of the demo story so it stays easy to follow:

- **Semantic** (stable customer facts, for example "email only, works nights").
- **Procedural** (playbook lessons learned from staff reject notes, approved by staff).

Both would be read at the same point as episodes (step 8) and written at the same point (step 6).

## Open questions for the squad

- Goodwill cap: is "2 credits in 30 days" the right rule, or should it be a dollar total?
- Should staff see the full trace by default, or a one-line "reasoning summary" with the trace behind a click?
- Which second two-case story do we add for Demo Day?
