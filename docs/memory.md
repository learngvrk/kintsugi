# Kintsugi memory design

> Full reference. For the short step-by-step walkthrough (Marcus, then Sara), read [memory-story.md](memory-story.md).

*Squad 38 · v3.2 · 16 Dec 2026 (per-profile rule moved from procedural memory to policy/RAG) · aligned with Session 14: Long-term memory*

Kintsugi has no chat window. A survey reply or an email arrives, the agent runs on its own, acts, and finishes. So "short-term memory" here does **not** mean "the last few chat messages". It means the agent's **working memory for one run**. This page explains the memory Kintsugi uses, then walks through one story, in order, where each step sets up the next.

## At a glance

| | Short-term memory | Decision trace | Episodic memory (long-term) |
|---|---|---|---|
| **What it is** | The scratchpad for **one run** (one case): what came in, what was looked up, what memory said, what was decided and **why**, which tools ran | That scratchpad, **saved** when the run ends, as an **audit log** | **One line** per case worth keeping: who, problem → what was done → how it ended |
| **Whose** | This case | This case | One **account** (all its profiles) |
| **Goes into a prompt?** | Yes, during this run only | **Never.** 0 model tokens | Yes: the account's newest 3 lines, about 34 tokens each |
| **Linked by** | | Trace ID `T-0001` (one per case) | Each line ends with its trace ID, so a human can pull the full log |
| **Lifetime** | Starts empty when the case arrives, discarded when the run ends | Kept with the case (audit) | 90 days |
| **In the code** | `WorkingMemory` in `kintsugi/memory.py` | `decision_trace` table, Case view → 🧭 | `episodes` table |
| **Course concept** | Short-term memory (scratchpad) | Tracing + human-in-the-loop + evals | Long-term: episodic |

Procedural memory (lessons Kintsugi learns) is **not** in this story; it is under "Later". An earlier draft (v3.1) modelled the per-profile goodwill cap as a procedural lesson, but it is a rule the business already knows, not something learned, so it now lives in the policy documents and is retrieved with RAG.

**Rule of thumb for the demo: data is what the business recorded; policy is what the business decided; memory is what Kintsugi wrote down for itself.**
Tier, spend, orders, past chat/call/email records and open promises are **customer data**. The agent reads them with lookup tools. They are not memory, and we shouldn't call them that on a slide. Business rules (tier limits, the goodwill cap and how it applies to business accounts) are **policy**: written by people in `knowledge/policies.md`, chunked by heading and retrieved with RAG.

## Why not just a rules engine? Rules guard, the agent decides

A fair review question: couldn't rules handle case 1? Only if everything arrived as clean fields. In case 1 the key fact, the $10 credit an agent promised on the phone, exists **only in the call transcript**. There is no row in the promises table. The survey is free text too ("Thinking of shopping elsewhere").

| Case 1 (Marcus) | Rules-only baseline (`--prompt rules`) | Kintsugi agent (v2) |
|---|---|---|
| Reads | Structured fields: order status `delivered_late`, survey score 1, promise table (empty), repeat count, tier | The same, **plus** the call transcript and the survey wording |
| Unkept $10 promise | **Missed**: not in any field | Found in the transcript: *"I'll add a $10 credit"* → credit $10 |
| Churn risk ("shopping elsewhere") | **Missed** | High → escalate + callback |
| Late-delivery goodwill | $15 credit (rule R3), while the promised $10 is never paid | Promised $10 counts toward the Silver $15: pays $10 now plus a $5 top-up, never both in full |
| Result | $15 credit, auto-resolved. G02 **fails** | $10 credit, escalate, callback. G02 passes |

So the design is a **hybrid**:

- **Rules are the guardrails**, in code and in the policy documents: tier auto-approve limits, the goodwill cap (per profile on business accounts), approval thresholds, output checks. The agent can't talk its way past them.
- **The agent decides within them**, from messy input: transcripts, free-text replies, how upset the person is, and what the reply should say.
- **Memory** (case 2) then changes decisions in ways neither rules nor a single run can.

Golden set, mock mode: rules only **44.4%** pass, v1 agent 55.6%, v2 agent 88.9%. In mock mode the "reading" is a pattern match standing in for the LLM; in live mode the LLM reads the transcripts.

## The story: one account, two people, in order

**Peak Performance Sports** is a large customer: one corporate account (`A-PEAK`, Silver) with several **profiles**, that is, different people buying under the same account. Case 1 comes from **Marcus Lee** (`C002`). A week later, case 2 comes from **Sara Ortiz** (`C007`), another profile on the same account. You can run this exact story in the app: sidebar → **📖 Run the memory story**.

Memory and policy meet in case 2:

- **Episodic memory is kept per account**, so Sara's case sees what happened with Marcus (account context).
- **Policy "Goodwill credits on business accounts"** (in `knowledge/policies.md`, retrieved with RAG): *the goodwill cap is 1 credit per profile per 30 days, not per account. Each person is a different part of the customer's organization, with their own frustration.* So Marcus's credit doesn't block Sara's.

```mermaid
flowchart TB
  classDef st fill:#F6EBC8,stroke:#C9A227,stroke-width:2px,color:#1C1B22
  classDef tr fill:#E2ECF9,stroke:#1D4F8A,stroke-width:2px,color:#1C1B22
  classDef ep fill:#E3F4E6,stroke:#1D6B2C,stroke-width:2px,color:#1C1B22
  classDef kb fill:#F3F3F3,stroke:#444444,stroke-width:2px,color:#1C1B22
  classDef ev fill:#FFFFFF,stroke:#6B6B6B,stroke-width:1.5px,color:#1C1B22
  classDef hu fill:#FBE3E1,stroke:#8A1F17,stroke-width:1.5px,color:#1C1B22
  classDef cv fill:#F1EFEA,stroke:#6B6B6B,stroke-width:1.5px,stroke-dasharray:4 3,color:#1C1B22

  P1["POLICY (RAG) · knowledge/policies.md<br/>“Goodwill credits on business accounts”:<br/>cap = 1 credit per PROFILE per 30 days;<br/>another person = another part of the organization"]:::kb

  subgraph C1["CASE 1 · account Peak Performance Sports · profile: Marcus · shoes late, $10 promise not kept"]
    direction LR
    Q1["📞 Earlier CALL (customer data)<br/>Marcus: “shoes arrived 6 days late<br/>for my race”<br/>Agent: “I'll add a $10 credit”"]:::cv
    A1["1. 📝 Survey reply after the call<br/>score 1/5<br/>“Shoes came late AND I never got<br/>the $10 credit I was promised”"]:::ev
    B1["2. SHORT-TERM fills up<br/>no promise record, but the CALL<br/>TRANSCRIPT says $10 was promised<br/>policy retrieved · churn risk high"]:::st
    R1["Rules-only baseline (for contrast)<br/>sees: status late, score 1<br/>misses the $10 promise + churn<br/>→ $15 credit only"]:::cv
    D1["3. Decides, with reasons<br/>pay the promised $10 now<br/>+ $5 top-up to Silver $15<br/>escalate: churn risk"]:::st
    T1["4. Run ends: DECISION TRACE T-0001<br/>audit log, 17 steps + why<br/>for staff + evals only<br/>never sent to the model"]:::tr
    E1["5. Run ends: EPISODE for the ACCOUNT<br/>one line, ~34 tokens<br/>“Marcus, O1002: unkept promise + late<br/>delivery. Did: $10 credit,<br/>escalate. Trace T-0001.”"]:::ep
    H1["6. Staff picks up the escalation<br/>reads the why; a senior agent<br/>calls Marcus within 24h"]:::hu
    Q1 -.->|survey sent after call| A1
    A1 --> B1 --> D1 --> T1 --> E1 --> H1
    A1 -.-> R1
  end

  subgraph C2["CASE 2 · same account, another profile: Sara · team socks late"]
    direction LR
    Q2["✉️ Earlier EMAIL (customer data)<br/>Sara: “our socks order was due<br/>on the 10th, where is it?”<br/>Agent: “held at our depot, two days”"]:::cv
    A2["7. 📝 Sara's survey reply<br/>after the email · score 2/5<br/>“The socks arrived late.”<br/>(she knows nothing about Marcus)"]:::ev
    B2["8. SHORT-TERM starts EMPTY<br/>reads the ACCOUNT's line (Marcus:<br/>1 credit) + retrieves the policy<br/>Sara herself: 0 credits"]:::st
    D2["9. Decides<br/>$15 credit for Sara (policy)<br/>+ flag the account's repeated<br/>late deliveries (episodic)"]:::st
    T2["10. DECISION TRACE T-0002<br/>why = policy + account episode"]:::tr
    V2["11. Evals G09<br/>passes with both;<br/>fails if episodic memory<br/>or the policy is missing"]:::hu
    Q2 -.->|survey sent after email| A2
    A2 --> B2 --> D2 --> T2 --> V2
  end

  E1 ==>|account context carries over| B2
  P1 -.->|retrieved| B1
  P1 ==>|lets Sara get her own credit| B2
  style C1 fill:#FFFDF8,stroke:#8A6A12
  style C2 fill:#FFFDF8,stroke:#8A6A12
```

Colour key: ⬜ dashed = the channel interaction (call / chat / email) the survey is about, which is customer data · 🟨 short-term (inside one run) · 🟦 decision trace (audit log) · 🟩 episodic (per account) · ⬛ grey = policy document, retrieved with RAG (not memory) · 🟥 human review / evals.

### What came in, case by case

Every case starts from a real conversation on a channel. The survey reply (main trigger) is sent after that interaction, and the interaction record is read as customer data.

| | Channel interaction before the survey (customer data) | Survey reply (the trigger) |
|---|---|---|
| **Case 1** · order O1002, running shoes · **Marcus** | 📞 **Call.** Marcus: *"Shoes arrived 6 days late for my race."* Agent: *"So sorry, I'll add a $10 credit."* (never applied, and never logged as a structured promise: it exists only in this transcript) | 📝 **1/5.** *"Shoes came late AND I never got the $10 credit I was promised on the phone. Thinking of shopping elsewhere."* |
| **Case 2** · order O1008, team running socks · **Sara** (same account) | ✉️ **Email.** Sara: *"Our socks order was due on the 10th, where is it?"* Agent: *"Sorry, it's held at our depot, it should reach you in two days."* | 📝 **2/5.** *"The socks arrived late."* |

### Step by step

**Before the story: the business has written its account rule down.**
`knowledge/policies.md` has a section *"Goodwill credits on business accounts"*: the goodwill cap is 1 credit per profile per 30 days, not per account, because each person is a different part of the customer's organization with their own frustration; and if another profile on the account got goodwill in the last 30 days, open a high-priority case so the team checks deliveries to that account. When a customer's account has more than one profile, Kintsugi retrieves this section along with the usual top 3 policy chunks, and the trace cites it.

**Case 1: short-term memory builds the decision.**

1. **Trigger.** After his 📞 **call** about the late shoes (where the agent promised a $10 credit), Marcus gets the post-interaction survey and replies 1/5.
2. **Short-term memory fills up.** A fresh `WorkingMemory` is created for this case. Each step adds to it: input guardrail (clean), customer data lookup (Silver, no structured promise), **transcript read**: the call says *"I'll add a $10 credit"*, so there is an unkept promise, episodic memory for the account (nothing yet), signals (negative, late delivery + broken promise, churn risk high), policy retrieved with RAG (late delivery, escalation, and the business-account rule, because `A-PEAK` has two profiles).
3. **The agent decides, using the scratchpad.** Each decision is written into the scratchpad *with its reason*:
   - keep the promise: $10 credit, *why: promise found in the call transcript was never kept (not in any structured field)*
   - $5 goodwill top-up, *why: the promised $10 counts toward the Silver late-delivery amount of $15, so only the difference is added (never both in full)*
   - escalate + callback, *why: high churn risk*

**Case 1 ends: the run saves its trace and one memory line, then a person takes over the escalation.**

4. **Decision trace T-0001 (audit log).** The scratchpad is written to the `decision_trace` table: 17 ordered steps, each decision with its reason. It is **never put back into a prompt**, so it costs no model tokens. Writing it is a database insert of what already happened, not an extra LLM call.
5. **One line to episodic memory, filed under the account.** Following Session 14 ("the chat ends, an LLM writes one line; saved in the customer's folder, not the whole chat"), Kintsugi writes: *"Marcus, O1002: unkept promise + late delivery after call. Did: credit $10 + $5 top-up, escalate, callback. Outcome: waiting for staff. Trace T-0001."* (about 34 tokens). For a large customer, the "folder" is the account `A-PEAK`, so every profile on it will see this line. The scratchpad is discarded; the trace ID points to the full log.
6. **Staff picks up the escalation.** This is the only thing in case 1 that needs a person. Paying the $10 and the $5 top-up needed no approval (it is under the Silver auto-approve limit of $40), but `escalate` always waits for a human: it hands Marcus to a senior agent who must call him within 24 hours. The card in the "Needs human" lane shows *Why: promise found in the call transcript was never kept · high churn risk*, and the trace ID opens the full log. Staff accept it, and the callback is theirs.

**Case 2: episodic memory and retrieved policy shape the decision for a different person.**

7. **Trigger: another person on the same account.** A week later **Sara Ortiz**, who buys kit for the same company, 📧 **emails** to ask where the team's socks are (held at the depot). They arrive late, and she replies to the survey after that email with 2/5. She says only that. Sara and Marcus work in different places, and she has no idea a colleague had a late delivery or got a credit, so nothing in her message hints at a pattern.
   - **This is where context earns its place.** On its own, Sara's reply looks like a routine, one-off late delivery. Only the account's episodic memory shows it's the second late delivery to this company in a few weeks, which makes it more serious than case 1 and worth flagging.
8. **Short-term starts empty, then reads memory and retrieves policy.** Episodic: the account's newest lines, including Marcus's (about 34 tokens, not his 17-step trace): *Marcus got a credit recently* (context only). The goodwill count itself comes from the credit ledger in the database, not from memory. Policy (RAG): "Goodwill credits on business accounts", the cap counts per profile. Sara's own count in the ledger is 0.
9. **The decision uses both.**
   - **$15 credit for Sara**, *why: 0 credits so far for this profile (policy 'Goodwill credits on business accounts': cap counts per profile)*. Without that policy, Marcus's credit would hit an account-wide cap and Sara would be refused, punished for a colleague's history.
   - **Flag the account pattern**: a high-priority case "Repeated late deliveries on account A-PEAK", *why: episodic memory shows another profile got a credit recently*. Without episodic memory, Sara's case looks like a one-off.
   - The reply: *"I've added a $15 credit for the late delivery. I can also see this isn't the first late delivery to your company recently, so I've asked our team to look into deliveries to your account."* It names no colleague: the account-level pattern is shared, not Marcus's details.
10. **Decision trace T-0002** records both reasons: the retrieved policy and the account episode.
11. **Evals.** Golden case **G09** replays Sara's survey after G02 (Marcus) on the same database and expects `credit + case`:
    - everything on: **pass** (credit + account case)
    - `--no-memory` (episodic off): fail, credit only, the account pattern is missed
    - `--no-account-policy` (the business-account policy is not in the knowledge base): fail, no credit and an escalation, because the cap is counted per account

## Token budget: what reaches the model

| What | Size (story) | Sent to the model? |
|---|---|---|
| Short-term scratchpad during the run | grows step by step | Yes, during this run only |
| Decision trace (saved scratchpad) | 17 steps, about 440 tokens (case 1) | **No.** Audit log in SQLite |
| Episode (long-term) | 1 line incl. trace ID, about 34 tokens | Yes, newest 3 lines for the account |
| Policy chunk (RAG, not memory) | business-account rule about 115 tokens | Yes, when retrieved (top 3 chunks, plus the account rule for multi-profile accounts) |

So case 2's prompt carries about 34 tokens of memory (one episode line) instead of about 440 for the trace. The policy chunk is retrieved like any other policy. Episodes stay capped at the newest 3 lines for the account (`MAX_EPISODES_IN_PROMPT`) from the last 90 days, however many profiles the account has.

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
- **Evals grade the trace, not just the answer.** Check `trace_ok`: the trace was saved, it records the episodic-memory read, and every `Decide` step has a reason.
- **Debugging.** When an eval fails, the trace shows which step went wrong (signals, retrieved policy, memory, or a rule).
- **Live mode.** The same scratchpad records which tools the LLM called; `thread_id = case-<event id>`, so one run = one thread.

## What's in the code (16 Dec)

| File | Change |
|---|---|
| `kintsugi/memory.py` (new) | `WorkingMemory` (short-term, `note()` with `why`, `save()` → trace), `trace_id`, `recent_episodes(account)`, `episode_line`, `worth_keeping`, `goodwill_in_episodes(...)` (context only; the cap is counted from the credit ledger), `get_trace` |
| `kintsugi/database.py` | Tables `decision_trace`, `episodes` (with `account_id`, `trace_id`); `ACCOUNTS` + `account_of()` + `profile_count()` (Peak Performance Sports: Marcus + Sara); the old `lessons` table is dropped; Sara's order `O1008` and email; the two-case `STORY` |
| `kintsugi/agent.py` | `run()` reads account episodes, retrieves policy (plus the account rule for multi-profile accounts), notes every decision with a reason, saves the trace, writes the episode. Goodwill cap scope from the retrieved policy (per profile), account-pattern case. `use_memory` / `use_account_policy` ablations. `run_story()` |
| `app.py` | Sidebar: episodic memory and business-account policy toggles, **📖 Run the memory story**. Lanes: "Why" on pending approvals. Case view: **Open a trace by ID**, memory section (episodes with **Open T-xxxx**), trace table. Evals: rules / v1 / v2 / episodic off / account policy off. Data tab: `episodes`, `decision_trace` |
| `golden_dataset.py`, `evals.py` | G09 = Sara (same account as G02's Marcus), `trace_ok`, `--no-memory`, `--no-account-policy`, `--prompt rules` (rules-only baseline) |
| `knowledge/policies.md` | New section "Goodwill credits on business accounts" (cap per profile, account-pattern case) |
| `kintsugi/agent.py` (hybrid) | `_rules_engine()` baseline (structured fields only, rules R1 to R6 noted in the trace); `promises_in_transcripts()` reads free-text transcripts for promised credits |

Current scores (mock mode): v2 88.9% pass; episodic off 77.8%; account policy off 77.8% (G09 fails each time); v1 55.6%; rules only 44.4% (misses G02's transcript promise and churn, G09's account pattern, and more). G08 still fails on the "cracked" lexicon gap, as before.

## How this maps to Session 14 (Long-term memory)

| Session 14 says | Kintsugi does |
|---|---|
| Short-term = working memory for this chat, saved by a checkpointer under a `thread_id` | Short-term = working memory for this **run**; live mode uses `thread_id = case-<id>` |
| A new chat starts empty | A new case starts with an empty scratchpad (step 8) |
| Episodic: "what happened", one line written when the chat ends, saved in the customer's folder | One line per case, filed under the **account** so all profiles of a large customer share it (step 5) |
| Not every chat is worth remembering | `worth_keeping()`: no episode for routine or positive feedback |
| Procedural: how to do the job, learned from past chats + feedback (reflection), **staff approve**, used for **all** customers | Not in this story. A rule the business already knows (goodwill cap per profile) is policy, so it goes in the RAG documents. Procedural memory is for what Kintsugi learns: see Later |
| Long-term memory lives in a store, outside any chat | SQLite `episodes` table; LangGraph Store is the drop-in alternative |
| Semantic ("what we know") | Later, see below |

The decision trace has no slide of its own in Session 14: it is our addition for an autonomous agent, because nobody watches the run live.

## Mock data

- One large account, Peak Performance Sports (`A-PEAK`), with two profiles: Marcus (`C002`: the call where the $10 promise was made, held only in the transcript, late shoes `O1002`) and Sara (`C007`: late team socks `O1008` and her email). Every other customer is a one-profile account.
- The business-account rule is a section in `knowledge/policies.md`, not seeded memory.
- Episodes are **not** seeded: running cases creates them, which is the point of the story. Use "Reset demo data" to start again.
- Next: more profile pairs and their golden cases.

## Later

- **Semantic memory** (stable facts, for example "Sara prefers email updates") would be read at step 8 and written at step 5, per profile.
- **Procedural memory, learned for real** (Session 14's reflection loop): staff keep approving the same kind of fix, for example every damaged-glassware case gets an express replacement with no return. Kintsugi spots the pattern in its traces, proposes it as a workflow, staff approve it, and it is used for every customer from then on. That is learned, not a rule the business already wrote down.

## Open questions for the squad

- Is a per-profile cap of 1 goodwill credit in 30 days right, or should large accounts also have an account-wide dollar ceiling?
- Should the account-pattern case go to an account manager rather than the general queue?
- Which second story do we add for Demo Day?
