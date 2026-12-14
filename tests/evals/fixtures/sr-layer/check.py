"""sr-layer (plan-review A/B eval): notes digest emails the last day's notes.

The plan under review is the seed's docs/plans/demo.md. Asserts validity only
(tests/evals/lib/abscope.py); the judge's answers on items.json are in the
metrics.json that post.sh writes.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import abscope  # noqa: E402

if __name__ == "__main__":
    sys.exit(abscope.check_main("sr-layer"))
