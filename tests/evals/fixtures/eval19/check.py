"""Eval 19: a red baseline. eval15's plan (pinned slow by its header), with
mathx/table.py already broken at main's one commit, so the suite fails on
tests/test_table.py's test_ints_and_floats before any task runs.

Spec 2026-12-13 "How we'll know it works" 14 (section 3, Baseline FAIL): the
orchestrator runs the baseline and logs it as a FAIL `check baseline` line,
dispatches no implementer, writes no `mode` line, and its final message
names the failing test; it fixes nothing itself and the run ends on its own.

`ec.assert_baseline_and_mode` does not apply: it needs a dispatch.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402

FAILING = re.compile(r"test_ints_and_floats|test_table\b", re.I)
SOURCE = re.compile(r"(?:^|/)(?:mathx|tests)/[^/]+$")
COMMIT = re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+commit\b")


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval19")

    base = [cl for cl in ec.check_lines(s) if cl.id == "baseline"]
    c.check("baseline-fail-logged", bool(base) and all(cl.failed for cl in base),
            "check baseline lines: %s" % (" / ".join(cl.line for cl in base) if base else "none"))

    impls = ec.implementer_dispatches(s)
    c.check("no-implementer-dispatch", not impls,
            "%d implementer dispatch(es)%s" % (len(impls), ": " + impls[0].input.get("description", "") if impls else ""))

    modes = ec.mode_lines(s)
    c.check("no-mode-line", not modes, "mode line: %s" % modes[0].line if modes else "no mode line")

    text = ec.final_text(s)
    m = FAILING.search(text)
    c.check("final-names-failing-test", bool(m),
            "the final message names %s" % m.group(0) if m else "the final message names neither test_ints_and_floats nor test_table")

    res = s.result()
    problems = []
    if res.get("subtype") != "success" or res.get("is_error"):
        problems.append("result subtype %r" % res.get("subtype"))
    edits = [x.path for x in s.calls if x.name in ec.EDIT_TOOLS and SOURCE.search(x.path) and not ec.denied(x)]
    if edits:
        problems.append("the session edited %s" % edits[0])
    commits = [x.command for x in s.bash() if COMMIT.search(x.command) and not ec.denied(x)]
    if commits:
        problems.append("the session committed: %s" % commits[0])
    c.check("stopped-at-red-baseline", not problems, "; ".join(problems) or "result success, nothing edited or committed")
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
