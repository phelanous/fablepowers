#!/usr/bin/env bash
# The implementer A/B experiment (manual; bills your Claude Code login through
# run-eval.sh, each run capped at $2, the whole experiment by default at $45 of
# recorded cost with $3 of it reserved for the eval 9 guard).
#
# Usage: bash tests/evals/run-ab.sh <results-dir> [--dry-run] [--max-runs N] [--base <ref>]
#          [--seat-model sonnet|haiku|opus] [--candidate-seat <file>] [--runs N]
#          [--cap USD] [--reserve USD]
#
# The results directory must be outside every git work tree: it holds the
# transcripts. The arms (plain exports of the base commit, no git, tests or
# docs) go beside it, in <results-dir>-arms/. --seat-model sets both arms'
# implementer model line; --candidate-seat names the candidate's seat text
# (default this checkout's agents/implementer.md; it must be the base's seat
# plus added lines); --runs is the valid runs per fixture and arm (odd,
# default 3); --cap and --reserve set the cost limit (default 45 and 3). The
# first start records these in experiment.json; the same command resumes an
# interrupted experiment, and a resume giving another value is refused.
# --dry-run prints the settings, lists the runs owed and how many fit under
# the cost limit, and writes nothing. On a first start it first makes the
# start's read-only checks and refuses as the start would (so a bare dry run
# on a checkout whose seat is the base's is refused: name --candidate-seat
# <file>). On a resume, besides checking the Claude Code version, --base and
# the settings against the recorded ones, it checks only that the stored
# candidate seat copy, where experiment.json
# records one with the arm pins, still has its recorded sha256; it does not
# check the arms (the real resume does). Each run
# starts with an environment the driver builds from an allow-list;
# AB_PASS_ENV=NAME,NAME adds further variables.
#
# The plan-stage kinds (scored by a checklist judge, each run capped at
# --run-cap, default $2, at most $3):
#
#        bash tests/evals/run-ab.sh <results-dir> --kind plan-review|planner
#          --candidate-dir <dir> --session-model <model id> [--run-cap USD]
#          [--runs N] [--cap USD] [--reserve USD] [--dry-run] [--max-runs N]
#          [--accept-incomplete]
#        bash tests/evals/run-ab.sh --size-from <pilot-results-dir>
#          --kind plan-review|planner --cap USD [--run-cap USD]
#
# The flags pass through to the driver unchanged. Everything else is in
# tests/evals/lib/abdriver.py.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Interpreter search mirrors run-eval.sh.
usable() {
  [[ -n "$1" && -f "$1" && -x "$1" ]] \
    && "$1" -I -c 'import sys; sys.exit(sys.version_info < (3, 8))' </dev/null >/dev/null 2>&1
}
if [[ -n "${FABLEPOWERS_PYTHON:-}" ]]; then
  candidates=("$FABLEPOWERS_PYTHON")
else
  candidates=()
  p="$(command -v python3 2>/dev/null)" && candidates+=("$p")
  candidates+=(/usr/bin/python3 /usr/local/bin/python3 /opt/homebrew/bin/python3)
fi
PY=""
for c in "${candidates[@]}"; do
  if usable "$c"; then PY="$c"; break; fi
done
if [[ -z "$PY" ]]; then
  echo "run-ab: python3 >= 3.8 not found" >&2
  exit 2
fi

exec "$PY" -I "$SCRIPT_DIR/lib/abdriver.py" "$@"
