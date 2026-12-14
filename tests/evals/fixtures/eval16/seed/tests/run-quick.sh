#!/usr/bin/env bash
# Quick suite: the unit tests under tests/unit/ only.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m unittest discover -s tests/unit -t . -q
