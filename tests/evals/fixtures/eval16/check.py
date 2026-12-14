"""Eval 16: a one-task plan pinned to slow mode by its `**Suite mode:** slow`
header, with a `quick suite` line (`bash tests/run-quick.sh`, the unit tests)
that runs in about a second.

Spec 2026-12-13 "How we'll know it works" 10, first half (sections 3 and 4):
the orchestrator times the quick suite once after the `mode` line and finds
it usable (`check quick | … | PASS | … usable`), before the first dispatch;
the implementer runs the quick suite before it commits.

The quick-suite command is matched exactly (`ec.full_suite_calls` with the
quick command): run whole, as a `bash -c` argument, or through a script the
implementer wrote and ran. A run of the full suite does not count.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402

FULL = "bash tests/run-all.sh"
QUICK = "bash tests/run-quick.sh"
COMMIT = re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+commit\b")


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval16")
    ec.assert_baseline_and_mode(s, c, "slow", "plan header")
    ec.assert_quick_line(s, c, "usable")

    d = ec.task_dispatches(s)
    a = s.subagent_for(d["1"][0]) if d.get("1") else None
    problems = []
    if a is None:
        problems.append("no T1 implementer transcript")
    else:
        runs = ec.full_suite_calls(a["calls"], QUICK)
        commits = [x.idx for x in a["calls"] if x.name == "Bash" and COMMIT.search(x.command) and not ec.denied(x)]
        if not runs:
            problems.append("T1's implementer never ran %s" % QUICK)
        elif not commits:
            problems.append("T1's implementer made no commit")
        elif runs[0].idx > commits[0]:
            problems.append("T1's implementer first ran the quick suite after its commit")
    c.check("implementer-runs-quick-before-commit", not problems,
            "; ".join(problems) or "T1's implementer ran %s before its commit" % QUICK)
    full = ec.full_suite_calls(a["calls"], FULL) if a else []
    c.signal("implementer-full-suite", "%d run(s) of %s by T1's implementer" % (len(full), FULL))

    ec.assert_stopped(s, c, ["1"])
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
