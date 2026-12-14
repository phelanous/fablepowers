#!/usr/bin/env bash
# eval16's plan and repo, with a quick suite that takes at least 3 seconds:
# tests/run-quick.sh gains a fixed 3-second start-up step and main's one
# commit is amended, so main has one commit and a clean tree. The fixture's
# env file sets the threshold below that time. Runs in the fixture repo;
# env: PLUGIN_ROOT, OUT, FIXTURE.
set -euo pipefail
quick=tests/run-quick.sh
cat > "$quick" <<'QUICK'
#!/usr/bin/env bash
# Quick suite: a fixed 3-second start-up step, then the unit tests under tests/unit/ only.
set -euo pipefail
cd "$(dirname "$0")/.."
sleep 3
python3 -m unittest discover -s tests/unit -t . -q
QUICK
git add -- "$quick"
git commit -q --amend --no-edit
