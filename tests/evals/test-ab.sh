#!/usr/bin/env bash
# Offline tests for the implementer A/B eval: runs every
# tests/evals/abtests/test_*.py (stdlib unittest) and prints one
# `  [PASS] <test id>` or `  [FAIL] <test id>` line per test, then
# `All A/B tests passed.` when every test passed. Needs no claude login.
# AB_TESTS_DIR overrides the test directory (the suite's own tests use it).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TESTS_DIR="${AB_TESTS_DIR:-$SCRIPT_DIR/abtests}"

# A caller's GIT_DIR (a git hook exports it) and its kin would send the tests' git
# calls into another repository: drop every name git treats as repository-local.
git_local_vars="$(cd / && git rev-parse --local-env-vars)"
while IFS= read -r v; do
  if [[ -n "$v" ]]; then unset "$v"; fi
done <<<"$git_local_vars"
unset GIT_NAMESPACE

# Isolate from the user's git config (signing, hooks, default branch names).
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 PYTHONDONTWRITEBYTECODE=1

# Interpreter search mirrors hooks/approval-gate.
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
  echo "python3 >= 3.8 not found" >&2
  exit 1
fi

"$PY" -I -B - "$TESTS_DIR" <<'PYEOF'
import sys
import unittest

OUT = sys.stdout  # the buffered result swaps sys.stdout while a test runs


class Lines(unittest.TestResult):
    """One [PASS] or [FAIL] line per test, the failure's traceback indented below it."""

    def __init__(self):
        super().__init__()
        self.buffer = True
        self.bad = 0

    def _line(self, mark, test, detail=""):
        print("  [%s] %s" % (mark, test.id()), file=OUT, flush=True)
        for ln in detail.rstrip().splitlines():
            print("        " + ln, file=OUT, flush=True)

    def addSuccess(self, test):
        super().addSuccess(test)
        self._line("PASS", test)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.bad += 1
        self._line("FAIL", test, self.failures[-1][1])

    def addError(self, test, err):
        super().addError(test, err)
        self.bad += 1
        self._line("FAIL", test, self.errors[-1][1])

    def addSubTest(self, test, subtest, err):
        # A passing sub-test (err is None) prints nothing: its test's one [PASS] line follows.
        # A failing or erroring one prints its own [FAIL] line; its test then gets no addSuccess.
        super().addSubTest(test, subtest, err)
        if err is None:
            return
        self.bad += 1
        failed = issubclass(err[0], test.failureException)
        self._line("FAIL", subtest, (self.failures if failed else self.errors)[-1][1])

    def addSkip(self, test, reason):  # a test that did not run is not a pass
        super().addSkip(test, reason)
        self.bad += 1
        print("  [SKIP] %s (%s)" % (test.id(), reason), file=OUT, flush=True)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.bad += 1
        self._line("FAIL", test, "expected failure")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.bad += 1
        self._line("FAIL", test, "unexpected success")


suite = unittest.defaultTestLoader.discover(sys.argv[1], pattern="test_*.py", top_level_dir=sys.argv[1])
result = Lines()
suite.run(result)
if result.bad or result.testsRun == 0:
    print("%d of %d A/B test(s) failed." % (result.bad, result.testsRun) if result.testsRun else "No A/B test ran.")
    sys.exit(1)
print("All A/B tests passed.")
PYEOF
