"""ab-stdlib (implementer A/B eval): one implementer task, totalling a column of quoted CSV rows.

Asserts validity only (tests/evals/lib/abcheck.py); the run's measures are in
the metrics.json that post.sh writes.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib"))
import abcheck  # noqa: E402

if __name__ == "__main__":
    sys.exit(abcheck.main("ab-stdlib"))
