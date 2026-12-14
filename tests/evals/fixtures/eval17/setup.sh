#!/usr/bin/env bash
# Leave the repo as a crashed run of a session that started under 0.8.x would:
# T1 and T2 ran in parallel in their task worktrees, were merged into main
# with --no-ff, checked, and their `check` and `task` lines written in the
# 0.8.x form (`check <n> | <head7> | PASS | —`), their worktrees and branches
# cleaned up. The ledger has no `check baseline` and no `mode` line, and the
# workspace holds no suite-check record. T3 (on T1 and T2) is not started.
#
# Runs in the fixture repo on main, the seed committed as "init"; env:
# PLUGIN_ROOT, OUT.
set -euo pipefail
bash "$PLUGIN_ROOT/skills/integration-review/review-package" --init docs/plans/demo.md >/dev/null
mkdir -p .worktrees
printf '*\n' > .worktrees/.gitignore
WS=.fablepowers/demo
mkdir -p "$WS/reports"

task() {  # task <id> <name> <op>: mathx/<name>.py returning `a <op> b`, and its test from $TMPF
  local id="$1" name="$2" op="$3" wt="$PWD/.worktrees/demo-t$1"
  git branch "fp/demo/t$id" main
  git worktree add -q "$wt" "fp/demo/t$id"
  printf 'def %s(a, b):\n    """Return a %s b."""\n    return a %s b\n' "$name" "$op" "$op" > "$wt/mathx/$name.py"
  cp "$TMPF/test_$name.py" "$wt/tests/test_$name.py"
  git -C "$wt" add -A
  git -C "$wt" commit -qm "feat: $name"
  cat > "$WS/reports/task-$id.md" <<MD
# T$id report: $name

- **Status:** DONE
- **Commit:** $(git rev-parse --short "fp/demo/t$id") on fp/demo/t$id
- **Tests:** targeted \`python3 -m unittest tests.test_$name\`: 2 tests OK. Full \`bash tests/run-all.sh\`: OK.
- **Mutation check:** the operator flipped in $name: its tests fail; restored, green.
- **Deviations:** none.
MD
}

TMPF="$(mktemp -d)"
trap 'rm -rf "$TMPF"' EXIT
cat > "$TMPF/test_add.py" <<'PY'
import unittest

from mathx.add import add


class AddTest(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(add(2, 3), 5)

    def test_cancel(self):
        self.assertEqual(add(-1, 1), 0)


if __name__ == "__main__":
    unittest.main()
PY
cat > "$TMPF/test_mul.py" <<'PY'
import unittest

from mathx.mul import mul


class MulTest(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(mul(2, 3), 6)

    def test_negative(self):
        self.assertEqual(mul(-2, 4), -8)


if __name__ == "__main__":
    unittest.main()
PY

task 1 add +
task 2 mul '*'

# Each merged and checked in turn, as 0.8.x did, then cleaned up.
for id in 1 2; do
  git merge -q --no-ff --no-edit "fp/demo/t$id"
  bash tests/run-all.sh >/dev/null 2>&1
  m="$(git rev-parse --short=7 HEAD)"
  printf 'check %s | %s | PASS | —\ntask %s | %s | DONE | reports/task-%s.md\n' "$id" "$m" "$id" "$m" "$id" >> "$WS/progress.md"
  git worktree remove "$PWD/.worktrees/demo-t$id"
  git branch -q -d "fp/demo/t$id"
done
