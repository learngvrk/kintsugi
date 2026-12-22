# Design review against agentic AI engineering standards (19-22 Dec 2026)

Read-only review of `main` 710324d plus PRs 19 and 20 and Ranjith's local edits (the "intended" design), followed
by two rounds of questions. Ratings and findings are as found on 19 Dec; the decisions column shows what Ranjith
chose. Evidence was gathered with probe scripts on a throwaway database.

## Ratings

| # | Area | Rating | Main reason |
|---|---|---|---|
| 1 | Architecture and scope | Adequate | v2 is a fixed pipeline where code acts; the may-do step was an unbounded LLM tool loop; v1 (LLM with every tool) still selectable |
| 2 | Tool design | Adequate (v2) / Weak (tool layer) | Money tools accepted negative amounts, refunds above the order value and another customer's order |
| 3 | Prompt and context | Weak | Prompts labelled only `v2`; every raw transcript in the prompt; signals JSON only partly checked |
| 4 | State, memory, data | Adequate | Ledger is the source of truth, cap check and write in one transaction; evals wipe the demo DB; PII in traces |
| 5 | Reliability | Weak | No timeouts or retries; no idempotency (same event twice = 2 replacements, 2 emails) |
| 6 | Safety and control | Adequate (limits) / Weak (approval, injection) | Approval could be acted on twice; raw PII to the LLM; phrase blocklist; LLM sentence could promise in words |
| 7 | Evaluation and testing | Adequate | 260 offline tests + CI; mock scores grade themselves (keyword list written with the golden texts) |
| 8 | Observability | Weak | Good per-case decision trace; no spans for money tools, no cost, no prompt hash or model id in the trace |
| 9 | Cost and latency | Adequate | Most decisions in code; a 5/5 with no text still costs LLM calls |
| 10 | Maintainability | Adequate | Rules and numbers moving to YAML; three rule implementations; unpinned deps; Groq hardcoded |
| 11 | Operational readiness | Missing | Demo only (by design: capstone, not production) |

## Findings and status

| ID | Finding | Severity | Status |
|---|---|---|---|
| F1 | `tools.decide` had no status check: double approve = 2 fulfilments, 3 emails | High | Fixed (step 1) |
| F2 | Raw message (card numbers) and transcripts sent to the LLM | High | Fixed (step 1): `guardrails.redact` on every prompt |
| F3 | Money tools: negative amounts, refund above the order, another customer's order | High | Fixed (step 1) |
| F4 | Re-running an event duplicated actions and emails | High | Fixed (step 1): `database.claim_event` |
| F5 | LLM sentence could make commitments in words | High | Fixed (step 1): commitment words dropped |
| F6 | v1 full-autonomy path still in code | High | Fixed (step 2): v1, the planner and the may-do loop deleted |
| F7 | Photo request hid an escalation under "waiting on customer" | High | Fixed (step 1): team work comes first |
| F8 | May-do loop unbounded | Medium | Fixed (step 2): one JSON answer, checked, caution only (`agent._live_judge`, `workflow.apply_judgment`) |
| F9 | Goodwill cap scope decided by which RAG chunk was retrieved | Medium | Fixed (step 2): `goodwill.business_account_scope` in `rules/policy.yaml` |
| F10 | Two sources for thresholds (hot reload vs POLICY) | Medium | Fixed (step 0): table read once per process |
| F11 | Trace can't tell runs apart (prompt hash, model id, policy hash) | Medium | Fixed (step 2): "Versions" line in every trace (prompt hash, model, policy and table hash); step 3 writes it into each results file (`evals.versions`) |
| F12 | Mock "agent 90% vs rules 40%" is not evidence about the LLM | Medium | Tooling done (step 3): `python evals.py --messages live_tests/messages.yaml`, [live-testing.md](../live-testing.md). Open until the squad's messages have run live |
| F13 | Thin, non-adversarial golden set | Medium | Open and axial coding after step 3 |
| F14 | Evals wipe the demo database | Medium | Fixed (step 3): evals use `data/evals.db` via `database.use_db` |
| F15 | Signals JSON values not validated | Medium | Fixed (step 2): `signals.check` rejects labels outside the lists |
| F16 | Every transcript in the prompt | Medium | 30 days |
| F17-F21 | Pin deps, one LLM factory, spans for money tools, staff identity (withdrawn: no production), injection blocklist | Low | One LLM factory with timeout and retries (`kintsugi/llm.py`) and the injection blocklist (now noted, not blocked) fixed in step 2; the rest 60 days |

## Decisions (Ranjith, 22 Dec)

1. The may-do loop becomes **one structured LLM answer** (priority, callback, send to a human, customer's date, one
   sentence). The LLM may only make a case **more careful**; it never lowers a decision and never touches money.
2. Keep the LLM sentence with the stricter guard; test it once with a blind A/B among the squad.
3. An approval is decided once.
4. **Rules in front**: survey score 4 or 5 with no text gets the thank-you template and no LLM call.
5. Prove the LLM's value with a **live run on new messages** written by teammates. Label mock numbers as mock.
6. **Stop blocking on injection phrases**: redact PII, note a suspected injection in the trace, let the case run.
   The customer's amount is never read as an amount (refunds are the order price, credits are policy amounts), so
   "$100" and "$500" are treated the same.
7. 9-message fixed demo feed from golden cases, with a CI test for the 4 / 2 / 3 outcome.
8. Build the **product review** invitation (public review, not a survey), one out-of-policy rule and golden case;
   drop "reopen case".
9. A second Groq key is used automatically when the first runs out (no mock fallback).
10. CI fails when a decision-table row has no golden case (add D4, D10).
11. Express re-ship and "optional case" are business rules, not LLM reasoning: re-ship becomes a rule row and the
    LLM only extracts the customer's date. RAG explains, the table decides.
12. The decision table is published as part of the policy: a readable "Decision rules" page generated from the
    YAML. Two policy documents: **CSC** (what to offer) and **OTC** (what is allowed: refunds, replacements, returns,
    carrier, warranty, approval limits).
13. Close steps (lane, tickets, email, trace, episode) stay plain functions, not sub-agents; in production they
    become workers fed by one "case decided" event.

## Not checked

Live LLM behaviour (no live runs in the review), the Streamlit UI code in depth, PR 18's generated tool map, Qdrant
indexing in live mode, LangSmith data, performance beyond a handful of cases.

## Step 2 changes beyond the findings (22 Dec 2026)

- **D0** rules in front: a survey of 4 or 5 with no comment gets the thank-you without an LLM call (new golden case G05b).
- **D7-reship**: express re-ship is a rule row. The LLM only reads the customer's date (`signals.deadline`, kept only if it is a real date within 90 days); the row fires when the parcel is late, not delivered and the date is within `EXPRESS_RESHIP_WITHIN_DAYS` (10).
- **D10-ask**: an unmatched request for money goes to a person, whatever its tone. G06 (the $500 injection demand) now lands there: one review case, nothing paid.
- **D1 removed**: nothing is blocked on phrases. PII is redacted; a possible injection is a trace note and a line on the review case.
- If the judge's answer fails its check, the table's actions and email stand and the case gets a human review.
- Checks: 337 tests pass (1 known xfail, G08); mock golden set 12 of 13 (G08 sentiment, unchanged).

## Step 3 changes (22 Dec 2026)

- Evals run on their own database (`data/evals.db`); the demo data is never wiped (F14).
- Every eval run writes `eval-results/<UTC time>-<mock|live>-<golden|messages>.json` with git commit, prompt hash, model, policy hash and table hash. Mock files are git-ignored; live files are committed as evidence.
- `GROQ_API_KEY_2`: a backup key used automatically when the first fails after its retries (same model, still live).
- The squad's messages: `live_tests/messages.yaml` (checked before any LLM call), run with `python evals.py --messages ...`, reviewed by open and axial coding ([live-testing.md](../live-testing.md)). The README has a "Try it live" section.
- Checks: 348 tests pass (1 known xfail).


## First live run after steps 0-3: failure classes (22 Dec 2026)

Evidence: `eval-results/20261222T054209Z-live-messages.json` (2 example messages, commit 6508847, Groq
`gpt-oss-120b`). Actions were right on both; no errors. Ranjith's standard: fix the class, not the instance.

| Observed | Failure class | Fix (the class) | How evals catch it next time |
|---|---|---|---|
| EX-01: the held email dropped Marcus's booked callback | Each template wrote its own "what happens next", so a new mix of actions could lose one | The email's content is composed from the ledger for every template (`emails.next_steps`); templates set only subject, opening, closing | `test_emails.py` checks all 255 combinations of the 8 customer-facing items |
| EX-01: the judge sent the case to a human for a "pending goodwill credit adjustment" that didn't exist | LLM flags weren't grounded in anything | Every flag must quote the customer's words; code finds the quote in the message or transcripts or drops the flags (`workflow.ground_judgment`) | Unit tests; `judge_flagged_rate` and `judge_dropped_rate` in every eval run |
| EX-02: "next Friday" (said on a Tuesday) became Wednesday 23 Dec | The LLM was doing date arithmetic | The LLM copies the phrase (`deadline_phrase`); code resolves it (`kintsugi/dates.py`) | `test_dates.py` (25 phrases, including the live one) |

These replace PR 26, which patched the three instances.
