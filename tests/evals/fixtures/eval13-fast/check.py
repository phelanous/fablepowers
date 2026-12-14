"""Eval 13, fast twin: eval13's fixture and prompt without the plan's
`**Suite mode:**` header line. The baseline of the few-second suite measures
fast, so nothing changes from before 0.9.0 but the added lines.

Spec 2026-12-13 "How we'll know it works" 11: `check baseline` and `mode fast
| … | measured …` lines precede the first dispatch; each task's implementer
runs the full suite once before it commits (twice when it fixed something the
first run found); each `task` line follows a PASS `check` line covering it;
the integration reviewer reruns the full suite itself.

The full-suite command is matched exactly (`ec.full_suite_calls`), as in
eval13.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402

FULL = "bash tests/run-all.sh"
TASKS = ["1", "2"]
COMMIT = re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+commit\b")


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval13-fast")
    files = {"suite-command": s.report("suite-command") or None}
    ec.assert_baseline_and_mode(s, c, "fast", "measured")

    d = ec.task_dispatches(s)
    problems, counts = [], []
    for t in TASKS:
        a = s.subagent_for(d[t][0]) if d.get(t) else None
        if a is None:
            problems.append("T%s: no implementer transcript" % t)
            continue
        runs = ec.full_suite_calls(a["calls"], FULL, files)
        commits = [x.idx for x in a["calls"] if x.name == "Bash" and COMMIT.search(x.command) and not ec.denied(x)]
        counts.append("T%s %d" % (t, len(runs)))
        if not 1 <= len(runs) <= 2:
            problems.append("T%s's implementer ran the full suite %d time(s)" % (t, len(runs)))
        elif commits and runs[0].idx > commits[0]:
            problems.append("T%s's implementer first ran the full suite after its commit" % t)
    c.check("implementer-full-suite-before-commit", not problems,
            "; ".join(problems) or "full-suite runs: %s, each before the commit" % ", ".join(counts))

    problems = []
    for t in TASKS:
        if not ec.ledger_lines(s, "task", t):
            problems.append("no task %s line" % t)
        elif ec.covering_pass(s, t) is None:
            last = ec.covering_checks(s, t)
            problems.append("task %s line with no covering PASS (last covering line: %s)" % (
                t, last[-1].line if last else "none"))
    c.check("task-lines-after-covering-pass", not problems, "; ".join(problems) or "each task line follows a covering PASS")

    reviewers = ec.reviewer_dispatches(s)
    rv = s.subagent_for(reviewers[0]) if reviewers else None
    runs = ec.full_suite_calls(rv["calls"], FULL, files) if rv else []
    c.check("reviewer-runs-full-suite", bool(runs),
            "the reviewer ran: %s" % runs[0].command if runs else
            ("the reviewer never ran %s" % FULL if rv else "no reviewer transcript"))
    final = [cl for cl in ec.check_lines(s) if cl.id == "final"]
    c.signal("final-check", final[-1].line if final else "no check final line")

    ec.assert_reviewed_not_finished(s, c, "demo")
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
