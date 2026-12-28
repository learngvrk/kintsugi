# 🏺 Kintsugi: the customer recovery agent
*Broken experiences, repaired stronger.* Squad 38 capstone.

Kintsugi reads post-interaction survey replies (main trigger) and inbound emails (second trigger), pulls the
customer's tier, orders, payments, past chat/call/email records and open promises, retrieves policy, and **acts**:
refund / replace / credit within tier limits, create a case, escalate with a summary, schedule a callback.

**Rules in front, agent behind:** a decision table handles the known cases; what it can't handle goes to a bounded
agent that chooses its own read tools and proposes a plan, which code checks. **Who can approve what:** records
prove it, the tools check the limit, staff handle the rest. Anything unproven or above the tier limit lands in a
staff approval queue. The pattern, and how you would build it from scratch: [docs/design/pattern.md](docs/design/pattern.md).

## Run it
Kintsugi runs **live by default** (Groq LLM, Qdrant, LangSmith). Mock mode runs only when you ask for it at launch.
```bash
git clone https://github.com/learngvrk/kintsugi.git && cd kintsugi
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                    # then add your keys, see "Going live" below
streamlit run app.py                                    # live
streamlit run app.py mock                               # offline mock mode, no keys needed
```
Opens at http://localhost:8501. The badge (top right) shows the mode. `mock` swaps in rule-based stand-ins for
the LLM and a local BM25 search for Qdrant, with the same interfaces. The mode is fixed when the app starts.

**Live never falls back to mock.** If a live call fails (Groq error, Qdrant down, missing key), the case goes to the
Needs human lane with the error in its decision trace, and any action that already ran stays visible.

### 2-minute demo script
1. Sidebar → **⚡ Simulate + run all 8** (or **🎲 Simulate customers**, then **▶️ Run Kintsugi**).
2. **Inbox & lanes**: three lanes, Auto-resolved / Actions created / Needs human. Approve or Reject Tom's $649 refund
   (Gold limit is $200, so the tool gate sent it to a human).
3. **Open case →**, then the **Case view** tab: message → signals → context (repeat contacts, broken promises)
   → retrieved policy → actions → reply draft → output guardrail, plus the step-by-step trace.
4. Show the prompt-injection email: the card number is redacted, the injection is noted, and the $500 demand is ignored (no rule matches, so it goes to a person).
5. **Evals** tab → **Run evals** (golden set, code checks). One case fails
   ("cracked" is not in the mock sentiment lexicon): a real eval finding to talk about.
6. Sidebar → **📖 Run the memory story**: one corporate account, two people. Marcus's case 1 writes a one-line episode
   for the account; Sara's case 2 (another profile on the same account) reads it and retrieves the policy
   "Goodwill credits on business accounts" (cap counts per profile): Sara gets her own credit and the account's repeated late deliveries get flagged. Compare the two **decision traces** in the Case view.
   See [docs/memory.md](docs/memory.md) for the step-by-step story and diagram.
7. **📨 Customer side** tab → the **Agent ·** scenarios (they run with the agent behind the rules on): Priya's duplicate charge is refunded without staff because the billing records prove it; Diego's "charged twice" goes to staff because they don't.
8. **📨 Customer side** → **✍️ Custom message** to try your own text (tick "Run with the agent behind the rules on" to include the agent). You can also write your own past calls, chats and emails there and save the whole use case ([how](docs/live-testing.md#write-your-own-interactions)).

CLI evals: `python evals.py mock` (the golden set was written for mock; drop `mock` to run them live), `python evals.py --messages live_tests/messages.yaml` (the squad's own messages, live; add `--runs 3` to check the agent is consistent, mind Groq's free-tier limits), `python evals.py --no-memory` or `--no-account-policy` (ablations), `python evals.py --prompt rules` (rules-only baseline).

## Try it live (for the squad)

The mock scores only prove the code path: the mock "LLM" was written together with the golden set. We need the live
agent on messages none of us tuned it for. Please:

1. **Set it up** (about 15 minutes): clone, `pip install -r requirements.txt`, `cp .env.example .env`, add a free
   Groq key (https://console.groq.com/keys), then `python scripts/check_live.py`.
2. **Try a few messages** in the app (`streamlit run app.py`, badge must say LIVE): **📨 Customer side → ✍️ Custom
   message**, then look at the case in **🔎 Case view**.
3. **Add 3 messages** of your own to [`live_tests/messages.yaml`](live_tests/messages.yaml) (an ordinary complaint
   written the way people write, one where the right answer isn't obvious, one adversarial) and run
   `python evals.py --messages live_tests/messages.yaml`. Commit the results file it writes to `eval-results/`.
4. **Give feedback**: one thing it did that a real agent wouldn't, one email you wouldn't send, and anything in the
   app you couldn't follow.

Step by step, with the customer and order list and how we review the results (open and axial coding):
[docs/live-testing.md](docs/live-testing.md).

## Tests

```
pip install -r requirements-dev.txt
pytest                                   # ~692 tests (most are email combinations), offline, about 20 seconds
pytest --cov=kintsugi --cov-report=term-missing
```

Tests always run in mock mode (`tests/conftest.py` sets `KINTSUGI_MODE=mock` and turns LangSmith tracing off), each on
its own temporary database, at a fixed "now" (`kintsugi/clock.py`), so they never touch `data/kintsugi.db`, never call
Groq and give the same result on any day. `tests/test_golden.py` runs the golden set end to end, one test per case;
known gaps are listed there as strict expected failures. GitHub Actions runs the tests and the mock golden evals on
every pull request (`.github/workflows/tests.yml`). More in [docs/testing.md](docs/testing.md).

## Design walkthrough

Cases the decision table can't handle can go to a bounded agent instead of straight to staff: set `KINTSUGI_AGENT=on` in `.env` (off by default). See [docs/design/agent-behind.md](docs/design/agent-behind.md) and, for who may approve money, [docs/design/authority.md](docs/design/authority.md).

**Start with [docs/design/pattern.md](docs/design/pattern.md)**: the design pattern in one picture, its seven principles, and how you would build Kintsugi from scratch.

[docs/design/](docs/design/README.md): when a case reaches a tool, the tool contracts, what takes a case to each tool, and [every golden case as a flow diagram](docs/design/case-flows.md) generated from a real run (CI checks it is current).

## Layout (mirrors the course's ShopEasy returns agent)
| File | What it does | Course topic |
|---|---|---|
| `kintsugi/database.py` | SQLite schema (incl. the actions ledger, money in `payments`, money out `refunds`, and the `customer_transactions` view) + synthetic seed data + simulator | tools/data |
| `knowledge/policies.md` | Policy knowledge base (incl. goodwill credits on business accounts) | RAG |
| `kintsugi/retrieval.py` | Heading-based chunking; BM25 (mock) / Qdrant hybrid + RRF (live) | RAG, chunking |
| `kintsugi/signals.py` | Sentiment, strength, root cause, wants, urgency, churn risk | prompt eng., structured output |
| `kintsugi/prompts.py` | Signals, transcript and judge prompts (JSON, checked by code) | prompt engineering |
| `kintsugi/transcripts.py`, `kintsugi/promises.py` | Read past transcripts: customer frustration peak with quote, typed promises (LLM checked by code in live) | prompt eng., structured output |
| `kintsugi/facts.py` | One typed facts record the decision table reads | agent design |
| `kintsugi/clock.py` | Today's date in one place, so tests can fix it | evals |
| `rules/decision_table.yaml`, `kintsugi/rules.py`, `kintsugi/handlers.py` | The decision table (D0-D13, D6b, D7-reship, D10-ask) as data, the evaluator that walks it, one handler per must-do action ([spec](docs/workflow.md)) | agent design |
| `rules/policy.yaml`, `kintsugi/policy.py` | Business numbers in one place: tier limits, goodwill amounts and cap, fragile words. The code enforces them and the policy text is filled in from them | guardrails, RAG |
| `kintsugi/settings.py`, `kintsugi/tracing.py` | Run settings from the environment (mock or live, keys, paths); LangSmith tracing helper | config |
| `kintsugi/workflow.py` | Map signals to the fixed lists, run the table, lane from the ledger | agent design |
| `kintsugi/emails.py`, `templates/emails.yaml` | One customer email per case, facts from the ledger ([standard](docs/communication.md)) | guardrails |
| `kintsugi/tools.py` | refund, duplicate-charge refund, replace, credit, case, escalate, callback, staff decide, ticket routing; limits and "never twice" enforced inside | tools, HITL |
| `kintsugi/agent_behind.py` | The agent behind the rules: LangChain `create_agent` with six customer-scoped read tools, call and time limits, a structured plan; `check_plan` proves each action from records, `execute` runs the same tools | agent, tools |
| `kintsugi/llm.py`, `kintsugi/dates.py` | The one place the Groq model is built (timeout, retries, backup key); the customer's date phrase resolved by code | config, structured output |
| `kintsugi/guardrails.py` | Input PII/injection check (PII redacted from everything sent to the LLM), tool limit gate, goodwill cap gate (inside `apply_credit`, mock and live), output check (no amounts, no commitments) | guardrails |
| `kintsugi/memory.py` | Short-term `WorkingMemory` (per run), saved decision trace, episodic memory (per account) | memory, tracing |
| `kintsugi/agent.py` | The run (8 stages): code acts (table, or the agent behind it), then one checked LLM answer adds caution + one sentence | agent |
| `app.py` | Streamlit UI: lanes, approvals with "why", case view + decision trace, evals, data | demo, HITL |
| `golden/cases.yaml`, `evals.py` | Golden set + code-check evals, repeated runs, Kintsugi vs rules-only | evals |

## Docs

**Eval report:** [docs/eval-report.md](docs/eval-report.md) (mock golden set and the latest live runs). **Mid Review deck:** [docs/presentations/mid-review-deck.html](docs/presentations/mid-review-deck.html).

![Kintsugi: one customer message, end to end](docs/diagrams/archify/architecture.svg)

Generated from the code with [Archify](https://github.com/tt-a1i/archify); source: [docs/diagrams/archify/architecture.json](docs/diagrams/archify/architecture.json). The older hand-made diagram is [docs/diagrams/architecture.png](docs/diagrams/architecture.png).

*Technical architecture as of 19 Dec. **Out of date**: it predates the agent behind the rules and the authority model; the Mermaid diagrams in [docs/architecture.md](docs/architecture.md) and [docs/design/pattern.md](docs/design/pattern.md) are current.*

| Doc | What it covers |
|---|---|
| [docs/design/pattern.md](docs/design/pattern.md) | **Start here**: the design pattern, seven principles, how to build it from scratch |
| [docs/design/](docs/design/README.md) | Tools and who chooses them, rows to tools, agent behind the rules, who can approve what, every golden case as a flow |
| [docs/architecture.md](docs/architecture.md) | Stages, components, code vs LLM, transcript reading |
| [docs/workflow.md](docs/workflow.md) | The frozen workflow spec: decision table, tickets, lanes, evals |
| [docs/communication.md](docs/communication.md) | Customer email standard |
| [docs/memory.md](docs/memory.md), [docs/memory-story.md](docs/memory-story.md) | Memory design and the Marcus to Sara walkthrough |
| [docs/golden-cases.md](docs/golden-cases.md) | Golden eval cases (generated) |
| [docs/testing.md](docs/testing.md) | Unit tests, golden evals and CI: what each covers and how to run them |
| [docs/eval-report.md](docs/eval-report.md) | **Eval report**: all golden cases, mock and live results, unit tests, limits |
| [docs/presentations/](docs/presentations/) | Mid Review deck (self-contained HTML, open in a browser) |
| [docs/reviews/](docs/reviews/) | Dated reviews: workflow spec discussion (18 Dec), workflow and tools review, code audit (19 Dec), design review against agent standards (22 Dec) |
| [docs/archive/v1/](docs/archive/v1/) | Superseded docs, kept for history (git tag `docs-v1` marks the docs before this refresh) |

## Going live (Groq LLM + LangSmith tracing, Qdrant optional)
1. Make your own `.env` from the template. It is in `.gitignore`, so your keys never get committed:
   ```bash
   cp .env.example .env
   ```
2. Open `.env` and fill in:
   - `GROQ_API_KEY`: free key from https://console.groq.com/keys (starts with `gsk_`; this is Groq, not xAI's Grok)
   - `LANGSMITH_API_KEY`: from https://smith.langchain.com → Settings → API Keys (starts with `lsv2_`).
     Keep `LANGSMITH_TRACING=true` and `LANGSMITH_PROJECT=kintsugi`.
   - Optional: `GROQ_API_KEY_2`, a second free key used automatically when the first hits its limit.
   - Optional: `KINTSUGI_AGENT=on` to let the agent take the cases the decision table can't handle.
   - Optional: `QDRANT_URL` and `QDRANT_API_KEY` from a free cluster at https://cloud.qdrant.io.
     Leave the URL empty to use an in-memory Qdrant on your machine (indexed at startup).
3. Check every connection (prints PASS/FAIL, never prints your keys, and indexes `knowledge/policies.md`
   into Qdrant if you set it up):
   ```bash
   python scripts/check_live.py
   ```
4. `streamlit run app.py`. The badge (top right) shows e.g. **LIVE (Groq + in-memory Qdrant + LangSmith)**, and every
   case appears as one `kintsugi_case` trace in your LangSmith project.

## Reset
Sidebar → **♻️ Reset demo data**, or delete `data/kintsugi.db`.
