# The issue list: each problem and each request belongs to one order

*Approved by Ranjith on 2026-12-29. Status: all four steps are built. The order rules run once for each order. Steps 3 and 4 are
not proven live yet.*

## The problem and the decision

Kintsugi must know which problem and which request belong to which order. Before step 3, it kept one flat list of causes and one flat list of wants for the full message. The rules then acted on the order that the message came in about.

**Example.** Elena writes about her mug order (O1003): "The glass vase arrived cracked. I want a refund for the vase." The vase is order O1012. In an offline test with the LLM reading typed in, Kintsugi refunded the mugs. For a Gold customer, it paid the $34 without staff.

**Decision.** The first read returns a list of issues. Each issue has its own order, cause and requests. The decision table then runs once for each order.

## The issue list

The LLM reads and quotes. Code checks each field and sets the status.

| Field | Filled by | Check in code |
| --- | --- | --- |
| `order_id` | LLM | It must be an order of this customer. If it is not clear, it stays empty. |
| `cause` | LLM | It must be in the current list of causes, or `other`, or `none`. |
| `quote` | LLM | The words must be in the message. |
| `requests` | LLM | The same checks as today (kind and quote). |
| `status` | Code | `verified` when a record proves the cause. If not, `customer_reported`. |

- **No confidence number.** The LLM's own confidence is not proof, so no rule reads it.
- **A request without a problem is valid.** "Cancel my order" gets the cause `none`.
- **A request is never lost.** If code drops an issue, its requests stay on the request list.
- **Status blocks nothing new.** The photo rule and the 30-day rule stay as they are. A customer's word that an item stopped working is still enough within 30 days.

**When the customer withdraws a request.** Kofi writes: "Please ignore my email from yesterday about a refund. All good." The LLM marks this request as `withdrawn` and quotes the words. Then code does this:

- If no earlier case or payment for this customer is open, the request needs no answer and the case can close.
- If one is open, for example a refund that waits for approval, staff get a note to stop it. Code does not cancel it.
- A withdrawn request never starts an action. It does not remove the other requests in the message.

## How the rules run

1. **Once at the start:** pay a promised credit and find overdue callbacks (D2, D6-overdue).
2. **Once for each order:** the order rules (D11, D13, D12, D8, D3, D7). Each run sees only the causes and requests of that order. The order of the message always gets a run.
3. **Once at the end:** escalation, then the agent, a person or the feedback log (D6, D10, D9). Then the request check of today.

The rows in the table do not change. Each row only gets a new label, `scope: order` or `scope: case`. A message about one order must give the same result as today.

An issue with no clear order gets no order run. Its request stays open and goes to staff, or to the agent if no rule acted.

**These parts also work for each order:**

- The email names the item of each action. The subject names the orders with a problem or a request.
- The photo request and the tracking status.
- The tickets for Quality and Logistics.
- The lasting money hold for a risk. It is on each order in the message.

**Details that the build made clear**

- A message about one order uses the flat labels, as before. All golden cases give the same result.
- A message that came in without an order still goes to the agent. The agent finds the order, as before.
- A refund or replacement request with no clear order: staff approve each refund or replacement in that message.
- Two late orders in one message get one goodwill credit. Credits never stack.
- The agent has the same photo rule. It can't propose a refund or replacement that the customer only takes back.
- If a request is taken back and a damage or defect is the only problem on that order, no replacement goes out.

## Tests, build steps and limits

**Pass conditions**

- Offline: each current golden case gives the same result as before.
- Offline: new cases with two orders pass. One is the vase example. One mixes a refund and a replacement. Two more withdraw a request, with and without an open refund.
- Live: the 24 axial coding cases have the correct lane in at least 23 cases. The "before" score is 23 of 24 (29 December, with PR 50). Kofi's case (AX-02) is the one error.
- Live: a new score shows how many requests got the correct cause and the correct order. Your private cases stay the fair test.

**Build steps, one pull request each**

1. Add the tests and the new score. The vase test fails at this point, and that is correct.
2. Add the issue list to the first read, and show it in the trace. The rules did not use it in this step. Do a live run to check the reading.
3. Run the order rules once for each order. Change the email, photo, tickets and holds.
4. Make the `submit_plan` form strict: `requests` is required, and types come from fixed lists.

The flat `wants` list stays until step 3 is proven live. In the run of 28 December, it filled the gap when the LLM listed no credit request.

**Not in this design**

- The output guardrail word list, more promise types and reranking of policy search.
- New causes such as `missing_item`. A cause without a rule changes nothing. Add it together with its rule.
- Repeat contacts and earlier frustration (D6) are counted for the order of the message only.
- "Open from before" counts every earlier staff case of this customer. Kintsugi has no step that closes a case yet, so
  a withdrawn request can give staff a note that they do not need.
- If one order is solved and one request stays open, staff get the open request. The agent does not investigate it.

## Decisions (Ranjith, 29 Dec 2026)

1. **The tier limit applies to the total of the full message**, for each kind of action (refund, replacement, credit).
   Before, it applied to each action. With two orders, a Silver customer could get two refunds of $60 without staff, although the limit is $75.
2. **One photo and two or more damaged orders: staff approve.** Code prepares the actions. A photo belongs to the
   message, not to an item.

## Code

| Part | Where |
|---|---|
| The prompt fields: `issues`, and `issue` and `withdrawn` on each request | `prompts.SIGNALS_PROMPT` |
| The checks, the status and the links | `kintsugi/issues.py` |
| One run of the rules for each order | `kintsugi/per_order.py`, `rules.evaluate`, `scope` in `rules/decision_table.yaml` |
| The limit for the full message | `tools._gate` |
| Withdrawn requests | `customer_requests.close_check` |
| The strict form of the agent | `agent_behind.plan_form` |
| Cases | `live_tests/issue_cases.yaml` (IS-01 to IS-09) |
| Offline tests with a perfect reading, and the list of open gaps | `tests/test_issues.py` |
| Scores | `evals.reading_score`, `evals.orders_right`, `evals.message_scores` |
