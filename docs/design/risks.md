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

## The design

**One closed question, asked every time.** The first LLM read (`prompts.SIGNALS_PROMPT`) must answer: *does the
message or the past contacts mention anything that should change or stop what we do?* The answer is a list from a
fixed set, each with the customer's exact words, or `none`. A missing answer is not `none`; it is recorded as
`unanswered` (`signals.check_risks`). Code keeps a risk only if its quote is really in the message or a transcript
(`workflow.ground_risks`) **and the words fit the topic**: each risk that holds money lists anchor words in `rules/policy.yaml` (a dispute needs words like "disputed", "chargeback", "my bank", "card provider"), checked by `workflow.risk_fits` for the first read, the judge and the agent alike. The rest are dropped and logged. Live, 23 Dec: the LLM called "I was charged twice" a payment dispute; the quote was real but no anchor fits, so it is now dropped. Each risk gets one case, whoever raises it.

| Topic | Effect | Team | What happens |
|---|---|---|---|
| `payment_dispute` | hold | Order to Cash | No money on that order, from anyone, until staff release it |
| `fraud_signs` | hold | Order to Cash | Same |
| `legal_threat` | approval | Customer Care | Money can go out, but waits for staff in this case |
| `safety` | approval | Quality | Same, and the email asks the customer to stop using the item |
| `other_concern` | review | Customer Care | A case for a person, with the quote |

The list, teams, labels and email lines live in `rules/policy.yaml` (`risks:`), one source. "Wants to close the
account" is not a risk: `churn_risk` already drives the retention callback (D6).

**Records first.** A charge marked disputed in `payments` (`dispute = 'open'`; the view shows it as `disputed`)
holds money on that order even if the customer never mentions it. In production this comes from the payment
provider's dispute feed.

**Enforced inside the money tools.** `database.money_hold` is checked by `issue_refund`, `send_replacement`,
`apply_credit` and `refund_duplicate_charge`. A hold returns status `held` and writes nothing; an approval risk
turns any money action into `pending_approval` with the reason. So the table, the agent and staff all get it,
the same way they get tier limits (principle P6). Holds are stored in the `holds` table: a `hold` is scoped to the
order (later cases on that order are held too), an `approval` to the case.

**Information only: topics.** The same read also tags what the feedback is about: `human_agent`, `product`,
`website`, `delivery`, `ordering`, `account`, `billing`, `other`. Topics never change an action; they go to the
trace for coaching, insight and spotting new themes. A full topic tree is later work (a batch job over saved cases).

## The caution rule (class 7)

A request for a person, from the judge or the agent, must leave something for the person to decide:
- a listed risk with a quote that code found, or
- something code couldn't prove or settle: an unproven claim, an amount over a limit, an unclear order, goodwill
  over the budget.

If every action in the plan was proven and is done, or the records already answer the claim (for example the
duplicate was refunded in an earlier case), the request is **dropped and logged** (`caution_dropped` in the plan
notes, "Agent: staff request dropped" in the trace). The email then says what the records show: "the duplicate
charge was already refunded ($39 on 22 Dec)".

| Where | Code |
|---|---|
| Judge | `workflow.nothing_left_open`, `workflow.apply_judgment` (new `review_topic` field) |
| Agent | `agent_behind.check_plan` (risk reason codes need a quote; a staff request about a duplicate the records settle is dropped, recognised by its reason code or by the refund or charge id it cites, `_settles`), `agent_behind.execute` |
| Holds | `database.money_hold`, `database.add_hold`, `workflow.place_holds` (before the table), `workflow.apply_risks` |
| Email | `emails.risk_lines`, `emails.settled_line` |

## Tests and golden cases

- `tests/test_risks.py`: the closed question, quote grounding, a disputed charge holding every money tool, order vs
  case scope, the agent unable to pay on a held order, staff requests dropped after a proven refund and kept when
  something is open, the judge raising a risk.
- Golden: **R01** (stated dispute: nothing paid, Order to Cash case), **R02** (dispute only in the records: same, and
  the email says what the records show), **R03** (trading-standards threat: refund waits for staff), **A08** now
  closes automatically (duplicate already refunded).

## Known limits

- Anchor words are a code check on the LLM's choice, not a second classifier: a real dispute in unusual words ("I asked Visa to claw it back") is dropped. Add such words to the list when live runs show them.

- The mock reads risks with a word list, so it shows the checks and holds work, not that the live model notices a
  dispute; that needs live runs on the squad's messages, with a per-topic catch rate.
- Releasing a hold is a staff action outside Kintsugi for now (set `released_at`); there is no button yet.
- The caution rule can swing too far the other way; watch for a real reason that gets dropped in live runs.
