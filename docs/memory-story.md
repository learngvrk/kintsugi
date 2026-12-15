# Kintsugi memory: one story

> Short walkthrough. For the full reference (memory types, token budgets, rules vs agent, Session 14 mapping, code and evals), read [memory.md](memory.md).

*Squad 38 · 15 Dec 2026 · Markdown version of the shared "Kintsugi memory: one story" page (`docs/site/index.html`). The detailed design is in [memory.md](memory.md).*

## Short-term memory, without a chat

Kintsugi runs on its own, so its **short-term memory** is the scratchpad for one case. Saved at the end, that scratchpad is the **decision trace**: an audit log people review, never sent back to the model. Only a **one-line summary**, tagged with the trace ID, carries forward as **episodic memory** for the whole account, and **staff-approved lessons** (procedural memory) apply to every case. One corporate account, two people, eleven steps.

```mermaid
flowchart TB
  classDef st fill:#F6EBC8,stroke:#C9A227,stroke-width:2px,color:#1C1B22
  classDef tr fill:#E2ECF9,stroke:#1D4F8A,stroke-width:2px,color:#1C1B22
  classDef ep fill:#E3F4E6,stroke:#1D6B2C,stroke-width:2px,color:#1C1B22
  classDef pr fill:#EDE4F7,stroke:#5B3A8C,stroke-width:2px,color:#1C1B22
  classDef ev fill:#FFFFFF,stroke:#6B6B6B,stroke-width:1.5px,color:#1C1B22
  classDef hu fill:#FBE3E1,stroke:#8A1F17,stroke-width:1.5px,color:#1C1B22
  classDef cv fill:#F1EFEA,stroke:#6B6B6B,stroke-width:1.5px,stroke-dasharray:4 3,color:#1C1B22

  L1["PROCEDURAL MEMORY · lesson L1, staff-approved<br/>goodwill cap counts per PROFILE, not per account:<br/>another person = another part of the customer's organization"]:::pr

  subgraph C1["CASE 1 · account Peak Performance Sports · profile: Marcus · shoes late, $10 promise not kept"]
    direction LR
    Q1["📞 Earlier CALL (customer data)<br/>Marcus: “shoes arrived 6 days late<br/>for my race”<br/>Agent: “I'll add a $10 credit”"]:::cv
    A1["1. 📝 Survey reply after the call<br/>score 1/5<br/>“Shoes came late AND I never got<br/>the $10 credit I was promised”"]:::ev
    B1["2. SHORT-TERM fills up<br/>no promise record, but the CALL<br/>TRANSCRIPT says $10 was promised<br/>lesson L1 · churn risk high"]:::st
    R1["Rules-only baseline (for contrast)<br/>sees: status late, score 1<br/>misses the $10 promise + churn<br/>→ $15 credit only"]:::cv
    D1["3. Decides, with reasons<br/>pay the promised $10 now<br/>no extra goodwill on top<br/>escalate: churn risk"]:::st
    T1["4. Run ends: DECISION TRACE T-0001<br/>audit log, 18 steps + why<br/>for staff + evals only<br/>never sent to the model"]:::tr
    H1["6. Staff picks up the escalation<br/>reads the why; a senior agent<br/>calls Marcus within 24h"]:::hu
    E1["5. Run ends: EPISODE for the ACCOUNT<br/>one line, ~37 tokens<br/>“Marcus, O1002: unkept promise + late<br/>delivery. Did: $10 credit,<br/>escalate. Trace T-0001.”"]:::ep
    Q1 -.->|survey sent after call| A1
    A1 --> B1 --> D1 --> T1 --> E1 --> H1
    A1 -.-> R1
  end

  subgraph C2["CASE 2 · same account, another profile: Sara · team socks late"]
    direction LR
    Q2["✉️ Earlier EMAIL (customer data)<br/>Sara: “our socks order was due<br/>on the 10th, where is it?”<br/>Agent: “held at our depot, two days”"]:::cv
    A2["7. 📝 Sara's survey reply<br/>after the email · score 2/5<br/>“The socks arrived late.”<br/>(she knows nothing about Marcus)"]:::ev
    B2["8. SHORT-TERM starts EMPTY<br/>reads the ACCOUNT's line (Marcus:<br/>1 credit) + lesson L1<br/>Sara herself: 0 credits"]:::st
    D2["9. Decides<br/>$15 credit for Sara (L1)<br/>+ flag the account's repeated<br/>late deliveries (episodic)"]:::st
    T2["10. DECISION TRACE T-0002<br/>why = L1 + account episode"]:::tr
    V2["11. Evals G09<br/>passes with both memories;<br/>fails if either is off"]:::hu
    Q2 -.->|survey sent after email| A2
    A2 --> B2 --> D2 --> T2 --> V2
  end

  E1 ==>|account context carries over| B2
  L1 -.->|read every run| B1
  L1 ==>|lets Sara get her own credit| B2
  style C1 fill:#FFFDF8,stroke:#8A6A12
  style C2 fill:#FFFDF8,stroke:#8A6A12
```

Colour key: ⬜ dashed = the call / chat / email before the survey (customer data) · 🟨 short-term (inside one run) · 🟦 decision trace (audit log) · 🟩 episodic (per account) · 🟪 procedural (staff-approved lessons) · 🟥 human review / evals.

Sara inherits one line from Marcus's case (about 37 tokens), which shows the account's pattern. Lesson L1 makes the goodwill cap count per person, so she still gets her own credit. Marcus's 18-step trace stays in the audit log; the trace ID lets a person pull it.

> **Data is what the business recorded; memory is what Kintsugi wrote down for itself.** Tier, orders, past call/chat/email records and open promises are customer data, read with lookup tools.

## Why not just rules? Rules guard, the agent decides

In case 1, the $10 credit an agent promised on the phone exists only in the call transcript; there is no promise record. A rules-only engine reads structured fields (order status, score, promise table) and never sees it.

| | Rules only | Kintsugi agent |
|---|---|---|
| Reads | Status late, score 1, empty promise table | The same fields plus the transcript and survey wording |
| Misses / finds | Misses the $10 promise in the call and "shopping elsewhere" | Finds "I'll add a $10 credit" never applied; high churn risk |
| Does | $15 credit, auto-resolved | Pays the promised $10 now (no extra goodwill on top), escalate, callback |

So it's a hybrid. **Rules are the guardrails** in code: tier limits, the goodwill cap, approval thresholds, output checks. **The agent decides within them** from messy input. Golden set: rules only 44.4%, agent 88.9%.

## Four parts at a glance

| | Short-term memory | Decision trace | Long-term: episodic | Long-term: procedural |
|---|---|---|---|---|
| What | Scratchpad for one run: inputs, lookups, memory read, each decision and why, tools run | That scratchpad, saved when the run ends | One line per case worth keeping: problem, what was done, how it ended | Staff-approved lessons: how to do the job |
| Whose / lifetime | This case; discarded when the run ends | Kept with the case (audit log) | One account, all its profiles; 90 days | Every customer |
| Read by | The agent, step by step | Staff before approving, evals, debugging. Never the model: 0 tokens | The agent, next case: newest 3 lines, ~37 tokens each | The agent, every run (L1: goodwill cap counts per profile) |
| ID / code | `WorkingMemory` in `memory.py` | `T-0001`, `decision_trace` table | Each line ends with its trace ID; `episodes` table | `lessons` table |

## The story, step by step

**Before the story: procedural memory holds lesson L1.** Staff reviewed earlier cases where a second person on a big account was refused goodwill because a colleague had already had some, and got angrier. They approved: *"Goodwill cap counts per profile, not per account. A different person is a different part of the customer's organization, with their own frustration: give their own goodwill, and flag repeated problems on the account."* In the demo this lesson is seeded.

### Case 1: short-term memory builds the decision

1. **Call, then survey.** Marcus, one of several people buying for Peak Performance Sports (Silver corporate account), called: "Shoes arrived 6 days late for my race." The agent promised a $10 credit that was never applied, and never logged anywhere except the transcript. The survey after the call comes back 1/5: "Shoes came late AND I never got the $10 credit I was promised on the phone. Thinking of shopping elsewhere."
2. **Short-term memory fills.** Guardrail clean; no promise record, but reading the call transcript finds the unkept $10 promise; episodic memory for the account has nothing yet; procedural memory gives lesson L1; signals say late delivery, broken promise, churn risk high; policy retrieved.
3. **Decides, with a reason for each action.** $10 credit *(promise found in the call transcript, never kept)*, no extra goodwill *(the promised $10, paid now, covers the lateness)*, escalate and callback *(high churn risk)*.
4. **Run ends: decision trace saved as an audit log.** The scratchpad becomes 18 ordered steps (about 490 tokens) in `decision_trace`, ID **T-0001**. It is a database log for people and evals and never goes back into a prompt.
5. **Run ends: one line written to the account's episodic memory.** "Marcus, O1002: unkept promise + late delivery after call. Did: credit $10, escalate, callback. Outcome: waiting for staff. Trace T-0001." About 37 tokens, filed under the account so every profile sees it. The scratchpad is discarded; the trace ID points to the full log.
6. **Staff picks up the escalation.** The only step that needs a person. The $10 needed no approval (under the Silver limit of $40), but an escalation always waits for a human: a senior agent must call Marcus within 24 hours. The card shows the why, and the trace ID opens the full log.

### Case 2: another person on the same account; both long-term memories shape the decision

7. **Email, then survey, a week later, from Sara.** Sara buys for the same company. She emailed: "Our socks order was due on the 10th, where is it?" The agent replied it was held at the depot. It arrived late, and her survey comes back 2/5: "The socks arrived late." That's all: she has no idea a colleague elsewhere in the company had a late delivery too. Only the account's memory shows the pattern, which makes this more serious than it looks.
8. **Short-term starts empty, then reads both memories.** The account's line from Marcus's case (about 37 tokens, not his trace): 1 goodwill credit on the account. Lesson L1: the cap counts per person. Sara herself: 0 credits.
9. **Decides with both.** $15 credit for Sara *(lesson L1: her own cap, 0 used)*, plus a high-priority case on the account's repeated late deliveries *(episodic: another profile got a credit recently)*. The reply mentions the company's pattern, not her colleague.
10. **Trace T-0002 names both reasons:** lesson L1 and the account episode.
11. **Evals.** Golden case G09 replays Sara's survey after G02 (Marcus). Both memories on: credit + account case, pass. Episodic off: credit only, the pattern is missed. Lessons off: no credit and an escalation, Sara pays for her colleague's history.

## Token budget: one line and one lesson, not the trace

| Memory in case 2's prompt | Tokens |
|---|---|
| Marcus's full trace (not used) | ~490 |
| Account episode line | ~37 |
| Lesson L1 | ~60 |

It stays flat as history grows: at most the newest 3 lines (about 110 tokens) from the last 90 days. As in Session 14, not every case is worth remembering: routine or positive feedback writes no episode at all. In live mode an LLM writes the line when the case ends: one small call, about 300 tokens in and 30 out.

## Pulling the full log on request

Both are kept permanently: the one-line memory and the full trace. Only the line is ever loaded into a prompt. The trace ID joins them.

1. Staff see a memory line, for example in Sara's case: "Marcus, O1002: … **Trace T-0001**."
2. They click **Open T-0001** next to it, or paste the ID into **Open a trace by ID** in the Case view.
3. Marcus's case opens with its full decision trace: every step and every reason.

## Evals: memory on vs off

Golden set of 9 cases, mock mode. Switching off either long-term memory breaks G09.

| Run | Pass |
|---|---|
| v2, both memories on | 88.9% |
| v2, episodic off | 77.8% |
| v2, lessons off | 77.8% |
| v1 agent baseline | 55.6% |
| Rules only | 44.4% |

Every case is also graded on its trace (`trace_ok`): the trace was saved, it records both memory reads, and every decision has a reason. G08 fails in all runs on a known lexicon gap ("cracked").

## Why the trace matters when nobody is watching

- **Review queue:** above-limit refunds and escalations show the why next to Approve and Reject.
- **Evals:** we grade how it decided, not only what it decided.
- **Debugging:** a failed case shows which step went wrong: signals, policy, a rule or a lesson.
- **Live mode:** one run is one LangGraph thread (`thread_id = case id`), so the LLM's tool calls land in the same trace.

## How it lines up with Session 14

- **A new chat starts empty** → a new case starts with an empty scratchpad.
- **The chat ends, an LLM writes one line, saved in the customer's folder** → one episode line per case, filed under the account.
- **Not every chat is worth remembering** → no episode for routine feedback.
- **The next chat loads past episodes first** → Sara's case reads the account's newest lines before deciding. For a large customer, the "customer's folder" is the account.
- **Procedural: how to do the job, learned from past chats, staff approve, used for all customers** → lesson L1, read on every run.
- The decision trace is our addition for an autonomous agent: nobody watches the run, so people check it afterwards.

## Try it

- `streamlit run app.py`, click **Reset demo data**, then sidebar → **Run the memory story**. Open Sara's case in the Case view to see the memory reads and the trace.
- Reset, switch off **Episodic memory** or **Procedural memory (lessons)**, and run it again to see Sara's case change.
- `python evals.py`, `--no-memory`, `--no-lessons`, `--prompt rules`.

Semantic memory (customer facts) is left for later. It would be read at step 8 and written at step 5, per profile.

*Open point: lesson L1 may belong in the policy document (RAG) rather than procedural memory, since it is a business rule, not something learned. Pending the squad's decision.*
