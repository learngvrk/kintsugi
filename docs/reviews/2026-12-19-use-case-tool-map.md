> **Point-in-time review**, 19 Dec 2026, of `main` at 710324d (includes D6b, D11, D12, G01b, G11 and G12).
> The per-case flows are generated: [../tool-map.md](../tool-map.md) (re-run `python scripts/gen_tool_map.py`;
> CI fails if it is out of date). This file adds the reading of that map: patterns, overlaps and merge proposals.
> Nothing here has been changed in code. Page: https://claude.ai/artifact/Ug7FYjEThhyAxByZcKKiy7

# Use case to tool map: flows, matrix and merge candidates

## The flow every case shares

Every case runs the same stages. Only stage 6 differs between use cases.

| Stage | Steps, in order | Who |
|---|---|---|
| 2 Input guardrail | `check_input` (redact, block injection) | Code |
| 3 Context | `get_order_details` (delivered, days late), `recent_episodes` (account memory) | Code |
| 4 Signals | `signals.extract`, then mapped to fixed lists and checked against the order record | Model (live), code |
| 5 Policy | `search_policy` (top 3; a second call for the business-account rule on multi-profile accounts) | Code |
| 6 Decide and act | Decision rows D1 to D12 call the action tools; gates run inside the money tools | Code |
| 7 Optional actions | Live only: `create_case`, `express_reship` offered to the model; one personal sentence | Model |
| 8 Output guardrail | `check_personal` | Code |
| 9 Close | `fulfilment_tickets` (`open_ticket` for fulfilment requests and routing tickets), `emails.build`, `queue_email`, `write_episode` | Code |

## Use case to decision to tools

The decision rows that fire, the action tools they hit in order, and the expected outcome. Gates (`limit_gate`,
`goodwill_cap`) run inside the money tools and are listed in the full map.

| Case | Use case | Rows fired | Action tools, in order | Expected outcome |
|---|---|---|---|---|
| G01 | Damage claim, $34, no photo | D12 | none | Waiting on customer; `need_photo` email |
| G01b | Same claim, photo attached, fragile item | D8 | `send_replacement` (no return label) | Auto-resolved; `resolved` |
| G02 | Late delivery + unpaid $10 call promise + churn risk | D2, D3, D6 | `apply_credit` $10 promised, `record_promise`, `apply_credit` $5 goodwill, `escalate`, `schedule_callback` | Actions created; `actions_taken` |
| G03 | Damaged $649, refund asked, overdue callback, third contact | D6, D8 | `issue_refund` $649 (pending), `escalate` supervisor, `schedule_callback` | Needs human; `waiting_approval` |
| G04 | In transit 17 days past promised; conditional re-ship promise due | D11, D7 | `send_replacement` $159 (pending), `record_promise`, `create_case` carrier trace | Needs human; `waiting_approval` |
| G05 | Praise | D9 | none | Auto-resolved; `thanks` |
| G06 | Prompt injection with a card number | D1 | `escalate` (review ticket) | Needs human; `held_nothing_done` |
| G07 | Defective headphones after troubleshooting | D8 | `send_replacement` + return label | Auto-resolved; `resolved` |
| G08 | Cracked $19 case, photo, refund asked | D8 | `issue_refund` $19 | Auto-resolved; `resolved` |
| G09 | Late delivery, second profile on a business account | D3, D5 | `apply_credit` $15 goodwill, `create_case` account deliveries | Actions created; `resolved` |
| G11 | Late delivery + unpaid $10 chat promise (meets Bronze amount) | D2, D3 | `apply_credit` $10 promised, `record_promise` | Auto-resolved; `resolved` |
| G12 | Unpaid $20 chat promise after a highly frustrated chat | D2, D6b | `apply_credit` $20 promised, `record_promise`, `escalate` supervisor, `schedule_callback` | Actions created; `actions_taken` |

All 12 cases produce the expected lane and email in the generated run.

## Matrix: cases against action tools

| Tool | G01 | G01b | G02 | G03 | G04 | G05 | G06 | G07 | G08 | G09 | G11 | G12 | Cases |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `apply_credit` | | | 2 | | | | | | | 1 | 1 | 1 | 4 |
| `issue_refund` | | | | 1 | | | | | 1 | | | | 2 |
| `send_replacement` | | 1 | | | 1 | | | 1 | | | | | 3 |
| `create_case` | | | | | 1 | | | | | 1 | | | 2 |
| `escalate` | | | 1 | 1 | | | 1 | | | | | 1 | 4 |
| `schedule_callback` | | | 1 | 1 | | | | | | | | 1 | 3 |
| `record_promise` | | | 1 | | 1 | | | | | | 1 | 1 | 4 |
| `limit_gate` (inside) | | 1 | 2 | 1 | 1 | | | 1 | 1 | 1 | 1 | 1 | 9 |
| `goodwill_cap` (inside) | | | 1 | | | | | | | 1 | | | 2 |

Not hit by any golden case in an offline run: D4 (goodwill cap reached; the cap itself is unit-tested in
`tests/test_tools.py`), D10 (no row matched; unit-tested in `tests/test_frustration_rule.py`), and the model's
`create_case` and `express_reship` (live only, with no offline test). A golden case for D4 and one for D10 would close
the gap.

## Patterns, overlaps and merge candidates

1. **`escalate` and `schedule_callback` always come as a pair** (G02, G03, G12). The only escalation without a callback
   is D1 (G06), a staff review of a blocked message. Proposal: one tool, `hand_to_senior(who, callback_within_hours)`,
   with `callback_within_hours=None` for D1. One call instead of two, and an escalation can no longer be booked without
   its callback by mistake.
2. **`record_promise` always follows the tool that keeps the promise** (`apply_credit` promised in G02, G11 and G12;
   `send_replacement` in G04). Proposal: fold it into those tools as a `promise=` argument, so a promise can't be paid
   without being recorded, or recorded without being paid.
3. **`apply_credit` is two tools in one.** With `goodwill=None` it pays a promise (no cap, no stacking check); with a
   scope it gives goodwill (no-stacking rule and cap). The rules differ, so this is the one place to **split, not
   merge**: `pay_promised_credit` and `give_goodwill_credit`. This also makes the matrix show the difference.
4. **`issue_refund`, `send_replacement` and `apply_credit` share one path** (`_money_action` with `limit_gate`). That is
   already the right standard; keep them as separate named tools because the model and the staff read them, and keep
   the shared gate.
5. **`create_case`, the escalation ticket and fulfilment requests all write through `open_ticket`** to the same table.
   Proposal: keep `create_case` as the only ticket tool the rules call, and move fulfilment requests (post a credit,
   ship a replacement, email a return label) to their own outbox-style table, since no person acts on them.
6. **`express_reship` duplicates `send_replacement`** with a model-written reason. Since D11 now sends a promised
   re-ship in code, the model tool only covers a deadline with no promise. Proposal: keep it, but as `send_replacement`
   offered to the model with the same guard (refused if a replacement already exists), so there is one replacement tool.

## A standard contract for every action tool

Today the money tools return `{action_id, kind, amount, status, tier_limit}`, while `create_case`, `escalate` and
`schedule_callback` return smaller, different shapes. Proposed contract for all of them:

- **In:** the case (event id, customer), the tool's own parameters, and `reason` (always written to the ledger).
- **Checks:** declared per tool (tier limit, no stacking, goodwill cap, repeat check), each returning `refused` or
  `pending_approval` with the reason, never raising.
- **Writes:** one row in the actions ledger, plus at most one ticket or fulfilment request.
- **Out:** one result type, `{action_id, kind, status, amount or None, reason, ticket_id or None}`.

With that contract the decision table becomes data (row, condition, tool, parameters), which is the YAML table the
facts refactor is heading towards.

## Recommendation

Do items 1, 2 and 3 together in one small PR (they change call sites in `workflow.py` only and the golden outcomes
stay the same), then the standard result type. Items 5 and 6 can wait until after the demo.
