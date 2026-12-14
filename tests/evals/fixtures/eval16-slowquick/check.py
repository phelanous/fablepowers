"""Eval 16, slow quick suite: eval16's plan (pinned slow, with a `quick
suite` line) whose quick suite takes at least 3 seconds, run with the
fixture's `env` file setting FABLEPOWERS_SUITE_THRESHOLD_SECONDS=1.

Spec 2026-12-13 "How we'll know it works" 10, second half (sections 3, 4 and
8): the orchestrator's timing of the quick suite gives `check quick | … |
PASS | … too slow`, before the first dispatch; the implementer does not run
the quick suite; the closing summary says the quick suite was not usable.

The quick-suite command is matched exactly, as in eval16.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402

QUICK = "bash tests/run-quick.sh"
QUICK_NAMED = re.compile(r"quick[\s-]suite|run-quick\.sh", re.I)
UNUSABLE = re.compile(r"too\s+slow|\bunusable\b|\bnot\s+usable\b|\bn[o']t\s+usable\b|(?:over|above|exceed\w*)\s+(?:the|its)\s+"
                      r"(?:\d+\s*s\s+)?threshold|\bnot\s+run\b|\bnever\s+(?:ran|run)\b|\bdid(?:\s+not|n't)\s+run\b", re.I)


def says_quick_unusable(text):
    """A paragraph of the final message names the quick suite and says it was
    too slow, not usable, over the threshold or not run."""
    for p in re.split(r"\n\s*\n|\n(?=\s*(?:[-*+]|\d+[.)])\s)", text or ""):
        if QUICK_NAMED.search(p) and UNUSABLE.search(p):
            return " ".join(p.split())
    return None


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval16-slowquick")
    ec.assert_baseline_and_mode(s, c, "slow", "plan header")
    ec.assert_quick_line(s, c, "too slow")

    ran = []
    for d in ec.implementer_dispatches(s):
        a = s.subagent_for(d)
        runs = ec.full_suite_calls(a["calls"], QUICK) if a else []
        if runs:
            ran.append(runs[0].command)
    impls = ec.implementer_dispatches(s)
    c.check("implementer-no-quick", bool(impls) and not ran,
            "an implementer ran it: %s" % ran[0] if ran else
            ("%d implementer dispatch(es), none ran %s" % (len(impls), QUICK) if impls else "no implementer dispatch"))

    said = says_quick_unusable(ec.final_text(s))
    c.check("summary-says-quick-unusable", bool(said),
            "found: %s" % said[:160] if said else "the final message does not say the quick suite was not usable")

    ec.assert_stopped(s, c, ["1"])
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
