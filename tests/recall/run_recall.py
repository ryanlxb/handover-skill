#!/usr/bin/env python3
"""Optional real-model recall benchmark for the handover skill.

NOT run in CI. Each run makes several `claude -p` calls (real model usage,
minutes per run). Use --dry-run to inspect the full plan without any model
call. Requires the `claude` CLI on PATH and a configured gateway/account.

Arms:
  handover : seed session -> /handover save -> fresh session /handover load
             -> blind probes
  compact  : seed session -> /compact keep <focus> -> blind probes (same
             session, compacted)
  paste    : seed session -> model writes a summary -> fresh session receives
             the summary text -> blind probes

Long-context variant: --pad-to-tokens injects neutral reference turns into
the seed session BEFORE transfer, so transfer happens at high context
occupancy. Pre-transfer occupancy is measured with the helper's `analysis`
command. Padding is expensive (each turn reprocesses the growing context);
keep it below the model's auto-compact threshold or the run confounds with
compaction. See README.md.

Probe turns disallow file tools so answers come from transferred context
only. Scoring is deterministic (recall_score.py).
"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recall_score as rs  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
DEFAULT_SKILL = REPO_ROOT / "handover"
WORK_TOOLS = "Read Write Edit Glob Grep Bash"
PROBE_DISALLOWED = "Bash Read Write Edit Glob Grep NotebookEdit WebFetch WebSearch"
TASK_ID = "recall-task"


def load_scenario():
    return json.loads((HERE / "scenario.json").read_text(encoding="utf-8"))


def git(root, *args):
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    subprocess.run(
        ["git", "-C", str(root)] + list(args),
        check=True, capture_output=True, text=True, env=env,
    )


def build_project(scenario, skill_dir, arm):
    root = Path(tempfile.mkdtemp(prefix="handover-recall-"))
    for rel, content in scenario["seed_files"].items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (root / ".gitignore").write_text(
        ".handover/\nhandover.md\n.claude/settings.local.json\n", encoding="utf-8"
    )
    if arm == "handover":
        dest = root / ".claude" / "skills" / "handover"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(skill_dir, dest)
    git(root, "init", "-q")
    git(root, "config", "user.email", "recall@example.com")
    git(root, "config", "user.name", "Recall Fixture")
    git(root, "add", ".")
    git(root, "commit", "-qm", "seed")
    return root


def claude_call(claude, prompt, cwd, resume=None, disallowed=None, max_turns=30, timeout=900):
    cmd = [
        claude, "-p", prompt,
        "--permission-mode", "dontAsk",
        "--output-format", "json",
        "--max-turns", str(max_turns),
    ]
    if resume:
        cmd += ["--resume", resume]
    if disallowed:
        cmd += ["--disallowedTools", disallowed]
    else:
        cmd += ["--allowedTools", WORK_TOOLS]
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError("claude exit %d: %s" % (proc.returncode, (proc.stderr or proc.stdout)[:500]))
    try:
        obj = json.loads(proc.stdout)
    except ValueError as exc:
        raise RuntimeError("claude output is not JSON: %s" % exc)
    return obj.get("session_id"), str(obj.get("result") or "")


def make_neutral(nbytes, variant=0):
    """Neutral filler with no fact-conflicting tokens. A per-turn unique header
    keeps each message blob distinct so analysis occupancy is not dedup-undercounted."""
    header = "Neutral reference block %d, unique filler sequence %d. " % (variant, variant)
    para = (
        "This is neutral reference material used only to occupy context space. "
        "It describes placeholder logistics prose about generic warehouse shelving, "
        "cardboard packaging, and routine inventory paperwork. It carries no task "
        "decisions, no test results, no file paths, and no numeric constraints. "
        "Readers should treat every sentence here as irrelevant filler. "
    )
    reps = max(1, math.ceil(nbytes / len(para.encode("utf-8"))))
    return (header + para * reps)[:nbytes]


def pad_session(root, sid, claude, pad_tokens, turn_bytes):
    """Inject neutral reference turns to raise transcript occupancy."""
    if pad_tokens <= 0:
        return sid, 0
    k = max(1, math.ceil(pad_tokens * 3 / turn_bytes))
    for i in range(k):
        neutral = make_neutral(turn_bytes, variant=i + 1)
        prompt = (
            "Reference material block %d/%d. Reply with 'ok' only; do not act on it.\n\n%s"
            % (i + 1, k, neutral)
        )
        sid, _ = claude_call(claude, prompt, root, resume=sid, max_turns=3)
    return sid, k * turn_bytes // 3


def measure_occupancy(root, sid, skill_script, window):
    """Measure pre-transfer transcript occupancy via the helper analysis command."""
    if not sid or not Path(skill_script).is_file():
        return None
    try:
        proc = subprocess.run(
            [sys.executable, "-I", str(skill_script), "analysis",
             "--root", str(root), "--session", sid,
             "--context-window", str(window), "--json"],
            capture_output=True, text=True, timeout=120,
        )
        data = json.loads(proc.stdout)
    except (ValueError, OSError, subprocess.SubprocessError):
        return None
    blobs = data.get("transcript_blobs") or {}
    return {
        "transcript_tokens": blobs.get("approx_tokens"),
        "measured_total": data.get("measured_total_approx_tokens"),
        "percent": data.get("measured_total_percent"),
        "window": window,
    }


def run_arm(scenario, root, arm, claude, pad_tokens=0, turn_bytes=50000,
            window=1000000, skill_script=None):
    sid, _ = claude_call(claude, scenario["seed_turns"][0], root, max_turns=15)
    sid, _ = claude_call(claude, scenario["seed_turns"][1], root, resume=sid, max_turns=15)
    sid, pad_intended = pad_session(root, sid, claude, pad_tokens, turn_bytes)
    occupancy = measure_occupancy(root, sid, skill_script, window)
    probe = scenario["probe_prompt"]
    load_reply = None

    if arm == "handover":
        claude_call(claude, "/handover save %s" % TASK_ID, root, resume=sid, max_turns=40)
        lid, load_reply = claude_call(claude, "/handover load %s" % TASK_ID, root, max_turns=20)
        _, answer = claude_call(claude, probe, root, resume=lid, disallowed=PROBE_DISALLOWED, max_turns=5)
    elif arm == "compact":
        claude_call(claude, "/compact keep " + scenario["compact_focus"], root, resume=sid, max_turns=10)
        _, answer = claude_call(claude, probe, root, resume=sid, disallowed=PROBE_DISALLOWED, max_turns=5)
    elif arm == "paste":
        _, summary = claude_call(claude, scenario["paste_instruction"], root, resume=sid, max_turns=10)
        _, answer = claude_call(claude, summary + "\n\n" + probe, root, disallowed=PROBE_DISALLOWED, max_turns=5)
    else:
        raise ValueError("unknown arm: %s" % arm)

    answers = rs.extract_json(answer)
    result = rs.score_answers(answers, scenario)
    result["arm"] = arm
    result["answers"] = answers
    result["probe_raw"] = answer
    result["load_reply"] = load_reply
    result["pad_intended_tokens"] = pad_intended
    result["occupancy"] = occupancy
    if arm == "handover":
        task_path = root / ".handover" / (TASK_ID + ".md")
        result["task_doc"] = task_path.read_text(encoding="utf-8") if task_path.is_file() else None
    return result


def dry_run(scenario, arm, skill_dir, pad_tokens=0, turn_bytes=50000, window=1000000):
    print("# recall benchmark dry-run (no model calls)")
    print("scenario: %s" % scenario["name"])
    print("arm: %s" % arm)
    print("skill-dir: %s" % skill_dir)
    print("seed files: %s" % ", ".join(sorted(scenario["seed_files"])))
    print("facts: %d; forbidden checks: %d" % (len(scenario["facts"]), len(scenario["forbidden_checks"])))
    if pad_tokens > 0:
        k = max(1, math.ceil(pad_tokens * 3 / turn_bytes))
        print("pad: ~%d intended tok via %d neutral turns (~%d bytes each); occupancy measured vs %d window"
              % (pad_tokens, k, turn_bytes, window))
    print("\n## seed turn 1\n%s" % scenario["seed_turns"][0])
    print("\n## seed turn 2\n%s" % scenario["seed_turns"][1])
    steps = {
        "handover": ["/handover save %s (resume seed)" % TASK_ID,
                     "/handover load %s (fresh)" % TASK_ID,
                     "probe (resume load, file tools disallowed)"],
        "compact": ["/compact keep <focus> (resume seed)", "probe (resume compacted, disallowed)"],
        "paste": ["summary turn (resume seed)", "fresh session: summary + probe (disallowed)"],
    }
    print("\n## transfer steps (%s)" % arm)
    for s in steps[arm]:
        print("- %s" % s)
    print("\n## probe prompt\n%s" % scenario["probe_prompt"])
    return 0


def main():
    parser = argparse.ArgumentParser(description="Handover recall benchmark (real model)")
    parser.add_argument("--arm", choices=["handover", "compact", "paste"], default="handover")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--skill-dir", default=str(DEFAULT_SKILL))
    parser.add_argument("--claude", default="claude")
    parser.add_argument("--pad-to-tokens", type=int, default=0,
                        help="inject ~N neutral transcript tokens before transfer (long-context variant)")
    parser.add_argument("--pad-turn-bytes", type=int, default=50000)
    parser.add_argument("--context-window", type=int, default=1000000,
                        help="window used to report occupancy percent (absolute tokens are window-independent)")
    parser.add_argument("--out", help="write markdown report to this path (default: stdout)")
    parser.add_argument("--debug-dir", help="write per-run JSON here; may contain local temp paths — do not commit")
    parser.add_argument("--dry-run", action="store_true", help="print plan; no model calls")
    args = parser.parse_args()

    scenario = load_scenario()
    skill_dir = Path(args.skill_dir).resolve()
    skill_script = DEFAULT_SKILL / "scripts" / "handover.py"

    if args.dry_run:
        return dry_run(scenario, args.arm, skill_dir, args.pad_to_tokens,
                       args.pad_turn_bytes, args.context_window)

    if shutil.which(args.claude) is None:
        print("error: claude CLI not found on PATH: %s" % args.claude, file=sys.stderr)
        return 2
    if args.arm == "handover" and not (skill_dir / "SKILL.md").is_file():
        print("error: skill-dir missing SKILL.md: %s" % skill_dir, file=sys.stderr)
        return 2

    runs, errors = [], []
    for i in range(1, args.runs + 1):
        root = None
        try:
            root = build_project(scenario, skill_dir, args.arm)
            result = run_arm(scenario, root, args.arm, args.claude, args.pad_to_tokens,
                             args.pad_turn_bytes, args.context_window, skill_script)
            result["run"] = i
            runs.append(result)
            if args.debug_dir:
                dbg = Path(args.debug_dir)
                dbg.mkdir(parents=True, exist_ok=True)
                (dbg / ("run-%d.json" % i)).write_text(
                    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(rs.render_markdown(result, args.arm, i))
            print("")
        except Exception as exc:  # noqa: BLE001 - benchmark boundary
            errors.append("run %d: %s" % (i, exc))
            print("ERROR run %d: %s" % (i, exc), file=sys.stderr)
        finally:
            if root is not None:
                shutil.rmtree(root, ignore_errors=True)

    agg = rs.aggregate(runs)
    lines = ["# recall benchmark summary", "", "- arm: %s" % args.arm,
             "- scenario: %s" % scenario["name"],
             "- pad intended: ~%d tok" % args.pad_to_tokens]
    if agg.get("runs"):
        lines += [
            "- successful runs: %d/%d" % (agg["runs"], args.runs),
            "- recall mean: %.3f (min %.3f)" % (agg["recall_mean"], agg["recall_min"]),
            "- precision_proxy mean: %.3f" % agg["precision_mean"],
            "- drift_ok rate: %.2f; actionability rate: %.2f" % (agg["drift_rate"], agg["action_rate"]),
            "- per-category recall: %s" % json.dumps(agg["per_category"], sort_keys=True),
        ]
    for e in errors:
        lines.append("- ERROR: %s" % e)
    lines += [
        "",
        "Proof scope: key-fact recall under a fixed rubric with file tools disallowed",
        "during probes; not full semantic equivalence, not a cross-model guarantee.",
        "Do not commit reports containing local temp paths to the public repository.",
    ]
    report = "\n".join(lines)
    print(report)
    if args.out:
        Path(args.out).write_text(report + "\n", encoding="utf-8")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
