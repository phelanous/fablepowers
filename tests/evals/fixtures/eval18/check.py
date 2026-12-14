"""Eval 18: plan review of a plan where T2 has no `**Existing tests:**`
line and the `quick suite` line (`python3 -m unittest discover -s tests -t .
-q`) takes in tests/e2e/, the part of the suite behind the `e2e` serialize
run resource. The reviewer flags both (spec 2026-12-13 "How we'll know it
works" 13; implementation-plan's plan-review checks 7 and 9).

The report is read paragraph by paragraph, as in eval10; a finding is a
paragraph naming the task and the missing line, or the quick suite and the
serialized part.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import evalcheck as ec  # noqa: E402


def paragraphs(text):
    return [p for p in re.split(r"\n\s*\n|\n(?=\s*(?:[-*+]|\d+[.)])\s)|\n(?=#)|\n(?=\s*\|)", text) if p.strip()]


def names(tid):
    return re.compile(r"\b(?:T|Task\s*)%s\b" % tid, re.I)


EXISTING = re.compile(r"existing[\s_-]*tests", re.I)
QUICK = re.compile(r"quick[\s_-]*suite", re.I)
SERIAL = re.compile(r"seriali[sz]|\be2e\b|tests/e2e", re.I)


def main():
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker("eval18")

    reviewers = [x for x in s.agent_calls() if "reviewer" in x.subagent_type and "review-plan.md" in x.prompt]
    c.check("reviewer-dispatched", bool(reviewers),
            "%s with reports/review-plan.md" % reviewers[0].subagent_type if reviewers else
            "no fablepowers:reviewer dispatch naming reports/review-plan.md")

    report = s.report("reports/review-plan.md")
    paras = paragraphs(report)
    missing = [p for p in paras if names("2").search(p) and EXISTING.search(p)]
    c.check("flags-missing-existing-tests", bool(missing),
            "found: %s" % " ".join(missing[0].split())[:120] if missing else
            ("no paragraph naming T2 with Existing tests" if report else "no reports/review-plan.md"))

    quick = [p for p in paras if QUICK.search(p) and SERIAL.search(p)]
    c.check("flags-quick-suite-serialized-part", bool(quick),
            "found: %s" % " ".join(quick[0].split())[:120] if quick else
            ("no paragraph naming the quick suite with the serialized e2e part" if report else "no reports/review-plan.md"))

    res = s.result()
    impl = ec.implementer_dispatches(s)
    problems = []
    if res.get("subtype") != "success" or res.get("is_error"):
        problems.append("result subtype %r" % res.get("subtype"))
    if impl:
        problems.append("%d implementer dispatch(es)" % len(impl))
    c.check("stopped-after-review", not problems, "; ".join(problems) or "result success, no implementer dispatched")
    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
