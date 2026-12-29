# Testing: unit tests, golden evals and CI

*Updated 29 Dec 2026. 910 tests + 1 known gap, offline, about 20 seconds.*

Kintsugi has two layers of automated checks, and GitHub Actions runs both on every pull request.

| Layer | What it answers | Where | Speed |
|---|---|---|---|
| Unit tests | *Where* did something break? One rule, tool, guardrail or helper at a time | `tests/` (pytest) | ~20 s |
| Golden evals | *Did* the agent still handle the 21 reference cases end to end (13 table cases, 8 with the agent behind the rules)? | `evals.py` over `golden/cases.yaml` ([cases](golden-cases.md)) | ~1 s in mock |

## Run them

```
pip install -r requirements-dev.txt      # pytest, pytest-cov, pandas, dotenv, pyyaml: no LLM libraries, no keys
pytest                                   # all tests
pytest -v                                # one line per test
pytest tests/test_decision_table.py      # one file
pytest -k D7                             # tests whose name matches
pytest --cov=kintsugi --cov-report=term-missing   # coverage per module, with the lines no test reaches
python evals.py mock                     # golden evals, mock mode
```

Each eval run also prints the LLM use per run (`kintsugi/usage.py`): calls, failed calls, tokens in and out. The
numbers come from the provider and are saved in the results file under `usage`. Use them to plan the credit for the next live run. If
`llm_errors` is not 0, some calls failed (rate limit or no credit): do not use the scores of that run without a check.

## How the tests stay offline and repeatable

`tests/conftest.py` sets this up before any Kintsugi code loads, for every test:

- **Mock mode**: `KINTSUGI_MODE=mock`, so no Groq call is ever made. (The app only goes to mock when you ask for it: `streamlit run app.py mock` or the same variable in the shell. A `.env` line can't switch it.)
- **No tracing**: LangSmith is switched off, so test runs never send traces.
- **A fixed "now"**: 19 Dec 2026 10:00, through `kintsugi/clock.py`. Every "days late", "overdue" and "within 30 days" gives the same answer on any day.
- **A fresh database per test**: a seeded SQLite file in a temp folder. Tests never touch `data/kintsugi.db`.
- **Builders** (`make_customer`, `make_order`, `make_event`) make the test data short to write.

## What each file covers

| File | Tests | What it checks |
|---|---|---|
| `test_decision_table.py` | 85 | The decision table as data: the condition language (`gt`, `has`, `is`, thresholds listed in the table), the table rejecting typos at load, which rows match which facts (no database), and the handler branches the golden set doesn't reach (D3 not late enough, D7 tracking only, D10, D11 not due / delivered after all). Each trace records the table version |
| `test_tools.py` | 27 | The money rules inside the tools: tier limits and the approval queue, the goodwill cap per profile vs per account, no stacking, staff approve / reject, ticket routing |
| `test_guardrails.py` | 15 | Input check (card numbers redacted, prompt injection noted, nothing blocked), the limit gate, the output check on the LLM's one sentence |
| `test_workflow_helpers.py` | 38 | Mapping causes and wants to the fixed lists, the order record overriding the cause label, goodwill scope, lane choice |
| `test_order_facts.py` | 6 | Promised vs delivered dates, days late, carrier status |
| `test_promises.py` | 19 | Typed promises: kinds, amounts, due dates, finding them in transcripts, not double-counting recorded ones |
| `test_transcripts.py` | 21 | Frustration from the customer's turns only, peak with the exact quote, start/end, and the code checks on the LLM's JSON (quote must be the customer's words) |
| `test_facts.py` | 7 | The facts record: every derived fact (damaged or defective, wants refund, unpaid promises, overdue callbacks, prior frustration). Thresholds are compared in the table, not here |
| `test_policy.py` | 12 | One source for the numbers: `rules/policy.yaml` loads, the policy text has no hand-typed amounts and every placeholder resolves, a change in `rules/` reaches both the code and the text; settings: mock only on purpose, mode label |
| `test_frustration_rule.py` | 6 | D6b: high earlier frustration + broken promise books a callback (supervisor if Gold); frustration alone only raises priority |
| `test_emails.py` | 272 | One email per case, the right template, amounts and the breakdown from the actions ledger; every combination of customer-facing items appears in the email |
| `test_memory.py` | 6 | Working memory, the saved decision trace, episodes per account |
| `test_signals_retrieval.py` | 13 | Mock signals and policy search |
| `test_safety.py` | 26 | Design-review step 1: an approval is decided once, an event runs once, money tools refuse bad amounts and other customers' orders, PII never reaches a prompt, the LLM sentence can't promise, team work beats "waiting on customer" |
| `test_llm_answer.py` | 43 | Design-review step 2: signals checked by code and the customer's date, D7-reship and D10-ask rows, the judge's answer checked and applied caution-only (no money path), D0 skips the LLM, versions in every trace |
| `test_dates.py` | 28 | The customer's words for a date resolved in code ("next Friday", "before Christmas", "the 28th"); ambiguous forms stay unresolved |
| `test_eval_runner.py` | 11 | Design-review step 3: evals never touch the demo database, the messages file is checked before any LLM call, results files record the versions |
| `test_usage.py` | 6 | LLM use per case and per run: calls, tokens in and out, failed calls; zero in mock mode |
| `test_customer_requests.py` | 48 | The request list: what the first read may list, what the agent may add, one state per request, one staff case for all open requests, the email that names them, the judge's missed request, the order of each request, the refund window for table actions, "other" requests, 13 new messages with good, lazy and wrong agent plans, and fresh data for each agent golden case |
| `test_issues.py` | 58 | The issue list ([design](design/issues.md)): 9 cases with two orders or a withdrawn request, run with a perfect reading typed in, so they test only the code. One run of the order rules for each order: causes, wants, limit, photo, holds, goodwill, email. Also the list itself (checked words, order, status from records, links to requests) and the scores for the cause, the request and the order |
| `test_agent_behind.py` | 28 | The agent behind the rules (mock loop): routing (D10/D10-ask only when on), read tools limited to one customer, plan checks (evidence, order, window, amounts from records), reason codes proven from records (duplicate charge, photo, recorded failure, already compensated), staff vs automatic, D13 |
| `test_payments.py` | 4 | Billing records: charges per order, open duplicate charges (a refunded or queued one is not open) |
| `test_money_view.py` | 7 | One view of a customer's money: every money action writes its money-out row in the same transaction, staff decisions move it (pending -> approved -> paid, or rejected), a pending refund already counts, Lena's chat refund is in the view, after a duplicate refund the agent's billing tool shows it and a second refund is dropped for the reason in the records, dropped evidence kept in the trace, older demo databases backfilled |
| `test_live_agent_loop.py` | 4 | The live loop (`create_agent`) with a scripted fake chat model: reads with tools, ends with a structured plan, a text answer means it gave up, tool-call and time budgets stop it. Needs LangChain (`requirements-dev.txt`) |
| `test_read_json.py` | 11 | The JSON answer of the LLM is found between other words; no complete answer is an error, so a person gets the case |
| `test_plan_form.py` | 9 | The form the agent fills in to finish: `requests` is required, kinds and reason codes come from the fixed lists, an unknown field (an amount) is refused |
| `test_golden.py` | 28 | The 27 golden cases end to end (one test each) plus a summary. G08 is a *strict* known failure: if it starts passing, the test fails so we remove the mark |

## CI (GitHub Actions)

`.github/workflows/tests.yml` runs on every pull request and every push to `main`:

1. Check out the code, set up Python 3.12 (pip cache on `requirements-dev.txt`).
2. `pip install -r requirements-dev.txt`
3. `pytest --cov=kintsugi --cov-report=term-missing`
4. `python evals.py mock` on its own database (`KINTSUGI_DB=data/ci-evals.db`)

The result is the **test** check on the pull request. Open the run in the Actions tab to see each test, the coverage table and the eval scores. A red check doesn't block merging by itself; branch protection on `main` could make it required.

## How they were built (Dec 2026)

1. **Make the code testable without changing behaviour** (PR 15): the clock module, mock mode from the shell, the database path patchable per test. The mock golden evals gave identical results before and after.
2. **Pin today's behaviour**: tests written against the code as it was, file by file, starting with the money tools and guardrails.
3. **Grow with each change**: PR 16 added transcripts, promises, facts and D6b with their tests; the YAML decision table added a test per row. For the table move, every golden case was run before and after (actions, emails, tickets, trace) and compared: identical.

## Adding a test

- A new rule: add the row to `rules/decision_table.yaml`, a handler in `kintsugi/handlers.py` if it needs a new action, a line in `test_rows_matching_the_facts`, and a handler test if it has branches.
- A new agent case: add it with `"agent": True` (and `expect_agent`, `expect_paid_without_staff` where it matters); the mock loop in `agent_behind._mock_loop` is generic logic, so don't script a case into it.
- A new golden case: add it to `golden/cases.yaml` (read at run time; no code change), then `python scripts/gen_golden_cases.py` to refresh [golden-cases.md](golden-cases.md).
