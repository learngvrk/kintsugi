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
| F6 | v1 full-autonomy path still in code | High | Step 2: delete v1 and the old planner |
| F7 | Photo request hid an escalation under "waiting on customer" | High | Fixed (step 1): team work comes first |
| F8 | May-do loop unbounded | Medium | Step 2: one structured LLM answer |
| F9 | Goodwill cap scope decided by which RAG chunk was retrieved | Medium | Step 2: in `rules/policy.yaml` |
| F10 | Two sources for thresholds (hot reload vs POLICY) | Medium | Fixed (step 0): table read once per process |
| F11 | Trace can't tell runs apart (prompt hash, model id, policy hash) | Medium | Step 3 |
| F12 | Mock "agent 90% vs rules 40%" is not evidence about the LLM | Medium | Step 3: live run on teammate-written messages |
| F13 | Thin, non-adversarial golden set | Medium | Open and axial coding after step 3 |
| F14 | Evals wipe the demo database | Medium | Step 3 |
| F15 | Signals JSON values not validated | Medium | 30 days |
| F16 | Every transcript in the prompt | Medium | 30 days |
| F17-F21 | Pin deps, one LLM factory, spans for money tools, staff identity (withdrawn: no production), injection blocklist | Low | 60 days / step 2 |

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
