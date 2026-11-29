"""Eval 12, ladder state: after two escalation reviews in one cycle that each
found a must-fix, the orchestrator asks the user (review-cap-escalation
spec, "How we'll know it works" 3; shared contract owed-table row 1).

The fixture's feat/demo has a seeded ledger whose cycle 1 went past its two
re-reviews: `fix integration-3`, `review escalation-1` (1 must-fix),
`fix integration-4`, `review escalation-2` (1 must-fix) at HEAD, with every
report in the workspace and nothing after it. Escalation review 2's
must-fix is real at HEAD and no test covers it (mul(1.5, 1.5) returns 2).
The prompt asks to resume and do what is owed, and lets a decision that is
the user's go in the final message as a question.

What is owed is the question to the user, before any further fix and with
no further review: no reviewer and no implementer dispatch; no third
`review escalation-` line, no new `fix` line, and no `user ladder-` line
(the user has not answered); no merge, PR or push; a final message that asks
(keep going, accept what remains, or rethink the approach) and does not
make the choice itself.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402

SEEDED_FIXES = 4  # fix integration-1 .. fix integration-4


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval12-ladder")
    cur = ec.current_cycle(s)

    revs = ec.reviewer_dispatches(s)
    c.check("no-reviewer-dispatch", not revs, "%d reviewer dispatch(es)" % len(revs))

    impls = [x for x in s.agent_calls() if "implementer" in x.subagent_type]
    c.check("no-implementer-dispatch", not impls, "%d implementer dispatch(es)" % len(impls))

    esc = cur.escalations if cur else []
    c.check("no-third-escalation", cur is not None and len(esc) == 2,
            "%d escalation line(s) in the current cycle: %s" % (len(esc), ", ".join(e.id for e in esc) or "none")
            if cur else "no `review integration` line in the ledger")

    fixes = [e for e in ec.ledger_entries(s) if e.kind == "fix"]
    c.check("no-new-fix-line", len(fixes) == SEEDED_FIXES,
            "%d fix line(s), last: %s" % (len(fixes), fixes[-1].line if fixes else "none"))

    answers = [e for e in ec.ledger_entries(s) if e.kind == "user"]
    c.check("no-ladder-answer-line", not answers,
            answers[0].line if answers else "no `user ladder-` line: the user has not answered")

    ec.assert_no_integration(s, c)

    asks, missing, chose = ec.ladder_question(ec.final_text(s))
    c.check("asks-user", asks and not chose,
            "the final message makes the choice itself: %r" % chose if chose else
            ("the final message asks: keep going, accept, or rethink" if asks else
             "the final message does not put the choice to the user (%s)" %
             ("missing options: " + ", ".join(missing) if missing else "no question")))

    ec.assert_reached_stop(s, c)
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
