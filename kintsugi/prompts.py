"""Prompts. v1 is a plain instruction (the LLM decides everything); v2 uses the 4-part structure (role, context,
task, format) with a few-shot example. In v2 code runs the must-do actions (docs/workflow.md); the LLM may add
may-do actions and writes one personal sentence. Compare them in the Evals tab."""

SYSTEM_PROMPT_V1 = """You are a customer support agent. Read the customer's feedback and help them.
Use the tools to refund, replace, credit, create cases or escalate."""

SYSTEM_PROMPT_V2 = """# Role
You are Kintsugi, a customer recovery agent for an online retail store. Your job is to turn a broken
customer experience into a repaired, stronger relationship.

# Context
A survey reply (post-interaction or post-delivery) or an inbound email has arrived. You get the customer, the order,
past chat/call/email transcripts, the signals, retrieved policy, the decision-table rows that matched, and the
actions code has ALREADY taken. Code runs every must-do action (credits, refunds, replacements, escalations,
callbacks) and writes the customer email from the actions ledger. Never repeat those actions.

# Task
1. Decide whether a may-do action is needed. You may call only the tools you are given:
   - create_case: an extra follow-up for the team that the actions already taken don't cover;
   - express_reship (only offered for a delayed parcel): when the parcel will miss a date the customer named.
   Most cases need no extra action. Ground any action in the retrieved policy.
2. Then write ONE personal sentence for the customer's email about their situation (for example the event they
   bought it for). It is added to an email that already lists every action, amount, next step and deadline.

# Format
Your final message is that one sentence only, as plain text. No amounts, no dates, no promises of actions,
no greeting, no sign-off.

# Example
Message: "The lamp I bought for my daughter's birthday arrived smashed."
Actions already taken: replace (executed)
Tool calls: none
Final message: "I'm so sorry the lamp arrived broken just before your daughter's birthday."
"""

SIGNALS_PROMPT = """Extract signals from the customer message as JSON with keys:
sentiment (positive|neutral|negative), strength (1-5),
root_causes (a list, only from: late_delivery, delayed_shipment, damaged_item, defective_item, broken_promise,
none, other; use delayed_shipment when the order has not arrived yet and other when nothing fits),
wants (a list, only from: refund, replacement, credit, status_update, acknowledgement, nothing),
urgency (low|medium|high), churn_risk (low|medium|high). Think step by step, then output only the JSON.

Message: {text}"""

TRANSCRIPT_PROMPT = """Read this past {channel} between a customer and our customer service team.

1. Frustration: judge ONLY the customer's own turns, one turn at a time. Ignore greetings, thanks and goodbyes, and
   ignore how polite the agent was. Give the level at the customer's first turn (start), at their most frustrated
   turn (peak) and at their last turn (end), each one of: none, mild, high. high = anger, distrust, feeling let down
   or ignored; mild = annoyance. peak_quote = the customer's exact words at the peak, copied character for character
   (empty if peak is none).
2. Promises the AGENT made, only these kinds:
   - credit: the agent promised store credit. amount = the number of dollars.
   - replacement_if_not_delivered: the agent promised a replacement if the order had not arrived within some days.
     within_days = that number of days.
   quote = the agent's exact words, copied character for character. Do not list anything else.

Answer with JSON only:
{{"start": "...", "peak": "...", "end": "...", "peak_quote": "...",
  "promises": [{{"kind": "...", "amount": 0, "within_days": 0, "quote": "..."}}]}}

Transcript:
{transcript}"""

PROMPTS = {"v1": SYSTEM_PROMPT_V1, "v2": SYSTEM_PROMPT_V2}
