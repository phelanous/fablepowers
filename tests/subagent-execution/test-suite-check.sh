#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
# SUITE_CHECK overrides the launcher under test (used for mutation checks on a
# copy; suite_check.py is taken from the same directory).
SCRIPT_UNDER_TEST="${SUITE_CHECK:-$REPO_ROOT/skills/subagent-execution/suite-check}"

FAILURES=0
TEST_ROOT="$(mktemp -d)"
BG_PIDS=()

cleanup() {
  local p
  for p in "${BG_PIDS[@]+"${BG_PIDS[@]}"}"; do
    kill -CONT -- "-$p" 2>/dev/null || true
    kill -- "-$p" 2>/dev/null || kill "$p" 2>/dev/null || true
  done
  chmod -R u+rwX "$TEST_ROOT" 2>/dev/null || true
  rm -rf "$TEST_ROOT"
}
trap cleanup EXIT

# Isolate from the user's git config and from any repository above TEST_ROOT.
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_CEILING_DIRECTORIES="$TEST_ROOT"
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
unset FABLEPOWERS_SUITE_THRESHOLD_SECONDS

# The workspace path holds a space on purpose (Review Focus).
WS="$TEST_ROOT/work space/plan"
REPO="$TEST_ROOT/repo"
REPORTS="$WS/reports"
mkdir -p "$WS" "$REPO" "$TEST_ROOT/norepo"
git -C "$REPO" init -q
printf 'ignored/\n' >"$REPO/.gitignore"
printf 'one\n' >"$REPO/file.txt"
git -C "$REPO" add .gitignore file.txt
git -C "$REPO" commit -q -m one

pass() {
  echo "  [PASS] $1"
}

fail() {
  echo "  [FAIL] $1"
  FAILURES=$((FAILURES + 1))
}

assert_eq() {
  local actual="$1" expected="$2" description="$3"
  if [ "$actual" = "$expected" ]; then
    pass "$description"
  else
    fail "$description (expected: $expected, got: $actual)"
  fi
}

# sc <args...> — runs the launcher from $SC_DIR (default the repo); sets
# SC_OUT, SC_ERR and SC_EXIT; never aborts on a non-zero exit.
sc() {
  set +e
  SC_OUT=$(cd "${SC_DIR:-$REPO}" && bash "$SCRIPT_UNDER_TEST" "$@" 2>"$TEST_ROOT/stderr")
  SC_EXIT=$?
  set -e
  SC_ERR=$(cat "$TEST_ROOT/stderr")
}

# expect_error <description> <kind> <args...> — exit 2, one stderr line
# starting `suite-check: <kind>:`.
expect_error() {
  local description="$1" kind="$2"
  shift 2
  sc "$@"
  local first="${SC_ERR%%$'\n'*}" lines
  lines=$(printf '%s\n' "$SC_ERR" | grep -c '' || true)
  case "$first" in
    "suite-check: $kind:"*) first=ok ;;
  esac
  assert_eq "$SC_EXIT|$first|$lines" "2|ok|1" "$description"
  [ "$first" = ok ] || echo "        stderr was: $SC_ERR"
}

# check <id> <command> — prepares and runs a check in the foreground; sets NAME.
check() {
  sc prepare "$WS" "$1"
  NAME="$SC_OUT"
  sc run "$WS" "$NAME" -- "$2"
}

# start_bg <name> <command> — runs `run` in its own session (process group) in
# the background; records the runner's pid.
start_bg() {
  (cd "$REPO" && exec python3 -c 'import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' \
    bash "$SCRIPT_UNDER_TEST" run "$WS" "$1" -- "$2") >/dev/null 2>&1 &
  BG_PIDS+=("$!")
}

# until_state <name> <state> — polls status for up to 10 seconds.
until_state() {
  local i
  for i in $(seq 1 100); do
    sc status "$WS" "$1"
    [ "$SC_OUT" = "$2" ] && return 0
    sleep 0.1
  done
  return 1
}

# done_file <name> <exit> <tree> <started> <seconds> <clean-start> <clean-end> <command>
done_file() {
  mkdir -p "$REPORTS"
  printf 'exit %s\ntree %s\nstarted %s\nseconds %s\nclean-start %s\nclean-end %s\ncommand %s\n' \
    "$2" "$3" "$4" "$5" "$6" "$7" "$8" >"$REPORTS/$1.done"
}

backdate() {
  python3 -c 'import os, sys, time; t = time.time() - int(sys.argv[2]); os.utime(sys.argv[1], (t, t))' "$1" "$2"
}

tree() {
  git -C "$REPO" rev-parse 'HEAD^{tree}'
}

echo "prepare"
sc prepare "$WS" baseline
assert_eq "$SC_EXIT|$SC_OUT" "0|check-baseline-r1" "the first run of an id is r1"
assert_eq "$(cd "$REPORTS" && LC_ALL=C ls -A)" "$(printf '%s\n' .suite-check.lock check-baseline-r1.log)" "prepare creates reports/ and reserves the run's .log"
expect_error "a second prepare is refused while r1 is starting" busy prepare "$WS" baseline
sc prepare "$WS" quick
assert_eq "$SC_EXIT|$SC_OUT" "0|check-quick-r1" "another id is not blocked"
sc run "$WS" check-baseline-r1 -- 'true'
assert_eq "$SC_EXIT" 0 "run of the reserved name exits 0"
sc prepare "$WS" baseline
assert_eq "$SC_EXIT|$SC_OUT" "0|check-baseline-r2" "after r1 is done the next run is r2"
start_bg check-baseline-r2 'sleep 1'
if until_state check-baseline-r2 running; then pass "a started run reads running"; else fail "a started run reads running (got $SC_OUT)"; fi
expect_error "prepare is refused while r2 is running" busy prepare "$WS" baseline
sc wait "$WS" check-baseline-r2 --timeout 20
assert_eq "$SC_EXIT|$SC_OUT" "0|done" "wait exits 0 and prints done once the run is done"
sc prepare "$WS" baseline
assert_eq "$SC_OUT" "check-baseline-r3" "numbering continues at r3"
backdate "$REPORTS/check-baseline-r3.log" 61
sc prepare "$WS" baseline
assert_eq "$SC_EXIT|$SC_OUT" "0|check-baseline-r4" "a dead reservation does not block prepare"
expect_error "an id that is not a check id is refused" usage prepare "$WS" 'a/b'
expect_error "a missing workspace is refused" workspace prepare "$TEST_ROOT/absent" baseline
sc run "$WS" check-baseline-r4 -- 'true'

echo "Concurrent prepare"
for id in c1 c2 c3 c4 c5; do
  (rc=0; cd "$REPO" && bash "$SCRIPT_UNDER_TEST" prepare "$WS" "$id" >"$TEST_ROOT/p1" 2>"$TEST_ROOT/e1" || rc=$?; echo "$rc" >"$TEST_ROOT/x1") &
  a=$!
  (rc=0; cd "$REPO" && bash "$SCRIPT_UNDER_TEST" prepare "$WS" "$id" >"$TEST_ROOT/p2" 2>"$TEST_ROOT/e2" || rc=$?; echo "$rc" >"$TEST_ROOT/x2") &
  b=$!
  wait "$a" "$b"
  got="$(cat "$TEST_ROOT/x1" "$TEST_ROOT/x2" | sort | tr '\n' ' ')|$(cat "$TEST_ROOT/p1" "$TEST_ROOT/p2")|$(grep -c '^suite-check: busy:' "$TEST_ROOT/e1" "$TEST_ROOT/e2" | cut -d: -f2 | sort | tr '\n' ' ')"
  assert_eq "$got" "0 2 |check-$id-r1|0 1 " "two prepares at once for $id: one name, one refusal"
done

# A holder takes the lock prepare uses; prepare must wait for it.
python3 -c 'import fcntl, os, sys, time
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)
fcntl.flock(fd, fcntl.LOCK_EX)
open(sys.argv[2], "w").close()
time.sleep(1)' "$REPORTS/.suite-check.lock" "$TEST_ROOT/held" &
holder=$!
until [ -f "$TEST_ROOT/held" ]; do sleep 0.05; done
(cd "$REPO" && bash "$SCRIPT_UNDER_TEST" prepare "$WS" locked >"$TEST_ROOT/locked" 2>&1) &
locker=$!
sleep 0.5
assert_eq "$(cat "$TEST_ROOT/locked")" "" "prepare waits while another caller holds the lock"
wait "$holder" "$locker"
assert_eq "$(cat "$TEST_ROOT/locked")" "check-locked-r1" "and reserves its name once the lock is free"
sc run "$WS" check-locked-r1 -- 'true'

echo "run"
check fails 'echo to-out; echo to-err >&2; exit 3'
assert_eq "$SC_EXIT" 0 "run exits 0 once it has recorded a failing command"
assert_eq "$(cat "$REPORTS/$NAME.log")" "$(printf 'to-out\nto-err')" "the log holds stdout and stderr"
assert_eq "$(cut -d' ' -f1 "$REPORTS/$NAME.done" | tr '\n' ' ')" "exit tree started seconds clean-start clean-end command " ".done keys in order"
assert_eq "$(sed -n 1p "$REPORTS/$NAME.done")" "exit 3" "a failing command gives a non-zero exit"
assert_eq "$(sed -n 2p "$REPORTS/$NAME.done")" "tree $(tree)" "tree is HEAD^{tree}"
started=$(sed -n 3p "$REPORTS/$NAME.done" | cut -d' ' -f2)
now=$(date +%s)
if [ "$started" -le "$now" ] && [ "$started" -ge $((now - 30)) ]; then pass "started is epoch seconds"; else fail "started is epoch seconds (got $started)"; fi
assert_eq "$(sed -n '5,7p' "$REPORTS/$NAME.done")" "$(printf 'clean-start yes\nclean-end yes\ncommand echo to-out; echo to-err >&2; exit 3')" "clean flags and the command"
read -r pid_val pid_start <"$REPORTS/$NAME.pid"
if [ "$pid_val" -gt 0 ] && [ -n "$pid_start" ]; then pass ".pid holds a process id and a start time"; else fail ".pid holds a process id and a start time"; fi
check timed 'sleep 1.2'
assert_eq "$(sed -n 4p "$REPORTS/$NAME.done")" "seconds 1" "seconds are whole seconds, rounded down"
check killed 'kill -9 $$'
assert_eq "$(sed -n 1p "$REPORTS/$NAME.done")" "exit 137" "a command killed by a signal still gets a .done (exit 137)"
expect_error "run of a name never prepared is refused" run run "$WS" check-never-r1 -- 'true'
expect_error "run of a finished run is refused" state run "$WS" check-killed-r1 -- 'true'
expect_error "a malformed run name is refused" run run "$WS" 'baseline-r1' -- 'true'

echo "A run started late"
sc prepare "$WS" late
backdate "$REPORTS/check-late-r1.log" 61
sc status "$WS" check-late-r1
assert_eq "$SC_OUT" dead "a reservation not started within 60 seconds reads dead"
sc run "$WS" check-late-r1 -- 'echo late'
assert_eq "$SC_EXIT|$(sed -n 1p "$REPORTS/check-late-r1.done" 2>/dev/null)|$(cat "$REPORTS/check-late-r1.log")" "0|exit 0|late" \
  "a run started more than 60 seconds after its prepare still runs while it is the id's newest"
sc prepare "$WS" late
assert_eq "$SC_EXIT|$SC_OUT" "0|check-late-r2" "and does not block the id"
backdate "$REPORTS/check-late-r2.log" 61
start_bg check-late-r2 'sleep 1'
if until_state check-late-r2 running; then pass "a late-started run reads running"; else fail "a late-started run reads running (got $SC_OUT)"; fi
expect_error "prepare is refused while the late-started run runs (no overlap)" busy prepare "$WS" late
sc wait "$WS" check-late-r2 --timeout 20
sc prepare "$WS" superseded
backdate "$REPORTS/check-superseded-r1.log" 61
sc prepare "$WS" superseded
assert_eq "$SC_EXIT|$SC_OUT" "0|check-superseded-r2" "a dead reservation lets the id prepare r2"
expect_error "a late run of r1 after r2 was prepared is refused as superseded" superseded run "$WS" check-superseded-r1 -- 'echo ran'
case "$(cat "$REPORTS/check-superseded-r1.log")" in
  "suite-check: superseded: "*"check-superseded-r2"*) pass "the superseded run's log says why nothing ran" ;;
  *) fail "the superseded run's log says why nothing ran (got: $(cat "$REPORTS/check-superseded-r1.log"))" ;;
esac
sc status "$WS" check-superseded-r1
assert_eq "$SC_OUT|$([ -e "$REPORTS/check-superseded-r1.done" ] && echo done || echo no-done)" "refused|no-done" \
  "the superseded run reads refused and has no .done"
sc status "$WS" check-superseded-r2
assert_eq "$SC_OUT" starting "r2 is untouched"
sc run "$WS" check-superseded-r2 -- 'true'
sc prepare "$WS" superseded
assert_eq "$SC_EXIT|$SC_OUT" "0|check-superseded-r3" "the id is not blocked"

echo "A run that run refuses"
printf 'true\ntrue\n' >"$TEST_ROOT/two-lines"
sc prepare "$WS" refused
expect_error "a two-line command file is refused" command run "$WS" check-refused-r1 --command-file "$TEST_ROOT/two-lines"
sc status "$WS" check-refused-r1
assert_eq "$SC_OUT" refused "the refused run reads refused, not starting or dead"
sc wait "$WS" check-refused-r1 --timeout 5
assert_eq "$SC_EXIT|$SC_OUT" "4|refused" "wait on a refused run exits 4 and prints refused"
case "$(cat "$REPORTS/check-refused-r1.log")" in
  "suite-check: command: "*"newline"*) pass "the refused run's log holds the refusal" ;;
  *) fail "the refused run's log holds the refusal (got: $(cat "$REPORTS/check-refused-r1.log"))" ;;
esac
assert_eq "$(cat "$REPORTS/check-refused-r1.refused")|$([ -e "$REPORTS/check-refused-r1.done" ] && echo done || echo no-done)|$([ -e "$REPORTS/check-refused-r1.pid" ] && echo pid || echo no-pid)" \
  "$(cat "$REPORTS/check-refused-r1.log")|no-done|no-pid" ".refused holds the same line; no .done, no .pid"
sc prepare "$WS" refused
assert_eq "$SC_EXIT|$SC_OUT" "0|check-refused-r2" "a refused run does not block prepare"
expect_error "a refused run is not run again" state run "$WS" check-refused-r1 -- 'true'
expect_error "two arguments after -- are refused" usage run "$WS" check-refused-r2 -- 'true' 'x'
sc status "$WS" check-refused-r2
assert_eq "$SC_OUT" refused "a usage error on a reserved run is recorded too"
sc prepare "$WS" refused
sc run "$WS" check-refused-r3 -- 'true'
expect_error "a refusal of a finished run" usage run "$WS" check-refused-r3 -- 'true' 'x'
assert_eq "$([ -e "$REPORTS/check-refused-r3.refused" ] && echo refused || echo none)|$(sed -n 1p "$REPORTS/check-refused-r3.done")" "none|exit 0" \
  "writes nothing to a run it could not claim"
assert_eq "$(find "$WS" -mindepth 1 -maxdepth 1)" "$REPORTS" "nothing is written outside reports/"
assert_eq "$(find "$REPORTS" -name '*.tmp-*' | wc -l | tr -d ' ')" 0 "no temporary files are left behind"

echo "Paused and resumed"
sc prepare "$WS" paused
start_bg check-paused-r1 'sleep 0.5; echo resumed'
if until_state check-paused-r1 running; then
  read -r runner _ <"$REPORTS/check-paused-r1.pid"
  kill -STOP -- "-$runner"
  sleep 1
  sc status "$WS" check-paused-r1
  assert_eq "$SC_OUT" running "a stopped run still reads running"
  kill -CONT -- "-$runner"
  sc wait "$WS" check-paused-r1 --timeout 20
  assert_eq "$SC_EXIT|$(sed -n 1p "$REPORTS/check-paused-r1.done")|$(cat "$REPORTS/check-paused-r1.log")" "0|exit 0|resumed" "a resumed run completes and writes .done"
else
  fail "the paused run never started"
fi

echo "status and wait"
sc prepare "$WS" st
sc status "$WS" check-st-r1
assert_eq "$SC_OUT" starting "a reserved run with no .pid reads starting"
sc wait "$WS" check-st-r1 --timeout 0.3
assert_eq "$SC_EXIT|$SC_OUT" "124|timeout" "wait on a starting run times out with 124 and prints timeout"
backdate "$REPORTS/check-st-r1.log" 61
sc status "$WS" check-st-r1
assert_eq "$SC_OUT" dead "a reservation older than 60 seconds with no .pid reads dead"
sc wait "$WS" check-st-r1 --timeout 5
assert_eq "$SC_EXIT|$SC_OUT" "3|dead" "wait on a dead run exits 3 and prints dead"
sc prepare "$WS" st
printf '%s 1\n' "$$" >"$REPORTS/check-st-r2.pid"
sc status "$WS" check-st-r2
assert_eq "$SC_OUT" dead "a live process id with another start time reads dead"
sc wait "$WS" check-st-r2 --timeout 5
assert_eq "$SC_EXIT|$SC_OUT" "3|dead" "wait on it exits 3 and prints dead"
sc prepare "$WS" st
sh -c 'exit 0' &
gone=$!
wait "$gone"
printf '%s -\n' "$gone" >"$REPORTS/check-st-r3.pid"
sc status "$WS" check-st-r3
assert_eq "$SC_OUT" dead "a process that is gone reads dead"
sc status "$WS" check-timed-r1
assert_eq "$SC_OUT" done "a finished run reads done"
sc wait "$WS" check-timed-r1 --timeout 0
assert_eq "$SC_EXIT|$SC_OUT" "0|done" "wait on a done run exits 0 and prints done"
sc prepare "$WS" st
start_bg check-st-r4 'sleep 1'
until_state check-st-r4 running || true
sc wait "$WS" check-st-r4 --timeout 0.3
assert_eq "$SC_OUT|$SC_EXIT" "timeout|124" "wait on a running run times out with 124 and prints timeout"
expect_error "status of a run never prepared" run status "$WS" check-nope-r1
expect_error "wait without --timeout" usage wait "$WS" check-st-r4
expect_error "wait with a bad timeout" usage wait "$WS" check-st-r4 --timeout soon
assert_eq "$SC_OUT" "" "an error prints nothing on stdout"
sc wait "$WS" check-st-r4 --timeout 20

echo "find"
CMD='printf ok'
check hit "$CMD"
sc find "$WS" -- "$CMD"
assert_eq "$SC_EXIT|$SC_OUT" "0|$(printf 'hit %s\nrun %s\nlog %s\ndone %s\ntree %s\nseconds 0' "$NAME" "$NAME" "$REPORTS/$NAME.log" "$REPORTS/$NAME.done" "$(tree)")" "a passing record on the same clean tree is a hit, printed as hit and the record"
sc find "$WS" -- "  $CMD  "
assert_eq "$SC_EXIT" 0 "leading and trailing whitespace does not change the key"
sc find "$WS" -- 'printf other'
assert_eq "$SC_EXIT|$SC_OUT" "1|miss" "a different command is a miss, printed as miss"
mkdir -p "$REPO/ignored" && touch "$REPO/ignored/x"
sc find "$WS" -- "$CMD"
assert_eq "$SC_EXIT" 0 "a new ignored file is still a hit"
printf 'two\n' >"$REPO/file.txt"
sc find "$WS" -- "$CMD"
assert_eq "$SC_EXIT|$SC_OUT" "1|miss" "an unstaged edit is a miss, printed as miss"
git -C "$REPO" add file.txt
sc find "$WS" -- "$CMD"
assert_eq "$SC_EXIT" 1 "a staged edit is a miss"
git -C "$REPO" checkout -q HEAD -- file.txt
touch "$REPO/untracked.txt"
sc find "$WS" -- "$CMD"
assert_eq "$SC_EXIT" 1 "a new untracked unignored file is a miss"
rm "$REPO/untracked.txt"
sc find "$WS" -- "$CMD"
assert_eq "$SC_EXIT|${SC_OUT%%$'\n'*}" "0|hit check-hit-r1" "back to clean: a hit again, printed as hit"
git -C "$REPO" commit -q --allow-empty -m empty
sc find "$WS" -- "$CMD"
assert_eq "$SC_EXIT" 0 "an empty commit keeps the tree: still a hit"
printf 'three\n' >"$REPO/file.txt"
git -C "$REPO" commit -q -am three
sc find "$WS" -- "$CMD"
assert_eq "$SC_EXIT" 1 "a new commit with a new tree is a miss"
FLAGCMD="test ! -e '$TEST_ROOT/flag'"
check flag "$FLAGCMD"
sc find "$WS" -- "$FLAGCMD"
assert_eq "$SC_EXIT" 0 "the flag command passes and hits"
touch "$TEST_ROOT/flag"
check flag "$FLAGCMD"
sc find "$WS" -- "$FLAGCMD"
assert_eq "$SC_EXIT|$SC_OUT" "1|miss" "when the newest record for the tree is a FAIL, a miss, printed as miss"
rm "$TEST_ROOT/flag"
check dirtyend 'touch made.txt'
rm "$REPO/made.txt"
assert_eq "$(sed -n 6p "$REPORTS/$NAME.done")" "clean-end no" "a suite that leaves an unignored file records clean-end no"
sc find "$WS" -- 'touch made.txt'
assert_eq "$SC_EXIT" 1 "a record with clean-end no is a miss"
touch "$REPO/dirt.txt"
check dirtystart 'rm dirt.txt'
assert_eq "$(sed -n 5,6p "$REPORTS/$NAME.done")" "$(printf 'clean-start no\nclean-end yes')" "a tree dirty at start and clean at end records clean-start no"
sc find "$WS" -- 'rm dirt.txt'
assert_eq "$SC_EXIT" 1 "a record with clean-start no is a miss"

echo "Newest across ids"
T=$(tree)
done_file check-na-r1 0 "$T" 1000 5 yes yes 'newest-cmd'
done_file check-nb-r1 1 "$T" 1001 5 yes yes 'newest-cmd'
sc find "$WS" -- 'newest-cmd'
assert_eq "$SC_EXIT" 1 "PASS under one id then a later FAIL under another: a miss"
done_file check-nc-r1 0 "$T" 1000 5 yes yes 'newest-cmd2'
done_file check-nd-r1 1 "$T" 999 5 yes yes 'newest-cmd2'
sc find "$WS" -- 'newest-cmd2'
assert_eq "$SC_EXIT|${SC_OUT%%$'\n'*}" "0|hit check-nc-r1" "FAIL then a later PASS: a hit on the PASS"
done_file check-ne-r1 0 "$T" 1000 5 yes yes 'newest-cmd3'
done_file check-nf-r1 1 "$T" 1000 5 yes yes 'newest-cmd3'
backdate "$REPORTS/check-nf-r1.done" 100
sc find "$WS" -- 'newest-cmd3'
assert_eq "$SC_EXIT" 0 "a tie on started goes to the later-written .done (the PASS)"
backdate "$REPORTS/check-ne-r1.done" 200
sc find "$WS" -- 'newest-cmd3'
assert_eq "$SC_EXIT" 1 "a tie on started goes to the later-written .done (the FAIL)"

echo "find without a command"
EMPTY_WS="$TEST_ROOT/empty ws"
mkdir -p "$EMPTY_WS"
sc find "$EMPTY_WS"
assert_eq "$SC_EXIT|$SC_OUT" "1|miss" "no baseline record: exit 1, printed as miss"
mkdir -p "$EMPTY_WS/reports"
printf 'exit 0\ntree %s\nstarted 2000\nseconds 3\nclean-start yes\nclean-end yes\ncommand printf base-old\n' "$T" >"$EMPTY_WS/reports/check-baseline-r1.done"
printf 'exit 0\ntree %s\nstarted 2001\nseconds 3\nclean-start yes\nclean-end yes\ncommand printf base-new\n' "$T" >"$EMPTY_WS/reports/check-baseline-r2.done"
printf 'exit 0\ntree %s\nstarted 2002\nseconds 3\nclean-start yes\nclean-end yes\ncommand printf not-a-baseline\n' "$T" >"$EMPTY_WS/reports/check-1-r1.done"
sc find "$EMPTY_WS"
assert_eq "$SC_EXIT|${SC_OUT%%$'\n'*}" "0|hit check-baseline-r2" "no command: the newest baseline record's command is used"
printf 'exit 1\ntree %s\nstarted 2003\nseconds 3\nclean-start yes\nclean-end yes\ncommand printf base-new\n' "$T" >"$EMPTY_WS/reports/check-2-r1.done"
sc find "$EMPTY_WS"
assert_eq "$SC_EXIT" 1 "no command: a later FAIL for that command under another id is a miss"

echo "Command file"
CF="$TEST_ROOT/suite command"
printf '  printf from-file\n\n' >"$CF"
sc prepare "$WS" cf
sc run "$WS" "$SC_OUT" --command-file "$CF"
assert_eq "$SC_EXIT|$(cat "$REPORTS/check-cf-r1.log")|$(sed -n 7p "$REPORTS/check-cf-r1.done")" "0|from-file|command printf from-file" "run accepts --command-file and records the trimmed command"
sc find "$WS" -- 'printf from-file'
assert_eq "$SC_EXIT" 0 "a file-form record is found by the inline form"
printf 'printf inline-first' >"$TEST_ROOT/cf2"
check cf2 'printf inline-first'
sc find "$WS" --command-file "$TEST_ROOT/cf2"
assert_eq "$SC_EXIT" 0 "an inline-form record is found by the file form"
printf 'echo a\necho b\n' >"$TEST_ROOT/two-lines"
sc prepare "$WS" cfbad
BAD="$SC_OUT"
expect_error "a command file with a newline inside is refused" command run "$WS" "$BAD" --command-file "$TEST_ROOT/two-lines"
printf '  \n' >"$TEST_ROOT/blank"
expect_error "an empty command file is refused" command run "$WS" "$BAD" --command-file "$TEST_ROOT/blank"
expect_error "a missing command file is refused" command run "$WS" "$BAD" --command-file "$TEST_ROOT/absent"
expect_error "find with a missing command file is refused" command find "$WS" --command-file "$TEST_ROOT/absent"
expect_error "an inline command with a newline is refused" command run "$WS" "$BAD" -- $'echo a\necho b'
expect_error "an empty inline command is refused" command run "$WS" "$BAD" -- '  '
expect_error "an unquoted command (two words after --) is refused" usage run "$WS" "$BAD" -- echo hi
expect_error "find with two words after -- is refused" usage find "$WS" -- echo hi
expect_error "run with no command is refused" usage run "$WS" "$BAD"
assert_eq "$(find "$REPORTS" -name 'check-cfbad-r1.pid' -o -name 'check-cfbad-r1.done' | wc -l | tr -d ' ')" 0 "refused runs start nothing"

echo "Awkward commands round-trip"
HARD=$(cat <<'EOF'
X="a b" && cd . && ( printf "%s|%s|" "$PWD" 'q"x' ) && test "$X" = "a b" && Y=1 bash -c 'printf "%s" "$Y"'
EOF
)
printf '%s\n' "$HARD" >"$TEST_ROOT/hard"
check hard-inline "$HARD"
assert_eq "$SC_EXIT|$(sed -n 1p "$REPORTS/$NAME.done")|$(cat "$REPORTS/$NAME.log")" "0|exit 0|$REPO|q\"x|1" "quotes, &&, \$PWD, a ( ) group and an assignment run inline"
sc find "$WS" --command-file "$TEST_ROOT/hard"
assert_eq "$SC_EXIT|${SC_OUT%%$'\n'*}" "0|hit $NAME" "and are found again by the file form"
sc prepare "$WS" hard-file
HNAME="$SC_OUT"
sc run "$WS" "$HNAME" --command-file "$TEST_ROOT/hard"
assert_eq "$(sed -n 1p "$REPORTS/$HNAME.done")|$(cat "$REPORTS/$HNAME.log")" "exit 0|$REPO|q\"x|1" "the same command runs from a file"
sc find "$WS" -- "$HARD"
assert_eq "$SC_EXIT|${SC_OUT%%$'\n'*}" "0|hit $HNAME" "and is found again by the inline form (the newest record)"

echo "mode"
done_file check-m-r1 0 "$T" 3000 180 yes yes 'x'
done_file check-m-r2 0 "$T" 3001 181 yes yes 'x'
done_file check-m-r3 1 "$T" 3002 500 yes yes 'x'
sc mode "$WS" check-m-r1
assert_eq "$SC_EXIT|$SC_OUT" "0|fast measured 180s, threshold 180s" "180 seconds is fast (the threshold itself), and mode prints the default threshold"
sc mode "$WS" check-m-r2
assert_eq "$SC_EXIT|$SC_OUT" "0|slow measured 181s, threshold 180s" "181 seconds is slow"
export FABLEPOWERS_SUITE_THRESHOLD_SECONDS=181
sc mode "$WS" check-m-r2
assert_eq "$SC_OUT" "fast measured 181s, threshold 181s" "the environment variable raises the threshold, and mode prints it"
FABLEPOWERS_SUITE_THRESHOLD_SECONDS=179
sc mode "$WS" check-m-r1
assert_eq "$SC_OUT" "slow measured 180s, threshold 179s" "the environment variable lowers the threshold"
for bad in abc 1.5 0 -3 ''; do
  FABLEPOWERS_SUITE_THRESHOLD_SECONDS="$bad"
  expect_error "threshold '$bad' is refused" threshold mode "$WS" check-m-r1
done
FABLEPOWERS_SUITE_THRESHOLD_SECONDS=''
sc mode "$WS" check-m-r1
assert_eq "$SC_EXIT|$SC_OUT" "2|" "set but empty, the variable is an error: no mode, no threshold printed"
unset FABLEPOWERS_SUITE_THRESHOLD_SECONDS
expect_error "a failed record has no mode" record mode "$WS" check-m-r3
expect_error "a missing record has no mode" record mode "$WS" check-m-r9

echo "threshold"
sc threshold
assert_eq "$SC_EXIT|$SC_OUT" "0|threshold 180s" "with no variable, threshold prints the default, 180 seconds"
FABLEPOWERS_SUITE_THRESHOLD_SECONDS=7 sc threshold
assert_eq "$SC_EXIT|$SC_OUT" "0|threshold 7s" "with the variable set, threshold prints its value"
for bad in abc 0 ''; do
  FABLEPOWERS_SUITE_THRESHOLD_SECONDS="$bad"
  export FABLEPOWERS_SUITE_THRESHOLD_SECONDS
  expect_error "threshold with the variable '$bad' is an error" threshold threshold
  assert_eq "$SC_OUT" "" "and prints no threshold"
done
unset FABLEPOWERS_SUITE_THRESHOLD_SECONDS
expect_error "threshold takes no arguments" usage threshold "$WS"

echo "Outside a git repository"
SC_DIR="$TEST_ROOT/norepo"
sc prepare "$WS" outside
expect_error "run outside a repository exits 2" git run "$WS" "$SC_OUT" -- 'true'
expect_error "find outside a repository exits 2" git find "$WS" -- 'true'
case "$SC_ERR" in
  *"is not inside a git work tree"*) pass "the message says the directory is not in a git work tree" ;;
  *) fail "the message says the directory is not in a git work tree (got: $SC_ERR)" ;;
esac
unset SC_DIR

echo "Usage"
expect_error "no subcommand" usage
expect_error "an unknown subcommand" usage frob "$WS"
expect_error "status with no run name" usage status "$WS"

echo
if [ "$FAILURES" -eq 0 ]; then
  echo "All suite-check tests passed."
else
  echo "$FAILURES suite-check test(s) failed."
fi
exit "$FAILURES"
