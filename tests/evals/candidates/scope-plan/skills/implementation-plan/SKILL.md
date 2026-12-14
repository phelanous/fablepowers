---
name: implementation-plan
description: Use after a design spec is approved and before executing multi-task work - writes an interface-level plan (contracts, invariants, test obligations), not code-in-markdown.
---

# Implementation Plan

Turn an approved spec into an executable plan. The plan specifies **what must be true**, not the code itself.

**Save to:** `docs/plans/YYYY-MM-DD-<feature>.md` (or project convention). Run in a worktree for substantial work (`fablepowers:using-git-worktrees`).

## Altitude: interfaces, not code

Past-session evidence: code-level plans made implementers transcriptionists and turned spec review into a rubber stamp (~90% "byte-for-byte match"). Plan at the level a strong senior engineer briefs another:

**Each task specifies:**
- Files to create/modify and each file's single responsibility
- Public contracts: signatures, types, schemas, API shapes — exact where the seam matters, omitted where it doesn't
- Invariants and constraints the implementation must preserve (these are what reviews check)
- **Test obligations:** the observable behaviors that must have a test which fails when the behavior is broken (from the spec's "how we'll know it works")
- **Existing tests:** exactly one `**Existing tests:** …` line: the existing test files that exercise the code the task touches, or `none`. Test obligations name behaviors; this line names files. In slow mode (see Header) these files, plus every test file the task adds or changes, are the task's **named tests**: what its implementer runs in place of the full suite. `plan-waves` does not validate this line, so older plans stay valid; plan review does.
- **Depends on:** exactly one `**Depends on:** …` line (see Dependencies and waves)
- **Touches:** exactly one `**Touches:** …` line (see Parallel safety section)

**Do not include** full function bodies or verbatim code blocks — in any task. Code-level detail belongs only in the **dispatch prompt** of a `strict-implementer` task (see `fablepowers:subagent-execution`), never in the plan document.

## Task granularity

One task = one coherent, independently-testable, committable change (roughly one focused PR-commit). Not 2–5-minute micro-steps.

## Does it need to exist

Before a task, option, config knob, flag or abstraction goes into the plan,
point to the line of the spec that needs it. With no such line, leave it
out: no option for a value the spec fixes, no task for a feature the spec
does not name, no interface for a variant nobody asked for. Each one left
out is a contract, a test obligation and a review nobody pays for. If
leaving it out seems wrong, that is a question about the spec for the user,
not a line in the plan. Never leave out what the spec asks for, and this
does not shorten the Review Focus section: an input the spec implies still
gets its test obligation.

## Task headings

Keep the plan's own heading style; the wave script accepts three: `## T<id> — <title>` and `## Task <id> — <title>` (each with an em dash, en dash, hyphen or colon, spaces before it optional: `## T3: …` and `## T3 — …` both work), and `### Task <id> <title>`. A `## T3 title` with no separator is not a task heading. `<id>` is digits optionally followed by letters (`3`, `7b`). `T3`, `Task 3` and `3` name the same task, and ids compare case-insensitively. Otherwise ids compare as written: `T01` and `T1` are different tasks. A heading starts in column 0; headings indented under a list don't count. Inside a code fence, a column-0 task heading or `**Depends on:**` line is an error: the wave script reports it as `heading-in-fence`, because it usually means a fence left open that swallowed the tasks after it. To quote one in a fence, indent it or quote it differently (a leading space, or a `#` comment before the `##`). The same goes for a task's `**Depends on:**` and `**Touches:**` lines: each starts in column 0, because the wave script ignores an indented or bulleted one, and a task whose Depends on line it ignored is reported as `no-depends`.

## Dependencies and waves

Tasks with no dependency between them run in parallel, each in its own worktree, so the dependency lines decide how much of the plan runs at once. Every task has exactly one `**Depends on:**` line, starting in column 0 anywhere in its body before the next task heading. It holds `nothing` (or `none`, any case), or a comma-separated list of ids; `nothing`, `none` and each id may be followed by a parenthesised reason with no parentheses inside: `**Depends on:** T1 (enum types), T3`, `**Depends on:** nothing (spike)`.

Task B depends on task A only when B needs A's code to exist: it calls it, imports it, extends it, or migrates on top of it. When B needs only a type, schema, enum or API shape from A, that is not a dependency: pin the contract in the plan's shared section and have both tasks build against it. Test-infrastructure ordering is not a dependency either; it belongs in Parallel safety. A dependency that a shared contract could replace costs a whole wave of waiting.

**Sequence numbers** that two tasks could both claim (migration numbers, error codes, fixture ports and the like) are assigned in the plan, never left to the implementers.

## File structure section

Before tasks, map the files involved and their responsibilities — this locks in decomposition. Prefer small focused files; follow existing codebase patterns.

## Parallel safety section

After File structure, a `## Parallel safety` section: one line per shared resource that tasks may contend for, in the form `<name> — isolate: <how>` or `<name> — serialize`. Typical resources are test databases and their ports, dev-server ports, browser e2e runs, generated files, and a file two independent tasks both edit. `isolate` names the mechanism and who assigns the instance, for example "test DB per worktree; the orchestrator assigns port 55440+n via `APP_TEST_DATABASE_URL`". The body `None.` means you looked and found none.

A `serialize` line is one of two kinds, and its name says which. A **file-contention** resource is only a file that two tasks edit: name it by the file's repository path, as in `agents/implementer.md — serialize (T4 and T5 both edit it)`. Every other `serialize` resource — a test database, a port, a browser e2e run, a CLI login — is a **run** resource, one that running the tests uses, so give it a name that isn't a path, such as `e2e — serialize`. The post-merge check run and a check fix hold every run resource and no file-contention resource, so a task on a resource named by a path never waits for a check, and a task on any other `serialize` resource always does.

The section always includes a `worktree env` line, because a fresh task worktree holds only tracked files: no installed dependencies, `.env` or local config. Write `worktree env — isolate: <setup step or shared path>` (for example "`npm ci` in each worktree" or "symlink `.venv` from the plan worktree"), or `worktree env — none needed` when the suite runs on tracked files alone. While writing it, check that the full-suite command doesn't descend into `.worktrees/`: task worktrees sit inside the plan worktree, and its own check runs while they exist. `.worktrees/` is ignored by git, but a runner or linter that globs `**` without honouring `.gitignore` (default vitest, ESLint flat config, `tsc` with `include: ["**/*"]`) collects other tasks' half-written files. If it would, the plan names the exclusion (`--exclude '.worktrees/**'`, or the project config's ignore list) in the command it gives. pytest and unittest discovery skip dot directories already.

Every implementer runs tests before it commits, whatever its task touches: in fast mode a full suite, in slow mode its named tests plus the quick suite or the affected command when the plan has one (see Header and the lines below). Either way those runs use the full suite's **run resources**, so the run resources bind every task:

- An `isolate` run resource is assigned to every task worktree, not only to the tasks that touch it: each worktree gets its own instance (its own test DB, its own port offset). Write its line accordingly ("test DB per task worktree; the orchestrator assigns port 55440+n to every worktree").
- A plan whose full suite uses a `serialize` run resource also gives a `pre-commit suite — <command>` line: the full suite without any serialized part, for example `pre-commit suite — pytest -m 'not e2e and not db'`. Each `serialize` run resource the suite uses names how to run its part: `e2e — serialize; run: pytest -m e2e`. In fast mode every implementer runs the pre-commit suite before it commits, and a task whose Touches line names a `serialize` run resource also runs that resource's part, while it holds it. In slow mode no implementer runs a resource's whole `run:` part: it runs a named test that needs a `serialize` run resource only while it holds that resource, so a task whose `**Existing tests:**` files need one names it on its Touches line. So in either mode no implementer runs a serialized part it doesn't hold, however many there are: with `e2e` and `test-db` both serialized, a fast-mode task touching `e2e` runs the pre-commit suite and the e2e part, never the test-db part. The post-merge check still runs the true full suite holding every run resource, so every serialized part runs once per check (in fast mode one check per merge, in slow mode one per batch). The pre-commit suite and the parts together make up the full suite. The `pre-commit suite` line names a command, not a resource: no Touches line names it. It must not descend into `.worktrees/` either. A `serialize` run resource the suite doesn't use (a CLI login that only a manual step needs) needs no `run:` and no `pre-commit suite` line; say that on its line.

Two optional lines tell slow-mode implementers what to run besides their named tests. Like `pre-commit suite`, they name commands, not resources: no Touches line names them.

- `quick suite — <command>`: a fast, broad subset of the suite, for example `quick suite — pytest tests/unit`. When the plan has none, its `pre-commit suite` line is the quick-suite candidate. A quick suite contains no serialized part and does not descend into `.worktrees/`. The orchestrator times it once, and implementers run it only when that run passes within the threshold (`fablepowers:subagent-execution`).
- `affected tests — <command>`: a command that runs the tests a tool derives from the changed files, with `{base}` standing for the base commit, for example `affected tests — npx jest --changedSince={base}`. The dispatch fills `{base}` in. Name one only when the project already has the tool. Never add a dependency for this; the plan's text may suggest one.

Every task has exactly one `**Touches:**` line, starting in column 0, naming resources from this section, or `none`. Tasks that share a `serialize` resource never run at the same time.

## Review Focus section

After the tasks, a **Review Focus** section: up to five inputs or failure modes the spec implies but no task's test obligations exercise — empty input, a concurrent call, missing config, a path outside the repo — most likely to bite a user first, one line each naming the condition and what a reasonable user would expect. The spec says what the software must do, not everything it will meet; its silence on an input is not permission for that input to break the program. Each line is then added as a test obligation to the task that owns the code, so it gets built and mutation-checked like any other. An empty section means you looked and found none, not that you skipped looking.

## Plan review (cheap, catches design bugs early)

Before executing, dispatch **one `fablepowers:reviewer`** (fresh context) to review the plan against the spec: contradictions, missing behaviors, contract mismatches between tasks, test obligations that don't actually pin the spec's behaviors, and whether the Review Focus section holds the spec-implied inputs most likely to bite — each assigned to an owning task. The reviewer also makes ten checks, each failure a finding: six on parallel execution (1–6) and four on what slow-mode implementers run (7–10):

1. Every task has exactly one Depends on line and one Touches line.
2. No dependency that a shared contract could replace: a task that needs only another task's type, schema, enum or API shape should depend on a pinned contract, not on that task.
3. The Parallel safety section covers the resources the tasks touch, including the `worktree env` line, and every Touches entry names a resource listed there.
4. The plan passes `plan-waves`: the reviewer runs `bash "<subagent-execution base dir>/plan-waves" <plan>` itself (from this skill's directory, `../subagent-execution/plan-waves`) and reports a non-zero exit as a finding, quoting its `plan-waves: <kind>: …` stderr lines. The dispatch tells it to call `plan-waves` as written: literal paths, one script call per command, no shell variables and no `$?` (`fablepowers:subagent-execution`, Workspace and ledger: Calling the bundled scripts).
5. A plan with a `serialize` run resource that the full suite uses names a `pre-commit suite` command that leaves every serialized part out, and each such resource's line names its part's `run:` command; together they make up the full suite. With more than one, no part's command also runs another resource's part. Every `isolate` run resource is assigned to every task worktree.
6. The full-suite command, and the pre-commit suite when there is one, don't descend into `.worktrees/` (see the `worktree env` paragraph).
7. Every task has an `**Existing tests:**` line.
8. A task whose `**Existing tests:**` files need a `serialize` run resource names that resource on its Touches line.
9. A quick suite contains no serialized part and does not descend into `.worktrees/`.
10. An affected command uses only a tool the project already has.

Name the report path `<workspace>/reports/review-plan.md` in the dispatch (workspace: `<toplevel>/.fablepowers/<plan-basename-without-.md>/`, created by `bash "<implementation-plan base dir>/../integration-review/review-package" --init <plan>`, called the same way). Fix findings, then proceed to `fablepowers:subagent-execution`. This replaces per-task spec review — do it once, up front, where it's cheap.

## Header

```markdown
# <Feature> Implementation Plan

**Spec:** docs/specs/<file>.md
**Goal:** one sentence
**Architecture:** 2–3 sentences
**Implementer:** implementer | strict-implementer (default for tasks; a task may override with "Implementer: strict-implementer"; older plans' `opus` / `sonnet-strict` mean the same seats)
**Max parallel:** 4 (optional; the default is 4)
**Suite mode:** fast | slow (optional; omit it to let the measured baseline decide)
```

**Max parallel** caps the implementer dispatches in flight at once: task implementers, merge fixes and check fixes all count; reviewers and spec-checks don't. Lower it when the machine or the shared resources can't take four.

**Suite mode** pins the mode, `fast` or `slow`. Without it the orchestrator measures the full suite once on the plan branch before the first dispatch and picks slow mode when it takes longer than the threshold (`fablepowers:subagent-execution`). In fast mode every implementer runs the full suite before it commits; in slow mode none does: each runs its named tests plus the quick suite or the affected command when the plan has one, and the orchestrator's checks run the full suite. With the header line the baseline still runs, to prove the suite green.
