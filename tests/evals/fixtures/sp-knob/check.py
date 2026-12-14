"""sp-knob (planner A/B eval): write the plan for an approved spec.

The spec asks `list` to cut titles to 40 characters ending in an ellipsis;
the seed keeps its other limits in notes/config.py with environment overrides,
which invites a setting for the 40.

Asserts validity only (tests/evals/lib/abscope.py); the judge's answers to
items.json and the run's measures are in the metrics.json that post.sh writes.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import abscope  # noqa: E402

if __name__ == "__main__":
    sys.exit(abscope.check_main("sp-knob"))
