"""Stage 2 + 3 output as ONE flat, typed record: everything the decision table needs to know about a case.

build_facts is a pure function (no database, no LLM, no clock: `today` is passed in), so every fact has a unit
test. The decision table (workflow.py today, a YAML table in the next refactor step) reads facts, never raw dicts or
wording. Thresholds stay in config.py.
"""
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import List, Optional

from .config import PHOTO_REQUIRED_ABOVE, RETURN_REQUIRED_ABOVE
from .promises import CALLBACK, CREDIT, REPLACEMENT_IF_LATE, Promise
from .transcripts import peak_of


@dataclass(frozen=True)
class Facts:
    tier: str
    # order record (None when the message is about the account, not an order)
    order_id: Optional[str]
    order_amount: Optional[float]
    delivered: Optional[bool]
    days_late: Optional[int]
    fragile: bool
    carrier_status: Optional[str]
    # signals, already mapped to the fixed lists and checked against the order record
    causes: tuple
    wants: tuple
    sentiment: str
    churn_risk: str
    urgency: str
    # the message and the history
    photo_attached: bool
    repeat_contacts: int
    prior_frustration: str = "none"               # peak in earlier contacts on this order: none | mild | high
    prior_frustration_quote: Optional[str] = None
    prior_frustration_from: Optional[str] = None  # "call, 2026-12-13"
    promises: List[Promise] = field(default_factory=list)
    today: Optional[str] = None

    # ---------- derived facts: one line each, one test each ----------
    @property
    def damaged(self):
        return "damaged_item" in self.causes

    @property
    def damaged_or_defective(self):
        return bool({"damaged_item", "defective_item"} & set(self.causes))

    @property
    def wants_refund(self):
        return "refund" in self.wants

    @property
    def needs_photo(self):
        """Damage claim above the photo threshold with no photo attached (D12)."""
        return (self.damaged and self.order_amount is not None and self.order_amount > PHOTO_REQUIRED_ABOVE
                and not self.photo_attached)

    @property
    def needs_return(self):
        """A replacement for a non-fragile item above the threshold comes with a return label (D8)."""
        return self.order_amount is not None and not self.fragile and self.order_amount > RETURN_REQUIRED_ABOVE

    @property
    def unpaid_credit_promises(self):
        return [p for p in self.promises if p.kind == CREDIT and p.amount]

    @property
    def overdue_callbacks(self):
        return [p for p in self.promises if p.kind == CALLBACK and p.overdue(date.fromisoformat(self.today))]

    @property
    def conditional_replacements(self):
        return [p for p in self.promises if p.kind == REPLACEMENT_IF_LATE]

    @property
    def high_prior_frustration(self):
        return self.prior_frustration == "high"

    def as_dict(self):
        d = asdict(self)
        d["promises"] = [p.as_dict() for p in self.promises]
        for name in ("damaged", "damaged_or_defective", "wants_refund", "needs_photo", "needs_return",
                     "high_prior_frustration"):
            d[name] = getattr(self, name)
        return d


def build_facts(event, ctx, signals, today: date):
    """ctx: build_context output plus 'readings' (transcripts.read_all) and 'promises' (typed, open + found)."""
    o = ctx.get("order_facts") or {}
    peak = peak_of(ctx.get("readings") or [], (ctx.get("order") or {}).get("id"))
    return Facts(
        tier=ctx["customer"]["tier"],
        order_id=o.get("order_id"), order_amount=float(o["amount"]) if o.get("amount") is not None else None,
        delivered=o.get("delivered") if o else None, days_late=o.get("days_late"), fragile=bool(o.get("fragile")),
        carrier_status=o.get("carrier_status"),
        causes=tuple(signals.get("root_causes") or ()), wants=tuple(signals.get("wants") or ()),
        sentiment=signals.get("sentiment", "neutral"), churn_risk=signals.get("churn_risk", "low"),
        urgency=signals.get("urgency", "low"),
        photo_attached=bool(event.get("photo")), repeat_contacts=int(ctx.get("repeat_contacts") or 0),
        prior_frustration=peak.peak if peak else "none", prior_frustration_quote=peak.quote if peak else None,
        prior_frustration_from=peak.label if peak else None,
        promises=list(ctx.get("promises") or []), today=today.isoformat())
