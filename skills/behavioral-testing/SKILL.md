---
name: behavioral-testing
description: Use when writing tests for any feature or bugfix - replaces TDD-as-ritual with a rigid outcome (every spec behavior has a test proven to fail when broken) and free ordering.
---

# Behavioral Testing

## The rigid outcome

**Every behavior in the spec has a test that fails when that behavior is broken — and you have demonstrated it, not assumed it.**

Ordering (test-first vs. test-with) is free for frontier models. The demonstration is not.

## The mutation check

For each core behavior, after implementation and tests are green:

1. Break the behavior — flip the comparison, hard-code the return, skip the branch, zero the parameter.
2. Run the tests covering that behavior. **At least one must fail.**
3. If nothing fails, the behavior is untested no matter how green the suite is. Write the missing test before proceeding.
4. Restore the code, confirm green.

Do this for every behavior the spec calls out as a success criterion, and for every configurable knob (see below). Cheap behaviors in the same function can share one mutation pass — use judgment, but bias toward checking; the check costs seconds and the alternative cost us a shipped inert feature.

## Which tests to run, and when

- **While iterating,** run the tests covering the files the task touches, not the whole suite.
- **Per mutant,** run only the tests covering the mutated behavior. Run mutants one at a time: they share one worktree's files, so two at once break each other's runs.
- **The mode.** A plan runs in fast mode or slow mode: the orchestrator picks it from the full suite's measured time against the threshold (`fablepowers:subagent-execution`). Your dispatch names the mode. A dispatch that names no mode means fast mode, and so does work outside a plan. The next two bullets are the fast-mode rule; the two after them are the slow-mode rule.
- **The full suite** (fast mode), browser e2e included, runs once before commit, plus once more after any fix made in response to that run. A green targeted run is not a substitute for it.
- **In a parallel plan** (fast mode), the full suite you run before commit is the one your dispatch names. When the plan has `serialize` run resources (a fixed e2e port, a shared test schema), that is the plan's `pre-commit suite` command, which skips every serialized part, plus the part of each one your task's Touches line names, run while you hold it. Never run a part you don't hold: another implementer may be holding it. The post-merge check runs the true full suite. Use the `isolate` instances your dispatch assigns (your own test DB, your own port offset).
- **In slow mode** you never run the full suite, and you never run the `pre-commit suite` except as the quick suite your dispatch names; the orchestrator's check after merge runs the full suite. Before you commit, run:
  1. **Always:** the task's named tests: the files on its `**Existing tests:**` line plus every test file the task adds or changes.
  2. **Plus the quick suite,** when your dispatch names one. It names one only when the plan's quick suite is usable: the plan's `quick suite — <command>` line when it has one, otherwise its `pre-commit suite` line, otherwise none, timed by the orchestrator. A quick suite never includes a serialized part.
  3. **Otherwise plus the affected command,** when your dispatch names one, with `{base}` filled in by the dispatch.
  4. **Widening only:** when you edit a file the task did not list, find the tests that reference that file, run them, and name the file and the tests in your report. You may run more than steps 1–3, never less.

  A task with no `**Existing tests:**` line (every plan written before that line existed) still runs in slow mode: apply step 4 to every file you touch. How to run individual test files comes from the plan's Tests header. The same ladder binds every implementer dispatch in slow mode: a task and its fix rounds, a merge fix (both sides' named tests), an integration-review fix round (the named tests of every task whose files the fix touches) and a check fix (the failing tests from the check log, plus the ladder). The mutation check is unchanged.
- **Serialized run resources in slow mode:** run a named test that needs a `serialize` run resource only while you hold that resource, and never run a resource's whole `run:` part. A named test in a part your task does not hold is a plan defect: skip it, say so in your report, and the orchestrator's check covers it.
- **The report says which runs were targeted and which were full,** so a reader can tell a mutant's run from the run that gates the commit. In slow mode the test evidence lists each command run before commit, labelled `named`, `quick`, `affected` or `widened`, and says `full suite: not run (slow mode)` where the full-suite count goes in fast mode.

## Waiting on a long run

These wait rules apply to every agent, the orchestrator included, whenever a run may take longer than a single tool call allows. The one exception is the orchestrator's checks (`fablepowers:subagent-execution`, Checks, baseline and mode): they go through the `suite-check` helper, which writes the log and `.done` itself and has its own bounded `wait`, never through a hand-written script file or an `until [ -f … ]` loop.

1. Write the run into a small script file in your scratch space. It runs the command with output to a log, then writes the exit status to a `.done` marker:

   ```bash
   # <scratch-dir>/suite.sh
   cd <worktree>
   <test command> > <scratch-dir>/suite.log 2>&1
   echo "exit $?" > <scratch-dir>/suite.done
   ```

   Remove a marker left by an earlier run (`rm -f <scratch-dir>/suite.done`), or use a new name, before you start.
2. Start `bash <scratch-dir>/suite.sh` as a background command, the way the harness reference says (on Claude Code, Bash with `run_in_background`). A one-line `( cmd; echo "exit $?" > … ) &` is not a substitute: permission layers refuse commands with groups or variables, and some harnesses kill a `&` job when the call's shell exits.
3. Wait on that marker, or the harness's completion notification for that command, in separate calls, each kept under the harness's tool timeout:

   ```bash
   timeout 540 bash -c 'until [ -f <scratch-dir>/suite.done ]; do sleep 5; done'
   ```

   Repeat the call until the marker exists, then read the marker and the log.
4. Never wait with `pgrep -f <pattern>`, and never with a sleep loop that has no completion condition. A pattern match can latch onto someone else's process (another agent's `playwright test`, a stale run) and wait on work that isn't yours.
5. The overall wait is capped at the plan's stated suite budget, or 30 minutes when the plan states none. At the cap, report the hang with the tail of the output, and stop waiting.

A harness reference may name a native mechanism in place of the marker once it is verified to reach a subagent. The marker pattern is the portable default.

## Why this replaces test-first

Past-session evidence: strict TDD produced ritual compliance (RED via `ModuleNotFoundError`, tests written from the same plan as the code) and still let the worst bug through — a tuning parameter that a test suite "covered" by asserting grid *structure* while the knob changed nothing. When one mind writes plan, test, and code in a single intent, test-first ordering doesn't buy independence. Proven-to-fail does.

## Anti-patterns to reject in your own tests

- **Structure-asserting tests:** checking shape/keys/types of output without checking values respond to inputs. The inert-knob failure mode.
- **Config knobs without a differential test:** any parameter that claims to change behavior needs a test asserting two different values produce different results.
- **Mock-echo tests:** asserting a mock was called with the arguments you just wrote. Test the seam's observable effect where possible.
- **Mirror assertions:** an expected value computed by the code under test (or its helpers) — both sides move together, so the test can't fail. Derive expectations by hand: a literal or a hand-checked fixture.
- **Change detectors:** asserting a constant equals itself, exact wording, private structure. They fail on intentional redesign and sleep through bugs. Test the behavior that depends on the decision: not `MAX_RETRIES == 5` but "a failing call is retried 5 times, never a 6th".
- **The string-presence trap:** grepping a script's, prompt's, or skill's text instead of running it proves only that the source is the source. Run the script against controlled inputs and assert its effects; for prose, the observable is the behavior it produces in the agent that reads it.
- **Testing the plan, not the spec:** if a plan detail and a spec behavior conflict, the spec wins; test the behavior.

## Bug fixes

Reproduce first: write the test that fails on the current code because of the bug, then fix. (For bugs, test-first isn't ritual — the failing test IS the reproduction, and it's the one case where ordering is genuinely load-bearing.)

## Strict-tier implementers

`fablepowers:strict-implementer` subagents follow classic red-green TDD via `prompts/implementer-strict.md` in the `fablepowers:subagent-execution` skill directory — the ritual earns its cost there. The mutation check still applies to their output; the spec-checker samples it.
