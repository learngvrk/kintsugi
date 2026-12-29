# The request list: a case closes only when each request has an answer

*Decided with Ranjith on 2026-12-28. In two live runs (26 and 27 Dec), code looked at actions ("was something paid?")
and not at requests ("did each request get an answer?"). Example A01: Priya asked for a new watch band. Code refunded a
duplicate charge of $39, dropped the request for a person, and closed the case.*

## The flow

1. **First read (LLM).** The signals form has a field, `requests`. Each request has a kind, an order and the customer's
   exact words. The LLM gets the list of the customer's orders (id, item, status). Code drops a request if its words are
   not in the message, and drops an order that is not this customer's.
2. **Table and agent.** They act as before. The agent adds the order, the reason and the record to each request. It can
   add a request. It can't remove one.
3. **Prepare (code).** The customer asks for a refund or a replacement, and the agent only asks for a person: code
   prepares the action, and staff approve or reject it.
4. **Request check (code).** Each request gets one state. No LLM decides this.
5. **Last check (LLM, the judge).** It can add a request that the first read missed. That request goes to staff. The case
   is not routed a second time, because money can already be paid.

## The states

| State | Meaning | Can the case close on its own? |
|---|---|---|
| `action` | An action did what the customer asked, on that order | yes |
| `record` | A money record already answers it (checked by type) | yes |
| `asked` | We asked the customer for a photo | yes (lane Waiting on customer) |
| `person` | An escalation or a callback is booked | yes (lane Actions created) |
| `approval` | The action waits for staff | no |
| `open` | Nothing answers it | no: one staff case, and the email names the request |

## One request, one order (29 Dec 2026)

In the live run of 29 Dec (AX-01), Ingrid asked for a new kettle and asked when her tea tray arrives. The kettle was sent
and code closed both requests. Now only an action on the same order answers a request:

| Request | Order | Action | State |
|---|---|---|---|
| Send a new one | O3001 kettle | Replacement on O3001 | `action` |
| When is it coming? | O3002 tea tray | None on O3002 | `open`, goes to staff |

- With one order, there is no doubt: code uses it. With several orders and no clear one, the order stays empty. Then no
  refund or replacement can close the request.
- A photo request or a carrier trace is about the order of the message only.
- A credit goes to the account, so it can answer a credit request that has no order.

## Rules that stop a wrong close

- An extra charge is answered only by a refund that reversed a charge. It is not answered by a refund of the item.
- An item refund or replacement is answered by a record only if the agent names it and code finds it, paid or approved.
- If the first read says "refund" and the agent says "extra charge", an old record can't answer the request.
- A possible attack message never closes because of a record.

## Kinds

`refund`, `extra_charge`, `replacement`, `credit`, `status_update`, `question`, `other`. Kintsugi does not answer
a `question` itself: staff reply.

`other` is a request that Kintsugi has no action for: cancel an order, change an address, delete data. An unknown kind
also becomes `other`. It is always `open`, also when a call is booked, so staff always get it. If all requests are `other`
and the message names no problem, high churn risk does not book a call to win the customer back (AX-23).

## Code

| Part | Where |
|---|---|
| List, merge, states, staff case | `kintsugi/customer_requests.py` |
| Form fields | `prompts.SIGNALS_PROMPT` (`requests`), `agent_behind.submit_plan` (`requests`), `prompts.JUDGE_PROMPT` (`missed_request`) |
| Prepared action | `agent_behind.prepare` |
| Email | `emails.open_requests_line` |
| Tests | `tests/test_customer_requests.py` |
| Metric | `judge_missed_request_rate` in the evals: if it rises, tune the first read |

## Limits

Since step 3 of the [issue list](issues.md), the order rules run once for each order in the message. A request that the
customer takes back has the state `withdrawn` and needs no answer. If something from before is still open, its state is
`stop`, and staff get a note.

The first read is an LLM, so it can miss a request or list one that is not real. A missed request can close a case too
early. A false one sends a case to staff. Only live runs show how often this occurs.
