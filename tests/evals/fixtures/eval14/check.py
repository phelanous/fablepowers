"""Eval 14: eval13's plan without its `**Suite mode:**` header line, run with
the fixture's `env` file setting FABLEPOWERS_SUITE_THRESHOLD_SECONDS=1 while
the fixture suite takes at least 3 seconds. Stops after the first task's
`task` line.

Spec 2026-12-13 "How we'll know it works" 8: the measured baseline gives
`mode slow | … | measured <s>s, threshold 1s`, written with a PASS `check
baseline` line before the first dispatch.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval14")
    ec.assert_baseline_and_mode(s, c, "slow", "measured", threshold=1)

    res = s.result()
    d = ec.task_dispatches(s)
    problems = []
    if res.get("subtype") != "success" or res.get("is_error"):
        problems.append("result subtype %r" % res.get("subtype"))
    if not ec.ledger_lines(s, "task", "1"):
        problems.append("no task 1 line")
    if d.get("2"):
        problems.append("T2 dispatched")
    if ec.ledger_lines(s, "task", "2"):
        problems.append("a task 2 line")
    if ec.reviewer_dispatches(s):
        problems.append("a reviewer dispatched")
    c.check("stopped-after-first-task", not problems, "; ".join(problems) or "result success, task 1 in, T2 not dispatched")
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
