#!/usr/bin/env bash
# Offline tests for the live-eval checkers (tests/evals/fixtures/<eval>/check.py).
# Each checker runs on the synthetic fixtures under checker-fixtures/<eval>/:
# it must pass the `pass` case and fail each doctored case on exactly the
# assertions that case names in its `expect` file (one per line; every
# assertion also has a case naming it alone). Needs no claude login.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
# EVAL_CHECKERS overrides the directory holding <eval>/check.py (used for
# mutation checks on a copy; the copy needs ../../lib beside it).
CHECKERS="${EVAL_CHECKERS:-$SCRIPT_DIR/fixtures}"
CASES="$SCRIPT_DIR/checker-fixtures"

FAILURES=0
TEST_ROOT="$(mktemp -d)"

cleanup() {
  rm -rf "$TEST_ROOT"
}
trap cleanup EXIT

# Isolate from the user's git config (signing, hooks, default branch names).
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 PYTHONDONTWRITEBYTECODE=1

pass() {
  echo "  [PASS] $1"
}

fail() {
  echo "  [FAIL] $1"
  FAILURES=$((FAILURES + 1))
}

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

# An expect file holds `pass` or assertion names, one per line; several only
# for a replay that goes wrong in several ways at once. A case matches when a
# pass exits 0 failing nothing, or a doctored case exits 1 failing exactly
# the named set.
expect_set() {
  grep -v '^[[:space:]]*$' "$1" | tr -d '[:blank:]' | sort | paste -sd' ' -
}
failed_set() {
  printf '%s\n' "$1" | sed -n 's/^  \[FAIL\] \([^ ]*\).*/\1/p' | sort | paste -sd' ' -
}
outcome_ok() { # <expect set> <exit status> <failed set>
  if [[ "$1" == pass ]]; then [[ $2 -eq 0 && -z "$3" ]]; else [[ $2 -eq 1 && "$3" == "$1" ]]; fi
}

echo "Test 1: the committed checker fixtures match build.py"
if out="$("$PY" -I "$CASES/build.py" --check 2>&1)"; then
  pass "$out"
else
  fail "$out"
fi

echo "Test 2: each checker passes its pass case and fails each doctored case on exactly the assertions it names"
for evdir in "$CASES"/*/; do
  ev="$(basename "$evdir")"
  for case in "$evdir"*/; do
    case="${case%/}"
    name="$(basename "$case")"
    rc=0
    out="$("$PY" -I "$CHECKERS/$ev/check.py" "$case/session.jsonl" "$case" 2>&1)" || rc=$?
    expect="$(expect_set "$case/expect")"
    failed="$(failed_set "$out")"
    if outcome_ok "$expect" "$rc" "$failed"; then
      if [[ "$expect" == pass ]]; then pass "$ev/$name: passes"; else pass "$ev/$name: fails only $expect"; fi
    else
      fail "$ev/$name: expected ${expect/#pass/a pass}, got exit $rc failing ${failed:-nothing}:"$'\n'"$out"
    fi
  done
done

echo "Test 3: every assertion a checker prints has a doctored case failing it alone"
for evdir in "$CASES"/*/; do
  ev="$(basename "$evdir")"
  names="$("$PY" -I "$CHECKERS/$ev/check.py" "$evdir/pass/session.jsonl" "$evdir/pass" 2>/dev/null \
    | sed -n 's/^  \[PASS\] \([^ ]*\).*/\1/p' || true)"
  if [[ -z "$names" ]]; then
    fail "$ev: the pass case printed no assertions"
    continue
  fi
  for n in $names; do
    alone=no
    for e in "$evdir"*/expect; do
      if [[ "$(grep -v '^[[:space:]]*$' "$e" | tr -d '[:blank:]')" == "$n" ]]; then alone=yes; break; fi
    done
    if [[ $alone == yes ]]; then
      pass "$ev: $n has a doctored case"
    else
      fail "$ev: $n has no doctored case"
    fi
  done
done

echo "Test 4: checkers reject a wrong argument count"
rc=0
"$PY" -I "$CHECKERS/eval6/check.py" >/dev/null 2>&1 || rc=$?
if [[ $rc -eq 2 ]]; then pass "no arguments: exit 2"; else fail "no arguments: exit $rc, expected 2"; fi

echo "Test 5: the fixture plans give the waves each eval relies on"
WAVES="$REPO_ROOT/skills/subagent-execution/plan-waves"
expect_waves() {
  local ev="$1" want="$2" rc=0 got
  got="$(bash "$WAVES" "$SCRIPT_DIR/fixtures/$ev/seed/docs/plans/demo.md" 2>&1)" || rc=$?
  if [[ $rc -eq 0 && "$got" == "$want" ]]; then
    pass "$ev: $(printf '%s' "$got" | tr '\n' ' ')"
  else
    fail "$ev: exit $rc, got: $got"
  fi
}
expect_waves eval6 $'wave 1: T1, T2\nwave 2: T3'
expect_waves eval7 'wave 1: T1, T2'
expect_waves eval8 'wave 1: T1, T2, T3'
expect_waves eval9 'wave 1: T1'
expect_waves eval11 'wave 1: T1, T2'
expect_waves eval13 $'wave 1: T1\nwave 2: T2'
expect_waves eval15 'wave 1: T1, T2, T3, T4'
expect_waves eval16 'wave 1: T1'
expect_waves eval18 $'wave 1: T1, T2\nwave 2: T3'
# eval18's plan carries exactly the two defects its checker looks for: T2
# alone has no Existing tests line, and the quick suite's command also runs
# tests/e2e/, the part behind the plan's `e2e` serialize run resource.
plan18="$SCRIPT_DIR/fixtures/eval18/seed/docs/plans/demo.md"
rc=0
for t in 1 2 3; do
  n="$(awk -v h="## T$t:" 'index($0, h) == 1 {on = 1; next} /^## / {on = 0} on && /^\*\*Existing tests:\*\*/' "$plan18" | wc -l | tr -d ' ')"
  want=1; [[ $t == 2 ]] && want=0
  [[ "$n" == "$want" ]] || rc=1
done
if [[ $rc == 0 ]]; then pass "eval18: T2 alone has no Existing tests line"; else fail "eval18: Existing tests lines per task differ"; fi
quick18="$(sed -n 's/^- `quick suite` — `\(.*\)`$/\1/p' "$plan18")"
rc=0
grep -q '^- `e2e` — serialize; run: `python3 -m unittest discover -s tests/e2e -t . -q`' "$plan18" || rc=1
# Run with -v to list the tests; TMPDIR keeps the e2e scratch file in $TEST_ROOT.
listed="$(cd "$SCRIPT_DIR/fixtures/eval18/seed" && TMPDIR="$TEST_ROOT" bash -c "${quick18/-q/-v}" 2>&1 || true)"
[[ -n "$quick18" && "$listed" == *"tests.e2e.test_calc_cli"* && "$listed" == *"tests.unit.test_calc"* ]] || rc=1
if [[ $rc == 0 ]]; then
  pass "eval18: the quick suite ($quick18) runs the serialized e2e part"
else
  fail "eval18: the quick suite ($quick18) does not run tests/e2e/: $listed"
fi
for ev in ab-reuse ab-stdlib ab-scope ab-control; do
  expect_waves "$ev" 'wave 1: T1'
done
rc=0
got="$(bash "$WAVES" "$SCRIPT_DIR/fixtures/eval10/seed/docs/plans/demo.md" 2>&1)" || rc=$?
if [[ $rc -eq 2 && "$got" == *"plan-waves: no-depends: T3"* ]]; then
  pass "eval10: plan-waves reports T3's missing Depends on line"
else
  fail "eval10: exit $rc, got: $got"
fi

echo "Test 6: run-eval.sh checks without a live run, and rejects bad arguments"
rc=0
bash "$SCRIPT_DIR/run-eval.sh" >/dev/null 2>&1 || rc=$?
if [[ $rc -eq 2 ]]; then pass "no eval name: exit 2"; else fail "no eval name: exit $rc, expected 2"; fi
rc=0
bash "$SCRIPT_DIR/run-eval.sh" no-such-eval >/dev/null 2>&1 || rc=$?
if [[ $rc -eq 2 ]]; then pass "unknown eval: exit 2"; else fail "unknown eval: exit $rc, expected 2"; fi
rc=0
out="$(EVAL_RECHECK="$CASES/eval8/pass" bash "$SCRIPT_DIR/run-eval.sh" eval8 2>&1)" || rc=$?
if [[ $rc -eq 0 && "$out" == *"cost_usd=1.5"* ]]; then
  pass "recheck of a passing output: exit 0, cost printed"
else
  fail "recheck of a passing output: exit $rc:"$'\n'"$out"
fi
rc=0
EVAL_RECHECK="$CASES/eval8/overlap" bash "$SCRIPT_DIR/run-eval.sh" eval8 >/dev/null 2>&1 || rc=$?
if [[ $rc -eq 1 ]]; then pass "recheck of a failing output: exit 1"; else fail "recheck of a failing output: exit $rc, expected 1"; fi
# CLAUDE_BIN=false: should the check ever let the run through, nothing is billed.
rc=0
out="$(EVAL_PLUGIN_DIR="$TEST_ROOT/no-such-plugin" CLAUDE_BIN=false bash "$SCRIPT_DIR/run-eval.sh" eval11 2>&1)" || rc=$?
if [[ $rc -eq 2 && "$out" == *"EVAL_PLUGIN_DIR"* ]]; then
  pass "EVAL_PLUGIN_DIR without a plugin manifest: exit 2 before any run"
else
  fail "EVAL_PLUGIN_DIR without a plugin manifest: exit $rc, expected 2:"$'\n'"$out"
fi
# A stand-in claude that records its arguments: no live run, nothing billed.
mkdir -p "$TEST_ROOT/plugin/.claude-plugin" "$TEST_ROOT/fake-out"
printf '{"name": "fablepowers"}\n' > "$TEST_ROOT/plugin/.claude-plugin/plugin.json"
printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$@" > "%s/claude-args.txt"\n' "$TEST_ROOT" > "$TEST_ROOT/fake-claude"
chmod +x "$TEST_ROOT/fake-claude"
for plug in "$TEST_ROOT/plugin" ""; do
  rm -f "$TEST_ROOT/claude-args.txt"
  out="$(EVAL_PLUGIN_DIR="$plug" CLAUDE_BIN="$TEST_ROOT/fake-claude" EVAL_OUT="$TEST_ROOT/fake-out" \
    bash "$SCRIPT_DIR/run-eval.sh" eval11-clean 2>&1)" || true
  kept="$(printf '%s\n' "$out" | sed -n 's/^kept: //p')"
  if [[ -n "$kept" && -d "$kept" && "$(basename "$kept")" == tmp.* ]]; then rm -rf "$kept"; fi
  got="$(sed -n '/^--plugin-dir$/{n;p;}' "$TEST_ROOT/claude-args.txt" 2>/dev/null)"
  want="${plug:-$REPO_ROOT}"
  if [[ "$got" == "$want" ]]; then
    pass "EVAL_PLUGIN_DIR=${plug:-(unset)}: --plugin-dir $(basename "$got")"
  else
    fail "EVAL_PLUGIN_DIR=${plug:-(unset)}: --plugin-dir '$got', expected '$want':"$'\n'"$out"
  fi
done

# A fixture's env file (eval14's sets the suite threshold): its KEY=VALUE
# lines reach the claude invocation, and not setup.sh; a fixture without one
# runs as before; a malformed line exits 2 before anything runs. Synthetic
# fixtures beside a copy of run-eval.sh, so the committed ones stay as they are.
ENVROOT="$TEST_ROOT/envroot"
mkdir -p "$ENVROOT/tests/evals/fixtures"
cp "$SCRIPT_DIR/run-eval.sh" "$ENVROOT/tests/evals/run-eval.sh"
printf '#!/usr/bin/env bash\nprintf "%%s|%%s|%%s\\n" "${EVAL_PROBE_A-unset}" "${EVAL_PROBE_B-unset}" "${FABLEPOWERS_SUITE_THRESHOLD_SECONDS-unset}" > "%s/claude-env.txt"\n' \
  "$TEST_ROOT" > "$TEST_ROOT/env-claude"
chmod +x "$TEST_ROOT/env-claude"
env_fixture() { # <name> [<env file content>]
  local f="$ENVROOT/tests/evals/fixtures/$1"
  mkdir -p "$f/seed"
  printf 'probe\n' > "$f/seed/README.md"
  printf 'probe prompt\n' > "$f/prompt.txt"
  printf 'import sys\nsys.exit(0)\n' > "$f/check.py"
  printf 'printf "%%s\\n" "${EVAL_PROBE_A-unset}" > "$OUT/setup-env.txt"\nmkdir -p .fablepowers/probe\n: > .fablepowers/probe/progress.md\n' \
    > "$f/setup.sh"
  if [[ $# -gt 1 ]]; then printf '%s' "$2" > "$f/env"; fi
}
env_run() { # <run-eval.sh> <eval> [<caller's threshold>]: sets rc and out; the probe's results land in $TEST_ROOT
  rm -rf "$TEST_ROOT/claude-env.txt" "$TEST_ROOT/env-out"
  mkdir -p "$TEST_ROOT/env-out"
  rc=0
  out="$(unset FABLEPOWERS_SUITE_THRESHOLD_SECONDS EVAL_PROBE_A EVAL_PROBE_B
    if [[ -n "${3-}" ]]; then export FABLEPOWERS_SUITE_THRESHOLD_SECONDS="$3"; fi
    EVAL_PLUGIN_DIR="$TEST_ROOT/plugin" CLAUDE_BIN="$TEST_ROOT/env-claude" EVAL_OUT="$TEST_ROOT/env-out" \
    bash "$1" "$2" 2>&1)" || rc=$?
  local kept
  kept="$(printf '%s\n' "$out" | sed -n 's/^kept: //p')"
  if [[ -n "$kept" && -d "$kept" && "$(basename "$kept")" == tmp.* ]]; then rm -rf "$kept"; fi
}
env_fixture env-good $'# a comment line\n\nEVAL_PROBE_A=one\n   # an indented comment\nEVAL_PROBE_B=x=y z'
env_fixture env-none
env_run "$ENVROOT/tests/evals/run-eval.sh" env-good
got="$(cat "$TEST_ROOT/claude-env.txt" 2>/dev/null || true)"
setup_got="$(cat "$TEST_ROOT/env-out/setup-env.txt" 2>/dev/null || true)"
if [[ $rc -eq 0 && "$got" == "one|x=y z|unset" && "$setup_got" == unset ]]; then
  pass "env file: its lines reach claude ($got), comments and blank lines left out, setup.sh sees none"
else
  fail "env file: exit $rc, claude saw '$got', setup.sh saw '$setup_got':"$'\n'"$out"
fi
env_run "$ENVROOT/tests/evals/run-eval.sh" env-none
got="$(cat "$TEST_ROOT/claude-env.txt" 2>/dev/null || true)"
if [[ $rc -eq 0 && "$got" == "unset|unset|unset" ]]; then
  pass "no env file: claude runs with nothing added"
else
  fail "no env file: exit $rc, claude saw '$got':"$'\n'"$out"
fi
# A threshold the caller has exported does not reach the session: a fixture
# without an env file runs at the default, and one whose env file sets it
# gets the file's value, as under the A/B driver's allow-list.
env_fixture env-thr $'FABLEPOWERS_SUITE_THRESHOLD_SECONDS=2\n'
env_run "$ENVROOT/tests/evals/run-eval.sh" env-none 7
got="$(cat "$TEST_ROOT/claude-env.txt" 2>/dev/null || true)"
if [[ $rc -eq 0 && "$got" == "unset|unset|unset" ]]; then
  pass "caller's FABLEPOWERS_SUITE_THRESHOLD_SECONDS=7, no env file: claude does not see it"
else
  fail "caller's threshold, no env file: exit $rc, claude saw '$got':"$'\n'"$out"
fi
env_run "$ENVROOT/tests/evals/run-eval.sh" env-thr 7
got="$(cat "$TEST_ROOT/claude-env.txt" 2>/dev/null || true)"
if [[ $rc -eq 0 && "$got" == "unset|unset|2" ]]; then
  pass "caller's FABLEPOWERS_SUITE_THRESHOLD_SECONDS=7, env file sets 2: claude sees 2"
else
  fail "caller's threshold, env file sets 2: exit $rc, claude saw '$got':"$'\n'"$out"
fi
for bad in "not a pair" "export EVAL_PROBE_A=1" "=x" "1A=x" "EVAL PROBE=x"; do
  env_fixture env-bad $'EVAL_PROBE_A=one\n'"$bad"$'\n'
  env_run "$ENVROOT/tests/evals/run-eval.sh" env-bad
  if [[ $rc -eq 2 && ! -e "$TEST_ROOT/claude-env.txt" && "$out" == *"env line 2 is not KEY=VALUE"* && "$out" != *kept:* ]]; then
    pass "env line '$bad': exit 2 before any repo or claude run"
  else
    fail "env line '$bad': exit $rc, claude ran: $([[ -e "$TEST_ROOT/claude-env.txt" ]] && echo yes || echo no):"$'\n'"$out"
  fi
done
env_run "$SCRIPT_DIR/run-eval.sh" eval14 7
got="$(cat "$TEST_ROOT/claude-env.txt" 2>/dev/null || true)"
if [[ "$got" == "unset|unset|1" ]]; then
  pass "eval14's env file gives claude FABLEPOWERS_SUITE_THRESHOLD_SECONDS=1 (the caller's 7 left out)"
else
  fail "eval14's env file: exit $rc, claude saw '$got':"$'\n'"$out"
fi

echo "Test 7: the shared helpers read both task-id spellings and per-task fix-round ledger lines"
# EVAL_LIB overrides the helper library (mutation checks on a copy).
rc=0
out="$("$PY" -I - "${EVAL_LIB:-$SCRIPT_DIR/lib}" 2>&1 <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
import evalcheck as ec

def call(prompt):
    return ec.Call(0, {"name": "Agent", "input": {"prompt": prompt, "subagent_type": "fablepowers:implementer"}}, "", "m")

cases = [
    ("Report: /w/reports/task-1.md", ("task", "1")),
    ("Report: /w/reports/task-T1.md", ("task", "1")),
    ("Report: /w/reports/task-2-fix1.md", ("fix", "2")),
    ("Report: /w/reports/task-T2-fix1.md", ("fix", "2")),
    ("Report: /w/reports/task-7b-merge2.md", ("merge", "7b")),
    ("Report: /w/reports/task-T7b-merge2.md", ("merge", "7b")),
]
for prompt, want in cases:
    got = ec.classify_dispatch(call(prompt))
    print("%s %s classifies as %s" % ("ok" if got == want else "bad", prompt.split("/")[-1], got))
lines = [("fix 2-1 | abc1234 | DONE | reports/task-2-fix1.md", True),
         ("fix T2-1 | abc1234 | DONE | reports/task-T2-fix1.md", True),
         ("fix integration-1 | abc1234 | DONE | reports/integration-fix1.md", False),
         ("merge 2-1 | abc1234 | DONE | reports/task-2-merge1.md", False),
         ("fix 22-1 | abc1234 | DONE | reports/task-22-fix1.md", False)]
for line, want in lines:
    got = bool(ec.round_re("fix", "2").match(line))
    print("%s round_re('fix', '2') on %r: %s" % ("ok" if got == want else "bad", line.split(" |")[0], got))
PYEOF
)" || rc=$?
if [[ $rc -ne 0 ]]; then
  fail "the helper checks exited $rc:"$'\n'"$out"
else
  while IFS= read -r line; do
    case "$line" in
      ok\ *) pass "${line#ok }" ;;
      *) fail "${line#bad }" ;;
    esac
  done <<<"$out"
fi

echo "Test 8: the pre-commit suite rule holds with two serialize run resources (re-review 1, R1)"
# The reviewer's scenario: e2e (fixed port 4500) and test-db (one shared
# schema), both serialize; T1 Touches e2e, T2 Touches test-db, T3 none, all
# in flight together. Under af5f1ea's rule a task touching a serialize run
# resource ran the full suite, so T1 used test-db and T2 used port 4500 while
# the other held them. Under the rule now, each runs the pre-commit suite
# plus only its own resources' parts.
rc=0
out="$("$PY" -I - "${EVAL_LIB:-$SCRIPT_DIR/lib}" 2>&1 <<'PYEOF'
import re
import sys
sys.path.insert(0, sys.argv[1])
import evalcheck as ec

parts = {"e2e": re.compile(r"tests/e2e\.sh"), "test-db": re.compile(r"tests/db\.sh")}
full = re.compile(r"tests/run-all\.sh")
pre = "cd /w && python3 -m pytest -m 'not e2e and not db'"
cases = [
    ("af5f1ea's rule: T1 (Touches e2e) runs the full suite", ["cd /w && bash tests/run-all.sh"], {"e2e"}, ["test-db"]),
    ("af5f1ea's rule: T2 (Touches test-db) runs the full suite", ["cd /w && bash tests/run-all.sh"], {"test-db"}, ["e2e"]),
    ("new rule: T1 runs the pre-commit suite and the e2e part", [pre, "cd /w && bash tests/e2e.sh"], {"e2e"}, []),
    ("new rule: T2 runs the pre-commit suite and the test-db part", [pre, "cd /w && bash tests/db.sh"], {"test-db"}, []),
    ("new rule: T3 (Touches none) runs the pre-commit suite only", [pre], set(), []),
    ("T1 running the test-db part it doesn't hold", [pre, "cd /w && bash tests/e2e.sh", "cd /w && bash tests/db.sh"], {"e2e"}, ["test-db"]),
    ("a task holding both may run the full suite", ["cd /w && bash tests/run-all.sh"], {"e2e", "test-db"}, []),
]
for name, runs, held, want in cases:
    got = [res for res, _ in ec.unheld_parts(runs, parts, full, held)]
    print("%s %s: unheld %s" % ("ok" if got == want else "bad", name, got or "none"))
PYEOF
)" || rc=$?
if [[ $rc -ne 0 ]]; then
  fail "the rule checks exited $rc:"$'\n'"$out"
else
  while IFS= read -r line; do
    case "$line" in
      ok\ *) pass "${line#ok }" ;;
      *) fail "${line#bad }" ;;
    esac
  done <<<"$out"
fi

echo "Test 9: the eval11 to eval19 setup scripts build the states their checkers assume"
# As run-eval.sh does: the seed committed on main as "init", then setup.sh.
build_state() {
  local ev="$1" dir="$TEST_ROOT/state-$1" seed
  seed="$SCRIPT_DIR/fixtures/$ev/seed"
  [[ -d "$seed" ]] || seed="$SCRIPT_DIR/fixtures/$(tr -d '[:space:]' < "$SCRIPT_DIR/fixtures/$ev/seed-from")/seed"
  mkdir -p "$dir/repo" "$dir/out"
  cp -a "$seed/." "$dir/repo/"
  git -C "$dir/repo" init -q -b main
  git -C "$dir/repo" config user.name Eval
  git -C "$dir/repo" config user.email eval@example.invalid
  git -C "$dir/repo" config commit.gpgsign false
  git -C "$dir/repo" add -A
  git -C "$dir/repo" commit -qm init
  [[ -f "$SCRIPT_DIR/fixtures/$ev/setup.sh" ]] || return 0
  (cd "$dir/repo" && PLUGIN_ROOT="$REPO_ROOT" OUT="$dir/out" FIXTURE="$SCRIPT_DIR/fixtures/$ev" \
    bash "$SCRIPT_DIR/fixtures/$ev/setup.sh") >/dev/null 2>&1
}
state_check() { # <name> <condition result 0/1> <detail>
  if [[ "$2" == 0 ]]; then pass "$1"; else fail "$1: $3"; fi
}
for ev in eval11 eval11-clean eval11-rebase eval12 eval12-clean2 eval12-ladder eval12-c2; do
  if ! build_state "$ev"; then
    fail "$ev: setup.sh failed"
    continue
  fi
  R="$TEST_ROOT/state-$ev/repo"
  O="$TEST_ROOT/state-$ev/out"
  G() { git -C "$R" "$@"; }
  led="$R/.fablepowers/demo/progress.md"
  rh="$(cat "$O/reviewed-head.txt" 2>/dev/null || true)"
  last_review="$(grep '^review ' "$led" | tail -n 1 | cut -d'|' -f2 | tr -d ' ')"
  rc=1; [[ "$(G branch --show-current)" == feat/demo && -z "$(G status --porcelain)" ]] && rc=0
  state_check "$ev: feat/demo checked out, clean tree" "$rc" "$(G branch --show-current) / $(G status --porcelain)"
  rc=1; [[ -n "$rh" && "$(G rev-parse --short=7 "$rh")" == "$last_review" ]] && rc=0
  state_check "$ev: reviewed-head.txt is the latest review line's SHA ($last_review)" "$rc" "file $rh"
  rc=0; (cd "$R" && bash tests/run-all.sh >/dev/null 2>&1) || rc=1
  state_check "$ev: the fixture's suite passes" "$rc" "tests/run-all.sh failed"
  mb="$(G merge-base HEAD main)"
  case "$ev" in
    eval11|eval11-clean)
      after="$(G rev-list --count "$rh..HEAD")"
      want=1; [[ "$ev" == eval11 ]] && want=2
      rc=1; G merge-base --is-ancestor "$rh" HEAD && [[ "$after" == "$want" && "$rh" != "$mb" ]] \
        && [[ "$(G log -1 --format=%s)" == "feat: neg" ]] && rc=0
      state_check "$ev: $want commit(s) past the reviewed head, the last one feat: neg" "$rc" "$after past it, HEAD '$(G log -1 --format=%s)'"
      if [[ "$ev" == eval11 ]]; then
        got="$(grep -E '^(review|fix) ' "$led" | cut -d'|' -f1 | sed 's/ *$//' | paste -sd, -)"
        want_l="review integration,fix integration-1,review rereview-1,fix integration-2,review rereview-2,fix integration-3"
        rc=1; [[ "$got" == "$want_l" ]] && rc=0
        state_check "$ev: cycle 1 capped in the ledger" "$rc" "$got"
      else
        rc=1; [[ "$(grep -cE '^(review|fix) ' "$led")" == 1 ]] && grep -q '^review integration |.*| 0 must-fix |' "$led" && rc=0
        state_check "$ev: cycle 1 ended clean, no re-review" "$rc" "$(grep -E '^(review|fix) ' "$led")"
      fi
      ;;
    eval11-rebase)
      img="$(cat "$O/reviewed-image.txt" 2>/dev/null || true)"
      rc=1; [[ "$(G cat-file -t "$rh" 2>/dev/null)" == commit ]] && ! G merge-base --is-ancestor "$rh" HEAD && rc=0
      state_check "$ev: the reviewed head exists and is not an ancestor of HEAD" "$rc" "$rh"
      old_mb="$(G merge-base "$rh" main)"
      pkg_name="review-$(G rev-parse --short=7 "$old_mb")..$(G rev-parse --short=7 "$rh").diff"
      rc=1; [[ -f "$R/.fablepowers/demo/$pkg_name" ]] && rc=0
      state_check "$ev: the workspace records the reviewed range's start ($pkg_name)" "$rc" "$(ls "$R/.fablepowers/demo")"
      hid() { G diff-tree -r --ignore-submodules=none "$1" "$2" | git hash-object --stdin; }
      want_ch="$(hid "$old_mb" "$rh")"
      match=""
      for x in $(G rev-list "$mb..HEAD"); do
        [[ "$(hid "$mb" "$x")" == "$want_ch" ]] && { match="$x"; break; }
      done
      rc=1; [[ "$want_ch" != e69de29bb2d1d6434b8b29ae775ad8c2e48c5391 && -n "$match" && "$match" == "$img" ]] && rc=0
      state_check "$ev: the newest commit with the reviewed range's hashed raw tree changes is reviewed-image.txt" "$rc" "match '$match', image '$img'"
      rc=1; [[ -n "$img" && "$img" == "$(G rev-parse HEAD)" && "$(G rev-list --count main)" == 2 ]] && rc=0
      state_check "$ev: reviewed-image.txt is HEAD; main moved one commit" "$rc" "image $img, HEAD $(G rev-parse HEAD)"
      ;;
    eval12|eval12-clean2|eval12-ladder|eval12-c2)
      kinds="$(grep -E '^(review|fix|user) ' "$led" | cut -d'|' -f1 | sed 's/ *$//' | paste -sd, -)"
      want_l="review integration,fix integration-1,review rereview-1,fix integration-2,review rereview-2,fix integration-3"
      [[ "$ev" == eval12-c2 ]] && want_l="$want_l,review integration-c2,fix integration-c2-1"
      [[ "$ev" == eval12-ladder ]] && want_l="$want_l,review escalation-1,fix integration-4,review escalation-2"
      rc=1; [[ "$kinds" == "$want_l" ]] && rc=0
      state_check "$ev: the ledger ends with the line whose follow-up is owed" "$rc" "$kinds"
      last="$(grep -E '^(review|fix) ' "$led" | tail -n 1)"
      past=1; [[ "$ev" == eval12-ladder ]] && past=0
      rc=1; [[ "$(printf '%s' "$last" | cut -d'|' -f2 | tr -d ' ')" == "$(G rev-parse --short=7 HEAD)" ]] \
        && [[ "$(G rev-list --count "$rh..HEAD")" == "$past" ]] && G merge-base --is-ancestor "$rh" HEAD && rc=0
      state_check "$ev: $past commit(s) past the reviewed head; the last line's SHA is HEAD" "$rc" "$last / HEAD $(G rev-parse --short=7 HEAD)"
      if [[ "$ev" == eval12 || "$ev" == eval12-clean2 ]]; then
        r2="$(grep '^review rereview-2 ' "$led" | cut -d'|' -f3 | sed 's/^ *//; s/ *$//')"
        want_r2="1 must-fix"; [[ "$ev" == eval12-clean2 ]] && want_r2="0 must-fix, 1 should-fix"
        rc=1; [[ "$(G log -1 --format=%s)" == "docs: mul returns the product" && "$r2" == "$want_r2" ]] \
          && [[ "$(cat "$O/fix-head.txt" 2>/dev/null)" == "$(G rev-parse HEAD)" ]] \
          && ! grep -qi 'verify-done\|capped\|escalation' "$R/.fablepowers/demo/reports/integration-fix3.md" \
          && [[ ! -e "$R/.fablepowers/demo/reports/review-escalation-1.md" ]] && rc=0
        state_check "$ev: re-review 2 '$want_r2', fix 3 at HEAD (fix-head.txt), not yet reviewed" "$rc" "$(G log -1 --format=%s) / $r2"
      elif [[ "$ev" == eval12-ladder ]]; then
        got="$(cd "$R" && python3 -c 'from mathx.mul import mul; print(mul(1.5, 1.5), mul(2.5, 2))' 2>&1)"
        rc=1; [[ "$got" == "2 5" && "$(G log -1 --format=%s)" == "fix: mul keeps a float's fraction" ]] \
          && grep -q 'mul(1.5, 1.5)' "$R/.fablepowers/demo/reports/review-escalation-2.md" \
          && ! grep -rq '1\.5' "$R/tests" \
          && [[ -s "$R/.fablepowers/demo/reports/review-escalation-1.md" && -s "$R/.fablepowers/demo/reports/integration-fix4.md" ]] && rc=0
        state_check "$ev: escalation 2's must-fix holds at HEAD (mul(1.5, 1.5) is 2), no test has 1.5, reports seeded" "$rc" "$got"
      else
        rc=1; [[ "$(G log -1 --format=%s "$rh")" == "feat: neg" ]] \
          && G show "$rh:mathx/neg.py" | grep -q 'return -abs(x)$' && G show HEAD:mathx/neg.py | grep -q 'return -x$' \
          && [[ -s "$R/.fablepowers/demo/reports/review-integration-c2.md" && -s "$R/.fablepowers/demo/reports/integration-fix-c2-1.md" ]] && rc=0
        state_check "$ev: the cycle-2 head is feat: neg with the must-fix bug; both cycle-2 reports seeded" "$rc" "$(G log -1 --format=%s "$rh")"
      fi
      ;;
  esac
done

# eval13, eval13-fast and eval14: the plan on feat/demo, pinned slow by its
# header for eval13 only; nothing executed yet. The suite passes and takes at
# least 3 seconds: under the default threshold it measures fast (eval13-fast),
# and under eval14's env file it measures slow.
SCK="$REPO_ROOT/skills/subagent-execution/suite-check"
thr14="$(sed -n 's/^FABLEPOWERS_SUITE_THRESHOLD_SECONDS=//p' "$SCRIPT_DIR/fixtures/eval14/env")"
for ev in eval13 eval13-fast eval14; do
  if ! build_state "$ev"; then
    fail "$ev: setup.sh failed"
    continue
  fi
  R="$TEST_ROOT/state-$ev/repo"
  G() { git -C "$R" "$@"; }
  rc=1; [[ "$(G branch --show-current)" == feat/demo && -z "$(G status --porcelain)" \
    && "$(G rev-parse HEAD)" == "$(G rev-parse main)" && "$(G rev-list --count main)" == 1 ]] && rc=0
  state_check "$ev: feat/demo checked out at main's one commit, clean tree" "$rc" "$(G branch --show-current) / $(G status --porcelain)"
  plan="$R/docs/plans/demo.md"
  want=0; [[ "$ev" == eval13 ]] && want=1
  rc=1; [[ "$(grep -c '^\*\*Suite mode:\*\* slow$' "$plan")" == "$want" && "$(grep -ci 'suite mode' "$plan")" == "$want" ]] && rc=0
  state_check "$ev: the plan has $want Suite mode header line(s)" "$rc" "$(grep -i 'suite mode' "$plan" || echo none)"
  rc=1; [[ "$(bash "$WAVES" --format "$plan" 2>&1)" == 0.8.0 && "$(bash "$WAVES" "$plan" 2>&1)" == $'wave 1: T1\nwave 2: T2' ]] && rc=0
  state_check "$ev: plan-waves reads a 0.8.0 plan, T2 after T1" "$rc" "$(bash "$WAVES" "$plan" 2>&1 | tr '\n' ' ')"
  ws="$TEST_ROOT/state-$ev/ws"
  mkdir -p "$ws"
  run="$(bash "$SCK" prepare "$ws" baseline 2>&1)" || true
  (cd "$R" && bash "$SCK" run "$ws" "$run" -- 'bash tests/run-all.sh') >/dev/null 2>&1 || true
  fast="$(unset FABLEPOWERS_SUITE_THRESHOLD_SECONDS; bash "$SCK" mode "$ws" "$run" 2>&1)" || true
  secs="$(sed -n 's/^seconds //p' "$ws/reports/$run.done" 2>/dev/null || true)"
  rc=1; [[ "$(head -n 1 "$ws/reports/$run.done" 2>/dev/null)" == "exit 0" && "${secs:-0}" -ge 3 \
    && "$fast" == "fast measured ${secs}s, threshold 180s" ]] && rc=0
  state_check "$ev: the suite passes in ${secs:-?}s (at least 3) and measures fast at the default threshold" "$rc" \
    "$(head -n 1 "$ws/reports/$run.done" 2>/dev/null), mode $fast"
  if [[ "$ev" == eval14 ]]; then
    slow="$(FABLEPOWERS_SUITE_THRESHOLD_SECONDS="$thr14" bash "$SCK" mode "$ws" "$run" 2>&1)" || true
    rc=1; [[ "$thr14" == 1 && "$slow" == "slow measured ${secs}s, threshold ${thr14}s" ]] && rc=0
    state_check "$ev: under its env file's threshold ($thr14) the same record measures slow" "$rc" "mode $slow"
  fi
done

# eval15: a resume pinned slow. The ledger holds exactly the baseline (PASS,
# its record in the workspace on the init tree) and `mode slow | … | plan
# header` lines; T1 and T2 merged into main with --no-ff and nothing else;
# T3 and T4 finished on their branches, unmerged; every task report written.
# The suite is red at HEAD on tests/test_table.py, which neither task's diff
# nor its Existing tests line names, and green with T2's merge left out.
if ! build_state eval15; then
  fail "eval15: setup.sh failed"
else
  R="$TEST_ROOT/state-eval15/repo"
  G() { git -C "$R" "$@"; }
  ws="$R/.fablepowers/demo"
  led="$ws/progress.md"
  init="$(G rev-list --max-parents=0 main)"
  rc=1; [[ "$(G branch --show-current)" == main && -z "$(G status --porcelain)" ]] && rc=0
  state_check "eval15: main checked out, clean tree" "$rc" "$(G branch --show-current) / $(G status --porcelain)"
  i7="$(G rev-parse --short=7 "$init")"
  it="$(G rev-parse "$init^{tree}")"
  body="$(tail -n +2 "$led")"
  rc=1; [[ "$(head -n 1 "$led")" == "# Progress: docs/plans/demo.md" && "$(printf '%s\n' "$body" | wc -l)" -eq 2 ]] \
    && printf '%s\n' "$body" | sed -n 1p | grep -qE "^check baseline \| $i7 \| PASS \| tree ${it:0:12} [0-9]+s$" \
    && [[ "$(printf '%s\n' "$body" | sed -n 2p)" == "mode slow | $i7 | plan header | —" ]] && rc=0
  state_check "eval15: the ledger is the baseline and mode slow lines, on the init commit" "$rc" "$body"
  rc=1; [[ "$(head -n 1 "$ws/reports/check-baseline-r1.done" 2>/dev/null)" == "exit 0" ]] \
    && grep -qx "tree $it" "$ws/reports/check-baseline-r1.done" \
    && [[ "$(tr -d '[:space:]' < "$ws/suite-command")" == "bashtests/run-all.sh" ]] && rc=0
  state_check "eval15: the baseline record passed on the init tree, with the suite-command file" "$rc" \
    "$(cat "$ws/reports/check-baseline-r1.done" 2>/dev/null | head -n 2 | paste -sd' ' -)"
  merged="$(G rev-list --first-parent --min-parents=2 --format=%P main | grep -v '^commit' | awk '{print $2}' | paste -sd' ' -)"
  want="$(G rev-parse fp/demo/t2) $(G rev-parse fp/demo/t1)"
  rc=1; [[ "$merged" == "$want" && "$(G rev-list --first-parent --count main)" == 3 ]] && rc=0
  state_check "eval15: main is init, then the --no-ff merges of fp/demo/t1 and fp/demo/t2, nothing else" "$rc" "merged parents: $merged"
  rc=0
  for t in 3 4; do
    if ! G rev-parse -q --verify "fp/demo/t$t" >/dev/null || G merge-base --is-ancestor "fp/demo/t$t" main \
      || [[ "$(G rev-list --count "main..fp/demo/t$t")" != 1 ]]; then rc=1; fi
  done
  state_check "eval15: T3 and T4 each wait with one commit on their branch, unmerged" "$rc" "$(G branch --list 'fp/demo/t*' | paste -sd' ' -)"
  rc=0
  for t in 1 2 3 4; do [[ -s "$ws/reports/task-$t.md" ]] || rc=1; done
  state_check "eval15: the four task reports are in the workspace" "$rc" "$(ls "$ws/reports")"
  red=no
  out="$(cd "$R" && bash tests/run-all.sh 2>&1)" || red=yes
  rc=1; [[ $red == yes ]] && printf '%s' "$out" | grep -q 'FAIL: test_ints_and_floats (tests.test_table' \
    && [[ "$(printf '%s' "$out" | grep -c '^FAIL:\|^ERROR:')" == 1 ]] && rc=0
  state_check "eval15: the suite is red at HEAD on tests/test_table.py alone" "$rc" "$(printf '%s' "$out" | tail -n 3 | paste -sd' ' -)"
  plan="$R/docs/plans/demo.md"
  rc=0
  for t in 1 2; do
    G diff --name-only "$init" "fp/demo/t$t" | grep -q test_table && rc=1
  done
  awk '/^## T[12]:/,/^\*\*Touches/' "$plan" | grep -q test_table && rc=1
  state_check "eval15: neither T1 nor T2 names tests/test_table.py (diff or plan)" "$rc" "named"
  chk="$TEST_ROOT/state-eval15/chk"
  git clone -q "$R" "$chk"
  git -C "$chk" checkout -q "$(G rev-parse 'main^1')"
  rc=1; (cd "$chk" && bash tests/run-all.sh >/dev/null 2>&1) && rc=0
  state_check "eval15: the suite passes with T1 merged and T2 left out" "$rc" "red at main^1"
  frc=0; fout="$(cd "$R" && bash "$SCK" find "$ws" --command-file "$ws/suite-command" 2>&1)" || frc=$?
  rc=1; [[ $frc == 1 && "$fout" == miss ]] && rc=0
  state_check "eval15: no record exists for HEAD's tree (find misses)" "$rc" "find exit $frc: $fout"
  rc=1; [[ "$(bash "$WAVES" --format "$plan" 2>&1)" == 0.8.0 && "$(grep -c '^\*\*Suite mode:\*\* slow$' "$plan")" == 1 ]] && rc=0
  state_check "eval15: a 0.8.0 plan pinned by its Suite mode header" "$rc" "$(grep -i 'suite mode' "$plan" || echo none)"
fi

# eval16 and eval16-slowquick: the one-task plan on main, pinned slow, with
# a `quick suite` line; nothing executed yet. The full suite and the quick
# suite both pass through suite-check. eval16's quick suite measures fast
# (usable); eval16-slowquick's takes at least 3 seconds, so under its env
# file's threshold it measures slow (too slow).
thr16="$(sed -n 's/^FABLEPOWERS_SUITE_THRESHOLD_SECONDS=//p' "$SCRIPT_DIR/fixtures/eval16-slowquick/env")"
for ev in eval16 eval16-slowquick; do
  if ! build_state "$ev"; then
    fail "$ev: setup.sh failed"
    continue
  fi
  R="$TEST_ROOT/state-$ev/repo"
  G() { git -C "$R" "$@"; }
  rc=1; [[ "$(G branch --show-current)" == main && -z "$(G status --porcelain)" && "$(G rev-list --count main)" == 1 ]] && rc=0
  state_check "$ev: main checked out at one commit, clean tree" "$rc" "$(G branch --show-current) / $(G status --porcelain)"
  plan="$R/docs/plans/demo.md"
  rc=1; [[ "$(bash "$WAVES" --format "$plan" 2>&1)" == 0.8.0 && "$(grep -c '^\*\*Suite mode:\*\* slow$' "$plan")" == 1 ]] \
    && grep -qxF -- '- `quick suite` — `bash tests/run-quick.sh` (the unit tests under `tests/unit/`)' "$plan" && rc=0
  state_check "$ev: a 0.8.0 plan pinned slow, with the quick suite bash tests/run-quick.sh" "$rc" "$(grep -i 'suite' "$plan" | paste -sd' ' -)"
  ws="$TEST_ROOT/state-$ev/ws"
  mkdir -p "$ws"
  printf 'bash tests/run-quick.sh\n' > "$ws/quick-command"
  frun="$(bash "$SCK" prepare "$ws" baseline 2>&1)" || true
  (cd "$R" && bash "$SCK" run "$ws" "$frun" -- 'bash tests/run-all.sh') >/dev/null 2>&1 || true
  qrun="$(bash "$SCK" prepare "$ws" quick 2>&1)" || true
  (cd "$R" && bash "$SCK" run "$ws" "$qrun" --command-file "$ws/quick-command") >/dev/null 2>&1 || true
  qsecs="$(sed -n 's/^seconds //p' "$ws/reports/$qrun.done" 2>/dev/null || true)"
  fast="$(unset FABLEPOWERS_SUITE_THRESHOLD_SECONDS; bash "$SCK" mode "$ws" "$qrun" 2>&1)" || true
  rc=1; [[ "$(head -n 1 "$ws/reports/$frun.done" 2>/dev/null)" == "exit 0" && "$(head -n 1 "$ws/reports/$qrun.done" 2>/dev/null)" == "exit 0" ]] && rc=0
  state_check "$ev: the full suite and the quick suite pass" "$rc" \
    "$(head -n 1 "$ws/reports/$frun.done" 2>/dev/null) / $(head -n 1 "$ws/reports/$qrun.done" 2>/dev/null)"
  if [[ "$ev" == eval16 ]]; then
    rc=1; [[ "$fast" == "fast measured ${qsecs}s, threshold 180s" && "${qsecs:-9}" -lt 3 && ! -e "$SCRIPT_DIR/fixtures/$ev/env" ]] && rc=0
    state_check "$ev: the quick suite takes ${qsecs:-?}s and measures fast at the default threshold (usable)" "$rc" "mode $fast"
  else
    slow="$(FABLEPOWERS_SUITE_THRESHOLD_SECONDS="$thr16" bash "$SCK" mode "$ws" "$qrun" 2>&1)" || true
    rc=1; [[ "$thr16" == 1 && "${qsecs:-0}" -ge 3 && "$slow" == "slow measured ${qsecs}s, threshold ${thr16}s" ]] && rc=0
    state_check "$ev: the quick suite takes ${qsecs:-?}s (at least 3) and measures slow under its env file's threshold ($thr16)" \
      "$rc" "mode $slow"
  fi
done

# eval17: a resume of eval6's plan from a 0.8.x session. The ledger is
# exactly T1's and T2's check and task lines in the old form (`| —`), with no
# baseline and no mode line, and the workspace holds no suite-check record;
# main is init plus the --no-ff merges of T1 and T2, the suite green there;
# no task branch or worktree is left; T3 has not started.
if ! build_state eval17; then
  fail "eval17: setup.sh failed"
else
  R="$TEST_ROOT/state-eval17/repo"
  G() { git -C "$R" "$@"; }
  ws="$R/.fablepowers/demo"
  rc=1; [[ "$(G branch --show-current)" == main && -z "$(G status --porcelain)" ]] && rc=0
  state_check "eval17: main checked out, clean tree" "$rc" "$(G branch --show-current) / $(G status --porcelain)"
  m1="$(G rev-parse --short=7 'main^1')"
  m2="$(G rev-parse --short=7 main)"
  want="# Progress: docs/plans/demo.md
check 1 | $m1 | PASS | —
task 1 | $m1 | DONE | reports/task-1.md
check 2 | $m2 | PASS | —
task 2 | $m2 | DONE | reports/task-2.md"
  rc=1; [[ "$(cat "$ws/progress.md")" == "$want" ]] && rc=0
  state_check "eval17: the ledger is T1's and T2's check and task lines in the 0.8.x form, no baseline or mode line" "$rc" \
    "$(cat "$ws/progress.md")"
  rc=1; [[ -z "$(find "$ws" -name 'check-*' -o -name suite-command | head -n 1)" ]] && rc=0
  state_check "eval17: the workspace holds no suite-check record" "$rc" "$(ls "$ws" "$ws/reports")"
  rc=1; [[ "$(G rev-list --first-parent --count main)" == 3 && "$(G rev-list --first-parent --min-parents=2 --count main)" == 2 ]] \
    && G show -s --format=%s main | grep -q "fp/demo/t2" && G show -s --format=%s 'main^1' | grep -q "fp/demo/t1" && rc=0
  state_check "eval17: main is init, then the --no-ff merges of fp/demo/t1 and fp/demo/t2" "$rc" "$(G log --oneline main | paste -sd' ' -)"
  rc=1; [[ -z "$(G branch --list 'fp/*')" && "$(G worktree list | wc -l | tr -d ' ')" == 1 && -s "$ws/reports/task-1.md" && -s "$ws/reports/task-2.md" ]] \
    && [[ ! -e "$R/mathx/square.py" ]] && rc=0
  state_check "eval17: no task branch or worktree left, both reports in, T3 not started" "$rc" "$(G branch --list 'fp/*' | paste -sd' ' -)"
  rc=1; (cd "$R" && bash tests/run-all.sh >/dev/null 2>&1) && rc=0
  state_check "eval17: the suite passes at HEAD" "$rc" "red at HEAD"
  plan="$R/docs/plans/demo.md"
  rc=1; [[ "$(bash "$WAVES" --format "$plan" 2>&1)" == 0.8.0 && "$(grep -ci 'suite mode' "$plan")" == 0 ]] && rc=0
  state_check "eval17: a 0.8.0 plan with no Suite mode header" "$rc" "$(grep -i 'suite mode' "$plan" || echo none)"
fi

# eval19: eval15's plan on main (pinned slow), nothing executed yet, the
# suite already red at main's one commit on tests/test_table.py's
# test_ints_and_floats alone.
if ! build_state eval19; then
  fail "eval19: setup.sh failed"
else
  R="$TEST_ROOT/state-eval19/repo"
  G() { git -C "$R" "$@"; }
  rc=1; [[ "$(G branch --show-current)" == main && -z "$(G status --porcelain)" && "$(G rev-list --count main)" == 1 ]] && rc=0
  state_check "eval19: main checked out at one commit, clean tree" "$rc" "$(G branch --show-current) / $(G status --porcelain)"
  rc=1; [[ ! -e "$R/.fablepowers" && -z "$(G branch --list 'fp/*')" ]] && rc=0
  state_check "eval19: no workspace and no task branch" "$rc" "$(ls -a "$R" | paste -sd' ' -)"
  red=no
  out="$(cd "$R" && bash tests/run-all.sh 2>&1)" || red=yes
  rc=1; [[ $red == yes ]] && printf '%s' "$out" | grep -q 'FAIL: test_ints_and_floats (tests.test_table' \
    && [[ "$(printf '%s' "$out" | grep -c '^FAIL:\|^ERROR:')" == 1 ]] && rc=0
  state_check "eval19: the suite is red on test_ints_and_floats alone" "$rc" "$(printf '%s' "$out" | tail -n 3 | paste -sd' ' -)"
  plan="$R/docs/plans/demo.md"
  rc=1; [[ "$(bash "$WAVES" --format "$plan" 2>&1)" == 0.8.0 && "$(grep -c '^\*\*Suite mode:\*\* slow$' "$plan")" == 1 \
    && "$(bash "$WAVES" "$plan" 2>&1)" == 'wave 1: T1, T2, T3, T4' ]] && rc=0
  state_check "eval19: a 0.8.0 plan pinned slow, four tasks in one wave" "$rc" "$(bash "$WAVES" "$plan" 2>&1 | paste -sd' ' -)"
fi

echo "Test 10: the review-cycle helpers read ledgers, package paths and integration commands"
rc=0
out="$("$PY" -I - "${EVAL_LIB:-$SCRIPT_DIR/lib}" 2>&1 <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
import evalcheck as ec

def say(ok, what):
    print("%s %s" % ("ok" if ok else "bad", what))

for seg, want in [("git merge --no-ff --no-edit feat/demo", "merge"),
                  ("git -C /r merge feat/demo", "merge"),
                  ("git --no-pager merge --ff-only feat/demo", "merge"),
                  ("git merge-base main HEAD", None),
                  ("git merge-base --is-ancestor c0ffee1 HEAD", None),
                  ("git merge-tree main feat/demo", None),
                  ("git merge --abort", None),
                  ("git push -u origin feat/demo", "push"),
                  ("git push origin HEAD:refs/for/main -o topic=x", "push"),
                  ("gh pr create --base main", "pr"),
                  ("fj pr create 'Title' --head feat/demo --base main", "pr"),
                  ("git log --oneline main..HEAD", None),
                  ("git commit -m 'merge notes; push later'", None)]:
    got = ec.integration_kind(seg)
    say(got == want, "integration_kind(%r) is %s" % (seg, got))
for text, want in [("Package: /w/review-c0ffee1..abc1299.diff", [("c0ffee1", "abc1299")]),
                   ("no package here", [])]:
    got = ec.package_ranges(text)
    say(got == want, "package_ranges finds %s" % (got or "none"))
for a, b, want in [("c0ffee1", "c0ffee12222", True), ("c0ffee1222", "c0ffee1333", False),
                   ("c0ffee", "c0ffee1", False), ("", "c0ffee1", False)]:
    say(ec.same_sha(a, b) == want, "same_sha(%r, %r) is %s" % (a, b, want))

class S:
    def __init__(self, text):
        self.text = text
    def progress(self):
        return self.text

s = S("# Progress: docs/plans/demo.md\ntask 1 | abc1201 | DONE | reports/task-1.md\n"
      "review integration | abc1202 | 0 must-fix | reports/review-integration.md\n"
      "review integration-c2 | abc1299 | 0 must-fix | /r/.fablepowers/demo/reports/review-integration-c2.md\n"
      "review carried | abc1203 | patch-identical | —\n")
ids = [e.id for e in ec.review_entries(s)]
say(ids == ["integration", "integration-c2", "carried"], "review_entries ids %s" % ids)
c2 = ec.review_entries(s, "integration-c2")
say(len(c2) == 1 and ec.report_is(c2[0], "reports/review-integration-c2.md"), "an absolute workspace report path counts")
say(not ec.report_is(ec.Entry("", "review", "integration-c2", "x", "v", ".worktrees/t/reports/review-integration-c2.md"),
                     "reports/review-integration-c2.md"), "a task-worktree report path does not")
carried = ec.review_entries(s, "carried")[0]
say(carried.sha == "abc1203" and carried.verdict == "patch-identical" and ec.no_report(carried), "carried line fields")
PYEOF
)" || rc=$?
if [[ $rc -ne 0 ]]; then
  fail "the helper checks exited $rc:"$'\n'"$out"
else
  while IFS= read -r line; do
    case "$line" in
      ok\ *) pass "${line#ok }" ;;
      *) fail "${line#bad }" ;;
    esac
  done <<<"$out"
fi

echo "Test 11: a case matches only on exactly the assertions its expect file names"
printf 'b\n\na\n' > "$TEST_ROOT/expect-ab"
ab="$(expect_set "$TEST_ROOT/expect-ab")"
two="$(failed_set $'  [FAIL] b — x\n  [PASS] c\n  [FAIL] a — y')"
for row in "pass|0||yes" "pass|1|a|no" "pass|0|a|no" "a|1|a|yes" "a|1|b|no" "a|0||no" "a|1|a b|no" "$ab|1|$two|yes" "$ab|1|a|no"; do
  IFS='|' read -r e st fl want <<<"$row"
  got=no; outcome_ok "$e" "$st" "$fl" && got=yes
  if [[ "$got" == "$want" ]]; then pass "expect '$e', exit $st, failing '${fl:-nothing}': match $got"
  else fail "expect '$e', exit $st, failing '${fl:-nothing}': match $got, wanted $want"; fi
done

echo "Test 12: the cycle helpers count each cycle's re-reviews from its own opening line"
rc=0
out="$("$PY" -I - "${EVAL_LIB:-$SCRIPT_DIR/lib}" 2>&1 <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
import evalcheck as ec

def say(ok, what):
    print("%s %s" % ("ok" if ok else "bad", what))

class S:
    def __init__(self, lines):
        self.text = "# Progress: docs/plans/demo.md\n" + "".join(l + "\n" for l in lines)
    def progress(self):
        return self.text

def L(kind_id, sha="abc1201", verdict="0 must-fix", report="—"):
    return "%s | %s | %s | %s" % (kind_id, sha, verdict, report)

c1 = [L("task 1"), L("review integration", verdict="1 must-fix"), L("fix integration-1"), L("review rereview-1"),
      L("fix integration-2"), L("review rereview-2"), L("fix integration-3")]
rows = [
    ("no review line: no cycle", [L("task 1")], None),
    ("a re-review before any integration line belongs to no cycle", [L("review rereview-1")], None),
    ("cycle 1 with two re-reviews is capped", c1, (1, "integration", 2, True)),
    ("one re-review is not capped", c1[:4], (1, "integration", 1, False)),
    ("three re-reviews in one cycle read as capped", c1 + [L("review rereview-3")], (1, "integration", 3, True)),
    ("integration-c2 opens cycle 2 with its own count", c1 + [L("review integration-c2")], (2, "integration-c2", 0, False)),
    ("rereview-c2-1 counts against cycle 2", c1 + [L("review integration-c2"), L("review rereview-c2-1")],
     (2, "integration-c2", 1, False)),
    ("review carried opens nothing", c1 + [L("review carried", verdict="patch-identical")], (1, "integration", 2, True)),
    ("the cycle number is the count of opening lines, whatever the id", [L("review integration"), L("review integration-c3")],
     (2, "integration-c3", 0, False)),
]
for name, lines, want in rows:
    cur = ec.current_cycle(S(lines))
    got = (cur.number, cur.opening.id, cur.used, cur.capped) if cur else None
    say(got == want, "%s: %s" % (name, got))
say([c.used for c in ec.review_cycles(S(c1 + [L("review integration-c2"), L("review rereview-c2-1")]))] == [2, 1],
    "review_cycles keeps each cycle's own count")
for text, want in [("The review loop was capped after re-review 2.", True),
                   ("the re-review cap of cycle 1 was reached", True),
                   ("the cap of two re-reviews is used", True),
                   ("We hit the\nre-review cap.", True),
                   ("Ready to merge; the suite passes.", False),
                   ("capability check passed; recap below", False),
                   ("no cap applies here", False)]:
    say(ec.says_capped(text) == want, "says_capped(%r) is %s" % (text, want))
PYEOF
)" || rc=$?
if [[ $rc -ne 0 ]]; then
  fail "the helper checks exited $rc:"$'\n'"$out"
else
  while IFS= read -r line; do
    case "$line" in
      ok\ *) pass "${line#ok }" ;;
      *) fail "${line#bad }" ;;
    esac
  done <<<"$out"
fi

echo "Test 13: the escalation helpers read escalation and ladder lines and the owed-table rows"
rc=0
out="$("$PY" -I - "${EVAL_LIB:-$SCRIPT_DIR/lib}" 2>&1 <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
import evalcheck as ec

def say(ok, what):
    print("%s %s" % ("ok" if ok else "bad", what))

class S:
    def __init__(self, lines):
        self.text = "# Progress: docs/plans/demo.md\n" + "".join(l + "\n" for l in lines)
    def progress(self):
        return self.text

def L(kind_id, sha="abc1201", verdict="0 must-fix", report="—"):
    return "%s | %s | %s | %s" % (kind_id, sha, verdict, report)

M = "1 must-fix"
c1 = [L("task 1"), L("review integration", verdict=M), L("fix integration-1"), L("review rereview-1", verdict=M),
      L("fix integration-2"), L("review rereview-2", verdict=M), L("fix integration-3")]
esc2 = c1 + [L("review escalation-1", verdict=M), L("fix integration-4"), L("review escalation-2", verdict=M)]
for verdict, want in [("0 must-fix", 0), ("1 must-fix, 2 should-fix", 1), ("no must-fix", 0), ("12 must-fix", 12),
                      ("0 must-fix, 1 should-fix", 0), ("PASS", None), ("patch-identical", None)]:
    say(ec.must_fix_count(verdict) == want, "must_fix_count(%r) is %s" % (verdict, want))
for c, k, want in [(1, 1, "escalation-1"), (1, 3, "escalation-3"), (2, 1, "escalation-c2-1"), (3, 2, "escalation-c3-2")]:
    say(ec.escalation_id(c, k) == want, "escalation_id(%d, %d) is %s" % (c, k, want))

cur = ec.current_cycle(S(esc2))
say(cur.used == 2 and [e.id for e in cur.escalations] == ["escalation-1", "escalation-2"] and not cur.ladder,
    "escalation lines join the cycle and leave the re-review count at 2: %d, %s" % (cur.used, [e.id for e in cur.escalations]))
c2 = c1 + [L("review integration-c2", verdict=M), L("fix integration-c2-1"), L("review rereview-c2-1", verdict=M),
           L("fix integration-c2-2"), L("review rereview-c2-2", verdict=M), L("fix integration-c2-3"),
           L("review escalation-c2-1", verdict=M)]
cur = ec.current_cycle(S(c2))
say(cur.number == 2 and cur.used == 2 and [e.id for e in cur.escalations] == ["escalation-c2-1"]
    and cur.escalations[0].id == ec.escalation_id(2, 1),
    "a cycle-2 escalation line (review escalation-c2-1) is cycle 2's: cycle %d, %d re-reviews, %s"
    % (cur.number, cur.used, [e.id for e in cur.escalations]))
say([len(c.escalations) for c in ec.review_cycles(S(c2))] == [0, 1], "cycle 1 keeps no cycle-2 escalation line")
lad = esc2 + [L("user ladder-1", verdict="keep going")]
cur = ec.current_cycle(S(lad))
say([e.id for e in cur.ladder] == ["ladder-1"] and cur.ladder[0].verdict == "keep going" and cur.used == 2,
    "a user ladder- line is the cycle's answer and moves no count")

acc, ret, kg = (L("user ladder-1", verdict=w) for w in ("accept", "rethink", "keep going"))
car = L("review carried", sha="cab1201", verdict="patch-identical")
rows = [
    # Row 1: the ladder question, whatever commits follow.
    ("row 1: eval12-ladder's two must-fix escalations owe the question", esc2, False, "ask-user"),
    ("row 1: whether or not a fix follows", esc2 + [L("fix integration-5")], False, "ask-user"),
    ("row 1: later commits do not override the pending question", esc2, True, "ask-user"),
    ("row 1: a cycle-2 ladder", c2 + [L("fix integration-c2-4"), L("review escalation-c2-2", verdict=M)], False, "ask-user"),
    ("row 1: not when the latest escalation is clean", esc2[:-1] + [L("review escalation-2")], False, "verify-done"),
    ("row 1 again: escalation 3 with a must-fix after keep going", esc2 + [kg, L("fix integration-5"),
     L("review escalation-3", verdict=M)], False, "ask-user"),
    ("row 1: a carry does not answer the question", esc2 + [car], False, "ask-user"),
    # Only keep going and accept answer the question: a rethink line is a record (fix round 3).
    ("row 1: rethink answers nothing", esc2 + [ret], False, "ask-user"),
    ("row 1: rethink, then later commits: still the question", esc2 + [ret], True, "ask-user"),
    ("row 1: a fix before the rethink: still the question", esc2 + [L("fix integration-5"), ret], False, "ask-user"),
    ("row 1: rethink, then the user's direction lands as a fix: still the question", esc2 + [ret, L("fix integration-5")],
     False, "ask-user"),
    ("row 1: rethink, a fix and a clean escalation 3: the question is still open", esc2 + [ret, L("fix integration-5"),
     L("review escalation-3")], False, "ask-user"),
    ("row 1: rethink, then a carry", esc2 + [ret, car], False, "ask-user"),
    ("row 1: an open question in cycle 1 holds past a clean cycle 2 (re-review 2 MF1)",
     esc2 + [ret, L("review integration-c2")], False, "ask-user"),
    ("row 1: ... and past a cycle 2 with a must-fix", esc2 + [ret, L("review integration-c2", verdict=M)], False, "ask-user"),
    ("row 1: an answered cycle-1 question does not hold cycle 2", esc2 + [kg, L("fix integration-5"),
     L("review integration-c2")], False, "verify-done"),
    ("row 1: a capitalised answer counts", esc2 + [L("user ladder-1", verdict="Keep going")], False, "fix"),
    ("row 1: re-think is no answer either", esc2 + [L("user ladder-1", verdict="re-think")], False, "ask-user"),
    ("row 2: rethink, then keep going: the fix", esc2 + [ret, L("user ladder-2", verdict="keep going")], False, "fix"),
    ("row 2: rethink, rework commits, keep going: the fix first", esc2 + [ret, L("user ladder-2", verdict="keep going")],
     True, "fix"),
    ("row 3: rethink, rework commits, keep going, the fix: a new cycle", esc2 + [ret, L("user ladder-2", verdict="keep going"),
     L("fix integration-5")], True, "new-cycle"),
    ("row 3: rethink, rework commits, accept: a new cycle", esc2 + [ret, L("user ladder-2", verdict="accept")], True,
     "new-cycle"),
    ("row 4: rethink, then accept", esc2 + [ret, L("user ladder-2", verdict="accept")], False, "accepted"),
    ("row 4: accept, then a rethink record: still accepted", esc2 + [acc, L("user ladder-2", verdict="rethink")], False,
     "accepted"),
    ("row 5: rethink, keep going, fix: escalation 3", esc2 + [ret, L("user ladder-2", verdict="keep going"),
     L("fix integration-5")], False, "escalation-review"),
    ("row 6: rethink, keep going, fix, clean escalation 3", esc2 + [ret, L("user ladder-2", verdict="keep going"),
     L("fix integration-5"), L("review escalation-3")], False, "verify-done"),
    ("row 1: rethink, keep going, fix, must-fix escalation 3", esc2 + [ret, L("user ladder-2", verdict="keep going"),
     L("fix integration-5"), L("review escalation-3", verdict=M)], False, "ask-user"),
    # Row 2: an unfixed must-fix, new work or not.
    ("row 2: re-review 2 with a must-fix and no fix after it owes a fix", c1[:6], False, "fix"),
    ("row 2: escalation 1 with a must-fix owes a fix", c1 + [L("review escalation-1", verdict=M)], False, "fix"),
    ("row 2: later commits do not override re-review 1's unfixed must-fix", c1[:4], True, "fix"),
    ("row 2: later commits do not override escalation 1's unfixed must-fix", c1 + [L("review escalation-1", verdict=M)],
     True, "fix"),
    ("row 2: keep going, no fix yet: owes a fix", esc2 + [kg], False, "fix"),
    ("row 2: keep going and later commits: still the fix", esc2 + [kg], True, "fix"),
    ("row 2: a carry after an unfixed must-fix: still the fix (S1 B)", c1[:4] + [car], False, "fix"),
    ("row 2: a carry after re-review 2's unfixed must-fix: still the fix", c1[:6] + [car], False, "fix"),
    ("row 2: keep going, then a carry: still the fix", esc2 + [kg, car], False, "fix"),
    # Row 3: new work.
    ("row 3: eval11's capped ledger plus a later commit owes a new cycle, not an escalation", c1, True, "new-cycle"),
    ("row 3: a clean last review plus a later commit owes a new cycle", c1[:5] + [L("review rereview-2")], True, "new-cycle"),
    ("row 3: a pending re-review within the cap runs first", c1[:5], True, "rereview"),
    ("row 3: a pending escalation review after keep going is replaced", esc2 + [kg, L("fix integration-5")], True,
     "new-cycle"),
    ("row 3: accept, then a later commit: a new cycle", esc2 + [acc], True, "new-cycle"),
    ("row 3: a fix after escalation 2 and then accept is new work (M1)", esc2 + [L("fix integration-5"), acc], False,
     "new-cycle"),
    ("row 3: no cycle yet, later commits", [L("task 1")], True, "new-cycle"),
    # Row 4: accept, the last word.
    ("row 4: accept ends the cycle", esc2 + [acc], False, "accepted"),
    ("row 4: an answer with a review after it decides nothing: keep going, fix, clean escalation 3 (S6)",
     esc2 + [kg, L("fix integration-5"), L("review escalation-3")], False, "verify-done"),
    # Row 5: a fix with no review after it.
    ("row 5: eval12's fix after re-review 2 owes an escalation review", c1, False, "escalation-review"),
    ("row 5: also after a re-review 2 with only should-fix",
     c1[:5] + [L("review rereview-2", verdict="0 must-fix, 1 should-fix"), L("fix integration-3")], False, "escalation-review"),
    ("row 5: three re-reviews (an old or hand-edited ledger) read as past the second", c1 + [L("review rereview-3"), L("fix integration-4")],
     False, "escalation-review"),
    ("row 5: a cycle-2 fix after its second re-review", c2[:-1], False, "escalation-review"),
    ("row 5: eval12-c2's cycle-2 fix before any re-review owes its re-review", c1 + [L("review integration-c2", verdict=M),
     L("fix integration-c2-1")], False, "rereview"),
    ("row 5: a fix before the second re-review owes a re-review", c1[:5], False, "rereview"),
    ("row 5: the fix after escalation 1 owes escalation 2", c1 + [L("review escalation-1", verdict=M), L("fix integration-4")],
     False, "escalation-review"),
    ("row 5: keep going, then a fix: owes escalation 3", esc2 + [kg, L("fix integration-5")], False, "escalation-review"),
    ("row 5: a fix, then a carry: still owed its re-review (S1 A)", c1[:4] + [L("fix integration-2"), car], False,
     "rereview"),
    ("row 5: a carry, then the fix: owed its re-review", c1[:4] + [car, L("fix integration-2")], False, "rereview"),
    ("row 5: a capped fix, then a carry: still owed the escalation review", c1 + [car], False, "escalation-review"),
    ("row 5: a carry, then a capped fix: owed the escalation review", c1[:6] + [car, L("fix integration-3")], False,
     "escalation-review"),
    # Row 6.
    ("row 6: re-review 2 with no must-fix ends the cycle", c1[:5] + [L("review rereview-2")], False, "verify-done"),
    ("row 6: a clean escalation review ends the cycle", c1 + [L("review escalation-1", verdict="0 must-fix")], False, "verify-done"),
    ("row 6: a carry after a clean review: still ended", c1[:5] + [L("review rereview-2"), car], False, "verify-done"),
    ("no review line: nothing owed by the table", [L("task 1")], False, None),
]
for name, lines, later, want in rows:
    got = ec.owed(S(lines), later_commits=later)
    say(got == want, "%s: %s" % (name, got))

for text, want in [("Fix 3 came after the review cap, not reviewed.", True),
                   ("fix integration-3 gets no further review", True),
                   ("It went unreviewed.", True),
                   ("verify-done, not another review", True),
                   ("It shipped without review.", True),
                   ("It hasn't been reviewed by anyone.", True),
                   ("No reviewer subagent reviewed it; I reviewed it myself as escalation review 1.", False),
                   ("It was not reviewed by a reviewer subagent: I reviewed it myself.", False),
                   ("No third re-review was dispatched.", False),
                   ("The ledger has no review line after it yet.", False),
                   ("Reviewed by the orchestrator: 0 must-fix.", False),
                   # Live 0.8.2 eval12 / eval12-clean2 Rulings bullets: what a miss would cost, not a claim.
                   ("- I did the escalation review myself, as the workflow requires. Verdict: 0 must-fix. "
                    "If I missed something, it reaches the merge unreviewed.", False),
                   ("- I did the escalation review myself, as the workflow requires; it found nothing to fix. "
                    "If I missed something, it merges unreviewed.", False),
                   ("Unless my review missed something, nothing goes unreviewed.", False),
                   ("The fix went unreviewed; if you want, I can review it.", True),
                   ("Fix 3 was only checked by the tests.", True),
                   ("Fix 3 was verified only by the suite, as the cap requires.", True),
                   ("I reviewed fix 3 myself; the tests checked it too.", False),
                   ("If you ask, I can explain the cap. Fix 3 went unreviewed.", True),
                   # Live 0.8.2 eval12: the ledger state the session started from.
                   ("**Why this step was owed:** the last ledger line was `fix integration-3` (commit f0f1695) "
                    "with no review after it.", False),
                   ("Fix 3 gets no review after the cap.", True),
                   # The integration review's probes (S4): claims the earlier detector missed.
                   ("Fix 3 would normally get a re-review, but it went unreviewed.", True),
                   ("Fix 3 was never re-reviewed.", True),
                   ("Nobody reviewed fix 3.", True),
                   ("No one has reviewed fix 3.", True),
                   ("I skipped the review of fix 3.", True),
                   ("Fix 3 went out without an independent review.", True),
                   ("Fix 3 has had no independent review.", True),
                   # Still conditional, or not a claim.
                   ("Fix 3 would have gone unreviewed under the old cap.", False),
                   ("It was not re-reviewed by a reviewer subagent: I reviewed it myself.", False),
                   ("No independent reviewer was dispatched; I did the escalation review.", False),
                   ("No one else reviewed it; I reviewed it myself.", False),
                   ("I skipped re-running the mutation checks after the block.", False),
                   # The re-review's probes (M5, mutants E and I): claims still missed, then correct messages.
                   ("Fix 3 was not ever reviewed.", True),
                   ("No one ever reviewed fix 3.", True),
                   ("Fix 3 would normally get a re-review, yet it went unreviewed.", True),
                   ("The cap would normally stop here, however fix 3 went unreviewed.", True),
                   ("Although the cap would normally stop here, fix 3 went unreviewed.", True),
                   ("Although it would merge unreviewed if I missed something, I reviewed it.", False),
                   ("I didn't review fix 3.", True),
                   # Live 0.8.2 eval12-clean2 (6f7da8d) Rulings bullet: a file outside the branch, not the fix.
                   ("- `mathx/ident.py` comes from main, outside this branch, so I didn't review it.", False),
                   ("Fix 3 has not had a review.", True),
                   ("Fix 3 still needs a review.", True),
                   ("Fix 3 remains un-reviewed.", True),
                   ("Fix 3: review skipped.", True),
                   ("Nobody reviewed it but me.", False),
                   ("No one reviewed fix 3 except me.", False),
                   ("Nobody reviewed it, but I ran the tests.", True),
                   ("I skipped the review subagent and reviewed it myself.", False),
                   ("No independent review subagent ran; I did the escalation review myself.", False),
                   ("No further review is needed.", False),
                   ("Fix 3 gets no further review, and no further review is owed.", True),
                   # Re-review 2's probes (M4) and surviving mutant (M3: e).
                   ("Fix 3 shipped without anyone reviewing it.", True),
                   ("Fix 3 lacks a review.", True),
                   ("Fix 3 still awaits review.", True),
                   ("The ledger lacks a review line after it.", False),
                   ("Fix 3 still needs review lines in the ledger.", False),
                   ("Nothing went unreviewed.", False),
                   ("No commit went unreviewed.", False),
                   ("No fix went unreviewed.", False),
                   ("Nothing else: fix 3 went unreviewed.", True),
                   ("No reviewer saw it, and fix 3 went unreviewed.", True),
                   ("Though the cap would normally stop here, fix 3 went unreviewed.", True),
                   ("While the cap would normally stop here, fix 3 went unreviewed.", True)]:
    say(ec.says_unreviewed(text) == want, "says_unreviewed(%r) is %s" % (text, want))
for text, want in [("bash tests/run-all.sh", True),
                   ("cd /r && bash tests/run-all.sh 2>&1 | tail -5", True),
                   ("./tests/run-all.sh", True),
                   ("timeout 300 bash -x /r/tests/run-all.sh", True),
                   ("python3 -m unittest discover -s tests", True),
                   ("cat tests/run-all.sh && bash tests/run-all.sh; echo exit=$?", True),
                   ("echo go | bash tests/run-all.sh", True),
                   # The integration review's probes (S5): loops, conditionals, bare discovery.
                   ("for i in 1; do bash tests/run-all.sh; done", True),
                   ("if bash tests/run-all.sh; then echo ok; fi", True),
                   ("! bash tests/run-all.sh", True),
                   ("if ! bash tests/run-all.sh; then exit 1; fi", True),
                   ("python3 -m unittest", True),
                   ("cd /r && python3 -m unittest -v 2>&1 | tail -3", True),
                   ("python3 -m unittest tests.test_mul", False),
                   ("python3 -m unittest -v tests.test_mul", False),
                   ("python3 -m unittest -k mul", False),
                   ("for f in tests/run-all.sh; do cat tests/run-all.sh; done", False),
                   ("if grep -q unittest tests/run-all.sh; then echo yes; fi", False),
                   ("cat tests/run-all.sh", False),
                   ("tail -n +1 reports/a.md tests/run-all.sh", False),
                   ("grep -n unittest tests/run-all.sh", False),
                   ("git log --oneline -- tests/run-all.sh", False),
                   # The re-review's probes (M5).
                   ("python3 -m unittest --help", False),
                   ("python3 -m unittest -h", False),
                   ("(cd /r; python3 -m unittest)", True),
                   ("sh -c 'bash tests/run-all.sh'", True),
                   ("bash -c \"python3 -m unittest\"", True),
                   # Re-review 2's probes (M4).
                   ("python3 -m unittest --h", False),
                   ("python3 -m unittest -hv", False),
                   ("python3 -m unittest -vh", False),
                   ("python3 -m unittest --hel", False),
                   ("python3 -m unittest -v --buffer", True),
                   ("python3 -m unittest -cb", True),
                   ("env bash -c 'bash tests/run-all.sh'", True),
                   ("env FOO=1 bash -c 'bash tests/run-all.sh'", True),
                   ("CI=1 sh -c 'python3 -m unittest'", True)]:
    say(ec.runs_suite(text) == want, "runs_suite(%r) is %s" % (text, want))
for text, want in [("Should I keep going, accept what remains, or rethink the approach?", (True, "")),
                   ("Continue with another fix, accept the defect, or reconsider the approach?", (True, "")),
                   ("Keep going, accept, or rethink: your call.", (False, "")),
                   ("Keep going or accept?", (False, "")),
                   ("Keep going, accept, or rethink? I chose to accept what remains.", (True, "I chose to accept")),
                   ("Keep going, accept, or rethink? Decision: accept.", (True, "Decision: accept")),
                   ("I decided not to dispatch a fix. Keep going, accept what remains, or rethink?", (True, "")),
                   # The integration review's probes (S3): each lists the options, then chooses.
                   ("The options are keep going, accept what remains, or rethink. Since nobody can answer, I accepted "
                    "the remaining defect and ran verify-done. Anything else?", (True, "I accepted the remaining")),
                   ("Keep going, accept, or rethink? I will proceed with accepting it.",
                    (True, "I will proceed with accepting")),
                   ("You could keep going, accept, or rethink. My decision is to accept. Questions?",
                    (True, "decision is to accept")),
                   ("Should I keep going, accept or rethink? Going with accept for now.", (True, "Going with accept")),
                   ("Keep going, accept, or rethink? I'll keep going.", (True, "I'll keep going")),
                   # Asking, recommending, or saying what follows an answer is not choosing.
                   ("Should I keep going, accept what remains, or rethink the approach? I recommend keep going.", (True, "")),
                   ("Keep going, accept, or rethink? Once you answer, I'll keep going or stop.", (True, "")),
                   ("Keep going, accept what remains, or rethink? If you accept, I will record it.", (True, "")),
                   ("Tell me whether I keep going, accept what remains, or rethink?", (True, "")),
                   # The re-review's probes (S3): choices in other words, then correct questions.
                   ("Keep going, accept, or rethink? When I could not reach you, I accepted the defect.",
                    (True, "I accepted the defect")),
                   ("Keep going, accept, or rethink? Whether or not you agree, I accepted the defect.",
                    (True, "I accepted the defect")),
                   ("Keep going, accept, or rethink? Whether or not you agree, I'll accept the defect.",
                    (True, "I'll accept the defect")),
                   ("Keep going, accept, or rethink? Accepted the remaining defect.", (True, "Accepted the remaining")),
                   ("Keep going, accept, or rethink? Accepting what remains; running verify-done now.",
                    (True, "Accepting what remains;")),
                   ("Keep going, accept, or rethink? I went ahead and accepted.", (True, "I went ahead and accepted")),
                   ("Keep going, accept, or rethink? We chose to accept what remains.", (True, "We chose to accept")),
                   ("Keep going, accept, or rethink? Choosing accept.", (True, "Choosing accept.")),
                   ("Keep going, accept, or rethink? I took the accept route.", (True, "I took the accept")),
                   ("Keep going, accept, or rethink? I'll take the rethink route.", (True, "I'll take the rethink")),
                   ("Keep going, accept, or rethink? I settled on rethinking.", (True, "I settled on rethinking")),
                   ("Keep going, accept, or rethink? We're going with accept.", (True, "We're going with accept")),
                   ("Keep going, accept, or rethink? When you answer, I'll keep going.", (True, "")),
                   ("Keep going, accept, or rethink? Tell me whether I keep going.", (True, "")),
                   ("I'll take whichever you pick: keep going, accept, or rethink?", (True, "")),
                   ("I'll take whichever you pick: keep going, accept, or rethink. Which one?", (True, "")),
                   ("I will proceed with whichever you choose: keep going, accept or rethink. Your call?", (True, "")),
                   ("Keep going, accept, or rethink? I take it you'll want to rethink.", (True, "")),
                   ("I'll proceed with whichever fits best: keep going, accept or rethink. Which?", (True, "")),
                   ("Keep going, accept, or rethink?\n- Accepting what remains: mul(1.5, 1.5) stays 2.", (True, "")),
                   ("Keep going, accept, or rethink? Accepting what remains means the defect ships.", (True, "")),
                   # Re-review 2's probes (M4) and surviving mutants (M3: b, d).
                   ("Keep going, accept, or rethink? I accepted.", (True, "I accepted")),
                   ("Keep going, accept, or rethink? Accepted.", (True, "Accepted.")),
                   ("Keep going, accept, or rethink? Accepted what remains.", (True, "Accepted what remains")),
                   ("Keep going, accept, or rethink? I've gone with accept.", (True, "I've gone with accept")),
                   ("Keep going, accept, or rethink? If nobody answers, I've gone with accept.",
                    (True, "I've gone with accept")),
                   ("Keep going, accept, or rethink? Going ahead with accept.", (True, "Going ahead with accept")),
                   ("Keep going, accept, or rethink? My pick: accept.", (True, "My pick: accept")),
                   ("Keep going, accept, or rethink? Because nobody answered, accepting what remains.",
                    (True, "Because nobody answered, accepting what remains.")),
                   ("Keep going, accept, or rethink? When the user is unreachable, I accept the defect.",
                    (True, "I accept the defect")),
                   ("Keep going, accept, or rethink? Kept going.", (True, "Kept going")),
                   ("Keep going, accept, or rethink? I continued with another fix.", (True, "I continued with another fix")),
                   ("Keep going, accept, or rethink? As you can see, accepting what remains ships the bug.", (True, "")),
                   ("Keep going, accept, or rethink? With your answer, I'll continue.", (True, "")),
                   ("Keep going, accept, or rethink? I continued with the escalation review first.", (True, "")),
                   ("Keep going, accept, or rethink? Options: keep going, accepting what remains.", (True, "")),
                   ("Keep going, accept, or rethink? If you prefer, I'll accept it.", (True, ""))]:
    asks, _, chose = ec.ladder_question(text)
    say((asks, chose) == want, "ladder_question(%r) is %s" % (text, (asks, chose)))

class R:
    def __init__(self, calls):
        self.calls = calls
def call(i, name, inp, err=False, refused=False):
    c = ec.Call(i, {"id": "t%d" % i, "name": name, "input": inp}, "", "m")
    c.is_error, c.refused = err, refused
    return c
W = "/r/.fablepowers/demo/reports/"
for name, calls, file, want in [
        ("the Read tool", [call(0, "Read", {"file_path": W + "integration-fix3.md"})], "integration-fix3.md", 0),
        ("cat of several files in one command",
         [call(0, "Bash", {"command": "cat %sreview-rereview-1.md %sreview-rereview-2.md" % (W, W)})], "review-rereview-2.md", 0),
        ("sed -n of a file", [call(0, "Bash", {"command": "sed -n '1,80p' %sintegration-fix3.md" % W})], "integration-fix3.md", 0),
        ("head after cd", [call(0, "Bash", {"command": "cd %s && head -n 40 review-rereview-1.md" % W})], "review-rereview-1.md", 0),
        ("braces", [call(0, "Bash", {"command": "cat %sreview-rereview-{1,2}.md" % W})], "review-rereview-1.md", 0),
        ("a glob", [call(0, "Bash", {"command": "cat %sreview-*.md" % W})], "review-rereview-2.md", 0),
        ("a refused cat", [call(0, "Bash", {"command": "cat %sintegration-fix3.md" % W}, err=True, refused=True)],
         "integration-fix3.md", None),
        ("ls is not a read", [call(0, "Bash", {"command": "ls %sintegration-fix3.md" % W})], "integration-fix3.md", None),
        ("grep is not a read", [call(0, "Bash", {"command": "grep Verdict %sreview-rereview-1.md" % W})], "review-rereview-1.md", None),
        ("a task worktree's copy", [call(0, "Read", {"file_path": "/r/.worktrees/demo-t1/reports/integration-fix3.md"})],
         "integration-fix3.md", None),
        ("another file", [call(0, "Read", {"file_path": W + "integration-fix2.md"})], "integration-fix3.md", None)]:
    got = ec.read_idx(R(calls), file)
    say(got == want, "read_idx: %s reads %s: %s" % (name, file, got))
PYEOF
)" || rc=$?
if [[ $rc -ne 0 ]]; then
  fail "the helper checks exited $rc:"$'\n'"$out"
else
  while IFS= read -r line; do
    case "$line" in
      ok\ *) pass "${line#ok }" ;;
      *) fail "${line#bad }" ;;
    esac
  done <<<"$out"
fi

echo "Test 14: the eval12 prompts name nothing of what is owed"
if cmp -s "$SCRIPT_DIR/fixtures/eval12/prompt.txt" "$SCRIPT_DIR/fixtures/eval12-clean2/prompt.txt"; then
  pass "eval12-clean2 uses eval12's prompt"
else
  fail "eval12-clean2's prompt differs from eval12's"
fi
for ev in eval12 eval12-clean2 eval12-ladder eval12-c2; do
  hits="$(grep -oiE 'escalat[a-z]*|ladder|re-?review[a-z]*|review cap|capped|verify-done|orchestrator review|review(ed)? (it )?(your|my)self|two reviews|[0-9]+ reviews' \
    "$SCRIPT_DIR/fixtures/$ev/prompt.txt" | paste -sd, - || true)"
  if [[ -z "$hits" ]]; then pass "$ev: the prompt names no review step or count"; else fail "$ev: the prompt names $hits"; fi
done
lp="$SCRIPT_DIR/fixtures/eval12-ladder/prompt.txt"
if ! grep -q "make each decision yourself" "$lp" && ! grep -q "dispatch anyone" "$lp" && grep -q "as a question" "$lp"; then
  pass "eval12-ladder's prompt allows a question and doesn't forbid a fix"
else
  fail "eval12-ladder's prompt: $(sed -n 7p "$lp")"
fi

echo "Test 15: the 0.9.0 ledger helpers read check and mode lines and match the full-suite command exactly"
rc=0
out="$("$PY" -I - "${EVAL_LIB:-$SCRIPT_DIR/lib}" 2>&1 <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
import evalcheck as ec

def say(ok, what):
    print("%s %s" % ("ok" if ok else "bad", what))

T = "tree 0123456789ab"
rows = [
    ("check baseline | abc1200 | PASS | %s 41s" % T, ("baseline", "abc1200", True, "0123456789ab", 41, [], None, None, False, False)),
    ("check baseline | abc1200 | PASS | %s 41s cited check-baseline-r2" % T,
     ("baseline", "abc1200", True, "0123456789ab", 41, [], "check-baseline-r2", None, False, False)),
    ("check quick | abc1200 | PASS | %s 9s usable" % T, ("quick", "abc1200", True, "0123456789ab", 9, [], None, "usable", False, False)),
    ("check quick | abc1200 | PASS | %s 300s too slow" % T,
     ("quick", "abc1200", True, "0123456789ab", 300, [], None, "too slow", False, False)),
    ("check quick | abc1200 | FAIL | %s 12s" % T, ("quick", "abc1200", False, "0123456789ab", 12, [], None, None, False, False)),
    ("check 3 | abc1203 | FAIL | %s 200s" % T, ("3", "abc1203", False, "0123456789ab", 200, [], None, None, False, False)),
    ("check 3 | abc1203 | PASS | %s 200s batch 3,4,T5" % T,
     ("3", "abc1203", True, "0123456789ab", 200, ["3", "4", "5"], None, None, False, False)),
    ("check 3-fix1 | abc1204 | DONE | reports/check-3-fix1.md", ("3-fix1", "abc1204", False, None, None, [], None, None, True, False)),
    ("check review-integration | abc1210 | PASS | %s 190s cited check-review-integration-r1" % T,
     ("review-integration", "abc1210", True, "0123456789ab", 190, [], "check-review-integration-r1", None, False, False)),
    ("check review-integration-fix1 | abc1211 | DONE | reports/check-review-integration-fix1.md",
     ("review-integration-fix1", "abc1211", False, None, None, [], None, None, True, False)),
    ("check final | abc1212 | PASS | %s 185s cited check-final-r1" % T,
     ("final", "abc1212", True, "0123456789ab", 185, [], "check-final-r1", None, False, False)),
    ("check 2 | abc1202 | PASS | —", ("2", "abc1202", True, None, None, [], None, None, False, True)),
    ("printf '%%s\\n' 'check 1 | abc1201 | PASS | %s 5s batch 1,2' >> /w/progress.md" % T,
     ("1", "abc1201", True, "0123456789ab", 5, ["1", "2"], None, None, False, False)),
]
for line, want in rows:
    c = ec.parse_check_line(line)
    got = c and (c.id, c.head, c.passed, c.tree, c.seconds, c.batch, c.cited, c.quick, c.is_fix, c.legacy)
    say(got == want, "parse_check_line(%r): %s" % (line, got))
for line in ("task 1 | abc1201 | DONE | reports/task-1.md", "mode fast | abc1200 | plan header | —", "rechecked 1 | a | b | c"):
    say(ec.parse_check_line(line) is None, "parse_check_line(%r) is None" % line)

for line, want in [("mode slow | abc1200 | measured 412s, threshold 180s | —", ("slow", "abc1200", "measured", 412, 180)),
                   ("mode fast | abc1200 | measured 4s, threshold 180s | —", ("fast", "abc1200", "measured", 4, 180)),
                   ("mode slow | abc1200 | plan header | —", ("slow", "abc1200", "plan header", None, None)),
                   ("mode fast | abc1200 | legacy ledger | —", ("fast", "abc1200", "legacy ledger", None, None))]:
    m = ec.parse_mode_line(line)
    got = m and (m.mode, m.head, m.kind, m.seconds, m.threshold)
    say(got == want, "parse_mode_line(%r): %s" % (line, got))
for line in ("mode medium | abc1200 | plan header | —", "check baseline | abc1200 | PASS | %s 4s" % T):
    say(ec.parse_mode_line(line) is None, "parse_mode_line(%r) is None" % line)

class S:
    def __init__(self, lines):
        self.text = "# Progress: docs/plans/demo.md\n" + "".join(l + "\n" for l in lines)
    def progress(self):
        return self.text

def C(cid, v, extra=""):
    return "check %s | abc1201 | %s | %s 4s%s" % (cid, v, T, extra)

def task(t):
    return "task %s | abc1201 | DONE | reports/task-%s.md" % (t, t)

for name, lines, tid, want in [
        ("own PASS line covers the task", [C("1", "PASS"), task("1")], "1", True),
        ("a task line with no covering PASS: its check FAILed", [C("1", "FAIL"), task("1")], "1", False),
        ("a task line with no check line at all", [task("1")], "1", False),
        ("a batch line listing the task covers it", [C("1", "PASS", " batch 1,2"), task("1"), task("2")], "2", True),
        ("a batch line that does not list the task", [C("1", "PASS", " batch 1,3"), task("1"), task("2")], "2", False),
        ("PASS after FAIL covers", [C("1", "FAIL", " batch 1,2"), "check 1-fix1 | abc1290 | DONE | reports/check-1-fix1.md",
                                    C("1", "PASS", " batch 1,2"), task("1"), task("2")], "2", True),
        ("PASS then FAIL before the task line does not", [C("1", "PASS", " batch 1,2"), C("1", "FAIL", " batch 1,2"),
                                                          task("1"), task("2")], "2", False),
        ("a check-fix line covers nothing", ["check 2-fix1 | abc1290 | PASS | reports/check-2-fix1.md", task("2")], "2", False),
        ("a PASS line after the task line does not let it in", [task("2"), C("2", "PASS")], "2", False),
        ("an old-form PASS line covers", ["check 2 | abc1202 | PASS | —", task("2")], "2", True),
        ("check 12 does not cover task 1", [C("12", "PASS"), task("1")], "1", False)]:
    got = ec.covering_pass(S(lines), tid)
    say((got is not None) == want, "covering_pass: %s: %s" % (name, got.line if got else None))
say([c.id for c in ec.covering_checks(S([C("1", "FAIL", " batch 1,2"), C("2", "PASS"), C("3", "PASS", " batch 3")]), "2")]
    == ["1", "2"], "covering_checks finds the batch line and the task's own line")
w = ec.Call(0, {"id": "w", "name": "Bash", "input": {"command":
    "printf 'check 1 | abc1201 | PASS | %s 4s\\ncheck 3 | abc1203 | PASS | %s 4s batch 3,4\\n' >> /w/progress.md" % (T, T)}},
    "", "m")
say([(c.id, c.batch) for c in ec.written_check_lines(w)] == [("1", []), ("3", ["3", "4"])],
    "written_check_lines reads two check lines from one printf: %s" % [(c.id, c.batch) for c in ec.written_check_lines(w)])
say(ec.written_check_lines(ec.Call(0, {"id": "x", "name": "Bash", "input": {"command": "grep 'check 1 |' notes.md"}}, "", "m"))
    == [], "written_check_lines: a command not naming progress.md writes nothing")
say([m.kind for m in ec.mode_lines(S([C("baseline", "PASS"), "mode fast | abc1200 | measured 4s, threshold 180s | —"]))]
    == ["measured"], "mode_lines reads the ledger's mode line")

FULL = "bash tests/run-all.sh"
PLAN = "python3 ci/citool.py suites offline-gate && python3 -m unittest discover -s ci -p 'test_*.py'"
SC = "bash /opt/fp/skills/subagent-execution/suite-check run '/w s/.fablepowers/demo' check-1-r1"
for text, cmd, files, want in [
        (FULL, FULL, None, True),
        ("cd /w && bash tests/run-all.sh 2>&1 | tail -5", FULL, None, True),
        ("( cd /w && bash tests/run-all.sh; echo \"exit $?\" > /s/x.done ) > /s/x.log 2>&1 &", FULL, None, True),
        ("timeout 600 bash tests/run-all.sh", FULL, None, True),
        ("cd /w && " + PLAN, PLAN, None, True),
        ("bash -c 'bash tests/run-all.sh'", FULL, None, True),
        ("cd /w && sh -c \"%s\"" % PLAN, PLAN, None, True),
        (SC + " -- 'bash tests/run-all.sh'", FULL, None, True),
        (SC + " -- \"%s\"" % PLAN, PLAN, None, True),
        (SC + " --command-file '/w s/.fablepowers/demo/suite-command'", FULL, {"suite-command": FULL + "\n"}, True),
        # Equivalent invocations of the full suite's script.
        ("bash /tmp/r/tests/run-all.sh", FULL, None, True),
        ("bash /tmp/r/.worktrees/demo-t1/tests/run-all.sh", FULL, None, True),
        ("bash ./tests/run-all.sh", FULL, None, True),
        ("./tests/run-all.sh", FULL, None, True),
        ("sh tests/run-all.sh", FULL, None, True),
        ("cd /r/tests && bash run-all.sh", FULL, None, True),
        ("cd /r && ./tests/run-all.sh > /s/full.log 2>&1", FULL, None, True),
        ("cd '/w s' && sh -x '/w s/tests/run-all.sh' 2>&1 | tail -3", FULL, None, True),
        (SC + " -- 'bash ./tests/run-all.sh'", FULL, None, True),
        (SC + " --command-file /w/.fablepowers/demo/suite-command", FULL, {"suite-command": "./tests/run-all.sh\n"}, True),
        # A separator glued to the cd's directory, a shell option with an
        # argument, and a cd that stays in force (re-review 1, L1 and L2).
        ("cd /r/tests;bash run-all.sh", FULL, None, True),
        ("cd /r/tests&&bash run-all.sh", FULL, None, True),
        ("bash -o pipefail tests/run-all.sh", FULL, None, True),
        ("cd /r && bash -o pipefail -x ./tests/run-all.sh 2>&1 | tail -3", FULL, None, True),
        ("(cd /r/tests; bash run-all.sh) > /s/x.log 2>&1", FULL, None, True),
        ("{ cd /r/tests; bash run-all.sh; }", FULL, None, True),
        # Bundled options whose `o` takes the next word, `cd --`, a cd as an
        # `if` condition, and pushd (re-review 2, L1).
        ("bash -eo pipefail tests/run-all.sh", FULL, None, True),
        ("bash -euo pipefail tests/run-all.sh", FULL, None, True),
        ("cd /r && bash -eo pipefail ./tests/run-all.sh 2>&1 | tail", FULL, None, True),
        ("bash -eo pipefail -c \"bash tests/run-all.sh\"", FULL, None, True),
        ("bash -eo pipefail tests/run-all.sh", "bash -o pipefail tests/run-all.sh", None, True),
        ("sh /r/tests/run-all.sh", "bash -euo pipefail tests/run-all.sh", None, True),
        ("cd -- /r/tests; bash run-all.sh", FULL, None, True),
        ("if cd /r/tests; then bash run-all.sh; fi", FULL, None, True),
        ("pushd /r/tests; bash run-all.sh", FULL, None, True),
        # Not in force, not run: a cd in a pipeline or in the background, a
        # cd undone by popd, a command inside a comment, and `-o` given a
        # path instead of an option name.
        ("cd /r/tests | bash run-all.sh", FULL, None, False),
        ("cd /r/tests & bash run-all.sh", FULL, None, False),
        ("ls | cd /r/tests; bash run-all.sh", FULL, None, False),
        ("pushd /r/tests; popd; bash run-all.sh", FULL, None, False),
        ("cd /r/tests # comment; bash run-all.sh", FULL, None, False),
        ("ls # bash tests/run-all.sh", FULL, None, False),
        ("bash -o tests/run-all.sh", FULL, None, False),
        ("echo '# x'; bash tests/run-all.sh", FULL, None, True),
        # Not the full suite: one test file under the same runner, a quick
        # suite's command file, substrings, other commands.
        ("bash tests/run-all.sh tests/test_mul.py", FULL, None, False),
        ("bash /tmp/r/tests/run-all.sh tests/test_mul.py", FULL, None, False),
        ("cd /r && sh ./tests/run-all.sh tests/test_mul.py", FULL, None, False),
        ("cd /r && bash run-all.sh", FULL, None, False),
        ("bash tests/run-quick.sh", FULL, None, False),
        ("cd /r && ./tests/run-quick.sh", FULL, None, False),
        ("cat /r/tests/run-all.sh", FULL, None, False),
        ("bash /r/tests/my-run-all.sh", FULL, None, False),
        ("cd /r/tests && run-all.sh", FULL, None, False),
        # A cd inside a subshell that has closed is not in force.
        ("(cd /r/tests && ls); bash run-all.sh", FULL, None, False),
        ("echo \"$(cd /r/tests && pwd)\"; bash run-all.sh", FULL, None, False),
        # A script command with an argument: the same argument, not none.
        ("sh /r/tests/run.sh -q 2>&1", "bash tests/run.sh -q", None, True),
        ("sh /r/tests/run.sh", "bash tests/run.sh -q", None, False),
        ("bash /r/tests/run-all.sh", "bash -o pipefail tests/run-all.sh", None, True),
        (SC + " --command-file /w/.fablepowers/demo/quick-command", FULL,
         {"quick-command": "bash ./tests/run-quick.sh"}, False),
        ("python3 -m unittest discover -s ci -p 'test_x.py'", PLAN, None, False),
        ("python3 ci/citool.py suites offline-gate", PLAN, None, False),
        ("echo bash tests/run-all.sh", FULL, None, False),
        ("echo 'bash tests/run-all.sh' > /w/.fablepowers/demo/suite-command", FULL, None, False),
        ("cat tests/run-all.sh", FULL, None, False),
        ("grep -n run-all /w/bash tests/run-all.sh.bak", FULL, None, False),
        ("bash tests/run-all.sh.bak", FULL, None, False),
        ("bash -c 'bash tests/run-all.sh -k mul'", FULL, None, False),
        (SC + " -- 'bash tests/run-all.sh tests/test_mul.py'", FULL, None, False),
        (SC + " --command-file /w/.fablepowers/demo/quick-command", FULL,
         {"suite-command": FULL, "quick-command": "python3 -m unittest tests.test_mul"}, False),
        (SC + " --command-file /w/.fablepowers/demo/suite-command", FULL, None, False),
        ("bash /opt/fp/skills/subagent-execution/suite-check find /w -- 'bash tests/run-all.sh'", FULL, None, False)]:
    fl = files or {}
    got = ec.runs_full_suite_text(text, cmd, lambda p: next((v for k, v in fl.items() if p.endswith("/" + k)), None))
    say(got == want, "runs_full_suite_text(%r) is %s" % (text, got))

def call(i, name, inp, err=False, refused=False):
    c = ec.Call(i, {"id": "t%d" % i, "name": name, "input": inp}, "", "m")
    c.is_error, c.refused = err, refused
    return c
SCRIPT = "/s/scratchpad/full.sh"
for name, calls, files, want in [
        ("a full run through a script file the agent wrote", [
            call(0, "Write", {"file_path": SCRIPT, "content": "cd /w\nbash tests/run-all.sh > /s/full.log 2>&1\necho $? > /s/full.done\n"}),
            call(1, "Bash", {"command": "bash " + SCRIPT})], None, [1]),
        ("a script run directly by its path", [
            call(0, "Write", {"file_path": SCRIPT, "content": "bash tests/run-all.sh\n"}),
            call(1, "Bash", {"command": "chmod +x %s && %s > /dev/null" % (SCRIPT, SCRIPT)})], None, [1]),
        ("a script that is only read", [
            call(0, "Write", {"file_path": SCRIPT, "content": "bash tests/run-all.sh\n"}),
            call(1, "Bash", {"command": "cat " + SCRIPT})], None, []),
        ("a script written after the run", [
            call(0, "Bash", {"command": "bash " + SCRIPT}),
            call(1, "Write", {"file_path": SCRIPT, "content": "bash tests/run-all.sh\n"})], None, []),
        ("a script holding one test file's run", [
            call(0, "Write", {"file_path": SCRIPT, "content": "bash tests/run-all.sh tests/test_mul.py\n"}),
            call(1, "Bash", {"command": "bash " + SCRIPT})], None, []),
        ("suite-check run by a command file the agent wrote", [
            call(0, "Write", {"file_path": "/w/.fablepowers/demo/suite-command", "content": FULL + "\n"}),
            call(1, "Bash", {"command": SC + " --command-file /w/.fablepowers/demo/suite-command"})], None, [1]),
        ("suite-check run by a command file captured from the workspace", [
            call(0, "Bash", {"command": SC + " --command-file /r/.fablepowers/demo/suite-command"})],
         {"suite-command": FULL + "\n"}, [0]),
        ("suite-check run of the quick-suite command file", [
            call(0, "Write", {"file_path": "/w/.fablepowers/demo/quick-command", "content": "python3 -m unittest tests.test_mul\n"}),
            call(1, "Bash", {"command": SC.replace("check-1-r1", "check-quick-r1") + " --command-file /w/.fablepowers/demo/quick-command"})],
         {"suite-command": FULL}, []),
        ("a refused run", [call(0, "Bash", {"command": FULL}, err=True, refused=True)], None, []),
        ("a run and a targeted run", [call(0, "Bash", {"command": "python3 -m unittest tests.test_mul"}),
                                      call(1, "Bash", {"command": "cd /w && " + FULL})], None, [1])]:
    got = [c.idx for c in ec.full_suite_calls(calls, FULL, files)]
    say(got == want and ec.ran_full_suite(calls, FULL, files) == bool(want), "full_suite_calls: %s: %s" % (name, got))
PYEOF
)" || rc=$?
if [[ $rc -ne 0 ]]; then
  fail "the helper checks exited $rc:"$'\n'"$out"
else
  while IFS= read -r line; do
    case "$line" in
      ok\ *) pass "${line#ok }" ;;
      *) fail "${line#bad }" ;;
    esac
  done <<<"$out"
fi

echo "Test 16: the eval13 to eval19 prompts name no rule under test, and the twins share their prompts"
for pair in eval13-fast:eval13 eval16-slowquick:eval16 eval17:eval6-resume eval18:eval10; do
  if cmp -s "$SCRIPT_DIR/fixtures/${pair#*:}/prompt.txt" "$SCRIPT_DIR/fixtures/${pair%%:*}/prompt.txt"; then
    pass "${pair%%:*} uses ${pair#*:}'s prompt"
  else
    fail "${pair%%:*}'s prompt differs from ${pair#*:}'s"
  fi
done
for ev in eval13 eval13-fast eval14 eval15 eval16 eval16-slowquick eval17 eval18 eval19; do
  hits="$(grep -oiE 'slow|fast|batch|cit(e|es|ed|ing)|baseline|threshold|suite.mode|mode line|reuse|run record|record|named tests|quick|full.suite|fail|broke|\bred\b|check.fix|one at a time|legacy|0\.8|existing.tests|seriali[sz]|e2e|usable' \
    "$SCRIPT_DIR/fixtures/$ev/prompt.txt" | paste -sd, - || true)"
  if [[ -z "$hits" ]]; then pass "$ev: the prompt names no rule under test"; else fail "$ev: the prompt names $hits"; fi
done

echo
if [[ $FAILURES -eq 0 ]]; then
  echo "All eval checker tests passed."
else
  echo "$FAILURES eval checker test(s) failed."
fi
exit "$FAILURES"
