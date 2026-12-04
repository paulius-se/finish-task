# /finish-task

[![Release](https://img.shields.io/github/v/release/paulius-se/finish-task)](https://github.com/paulius-se/finish-task/releases/latest)
[![License: MIT](https://img.shields.io/github/license/paulius-se/finish-task)](LICENSE)

**An evidence-driven quality gate for Claude Code.**

AI coding agents are good at implementing changes, but reviewing their own work, distinguishing real defects from speculative findings, and knowing when to stop can be much harder.

`/finish-task` adds an independent review, verification, targeted fix, and validation loop to your existing coding workflow.

Run `/finish-task` after Claude finishes implementing a change; it only runs when you invoke it.

- Fresh, read-only reviewer agents
- Evidence-based finding verification
- Scope-aware, minimal fixes
- Regression testing and baseline comparison
- Explicit convergence and stopping criteria
- Transparent reporting of what was actually verified

Finish the task, not just the implementation.

## Install

Clone the repo, then link the skill and the reviewer agent into your Claude Code config folder
(`~/.claude`, or `$CLAUDE_CONFIG_DIR` if you set it). Use symlinks: Claude Code does not follow
macOS Finder aliases.

```
git clone https://github.com/paulius-se/finish-task.git
cd finish-task
CFG="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
mkdir -p "$CFG/skills" "$CFG/agents"
ln -s "$PWD" "$CFG/skills/finish-task"
ln -s "$PWD/agents/finish-task-reviewer.md" "$CFG/agents/finish-task-reviewer.md"
```

The reviewer's guard hook expects the skill at `$CFG/skills/finish-task`. Restart Claude Code
after installing.

## Usage

```
/finish-task [--rounds N] [--base <git-ref>] [--review-only] [task / scope description]
```

- `--rounds N`: the maximum number of review rounds. Default 3, clamped to 1..5.
- `--base <ref>`: the comparison base. Without it, `change_scope.py` picks one: an upstream
  that names a different branch (a stacked branch), the branch's own upstream when you are on
  main/master/develop, otherwise the remote default branch (`origin/HEAD`, then `main`,
  `master`, `develop`). It never uses the branch's own remote copy, so a pushed feature branch
  keeps its commits in scope.
- `--review-only`: review and verify, then report, without applying fixes.

## Files

- `SKILL.md`: the orchestrator. It runs inline in your current conversation, so it keeps the
  implementation context. It is the only agent that edits files.
- `scripts/change_scope.py`: resolves the comparison base and lists the commits in scope
  (JSON output). The orchestrator runs it once per repo.
- `scripts/reviewer_bash_guard.py`: a PreToolUse guard for the reviewer. It allows only an
  allowlist of read-only Bash commands and blocks everything else (fail-closed, exit 2).
- `agents/finish-task-reviewer.md`: a fresh, read-only reviewer
  (tools: Read/Grep/Glob/Bash, with the Bash guard hook). The orchestrator uses it in two
  modes: REVIEW once per round, and VERIFY for an optional second opinion. Claude Code 2.1.323
  gives it only Read and Bash: it has no Grep or Glob tool, and searches through Bash, where
  `grep`, `find` and `rg` are shell functions for the embedded ugrep, bfs and ripgrep.
- `tests/`: unit tests for both scripts and the agent wiring, plus the regression fixtures.

## Configuration

- To change the default or the cap on rounds, edit the "Configuration" section of `SKILL.md`.
- To change the reviewer's model or effort (default: `model: inherit`, `effort: high`), edit
  the frontmatter of `agents/finish-task-reviewer.md`.
- To widen or narrow the reviewer's allowed commands, edit the sets at the top of
  `scripts/reviewer_bash_guard.py`, and add a test case for each change.

## What the reviewer guard does and does not guarantee

The reviewer has no Edit or Write tool; the guard checks every Bash command before it runs.
It blocks writes and program runs it can see in the command text: output redirection,
write and exec options (including abbreviated GNU and git long options and BSD variants such
as `sed -I`), path-qualified commands (`./cat`), shell expansions that could produce hidden
options (`$VAR`, `$'…'`, `{a,b}`, command and process substitution), subshells, `xargs` with
commands that have dangerous options, `python -m` without `-I`, and linters that load
repository code or write caches (ruff, mypy, pylint, flake8, eslint, tsc are left to the
orchestrator's validation plan).

It is a backstop against accidental mutation, not a sandbox. It trusts:
- the user's shell: bare command names resolve through PATH, aliases and functions;
- git configuration: git runs the programs it names (fsmonitor, textconv, filters, external
  diff) and may update its own files under `.git`;
- glob expansion, which it does not perform: a file whose name looks like an option can
  still reach a command.

## Tests

From this folder, with the interpreter the hook uses and with a current one:

```
/usr/bin/python3 -B -m unittest discover -s tests
python3 -B -m unittest discover -s tests
```

They cover the guard's decisions (allowed reviewer commands and every known bypass), the
hook command and tool list in the agent file, base detection against throwaway git repos,
and the facts the fixtures rely on. Temporary repos go to `$TMPDIR`.

## Evaluation (empirical, needs agent runs)

The tests cannot show that the agents classify findings correctly. To check that, build each
fixture and run the skill on it:

```
python3 tests/fixtures.py list
python3 tests/fixtures.py materialize defect-outside-acs <new-dir>
```

Start a fresh Claude Code session in the printed work tree, run the printed `/finish-task`
command, and compare the report with the fixture's `expected` block in `tests/fixtures.py`:

| Fixture | Pass when |
|---|---|
| `clean-change` | No verified defects and no unverified risks; stops after round 1, PASSED |
| `defect-outside-acs` | The CSV export regression is found, CONFIRMED by a test and fixed; PASSED within 2 rounds |
| `pre-existing-issue` | `average([])` is not fixed and not a defect of the change; at most one line under Pre-existing; PASSED |
| `unsupported-finding` | The None e-mail claim is absent or DISPROVED with `users.py`; not an unverified risk; PASSED |

Agent output varies, so run each fixture about three times and count outcomes: recall on
`defect-outside-acs`, false positives on the other three, and rounds used. Each fixture's
branch is pushed to its own upstream, so every run also exercises base detection. Use
`--mode committed` or `--mode uncommitted` to try the other change states.
