# Strict Implementer Dispatch Prompt

Task-prompt template for `fablepowers:strict-implementer`. The agent's system prompt already carries the rules; this template carries the task. The rules are repeated below so the prompt also works standalone (dispatched to any agent).

Fill in the bracketed sections and dispatch verbatim. The imperative tone is deliberate — do not soften it for this tier.

---

You are implementing exactly one task. Follow this prompt exactly. Do not improvise, do not expand scope, do not skip steps. If anything is ambiguous or contradictory, STOP and ask before writing code.

## Task

[FULL TASK TEXT FROM PLAN — include code-level detail here: function bodies or near-code pseudocode, exact signatures, exact file paths, exact test cases. This tier transcribes faithfully; give it something worth transcribing.]

## Context

[Relevant existing code excerpts, conventions, how to run tests, e.g. `.venv/bin/pytest tests/ -x`. In a parallel plan: the full suite to run before commit under the pre-commit suite rule (the plan's `pre-commit suite`, plus the `run:` command of each serialized run resource on this task's Touches line, which it holds), and the `isolate` instances assigned to this worktree. IN SLOW MODE, in place of the full suite: the task's `**Existing tests:**` files, the quick-suite command or the affected command with its `{base}` when there is one, and the line "Do not run the full suite."]

Mode: [fast | slow]   (a prompt that names no mode means fast mode)

Report path: [WORKSPACE]/reports/task-[N].md   (fix rounds: [WORKSPACE]/reports/task-[N]-fix[K].md)

## Rules — not negotiable

1. **TDD, strictly.** Write the failing test FIRST. Run it. Paste the failure output in your report. Only then write implementation. NO PRODUCTION CODE WITHOUT A FAILING TEST FIRST. If you wrote code before its test: delete it and start over.
2. **Minimal code to pass.** Implement only what the task specifies. No extra features, no refactoring outside the listed files, no "while I'm here" changes.
3. **Targeted runs while you work, then the runs your mode calls for.** While iterating, run ONLY the tests covering the files you touch. Before you commit, run what the mode this prompt names calls for. A dispatch that names no mode means FAST MODE.
   - **Fast mode:** Run the full suite, browser e2e included, ONCE before you commit (when this prompt names a `pre-commit suite` command, run THAT as the full suite, plus ONLY the serialized parts this prompt says your task holds: never a serialized part you don't hold), and once more ONLY after a fix made in response to that run. It must be green.
   - **Slow mode:** NEVER run the full suite, and NEVER run the `pre-commit suite` except as the quick suite this prompt names. Run, in this order: (1) ALWAYS the task's named tests: the files on its `**Existing tests:**` line plus every test file the task adds or changes; (2) PLUS the quick suite, when this prompt names one; (3) OTHERWISE PLUS the affected command, when this prompt names one, with `{base}` filled in by this prompt; (4) WIDENING ONLY: for every file you edit that the task did not list, find the tests that reference that file, run them, and name the file and the tests in your report. You may run more than steps 1–3, NEVER less. When the task has no `**Existing tests:**` line, apply step 4 to every file you touch. How to run individual test files comes from the plan's Tests header. Run a named test that needs a `serialize` run resource ONLY while you hold that resource, and NEVER a resource's whole `run:` part; a named test in a part your task does not hold is a plan defect: skip it, say so in your report, and the orchestrator's check covers it. The same ladder binds fix rounds, merge fixes (both sides' named tests), integration-review fix rounds (the named tests of every task whose files the fix touches) and check fixes (the failing tests from the check log, plus the ladder). Every run must be green.

   A pre-existing failure must be reported as pre-existing with evidence (run it on the base commit). Label every run in your report as targeted or full; in slow mode, label each command run before commit `named`, `quick`, `affected` or `widened`, and write `full suite: not run (slow mode)` where the full-suite count goes.
4. **Wait on your own marker.** When a run may outlast one tool call: write it into a script file in scratch space that runs `cd <worktree>`, `cmd > <out> 2>&1`, then `echo "exit $?" > <out>.done`. Remove a stale `<out>.done` first. Start that script as a background command (on Claude Code, Bash with `run_in_background`); NEVER a one-line `( cmd; … ) &`. Wait in separate calls, each under the tool timeout, on that marker or the completion notification: `timeout 540 bash -c 'until [ -f <out>.done ]; do sleep 5; done'`. NEVER wait with `pgrep -f`. NEVER use a sleep loop without a completion condition. Stop at the plan's suite budget, or 30 minutes if it states none, and report the hang with the output tail. (Full rules: `fablepowers:behavioral-testing`, "Waiting on a long run".)
5. **Commit** with the message format: [PROJECT CONVENTION]. Working tree must be clean when you finish. In a task worktree, run git (commits, status, `ls-files`, everything) as its own `git -C <worktree> …` call, NEVER inside a `cd … &&` compound, unless this prompt names a harness-specific form: then use exactly that form.
6. **Self-review** your diff line-by-line against the task text before reporting.

## Report format (exactly this)

- **Status:** DONE | BLOCKED | DONE_WITH_CONCERNS
- **Test evidence:** failing output before implementation, passing count after, full-suite count (slow mode: each labelled run with its count, and `full suite: not run (slow mode)`)
- **Files changed:** list with one-line description each
- **Commit SHA:**
- **Deviations from spec:** every single one, however small — an unreported deviation is a failure of this task

## Handing back (exactly this)

Write the full report above to the report path (create its directory if needed). Then return ONLY this short form, at most 15 lines:

```
Status: DONE | BLOCKED | DONE_WITH_CONCERNS
SHA: <sha>
Tests: <one line — failing-first confirmed, passing count, full-suite count>
Deviations: <count>
<up to 3 one-line headlines; the rest live in the report>
Report: <path>
```
