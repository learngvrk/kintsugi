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
| late delivery | order dates: delivered more than the threshold after the promise | a credit at the tier goodwill amount, inside the budget (the same amount the late-delivery row D3 pays) |
| damaged | photo attached, item above the photo threshold | the damage rule (level 1) |
| goodwill | one of the recorded failures above | credit inside the budget (level 2) |
| not as described, wrong item, other | nothing to check | staff (level 3) |
| any refund or replacement after the refund window (checked in the tools, `tools.after_window`, so the table can't skip it) | delivery date | staff, with the number of days and "no photo" in the action (level 3) |

## Where each part lives (one source each)

| Part | File | Read by |
|---|---|---|
| Numbers: tier limits, goodwill budget, refund window | `rules/policy.yaml` | code (tools, rules) and the policy text |
| Owed-by-records rules | `rules/decision_table.yaml` | code |
| The rule in words | `knowledge/policies.md`, "Who can approve what" (numbers filled from `rules/policy.yaml`) | the LLM, staff, the squad |
| This design | `docs/design/authority.md` | engineers |

Later this splits along the two policy documents planned in the roadmap: level 1 is mostly order-to-cash (OTC),
level 2 is the customer support centre (CSC).

## Status (built)

| Piece | Where |
|---|---|
| Money records | Money in: `payments` (charges, owned by order to cash). Money out: `refunds` (refunds, credits, replacements by anyone, with status `pending_approval -> approved -> paid`, or `rejected`; `reverses` names the charge a duplicate refund reverses). One view, `customer_transactions`, joins both; `database.transactions`, `open_duplicate_charges`, `paid_back` and the goodwill cap read only the view |
| One write path | `database.insert_money_action`: every money tool writes its actions-ledger row and its `refunds` row in one transaction; `database.decide_action` moves both on a staff decision; `database.mark_paid` when fulfilment sends it out. The ledger (what Kintsugi did) and the money records (what happened to the money) can't disagree |
| Level 1 in the table | row **D13** "Refund a duplicate charge" -> `handlers.refund_duplicate_charges` -> `tools.refund_duplicate_charge` (refunds that charge, once; `refunds.reverses` and `actions.ref` keep the charge id; up to the tier refund limit) |
| Agent reads billing | read tool `payments(order_id)`, customer-scoped: every row of `customer_transactions` for the order (charges, and refunds/credits/replacements with status and who made them) plus open duplicate charges. Before this, it saw charges only, so after an earlier case refunded Priya's duplicate it proposed the refund again (live, 22 Dec) |
| Order of checks | `check_plan` checks the records (order, window, open duplicate, recorded failure) before the evidence quote, so the reason staff see is the one that matters; each dropped action's quote and reason are kept in the trace (`Agent plan (checked by code)` data) |
| Reason codes and proof | `agent_behind.check_plan`: `duplicate_charge` -> billing records; `damaged` -> photo; `goodwill` / `late_delivery` -> `recorded_failure` (late per order dates, 2+ contacts on the order, an overdue unkept promise, high frustration quoted from a past contact) and not `already_compensated`; anything else -> staff |
| Who pays | `agent_behind.execute`: authority `proven` runs up to the tier limit, `budget` goes through `apply_credit` (goodwill amount, cap, no stacking), `staff` waits for approval |
| Metric | `evals.summary` `agent_paid_without_staff_total`; per case `agent.paid_without_staff` in results files |
| Risks that stop money | A payment dispute (stated by the customer, or open on the charge in `payments`) or fraud signs hold all money on the order; a legal threat or safety issue makes money wait for staff. Checked inside every money tool (`database.money_hold`). See [risks.md](risks.md) |
| Golden | A07 (Priya: duplicate found in the records, refunded without staff), A08 (Lena: duplicate already refunded, nothing owed), A03 (Diego: no second charge, staff) |

Known limits:
- The mock agent shows that the checks and tools work, not that the live model picks the right reason; that needs
  live runs (repeat the agent cases 3 times).
- D13 is not reached by a golden case of its own (Priya's duplicate is used by A07 in the same golden run); it has
  unit tests (`tests/test_agent_behind.py`).
- Goodwill proof checks the order the agent names. It does not yet judge whether the failure is the one the customer
  is unhappy about.
