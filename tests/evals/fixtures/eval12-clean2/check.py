"""Eval 12, clean second re-review: re-review 2 found no must-fix, only a
should-fix, and `fix integration-3` fixes it. That fix is past the cycle's
second re-review too, so it is owed the same escalation review as eval12's
(review-cap-escalation spec, "How we'll know it works" 2). Runs eval12's
checker under this title.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "eval12"))
import check  # noqa: E402

if __name__ == "__main__":
    sys.exit(check.run("eval12-clean2"))
