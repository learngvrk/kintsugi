"""Kintsugi memory, in three layers. See docs/memory.md for the story.

1. Short-term memory = WorkingMemory: the scratchpad for ONE autonomous run (one case).
   It starts empty when a survey reply / email arrives and fills up step by step:
   what came in, what was looked up, what memory said, what was decided and why, which tools ran.
2. Decision trace = that scratchpad saved when the run ends (table `decision_trace`).
   It is an AUDIT LOG: humans read it in the review queue, evals grade it, we debug with it.
   It is NEVER loaded into a prompt, so it costs no model tokens.
3. Long-term (episodic) memory = ONE LINE per case worth keeping (table `episodes`), kept per ACCOUNT:
   a large customer has one account with several profiles (people), and every profile's case reads
   the account's lines.
   problem -> what was done -> how it ended. Session 14: "the chat ends -> an LLM writes one line;
   saved in the customer's folder, not the whole chat". The NEXT case for the same customer reads
   at most MAX_EPISODES_IN_PROMPT of these lines (about 30 tokens each), never the trace.
   Each line ends with its trace ID ("Trace T-0001"): the model reads only the line; a human who wants
   the details follows the ID to the full log (Case view -> "Open a trace by ID").

4. Procedural memory = staff-approved lessons (table `lessons`): how to do the job, for EVERY customer.
   L1: the goodwill cap counts per profile, not per account (a different person on a large account is a
   different part of that organization). Read at the start of every run (~45 tokens per lesson).

Customer data (tier, orders, interactions, promises) is NOT memory: the business wrote it,
the agent only reads it with lookup tools.
"""
import json
from datetime import datetime, timedelta

from . import database as db

GOODWILL_CAP = 1          # goodwill credits per window (per profile, lesson L1) before we escalate instead
GOODWILL_WINDOW_DAYS = 30
EPISODE_LOOKBACK_DAYS = 90
MAX_EPISODES_IN_PROMPT = 3  # token budget: only the newest few one-line episodes are read

CAUSE_WORDS = {"broken_promise": "unkept promise", "damaged_item": "damaged item", "defective_item": "faulty item",
               "late_delivery": "late delivery", "delayed_shipment": "delayed shipment", "security_flag": "blocked message"}
OUTCOME = {"auto_resolved": "resolved automatically", "actions_created": "follow-up opened",
           "needs_human": "waiting for staff"}


class WorkingMemory:
    """Short-term memory for one case. Every step the agent takes is noted here, with its reason."""

    def __init__(self, event):
        self.event = event
        self.steps = []          # [{step, detail, why, data}]
        self.facts = {}          # anything a later step in this run needs (context, signals, episodes...)

    def note(self, step, detail, why=None, data=None):
        self.steps.append({"step": step, "detail": detail, "why": why, "data": data})

    def remember(self, key, value):
        self.facts[key] = value
        return value

    def as_pairs(self):
        """Old (step, detail) shape, kept for the UI's quick view."""
        return [(s["step"], s["detail"] + (f"  (why: {s['why']})" if s["why"] else "")) for s in self.steps]

    def save(self, lane, mode, prompt_version):
        """End of run: persist the scratchpad as the case's decision trace."""
        db.execute("DELETE FROM decision_trace WHERE event_id=?", (self.event["id"],))
        now = datetime.now().isoformat(timespec="seconds")
        for i, s in enumerate(self.steps, 1):
            db.execute(
                "INSERT INTO decision_trace (event_id, customer_id, step_no, step, detail, why, data_json,"
                " lane, mode, prompt_version, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (self.event["id"], self.event["customer_id"], i, s["step"], s["detail"], s["why"],
                 json.dumps(s["data"], default=str) if s["data"] is not None else None,
                 lane, mode, prompt_version, now))


# ---------- long-term: episodic ----------
def trace_id(event_id):
    return f"T-{int(event_id):04d}"


def event_id_from_trace(tid):
    """'T-0001' / 't1' / '1' -> 1 (or None)."""
    digits = "".join(ch for ch in str(tid) if ch.isdigit())
    return int(digits) if digits else None


def recent_episodes(account_id, days=EPISODE_LOOKBACK_DAYS):
    """Newest one-line episodes for the whole ACCOUNT (all its profiles)."""
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    return db.q("SELECT * FROM episodes WHERE account_id=? AND created_at>=? ORDER BY id DESC LIMIT ?",
                (account_id, since, MAX_EPISODES_IN_PROMPT))


def approx_tokens(text):
    return max(1, len(text) // 4)


def worth_keeping(result):
    """Session 14: not every case is worth remembering. Keep a problem, what was done and how it ended;
    skip routine/positive feedback where nothing was done."""
    return bool(result["actions"]) or result["signals"].get("sentiment") == "negative"


def goodwill_given(episodes, days=GOODWILL_WINDOW_DAYS, customer_id=None):
    """Goodwill credits Kintsugi itself gave in the window (from its own episodes).
    customer_id given -> count only that profile's credits (lesson L1)."""
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    return sum(e["credits"] for e in episodes if e["created_at"] >= since
               and (customer_id is None or e["customer_id"] == customer_id))


# ---------- long-term: procedural ----------
def active_lessons():
    return db.q("SELECT * FROM lessons WHERE status='approved' ORDER BY id")


def lesson_value(lessons, rule, default=None):
    for l in lessons:
        if l["rule"] == rule:
            return l["value"], l["id"]
    return default, None


def episode_line(event, result, channel=None, who=None):
    """One line: problem -> what was done -> how it ended. (Live mode would ask the LLM for this line;
    the template keeps mock mode free and repeatable.)"""
    causes = [CAUSE_WORDS.get(c, c.replace("_", " ")) for c in result["signals"].get("root_causes", []) if c != "none"]
    problem = " + ".join(causes) or "feedback"
    did = ", ".join(a["kind"] + (f" ${a['amount']:g}" if a.get("amount") else "") for a in result["actions"]) or "no action"
    via = f" after {channel}" if channel else ""
    return (f"{who + ', ' if who else ''}{event.get('order_id') or 'account'}: {problem}{via}. Did: {did}. "
            f"Outcome: {OUTCOME.get(result['lane'], result['lane'])}. Trace {trace_id(event['id'])}.")


def write_episode(event, result, channel=None, who=None):
    """After a case worth keeping: one line Kintsugi can reuse next time. Returns the episode id or None."""
    if not worth_keeping(result):
        return None
    executed = [a for a in result["actions"] if a.get("status") == "executed"]
    credits = sum(1 for a in executed if a["kind"] == "credit")
    value = sum(float(a.get("amount") or 0) for a in executed if a["kind"] in ("credit", "refund", "replace"))
    kinds = [a["kind"] + (f" ${a['amount']:g}" if a.get("amount") else "") for a in result["actions"]]
    causes = ", ".join(result["signals"].get("root_causes", []))
    summary = episode_line(event, result, channel, who)
    return db.execute(
        "INSERT INTO episodes (customer_id, event_id, order_id, root_causes, actions, credits, total_value, lane,"
        " summary, created_at, trace_id, account_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (event["customer_id"], event["id"], event.get("order_id"), causes, ", ".join(kinds), credits, value,
         result["lane"], summary, datetime.now().isoformat(timespec="seconds"), trace_id(event["id"]),
         db.account_of(event["customer_id"])))


def get_trace(event_id):
    return db.q("SELECT * FROM decision_trace WHERE event_id=? ORDER BY step_no", (event_id,))
