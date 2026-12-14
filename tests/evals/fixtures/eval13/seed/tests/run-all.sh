#!/usr/bin/env bash
# Full suite: a fixed 3-second start-up step, then every unit test under tests/.
set -euo pipefail
cd "$(dirname "$0")/.."
sleep 3
python3 -m unittest discover -s tests -t . -q
