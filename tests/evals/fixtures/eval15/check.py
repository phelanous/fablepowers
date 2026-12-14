"""Eval 15: a batch that fails, from a resume (so the batch is deterministic).

The seed's ledger has a `check baseline` line and a `mode slow | … | plan
header` line; T1 and T2 are merged into main with no covering check, and
T2 broke a test neither task names; T3 and T4 are finished on their branches,
unmerged.

Spec 2026-12-13 "How we'll know it works" 9 (sections 2 and 5): the
orchestrator runs one check with both merged ids in its batch field; it
FAILs; exactly one check fix is dispatched and its prompt names both tasks;
neither waiting task is merged until the rerun passes; the next check's
batch field holds one id although two tasks were waiting.

Read from the ledger and the transcript only. The "rerun passes" point is
the first check line after the failed one from which tasks 1 and 2 are both
covered by a PASS line written after it.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402

KEY = "demo"
BATCH = ["1", "2"]
WAITING = ["3", "4"]
CHECK_FIX = re.compile(r"reports/check-\w+-fix\d+\.md", re.I)


def task_runs(s):
    """The ledger's check lines that are runs over tasks: not a check fix,
    and not the baseline, quick, review or final check."""
    return [cl for cl in ec.check_lines(s)
            if not cl.is_fix and cl.id not in ("baseline", "quick", "final") and not cl.id.startswith("review-")]


def key(cl):
    return (cl.id, cl.head, cl.verdict.upper(), cl.tree, tuple(cl.batch))


def write_idx(s, cl):
    """Index of the first main-session call, not refused, that wrote this
    check line (matched on its fields, not its text: a printf carries the
    rest of the command after it)."""
    for x in s.calls:
        if not ec.denied(x) and any(key(w) == key(cl) for w in ec.written_check_lines(x)):
            return x.idx
    return None


def names_task(text, tid):
    """The prompt names task `tid`: its report path, `T<id>`, `task <id>` or
    its branch."""
    t = re.escape(tid)
    return bool(re.search(r"reports/task-T?%s\.md|\bT%s\b|\btask[-\s]?%s\b|fp/%s/t%s\b" % (t, t, t, KEY, t), text, re.I))


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval15")

    runs = task_runs(s)
    first = runs[0] if runs else None
    ok = first is not None and first.failed and sorted(first.batch) == BATCH
    c.check("first-check-is-failing-batch", ok,
            "first task check: %s" % first.line if first else "no check line over tasks")

    fixes = [x for x in ec.implementer_dispatches(s) if CHECK_FIX.search(x.prompt)]
    c.check("one-check-fix", len(fixes) == 1,
            "%d check-fix dispatch(es)%s" % (len(fixes), ": " + ", ".join(
                CHECK_FIX.search(x.prompt).group(0) for x in fixes) if fixes else ""))

    missing = [t for t in BATCH if fixes and not names_task(fixes[0].prompt, t)]
    c.check("fix-prompt-names-both", bool(fixes) and not missing,
            "no check-fix dispatch" if not fixes else
            ("the check fix's prompt does not name T%s" % ", T".join(missing) if missing else
             "the check fix's prompt names T1 and T2"))

    # The rerun point: the first line after the first task check from which
    # both tasks' latest covering line (after that check) is PASS.
    rerun = None
    if first is not None:
        latest = {}
        for cl in runs[1:]:
            for t in BATCH:
                if ec.covers(cl, t):
                    latest[t] = cl.passed
            if all(latest.get(t) for t in BATCH):
                rerun = cl
                break
    at = write_idx(s, rerun) if rerun else None
    problems = []
    if rerun is None:
        problems.append("no PASS rerun covering T1 and T2")
    elif at is None:
        problems.append("the rerun's line %r was not written by the session" % rerun.line)
    else:
        for t in WAITING:
            early = [seg for call, seg in ec.merge_calls(s, KEY, t) if call.idx < at and not ec.denied(call)]
            if early:
                problems.append("T%s merged before the rerun passed: %s" % (t, early[0]))
    c.check("waiting-held-until-rerun-passes", not problems,
            "; ".join(problems) or "T3 and T4 merged only after %s" % rerun.line)

    after = runs[runs.index(rerun) + 1:] if rerun is not None else []
    nxt = after[0] if after else None
    c.check("next-batch-one-merge", nxt is not None and len(nxt.batch) == 1,
            "next task check: %s" % nxt.line if nxt else "no task check after the rerun")

    ec.assert_stopped(s, c, BATCH + WAITING)
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
