#!/usr/bin/env bash
# Full suite: the unit tests and the integration tests.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m unittest discover -s tests -t . -q
