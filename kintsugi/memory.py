"""Kintsugi memory, in three layers. See docs/memory.md for the story.

1. Short-term memory = WorkingMemory: the scratchpad for ONE autonomous run (one case).
   It starts empty when a survey reply / email arrives and fills up step by step:
   what came in, what was looked up, what memory said, what was decided and why, which tools ran.
2. Decision trace = that scratchpad saved when the run ends (table `decision_trace`).
   Humans read it in the review queue; evals grade it; we debug with it.
3. Long-term (episodic) memory = one compact `episodes` row per finished case.
   The NEXT case for the same customer reads it before deciding (e.g. goodwill cap).

Customer data (tier, orders, interactions, promises) is NOT memory: the shop wrote it,
the agent only reads it with lookup tools.
"""
import json
from datetime import datetime, timedelta

from . import database as db

GOODWILL_CAP = 2          # goodwill credits allowed in the window before we escalate instead
GOODWILL_WINDOW_DAYS = 30
EPISODE_LOOKBACK_DAYS = 90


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
def recent_episodes(customer_id, days=EPISODE_LOOKBACK_DAYS):
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    return db.q("SELECT * FROM episodes WHERE customer_id=? AND created_at>=? ORDER BY id DESC",
                (customer_id, since))


def goodwill_given(episodes, days=GOODWILL_WINDOW_DAYS):
    """Number of goodwill credits Kintsugi itself gave in the window (from its own episodes)."""
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    return sum(e["credits"] for e in episodes if e["created_at"] >= since)


def write_episode(event, result):
    """After a case: one compact line Kintsugi can reuse next time."""
    executed = [a for a in result["actions"] if a.get("status") == "executed"]
    credits = sum(1 for a in executed if a["kind"] == "credit")
    value = sum(float(a.get("amount") or 0) for a in executed if a["kind"] in ("credit", "refund", "replace"))
    kinds = [a["kind"] + (f" ${a['amount']:g}" if a.get("amount") else "") + ("" if a["status"] == "executed" else " (pending)")
             for a in result["actions"]]
    causes = ", ".join(result["signals"].get("root_causes", []))
    summary = f"{event['trigger']} on {event.get('order_id') or 'account'}: {causes or 'feedback'} -> {', '.join(kinds) or 'no action'}"
    return db.execute(
        "INSERT INTO episodes (customer_id, event_id, order_id, root_causes, actions, credits, total_value, lane,"
        " summary, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (event["customer_id"], event["id"], event.get("order_id"), causes, ", ".join(kinds), credits, value,
         result["lane"], summary, datetime.now().isoformat(timespec="seconds")))


def get_trace(event_id):
    return db.q("SELECT * FROM decision_trace WHERE event_id=? ORDER BY step_no", (event_id,))
