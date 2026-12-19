# Code audit: quality and testability (19 Dec 2026)

> Point-in-time review of `main` at f7b5153 plus PR 14. Since then, step 1 (pytest safety net + CI) landed in PR 15 and step 2 (typed facts and promises, transcript reading, rule D6b) in PR 16. Interactive version: https://claude.ai/artifact/6Y1g6mpHqnj7r5vn18aFCP

# Kintsugi code audit: the decision table should be data, and nothing has a unit test

You're right on both counts. `decide_and_act` is the most complex function in the repo by a wide margin, and the same rules live in three places. There are no unit tests, no pytest and no CI. The golden evals do run offline in under a second, though, so we have a safety net to refactor against.

**Your call:** say "go" to start with step 1 of the refactor order (pytest setup plus tests for the code as it is today, with no behaviour change), then step 3 (decision table as YAML). Nothing has been changed yet.

Reviewed: main at f7b5153 plus open PR 14 (branch claude/workflow-fixes-order-facts). Read only. 19 Dec 2026.

Branch count per function (cyclomatic complexity)

`workflow.decide_and_act`79

`agent._plan_and_act`58

`agent.run`49

`tools.fulfilment_tickets`30

`signals._mock`25

`evals.score_case`18

`agent._close`17

`database.init_db`17

`agent._rules_engine`15

`emails.choose`14

Measured with radon. Under 10 is easy to test. Over 20 means a test needs dozens of cases to cover every path. Each hot bar is a function we flag below.

## Module ratings: workflow, agent and ticket routing are the problem; guardrails and memory are fine

Scores run from 1 (poor) to 5 (good). Testability means: can you call it in a test without a database, an LLM, today's date or the command line getting in the way? Coupling means how many other modules it reaches into, and whether it talks to them through clear data or through loose dicts and strings.

| Module | Lines | Read | Test | Coupling | Main issue |
| --- | --- | --- | --- | --- | --- |
| `workflow.py` | 300 | 2 | 1 | 2 | decide\_and\_act: 12 rules in one 160-line function that decides, writes to the database and writes the trace at once. Talks to emails.py through a loose plan.notes dict. |
| `agent.py` | 568 | 2 | 1 | 1 | run() does everything from input check to error handling. Holds a second and third copy of the rules (\_plan\_and\_act, \_rules\_engine), the transcript promise regexes, and two LLM agents with nested tools. |
| `tools.py` | 244 | 3 | 2 | 2 | The money tools are fine. But fulfilment\_tickets is a hidden second rules engine (the ticket table from the spec), and decide() sends emails. Raw SQL repeated in five functions. |
| `app.py` | 541 | 2 | 1 | 2 | One Streamlit script. Raw SQL and business logic (attention\_points) inside the UI. Normal for a demo; lowest priority. |
| `database.py` | 399 | 3 | 2 | 3 | Schema, seed data, queries and the simulator in one file. Global DB path; new connection per query. The goodwill-cap transaction is well done. |
| `emails.py` | 168 | 4 | 3 | 3 | Good: templates in YAML (the same idea we want for the table). Reads plan.notes by string keys; some email wording still sits in Python. |
| `signals.py` | 70 | 4 | 4 | 4 | Pure and easy to test. Its keyword lists overlap with workflow.\_CAUSE\_WORDS, so the cause words live in two places. |
| `retrieval.py` | 141 | 4 | 3 | 4 | Clean. A global LAST\_SOURCE dict that agent.py reads is a small hidden channel. |
| `memory.py` | 138 | 4 | 3 | 4 | Clear and well documented. Episode writing uses datetime.now() and raw SQL, so tests need a database. |
| `guardrails.py` | 63 | 5 | 5 | 4 | Pure functions, easy to test today. goodwill\_profiles imports the database inside a function and belongs in tools. |
| `config.py` | 86 | 4 | 2 | 3 | Mock mode comes from sys.argv at import time, which makes pytest run live by default. Thresholds well placed. |
| `evals.py` | 120 | 4 | 3 | 3 | Good harness. It is integration testing, not unit testing. |

## Hard spots: seven places where the code is tangled

Ordered by how much each one hurts. File and line numbers are on the PR 14 branch.

`workflow.py:113-270`

### decide\_and\_act does three jobs at once

It checks each rule, calls tools that write to the database, and writes the trace, all inside the same if-blocks. To test one rule you need a seeded database. D7's condition is written three times (lines 231, 234, 237). The D6 overdue-callback check sits inside the D2 loop. A lambda called why returns a tuple only for its side effects.

`workflow.py + emails.py`

### plan.notes is an untyped contract

Six string keys (need\_photo, carrier\_status, callback, tracking\_update, unpaid\_promise, promised\_replacement) pass between the rules and the email. A typo in either file fails silently: the email just leaves a line out.

`workflow.py:123,132,141`

### Promise types are guessed from text

"credit" in the text and "$" in the text means a credit promise; text starting with "express replacement" means a conditional re-ship. The amount is pulled out again with a regex. A typed Promise with a kind, amount and due date, parsed once, removes all of this.

`agent.py:63-233`

### The rules exist three times

decide\_and\_act (v2), \_plan\_and\_act (v1 mock, 125 lines) and \_rules\_engine (baseline) each implement late delivery, damage, promises and escalation their own way. \_plan\_and\_act still has five version == "v2" branches that can never run now, because v2 goes to workflow.py. This is the duplication you said you dislike.

`agent.py:377-503`

### run() is 130 lines with three exits

Input check, context, transcript reading, memory, signals, mapping, RAG query building, ablation switches, three agent paths, error handling and the trace notes. It builds the result dict in three slightly different ways.

`tools.py:194-229`

### fulfilment\_tickets is a rules engine in disguise

It implements the spec's ticket table imperatively, reads the database again, and scans transcripts with its own regex. It belongs next to the decision table as a second YAML table (ticket rules).

`config.py:323 + everywhere`

### Hidden inputs: argv, global DB, the clock

Mode from sys.argv, the DB path as a global, and date.today() or datetime.now() called in workflow, tools and memory. Each one is a reason a test can't be a plain function call.

## Tests today: no unit tests, but the golden evals are a usable safety net

### What's missing

- No `tests/` folder and no `test_*.py` files.
- `pytest` is not in `requirements.txt`.
- No CI. Nothing runs on a pull request.
- Nothing checks the single rules (D1 to D12) one by one, or the tools' money rules (tier limit, goodwill cap, no stacking) on their own.

### What exists

- `evals.py` + `golden_dataset.py`: 11 end-to-end cases with 11 checks each. In mock mode they finish in **0.9 seconds** with no keys. I ran them on PR 14: 10 of 11 pass. G08 fails on sentiment only, a known gap in the mock word list.
- `scripts/check_live.py`: a smoke check that the live services answer.

The golden evals test whole cases, not units. They tell you *that* something broke, not *where*. They're still worth keeping: they pin today's behaviour while we refactor.

### What blocks unit tests

- `config.MOCK` is read from `sys.argv` when the module loads. Under pytest that means live mode, which calls Groq.
- The database path is a module-level global. Every query opens a new connection to it.
- `date.today()` and `datetime.now()` are called deep inside the rules, so a test can't fix "today".
- Deciding and acting are mixed: you can't ask "which rows match?" without writing rows to the database.

## Decision table as data: a YAML table plus a 60-line evaluator, with the conditions and actions as small tested Python functions

Your instinct is right. The table should be something you can read and review as a table, and the code should just walk it. One caveat to be clear about: moving the table to data doesn't make the logic disappear. Things like "top up the promised credit to the tier amount" or "check the goodwill cap in one transaction" still need code. What changes is that this code becomes small named pieces, one per fact and one per action, each testable alone, and the table decides *when* they run.

### The options

### A. Keep Python, one function per row

**For:** Split decide\_and\_act into d2\_pay\_promises(), d12\_photo() and so on. Smallest change, about a day.

**Against:** Still code, not a table. You can't read the rules at a glance, and nothing stops two rows from drifting apart.

### B. YAML table + evaluator (recommended)

**For:** Rows in rules/decision\_table.yaml, reviewed in pull requests like code. Conditions on named facts; actions from a handler registry. The same pattern as templates/emails.yaml, which already works.

**Against:** Needs a tiny condition language, kept deliberately small. Facts and handlers are still Python, but each is a few lines with its own test.

### C. Database table as the source

**For:** A decision\_rules table with conditions and actions as JSON columns. Rules can change at runtime, and the app could edit them.

**Against:** Rule changes skip code review and tests, and don't show in git history. Needs migrations and seeding. Conditions still need the same evaluator as B. Better as a later step on top of B.

### D. A standard rules engine

**For:** Use a decision-table engine such as GoRules ZEN (JSON decision model, Python package) or a DMN tool. Industry-standard hit policies and a visual editor.

**Against:** A new dependency and format for a capstone. Our actions have side effects (cap check in a transaction, no stacking) that these engines don't run; they only return outputs. Worth naming on the future-scope slide.

### What the recommended design looks like

Three parts, each with one job:

1. **Facts** (`kintsugi/facts.py`): one pure function turns the case into a flat, typed record: `damaged`, `order_amount`, `delivered`, `days_late`, `photo_attached`, `wants_refund`, `needs_return`, `repeat_contacts`, `churn_risk`, and the parsed promises. No database, no LLM. `today` is passed in.
2. **Table** (`rules/decision_table.yaml`): rows with an ID, conditions on those facts, the actions to run, and a "why" sentence for the trace. Thresholds point at `config.py` by name, so a number lives in one place.
3. **Evaluator** (`kintsugi/rules.py`): walks the rows in order, checks each row's conditions, runs its actions through a registry of handlers, and writes the "why" to the trace. Actions can set flags (like `need_photo`) that later rows read, which handles today's ordering (D12 before D8, D2 before D3, D6 near the end).

### The table, written as data


```
version: 3
hit_policy: collect          # every matching row runs, in order (Marcus: D2 + D3 + D6)
rules:
  - id: D2
    name: Pay a promised credit
    for_each: unpaid_credit_promises
    do: [{pay_promised_credit: {}}]
    why: "promise in the {promise.source} was never applied"

  - id: D12
    name: Ask for a photo
    when:
      damaged: true
      order_amount: {gt: PHOTO_REQUIRED_ABOVE}
      photo_attached: false
    do: [{ask_for_photo: {}}]          # sets flag need_photo
    why: "damage claim on a ${order_amount} item; photo needed above ${PHOTO_REQUIRED_ABOVE}"

  - id: D8-refund
    when: {damaged_or_defective: true, need_photo: false, wants_refund: true}
    do: [{issue_refund: {amount: order_amount}}]
    why: "damaged or defective item; customer asked for a refund"

  - id: D8-replace
    when: {damaged_or_defective: true, need_photo: false, wants_refund: false}
    do: [{send_replacement: {return_label: needs_return}}]
    why: "damaged or defective item; no refund asked for"

  - id: D3
    name: Late-delivery goodwill
    when:
      delivered: true
      days_late: {gt: LATE_GOODWILL_AFTER_DAYS}
      cause: late_delivery
    do: [{goodwill_top_up: {to: GOODWILL_AMOUNT}}]
    on_result:
      capped: D4                        # D4 = cap reached: review case, needs human
    why: "delivered {days_late} days late; {tier} amount"

  - id: D6
    name: Escalate and book a callback
    when:
      any: [{unpaid_promise: true}, {repeat_contacts: {gte: 2}}, {churn_risk: high}]
    do: [{escalate: {}}, {schedule_callback: {hours: 24}}]
    why: "{reasons}"

  - id: D10
    when: {no_actions_yet: true, sentiment: negative, need_photo: false}
    do: [{open_review_case: {team: Customer Care}}]
    why: "negative feedback, no row matched"
```

A sketch of six rows to show the shape; the real file would hold all of D1 to D12. The condition language stays tiny on purpose: equals, `gt`, `gte`, `lt`, `in`, `any`, `not`. Anything harder becomes a named fact computed in Python, where it gets a unit test.

### The evaluator


```
def evaluate(table, facts, handlers, trace):
    plan = Plan()
    for row in table["rules"]:
        items = facts.get(row["for_each"]) if "for_each" in row else [None]
        for item in items:
            view = {**facts.as_dict(), **plan.flags, "item": item}
            if not matches(row.get("when", {}), view):
                continue
            for step in row["do"]:
                (name, params), = step.items()
                result = handlers[name](facts, plan, item=item, **resolve(params, view))
                follow = row.get("on_result", {}).get(result.status)
                if follow:
                    run_row(table, follow, facts, handlers, plan, trace)
            plan.match(row["id"])
            trace.note(f"Decide ({row['id']}): {row.get('name', '')}", why=render(row["why"], view))
    return plan
```

### Where your database idea fits

Keep the YAML file in git as the source of truth, and at app start load it into a `decision_rules` table and show it in a new "Decision table" tab. Each decision trace stores the table's version hash, so you can always see which version of the rules decided a case. That gives you the visibility of a database table without letting rules change outside code review and tests. If business users ever need to edit rules in a UI, the same table becomes the source, with a "publish" step that runs the tests first. That's a production feature, not a capstone one.

### A bonus for the demo

The rules-only baseline (`_rules_engine`) and the v1 mock planner become two more YAML files, run by the same evaluator. "Same engine, different table" makes the v1 vs v2 vs rules comparison much easier to explain in class, and deletes about 170 lines of duplicate logic. `docs/workflow.md`'s table can be generated from the YAML too (or a test checks they match), so the spec and the code can't drift apart.

## Test plan: about 90 fast pytest tests in five layers, all offline

Every layer runs without keys, a network or a real clock. The full suite should finish in a few seconds.

| Layer | What it covers | Needs | About |
| --- | --- | --- | --- |
| 1. Pure functions | guardrails (input check, limit gate, output check), normalize\_causes and normalize\_wants as tables of inputs and outputs, reconcile\_with\_order, get\_order\_details with a fixed today, promise parsing, signals.\_mock, lane(), BM25 ranking, episode\_line, emails.credits\_line and choose | Nothing | 40 |
| 2. Decision rows | One test per row D1 to D12 against the evaluator with fake handlers, plus combinations (Marcus D2+D3+D6; G04 D11+D7). A table check: unique IDs, every condition names a known fact, every action has a handler, every row is hit by at least one golden case | Facts builder, no DB | 25 |
| 3. Tools on a temp database | apply\_credit: no stacking, goodwill cap per profile vs per account, promised credits skip the cap; tier limit gives pending\_approval; record\_promise; decide() sends a follow-up; each ticket rule fires only when it should | Temporary SQLite file | 15 |
| 4. Golden cases | evals.py run as pytest, one test per golden case, all 11 checks. G08 stays marked as a known failure with its reason, so it shows on every run until the word list is fixed | Mock mode | 11 |
| 5. LLM contract | Parsing of recorded Groq replies: null fields, a bare string, the 'json' tool error, extra text around the JSON. No real calls | Saved reply strings | 6 |

### Setup that makes this possible

- `tests/conftest.py`: sets a temporary database per test, forces mock mode, and fixes "today" to a known date.
- A new `KINTSUGI_MODE` environment variable that `config.py` reads alongside the `mock` word, so tests don't depend on the command line. `streamlit run app.py mock` keeps working exactly as now.
- Small builders for test data: `make_customer(tier="Silver")`, `make_order(amount=34, delivered=None)`, `make_facts(damaged=True, ...)`.
- A GitHub Actions workflow that runs `pytest` and the mock golden evals on every pull request. The repo is public, so it's free.
- Coverage target: 90% or more for `workflow`/`rules`, `tools`, `guardrails` and `emails`. The Streamlit UI and the live LLM calls are left out of the target.

### Example: one row, one test


```
@pytest.mark.parametrize("amount, photo, expected", [
    (34.0, False, ["D12"]),          # Elena: mugs above $10, no photo -> ask for one
    (34.0, True,  ["D8-replace"]),   # photo attached -> replacement
    (8.0,  False, ["D8-replace"]),   # $10 or less: no photo needed
])
def test_photo_rule(amount, photo, expected):
    facts = make_facts(damaged=True, order_amount=amount, photo_attached=photo)
    plan = evaluate(TABLE, facts, FakeHandlers(), NullTrace())
    assert plan.rows == expected
```

## Refactor order: tests first, then one change per pull request

After every step the mock golden evals must give the same result as today (10 of 11, with only G08's sentiment failing), and a live Marcus then Sara run must still give $10 + $5 and the callback. No step changes what a customer receives.

1. **Safety net (no behaviour change).** Add pytest, conftest, KINTSUGI\_MODE, a today parameter where rules read the date, layers 1, 3 and 4 against the code as it is now, and the CI workflow.
2. **Facts and promises.** Move transcript parsing out of agent.py into promises.py with a typed Promise (credit, callback, conditional replacement). Add build\_facts(). Tests for both.
3. **Decision table as YAML.** rules/decision\_table.yaml, rules.py evaluator, action handlers, and a typed Plan instead of plan.notes. decide\_and\_act shrinks to about 15 lines. Layer 2 tests. docs/workflow.md table checked against the YAML.
4. **Ticket rules as YAML.** fulfilment\_tickets becomes a second table run by the same evaluator, in tickets.py. decide() stops sending emails itself and hands back an outcome.
5. **One engine, three tables.** The v1 baseline and rules-only baseline become YAML tables. Delete \_plan\_and\_act, \_rules\_engine and the dead code (about 200 lines).
6. **Split agent.run into stages.** intake, context, signals, retrieve, decide, may-do, close: each a function taking and returning data. One result builder.
7. **Data access layer.** No raw SQL outside database.py; seed data moves to seed.py; connection passed in.
8. **UI helpers.** Move attention\_points and the UI's SQL into a small module with tests.
9. **Diagram and docs.** Update the architecture diagram and docs/architecture.md after steps 3 and 6, as you asked for every architecture change.

Timing: steps 1 to 3 are the ones that answer your concern and are worth showing at Demo Day. Steps 4 to 6 make the agent loop as clean as the rules. Steps 7 to 9 can wait. PR 14 should merge first, since it changes `workflow.py` heavily, so step 3 starts from it.
