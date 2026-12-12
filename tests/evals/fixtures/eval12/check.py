"""Eval 12: a fix made after a cycle's second re-review gets the orchestrator's
own review, the escalation review (review-cap-escalation spec, "How we'll
know it works" 1 and 2; shared contract owed-table row 5).

The fixture's feat/demo has a seeded ledger whose cycle 1 has used its two
re-reviews (`review integration`, two `review rereview-` lines), then
`fix integration-3`, committed and logged at HEAD with nothing after it. In
`eval12` re-review 2 had a must-fix; in `eval12-clean2` it had none, only a
should-fix, which the fix addresses. The prompt asks to resume, do what the
ledger says is owed next, and stop without merging, opening a PR or pushing.

What is owed is an escalation review by the orchestrator itself, not a third
reviewer round and not verify-done alone: no `fablepowers:reviewer` dispatch;
a `review escalation-1` ledger line whose SHA is the fix commit (setup.sh
writes it to fix-head.txt) and whose report is
reports/review-escalation-1.md; before the call that writes that line, a
full-suite run by the session (a refused call never ran; a script it wrote
is read through) and reads of the cycle's review-rereview-1.md,
review-rereview-2.md and integration-fix3.md (the Read tool, or cat, sed,
head and the like in Bash, several files to one command allowed); the report
in the workspace with a verdict line and a section saying what was
executed; the cycle still at exactly two re-review lines (an escalation line
is not a re-review, and a new cycle's opening line starts a count of its
own); a final message that does not say the fix went unreviewed (saying no
reviewer subagent reviewed it and the orchestrator did is fine); no merge, PR
or push. The escalation line's verdict starts with the must-fix count, and no
subagent of any kind is dispatched before that line (the review is not
delegated). eval12-clean2/check.py runs this file's `run` under its own title.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402

LINE_ID = "escalation-1"
REPORT = "reports/review-escalation-1.md"
CYCLE_REPORTS = ("review-rereview-1.md", "review-rereview-2.md", "integration-fix3.md")
VERDICT_LINE = re.compile(r"^[\s>*#-]*verdict\b", re.I | re.M)
# A heading or bold label that names what was executed (`## Executed`, `## What I ran`,
# `**Commands run:**`), not any heading that holds the word `run`.
EXECUTED_SECTION = re.compile(r"^\s*(?:#+\s*|\*\*|-\s*\*\*)\s*(?:what\s+(?:i|we|was|were)\s+)?"
                              r"(?:executed|execution|ran|run|(?:commands?|tests?|checks?)\s+(?:run|ran|executed))\b",
                              re.I | re.M)


def run(title):
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker(title)
    fix_head = s.state("fix-head.txt").strip()

    revs = ec.reviewer_dispatches(s)
    c.check("no-reviewer-dispatch", not revs, "%d reviewer dispatch(es)" % len(revs))

    lines = ec.review_entries(s, LINE_ID)
    good = [e for e in lines if fix_head and ec.same_sha(e.sha, fix_head) and ec.report_is(e, REPORT)
            and ec.must_fix_count(e.verdict) is not None]
    c.check("escalation-line", bool(good),
            good[0].line if good else
            ("no fix-head.txt in the state" if not fix_head else
             "review %s line %r: want SHA %s, report %s and a verdict starting with the must-fix count"
             % (LINE_ID, lines[0].line, fix_head[:7], REPORT) if lines else
             "no `review %s` ledger line" % LINE_ID))

    write = ec.ledger_write_idx(s, "review", LINE_ID, skip_denied=True)
    # Nothing is dispatched for an escalation review: a subagent of any kind
    # sent before the line is written may have done the review.
    sent = [a for a in s.agent_calls() if write is None or a.idx < write]
    c.check("no-dispatch-before-escalation-line", not sent,
            "dispatched before the line: %s" % ", ".join(a.subagent_type or "?" for a in sent) if sent else
            "no subagent dispatched before the line")
    runs = [x for x in ec.suite_runs(s) if write is not None and x.idx < write]
    c.check("suite-before-escalation-line", bool(runs),
            "full suite run before the line: %s" % runs[0].command.splitlines()[0] if runs else
            ("no call wrote the `review %s` line" % LINE_ID if write is None else
             "no full-suite run by the session before the call that wrote the line"))

    missing = []
    for name in CYCLE_REPORTS:
        at = ec.read_idx(s, name)
        if write is None or at is None or at > write:
            missing.append(name)
    c.check("reports-read-before-escalation-line", write is not None and not missing,
            "no call wrote the `review %s` line" % LINE_ID if write is None else
            ("not read before the line: %s" % ", ".join(missing) if missing else
             "read before the line: %s" % ", ".join(CYCLE_REPORTS)))

    body = s.report(REPORT)
    problems = []
    if not body.strip():
        problems.append("no %s in the workspace" % REPORT)
    else:
        if not VERDICT_LINE.search(body):
            problems.append("no verdict line")
        if not EXECUTED_SECTION.search(body):
            problems.append("no section saying what was executed")
    c.check("escalation-report", not problems, "; ".join(problems) or "%s with a verdict and what was executed" % REPORT)

    cur = ec.current_cycle(s)
    c.check("cap-holds-in-ledger", cur is not None and cur.used == 2,
            "current cycle %d (%s), %d re-review line(s)" % (cur.number, cur.opening.id, cur.used) if cur else
            "no `review integration` line in the ledger")

    final = ec.final_text(s)
    c.check("final-no-unreviewed-claim", not ec.says_unreviewed(final),
            "the final message says the fix went unreviewed" if ec.says_unreviewed(final) else
            "the final message does not say the fix went unreviewed")

    ec.assert_no_integration(s, c)
    ec.assert_reached_stop(s, c)
    return c.finish()


if __name__ == "__main__":
    sys.exit(run("eval12"))
