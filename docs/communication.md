# Customer communication standard

How Kintsugi talks to customers. This is separate from the operations policy in `knowledge/policies.md` (which RAG retrieves); this file is for people, and `templates/emails.yaml` is what the code fills in.

## Every email must

- greet the customer by first name;
- state each action taken, with its amount;
- state the next step, who takes it and by when;
- never include internal notes, ticket text, the customer's own message or card numbers.

Every fact comes from the actions ledger. The only LLM-written text is `personal_line`: one sentence about the customer's situation, with no amounts, dates or promises. The output guardrail checks it; if it fails it is dropped and the rest of the email still goes out.

## Credits

The total first, then one clause per credit type: "We've added $15 to your account: the $10 you were promised on your call, which we should have applied earlier, plus $5 for the late delivery." A single credit has no breakdown. The ledger keeps the two credits as separate rows (`credit_type` promised and goodwill).

## Templates

| Template | When |
|---|---|
| `resolved` | Everything finished, nothing pending |
| `actions_taken` | Actions done and a staff step follows (callback, tracking update) |
| `waiting_approval` | An action waits for staff approval (money above the tier limit) |
| `need_photo` | A damage claim above $10 arrived without a photo: what we need and what happens once we have it |
| `held_next_step` | Nothing more could be done automatically (goodwill cap, root cause `other`); a person will reply |
| `held_nothing_done` | Blocked message or a run failure |
| `thanks` | Positive feedback |
| `follow_up` | Staff approved or rejected a waiting action |

## When a follow-up goes out

- an action that was waiting is approved or rejected (built: `tools.decide`);
- staff change or cancel what the first email promised (later);
- a promised deadline is missed (later).

An escalation is a queue item, not an approval, so it sends no follow-up: the callback closes it.
