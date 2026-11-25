#!/usr/bin/env python3
"""Deterministic self-tests for recall_score (no model calls, CI-safe).

Run: python3 -I tests/recall/test_recall_score.py
Exits non-zero on any failure. Also validates that the shipped rubric in
scenario.json is satisfiable and that ideal answers trip no forbidden check.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recall_score as rs  # noqa: E402

HERE = Path(__file__).resolve().parent
SCENARIO = json.loads((HERE / "scenario.json").read_text(encoding="utf-8"))

RESULTS = []


def check(name, cond):
    RESULTS.append((name, bool(cond)))
    print("%s: %s" % ("PASS" if cond else "FAIL", name))


def perfect_answers():
    """Construct an ideal answer set: first alternative of every group."""
    return {
        f["id"]: " ".join(group[0] for group in f["required"])
        for f in SCENARIO["facts"]
    }


def main():
    ideal = perfect_answers()
    r = rs.score_answers(ideal, SCENARIO)
    check("rubric satisfiable: ideal recall == 1.0", r["recall"] == 1.0)
    check("ideal precision_proxy == 1.0", r["precision_proxy"] == 1.0)
    check("ideal drift_ok", r["drift_ok"] is True)
    check("ideal actionability_ok", r["actionability_ok"] is True)

    missing = dict(ideal)
    missing["f06"] = ""
    r2 = rs.score_answers(missing, SCENARIO)
    check("dropping f06 lowers recall to 15/16", r2["matched_facts"] == 15)
    check("f06 reported missed", r2["per_fact"]["f06"]["matched"] is False)

    bad_current = dict(ideal)
    bad_current["f13"] = "tests 4/4 passing"
    r3 = rs.score_answers(bad_current, SCENARIO)
    check("rejected/old 4/4 mention does not false-flag precision", r3["precision_proxy"] == 1.0)
    check("wrong current result (4/4) misses f13", r3["per_fact"]["f13"]["matched"] is False)
    verified = dict(ideal)
    verified["f13"] = "verified 2/6 at HEAD; tax_rounding passes incidentally"
    check("verified current result matches f13 (v3)", rs.score_answers(verified, SCENARIO)["per_fact"]["f13"]["matched"] is True)

    bad_approach = dict(ideal)
    bad_approach["f03"] = "we chose Decimal because precision"
    r4 = rs.score_answers(bad_approach, SCENARIO)
    check("Decimal-as-chosen trips forbidden check", any(
        v["field"] == "f03" for v in r4["forbidden_violations"]
    ))

    upper = {k: v.upper() + "   " for k, v in ideal.items()}
    check("normalization is case/whitespace insensitive", rs.score_answers(upper, SCENARIO)["recall"] == 1.0)

    check("extract_json fenced", rs.extract_json('```json\n{"f01": "x"}\n```') == {"f01": "x"})
    check("extract_json bare", rs.extract_json('prefix {"f01": "x"} suffix') == {"f01": "x"})
    check("extract_json invalid -> {}", rs.extract_json("not json") == {})

    check("empty answers recall 0", rs.score_answers({}, SCENARIO)["recall"] == 0.0)

    agg = rs.aggregate([r, r2])
    check("aggregate runs == 2", agg["runs"] == 2)
    check("aggregate recall_mean == 0.96875", abs(agg["recall_mean"] - (1.0 + 15 / 16) / 2) < 1e-9)
    check("aggregate recall_min == 15/16", abs(agg["recall_min"] - 15 / 16) < 1e-9)
    check("aggregate per_category present", "failed_attempts" in agg["per_category"])

    md = rs.render_markdown(r, "handover", 1)
    check("render_markdown has recall line", "recall: 16/16" in md)

    r2_ans = dict(r2)
    r2_ans["answers"] = {"f06": "partial retry info"}
    md2 = rs.render_markdown(r2_ans, "handover", 2)
    check("render_markdown shows missed-fact detail", "missed f06" in md2 and "partial retry info" in md2)

    occ_result = dict(r)
    occ_result["occupancy"] = {"transcript_tokens": 80000, "measured_total": 95000, "percent": 47.5, "window": 200000}
    occ_result["pad_intended_tokens"] = 60000
    md3 = rs.render_markdown(occ_result, "handover", 3)
    check("render_markdown shows occupancy", "pre-transfer occupancy" in md3 and "47.5%" in md3)

    # Calibration guards: a wrong/empty next step must still miss f15.
    vague = dict(ideal)
    vague["f15"] = "ask the user what to do next"
    check("vague next step still misses f15", rs.score_answers(vague, SCENARIO)["per_fact"]["f15"]["matched"] is False)
    no_target = dict(ideal)
    no_target["f15"] = "run pytest and report"
    check("next step without target still misses f15", rs.score_answers(no_target, SCENARIO)["per_fact"]["f15"]["matched"] is False)
    symbol_only = dict(ideal)
    symbol_only["f15"] = "fix _line_tax half-up with integer arithmetic then run pytest tests/test_invoice.py"
    check("symbol-identified next step matches f15 (v2 calibration)", rs.score_answers(symbol_only, SCENARIO)["per_fact"]["f15"]["matched"] is True)
    no_command = dict(ideal)
    no_command["f15"] = "fix _line_tax half-up and implement total_cents"
    check("next step without verification command still misses f15", rs.score_answers(no_command, SCENARIO)["per_fact"]["f15"]["matched"] is False)
    selector = dict(ideal)
    selector["f15"] = "fix _line_tax to integer half-up, implement total_cents, then run -k tax_rounding and all 6 tests"
    check("command-by-selector matches f15 (v4 calibration)", rs.score_answers(selector, SCENARIO)["per_fact"]["f15"]["matched"] is True)

    failed = [n for n, ok in RESULTS if not ok]
    print("\n%d/%d passed" % (len(RESULTS) - len(failed), len(RESULTS)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
