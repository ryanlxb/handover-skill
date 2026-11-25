# Recall benchmark (optional, real model)

Measures how much seeded task knowledge survives a session transfer, so
"quality before vs after a change" becomes a number instead of an opinion.
This layer **executes the skill with real `claude -p` calls**; it is not part
of CI and not part of the static/fixture/checksum evidence.

## Files

- `scenario.json` — the rubric: 16 labelled facts across 8 categories
  (goal/acceptance, decisions+reasons, failed attempts+retry conditions,
  numeric constraints, paths/symbols, user corrections, superseded claims,
  next steps), seed turns, probe prompt, and conservative forbidden checks.
- `recall_score.py` — pure deterministic scoring (no model calls).
- `test_recall_score.py` — scorer self-tests; runs in CI; also proves the
  shipped rubric is satisfiable and ideal answers trip no forbidden check.
- `run_recall.py` — the runner. `--dry-run` prints the full plan with no
  model call.

## Commands

```text
python3 -I tests/recall/test_recall_score.py        # deterministic, CI-safe
python3 -I tests/recall/run_recall.py --dry-run     # inspect plan, no cost
python3 -I tests/recall/run_recall.py --arm handover --runs 1
python3 -I tests/recall/run_recall.py --arm compact --runs 3 --out /tmp/recall-compact.md
python3 -I tests/recall/run_recall.py --arm paste --runs 3
```

## Arms

| Arm | Transfer mechanism |
|---|---|
| `handover` | seed session → `/handover save` → fresh session `/handover load` → blind probes |
| `compact` | seed session → `/compact keep <focus>` → blind probes in the compacted session |
| `paste` | seed session → model writes a summary → fresh session receives the summary text → blind probes |

Probe turns disallow file tools (`--disallowedTools`), so answers must come
from transferred context, not just-in-time re-reading. This measures pure
transfer fidelity; it deliberately does not credit the skill's reference
retrieval. A separate "allowed tools" variant could measure effective
system recall later.

## Metrics

- **recall**: matched facts / 16 (a fact matches when every required token
  group has an alternative present in its probe field).
- **precision_proxy**: 1 − forbidden violations / total forbidden checks.
  Conservative: catches "superseded 4/4 stated as current" and "Decimal
  asserted as chosen", not general fabrication.
- **drift_ok**: goal/acceptance fact intact.
- **actionability_ok**: next-step fact names the target file and command.

## Long-context variant

`--pad-to-tokens N` injects neutral reference turns into the seed session
before transfer, so transfer happens at high context occupancy. This is the
variant that tests the "attention degrades / compact loses content at high
occupancy" premise; the short-session baseline cannot.

```text
python3 -I tests/recall/run_recall.py --arm handover --runs 1 \
  --pad-to-tokens 60000 --context-window 200000 --debug-dir /tmp/recall_lc
```

- Padding uses neutral filler (no fact-conflicting tokens). Each pad turn is
  a real model call that reprocesses the growing context, so cost rises with
  occupancy. Start modest.
- Pre-transfer occupancy is measured with the helper `analysis --session`
  and reported (absolute transcript tokens + percent vs `--context-window`).
  The percent assumes the window you pass; absolute tokens are
  window-independent. Set `--context-window` to the model's real window.
- Keep padding below the model's auto-compact threshold; if auto-compact
  fires during padding the run confounds with compaction. Inspect the
  reported occupancy and the transcript for a compaction row.
- Compare arms at matched occupancy (same `--pad-to-tokens`), ≥3 runs each,
  to see whether recall/precision degrade differently under load.

## Before/after protocol

1. Freeze `scenario.json` (the fact set and probes are the measurement
   instrument; changing them changes the ruler).
2. Run the same arm(s) and `--runs` on the old version (git tag/worktree)
   and the new version, same model/gateway, same machine.
3. Compare per-category recall, precision_proxy, drift and actionability.
   Report deltas with run counts; ≥3 runs per arm to absorb model variance.
4. Bind results to the commit/hash and record model/gateway/CLI version.
   Keep static + fixture + checksums as the deterministic regression gate;
   this layer adds the semantic-recall evidence they cannot provide.

### Rubric calibration (changing the ruler)

The rubric measures key-fact recall, not literal-string recall. If a miss is
a false negative (the answer is substantively correct but paraphrases a
required token), calibrate the token groups, bump the scenario version
(e.g. `invoice-cents-recall-v2`), and record the rationale in
`scenario.json#rubric_notes`. Scores across rubric versions are NOT
comparable. Validate calibration by re-scoring captured answers (no model
call) and by negative self-tests proving a genuinely wrong/empty answer
still misses. Never relax a group so far that a wrong answer passes.

## Recorded runs (sanitized)

Single model/gateway, Claude Code 2.1.331, probes with file tools disabled
(pure-transfer lower bound; does not credit just-in-time reference reads).

- v1 rubric, handover smoke (n=1): recall 15/16, precision_proxy 1.0,
  drift ok, actionability ok; missed f13 (current-test-result phrasing).
- v1 rubric, handover diagnostic (n=1, --debug-dir): recall 15/16; missed
  f15. Inspection of the saved task doc and load reply showed ALL 16 facts
  present and surfaced; the f15 answer correctly named `_line_tax` + pytest
  but omitted the literal `src/invoice.py` string the v1 group demanded.
  Diagnosis: both v1 misses were rubric false-misses, not knowledge loss.
- v2 rubric applied to the captured diagnostic answers (deterministic
  re-score, no model call): recall 16/16, precision_proxy 1.0, drift ok,
  actionability ok. The transfer was substantively complete; the probe
  answers also showed correct historical/current separation (the 5/6 result
  marked as unverified history) and unapproved-question discipline.
- v3 rubric fixes f13 validity (see `scenario.json#rubric_notes`): the seed
  code actually yields 2/6 when run, so models correctly re-verify and treat
  the reported 5/6 as history. v2's literal-5/6 requirement and its
  negation-blind 4/4 forbidden check produced a false miss / false penalty.

## Comparative run (3 arms × 1, v2 rubric, Claude Code 2.1.331)

Raw v2 scores: handover 15/16 (miss f13), compact 16/16, paste 16/16 with
precision_proxy 0.50. **These are not a valid ranking:**

- All three arms ran pytest, measured the true 2/6 baseline, and marked the
  seeded 5/6 and 4/4 as superseded history. The handover f13 "miss" was the
  rubric demanding the literal 5/6 the skill had correctly superseded;
  compact/paste "matched" only because their f13 text mentioned 5/6 while
  rejecting it. The paste precision penalty was the forbidden check matching
  a REJECTED 4/4 mention ("nor the outdated 4/4").
- Re-scoring the captured answers with v3 (deterministic, no model call):
  all three arms 16/16, precision 1.0, drift ok, actionability ok.

Substantive conclusion (short session, n=1): key-fact recall saturates at
16/16 for handover, compact, and paste; the recall metric cannot rank them
here. The observable difference is epistemic discipline: handover recorded
the verification as structured evidence (command/location/time/HEAD/code
state/re-verify note), explicitly reconciled the 5/6-vs-2/6 contradiction in
`未复核与陈旧标记`, and flagged the spurious `cart_limit` pass. This matches
the earlier short `/compact` A/B in `handover/E2E_TEST_RESULTS.md`
(handover's advantage was verifiability and historical/current separation,
not superior recall).

Not yet run: repeat runs for variance, a harder/longer scenario where arms
diverge, and a properly-scaled high-occupancy comparison. No cross-model or
stable-estimate claim is made from n=1.

## Long-context smoke (handover, --pad-to-tokens 60000, n=1)

- v4 rubric: f15 accepts the verification command by name OR distinctive
  selector (`-k tax_rounding`, `test_invoice.py`, "6 tests"); correct answers
  may omit the literal "pytest". Negative guard: a no-command next step misses.
- Measured pre-transfer occupancy: ~43,330 transcript tok, ~57,874 total
  (28.9% of an ASSUMED 200k window; absolute tokens are window-independent).
  Caveat: this run used identical filler across pad turns, and the helper's
  blob measurement dedups by hash, so reported occupancy UNDERCOUNTS repeated
  identical content. The runner now varies filler per turn; the smoke's true
  occupancy was higher than reported.
- v3 raw: 15/16, missed f15 (answer said "run -k tax_rounding and all 6
  tests" without literal "pytest"). v4 re-score of captured answers: 16/16,
  precision 1.0, drift ok, actionability ok. Substantively complete at this
  modest occupancy; the miss was a literal-token artifact, not degradation.
- This is ~29% of an assumed 200k window (or ~6% of a 1M window), n=1. It
  validates the variant mechanics, NOT the high-occupancy premise. A true
  test needs padding scaled to the model's real window (e.g. 40% of 1M =
  400k tok), which is expensive, and must stay below auto-compact.

## Cost and limits

- Each run is several real model calls (seed ×2, transfer, load/summary,
  probe); minutes per run. `--runs 3` × 3 arms is a substantial spend —
  start with one `handover` smoke run.
- One model/gateway/CLI version per report; not a cross-model guarantee.
- Key-fact recall under a fixed rubric, not full semantic equivalence; a
  matched token group does not prove the surrounding narrative is correct.
- The long-context variant (pad the seed session toward a target window
  occupancy before transfer) is not implemented yet; the current scenario
  is a short-session baseline.
- Reports may contain local temp paths in error messages; do not commit
  them to the public repository. Sanitize before sharing.
