"""The business policy numbers, loaded once from rules/policy.yaml (plus the decision-table thresholds).

    POLICY.tier_limit("Gold", "refund")  -> 200
    POLICY.goodwill_amount["Silver"]     -> 15
    POLICY.render(text)                  -> policy text with {goodwill.Gold} etc. filled in

The numbers are written once, in rules/. Code enforces them; the policy text the LLM reads is rendered from them,
so the two can't disagree (tests/test_policy.py).
"""
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][\w.]*)\}")


@dataclass(frozen=True)
class Policy:
    tier_limits: dict
    goodwill_amount: dict
    goodwill_cap: int
    goodwill_window_days: int
    business_account_scope: str
    refund_window_days: int
    fragile_words: tuple
    thresholds: dict             # from rules/decision_table.yaml
    risks: dict = None           # topic -> {effect, team, label, email}
    sha: str = ""                # short hash of rules/policy.yaml, recorded in every decision trace

    def tier_limit(self, tier, kind):
        """Auto-approve limit; an unknown tier gets the lowest (Bronze) limits."""
        return self.tier_limits.get(tier, self.tier_limits["Bronze"]).get(kind)

    def goodwill_for(self, tier):
        return self.goodwill_amount.get(tier, self.goodwill_amount["Bronze"])

    def risk(self, topic):
        return (self.risks or {}).get(topic)

    def is_fragile(self, item):
        return any(w in item.lower() for w in self.fragile_words)

    def values(self):
        """Every number by the name the policy text uses: limit.Gold.refund, goodwill.Gold, goodwill.cap, ..."""
        v = {f"limit.{t}.{k}": n for t, ks in self.tier_limits.items() for k, n in ks.items()}
        v.update({f"goodwill.{t}": n for t, n in self.goodwill_amount.items()})
        v.update({"goodwill.cap": self.goodwill_cap, "goodwill.window_days": self.goodwill_window_days,
                  "refund_window_days": self.refund_window_days, **self.thresholds})
        return v

    def render(self, text):
        """Fill {name} placeholders with the numbers. An unknown name is an error, never left as text."""
        vals = self.values()

        def fill(m):
            if m.group(1) not in vals:
                raise KeyError(f"unknown policy value {{{m.group(1)}}}")
            return f"{vals[m.group(1)]:g}"
        return _PLACEHOLDER.sub(fill, text)


def load(rules_dir=RULES_DIR):
    text = (Path(rules_dir) / "policy.yaml").read_text()
    p = yaml.safe_load(text)
    table = yaml.safe_load((Path(rules_dir) / "decision_table.yaml").read_text())
    g = p["goodwill"]
    return Policy(tier_limits=p["tier_limits"], goodwill_amount=g["amount"], goodwill_cap=int(g["cap"]),
                  goodwill_window_days=int(g["window_days"]),
                  business_account_scope=str(g.get("business_account_scope", "profile")), refund_window_days=int(p["refund_window_days"]),
                  fragile_words=tuple(p["fragile_words"]), risks=_risks(p.get("risks") or {}),
                  thresholds={k: float(v) if "ABOVE" in k else int(v) for k, v in table["thresholds"].items()},
                  sha=hashlib.sha256(text.encode()).hexdigest()[:8])


RISK_EFFECTS = ("hold", "approval", "review")


def _risks(raw):
    for topic, r in raw.items():
        if r.get("effect") not in RISK_EFFECTS:
            raise ValueError(f"policy.yaml risks.{topic}: effect must be one of {RISK_EFFECTS}")
        for key in ("team", "label"):
            if not r.get(key):
                raise ValueError(f"policy.yaml risks.{topic}: {key} is missing")
        if r["effect"] in ("hold", "approval") and not r.get("anchors"):
            raise ValueError(f"policy.yaml risks.{topic}: a risk that holds money needs anchors")
    return {t: {"effect": r["effect"], "team": r["team"], "label": r["label"], "email": r.get("email") or "",
                "email_records": r.get("email_records") or r.get("email") or "",
                "anchors": tuple(str(w).lower() for w in r.get("anchors") or ())} for t, r in raw.items()}


POLICY = load()
