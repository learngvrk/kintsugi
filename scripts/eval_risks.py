"""Measure the risk question on labelled phrasings (live_tests/risk_phrasings.yaml).

    python scripts/eval_risks.py          # live model (GROQ_API_KEY), what the agent really does
    python scripts/eval_risks.py mock     # offline reader
    python scripts/eval_risks.py anchors  # only the code check: does each text pass the topic's anchor words?

For each text: what the model answered, what survived the code checks (quote found, words fit), and the expected
answer. Reports false alarms (a risk on a message that has none: wrong email, money stopped) and misses (a real
risk not caught: money can go out twice), per topic."""
import os
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
mode = sys.argv[1] if len(sys.argv) > 1 else "live"
if mode == "mock":
    os.environ["KINTSUGI_MODE"] = "mock"

import yaml  # noqa: E402
from kintsugi import signals, workflow  # noqa: E402
from kintsugi.policy import POLICY  # noqa: E402

cases = yaml.safe_load((ROOT / "live_tests" / "risk_phrasings.yaml").read_text())
false_alarm, missed, right = Counter(), Counter(), 0
print(f"mode: {mode}\n")
for c in cases:
    text, expect = c["text"], c["expect"]
    if mode == "anchors":
        got = [t for t, r in POLICY.risks.items() if r.get("anchors") and workflow.risk_fits(t, text)]
        raw = got
    else:
        s = signals.extract(text)
        raw = [r["topic"] for r in s.get("risks") or [] if r["topic"] not in ("none", "unanswered")]
        kept, _ = workflow.ground_risks(s.get("risks"), [text])
        got = [r["topic"] for r in kept]
        if mode == "live":
            time.sleep(2)            # stay under the free-tier tokens-per-minute limit
    ok = (got == [] and expect == "none") or (expect in got and len(got) == 1)
    right += ok
    for t in got:
        if t != expect:
            false_alarm[t] += 1
    if expect != "none" and expect not in got:
        missed[expect] += 1
    print(f"{'ok ' if ok else 'BAD'} expect={expect:16} model={','.join(raw) or 'none':28} "
          f"after checks={','.join(got) or 'none':20} | {text}")
print(f"\n{right}/{len(cases)} right. False alarms: {dict(false_alarm) or 'none'}. Misses: {dict(missed) or 'none'}.")
