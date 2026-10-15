---
name: finish-task
description: Autonomous quality gate for a just-implemented coding task. Runs independent read-only review rounds in fresh subagents, verifies and triages every finding, fixes only confirmed or strongly supported in-scope defects, re-runs relevant validation, stops on explicit convergence, limit, or blocked criteria, and ends with an evidence-based report. Explicit invocation only, with /finish-task.
argument-hint: "[--rounds N] [--base <git-ref>] [--review-only] [task / scope description]"
disable-model-invocation: true
allowed-tools: Read Grep Glob Bash(git status *) Bash(git diff *) Bash(git log *) Bash(git show *) Bash(git rev-parse *) Bash(git merge-base *) Bash(git ls-files *) Bash(git branch --show-current) Bash(python3 -I ${CLAUDE_SKILL_DIR}/scripts/change_scope.py *)
---

# /finish-task: review → verify → fix, until converged

You are the **orchestrator**. You keep the implementation context from this conversation, and
you are the only agent that edits files. Reviewers are fresh, read-only `finish-task-reviewer`
subagents. Your goal is **convergence to a trustworthy result with minimal churn**. It is not
agreement between agents, and it is not an exhaustive list of findings.

## Configuration

- Default max review rounds: **3**. Hard cap: **5**. (To change the defaults, edit these two
  numbers.)
- Reviewers per round: **1**. A second reviewer is used only in VERIFY mode, as described in
  step 3.
- Second-opinion budget: at most 1 per round and 2 per run.

## 0. Parse the arguments

Raw arguments: `$ARGUMENTS`

- `--rounds N`: the maximum number of review rounds. Clamp N to 1..5, and mention it if you
  clamp.
- `--base <ref>`: the comparison base for committed changes. It overrides auto-detection.
- `--review-only`: run review and verification, then report. Apply no fixes.
- Any remaining text is the task or scope description. It adds to the conversation history.
  If it contradicts the history, the explicit text wins, and you note the conflict.

## 1. Establish scope and baseline (once)

**a. Task and acceptance criteria.** Gather them from this conversation: the user's requests,
plans, decisions and constraints, and the arguments. If this is a fresh conversation with no
task history, reconstruct the task from the argument text, branch name, commit messages,
ticket or PR references (read-only lookups only), and the changes themselves. Tag every
criterion `[stated]` (the user said it) or `[inferred: <evidence>]`. Never add requirements
the evidence doesn't support. Keep the tags to the end of the run. A criterion inferred from
written task evidence (a ticket, a PR description, a commit message) binds like a stated one.
One inferred only from the code or the branch name is an assumption: a change that violates
it goes to "Human action required" as a question, not a fix. Record material uncertainty as
an assumption. If you cannot identify the task or the change set at all, stop with
NEEDS_ATTENTION and ask. Don't guess.

**b. Conventions.** Read the applicable CLAUDE.md, AGENTS.md, and CONTRIBUTING files, the
lint/format/type/test configuration, and the CI workflow definitions.

**c. Change set.** For each affected repo (if the cwd is not a repo, use the repos this
conversation edited):
- Base: run `python3 -I ${CLAUDE_SKILL_DIR}/scripts/change_scope.py -C <repo>`, adding
  `--base <ref>` when given. It prints JSON with `merge_base`, `base_ref`, `base_source`, the
  commits in range, and `notes`. It never compares with the branch's own remote copy, which
  after a push would hide every commit; its docstring gives the detection order. Use the
  `merge_base` SHA, not a branch name, in every diff and log command for the rest of the run,
  and copy the notes into the Scope block. If it exits with 1: with `--base`, stop with
  NEEDS_ATTENTION; otherwise review only the uncommitted changes and record the missing base
  as an assumption.
- Collect `git log --oneline <merge_base>..HEAD`, `git diff --stat <merge_base>`, and
  `git status --porcelain` (which includes untracked files).
- The commits in `<merge_base>..HEAD` are this branch's work and in scope. List a commit as
  ambiguous only if it clearly belongs to another task, for example another ticket key.
- **Do not assume every uncommitted change belongs to the task.** A file is in scope if this
  conversation edited it, or if it clearly implements the task. Anything else is out of scope
  or ambiguous: never review it as part of the task, and never modify or revert it. List
  ambiguous files explicitly.

**d. Validation plan.** Work out the repo's real test, lint, type-check and build commands
from its docs, config, and CI, and from the commands this conversation already used. Pick a
**focused** set that covers every changed technology (for example Python, TS/JS, SQL and
migrations, shell, Docker, YAML/CI, IaC) and the code paths affected. Run the full suite only
if it is cheap or the repo's convention requires it. Safety checks:
- Run only against local or disposable resources.
- Check that test configuration does not point at a shared, remote, or production database or
  service.
- Never run deploys, `terraform apply`, migrations against non-local databases, or anything
  destructive.
- If a needed check is unsafe or unavailable, record it as "not run" with the reason.

**e. Baseline.** Run the validation plan once before changing anything, and record the
results, so that pre-existing failures are not blamed on your fixes later. You may run it
while the round-1 reviewer is working.

Print a compact **Scope** block covering: the task, the numbered ACs with their tags, the base
(ref, how it was chosen, merge-base SHA, script notes), the in-scope files, the out-of-scope
and ambiguous files, the validation plan with baseline results, and your assumptions. Then
continue without waiting for approval.

## 2. Independent review (one fresh reviewer per round)

Start a **new** `finish-task-reviewer` agent through the Agent tool (`subagent_type:
"finish-task-reviewer"`) every round. Never continue a previous reviewer. Its brief must say
`Mode: REVIEW` and contain only:
- the repo path(s), the merge-base SHA, the exact git commands to see the changes, the
  in-scope files, and the paths to ignore;
- the task description and the ACs with their `[stated]`/`[inferred]` tags;
- decisions the **user** explicitly made, so that intentional choices are not flagged.
  Leave out your own justifications;
- operational facts the user or the repo docs state (deployment order, environments,
  consumers of the changed components), as facts without your assessment;
- pointers to the convention files, plus the validation commands *for reference only*.

Do not grant the reviewer extra permissions in the brief. It does not run tests, scripts, or
snippets, and a read-only Bash guard backs that up (a backstop, not a sandbox). When
verification needs execution, the reviewer proposes it and you run it in step 3.

**Never include** earlier findings, the ledger, fixes you made, your opinion of the code, or
the fact that earlier rounds happened. Each round's review must be independent.

The agent runs in the background. Wait for its completion notification. Don't edit files
while a reviewer is running. A single review round counts as one round, even if it finds
nothing.

## 3. Verify and triage (before any fix)

For each finding, first **deduplicate by root cause** against the ledger: same location and
same mechanism means the same defect, however it is worded. Then classify it:

| Class | Meaning |
|---|---|
| CONFIRMED | Demonstrated by a failing test, reproduction, deterministic check, or equivalent |
| STRONGLY_SUPPORTED | A clear defect mechanism with strong code evidence; reproduction impractical |
| UNVERIFIED | Plausible, but the evidence is insufficient |
| DISPROVED | Contradicted by code, tests, config, or other reliable evidence (cite it) |
| REQUIRES_EXTERNAL_EVIDENCE | Depends on runtime, production config, data, or infra you can't access |

Severity (critical, high, medium, low) and confidence are **separate**. Keep the reviewer's
severity unless your evidence changes it.

Give every finding a **scope** as well, settled against the base version
(`git show <merge_base>:<path>`, `git blame`) and not taken from the reviewer's word:
- in-scope: the change introduces it, makes existing code reachable with the failing input,
  carries it in lines it modifies, or violates an AC;
- pre-existing: the same defect exists at the base, in code the change neither modifies nor
  newly exposes;
- out-of-scope: in files outside the change set, or in ambiguous files.

**Evidence strength.** Only executing the changed behavior is runtime evidence: a test that
exercises it, or a command that runs it locally. A rendered manifest or template, a build, a
type check, a lint, a dry run, or a reviewer's "AC met" is static or inspection evidence: it
shows that an artefact is well formed or that the code reads as intended, never that it works
at runtime.

**Scale the effort to severity.** For critical and high findings, read the real paths and call
sites, check the actual config and contracts, and reproduce when practical, ideally with a
focused regression test that fails before the fix. For medium findings, trace the code path.
For low findings, a quick look is enough, or skip them. Do not run expensive investigations
for trivial findings.

**Self-bias guard:** you wrote this code. DISPROVED needs concrete contrary evidence: a
`path:line`, test output, or config value. "Looks fine to me" means UNVERIFIED. A concern you
already DISPROVED stays disproved unless the new report brings evidence you didn't consider.

**Second opinion (optional, rare).** Use one only when a **critical or high** finding is still
ambiguous after verification. Start a fresh `finish-task-reviewer` with `Mode: VERIFY`, give it
the claim (neutral wording, location, mechanism) and the task context, and nothing else.
Within the budget, this never counts as a round and is never used to fish for more findings.

**Actionable** means all of the following:
- CONFIRMED or STRONGLY_SUPPORTED, **and**
- in-scope, **and**
- severity medium or higher, **and**
- the fix is proportionate: local, needing no product or architecture decision and no large
  unrelated change.

Everything else is reported, in the report section named here, or dropped:
- Verified in-scope defects that need a decision: listed as open under "Verified defects",
  and the decision goes under "Human action required".
- Important REQUIRES_EXTERNAL_EVIDENCE findings: "Needs external evidence", with what would
  settle each one.
- Important UNVERIFIED findings: "Unverified risks". They are hypotheses, so never describe
  them as failures.
- Serious pre-existing or out-of-scope defects: one line each under "Pre-existing / out of
  scope", with the base evidence. Never fix them.
- Drop style issues, refactors, speculation, unrelated debt, and DISPROVED findings.

**Ledger.** Keep one in your messages as a compact table, updated every round:
`ID | root cause (one line) | path:line | sev | class | scope | decision (fix/report/drop) | round | status (open/fixed/regressed/recurred)`.
This is your only state. Do not write state files.

## 4. Fix (skipped with `--review-only`)

- Make minimal, targeted corrections, one per actionable finding. No opportunistic refactors,
  no scope growth, and no rewrites of working code for taste.
- Where practical, add a regression test in the repo's existing style. Run it before the fix
  (it should fail, which makes the finding CONFIRMED) and after it (it should pass).
- Never touch out-of-scope or ambiguous files. Never use `git checkout`, `reset`, `restore`,
  `stash`, or `clean`. Never commit, push, or open a PR. To undo your own change, edit it back.
- If a fix would contradict an explicit user decision or need a design choice, don't apply it.
  Report it under "Human action required".

## 5. Validate after fixes

Re-run the focused checks for the areas you touched, plus the baseline plan, and compare the
results with the baseline. If a failure is new, decide whether your fix caused it. If it
did, correct the fix or revert it by editing, and record that in the ledger as a regression.

## 6. Progress and stop check (after every round, in this order)

1. **Blocked or unsafe:** stop. This covers:
   - necessary validation that cannot run;
   - a critical ambiguity that needs a product or architecture decision;
   - a fix that needs large unrelated changes;
   - missing access or permissions (never work around permission prompts or security
     controls);
   - any risk of data loss, destructive operations, or touching production.
2. **Converged:** stop. Either of these counts:
   - This round's review produced **no actionable findings**, and validation passes, apart
     from failures that the baseline shows were pre-existing.
   - Every fix made this round is small and local, **and** each one is covered by a
     deterministic check that failed before the fix and passes after it. In that case,
     another review round is optional, so don't spend it.

   Otherwise, fixes made this round need one more independent round, if rounds remain.
3. **No meaningful progress:** stop. Any of these counts:
   - the same root cause recurs after a fix attempt;
   - fixes have twice introduced regressions that are comparable or worse;
   - the work oscillates between competing implementations;
   - two consecutive rounds have produced only speculative or cosmetic findings.
4. **Round limit reached:** stop.
5. Otherwise, go back to step 2.

**Never start another round just because another review might find something.**

## 7. Final validation

Run the validation plan on the final tree, unless it already ran on exactly this state. Map
every AC to its strongest evidence: runtime (an executed test or command that exercises the
behavior), static (a render, build, type check, lint or dry run), inspection (code reading,
including the reviewer's verdict), or not validated. Run `git status` and confirm that you
changed only in-scope files. List the files that /finish-task itself modified.

## 8. Final report (concise, no transcripts)

Label every claim **[verified]** (you saw tool output this session) or **[judgment]** (your
assessment).

```
## /finish-task report
**Status:** PASSED | PASSED_WITH_LIMITATIONS | NEEDS_ATTENTION
**Review rounds:** <n> of <max> — stopped: <converged | limit | no progress | blocked: reason>
**Verified defects:**
- <fixed|open> <defect> — `path:line` — <CONFIRMED|STRONGLY_SUPPORTED>, <sev>; evidence: <e.g. regression test X failed before, passes now>
**Validation:**
- `<command>` → <actual result, e.g. "58 passed"> (baseline: <result>) — <runtime|static>
- Not run: <check> — <reason>
**Acceptance criteria:**
- AC1 [stated] <short> — <met|not met|unclear> — <runtime: test/command [verified] | static: check [verified] | inspection [judgment] | not validated>
- AC2 [inferred: <evidence>] <short> — <met as inferred|...> — <evidence as above>
**Needs external evidence:**
- <concern> — <severity>; what would settle it
**Unverified risks:** (hypotheses, not demonstrated failures)
- <concern> — <severity>; why it stays unproven
**Pre-existing / out of scope:** (not introduced by this task, not fixed)
- <defect> — `path:line` — <evidence that it predates the change>
**Scope:** <base ref @ merge-base SHA and how it was chosen; deviations from the task; files changed by /finish-task; out-of-scope changes left untouched; assumptions>
**Human action required:** <real decisions only, or "None">
```

Write "None" under an empty section.

Status rules:
- **PASSED** requires all of the following:
  - no open actionable defects;
  - every planned check ran and passed, apart from failures the baseline proves were
    pre-existing and unrelated, which you list;
  - every AC met, each one about runtime behavior backed by runtime evidence. An AC about
    static content (documentation, a config value, a file's presence) may rest on
    inspection;
  - nothing important under "Needs external evidence" or "Unverified risks";
  - no material assumptions;
  - the final fixes either re-reviewed or deterministically verified.
- **PASSED_WITH_LIMITATIONS:** no open actionable defects, but at least one of these applies:
  - a relevant check could not run;
  - an important concern needs external evidence or is unverified;
  - an AC about runtime behavior rests on static or inspection evidence only;
  - the scope rests on material assumptions, such as a task reconstructed without a
    statement, or a missing base.
- **NEEDS_ATTENTION:**
  - an actionable defect is still open;
  - a required check fails because of the change;
  - the run is blocked;
  - a decision is needed;
  - the run stopped for lack of progress.

Pre-existing and out-of-scope findings never lower the status. Never report success if
important validation failed or did not run. Never present static evidence or a reviewer's AC
verdict as proof of runtime behavior, and never claim the code is defect-free.

## Safety rules (always)

- Preserve the user's existing changes. Never reset, clean, stash, or overwrite unrelated
  work.
- No commits, pushes, PRs, deploys, or production changes. Production evidence may only be
  gathered read-only, and only if the user has already authorized that access.
- No destructive database operations. Do not run generated tests against shared or sensitive
  environments.
- Follow the repo's instructions and testing conventions. Never use permission bypasses such
  as `--dangerously-skip-permissions`, and never start nested `claude` CLI processes.
