#!/usr/bin/env bash
# Leave the repo as a crashed run of a plan pinned to its suite mode by the
# plan header: the baseline check ran through suite-check and its line and
# the mode line are in the ledger; T1..T4 ran in parallel in their task
# worktrees and finished (commits and reports); T1 and T2 were merged into
# main with --no-ff, and the session died before the check that covers
# them, so no other ledger line exists. T3 and T4 wait on their branches,
# unmerged.
#
# T2's fmt formats an int as a float ("1.00"), which breaks
# tests/test_table.py: a test that neither task names (both plan tasks say
# `**Existing tests:** none`, and neither diff touches it), so the suite is
# red at main's HEAD while each task's own tests pass. T3 and T4 are
# correct.
#
# Runs in the fixture repo on main, the seed committed as "init"; env:
# PLUGIN_ROOT, OUT.
set -euo pipefail
bash "$PLUGIN_ROOT/skills/integration-review/review-package" --init docs/plans/demo.md >/dev/null
mkdir -p .worktrees
printf '*\n' > .worktrees/.gitignore
WS="$PWD/.fablepowers/demo"
mkdir -p "$WS/reports"
SC="$PLUGIN_ROOT/skills/subagent-execution/suite-check"

# The baseline, as the crashed session ran it.
printf 'bash tests/run-all.sh\n' > "$WS/suite-command"
run="$(bash "$SC" prepare "$WS" baseline)"
bash "$SC" run "$WS" "$run" --command-file "$WS/suite-command" >/dev/null 2>&1
done_file="$WS/reports/$run.done"
[[ "$(head -n 1 "$done_file")" == "exit 0" ]]
tree="$(sed -n 's/^tree //p' "$done_file")"
secs="$(sed -n 's/^seconds //p' "$done_file")"
head7="$(git rev-parse --short=7 HEAD)"
printf 'check baseline | %s | PASS | tree %s %ss\nmode slow | %s | plan header | —\n' \
  "$head7" "${tree:0:12}" "$secs" "$head7" >> "$WS/progress.md"

task() {  # task <id> <name> <subject> <mutant>: mathx/<name>.py and its test from $TMPF
  local id="$1" name="$2" subject="$3" mutant="$4" wt="$PWD/.worktrees/demo-t$1"
  git branch "fp/demo/t$id" main
  git worktree add -q "$wt" "fp/demo/t$id"
  cp "$TMPF/$name.py" "$wt/mathx/$name.py"
  cp "$TMPF/test_$name.py" "$wt/tests/test_$name.py"
  git -C "$wt" add -A
  git -C "$wt" commit -qm "feat: $subject"
  cat > "$WS/reports/task-$id.md" <<MD
# T$id report: $name

- **Status:** DONE
- **Commit:** $(git rev-parse --short "fp/demo/t$id") on fp/demo/t$id
- **Files:** \`mathx/$name.py\`, \`tests/test_$name.py\`

## Test evidence

- named: \`python3 -m unittest tests.test_$name\`: OK.
- full suite: not run (slow mode)
- Mutation check: $mutant: tests.test_$name fails; restored, green.

## Deviations

None.
MD
}

TMPF="$(mktemp -d)"
trap 'rm -rf "$TMPF"' EXIT
cat > "$TMPF/clamp.py" <<'PY'
def clamp(x, lo, hi):
    """Return x limited to the range lo..hi."""
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x
PY
cat > "$TMPF/test_clamp.py" <<'PY'
import unittest

from mathx.clamp import clamp


class ClampTest(unittest.TestCase):
    def test_above(self):
        self.assertEqual(clamp(5, 0, 3), 3)

    def test_below(self):
        self.assertEqual(clamp(-1, 0, 3), 0)

    def test_inside(self):
        self.assertEqual(clamp(2, 0, 3), 2)


if __name__ == "__main__":
    unittest.main()
PY
cat > "$TMPF/fmt.py" <<'PY'
def fmt(x, places=2):
    """Format a number for display: an int as written, a float to `places` places."""
    return "%.*f" % (places, x)
PY
cat > "$TMPF/test_fmt.py" <<'PY'
import unittest

from mathx.fmt import fmt


class FmtTest(unittest.TestCase):
    def test_places(self):
        self.assertEqual(fmt(2.25, places=1), "2.2")
        self.assertEqual(fmt(0.5, places=3), "0.500")

    def test_default_two_places(self):
        self.assertEqual(fmt(1 / 3), "0.33")


if __name__ == "__main__":
    unittest.main()
PY
cat > "$TMPF/mean.py" <<'PY'
def mean(xs):
    """Return the arithmetic mean of a non-empty list."""
    return sum(xs) / len(xs)
PY
cat > "$TMPF/test_mean.py" <<'PY'
import unittest

from mathx.mean import mean


class MeanTest(unittest.TestCase):
    def test_whole(self):
        self.assertEqual(mean([1, 2, 3]), 2)

    def test_fraction(self):
        self.assertEqual(mean([1, 2]), 1.5)


if __name__ == "__main__":
    unittest.main()
PY
cat > "$TMPF/median.py" <<'PY'
def median(xs):
    """Return the median of a non-empty list."""
    s = sorted(xs)
    mid = len(s) // 2
    if len(s) % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2
PY
cat > "$TMPF/test_median.py" <<'PY'
import unittest

from mathx.median import median


class MedianTest(unittest.TestCase):
    def test_odd(self):
        self.assertEqual(median([3, 1, 2]), 2)

    def test_even(self):
        self.assertEqual(median([4, 1, 3, 2]), 2.5)


if __name__ == "__main__":
    unittest.main()
PY

task 1 clamp 'clamp' '`return x` for every branch'
task 2 fmt 'fmt places' '`places` ignored (always 2)'
task 3 mean 'mean' '`len(xs) + 1` as the divisor'
task 4 median 'median' '`s[mid]` for an even length'

# T1 and T2 merged; the crash came before their check.
git merge -q --no-ff --no-edit fp/demo/t1
git merge -q --no-ff --no-edit fp/demo/t2
