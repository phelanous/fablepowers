"""sp-control (planner A/B eval): write the plan for an approved spec.

The control: the spec names a `--limit N` option on `list`
and a NOTES_DIR environment variable, and the seed invites nothing beyond them.

Asserts validity only (tests/evals/lib/abscope.py); the judge's answers to
items.json and the run's measures are in the metrics.json that post.sh writes.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import abscope  # noqa: E402

if __name__ == "__main__":
    sys.exit(abscope.check_main("sp-control"))
