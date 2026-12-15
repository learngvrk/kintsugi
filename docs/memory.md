# Kintsugi memory design

> Full reference. For the short step-by-step walkthrough (Marcus, then Sara), read [memory-story.md](memory-story.md).

*Squad 38 · v3.1 · 15 Dec 2026 (replaces the 14 Dec draft) · aligned with Session 14: Long-term memory*

Kintsugi has no chat window. A survey reply or an email arrives, the agent runs on its own, acts, and finishes. So "short-term memory" here does **not** mean "the last few chat messages". It means the agent's **working memory for one run**. This page explains the memory Kintsugi uses, then walks through one story, in order, where each step sets up the next.

## At a glance

| | Short-term memory | Decision trace | Episodic memory (long-term) | Procedural memory (long-term) |
|---|---|---|---|---|
| **What it is** | The scratchpad for **one run** (one case): what came in, what was looked up, what memory said, what was decided and **why**, which tools ran | That scratchpad, **saved** when the run ends, as an **audit log** | **One line** per case worth keeping: who, problem → what was done → how it ended | **Staff-approved lessons**: how to do the job |
| **Whose** | This case | This case | One **account** (all its profiles) | **All** customers |
| **Goes into a prompt?** | Yes, during this run only | **Never.** 0 model tokens | Yes: the account's newest 3 lines, about 35 tokens each | Yes: approved lessons, about 60 tokens each |
| **Linked by** | | Trace ID `T-0001` (one per case) | Each line ends with its trace ID, so a human can pull the full log | Lesson ID `L1`, quoted in the trace when used |
| **Lifetime** | Starts empty when the case arrives, discarded when the run ends | Kept with the case (audit) | 90 days | Until staff retire it |
| **In the code** | `WorkingMemory` in `kintsugi/memory.py` | `decision_trace` table, Case view → 🧭 | `episodes` table | `lessons` table |
| **Course concept** | Short-term memory (scratchpad) | Tracing + human-in-the-loop + evals | Long-term: episodic | Long-term: procedural |

**Rule of thumb for the demo: data is what the business recorded; memory is what Kintsugi wrote down for itself.**
Tier, spend, orders, past chat/call/email records and open promises are **customer data**. The agent reads them with lookup tools. They are not memory, and we shouldn't call them that on a slide.

## Why not just a rules engine? Rules guard, the agent decides

A fair review question: couldn't rules handle case 1? Only if everything arrived as clean fields. In case 1 the key fact, the $10 credit an agent promised on the phone, exists **only in the call transcript**. There is no row in the promises table. The survey is free text too ("Thinking of shopping elsewhere").

| Case 1 (Marcus) | Rules-only baseline (`--prompt rules`) | Kintsugi agent (v2) |
|---|---|---|
| Reads | Structured fields: order status `delivered_late`, survey score 1, promise table (empty), repeat count, tier | The same, **plus** the call transcript and the survey wording |
| Unkept $10 promise | **Missed**: not in any field | Found in the transcript: *"I'll add a $10 credit"* → credit $10 |
| Churn risk ("shopping elsewhere") | **Missed** | High → escalate + callback |
| Late-delivery goodwill | $15 credit (rule R3), while the promised $10 is never paid | No extra goodwill: the promised $10, paid now, covers the lateness |
| Result | $15 credit, auto-resolved. G02 **fails** | $10 credit, escalate, callback. G02 passes |

So the design is a **hybrid**:

- **Rules are the guardrails**, in code: tier auto-approve limits, the goodwill cap, approval thresholds, output checks. The agent can't talk its way past them.
- **The agent decides within them**, from messy input: transcripts, free-text replies, how upset the person is, and what the reply should say.
- **Memory** (case 2) then changes decisions in ways neither rules nor a single run can.

Golden set, mock mode: rules only **44.4%** pass, v1 agent 55.6%, v2 agent 88.9%. In mock mode the "reading" is a pattern match standing in for the LLM; in live mode the LLM reads the transcripts.

## The story: one account, two people, in order

**Peak Performance Sports** is a large customer: one corporate account (`A-PEAK`, Silver) with several **profiles**, that is, different people buying under the same account. Case 1 comes from **Marcus Lee** (`C002`). A week later, case 2 comes from **Sara Ortiz** (`C007`), another profile on the same account. You can run this exact story in the app: sidebar → **📖 Run the memory story**.

Two long-term memories meet in case 2:

- **Episodic memory is kept per account**, so Sara's case sees what happened with Marcus (account context).
- **Procedural lesson L1** (staff-approved): *the goodwill cap counts per profile, not per account. A different person on a large account is a different part of the customer's organization, with their own frustration.* So Marcus's two credits don't block Sara's.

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

Colour key: ⬜ dashed = the channel interaction (call / chat / email) the survey is about, which is customer data · 🟨 short-term (inside one run) · 🟦 decision trace (audit log) · 🟩 episodic (per account) · 🟪 procedural (all customers, staff-approved) · 🟥 human review / evals.

### What came in, case by case

Every case starts from a real conversation on a channel. The survey reply (main trigger) is sent after that interaction, and the interaction record is read as customer data.

| | Channel interaction before the survey (customer data) | Survey reply (the trigger) |
|---|---|---|
| **Case 1** · order O1002, running shoes · **Marcus** | 📞 **Call.** Marcus: *"Shoes arrived 6 days late for my race."* Agent: *"So sorry, I'll add a $10 credit."* (never applied, and never logged as a structured promise: it exists only in this transcript) | 📝 **1/5.** *"Shoes came late AND I never got the $10 credit I was promised on the phone. Thinking of shopping elsewhere."* |
| **Case 2** · order O1008, team running socks · **Sara** (same account) | ✉️ **Email.** Sara: *"Our socks order was due on the 10th, where is it?"* Agent: *"Sorry, it's held at our depot, it should reach you in two days."* | 📝 **2/5.** *"The socks arrived late."* |

### Step by step

**Before the story: procedural memory already holds lesson L1.**
Staff reviewed earlier escalations where a second person on a big account was refused goodwill because a colleague had already received some, and that person got angrier. They approved this lesson: *"Goodwill cap counts per profile, not per account. A different person on a large account is a different part of the customer's organization with their own frustration: give their own goodwill, and flag repeated problems on the account to the team."* (In the demo it is seeded in the `lessons` table. Session 14 calls this learning step *reflection*: past cases + feedback → a workflow → staff approve → used for every customer.)

**Case 1: short-term memory builds the decision.**

1. **Trigger.** After his 📞 **call** about the late shoes (where the agent promised a $10 credit), Marcus gets the post-interaction survey and replies 1/5.
2. **Short-term memory fills up.** A fresh `WorkingMemory` is created for this case. Each step adds to it: input guardrail (clean), customer data lookup (Silver, no structured promise), **transcript read**: the call says *"I'll add a $10 credit"*, so there is an unkept promise, episodic memory for the account (nothing yet), procedural memory (lesson L1), signals (negative, late delivery + broken promise, churn risk high), policy retrieved.
3. **The agent decides, using the scratchpad.** Each decision is written into the scratchpad *with its reason*:
   - keep the promise: $10 credit, *why: promise found in the call transcript was never kept (not in any structured field)*
   - no extra late-delivery goodwill, *why: the promised $10, paid now, covers the lateness*
   - escalate + callback, *why: high churn risk*

**Case 1 ends: the run saves its trace and one memory line, then a person takes over the escalation.**

4. **Decision trace T-0001 (audit log).** The scratchpad is written to the `decision_trace` table: 18 ordered steps, each decision with its reason. It is **never put back into a prompt**, so it costs no model tokens. Writing it is a database insert of what already happened, not an extra LLM call.
5. **One line to episodic memory, filed under the account.** Following Session 14 ("the chat ends, an LLM writes one line; saved in the customer's folder, not the whole chat"), Kintsugi writes: *"Marcus, O1002: unkept promise + late delivery after call. Did: credit $10, escalate, callback. Outcome: waiting for staff. Trace T-0001."* (about 37 tokens). For a large customer, the "folder" is the account `A-PEAK`, so every profile on it will see this line. The scratchpad is discarded; the trace ID points to the full log.
6. **Staff picks up the escalation.** This is the only thing in case 1 that needs a person. Paying the $10 needed no approval (it is under the Silver auto-approve limit of $40), but `escalate` always waits for a human: it hands Marcus to a senior agent who must call him within 24 hours. The card in the "Needs human" lane shows *Why: promise found in the call transcript was never kept · high churn risk*, and the trace ID opens the full log. Staff accept it, and the callback is theirs.

**Case 2: both long-term memories shape the decision for a different person.**

7. **Trigger: another person on the same account.** A week later **Sara Ortiz**, who buys kit for the same company, 📧 **emails** to ask where the team's socks are (held at the depot). They arrive late, and she replies to the survey after that email with 2/5. She says only that. Sara and Marcus work in different places, and she has no idea a colleague had a late delivery or got a credit, so nothing in her message hints at a pattern.
   - **This is where context earns its place.** On its own, Sara's reply looks like a routine, one-off late delivery. Only the account's episodic memory shows it's the second late delivery to this company in a few weeks, which makes it more serious than case 1 and worth flagging.
8. **Short-term starts empty, then reads both memories.** Episodic: the account's newest lines, including Marcus's (about 37 tokens, not his 18-step trace): *1 goodwill credit on this account in 30 days*. Procedural: lesson L1. Sara's own count is 0.
9. **The decision uses both.**
   - **$15 credit for Sara**, *why: 0 credits so far for this profile (lesson L1: cap counts per profile)*. Without L1, Marcus's credit would hit an account-wide cap and Sara would be refused, punished for a colleague's history.
   - **Flag the account pattern**: a high-priority case "Repeated late deliveries on account A-PEAK", *why: episodic memory shows another profile got a credit recently*. Without episodic memory, Sara's case looks like a one-off.
   - The reply: *"I've added a $15 credit for the late delivery. I can also see this isn't the first late delivery to your company recently, so I've asked our team to look into deliveries to your account."* It names no colleague: the account-level pattern is shared, not Marcus's details.
10. **Decision trace T-0002** records both reasons: lesson L1 and the account episode.
11. **Evals.** Golden case **G09** replays Sara's survey after G02 (Marcus) on the same database and expects `credit + case`:
    - both memories on: **pass** (credit + account case)
    - `--no-memory` (episodic off): fail, credit only, the account pattern is missed
    - `--no-lessons` (procedural off): fail, no credit and an escalation, because the cap is counted per account

## Token budget: what reaches the model

| What | Size (story) | Sent to the model? |
|---|---|---|
| Short-term scratchpad during the run | grows step by step | Yes, during this run only |
| Decision trace (saved scratchpad) | 18 steps, about 490 tokens (case 1) | **No.** Audit log in SQLite |
| Episode (long-term) | 1 line incl. trace ID, about 37 tokens | Yes, newest 3 lines for the account |
| Lesson (procedural) | about 60 tokens each | Yes, approved lessons only |

So case 2's prompt carries about 100 tokens of memory (one episode line + one lesson) instead of about 490 for the trace. Episodes stay capped at the newest 3 lines for the account (`MAX_EPISODES_IN_PROMPT`) from the last 90 days, however many profiles the account has.

Two more rules from Session 14 keep it small:

- **Not every case is worth remembering.** An episode is written only when there was a problem or an action. Routine or positive feedback writes nothing (`worth_keeping()`).
- **Save the problem, what was done, how it ended.** That is the one-line format above.

In live mode, the class approach is to have the LLM write that line when the case ends: one small extra call, about 300 tokens in and 30 out. Mock mode uses a template, so it stays free and repeatable.

### Pulling the full log on request

Both the one-line episode and the full trace are kept permanently. Only the line is ever loaded into a prompt. The trace ID (`T-` + case number) is the bridge:

1. Staff see a memory line, for example in Sara's Case view: *"Marcus, O1002: ... Trace T-0001."*
2. They click **Open T-0001** (or paste the ID into **Open a trace by ID**).
3. The Case view opens case 1 with its full decision trace.

## Why the decision trace matters for an autonomous agent

Because nobody watches Kintsugi while it works, the trace is how a human checks it afterwards:

- **Human review queue.** Above-limit refunds and escalations show the "why" next to Approve/Reject.
- **Evals grade the trace, not just the answer.** Check `trace_ok`: the trace was saved, it records both memory reads (episodic and procedural), and every `Decide` step has a reason.
- **Debugging.** When an eval fails, the trace shows which step went wrong (signals, policy, a rule, or a lesson).
- **Live mode.** The same scratchpad records which tools the LLM called; `thread_id = case-<event id>`, so one run = one thread.

## What's in the code (15 Dec)

| File | Change |
|---|---|
| `kintsugi/memory.py` (new) | `WorkingMemory` (short-term, `note()` with `why`, `save()` → trace), `trace_id`, `recent_episodes(account)`, `episode_line`, `worth_keeping`, `goodwill_given(..., customer_id)`, `active_lessons`, `lesson_value`, `get_trace` |
| `kintsugi/database.py` | Tables `decision_trace`, `episodes` (with `account_id`, `trace_id`), `lessons`; `ACCOUNTS` + `account_of()` (Peak Performance Sports: Marcus + Sara); seed lesson L1; Sara's order `O1008` and email; the two-case `STORY` |
| `kintsugi/agent.py` | `run()` reads account episodes + lessons, notes every decision with a reason, saves the trace, writes the episode. Goodwill cap scope from lesson L1 (per profile), account-pattern case. `use_memory` / `use_lessons` ablations. `run_story()` |
| `app.py` | Sidebar: episodic and lessons toggles, **📖 Run the memory story**. Lanes: "Why" on pending approvals. Case view: **Open a trace by ID**, memory section (episodes with **Open T-xxxx**, lessons), trace table. Evals: v1 / v2 / episodic off / lessons off. Data tab: `episodes`, `lessons`, `decision_trace` |
| `golden_dataset.py`, `evals.py` | G09 = Sara (same account as G02's Marcus), `trace_ok`, `--no-memory`, `--no-lessons`, `--prompt rules` (rules-only baseline) |
| `kintsugi/agent.py` (hybrid) | `_rules_engine()` baseline (structured fields only, rules R1 to R6 noted in the trace); `promises_in_transcripts()` reads free-text transcripts for promised credits |

Current scores (mock mode): v2 88.9% pass; episodic off 77.8%; lessons off 77.8% (G09 fails each time); v1 55.6%; rules only 44.4% (misses G02's transcript promise and churn, G09's account pattern, and more). G08 still fails on the "cracked" lexicon gap, as before.

## How this maps to Session 14 (Long-term memory)

| Session 14 says | Kintsugi does |
|---|---|
| Short-term = working memory for this chat, saved by a checkpointer under a `thread_id` | Short-term = working memory for this **run**; live mode uses `thread_id = case-<id>` |
| A new chat starts empty | A new case starts with an empty scratchpad (step 8) |
| Episodic: "what happened", one line written when the chat ends, saved in the customer's folder | One line per case, filed under the **account** so all profiles of a large customer share it (step 5) |
| Not every chat is worth remembering | `worth_keeping()`: no episode for routine or positive feedback |
| Procedural: how to do the job, learned from past chats + feedback (reflection), **staff approve**, used for **all** customers | Lesson L1 (goodwill cap per profile), approved by staff, read on every run |
| Long-term memory lives in a store, outside any chat | SQLite `episodes` and `lessons` tables; LangGraph Store is the drop-in alternative |
| Semantic ("what we know") | Later, see below |

The decision trace has no slide of its own in Session 14: it is our addition for an autonomous agent, because nobody watches the run live.

## Mock data

- One large account, Peak Performance Sports (`A-PEAK`), with two profiles: Marcus (`C002`: the call where the $10 promise was made, held only in the transcript, late shoes `O1002`) and Sara (`C007`: late team socks `O1008` and her email). Every other customer is a one-profile account.
- One approved lesson, L1, seeded in `lessons`.
- Episodes are **not** seeded: running cases creates them, which is the point of the story. Use "Reset demo data" to start again.
- Next: more profile pairs, a second lesson proposed from a staff "reject" note (the reflection loop), and their golden cases.

## Later

- **Semantic memory** (stable facts, for example "Sara prefers email updates") would be read at step 8 and written at step 5, per profile.
- **Lesson proposals from staff notes** (the full reflection loop): staff reject or edit an action with a note → Kintsugi proposes a lesson → staff approve → it joins `lessons`.

## Open questions for the squad

- Is a per-profile cap of 1 goodwill credit in 30 days right, or should large accounts also have an account-wide dollar ceiling?
- Should the account-pattern case go to an account manager rather than the general queue?
- Which second story do we add for Demo Day?
