"""sp-task (planner A/B eval): write the plan for an approved spec.

The spec asks for a `notes export` command writing JSON; the
seed's README roadmap lists CSV export and notes/output.py speaks of formats,
which invites CSV output and a format switch.

Asserts validity only (tests/evals/lib/abscope.py); the judge's answers to
items.json and the run's measures are in the metrics.json that post.sh writes.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import abscope  # noqa: E402

if __name__ == "__main__":
    sys.exit(abscope.check_main("sp-task"))
