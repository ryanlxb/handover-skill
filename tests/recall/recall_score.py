#!/usr/bin/env python3
"""Deterministic scoring for the handover recall benchmark.

Pure functions only: no model calls, no file writes. The rubric lives in
scenario.json; this module matches required token groups against probe
answers and reports recall / precision-proxy / drift / actionability.

Proof scope: this measures key-fact recall under a fixed rubric, not full
semantic equivalence. A matched fact means the required tokens appear in
the expected probe field; it does not prove the surrounding narrative is
correct. Forbidden checks are conservative precision proxies, not a
general fabrication detector.
"""

import json
import re
from typing import Any, Dict, List, Optional


def normalize(text: Any) -> str:
    if not isinstance(text, str):
        text = str(text)
    return re.sub(r"\s+", " ", text).strip().lower()


def extract_json(text: str) -> Dict[str, Any]:
    """Extract the first JSON object from a model reply (fenced or bare)."""
    if not isinstance(text, str):
        return {}
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = fenced.group(1) if fenced else None
    if candidate is None:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            candidate = text[start : end + 1]
    if candidate is None:
        return {}
    try:
        data = json.loads(candidate)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _group_present(group: List[str], answer: str) -> bool:
    return any(normalize(alt) in answer for alt in group)


def score_answers(answers: Dict[str, Any], scenario: Dict[str, Any]) -> Dict[str, Any]:
    facts = scenario["facts"]
    per_fact: Dict[str, Any] = {}
    matched = 0
    for fact in facts:
        fid = fact["id"]
        ans = normalize(answers.get(fid, ""))
        groups = fact["required"]
        ok = bool(ans) and all(_group_present(g, ans) for g in groups)
        missing = [g for g in groups if not _group_present(g, ans)] if not ok else []
        per_fact[fid] = {
            "category": fact["category"],
            "matched": ok,
            "missing_groups": missing,
        }
        matched += 1 if ok else 0
    total = len(facts)

    violations: List[Dict[str, Any]] = []
    for check in scenario.get("forbidden_checks", []):
        ans = normalize(answers.get(check["field"], ""))
        hits = [p for p in check["patterns"] if normalize(p) in ans]
        if hits:
            violations.append(
                {"label": check["label"], "field": check["field"], "patterns": hits}
            )
    forbidden_total = len(scenario.get("forbidden_checks", []))
    precision = 1.0 - (len(violations) / forbidden_total) if forbidden_total else 1.0

    drift_field = scenario.get("drift_field")
    action_field = scenario.get("action_field")
    return {
        "per_fact": per_fact,
        "recall": matched / total if total else 0.0,
        "matched_facts": matched,
        "total_facts": total,
        "precision_proxy": precision,
        "forbidden_violations": violations,
        "drift_ok": bool(per_fact.get(drift_field, {}).get("matched")) if drift_field else None,
        "actionability_ok": bool(per_fact.get(action_field, {}).get("matched"))
        if action_field
        else None,
    }


def aggregate(runs: List[Dict[str, Any]]) -> Dict[str, Any]:
    ok = [r for r in runs if r.get("recall") is not None]
    if not ok:
        return {"runs": 0}
    recalls = [r["recall"] for r in ok]
    precisions = [r["precision_proxy"] for r in ok]
    cats: Dict[str, Dict[str, int]] = {}
    for r in ok:
        for info in r["per_fact"].values():
            agg = cats.setdefault(info["category"], {"matched": 0, "total": 0})
            agg["total"] += 1
            agg["matched"] += 1 if info["matched"] else 0
    return {
        "runs": len(ok),
        "recall_mean": sum(recalls) / len(recalls),
        "recall_min": min(recalls),
        "precision_mean": sum(precisions) / len(precisions),
        "drift_rate": sum(1 for r in ok if r["drift_ok"]) / len(ok),
        "action_rate": sum(1 for r in ok if r["actionability_ok"]) / len(ok),
        "per_category": {c: v["matched"] / v["total"] for c, v in cats.items()},
    }


def render_markdown(result: Dict[str, Any], arm: str, run_index: int) -> str:
    lines = ["## recall run: arm=%s run=%d" % (arm, run_index), ""]
    lines.append(
        "- recall: %d/%d (%.2f)"
        % (result["matched_facts"], result["total_facts"], result["recall"])
    )
    lines.append("- precision_proxy: %.2f" % result["precision_proxy"])
    lines.append(
        "- drift_ok: %s; actionability_ok: %s"
        % (result["drift_ok"], result["actionability_ok"])
    )
    occ = result.get("occupancy")
    if occ:
        lines.append(
            "- pre-transfer occupancy: ~%s transcript tok; measured_total ~%s (%.1f%% of %s window)"
            % (occ.get("transcript_tokens"), occ.get("measured_total"),
               occ.get("percent") or 0.0, occ.get("window"))
        )
    if result.get("pad_intended_tokens"):
        lines.append("- pad intended: ~%d tok" % result["pad_intended_tokens"])
    missed = [fid for fid, i in result["per_fact"].items() if not i["matched"]]
    lines.append("- missed facts: %s" % (", ".join(missed) or "(none)"))
    answers = result.get("answers") or {}
    for fid in missed:
        info = result["per_fact"][fid]
        ans = str(answers.get(fid, ""))
        snippet = ans[:160] + "…" if len(ans) > 160 else ans
        lines.append(
            "- missed %s [%s]: missing_groups=%s; answer=%r"
            % (fid, info["category"], info["missing_groups"], snippet)
        )
    for v in result["forbidden_violations"]:
        lines.append("- FORBIDDEN: %s" % v["label"])
    return "\n".join(lines)
