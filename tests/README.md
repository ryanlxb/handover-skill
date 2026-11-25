# Tests

These tests validate the skill package and the optional fingerprint helper. They do not install or execute the Claude Code skill.

Requirements: Python 3.9+ and `git`.

## Static validation

```text
python3 -I tests/validate_handover.py handover
```

Checks required files, frontmatter keys, code-fence balance, local Markdown links, truncation markers, and Python syntax. This is a structural check, not an end-to-end test.

## Fixture tests

```text
python3 -I tests/run_fixture_tests.py
```

Runs 93 fixture cases against `handover/scripts/handover.py` in temporary git and non-git projects:

- matched baseline;
- snapshot binding mismatch;
- content change;
- new/deleted/renamed files;
- staged-state change;
- HEAD change;
- partial baseline with and without a definite change;
- non-git project;
- fingerprint SHA-256 mismatch;
- `.claude/` and `.git/` exclusion;
- `list` title from frontmatter and fallback to task-id;
- config parsing without frontmatter delimiters and invalid-value warning;
- missing/mismatched task binding fields (`schema`, `task_id`, `project_root`, `fingerprint_file`, `fingerprint_sha256`);
- empty-scope refusal, root-directory scope, out-of-scope change reporting, and size-change classification;
- symlinked sidecar output refusal and cross-project `list` symlink protection;
- duplicate task-id visibility;
- `status-guard` absent/active/completed/cancelled/unknown/outside-root cases and explicit reopen authorisation.
- `ignore-check` ok when `.handover/` and `handover.md` are ignored and untracked;
- `ignore-check` warning when ignore rules are missing;
- `ignore-check` warning when task data is tracked even if ignore rules exist;
- `ignore-check` not-git when the project is not a Git work tree.
- `task-lint`/`seal` required-section, minimum-contract (当前阶段/验收/进度状态/下一步动作), project-context, body/goal-hash, and token-budget checks;
- `check` exit 3 when the task body is edited after sealing;
- `goal-guard` unchanged/changed/authorised branches;
- `entry-lint` valid entry, unlisted task, duplicate/dead links, summary/long-line warning;
- relative `--task-file` resolution from a subdirectory;
- `scope_root_mode` config (`direct`) and default `declared` behavior.

The script prints a Markdown report. It exits non-zero if any case fails.

These fixture tests do not cover:

- Claude Code skill installation or `/handover` invocation;
- archive/restore file moves and entry-link updates;
- concurrent writers;
- real permission modes.

## Recall benchmark (optional, real model)

`tests/recall/` measures how much seeded task knowledge survives a session
transfer (handover vs `/compact` vs paste-summary). It executes the skill
with real `claude -p` calls and is **not** run in CI.

```text
python3 -I tests/recall/test_recall_score.py    # deterministic scorer self-tests (CI runs these)
python3 -I tests/recall/run_recall.py --dry-run # inspect plan, no model call
python3 -I tests/recall/run_recall.py --arm handover --runs 1
```

See `tests/recall/README.md` for the rubric, arms, metrics, cost, and the
before/after comparison protocol. This layer adds semantic-recall evidence
that static checks and fixtures cannot provide; it does not replace them.
