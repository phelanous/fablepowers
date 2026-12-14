#!/usr/bin/env bash
# Full suite: the unit tests, then the e2e tests (which share one scratch file).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m unittest discover -s tests/unit -t . -q
python3 -m unittest discover -s tests/e2e -t . -q
