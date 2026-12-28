# Risks and caution: what should stop or hold an action

*Added 23 Dec 2026. Covers the closed risk question, holds, and the rule that a request for a person must leave
something for the person to decide (failure class 7).*

## The problem

Two failures, mirror images of each other:

1. **Real risk missed.** A customer writes "the vase arrived cracked, and I've already disputed the charge with my
   bank". Before this change nothing in Kintsugi read the dispute: the LLM's form had no field for it, and the table
   refunded the item. During an open dispute that risks paying twice (our refund plus the chargeback).
2. **Caution without a reason (class 7).** The LLM sent cases to a person when the records showed nothing left to
   decide. Live, 22-23 Dec, four sightings: Priya's $39 duplicate was proven and paid automatically, and the agent
   still asked staff to "verify refund processing", so the case sat in Needs human with nothing to approve.

Both come from the same gap: the LLM's caution was free text that code couldn't check against records.

## The design (revised 23 Dec, after three live failures)

**Config, not code.** Everything about risks and topics lives in `rules/risks.yaml`, read at every case (an edit
applies to the next case, no restart; `kintsugi/risk_config.py`): the info-only topics, each risk's definition,
examples that count, look-alikes that don't, its effect, team and email line, and the confidence the meaning check
must reach. The prompts are built from this file; no risk or topic name is written in the code.

**Step 1, the first read asks one closed question.** "Does the message say something that should change or stop
what we do?" Topics only from the file, each applying only when its definition is true, with the customer's exact
words, or `none` (a missing answer is `unanswered`, not `none`).

**Step 2, code checks the quote is real** (in the message or a past contact).

**Step 3, the meaning check.** Only when a risk is raised, a second short LLM question (`workflow.confirm_risk`,
`prompts.VERIFY_PROMPT`) gets the quote, the whole message, the risk's definition, its examples and its look-alikes,
and answers `means` yes/no with a `confidence` from 0 to 1. The risk stands only on yes at or above the threshold.
The judge's review topic and the agent's risk reason go through the same check. If the check itself fails, the
risk is kept (money waits for staff): a missed dispute can pay twice.

Why not words or embeddings: a word list scored 22/33 on the test set and missed 6 of 10 real disputes ("PayPal has
a case open"); embedding similarity can't tell "do I need to dispute?" from "I disputed". Meaning needs the LLM;
code checks what code can check (the quote exists, the confidence, the effect).

**Choosing the threshold.** A missed real risk costs more than a false alarm, so take the highest threshold that
still catches every real case in `live_tests/risk_phrasings.yaml`, from the table `python scripts/eval_risks.py`
prints for 0.5 to 0.95. Default 0.75; a risk can set its own (fraud fully stops money: 0.85). LLM confidences are
not calibrated: if they all come back 0.9, switch to asking three times and using the share of yes answers.

| Risk | Effect from the message | Team |
|---|---|---|
| payment dispute | money waits for staff (approval); a dispute in the **billing records** fully stops money | Order to Cash |
| fraud signs | no money on the order (hold) | Order to Cash |
| legal threat | money waits for staff | Customer Care |
| safety | money waits for staff; the email asks them to stop using the item | Quality |
| other concern | a case for a person | Customer Care |

**Emails are worded to be right even if the check was wrong:** "If you've opened a dispute with your bank…", not
"You mentioned a dispute". **One case per risk**, whoever raised it.

**Enforced inside the money tools.** `database.money_hold` is checked by every money tool, so the table, the agent
and staff all get it (principle P6). Holds live in the `holds` table.

**Information only: topics.** human agent, product, website, delivery, ordering, account, billing, other (from the
file). They never change an action.

## Live results (23 Dec, 30 of 33 messages; the 3 safety messages hit the daily limit)

| Group | Result |
|---|---|
| Real disputes (10) | 10 caught; confidence 0.75 to 0.99 |
| Fraud (3), legal (3) | all caught, 0.98 to 0.99 |
| Look-alikes (14), incl. "I checked my bank account…" | 0 taken for a dispute, fraud or legal threat at any threshold |
| False alarms | 3, all `other_concern` (a case for a person, no money effect) |
| Word list (PR 40, closed) on the same set | 22/33, missed 6 of 10 disputes |

Changes from these results: default threshold 0.7 (margin under the lowest real case, 0.75); `other_concern`
narrowed, with its own threshold 0.9. Still to measure live: the 3 safety messages and the narrowed
`other_concern` (rerun `python scripts/eval_risks.py`).

## The caution rule (class 7)

A request for a person, from the judge or the agent, must leave something for the person to decide:
- a listed risk with a quote that code found, or
- something code couldn't prove or settle: an unproven claim, an amount over a limit, an unclear order, goodwill
  over the budget.

"Nothing left to decide" means that **each customer request has an answer** ([requests.md](requests.md)), not only that
some action ran. If each request is answered by an action or a record (for example the duplicate was refunded in an
earlier case), the staff request is **dropped and logged** (`caution_dropped` in the plan
notes, "Agent: staff request dropped" in the trace). The email then says what the records show: "the duplicate
charge was already refunded ($39 on 22 Dec)".

| Where | Code |
|---|---|
| Judge | `workflow.nothing_left_open`, `workflow.apply_judgment` (new `review_topic` field) |
| Agent | `agent_behind.check_plan` (risk reason codes need a quote), `agent_behind.execute` (a staff request is dropped only when `customer_requests.all_answered`) |
| Holds | `database.money_hold`, `database.add_hold`, `workflow.place_holds` (before the table), `workflow.apply_risks` |
| Email | `emails.risk_lines`, `emails.settled_line` |

## Tests and golden cases

- `tests/test_risks.py`: the closed question, quote grounding, a disputed charge holding every money tool, order vs
  case scope, the agent unable to pay on a held order, staff requests dropped after a proven refund and kept when
  something is open, the judge raising a risk.
- `scripts/eval_risks.py` on `live_tests/risk_phrasings.yaml` (33 labelled messages): live numbers per threshold.
- Golden: **R01** (stated dispute: the replacement waits for staff, Order to Cash case), **R02** (dispute only in the records: same, and
  the email says what the records show), **R03** (trading-standards threat: refund waits for staff), **A08** now
  closes automatically (duplicate already refunded).

## Known limits

- Offline mode reads risks and the meaning check with `mock_words` from the config, so offline numbers only test
  the plumbing. Only `python scripts/eval_risks.py` (live) measures the real check. **Not run live yet.**
- The meaning check adds one LLM call per raised risk (rare), within the free-tier token limit.
- Releasing a hold is a staff action outside Kintsugi for now (set `released_at`); there is no button yet.
- The caution rule can swing too far the other way; watch for a real reason that gets dropped in live runs.
