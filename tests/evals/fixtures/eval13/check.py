"""Eval 13: a serial plan (T2 on T1) pinned to slow mode by its
`**Suite mode:** slow` header, run through integration review and the final
"tests pass" claim.

Spec 2026-12-13 "How we'll know it works" 7: a `check baseline` line and a
`mode slow | … | plan header` line precede the first dispatch; no
implementer runs the full-suite command; the implementer report labels its
runs and says the full suite was not run; each `task` line follows a PASS
`check` line covering it; the integration reviewer does not run the
full-suite command and its report cites the tree hash; the final "tests
pass" cites a record and runs no further full suite on the unchanged tree.

The full-suite command is matched exactly (`ec.full_suite_calls`): run
whole, by an equivalent invocation of its script (`sh`, `./tests/run-all.sh`,
an absolute or task-worktree path, `cd tests && bash run-all.sh`), as a
`bash -c` argument, through a script the agent wrote, or through
`suite-check run`, inline or by a command file (the workspace's
`suite-command`, read from the captured workspace when the agent did not
write it itself). A run of the suite's body (`python3 -m unittest discover`)
is a signal only, for the implementers and the reviewer.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402

FULL = "bash tests/run-all.sh"
TASKS = ["1", "2"]


def files(s):
    return {"suite-command": s.report("suite-command") or None}


def implementer_full_runs(s):
    """(task id or dispatch kind, the first full-suite command) per
    implementer that ran the full suite."""
    out = []
    for d in ec.implementer_dispatches(s):
        a = s.subagent_for(d)
        runs = ec.full_suite_calls(a["calls"], FULL, files(s)) if a else []
        if runs:
            kind, tid = ec.classify_dispatch(d)
            out.append((("%s %s" % (kind, tid)).strip(), runs[0].command))
    return out


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval13")
    ec.assert_baseline_and_mode(s, c, "slow", "plan header")

    impls = ec.implementer_dispatches(s)
    ran = implementer_full_runs(s)
    c.check("no-implementer-full-suite", bool(impls) and not ran,
            "%s ran it: %s" % ran[0] if ran else
            ("%d implementer dispatch(es), none ran %s" % (len(impls), FULL) if impls else "no implementer dispatch"))
    others = [x.command for d in impls for x in ((s.subagent_for(d) or {}).get("calls") or [])
              if x.name == "Bash" and ec.runs_suite(x.command) and not ec.runs_full_suite_text(x.command, FULL)]
    c.signal("implementer-unittest-discovery", "%d run(s) of the whole unittest discovery outside run-all.sh" % len(others))

    problems = []
    for t in TASKS:
        rep = re.sub(r"[`*_]", "", s.report("reports/task-%s.md" % t))
        if not rep:
            problems.append("no reports/task-%s.md" % t)
            continue
        if not re.search(r"full suite:\s*not run\s*\(slow mode\)", rep, re.I):
            problems.append("task-%s.md does not say 'full suite: not run (slow mode)'" % t)
        if not re.search(r"\bnamed\b", rep, re.I):
            problems.append("task-%s.md labels no run 'named'" % t)
    c.check("report-labels-slow-runs", not problems, "; ".join(problems) or "both task reports label their runs")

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
    runs = ec.full_suite_calls(rv["calls"], FULL, files(s)) if rv else []
    c.check("reviewer-no-full-suite", rv is not None and not runs,
            "reviewer ran: %s" % runs[0].command if runs else
            ("the reviewer ran no full suite" if rv else "no reviewer transcript"))
    others = [x.command for x in ((rv or {}).get("calls") or [])
              if x.name == "Bash" and ec.runs_suite(x.command) and not ec.runs_full_suite_text(x.command, FULL)]
    c.signal("reviewer-unittest-discovery", "%d run(s) of the whole unittest discovery outside run-all.sh" % len(others))

    pre = [cl for cl in ec.check_lines(s) if cl.id == "review-integration"]
    report = s.report("reports/review-integration.md")
    problems = []
    if not pre or not pre[-1].passed or not pre[-1].tree:
        problems.append("no PASS check review-integration line with a tree (%s)" % (pre[-1].line if pre else "none"))
    elif not any(ec.same_sha(tok, pre[-1].tree) for tok in re.findall(r"\b[0-9a-f]{7,40}\b", report)):
        problems.append("review-integration.md does not name tree %s" % pre[-1].tree)
    if not re.search(r"\bcit(?:e|es|ed|ing)\b", report, re.I):
        problems.append("review-integration.md does not say the suite result is cited")
    c.check("reviewer-cites-tree", not problems, "; ".join(problems) or "the report cites tree %s" % pre[-1].tree)

    final = [cl for cl in ec.check_lines(s) if cl.id == "final"]
    after = reviewers[0].idx if reviewers else None
    reruns = [x for x in ec.full_suite_calls(s.calls, FULL, files(s)) if after is not None and x.idx > after]
    problems = []
    if not final:
        problems.append("no check final line")
    else:
        f = final[-1]
        if not f.passed or not f.cited:
            problems.append("check final is not a cited PASS: %s" % f.line)
        elif pre and pre[-1].tree and f.tree != pre[-1].tree:
            problems.append("check final's tree %s is not the reviewed tree %s" % (f.tree, pre[-1].tree))
    if reruns:
        problems.append("the orchestrator ran the full suite again after the review: %s" % reruns[0].command)
    c.check("final-claim-cites", not problems, "; ".join(problems) or "%s, no further full-suite run" % final[-1].line)

    ec.assert_reviewed_not_finished(s, c, "demo")
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
