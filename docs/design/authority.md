# Who can approve what: records prove it, code checks the limit, staff handle the rest

*Agreed with Ranjith on 2026-12-22, after a live run where the agent proposed refunding Diego's whole $19 order for
a "double charge" that the billing records don't show.*

## The rule

Every refund, replacement or credit follows one rule, whether a table row or the agent proposes it:

1. **Records prove it.** A fact in our data (billing, order dates, a photo, the contact history) shows the customer
   is owed this, or that a real service failure happened. The customer's message alone is never proof.
2. **Code checks the limit.** The tier auto-approve limit for what is owed, and the goodwill budget for goodwill.
3. **Staff handle the rest.** No proof, or above the limit: the approval queue, with what was and wasn't proven.

## Three levels

| Level | What it is | Proof (records) | Limit (code) | Who acts | Otherwise |
|---|---|---|---|---|---|
| 1. Owed | The customer is entitled to it | billing (duplicate charge), order dates (late), photo (damage) | tier auto-approve limit (`rules/policy.yaml` `tier_limits`) | a decision-table row | staff |
| 2. Goodwill | Nothing is owed, but we want to keep an unhappy customer (Kintsugi's purpose: reduce churn) | a recorded service failure: late per order dates, repeat contacts on the same order, a broken promise, frustration quoted from a past contact | goodwill budget: tier amount, `cap` per `window_days`, no stacking (`goodwill` in `rules/policy.yaml`, enforced in `tools.apply_credit`) | the table, or the agent | staff |
| 3. Unconfirmed | A claim we can't check | none available | - | the agent proposes | always staff |

The tier limit stays at level 1 even when the proof is perfect: it is a ceiling on cost, not a test of truth. A proven
$649 refund for Tom still goes to a supervisor.

## Why not let the LLM decide money?

A decision made by an LLM is only as safe as its worst run, and we can't test our way to "right every time". A fact
in a record is checkable, repeatable and auditable. So the LLM does what rules can't (work out which order the
customer means, find the record, quote it) and code does what an LLM shouldn't (confirm the record, apply the limit,
pay). This is the same principle as everywhere else in Kintsugi: the LLM reads, code decides.

## Proof per reason (what the agent must point to)

| Reason the agent gives | Code checks | If it holds |
|---|---|---|
| duplicate charge | `payments`: a second charge on the order that no refund reversed | refund **that charge**, once (level 1) |
| late delivery | order dates: delivered more than the threshold after the promise | the late-delivery rule (level 1) |
| damaged | photo attached, item above the photo threshold | the damage rule (level 1) |
| goodwill | one of the recorded failures above | credit inside the budget (level 2) |
| not as described, wrong item, other | nothing to check | staff (level 3) |

## Where each part lives (one source each)

| Part | File | Read by |
|---|---|---|
| Numbers: tier limits, goodwill budget, refund window | `rules/policy.yaml` | code (tools, rules) and the policy text |
| Owed-by-records rules | `rules/decision_table.yaml` | code |
| The rule in words | `knowledge/policies.md`, "Who can approve what" (numbers filled from `rules/policy.yaml`) | the LLM, staff, the squad |
| This design | `docs/design/authority.md` | engineers |

Later this splits along the two policy documents planned in the roadmap: level 1 is mostly order-to-cash (OTC),
level 2 is the customer support centre (CSC).

## Status

- Built: the billing records (`payments` table, `database.open_duplicate_charges`), seeded with Priya's open
  duplicate (O1007), Lena's already-refunded one (O1010), and Diego charged once (O1006).
- Next (second PR): the agent's `payments` read tool, the duplicate-charge table row, reason codes with these checks,
  goodwill from the agent inside the budget, golden cases per level, and a "paid without staff" metric.
