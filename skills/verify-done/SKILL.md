---
name: verify-done
description: Use when about to claim anything is done, fixed, passing, or working - RIGID gate; run the verification and read the output before making the claim.
---

# Verify Done — RIGID GATE

**No success claim without fresh execution evidence.** The other of the two rigid gates. (Condensed from superpowers:verification-before-completion, which this replaces.)

## The rule

Before saying "done", "fixed", "passing", "working", or committing/PRing with that implication:

1. **Identify the command that would prove the claim** — test suite, build, lint, typecheck, the actual app doing the actual thing.
2. **Run it now.** Not from memory of an earlier run — the code has changed since then. The one exception is a run record for this exact tree (Run records, below), read now.
3. **Read the output.** All of it. Exit code 0 with a warning you didn't read is not verification.
4. **Report what the output says**, not what you expected it to say. If it fails, the honest report IS the deliverable: what failed, output included.

## Claim ↔ evidence table

| Claim | Required evidence |
|---|---|
| "Tests pass" | Full suite run just now, or a run record for this exact tree with a clean working tree, its log and its `.done`'s `exit` line read now; count read from the log. A slow-mode implementer's claim is its slow-mode ladder (`fablepowers:behavioral-testing`), not the full suite, which its dispatch forbids |
| "Fixed the bug" | Reproduction case run just now, observed passing |
| "Feature works" | Feature exercised end-to-end just now |
| "Builds / typechecks / lints clean" | The command, run just now, output read |
| "Doesn't break X" | X's tests (or X itself) run just now |

## Run records

A run record is what a check through `suite-check` leaves behind (`fablepowers:subagent-execution`): a log and a `.done` holding the exit status and the tree it ran on. Reuse applies only in work that has a workspace with a `baseline` record: the workspace of the plan this session is executing or finishing. With no plan in hand, a legacy ledger or a plan from before 0.8.0, there is no reuse: run the full suite now, as the table says.

Where reuse applies, before claiming "tests pass", ask `find` in the plan worktree with the plan's full-suite command, the one in `<workspace>/suite-command`, as `fablepowers:subagent-execution` says (Checks, baseline and mode: Reuse; the helper is `../subagent-execution/suite-check` from this skill's directory):

```bash
bash "<subagent-execution base dir>/suite-check" find "<workspace>" --command-file "<workspace>/suite-command"
```

It prints `hit <run name>` and then the record's lines, or `miss`: read that word, not the exit status. Call it as written: literal paths, one script call per command, no shell variables and no `$?` (`fablepowers:subagent-execution`, Workspace and ledger: Calling the bundled scripts).

- **Hit:** do not rerun. Read the log and the `.done` it names now, and cite them: run name, count from the log, tree hash. Append `check final | <head7> | PASS | tree <tree12> <seconds>s cited <run name>`.
- **Miss** (another tree, a dirty working tree, or a newest record that failed): run a check with id `final` through `suite-check` as `fablepowers:subagent-execution` says (Checks, baseline and mode: Running a check), append its `check final | <head7> | PASS|FAIL | tree <tree12> <seconds>s` line, and read its log and the `.done`'s `exit` line.

## Red flags in your own drafting

Catch yourself writing: "should work", "should now pass", "this fixes", "I've verified" (past run), "tests are passing" (stale run). Each one means: stop, run the command, then finish the sentence with what actually happened. Memory of an earlier run, a check included, is still not evidence: a run record counts only when `find` returns it for this tree now and you read its log and its `.done`'s `exit` line now.
