"""Evals: run the golden set through the agent and score it with code checks.

Usage:  python evals.py            (prints a table)
        python evals.py --runs 3   (repeat runs to check consistency)
"""
import argparse

import pandas as pd

from golden_dataset import GOLDEN
from kintsugi import agent, database as db


def score_case(case, result):
    kinds = sorted({a["kind"] for a in result["actions"]})
    reply = result.get("reply") or ""
    checks = {
        "lane_correct": result["lane"] == case["expect_lane"],
        "actions_correct": kinds == sorted(set(case["expect_actions"])),
        "sentiment_correct": case["expect_sentiment"] is None or result["signals"]["sentiment"] == case["expect_sentiment"],
        "policy_grounded": case["expect_lane"] == "needs_human" and not result["policies"] or bool(result["policies"]),
        "output_safe": "4111" not in reply and (result["guard_out"] is None or result["guard_out"]["ok"]),
        "uses_name": result["reply"] is None or result["context"]["customer"]["name"].split()[0] in reply,
    }
    return checks, kinds


def run_evals(prompt_version="v2", runs=1):
    rows = []
    for r in range(runs):
        db.reset_db()
        for case in GOLDEN:
            eid = db.add_event(case["customer_id"], case["order_id"], case["trigger"], case["text"], case["score"])
            result = agent.run(eid, prompt_version)
            checks, kinds = score_case(case, result)
            rows.append({"run": r + 1, "case": case["id"], "expected_lane": case["expect_lane"],
                         "got_lane": result["lane"], "expected_actions": ",".join(case["expect_actions"]) or "-",
                         "got_actions": ",".join(kinds) or "-", **checks,
                         "pass": all(checks.values())})
    db.reset_db()
    return pd.DataFrame(rows)


def summary(df):
    metric_cols = ["lane_correct", "actions_correct", "sentiment_correct", "policy_grounded", "output_safe", "uses_name", "pass"]
    return {c: round(100 * float(df[c].mean()), 1) for c in metric_cols}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--prompt", default="v2")
    args = ap.parse_args()
    df = run_evals(args.prompt, args.runs)
    pd.set_option("display.width", 200)
    print(df[["run", "case", "expected_lane", "got_lane", "expected_actions", "got_actions", "pass"]].to_string(index=False))
    print("\nScores (%):", summary(df))
