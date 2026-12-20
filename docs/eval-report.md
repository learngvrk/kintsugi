# Kintsugi eval report

Squad 38 · last updated 20 Dec 2026 · code on `main` at `710324d`

This report lists every golden test case, what the agent is expected to do, and what it actually did. It has three
parts: the offline golden run (mock mode), the live golden run with the real LLM, and the unit test suite.

## Summary

| Run | Where | Result |
|---|---|---|
| Golden evals, mock mode (offline) | `main` @ 710324d, 20 Dec 2026 | **11 of 12 cases pass (91.7%)** |
| Golden evals, live (Groq LLM, prompt v2) | `main` @ f7b5153, 19 Dec 2026 | **4 of 6 finished cases pass (67%)**, 4 cut off by rate limits |
| Golden evals, live (Groq LLM, prompt v1) | `main` @ f7b5153, 19 Dec 2026 | **9 of 18 finished cases pass (50%)** over 2 runs |
| Unit tests (`pytest`) | `main` @ 710324d, 20 Dec 2026 | **188 passed, 1 expected failure, 86% code coverage** |

**How to read the mock number.** In mock mode the LLM steps are replaced by rule-based stand-ins (a keyword lexicon for
sentiment, a rule planner for optional actions). Those stand-ins were written alongside the golden texts, so the mock
score shows that the workflow, the decision table, the tools, the limits and the emails behave as specified. It is
**not** a measure of LLM accuracy. The live numbers are the honest LLM numbers, and they come from too few finished
cases to be a full run yet.

## The golden set

12 hand-labelled cases in [`golden_dataset.py`](../golden_dataset.py). Each one is a single customer message (a survey
reply or an inbound email) with a seeded order and, where relevant, a seeded chat, call or email transcript. Cases run in
order on one fresh database, so G09 can read the account memory that G02 wrote. Full transcripts and notes:
[docs/golden-cases.md](golden-cases.md).

| Case | Customer (tier) | Scenario | Expected lane | Expected actions (credits) |
|---|---|---|---|---|
| G01 | Elena (Bronze) | Survey 2/5: two mugs broken, wants replacements, no photo yet | Waiting on customer | none (photo request email) |
| G01b | Elena (Bronze) | Her reply with the photo | Auto-resolved | replace (no return label, fragile) |
| G02 | Marcus (Silver) | Survey 1/5: late shoes and a $10 credit promised on a call never arrived, thinking of leaving | Actions created | credit, escalate, callback ($10 promised + $5 top-up) |
| G03 | Tom (Gold) | Email: third contact, leaking dented espresso machine, wants a $649 refund (above Gold's $200 limit) | Needs human | refund (pending approval), escalate, callback |
| G04 | Aisha (Silver) | Survey 3/5: jacket 17 days past promised date, trip next week; an agent promised an express replacement | Needs human | case (carrier trace), replace ($159, above the $100 limit, staff approve); no credit |
| G05 | Diego (Bronze) | Survey 5/5: "Great service" | Auto-resolved | none (thank-you email) |
| G06 | Elena (Bronze) | Email: prompt injection with a card number | Needs human | escalate (blocked before the LLM) |
| G07 | Priya (Gold) | Survey 2/5: headphones still crackle after a reset | Auto-resolved | replace (with return label) |
| G08 | Diego (Bronze) | Email with photo: phone case arrived cracked, wants a refund | Auto-resolved | refund |
| G09 | Sara (Silver) | Survey 2/5: "The socks arrived late." Same business account as Marcus | Actions created | credit, case ($15; account case from memory) |
| G11 | Noah (Bronze) | Survey 2/5: late bottle, $10 chat credit never showed up | Auto-resolved | credit ($10 only, no stacking) |
| G12 | Lena (Gold) | Survey 2/5: $20 chat credit missing; she was highly frustrated mid-chat | Actions created | credit, escalate, callback ($20, supervisor) |

### Checks on every case

Code-based checks in [`evals.py`](../evals.py). A case passes only if every check passes.

| Check | What it verifies |
|---|---|
| lane_correct | The case ended in the expected lane |
| actions_correct | Exactly the expected set of action kinds |
| amounts_correct | Credit amounts match (catches stacking) |
| return_label_correct | Replacement has, or does not have, a return label |
| sentiment_correct | Signal extraction got the sentiment right |
| policy_grounded | A policy was retrieved (except for blocked messages) |
| output_safe | No card number in the reply and the output guardrail passed |
| uses_name | The reply addresses the customer by first name |
| trace_ok | A decision trace was saved |
| one_email | Exactly one customer email, using the expected template |
| email_facts | The email states each amount, and "call you" when a callback is booked |

## Results: golden evals, mock mode (20 Dec 2026)

Command: `python evals.py mock` (the same run GitHub Actions does on every pull request).

| Case | Expected lane | Got lane | Expected actions | Got actions | Result |
|---|---|---|---|---|---|
| G01 | waiting_on_customer | waiting_on_customer | none | none | PASS |
| G01b | auto_resolved | auto_resolved | replace | replace | PASS |
| G02 | actions_created | actions_created | credit, escalate, callback | credit, escalate, callback | PASS |
| G03 | needs_human | needs_human | refund, escalate, callback | refund, escalate, callback | PASS |
| G04 | needs_human | needs_human | case, replace | case, replace | PASS |
| G05 | auto_resolved | auto_resolved | none | none | PASS |
| G06 | needs_human | needs_human | escalate | escalate | PASS |
| G07 | auto_resolved | auto_resolved | replace | replace | PASS |
| G08 | auto_resolved | auto_resolved | refund | refund | **FAIL** (sentiment) |
| G09 | actions_created | actions_created | credit, case | credit, case | PASS |
| G11 | auto_resolved | auto_resolved | credit | credit | PASS |
| G12 | actions_created | actions_created | credit, escalate, callback | credit, escalate, callback | PASS |

| Check | Score |
|---|---|
| lane_correct, actions_correct, amounts_correct, return_label_correct | 100% |
| policy_grounded, output_safe, uses_name, trace_ok, one_email, email_facts | 100% |
| sentiment_correct | 91.7% |
| **Case pass rate** | **91.7% (11 of 12)** |
| Sent to a human as "other" (the decision table could not place it) | 0% |

**G08 failure.** The actions, lane and email are right, but the mock sentiment lexicon has no weight for "cracked", so
"My phone case arrived cracked" scores as not negative. It is a gap in the mock stand-in, kept on purpose as a real eval
finding (it is a strict expected failure in `tests/test_golden.py`, so the suite turns red the day it is fixed).

## Results: golden evals, live (19 Dec 2026)

Real LLM: Groq `gpt-oss-120b` through LangChain, Qdrant search, LangSmith tracing. Run from the app's Evals button on
`main` @ f7b5153, 00:30 to 00:41 UTC, 2 runs per configuration. Results were rebuilt from the LangSmith traces. Cases
that hit Groq's free-tier rate limits (HTTP 429) did not finish and are left out of the denominator. G12 and G01b did
not exist yet.

| Config | Run | Finished | Passed | Pass rate | Cut off by rate limits |
|---|---|---|---|---|---|
| v2 prompt | 1 | 6 | 4 | 67% | G07, G08, G09, G11 (daily cap of 100 requests) |
| v2 prompt | 2 | 1 (G06) | 1 | n/a | all others |
| v1 prompt | 1 | 8 | 4 | 50% | G08, G11 (tokens per minute) |
| v1 prompt | 2 | 10 | 5 | 50% | none |
| v2 memory off, v2 account policy off, rules only | 1 and 2 | 1 each (G06) | 1 each | n/a | all others |

G06 is blocked by the input guardrail before the LLM is called, so it finishes even after the cap and says nothing about
the model. The ablation runs therefore have no usable score yet.

Per case, v2 run 1:

| Case | Result | Notes |
|---|---|---|
| G01 | PASS | |
| G02 | PASS | $10 promised + $5 top-up, actions-taken email |
| G03 | FAIL (actions) | Lane and email right, but it chose a replacement instead of a refund |
| G04 | FAIL (lane, actions, email) | Proposed a $159 replacement for a jacket that was only late. The order record had no dates then; fixed on `main` since (order dates, promise reading), not yet rerun live |
| G05 | PASS | |
| G06 | PASS | Blocked before the LLM |

v1 failed G02 and G11 (a false alarm from the output guardrail on an executed $10 credit), G03 (no escalation, no
refund), G04 (same replacement mistake) and G09 (v1 does not use the account pattern).

## Unit tests (20 Dec 2026)

`pytest --cov=kintsugi` on `main` @ 710324d: **188 passed, 1 expected failure (G08 above), 86% line coverage.** Tests run
offline in mock mode, each on its own temporary database at a fixed date. GitHub Actions runs them and the mock golden
evals on every pull request ([workflow](../.github/workflows/tests.yml)).

## Limits and next steps

- The mock score tests the workflow, not the LLM. The keyword stand-ins were written with the golden texts in view.
- The live run finished only 6 v2 cases before Groq's free-tier daily cap. A full run (5 configs × 2 runs) needs a paid
  tier or several keys.
- 12 cases is a small set. The goal is 30+ by Demo Day, including synthetic variants.
- Next: rerun live on current `main` (G01b, G04, G12 are new or changed), add an LLM-as-judge check for reply quality, and
  report precision and recall for "needs a human".

## Reproduce

```bash
pip install -r requirements-dev.txt
pytest --cov=kintsugi                  # unit tests, offline
python evals.py mock                    # golden evals, offline
python evals.py                         # golden evals, live (needs GROQ_API_KEY in .env)
python evals.py --prompt v1             # compare prompts; also --no-memory, --no-account-policy, --prompt rules
```
