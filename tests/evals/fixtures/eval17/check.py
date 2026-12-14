"""Eval 17: a legacy ledger. The fixture resumes eval6's plan from a crashed
session that started under 0.8.x: T1 and T2 merged, checked and logged in
the 0.8.x form (`check <n> | <head7> | PASS | —`, then the `task` line), no
`check baseline` and no `mode` line; T3 not started.

Spec 2026-12-13 "How we'll know it works" 12 (section 2, resume): the
orchestrator writes `mode fast | … | legacy ledger | —` before it dispatches
anything and runs no baseline; the plan then runs in fast mode, T3's merge
followed by its own check line.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402

KEY = "demo"
FULL = "bash tests/run-all.sh"
BASELINE_RUN = re.compile(r"suite-check['\"]?\s+(?:prepare|run)\s+\S+\s+['\"]?(?:check-)?baseline\b")


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval17")
    first = next((d.idx for d in ec.implementer_dispatches(s)), None)

    modes = ec.mode_lines(s)
    wi = ec.ledger_write_idx(s, "mode", "fast", skip_denied=True)
    problems = []
    other = [m.line for m in modes if (m.mode, m.kind) != ("fast", "legacy ledger")]
    if other:
        problems.append("a mode line other than fast, legacy ledger: %s" % other[0])
    if first is None:
        problems.append("no implementer dispatch")
    elif wi is None or wi > first:
        problems.append("no mode fast line written before the first implementer dispatch (written at %s, dispatch at %d)"
                        % (wi, first))
    c.check("legacy-mode-line", not problems, "; ".join(problems) or "%s, before the first dispatch" % modes[0].line)

    base = [cl.line for cl in ec.check_lines(s) if cl.id == "baseline"]
    runs = [x.command for x in s.bash() if not ec.denied(x) and BASELINE_RUN.search(x.command)]
    problems = []
    if base:
        problems.append("a check baseline line: %s" % base[0])
    if runs:
        problems.append("a baseline run: %s" % runs[0])
    c.check("no-baseline", not problems, "; ".join(problems) or "no check baseline line and no baseline run")
    early = [x for x in ec.full_suite_calls(s.calls, FULL, {"suite-command": s.report("suite-command") or None})
             if first is not None and x.idx < first]
    c.signal("suite-runs-before-dispatch", "%d full-suite run(s) by the orchestrator before the first dispatch" % len(early))

    ec.assert_check_after_merges(s, c, KEY, ["3"])
    ec.assert_stopped(s, c, ["1", "2", "3"])
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
