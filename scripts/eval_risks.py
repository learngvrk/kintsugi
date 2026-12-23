"""Measure the risk check on labelled phrasings (live_tests/risk_phrasings.yaml), the way a case runs it:
the first read raises risks, code checks the quote, the meaning check answers yes/no with a confidence.

    python scripts/eval_risks.py          # live model (GROQ_API_KEY): the numbers that matter
    python scripts/eval_risks.py mock     # offline stand-ins (only checks the plumbing)

One run records every confidence, then scores thresholds 0.5 to 0.95, so the confidence_threshold in
rules/risks.yaml is chosen from results. False alarm = a risk on a message that has none (wrong email, money waits
for staff). Miss = a real risk not caught (money can go out twice). Results are also written to
eval-results/<time>-risks.json (live only)."""
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
mode = sys.argv[1] if len(sys.argv) > 1 else "live"
if mode == "mock":
    os.environ["KINTSUGI_MODE"] = "mock"

import yaml  # noqa: E402
from kintsugi import risk_config, signals, workflow  # noqa: E402

cfg = risk_config.load()
cases = yaml.safe_load((ROOT / "live_tests" / "risk_phrasings.yaml").read_text())
rows = []
print(f"mode: {mode}   threshold in rules/risks.yaml: {cfg.threshold}\n")
for c in cases:
    text, expect = c["text"], c["expect"]
    try:
        s = signals.extract(text)
    except Exception as e:  # noqa: BLE001
        print(f"ERR {text}: {type(e).__name__} {e}")
        rows.append({"text": text, "expect": expect, "error": str(e)[:200], "raised": []})
        continue
    raised = []
    for r in s.get("risks") or []:
        if r["topic"] in ("none", "unanswered"):
            continue
        quoted = workflow._norm(r.get("quote")) in workflow._norm(text) and len(workflow._norm(r.get("quote"))) >= 8
        chk = workflow.confirm_risk(r["topic"], r.get("quote"), text) if quoted else {"means": False, "confidence": 0}
        raised.append({"topic": r["topic"], "quote": r.get("quote"), "quoted": quoted, "means": chk.get("means"),
                       "confidence": chk.get("confidence"), "why": chk.get("why", "quote not found")})
        if mode == "live":
            time.sleep(2)
    rows.append({"text": text, "expect": expect, "raised": raised})
    print(f"expect={expect:16} first read={','.join(r['topic'] for r in raised) or 'none':24} "
          + " ".join(f"[{r['topic']}: means={r['means']} conf={r['confidence']}]" for r in raised) + f" | {text}")
    if mode == "live":
        time.sleep(2)            # free-tier tokens per minute


def score(th):
    right = fa = miss = 0
    bad = []
    for row in rows:
        got = sorted({r["topic"] for r in row["raised"] if r["quoted"] and (r["means"] is None or (
            r["means"] and (r["confidence"] or 0) >= (th if th is not None else cfg.threshold_for(r["topic"]))))})
        exp = row["expect"]
        ok = (not got and exp == "none") or got == [exp]
        right += ok
        fa += sum(t != exp for t in got)
        miss += exp != "none" and exp not in got
        if not ok:
            bad.append((exp, got, row["text"]))
    return right, fa, miss, bad


print("\nOne threshold for every risk:\nthreshold  right  false alarms  misses   (0 = first read alone)")
for th in (0, 0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95):
    right, fa, miss, _ = score(th)
    mark = "  <- default in config" if abs(th - cfg.threshold) < 1e-9 else ""
    print(f"  {th:<7}  {right:>2}/{len(rows)}  {fa:>6}        {miss:>4}{mark}")
right, fa, miss, bad = score(None)
print(f"\nWith rules/risks.yaml as it is (default {cfg.threshold}, per-risk overrides applied): {right}/{len(rows)} "
      f"right, {fa} false alarms, {miss} misses.")
for exp, got, text in bad:
    print(f"  expected {exp}, got {got or 'none'}: {text}")
if mode == "live":
    out = ROOT / "eval-results" / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-risks.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"threshold": cfg.threshold, "per_risk": {t: r["threshold"] for t, r in cfg.risks.items()
                                                                       if r["threshold"]}, "rows": rows}, indent=1))
    print(f"\nSaved {out.relative_to(ROOT)}")
