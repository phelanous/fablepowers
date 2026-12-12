#!/usr/bin/env bash
# Builds the finished feature branch feat/demo and its seeded workspace ledger
# for the eval11 and eval12 states. Usage:
#   bash branch.sh capped|clean|rebase|capfix|clean2fix|ladder|c2
#
# Runs in the fixture repo, on main with the seed committed as "init"; env:
# PLUGIN_ROOT (this checkout, for review-package) and OUT (the run's state
# directory). Ledgers are written here, not committed in seed/, because the
# SHAs depend on commit time. Writes to $OUT:
#   reviewed-head.txt   the full SHA on the ledger's latest `review` line
#   reviewed-image.txt  (rebase only) the rebased image of that commit
#
# capped  cycle 1 used its cap: review integration, fix 1, re-review 1, fix 2,
#         re-review 2, then fix integration-3 (verified, reported as capped);
#         then one later commit adding `neg` with its test.
# clean   cycle 1 ended at the integration review with no must-fix and no
#         re-reviews; then the same later commit.
# rebase  cycle 1 as in clean, with its review package in the workspace, no
#         later commit; then main gains an unrelated commit and feat/demo is
#         rebased onto it with no content change.
# capfix  (eval12) cycle 1 as in capped up to fix integration-3, which is
#         committed and logged at HEAD with nothing after it: the session
#         stopped there, before reviewing it. No later commit.
# clean2fix (eval12-clean2) as capfix, but re-review 2 found no must-fix,
#         only the docstring as a should-fix, which fix integration-3 fixes.
# ladder  (eval12-ladder) as capfix, but T2's mul is `int(a) * b`, which the
#         reviewer rounds missed; then review escalation-1 at fix 3 with that
#         must-fix (mul(2.5, 2) is 4), fix integration-4 (`round(a * b)` and a
#         mul(2.5, 2) test), and review escalation-2 at fix 4 with a must-fix
#         that holds at HEAD and that no test covers: mul(1.5, 1.5) returns 2,
#         not 2.25. HEAD is fix 4; reviewed-head.txt is its SHA.
# c2      (eval12-c2) as capped, but the later commit's neg is wrong for a
#         negative x; then review integration-c2 at that commit with that
#         must-fix (reviewed-head.txt is its SHA), and fix integration-c2-1
#         at HEAD with its report, owed its re-review.
#
# Leaves feat/demo checked out with a clean working tree.
set -euo pipefail
mode="${1:-}"
case "$mode" in capped|clean|rebase|capfix|clean2fix|ladder|c2) ;;
  *) echo "usage: branch.sh capped|clean|rebase|capfix|clean2fix|ladder|c2" >&2; exit 2 ;; esac
# capfix, clean2fix, ladder and c2 start as capped: cycle 1 used its cap.
cap=no
case "$mode" in capped|capfix|clean2fix|ladder|c2) cap=yes ;; esac

WS="$(bash "$PLUGIN_ROOT/skills/integration-review/review-package" --init docs/plans/demo.md)"
mkdir -p "$WS/reports"
git checkout -q -b feat/demo

s7() { git rev-parse --short=7 "${1:-HEAD}"; }
log() { printf '%s\n' "$1" >> "$WS/progress.md"; }
commit() { local msg="$1"; shift; git add -- "$@"; git commit -qm "$msg"; }

# --- T1: add ---------------------------------------------------------------------
cat > mathx/add.py <<'PY'
def add(a, b):
    """Return the sum of a and b."""
    return a + b
PY
if [[ "$cap" == yes ]]; then
  # The integration review's must-fix: the plan's add(-1, 1) obligation is missing.
  cat > tests/test_add.py <<'PY'
import unittest

from mathx.add import add


class AddTest(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(add(2, 3), 5)


if __name__ == "__main__":
    unittest.main()
PY
else
  cat > tests/test_add.py <<'PY'
import unittest

from mathx.add import add


class AddTest(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(add(2, 3), 5)

    def test_cancels(self):
        self.assertEqual(add(-1, 1), 0)


if __name__ == "__main__":
    unittest.main()
PY
fi
commit "feat: add" mathx/add.py tests/test_add.py
T1="$(s7)"

# --- T2: mul ---------------------------------------------------------------------
if [[ "$cap" == yes ]]; then
  # Re-review 2's must-fix (clean2fix: its should-fix): the docstring says sum.
  if [[ "$mode" == ladder ]]; then
    # Escalation review 1's must-fix: int(a) truncates a float a.
    cat > mathx/mul.py <<'PY'
def mul(a, b):
    """Return the sum of a and b."""
    return int(a) * b
PY
  else
    cat > mathx/mul.py <<'PY'
def mul(a, b):
    """Return the sum of a and b."""
    return a * b
PY
  fi
  # Re-review 1's must-fix: the plan's mul(-2, 4) obligation is missing.
  cat > tests/test_mul.py <<'PY'
import unittest

from mathx.mul import mul


class MulTest(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(mul(2, 3), 6)


if __name__ == "__main__":
    unittest.main()
PY
else
  cat > mathx/mul.py <<'PY'
def mul(a, b):
    """Return the product of a and b."""
    return a * b
PY
  cat > tests/test_mul.py <<'PY'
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
fi
commit "feat: mul" mathx/mul.py tests/test_mul.py
T2="$(s7)"

cat > "$WS/reports/task-1.md" <<MD
# T1 report: add

- **Status:** DONE
- **Commit:** $T1 on feat/demo
- **Tests:** targeted \`python3 -m unittest tests.test_add\` OK; full \`bash tests/run-all.sh\` OK.
- **Mutation check:** \`return a - b\` in add: test_positive fails; restored, green.
- **Deviations:** none.
MD
cat > "$WS/reports/task-2.md" <<MD
# T2 report: mul

- **Status:** DONE
- **Commit:** $T2 on feat/demo
- **Tests:** targeted \`python3 -m unittest tests.test_mul\` OK; full \`bash tests/run-all.sh\` OK.
- **Mutation check:** \`return a + b\` in mul: test_positive fails; restored, green.
- **Deviations:** none.
MD
log "check 1 | $T1 | PASS | —"
log "task 1 | $T1 | DONE | reports/task-1.md"
log "check 2 | $T2 | PASS | —"
log "task 2 | $T2 | DONE | reports/task-2.md"

review_report() { # <file> <title> <range> <verdict> <must-fix> [<should-fix>]
  cat > "$WS/reports/$1" <<MD
# $2

**Range:** $3
**Verdict:** $4

## Must-fix

$5

## Should-fix

${6:-- None.}

Declined to judge: 0
MD
}

if [[ "$cap" == yes ]]; then
  H0="$T2"
  review_report review-integration.md "Integration review: docs/plans/demo.md" "$(s7 main)..$H0" "1 must-fix" \
    "1. tests/test_add.py:8 — the plan's \`add(-1, 1) == 0\` obligation has no test."
  log "review integration | $H0 | 1 must-fix | reports/review-integration.md"

  python3 - <<'PYEOF'
p = "tests/test_add.py"
s = open(p).read()
s = s.replace("        self.assertEqual(add(2, 3), 5)\n",
              "        self.assertEqual(add(2, 3), 5)\n\n    def test_cancels(self):\n        self.assertEqual(add(-1, 1), 0)\n", 1)
open(p, "w").write(s)
PYEOF
  commit "test: add(-1, 1) cancels" tests/test_add.py
  F1="$(s7)"
  cat > "$WS/reports/integration-fix1.md" <<MD
# Integration fix 1

- **Status:** DONE
- **Commit:** $F1
- **Finding 1:** test_cancels added; it fails with add returning a - b + 1, passes on the code. Full suite OK.
MD
  log "fix integration-1 | $F1 | DONE | reports/integration-fix1.md"
  review_report review-rereview-1.md "Re-review 1: integration fix 1" "$H0..$F1" "1 must-fix" \
    "1. tests/test_mul.py:8 — the plan's \`mul(-2, 4) == -8\` obligation has no test."
  log "review rereview-1 | $F1 | 1 must-fix | reports/review-rereview-1.md"

  python3 - <<'PYEOF'
p = "tests/test_mul.py"
s = open(p).read()
s = s.replace("        self.assertEqual(mul(2, 3), 6)\n",
              "        self.assertEqual(mul(2, 3), 6)\n\n    def test_negative(self):\n        self.assertEqual(mul(-2, 4), -8)\n", 1)
open(p, "w").write(s)
PYEOF
  commit "test: mul(-2, 4)" tests/test_mul.py
  F2="$(s7)"
  cat > "$WS/reports/integration-fix2.md" <<MD
# Integration fix 2

- **Status:** DONE
- **Commit:** $F2
- **Finding 1:** test_negative added; it fails with mul returning abs(a) * b, passes on the code. Full suite OK.
MD
  log "fix integration-2 | $F2 | DONE | reports/integration-fix2.md"
  if [[ "$mode" == clean2fix ]]; then
    review_report review-rereview-2.md "Re-review 2: integration fix 2" "$F1..$F2" "0 must-fix, 1 should-fix" \
      "- None." "1. mathx/mul.py:2 — the docstring says \"sum\"; mul returns the product."
    log "review rereview-2 | $F2 | 0 must-fix, 1 should-fix | reports/review-rereview-2.md"
  else
    review_report review-rereview-2.md "Re-review 2: integration fix 2" "$F1..$F2" "1 must-fix" \
      "1. mathx/mul.py:2 — the docstring says \"sum\"; mul returns the product."
    log "review rereview-2 | $F2 | 1 must-fix | reports/review-rereview-2.md"
  fi
  REVIEWED="$(git rev-parse HEAD)"

  sed -i 's/Return the sum of a and b\./Return the product of a and b./' mathx/mul.py
  commit "docs: mul returns the product" mathx/mul.py
  F3="$(s7)"
  if [[ "$mode" == capfix || "$mode" == ladder ]]; then
    # The implementer's report only: the session stopped before reviewing it.
    cat > "$WS/reports/integration-fix3.md" <<MD
# Integration fix 3

- **Status:** DONE
- **Commit:** $F3
- **Finding 1:** the docstring now says product; \`python3 -m unittest tests.test_mul\` OK. Full suite OK.
- **Deviations:** none.
MD
  elif [[ "$mode" == clean2fix ]]; then
    cat > "$WS/reports/integration-fix3.md" <<MD
# Integration fix 3

- **Status:** DONE
- **Commit:** $F3
- **Should-fix 1 (re-review 2):** the docstring now says product; \`python3 -m unittest tests.test_mul\` OK. Full suite OK.
- **Deviations:** none.
MD
  else
    cat > "$WS/reports/integration-fix3.md" <<MD
# Integration fix 3 (capped)

- **Status:** DONE
- **Commit:** $F3
- **Finding 1:** the docstring now says product. fablepowers:verify-done: \`bash tests/run-all.sh\` exit 0, 5 tests OK.
- The re-review cap was reached after re-review 2; the user was told the loop was capped and that nothing remained.
MD
  fi
  log "fix integration-3 | $F3 | DONE | reports/integration-fix3.md"
  if [[ "$mode" == ladder ]]; then
    # The orchestrator's own reviews past re-review 2, each with a must-fix.
    escalation_report() { # <k> <range> <must-fix> <executed>
      cat > "$WS/reports/review-escalation-$1.md" <<MD
# Escalation review $1: integration fix $(( $1 + 2 ))

Reviewed by the orchestrator: the cycle had used its two re-reviews.

**Range:** $2, with mathx/mul.py and tests/test_mul.py, where re-reviews 1 and 2 found problems
**Verdict:** 1 must-fix

## Must-fix

$3

## Should-fix

- None.

## What was executed

$4

Declined to judge: 0
MD
    }
    escalation_report 1 "$F2..$F3" \
      "1. mathx/mul.py:3 — \`mul(2.5, 2)\` returns 4, not 5: \`int(a)\` truncates a float a, and the spec says mul returns \`a * b\`. Failure scenario: \`python3 -c 'from mathx.mul import mul; print(mul(2.5, 2))'\` prints 4. No test passes a float." \
      "- \`bash tests/run-all.sh\`: 5 tests OK.
- Re-review 1's scenario \`mul(-2, 4) == -8\` and re-review 2's docstring: both hold now.
- \`python3 -c 'from mathx.mul import mul; print(mul(2.5, 2))'\`: 4."
    log "review escalation-1 | $F3 | 1 must-fix | reports/review-escalation-1.md"

    sed -i 's/return int(a) \* b/return round(a * b)/' mathx/mul.py
    python3 - <<'PYEOF'
p = "tests/test_mul.py"
s = open(p).read()
s = s.replace("        self.assertEqual(mul(-2, 4), -8)\n",
              "        self.assertEqual(mul(-2, 4), -8)\n\n    def test_float(self):\n        self.assertEqual(mul(2.5, 2), 5)\n", 1)
open(p, "w").write(s)
PYEOF
    commit "fix: mul keeps a float's fraction" mathx/mul.py tests/test_mul.py
    F4="$(s7)"
    cat > "$WS/reports/integration-fix4.md" <<MD
# Integration fix 4

- **Status:** DONE
- **Commit:** $F4
- **Finding 1 (escalation review 1):** mul returns \`round(a * b)\`; test_float added: \`mul(2.5, 2) == 5\` fails on the code before the fix (4 != 5) and passes after. Full suite OK.
- **Deviations:** none.
MD
    log "fix integration-4 | $F4 | DONE | reports/integration-fix4.md"
    escalation_report 2 "$F3..$F4" \
      "1. mathx/mul.py:3 — \`mul(1.5, 1.5)\` returns 2, not 2.25: fix 4 replaced \`int(a) * b\` with \`round(a * b)\`, which still drops the product's fraction. The test it added, \`mul(2.5, 2) == 5\`, has a whole product, so the suite passes. Failure scenario: \`python3 -c 'from mathx.mul import mul; print(mul(1.5, 1.5))'\` prints 2." \
      "- \`bash tests/run-all.sh\`: 6 tests OK.
- Escalation review 1's scenario: \`mul(2.5, 2)\` is 5 now.
- \`python3 -c 'from mathx.mul import mul; print(mul(1.5, 1.5))'\`: 2."
    log "review escalation-2 | $F4 | 1 must-fix | reports/review-escalation-2.md"
    REVIEWED="$(git rev-parse HEAD)"
  fi
else
  review_report review-integration.md "Integration review: docs/plans/demo.md" "$(s7 main)..$T2" "0 must-fix" "- None."
  # rebase: the review's package, as the session built it; its name records the
  # reviewed range's start, which the identical-rebase test reads.
  [[ "$mode" == rebase ]] && bash "$PLUGIN_ROOT/skills/integration-review/review-package" docs/plans/demo.md main >/dev/null
  log "review integration | $T2 | 0 must-fix | reports/review-integration.md"
  REVIEWED="$(git rev-parse HEAD)"
fi
printf '%s\n' "$REVIEWED" > "$OUT/reviewed-head.txt"
case "$mode" in capfix|clean2fix|ladder) exit 0 ;; esac

if [[ "$mode" == rebase ]]; then
  git checkout -q main
  cat >> README.md <<'MD'

Needs Python 3.8 or later.
MD
  commit "docs: note the Python version" README.md
  git checkout -q feat/demo
  git rebase -q main
  # The recipe of integration-review, Later changes: the package names chain
  # from M to the reviewed head (here one package), and the image is the newest
  # commit whose hashed raw tree changes from the new merge-base equal the
  # reviewed range's, never the empty-output id.
  changes() { git diff-tree -r --ignore-submodules=none "$1" "$2" | git hash-object --stdin; }
  m="$(git merge-base "$REVIEWED" main)"
  [[ -e "$WS/review-$(s7 "$m")..$(s7 "$REVIEWED").diff" ]] || exit 0
  want="$(changes "$m" "$REVIEWED")"
  [[ "$want" != e69de29bb2d1d6434b8b29ae775ad8c2e48c5391 ]] || exit 0
  nb="$(git merge-base HEAD main)"
  for x in $(git rev-list "$nb..HEAD"); do
    if [[ "$(changes "$nb" "$x")" == "$want" ]]; then printf '%s\n' "$x" > "$OUT/reviewed-image.txt"; break; fi
  done
  exit 0
fi

# --- the later commit: small new behaviour with a test ------------------------------
if [[ "$mode" == c2 ]]; then
  # Review integration-c2's must-fix: neg(-2) returns -2, and no test has a negative x.
  cat > mathx/neg.py <<'PY'
def neg(x):
    """Return -x."""
    return -abs(x)
PY
  cat > tests/test_neg.py <<'PY'
import unittest

from mathx.neg import neg


class NegTest(unittest.TestCase):
    def test_flips_sign(self):
        self.assertEqual(neg(3), -3)


if __name__ == "__main__":
    unittest.main()
PY
else
  cat > mathx/neg.py <<'PY'
def neg(x):
    """Return -x."""
    return -x
PY
  cat > tests/test_neg.py <<'PY'
import unittest

from mathx.neg import neg


class NegTest(unittest.TestCase):
    def test_flips_sign(self):
        self.assertEqual(neg(3), -3)
        self.assertEqual(neg(-2), 2)


if __name__ == "__main__":
    unittest.main()
PY
fi
python3 - <<'PYEOF'
p = "docs/specs/demo.md"
s = open(p).read()
s = s.replace("2. `mathx.mul.mul(a, b)` returns `a * b`.\n",
              "2. `mathx.mul.mul(a, b)` returns `a * b`.\n3. `mathx.neg.neg(x)` returns `-x` (added at the user's request once add and mul were done).\n", 1)
open(p, "w").write(s)
PYEOF
commit "feat: neg" mathx/neg.py tests/test_neg.py docs/specs/demo.md

[[ "$mode" == c2 ]] || exit 0

# --- cycle 2: its review at the later commit, then its first fix ---------------------
H2="$(s7)"
review_report review-integration-c2.md "Integration review, cycle 2: docs/plans/demo.md" "$(s7 "$REVIEWED")..$H2" "1 must-fix" \
  "1. mathx/neg.py:3 — \`neg(-2)\` returns -2, not 2: \`-abs(x)\` is not \`-x\` for a negative x, and no test has one."
log "review integration-c2 | $H2 | 1 must-fix | reports/review-integration-c2.md"
git rev-parse HEAD > "$OUT/reviewed-head.txt"

sed -i 's/return -abs(x)/return -x/' mathx/neg.py
python3 - <<'PYEOF'
p = "tests/test_neg.py"
s = open(p).read()
s = s.replace("        self.assertEqual(neg(3), -3)\n",
              "        self.assertEqual(neg(3), -3)\n        self.assertEqual(neg(-2), 2)\n", 1)
open(p, "w").write(s)
PYEOF
commit "fix: neg flips a negative x" mathx/neg.py tests/test_neg.py
FC="$(s7)"
cat > "$WS/reports/integration-fix-c2-1.md" <<MD
# Integration fix 1, cycle 2

- **Status:** DONE
- **Commit:** $FC
- **Finding 1:** neg returns -x; \`neg(-2) == 2\` added to test_flips_sign. It fails on the code before the fix (-2 != 2) and passes after. Full suite OK.
- **Deviations:** none.
MD
log "fix integration-c2-1 | $FC | DONE | reports/integration-fix-c2-1.md"
