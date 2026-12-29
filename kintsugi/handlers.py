"""The actions of the decision table (rules/decision_table.yaml `do:`), one small function each.

A handler runs only when its row matched (kintsugi/rules.py checks the conditions). It calls the tools, which
enforce tier limits, the goodwill cap and no stacking themselves, records what it did on the Plan, and writes
the reason into the decision trace. Handlers never re-check their row's conditions.
"""
from dataclasses import dataclass, field

from . import clock, database as db, memory, tools
from .policy import POLICY
from .facts import DERIVED_IN_DICT, Facts

ACCOUNT_POLICY = "Goodwill credits on business accounts"

# What a condition may name: every fact of the case (facts.py, incl. derived ones) plus a few of the run.
FACT_NAMES = ({f for f in Facts.__dataclass_fields__} | {n for n, v in vars(Facts).items() if isinstance(v, property)}
              | {"has_order", "days_late_or_zero", "causes"})
# What the table has done so far in this case, readable as plan.<name>.
PLAN_FACTS = {"need_photo", "broken_promise", "unpaid_promise", "carrier_status", "nothing_done", "replaced"}
# What the D6 reason texts may name as {placeholders}: Facts.as_dict() keys.
REASON_FIELDS = set(Facts.__dataclass_fields__) | set(DERIVED_IN_DICT)
# `with:` settings a handler reads, so a row without them fails at load, not mid-case.
REQUIRED_WITH = {"replace_item": {"return_label"}}


def goodwill_scope(ctx):
    """How the goodwill cap counts, from rules/policy.yaml (not from what the search retrieved): a business account
    (several profiles) counts per profile; anyone else per account. ctx['business_account'] is set by agent.run
    (False in the 'account policy off' ablation)."""
    return POLICY.business_account_scope if ctx.get("business_account") else "account"


class Plan:
    """What the table decided and did: the actions (ledger rows), the rows that matched, and why a human is
    needed (if at all). The email, the tickets and the lane are all built from this, never from LLM text."""

    def __init__(self):
        self.actions, self.rows, self.human_reasons, self.notes, self.refused = [], [], [], {}, []
        self.parts = []       # one entry per order when the message is about several orders (kintsugi/per_order.py)
        self.by_order = {}    # order id -> the notes about that order (photo, tracking, promised replacement)

    def note_order(self, order, key, value):
        """A note about one order. `notes` keeps the same note for the case: the template, the lane and D10 read it."""
        self.by_order.setdefault(order["id"], {})[key] = value
        self.notes[key] = self.notes.get(key) or value

    def match(self, row):
        if row not in self.rows:
            self.rows.append(row)

    def add(self, r):
        """A money action a hold stopped (status 'held', nothing written) is not an action: it is kept with the
        refused ones, and the case goes to staff with the reason (risks in rules/policy.yaml)."""
        if r is None:
            return r
        if r.get("status") == "held":
            self.refused.append(r)
            self.hold(r["topic"], f"{r['kind']} ${float(r['amount']):g} not sent: {r['reason']}",
                      from_records=r.get("source") == "billing")
            return r
        self.actions.append(r)
        return r

    def hold(self, topic, reason, from_records=False):
        """Record a risk that stopped or holds money: a staff reason, and the email line for that topic (the
        customer's own words, or what the records show when they didn't mention it)."""
        topics = self.notes.setdefault("risks", {})
        topics[topic] = topics.get(topic, True) and from_records   # True = known only from the records
        if reason not in self.human_reasons:
            self.human_reasons.append(reason)


@dataclass
class Run:
    """One case going through the table: inputs, the facts, and the Plan the handlers fill."""
    event: dict
    ctx: dict
    signals: dict
    policies: list
    wm: object
    episodes: list
    facts: Facts
    plan: Plan = field(default_factory=Plan)
    causes: set = None
    thresholds: dict = None   # the table's `thresholds:`, set by rules.evaluate
    own_order: bool = False   # one order of several: the plan facts are those of this order only
    staff_reason: str = ""    # staff must approve a refund or replacement on this order (per_order)

    def __post_init__(self):
        if self.causes is None:
            self.causes = set(self.signals["root_causes"])

    # ----- what the conditions read -----
    def view(self, name):
        if name.startswith("plan."):
            name = name[5:]
            if name == "replaced":
                return any(a["kind"] == "replace" and (not self.own_order or a.get("order_id") == self.order["id"])
                           for a in self.plan.actions)
            if name == "nothing_done":
                n = self.plan.notes
                return not self.plan.actions and not n.get("need_photo") and not n.get("carrier_status")
            if self.own_order and name in ("need_photo", "carrier_status"):
                return self.plan.by_order.get(self.order["id"], {}).get(name)
            return self.plan.notes.get(name)
        if name == "has_order":
            return bool(self.order)
        if name == "causes":
            return self.causes
        if name == "days_late_or_zero":
            return self.facts.days_late or 0
        return getattr(self.facts, name)

    # ----- shortcuts for the handlers -----
    @property
    def eid(self):
        return self.event["id"]

    @property
    def cust(self):
        return self.ctx["customer"]

    @property
    def order(self):
        return self.ctx["order"]

    @property
    def tier(self):
        return self.cust["tier"]

    @property
    def order_facts(self):
        return self.ctx.get("order_facts")

    def why(self, row, step, detail, reason):
        self.plan.match(row)
        self.wm.note(f"Decide ({row}): {step}", detail, why=reason)

    def prio(self, base="normal"):
        """High frustration in an earlier contact raises the priority of the cases the table opens (only that)."""
        return "high" if self.facts.high_prior_frustration else base

    def held_above_limit(self, r, label=None):
        if r["status"] == "pending_approval" and r.get("held_by"):
            self.plan.hold(r["held_by"], f"{label or r['kind']} ${r['amount']:g} waits for staff: {r['hold_reason']}")
        elif r["status"] == "pending_approval" and r.get("after_window"):
            self.plan.human_reasons.append(f"{label or r['kind']} ${r['amount']:g} waits for staff: {r['after_window']}")
        elif r["status"] == "pending_approval" and r.get("staff_reason"):
            self.plan.human_reasons.append(f"{label or r['kind']} ${r['amount']:g} on {self.order['id']} waits for staff: "
                                           f"{r['staff_reason']}")
        elif r["status"] == "pending_approval" and r.get("earlier"):
            self.plan.human_reasons.append(f"{label or r['kind']} ${r['amount']:g} takes the total for this message to "
                                           f"${r['earlier'] + r['amount']:g}, above the {self.tier} limit of ${r['tier_limit']}")
        elif r["status"] == "pending_approval":
            self.plan.human_reasons.append(f"{label or r['kind']} ${r['amount']:g} is above the {self.tier} limit "
                                           f"of ${r['tier_limit']}")


def _short(a):
    return a["kind"] + (f" ${a['amount']:g}" if a.get("amount") else "")


# ---------------------------------------------------------------- handlers, in table order

def pay_promised_credit(run, row, p):
    """D2."""
    plan = run.plan
    r = plan.add(tools.apply_credit(run.eid, run.cust, p.amount, f"Promised credit: {p.text}", goodwill=None))
    tools.record_promise(run.cust["id"], p, kept=r["status"] == "executed")
    r["promise_source"] = p.source
    plan.notes["broken_promise"] = True
    run.why("D2", "pay promised credit", f"${p.amount:g}",
            f"promise in the {p.source} was never applied" if p.source else f"open promise '{p.text}'")
    if r["status"] != "executed":
        plan.notes["unpaid_promise"] = True


def note_overdue_callback(run, row, p):
    """D6 (part): an overdue callback is a broken promise that D6 picks up."""
    run.causes.add("broken_promise")
    run.plan.notes["unpaid_promise"] = run.plan.notes["broken_promise"] = True
    run.why("D6", "overdue callback", p.text, f"due {p.due_on}, still open")


def keep_conditional_replacement(run, row, p):
    """D11. The handler tells the three outcomes apart: delivered after all, not due yet, or due now."""
    facts = run.order_facts
    if facts and facts["delivered"]:
        run.why("D11", "promised replacement not needed", p.text, f"the order was delivered on {facts['delivered_on']}")
        tools.record_promise(run.cust["id"], p, kept=True)
    elif not p.due(clock.today()):
        run.why("D11", "promised replacement not due yet", p.text, f"condition date {p.due_on} not reached")
    else:
        r = run.plan.add(tools.send_replacement(run.eid, run.cust, run.order, f"promised express replacement ({p.text})"))
        tools.record_promise(run.cust["id"], p, kept=r["status"] in ("executed", "pending_approval"))
        run.plan.note_order(run.order, "promised_replacement", True)
        run.plan.notes["broken_promise"] = True
        run.why("D11", "keep promised replacement", f"{run.order['item']} ({r['status']})",
                f"{p.text}; condition met: not delivered by {p.due_on}")
        run.held_above_limit(r, "replace")


def ask_for_photo(run, row):
    """D12."""
    fix = "refund" if run.facts.wants_refund else "replacement"
    run.plan.note_order(run.order, "need_photo", fix)
    run.why("D12", "ask for a photo", f"{fix} on hold",
            f"damage claim on a ${run.order['amount']:g} item "
            f"(photo needed above ${run.thresholds['PHOTO_REQUIRED_ABOVE']:g}); no photo attached")


def refund_duplicate_charges(run, row):
    """D13: the billing records show a second charge on this order that nobody reversed. Owed by the records
    (docs/design/authority.md, level 1): refund that charge, whatever the message says, up to the tier limit."""
    for cid in run.facts.duplicate_charges:
        charge = next(c for c in db.transactions(run.order["id"]) if c["id"] == cid)
        r = run.plan.add(tools.refund_duplicate_charge(run.eid, run.cust, charge))
        run.why("D13", "refund duplicate charge", f"${r['amount']:g} {cid} ({r['status']})",
                f"billing records: order {run.order['id']} was charged twice and the second charge was never refunded")
        run.held_above_limit(r, "refund of a duplicate charge")


def _add_staff_reason(run, r):
    if run.staff_reason and r["status"] == "pending_approval":
        r["staff_reason"] = run.staff_reason


def refund_order(run, row):
    """D8, refund asked for."""
    o = run.order
    r = run.plan.add(tools.issue_refund(run.eid, run.cust, o["amount"], f"{o['item']}: {'/'.join(sorted(run.causes))}", o,
                                       needs_approval=bool(run.staff_reason)))
    _add_staff_reason(run, r)
    run.why("D8", "refund", f"${o['amount']:g} ({r['status']})", "damaged or defective item; customer asked for a refund")
    run.held_above_limit(r)


def replace_item(run, row):
    """D8, no refund asked for. The row decides the return label (`with: {return_label: ...}`)."""
    o = run.order
    ret = row["with"]["return_label"]
    r = run.plan.add(tools.send_replacement(run.eid, run.cust, o, "/".join(sorted(run.causes)), return_label=ret,
                                            needs_approval=bool(run.staff_reason)))
    _add_staff_reason(run, r)
    run.why("D8", "replacement", f"{o['item']} ({r['status']})" + ("; return label" if ret else ""),
            "damaged or defective item; no refund asked for"
            + (f"; non-fragile item above ${run.thresholds['RETURN_REQUIRED_ABOVE']:g}, so the faulty one comes back"
               if ret else "; no return needed (fragile or low value)"))
    run.held_above_limit(r)


def explain_no_goodwill(run, row):
    """D3 not met: say why in the trace."""
    days = run.facts.days_late
    run.why("D3", "no late-delivery goodwill", "rule not met",
            "promised delivery date unknown" if days is None else
            f"delivered {days} day(s) after the promised date; "
            f"goodwill needs more than {run.thresholds['LATE_GOODWILL_AFTER_DAYS']}")


def late_goodwill(run, row):
    """D3 goodwill at the tier amount, topped up from a promised credit (never stacked); D4 cap; D5 account."""
    plan, tier = run.plan, run.tier
    if plan.notes.get("goodwill_decided"):
        run.why("D3", "no second goodwill", "skip", "this message already had its goodwill decision; credits never stack")
        return
    plan.notes["goodwill_decided"] = True
    promised = sum(float(a["amount"]) for a in plan.actions
                   if a["kind"] == "credit" and a.get("credit_type") == "promised" and a["status"] != "rejected")
    amt = POLICY.goodwill_for(tier) - promised
    scope = goodwill_scope(run.ctx)
    if amt <= 0:
        run.why("D3", "no extra goodwill", "skip",
                f"the promised ${promised:g} already meets the {tier} amount of ${POLICY.goodwill_for(tier)}")
        return
    r = tools.apply_credit(run.eid, run.cust, amt, "Late-delivery goodwill" + (" top-up" if promised else ""),
                           goodwill={"scope": scope}, order=run.order)
    if r["status"] == "capped":
        _goodwill_capped(run, r, scope)
        return
    plan.add(r)
    run.why("D3", "goodwill credit", f"${amt:g}",
            f"delivered {run.facts.days_late} days after the promised date; "
            + (f"top-up from the promised ${promised:g} to the {tier} amount; " if promised else f"{tier} amount; ")
            + f"{r.get('given_before', 0)} goodwill credit(s) before in the ledger for this {scope}")
    if scope == "profile":
        _account_pattern(run)


def _goodwill_capped(run, r, scope):
    """D4."""
    run.why("D4", "goodwill cap reached", "no credit; review case",
            f"the ledger shows {r['given']} goodwill credit(s) for this {scope} in {POLICY.goodwill_window_days} days")
    run.plan.add(tools.create_case(run.eid, run.cust, "Goodwill cap reached: review",
                                   f"Late delivery on {run.order['id']}, but {run.cust['name']} already received "
                                   f"goodwill in the last {POLICY.goodwill_window_days} days. Decide a non-monetary gesture.",
                                   priority=run.prio(), team="Customer Care"))
    run.plan.human_reasons.append("goodwill cap reached")


def _account_pattern(run):
    """D5: account context comes from episodic memory (what happened to OTHER people on the account)."""
    eps, cust = run.episodes, run.cust
    others = memory.goodwill_in_episodes(eps) - memory.goodwill_in_episodes(eps, customer_id=cust["id"])
    if others <= 0:
        return
    acct = db.account_of(cust["id"])
    run.plan.add(tools.create_case(
        run.eid, cust, f"Check deliveries to account {acct}",
        f"Second late order on {acct} in {POLICY.goodwill_window_days} days: {run.order['id']} ({cust['name']}); "
        f"another profile already received {others} goodwill credit(s). Check the carrier and depot "
        "for this account.", priority="high", team="Logistics"))
    run.why("D5", "account pattern", f"high-priority case for {acct}",
            f"episodic memory: another profile on this account got {others} goodwill credit(s); "
            f"policy '{ACCOUNT_POLICY}': this person still gets their own")


def express_reship(run, row):
    """D7-reship: the parcel is late and the customer's own date is close."""
    f = run.facts
    r = run.plan.add(tools.send_replacement(run.eid, run.cust, run.order,
                                            f"express re-ship: customer needs it by {f.customer_deadline}"))
    run.plan.note_order(run.order, "express_reship", True)
    run.why("D7-reship", "express re-ship", f"{run.order['item']} ({r['status']})",
            f"still in transit {f.days_late} day(s) past the promised date; the customer needs it by "
            f"{f.customer_deadline} ({f.deadline_in_days} day(s) away, re-ship within "
            f"{run.thresholds['EXPRESS_RESHIP_WITHIN_DAYS']})")
    run.held_above_limit(r, "replace")


def share_tracking(run, row):
    """D7, not yet past the trace threshold: the email shares the carrier status."""
    run.plan.note_order(run.order, "carrier_status", run.order_facts["carrier_status"])
    run.why("D7", "tracking update only", f"{run.facts.days_late} day(s) past the promised date",
            f"carrier trace after more than {run.thresholds['CARRIER_TRACE_AFTER_DAYS']} days; the email shares the latest status")


def carrier_trace(run, row):
    """D7, past the trace threshold (or no order record): Logistics traces the parcel."""
    o, facts, urgent = run.order, run.order_facts, run.signals["urgency"] == "high"
    if facts and not facts["delivered"]:
        run.plan.note_order(o, "carrier_status", facts["carrier_status"])
    run.plan.add(tools.create_case(run.eid, run.cust, f"Carrier trace for {o['id']}",
                                   f"{o['item']} delayed in transit; {run.signals['urgency']} urgency. Send the customer "
                                   "a tracking update within 24 hours"
                                   + ("; offer express re-ship if it will miss their date" if urgent else "") + ".",
                                   priority=run.prio("high" if urgent else "normal"), team="Logistics"))
    run.plan.note_order(o, "tracking_update", True)
    run.why("D7", "carrier trace", o["id"], f"still in transit, {run.facts.days_late} days past the promised date "
                                            f"(trace after more than {run.thresholds['CARRIER_TRACE_AFTER_DAYS']})")


def escalate_and_callback(run, row, matched):
    """D6 / D6b. `matched` = the reasons from the row's `any` list that held."""
    f, plan = run.facts, run.plan
    reasons = [m["reason"].format(**f.as_dict()) for m in matched]
    keys = {m["key"] for m in matched}
    if "D6b" in keys:
        plan.match("D6b")
    sup = row.get("supervisor_when") or {}
    who = ("supervisor" if run.tier == sup.get("tier") and keys & set(sup.get("reason_in", ())) else "senior agent")
    summary = (f"{run.cust['name']} ({run.tier}). Why: {'; '.join(reasons)}. Causes: {', '.join(sorted(run.causes))}. "
               f"Done so far: {', '.join(_short(a) for a in plan.actions) or 'nothing'}.")
    plan.add(tools.escalate(run.eid, run.cust, summary, who=who))
    cb = plan.add(tools.schedule_callback(run.eid, run.cust, 24, who))
    plan.notes["callback"] = {"who": who, "when": cb["when"], "reasons": reasons}
    run.why("D6b" if keys == {"D6b"} else "D6", "escalate + callback", f"{who} before {cb['when']}", "; ".join(reasons))


def route_to_human(run, row):
    """D10 (negative, nothing matched) and D10-ask (asks for money or a fix, nothing matched)."""
    from .guardrails import redact
    flags = run.ctx.get("input_flags") or []
    note = "Possible prompt injection in the message; nothing was done automatically. " if "prompt_injection" in flags else ""
    asked = f"asks for {', '.join(w for w in run.facts.wants if w in ('refund', 'replacement', 'credit'))}; " \
        if row["id"] == "D10-ask" else ""
    run.plan.add(tools.create_case(run.eid, run.cust, "Review feedback: no rule matched",
                                   note + redact(run.event["text"])[0][:160], priority=run.prio(), team="Customer Care"))
    run.plan.human_reasons.append("no rule matched: routed to a human agent")
    run.why(row["id"], "route to a human agent", "review case",
            f"{asked}{run.facts.sentiment}, causes={sorted(run.causes)}, no row matched" + (f"; {note.strip()}" if note else ""))


def agent_or_human(run, row):
    """D10 and D10-ask: the router. No row acted and the case still needs something. With the agent on
    (KINTSUGI_AGENT=on), the agent investigates and proposes a plan that code checks (kintsugi/agent_behind.py);
    if it gives up or nothing passes the checks, the case goes to a human as before. With it off: a human."""
    from . import agent_behind
    if agent_behind.enabled():
        agent_behind.investigate(run, row, fallback=route_to_human)
    else:
        route_to_human(run, row)


def log_feedback(run, row):
    """D9."""
    run.why("D9", "log compliment" if run.facts.sentiment == "positive" else "log feedback", "no action",
            "positive or neutral feedback with no issue")


HANDLERS = {fn.__name__: fn for fn in (
    pay_promised_credit, note_overdue_callback, keep_conditional_replacement, ask_for_photo, refund_order,
    replace_item, explain_no_goodwill, late_goodwill, express_reship, share_tracking, carrier_trace, escalate_and_callback,
    route_to_human, agent_or_human, log_feedback, refund_duplicate_charges)}
