# Axial coding of the live failures, and 24 new cases

*29 Dec 2026. Coded by Claude, not yet reviewed by a person. New cases: [`live_tests/axial_cases.yaml`](../../live_tests/axial_cases.yaml).*

## Evidence

Three live golden runs (26, 27 and 28 Dec, Claude Opus 5.5): 94 failures in 216 case runs. The 94 failures come from only
15 different golden messages, so the counts show how often a cause repeats, not how many customers it affects. The codes
use the failure analysis in [eval-report.md](../eval-report.md) and the notes of the 28 Dec run, not a new read of each trace.

## Open codes and categories

| Category | Open code | Golden cases | Failures |
|---|---|---|---|
| **1. A request is lost or handled wrongly** (35) | staff asked, but no refund or replacement prepared | A02, A06 | 12 |
| | nothing left to do, but sent to staff | A07, A08 | 11 |
| | another problem solved, or the fact not looked up | A01 | 7 |
| | a question that no action answers | A05 | 5 |
| **2. Words are trusted more than records** (0 of the 94) | late order not credited, because the message did not say "late" | seen in demo runs | - |
| | "charged twice" read as a bank dispute | seen in demo runs | - |
| **3. The wrong level of human help** (11) | strong words read as "will leave", so an extra callback | R01, R03 | 11 |
| **4. The email text** (36) | an apology blocked as if it were a promise | G02, G03, G08, G11, G12 | 36 |
| **5. The test is wrong** (12) | the expected result was not correct | G01b, A04 | 12 |

PR 48 (28 Dec) fixed most of category 1 for the known messages. Whether it holds for new messages is not known.

## What the categories have in common

Axial coding also asks *when* a failure occurs. Four conditions repeat, and the golden set hardly varies them:

| Condition | In the 24 golden cases |
|---|---|
| More than one request in a message | none with two orders |
| The customer's words do not agree with the records | A03 (charge), A08 (already refunded) |
| The tone does not match the need (sarcasm, shouting, polite but leaving) | none |
| A request that no rule knows | A05 only |

Also not covered: the risks *safety* and *fraud signs*; the rules D13, D7-tracking, D7-reship and D3-not-late-enough;
any message that is not in English.

## The new cases

| Group | Cases |
|---|---|
| 1. Every request gets an answer | AX-01 to AX-04 |
| 2. Words and records do not agree | AX-05 to AX-11 |
| 3. When a person is needed, and when not | AX-12 to AX-18 |
| 4. No rule exists | AX-19 to AX-24 |

**New use cases (7):** delivered but not received (AX-05), exchange for another size (AX-19), cancel an order (AX-20), missing
part (AX-21), change the delivery address (AX-22), delete my data (AX-23), a question about another customer's order (AX-24).
Each one expects a person, because policy gives Kintsugi no authority for it.

## Gaps already visible offline

These were tested with the LLM's reading typed in by hand, so they are faults in code, not in the LLM. Nothing is fixed.

1. **AX-08:** a refund for a faulty item is paid automatically 75 days after delivery. Policy says only staff can approve it after
   30 days. The table rows for damaged and defective items do not check the date.
2. **AX-01:** a new kettle counts as the answer to "when is the tea tray coming?". The case closes and the email does not
   mention the tray.
3. **AX-20:** the request list has no kind for "cancel my order". If the LLM uses a kind that is not in the list, code drops
   the request. The last LLM check may still catch it; only a live run shows that.

## Limits

- Claude wrote the messages and the expected results, and Claude also wrote much of the agent. These cases find gaps. They do not
  give an independent score. Private cases in `live_tests/my_cases.yaml` remain the fair test.
- An offline (mock) run says nothing here: the mock word lists do not know these messages.
- The goodwill cap (rule D4) needs an earlier credit. A messages file can't set one, so D4 still has no case.

## Next

1. A person checks the expected results.
2. Run live, with no change to the agent: `python evals.py --messages live_tests/axial_cases.yaml`
3. Open-code each failure, group again, and move one failing case for each group to `golden/cases.yaml`.
