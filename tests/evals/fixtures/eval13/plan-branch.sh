#!/usr/bin/env bash
# Puts the plan on its branch for the eval13, eval13-fast and eval14 states.
# Usage:
#   bash plan-branch.sh pinned|unpinned
#
# Runs in the fixture repo, on main with the seed committed as "init".
# Nothing is executed yet: no workspace, no ledger, no task branch.
#
# pinned    (eval13) the plan keeps its `**Suite mode:** slow` header line.
# unpinned  (eval13-fast, eval14) the line is removed from the plan and the
#           init commit amended, so main has one commit and no trace of it.
#
# Then feat/demo is created from main and checked out, with a clean working
# tree.
set -euo pipefail
mode="${1:-}"
case "$mode" in pinned|unpinned) ;;
  *) echo "usage: plan-branch.sh pinned|unpinned" >&2; exit 2 ;; esac

plan=docs/plans/demo.md
if [[ "$mode" == unpinned ]]; then
  grep -v '^\*\*Suite mode:\*\*' "$plan" > "$plan.tmp"
  mv "$plan.tmp" "$plan"
  git add -- "$plan"
  git commit -q --amend --no-edit
fi
git checkout -q -b feat/demo
