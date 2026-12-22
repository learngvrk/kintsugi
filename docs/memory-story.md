# Kintsugi memory: one story

> Short walkthrough. For the full reference (memory types, token budgets, rules vs agent, Session 14 mapping, code and evals), read [memory.md](memory.md).

*Squad 38 · 16 Dec 2026 · Markdown version of the shared "Kintsugi memory: one story" page (`docs/site/index.html`). The detailed design is in [memory.md](memory.md).*

## Short-term memory, without a chat

Kintsugi runs on its own, so its **short-term memory** is the scratchpad for one case. Saved at the end, that scratchpad is the **decision trace**: an audit log people review, never sent back to the model. Only a **one-line summary**, tagged with the trace ID, carries forward as **episodic memory** for the whole account. Business rules are not memory: they come from the **policy documents (RAG)**. One corporate account, two people, eleven steps.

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

Colour key: ⬜ dashed = the call / chat / email before the survey (customer data) · 🟨 short-term (inside one run) · 🟦 decision trace (audit log) · 🟩 episodic (per account) · ⬛ grey = policy document, retrieved with RAG (not memory) · 🟥 human review / evals.

Sara inherits one line from Marcus's case (about 34 tokens), which shows the account's pattern. The business-account policy makes the goodwill cap count per person, so she still gets her own credit. Marcus's 17-step trace stays in the audit log; the trace ID lets a person pull it.

> **Data is what the business recorded; policy is what the business decided; memory is what Kintsugi wrote down for itself.** Tier, orders, past call/chat/email records and open promises are customer data, read with lookup tools. Rules such as the goodwill cap live in `knowledge/policies.md` and are retrieved with RAG.

## Why not just rules? The LLM reads, the rules decide

In case 1, the $10 credit an agent promised on the phone exists only in the call transcript; there is no promise record. A rules-only engine reads structured fields (order status, score, promise table) and never sees it.

| | Rules only | Kintsugi |
|---|---|---|
| Reads | Status late, score 1, empty promise table | The same fields plus the transcript and survey wording |
| Misses / finds | Misses the $10 promise in the call and "shopping elsewhere" | Finds "I'll add a $10 credit" never applied; high churn risk |
| Does | $15 credit, auto-resolved | Pays the promised $10 now plus a $5 top-up (never both in full), escalate, callback |

So it's a hybrid. **The LLM reads** the transcript and the survey and turns them into checked facts; **the decision table decides** and the tools enforce tier limits, the goodwill cap and approvals. Cases the table can't handle go to a bounded agent whose proposals code checks ([design/pattern.md](design/pattern.md)). Golden set (21 cases, mock, 22 Dec): rules only 19%, Kintsugi 95%.

## Three parts at a glance (plus the policy it reads)

| | Short-term memory | Decision trace | Long-term: episodic | Policy (RAG), not memory |
|---|---|---|---|---|
| What | Scratchpad for one run: inputs, lookups, memory read, each decision and why, tools run | That scratchpad, saved when the run ends | One line per case worth keeping: problem, what was done, how it ended | The business's written rules, chunked by heading |
| Who writes it | Kintsugi, during the run | Kintsugi, at the end of the run | Kintsugi, at the end of the run | The business (people), in `knowledge/policies.md` |
| Whose / lifetime | This case; discarded when the run ends | Kept with the case (audit log) | One account, all its profiles; 90 days | Every customer, until the business changes it |
| Read by | The agent, step by step | Staff before approving, evals, debugging. Never the model: 0 tokens | The agent, next case: newest 3 lines, ~34 tokens each | The agent, when retrieved: top 3 chunks, plus the account rules for multi-profile accounts |
| ID / code | `WorkingMemory` in `memory.py` | `T-0001`, `decision_trace` table | Each line ends with its trace ID; `episodes` table | `retrieval.py` (BM25 in mock, Qdrant hybrid in live) |

## The story, step by step

**Before the story: the business has written its account rule down.** `knowledge/policies.md` has a section *"Goodwill credits on business accounts"*: the cap is 1 credit per profile per 30 days, not per account, because each person is a different part of the customer's organization with their own frustration; and if another profile on the account got goodwill recently, open a high-priority case on the account. It is policy, so it lives with the other policies and is retrieved, not remembered.

### Case 1: short-term memory builds the decision

1. **Call, then survey.** Marcus, one of several people buying for Peak Performance Sports (Silver corporate account), called: "Shoes arrived 6 days late for my race." The agent promised a $10 credit that was never applied, and never logged anywhere except the transcript. The survey after the call comes back 1/5: "Shoes came late AND I never got the $10 credit I was promised on the phone. Thinking of shopping elsewhere."
2. **Short-term memory fills.** Guardrail clean; no promise record, but reading the call transcript finds the unkept $10 promise; episodic memory for the account has nothing yet; signals say late delivery, broken promise, churn risk high; policy retrieved (late delivery, escalation, and the business-account rule because the account has two profiles).
3. **Decides, with a reason for each action.** $10 credit *(promise found in the call transcript, never kept)*, a $5 goodwill top-up *(the promised $10 counts toward the Silver late-delivery amount of $15; never both in full)*, escalate and callback *(high churn risk)*.
4. **Run ends: decision trace saved as an audit log.** The scratchpad becomes 17 ordered steps (about 440 tokens) in `decision_trace`, ID **T-0001**. It is a database log for people and evals and never goes back into a prompt.
5. **Run ends: one line written to the account's episodic memory.** "Marcus, O1002: unkept promise + late delivery after call. Did: credit $10 + $5 top-up, escalate, callback. Outcome: waiting for staff. Trace T-0001." About 34 tokens, filed under the account so every profile sees it. The scratchpad is discarded; the trace ID points to the full log.
6. **Staff picks up the callback.** The only step that needs a person. The $10 and $5 needed no approval (under the Silver limit of $40). The escalation is a queue item, not an approval: a senior agent must call Marcus within 24 hours, so the case lands in *Actions created*. Marcus's email already says $15 ($10 promised plus $5) is on his account and who will call him by when. The ticket shows the why, and the trace ID opens the full log.

### Case 2: another person on the same account; memory and policy shape the decision

7. **Email, then survey, a week later, from Sara.** Sara buys for the same company. She emailed: "Our socks order was due on the 10th, where is it?" The agent replied it was held at the depot. It arrived late, and her survey comes back 2/5: "The socks arrived late." That's all: she has no idea a colleague elsewhere in the company had a late delivery too. Only the account's memory shows the pattern, which makes this more serious than it looks.
8. **Short-term starts empty, then reads memory and retrieves policy.** The account's line from Marcus's case (about 34 tokens, not his trace) gives context. The goodwill count comes from the credit ledger. Retrieved policy "Goodwill credits on business accounts": the cap counts per person. Sara herself: 0 goodwill credits in the ledger.
9. **Decides with both.** $15 credit for Sara *(policy: her own cap, 0 used)*, plus a high-priority case on the account's repeated late deliveries *(episodic: another profile got a credit recently)*. The reply mentions the company's pattern, not her colleague.
10. **Trace T-0002 names both reasons:** the retrieved policy and the account episode.
11. **Evals.** Golden case G09 replays Sara's survey after G02 (Marcus). Both on: credit + account case, pass. Episodic off: credit only, the pattern is missed. Policy missing from the knowledge base: the cap is counted per account, so no credit and an escalation, and Sara pays for her colleague's history.

## Token budget: one line, not the trace

| In case 2's prompt | Tokens |
|---|---|
| Marcus's full trace (not used) | ~440 |
| Account episode line (memory) | ~34 |
| Business-account policy chunk (RAG, retrieved like any policy) | ~115 |

Memory stays flat as history grows: at most the newest 3 lines (about 100 tokens) from the last 90 days. As in Session 14, not every case is worth remembering: routine or positive feedback writes no episode at all. Code builds the line from a template (causes, actions, outcome are already in the ledger), so writing it costs no LLM call.

## Pulling the full log on request

Both are kept permanently: the one-line memory and the full trace. Only the line is ever loaded into a prompt. The trace ID joins them.

1. Staff see a memory line, for example in Sara's case: "Marcus, O1002: … **Trace T-0001**."
2. They click **Open T-0001** next to it, or paste the ID into **Open a trace by ID** in the Case view.
3. Marcus's case opens with its full decision trace: every step and every reason.

## Evals: memory and policy on vs off

Golden set of 21 cases, mock mode, 22 Dec. Switching off episodic memory, or removing the business-account policy, breaks G09.

| Run | Pass |
|---|---|
| Everything on | 95.2% |
| Episodic off | 90.5% |
| Account policy off | 90.5% |
| Rules only | 19.0% |

Every case is also graded on its trace (`trace_ok`): the trace was saved, it records the episodic-memory read, and every decision has a reason. G08 fails in all runs on a known lexicon gap ("cracked").

## Why the trace matters when nobody is watching

- **Review queue:** above-limit refunds and replacements show the why next to Approve and Reject. Escalations are tickets with a deadline.
- **Evals:** we grade how it decided, not only what it decided.
- **Debugging:** a failed case shows which step went wrong: signals, retrieved policy, memory or a rule.
- **Live mode:** each case is one `kintsugi_case` trace in LangSmith, with the agent's tool calls inside it when it runs.

## How it lines up with Session 14

- **A new chat starts empty** → a new case starts with an empty scratchpad.
- **The chat ends, an LLM writes one line, saved in the customer's folder** → one episode line per case, filed under the account (built by code from the ledger, not by an LLM).
- **Not every chat is worth remembering** → no episode for routine feedback.
- **The next chat loads past episodes first** → Sara's case reads the account's newest lines before deciding. For a large customer, the "customer's folder" is the account.
- **Procedural: how to do the job, learned from past chats, staff approve** → not in this story. A rule the business already knows (like the per-profile cap) is policy, so it goes in the RAG documents. Procedural memory is for what Kintsugi *learns*; see "Later" below.
- The decision trace is our addition for an autonomous agent: nobody watches the run, so people check it afterwards.

## Try it

- `streamlit run app.py`, click **Reset demo data**, then sidebar → **Run the memory story**. Open Sara's case in the Case view to see the memory read, the retrieved policy and the trace.
- Reset, switch off **Episodic memory** or **Business-account policy**, and run it again to see Sara's case change.
- `python evals.py`, `--no-memory`, `--no-account-policy`, `--prompt rules`.

## Later

- **Procedural memory, learned for real.** Staff keep approving the same kind of fix (for example, every damaged-glassware case gets an express replacement with no return). Kintsugi spots the pattern in its traces, proposes it as a workflow, staff approve it, and it is used for every customer from then on. That is something learned, not a rule the business already wrote down.
- **Semantic memory** (customer facts, per profile): read at step 8 and written at step 5.
