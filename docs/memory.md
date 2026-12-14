# Kintsugi memory design

*Squad 38 · draft for team review · 14 Dec 2026*

This answers the questions from the 13 Dec squad call: where does Kintsugi really use memory, where is it just reading customer data, what mock data do we need, and how does it change our prompts and evals.

## TL;DR

Kintsugi uses **five kinds of state**. Only four of them are "memory" in the course's sense. The fifth is plain customer data, and we should call it that.

| Layer | What it holds | Written by | Lifetime | Course concept |
|---|---|---|---|---|
| **Customer data** (system of record) | Tier, lifetime spend, orders and delivery status, chat/call/email records, open promises, cases, actions | The shop's systems (our SQLite seed + tools) | Permanent | *Not memory.* Tools + data |
| **Short-term memory** | The messages of one case thread: survey reply, Kintsugi's reply, customer follow-ups, tool calls, staff approval pause | LangGraph checkpointer, automatically | One case thread | Short-term memory (checkpointer, summary + last few messages) |
| **Episodic memory** | What Kintsugi did for this customer before and how it turned out ("12 Nov: $15 late-delivery credit, survey after recovery 4/5") | Kintsugi, after every case | Long (we keep 12 months) | Long-term: episodic |
| **Semantic memory** | Stable facts and preferences learned from conversations ("email only, works nights", "prefers store credit over refunds") | Kintsugi, an extraction step after every case | Long, until contradicted | Long-term: semantic |
| **Procedural memory** | Playbook lessons learned from staff decisions ("goodwill credit only if delay > 3 days") | Proposed by Kintsugi from staff reject/edit notes, approved by staff | Long, versioned | Long-term: procedural |

The rule of thumb we can say in the demo: **data is what the shop recorded; memory is what the agent wrote down for itself.** If a human or another system wrote it, it's data, and the agent reads it with a lookup tool. If Kintsugi wrote it (or the checkpointer wrote it for Kintsugi) so that a later step or a later case behaves better, it's memory.

## Honest check: what the scaffold does today

- `build_context()` in `agent.py` reads customer, order, interactions, repeat-contact count and open promises. **All of that is customer data, not memory.** Repeat-contact count is a SQL count. Open promises is a table of commitments staff made. That's fine and it's most of the value, but we shouldn't label it "memory" on a slide.
- The live path creates `InMemorySaver()` **inside** `_live_agent`, so a new empty checkpointer is built on every run. Using `thread_id = customer id` means nothing is actually remembered between runs. **Short-term memory is effectively off today.**
- There is no episodic, semantic or procedural memory yet. The deck's "Customer memory: profile summary + last few interactions" box is the target, not what's built.
- The architecture diagram's "last few interactions" mixes two things: the raw interaction records (data) and the agent's own past recoveries (episodic memory). The new diagram splits them.

## Use cases, layer by layer

Each scenario below uses customers already in the seed data, so it can be shown in the Streamlit demo. Each one also says what goes wrong **without** that memory, which is what makes it a good eval case.

### 1. Customer data (lookups, not memory)

Used on every case, by the lookup tools:

- **Tier + lifetime spend** set the auto-approve limits (Gold refund $200, Silver $75, Bronze $25) and the tone.
- **Order + delivery status** decide refund vs replacement vs carrier trace.
- **Interaction records** (the chat/call/email the survey is about) tell the agent what was said and promised.
- **Open promises** ("Apply $10 goodwill credit", "Supervisor callback within 24h") get kept first.
- **Repeat-contact count** triggers escalation at 2+.

Demo: Tom Becker's espresso machine (G03). Everything Kintsugi needs is in the DB. This is the "agent reads context with tools" story, and we should keep calling it that.

### 2. Short-term memory (one case thread)

**Thread id = case id**, not customer id. A case thread starts with the survey reply or email and contains every turn after it.

**Scenario A: the customer replies to Kintsugi's reply (multi-turn).**
Priya (Gold) says the headphones still crackle. Kintsugi ships an express replacement and replies. An hour later Priya answers: *"Actually I'd rather have a refund, I've lost trust in this model."*
- With short-term memory: Kintsugi sees it already shipped a replacement, so it converts it to a refund ($249, above the Gold refund limit, so it goes to staff approval) and cancels the replacement. Reply: "I've cancelled the replacement and asked for a full refund."
- Without: it treats the follow-up as a new case and issues a refund **and** leaves the replacement in place. Double compensation.

**Scenario B: staff approval pause and resume (human in the loop).**
Tom's $649 refund is above the Gold limit. In the target design the agent **pauses** at the tool call (LangGraph interrupt), staff approve in the app, and the agent **resumes from the checkpoint** and sends a reply that can truthfully say "your refund is on its way". Today the reply is drafted before the decision and has to hedge ("a senior teammate will approve"). A pause and resume needs a checkpointer, so this is a real, visible use of short-term memory.

**Scenario C: long email thread (summary + last few messages).**
Elena's broken mugs turn into a 6-message email thread. We keep a running summary plus the last 4 messages in the prompt (course pattern), so the prompt stays small and the agent still knows the replacement was already sent.

### 3. Episodic memory (what happened in past cases)

After each case Kintsugi writes one **episode**: date, customer, trigger, root cause, actions + amounts, who approved, and the outcome (later survey score, or whether the customer came back on the same issue). Before acting it reads that customer's last few episodes (90 days).

**Scenario: goodwill stacking.**
Marcus (Silver) got the promised $10 credit + $15 late-delivery goodwill on 14 Dec. On 2 Jan he sends another survey: late again.
- With episodic memory: Kintsugi sees two goodwill credits in 30 days, so it doesn't stack a third automatically. It escalates with a summary ("third late delivery, two credits already given") and the reply acknowledges the pattern: "This is the second time in a few weeks, and that's not OK."
- Without: another $15 credit and a generic apology. Gaming risk, and the customer feels unheard.

**Scenario: learn what worked.**
Episode shows Aisha rejected a store credit last time (survey after recovery 1/5, "I don't want credit, I want my jacket"). Next time Kintsugi leads with the fix, not a credit.

Why this is episodic and not just the interaction table: the interaction table is what the customer said to staff. An episode is Kintsugi's own record of its decision and its result, written in a compact form it can reuse.

### 4. Semantic memory (facts and preferences)

After each case an extraction step pulls **stable** facts from the message and transcript into a `customer_facts` store: fact, source (event id), date, confidence.

**Scenario: contact preference.**
Aisha's earlier email: *"Please don't call me, I work night shifts. Email only."* Stored as `contact_preference = email_only`.
- With semantic memory: on the delayed jacket, Kintsugi opens the carrier trace and promises an **email** update instead of booking a phone callback.
- Without: it books a callback. The customer is annoyed again by the recovery itself.

**Other good facts:** prefers store credit over refunds; uses the shoes for race training (so lateness matters more); has a trip on a known date (urgency).

**Not semantic memory:** tier, spend, email address. Those are customer data. Also **never** store payment details, health or other sensitive data; the input guardrail redacts them before extraction.

### 5. Procedural memory (how Kintsugi should act)

When staff reject or edit an action they add a short note. Kintsugi proposes a **lesson** from the note; a staff member approves it; approved lessons are added to the system prompt (and to the mock planner's rules) on the next run.

**Scenario: staff correct goodwill.**
Staff reject a $15 late-delivery credit on an order that was one day late, with the note "policy: goodwill only for delays over 3 days". Kintsugi proposes the lesson, staff approve it. Next one-day-late survey: no credit, a warm apology and the tracking facts instead.
- Without: the same rejected action keeps landing in the approval queue.

Our v1 → v2 prompt change is also procedural knowledge, but it was written by us, not learned. The lesson loop is the part that makes it agent memory. Lessons need human approval so the agent can't teach itself to be more generous.

## Mock data we need

| Layer | Table / store | Seed rows to add | Notes |
|---|---|---|---|
| Customer data | `customers`, `orders`, `interactions`, `promises` (exist) | +6 customers, +10 orders, +12 interactions; add `orders.days_late` | Some transcripts must *contain* preferences ("email only") so extraction has something to find |
| Short-term | `events.thread_id` (= case id) + LangGraph SQLite checkpointer | 4 follow-up scripts (Priya refund switch, Elena 6-message thread, Tom approval resume, one off-topic follow-up) | Follow-ups added to `SIM_POOL` with a parent event |
| Episodic | new `episodes` table | ~12 past episodes across 6 customers: Marcus 2 credits in 30 days, Aisha rejected credit, Priya 1 smooth replacement | Columns: customer_id, event_id, date, root_cause, actions_json, total_value, approved_by, outcome_score, reopened |
| Semantic | new `customer_facts` table | ~8 facts (Aisha email-only, Marcus race training, Priya prefers credit), 1 stale fact that a new message contradicts | Columns: customer_id, key, value, source_event, created_at, confidence, active |
| Procedural | new `lessons` table + `actions.staff_note` | 2 approved lessons, 1 pending lesson, 3 rejected actions with notes | Columns: id, text, source_action, status (proposed/approved/retired), approved_by, created_at |

Rule for all of it: synthetic, no real names or numbers, each row tied to a golden case that needs it.

## Impact on prompts

1. **v2 system prompt gets a `# Memory` section** with four labelled blocks, filled in per case:
   - `CASE THREAD`: summary + last 4 messages (short-term)
   - `PAST RECOVERIES`: last 3 episodes in 90 days (episodic)
   - `CUSTOMER FACTS`: active facts with dates (semantic)
   - `PLAYBOOK LESSONS`: approved lessons (procedural)
2. **Rules for using memory**, added to `# Task`:
   - Policy and tier limits always win over memory.
   - The current message wins over an older fact (if Aisha now asks for a call, call her and update the fact).
   - Don't stack goodwill: if past recoveries show 2+ goodwill credits in 30 days, escalate instead.
   - Use memory to shape the reply, but don't recite it ("I see from our records that you work night shifts" is creepy).
3. **New small prompts** for the write side (each with JSON output, so they're testable):
   - `FACT_EXTRACTION_PROMPT`: return only stable preferences/facts, with confidence; ignore one-off emotions; never payment or sensitive data.
   - `EPISODE_SUMMARY_PROMPT`: one line, what we did and why.
   - `LESSON_PROMPT`: turn a staff note into one general, checkable rule.
4. Mock mode mirrors this with rules, as it does today for v2.

## Impact on evals

- **Memory fixtures in the golden set.** Each case can carry `memory: {episodes: [...], facts: [...], lessons: [...], thread: [...]}` that is loaded before the run, so cases are repeatable.
- **Ablation: memory on vs off.** Run the memory cases twice. The score gap is our proof that memory matters (good for the "eval quality" points on the update form).
- **New code checks:**
  - No double compensation in a thread (refund + replacement for the same order).
  - Goodwill cap respected given episodes.
  - Contact preference respected (no `callback` action for an email-only customer).
  - Approved lesson applied (rejected pattern not repeated).
  - Reply doesn't recite stored facts verbatim.
  - Current message overrides a stale fact.
- **Write-side evals:** fact extraction precision/recall on ~10 labelled transcripts; no PII written to memory (card numbers, emails) as a hard check; episodes written for 100% of processed cases.
- **Suggested new golden cases:** G09 Priya refund switch (short-term), G10 Tom resume after approval (short-term + HITL), G11 Marcus third late delivery (episodic), G12 Aisha email-only (semantic), G13 one-day-late after lesson (procedural), G14 Aisha now asks for a call (stale fact).

## Proposed code changes (not made yet)

Nothing in the agent code has been changed. These are proposals for the squad to pick up:

1. **`agent.py`, short-term memory:** build the agent and checkpointer once, not per run; switch to `SqliteSaver` (package `langgraph-checkpoint-sqlite`) so threads survive Streamlit reruns; use `thread_id = case id`; add the course's summary + last-N trimming (LangChain v1 `SummarizationMiddleware`, check against the course's version).
2. **`agent.py`, HITL resume:** pause above-limit money tools with an interrupt and resume after `tools.decide()`, so the final reply reflects the staff decision.
3. **New `kintsugi/memory.py`:** `load_memory(customer_id)` → `{episodes, facts, lessons}`; `write_episode(event, result)`; `extract_facts(text)` (mock: keyword rules, live: LLM); `propose_lesson(action, note)`. Plain SQLite tables keep it visible in the Data tab; LangGraph's `Store` is the course-aligned alternative if we want the "official" API.
4. **`database.py`:** new tables `episodes`, `customer_facts`, `lessons`; `events.thread_id`; `actions.staff_note`; seed rows from the table above.
5. **`agent.run()`:** read memory into the context before planning; write episode + facts after `finish_event`. Mock planner gets three new rules: goodwill cap, contact preference, lessons.
6. **`prompts.py`:** `# Memory` section and the three write-side prompts.
7. **`app.py`:** a Memory panel in the Case view (four blocks, colour-coded), a "Memory on/off" toggle for the ablation, and a "Lessons" list with Approve/Retire.
8. **`evals.py` / `golden_dataset.py`:** fixtures, ablation flag, the new checks and G09 to G14.

## Open questions for the squad

- Do we show all four memory types in the demo, or go deep on two (short-term + episodic) and show the other two as smaller cards?
- Keep memory in plain SQLite tables (easy to show) or use LangGraph Store (closer to the course)?
- Should Kintsugi ever change a fact without staff seeing it? (Proposal: facts yes, lessons no.)
