"""Offline tests of the A/B driver (tests/evals/lib/abdriver.py, tests/evals/run-ab.sh).

Every repository here is a temporary one; the real claude and the real
run-eval.sh are never run: CLAUDE_BIN and AB_RUNNER point at stubs.
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


def scrub_git_env():
    """Drop every variable that points git at another repository (a caller's GIT_DIR, as a git
    hook exports it): this module's git calls, and the tools it runs, then stay in their temp
    repositories whoever starts it, test-ab.sh or a direct run."""
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
THIS_REPO = os.path.dirname(os.path.dirname(EVALS))
DRIVER = os.path.join(EVALS, "lib", "abdriver.py")
WRAPPER = os.path.join(EVALS, "run-ab.sh")

sys.path.insert(0, os.path.join(EVALS, "lib"))
import abdriver  # noqa: E402

FIXTURES = ["ab-reuse", "ab-stdlib", "ab-scope", "ab-control"]
GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
VERSION = "9.9.9 (Claude Code)"
LINE_RE = re.compile(r"^(ab-[a-z]+) (baseline|candidate) s([0-9]+)-a([0-9]+)$")
HIDDEN_TEXT = "HIDDEN-CHECK-7c1e: assert dedupe() is minimal\n"
REF_TEXT = "REFERENCE-SOLUTION-93ab: def dedupe(): pass\n"
# The checkout's (uncommitted) candidate seat: the base's "seat v1\n" plus an added line.
CAND_SEAT = "seat v1\nseat v3 working tree\n"
# The variables the stub runner reads, handed through the driver's allow-listed environment.
STUB_PASS = "STUB_LOG,STUB_VALID,STUB_COST,STUB_TAMPER"

STUB_RUNNER = r"""#!/usr/bin/env bash
set -euo pipefail
{
  printf 'RUN %s\n' "$1"
  for v in EVAL_ARM EVAL_SLOT EVAL_ATTEMPT EVAL_OUT EVAL_PLUGIN_DIR EVAL_MAX_BUDGET EVAL_CLAUDE_VERSION; do
    printf '%s=%s\n' "$v" "${!v-<unset>}"
  done
  printf 'CWD=%s\n' "$(pwd)"
} >> "$STUB_LOG"
printf '{"valid": %s, "cost_usd": %s}\n' "${STUB_VALID:-true}" "${STUB_COST:-0.5}" > "$EVAL_OUT/metrics.json"
if [ -n "${STUB_TAMPER:-}" ]; then  # a session that edits both arms alike
  for a in baseline candidate; do printf 'edited\n' >> "$(dirname "$EVAL_PLUGIN_DIR")/$a/README.md"; done
fi
exit 7
"""


def expected_order(runs=3):
    out = []
    for slot in range(1, runs + 1):
        for i, fx in enumerate(FIXTURES):
            arms = ["baseline", "candidate"] if (slot + i) % 2 == 0 else ["candidate", "baseline"]
            out += ["%s %s s%d-a1" % (fx, arm, slot) for arm in arms]
    return out


def git(cwd, *args):
    env = dict(os.environ, **GIT_ENV)
    return subprocess.run(["git"] + list(args), cwd=cwd, env=env, check=True, universal_newlines=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read(path):
    with open(path) as f:
        return f.read()


class DriverCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="abdriver-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "repo")
        self.results = os.path.join(self.tmp, "results")
        self.arms = self.results + "-arms"
        self.log = os.path.join(self.tmp, "runner.log")
        self.claude = os.path.join(self.tmp, "claude")
        self.set_version(VERSION)
        self.runner = os.path.join(self.tmp, "runner.sh")
        write(self.runner, STUB_RUNNER)

    def set_version(self, v):
        write(self.claude, "#!/bin/sh\necho '%s'\n" % v)
        os.chmod(self.claude, 0o755)

    def make_repo(self, answers=False, seat="seat v1\n", cand=CAND_SEAT):
        """A on main = origin/main; B on the branch (the seat changed); local main moved past B.

        With answers, A also holds what an arm must never carry: a fixture's hidden check and
        reference, and docs/ describing them (main once the fixtures are merged)."""
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "T")
        git(self.repo, "config", "user.email", "t@example.invalid")
        write(os.path.join(self.repo, "agents", "implementer.md"), seat)
        write(os.path.join(self.repo, "README.md"), "readme\n")
        write(os.path.join(self.repo, "skills", "x", "SKILL.md"), "skill\n")
        write(os.path.join(self.repo, "tests", "evals", "fixtures", "eval9", "check.py"), "pass\n")
        if answers:
            fx = os.path.join(self.repo, "tests", "evals", "fixtures", "ab-x")
            write(os.path.join(fx, "hidden", "test_hidden.py"), HIDDEN_TEXT)
            write(os.path.join(fx, "refs", "minimal", "dedupe.py"), REF_TEXT)
            write(os.path.join(self.repo, "docs", "rationale.md"), "the trap is " + REF_TEXT)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "A")
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.base)
        git(self.repo, "checkout", "-qb", "feature")
        write(os.path.join(self.repo, "agents", "implementer.md"), "seat v2\n")
        git(self.repo, "commit", "-qam", "B")
        self.b = git(self.repo, "rev-parse", "HEAD")
        tree = git(self.repo, "rev-parse", "HEAD^{tree}")
        d = git(self.repo, "commit-tree", tree, "-p", self.b, "-m", "D")
        git(self.repo, "update-ref", "refs/heads/main", d)
        # The candidate takes the working-tree copy, uncommitted.
        write(os.path.join(self.repo, "agents", "implementer.md"), cand)

    def drive(self, *args, results=None, wrapper=False, cwd=None, base_env=None, **env_extra):
        env = dict(os.environ if base_env is None else base_env, **GIT_ENV)
        env.update(CLAUDE_BIN=self.claude, AB_RUNNER=self.runner, STUB_LOG=self.log, AB_PASS_ENV=STUB_PASS)
        env.update(env_extra)
        argv = [results or self.results, "--repo", self.repo] + list(args)
        cmd = (["bash", WRAPPER] if wrapper else [sys.executable, "-I", DRIVER]) + argv
        p = subprocess.run(cmd, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
        return p.returncode, p.stdout, p.stderr

    def run_lines(self, out):
        return [ln for ln in out.splitlines() if LINE_RE.match(ln)]

    def runner_calls(self):
        if not os.path.exists(self.log):
            return []
        calls = []
        for ln in read(self.log).splitlines():
            if ln.startswith("RUN "):
                calls.append({"fixture": ln[4:]})
            else:
                k, _, v = ln.partition("=")
                calls[-1][k] = v
        return calls

    def put_attempt(self, fixture, arm, slot, attempt, metrics=None, raw=None):
        d = os.path.join(self.results, fixture, arm, "s%d-a%d" % (slot, attempt))
        os.makedirs(d)
        if raw is not None:
            write(os.path.join(d, "metrics.json"), raw)
        elif metrics is not None:
            write(os.path.join(d, "metrics.json"), json.dumps(metrics))
        return d


class DryRun(DriverCase):
    def test_fresh_dry_run_lists_24_runs_in_order_and_writes_nothing(self):
        self.make_repo()
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), expected_order())
        self.assertEqual(len(self.run_lines(out)), 24)
        self.assertEqual(self.run_lines(out)[:4], ["ab-reuse candidate s1-a1", "ab-reuse baseline s1-a1",
                                                   "ab-stdlib baseline s1-a1", "ab-stdlib candidate s1-a1"])
        self.assertIn("base commit: %s" % self.base, out)
        self.assertIn("owed: 24 run(s); 21 of them fit under the cost limit", out)
        self.assertIn("spent: $0.00", out)
        self.assertFalse(os.path.exists(self.results))
        self.assertFalse(os.path.exists(self.arms))
        self.assertEqual(self.runner_calls(), [])

    def test_wrapper_passes_arguments_through(self):
        self.make_repo()
        rc, out, err = self.drive("--dry-run", "--max-runs", "3", wrapper=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), expected_order()[:3])
        self.assertIn("owed: 24 run(s); 21 of them fit under the cost limit", out)
        self.assertIn("listed: the first 3 (--max-runs)", out)

    def test_max_runs_caps_the_listing_not_the_owed_count(self):
        self.make_repo()
        rc, out, err = self.drive("--dry-run", "--max-runs", "3")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.run_lines(out)), 3)
        self.assertIn("owed: 24 run(s);", out)
        self.assertNotIn("owed: 3 run(s)", out)
        rc, out, err = self.drive("--dry-run")  # no cap: everything is listed, no listed line
        self.assertEqual(len(self.run_lines(out)), 24)
        self.assertNotIn("listed:", out)

    def test_a_finished_experiment_past_the_limit_is_not_called_incomplete(self):
        self.make_repo()
        for line in expected_order():  # 24 valid runs at $1.70: $40.80 spent, nothing owed
            fx, arm, sa = line.split()
            self.put_attempt(fx, arm, int(sa[1]), 1, {"valid": True, "cost_usd": 1.7})
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), [])
        self.assertIn("owed: 0 run(s); 0 of them fit", out)
        self.assertIn("spent: $40.80", out)
        self.assertNotIn("INCOMPLETE", out)

    def test_dry_run_lists_only_what_is_owed(self):
        self.make_repo()
        self.put_attempt("ab-reuse", "baseline", 1, 1, {"valid": True, "cost_usd": 1})
        self.put_attempt("ab-reuse", "candidate", 1, 1, {"valid": False, "cost_usd": 1})
        self.put_attempt("ab-stdlib", "baseline", 1, 1, raw='{"valid": tr')  # truncated
        self.put_attempt("ab-stdlib", "candidate", 1, 1, {"valid": False})
        self.put_attempt("ab-stdlib", "candidate", 1, 2, raw="[1, 2]")  # not an object
        self.put_attempt("ab-scope", "candidate", 1, 1, {"cost_usd": 1})  # lacks valid
        self.put_attempt("ab-scope", "candidate", 1, 2, {"valid": True})
        self.put_attempt("ab-control", "baseline", 2, 1, raw="[1]")  # not an object, first attempt
        self.put_attempt("ab-control", "candidate", 2, 1, {"cost_usd": 1})  # lacks valid, first attempt
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        want = expected_order()
        want[want.index("ab-reuse candidate s1-a1")] = "ab-reuse candidate s1-a2"
        want.remove("ab-reuse baseline s1-a1")
        want[want.index("ab-stdlib baseline s1-a1")] = "ab-stdlib baseline s1-a2"
        want.remove("ab-stdlib candidate s1-a1")
        want.remove("ab-scope candidate s1-a1")
        want[want.index("ab-control baseline s2-a1")] = "ab-control baseline s2-a2"
        want[want.index("ab-control candidate s2-a1")] = "ab-control candidate s2-a2"
        self.assertEqual(self.run_lines(out), want)
        self.assertFalse(any(ln.endswith("-a3") for ln in out.splitlines()))
        # 1 + 1 + 2 (truncated) + 2 (no cost) + 2 (list) + 2 (lacks valid) + 2 (no cost)
        # + 2 (list) + 2 (lacks valid, its cost_usd unused) = 16
        self.assertIn("spent: $16.00", out)

    def test_budget_exactly_at_the_limit_still_lists_runs(self):
        self.make_repo()
        for i in range(20):  # 20 attempt directories without metrics: $2 each, $40
            fx, arm = FIXTURES[i % 4], ("baseline", "candidate")[(i // 4) % 2]
            slot, attempt = 1 + (i // 8) % 3, 1 + i // 16
            self.put_attempt(fx, arm, slot, attempt)
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("spent: $40.00", out)
        self.assertNotIn("INCOMPLETE", out)
        self.assertTrue(self.run_lines(out))

    def test_budget_past_the_limit_lists_the_owed_runs_says_none_fit_and_incomplete(self):
        self.make_repo()
        for i in range(20):
            fx, arm = FIXTURES[i % 4], ("baseline", "candidate")[(i // 4) % 2]
            slot, attempt = 1 + (i // 8) % 3, 1 + i // 16
            self.put_attempt(fx, arm, slot, attempt)
        self.put_attempt("ab-control", "candidate", 3, 1, {"valid": True, "cost_usd": 0.01})
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.run_lines(out)), 23)
        self.assertIn("owed: 23 run(s); 0 of them fit under the cost limit", out)
        self.assertIn("INCOMPLETE for budget", out)
        self.assertIn("spent: $40.01", out)

    def test_dry_run_says_how_many_owed_runs_fit_under_the_limit(self):
        self.make_repo()
        owed = expected_order()[:5]
        for line in expected_order()[5:]:  # 19 valid runs at $2: $38 spent, room for two capped runs
            fx, arm, sa = line.split()
            self.put_attempt(fx, arm, int(sa[1]), 1, {"valid": True, "cost_usd": 2})
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), owed)
        self.assertIn("owed: 5 run(s); 2 of them fit under the cost limit", out)
        self.assertNotIn("INCOMPLETE", out)
        self.assertNotIn("would start", out)
        self.assertIn("spent: $38.00", out)

    def test_dry_run_reads_an_experiment_recorded_before_the_arm_pins(self):
        self.make_repo()
        os.makedirs(self.results)
        write(os.path.join(self.results, "experiment.json"),
              json.dumps({"base_commit": self.base, "claude_version": VERSION, "cap_usd": 45,
                          "reserve_usd": 3, "run_cap_usd": 2}))
        self.put_attempt("ab-reuse", "candidate", 1, 1, {"valid": True, "cost_usd": 1})
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(err, "")
        self.assertEqual(self.run_lines(out), expected_order()[1:])
        self.assertIn("base commit: %s (recorded)" % self.base, out)
        self.assertIn("spent: $1.00", out)
        # No stored copy: a rebuilt candidate would come from this checkout's seat, as printed.
        self.assertIn("candidate seat: this checkout's agents/implementer.md\n", out)


class BaseAndVersion(DriverCase):
    def test_base_is_recorded_once_and_resume_checks_it(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        exp = json.loads(read(os.path.join(self.results, "experiment.json")))
        self.assertEqual(exp, {"base_commit": self.base, "claude_version": VERSION, "cap_usd": 45,
                               "reserve_usd": 3, "run_cap_usd": 2,
                               "seat_sha256": hashlib.sha256(CAND_SEAT.encode()).hexdigest(),
                               "baseline_tree_sha256": abdriver.tree_digest(os.path.join(self.arms, "baseline")),
                               "seat_copy": "candidate-seat.md", "seat_model": None, "runs": 3,
                               "candidate_seat": None})
        self.assertEqual(read(os.path.join(self.results, "candidate-seat.md")), CAND_SEAT)
        self.assertIn("base commit: %s" % self.base, out)
        self.assertEqual(read(os.path.join(self.arms, "baseline", "README.md")), "readme\n")
        self.assertEqual(read(os.path.join(self.arms, "candidate", "agents", "implementer.md")),
                         CAND_SEAT)
        self.assertEqual(read(os.path.join(self.arms, "baseline", "agents", "implementer.md")),
                         "seat v1\n")
        self.assertEqual(len(self.runner_calls()), 1)

        # Move main and origin/main; the resume keeps the recorded base and runs.
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.b)
        git(self.repo, "update-ref", "refs/heads/main", self.b)
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertIn("base commit: %s (recorded)" % self.base, out)
        self.assertEqual(json.loads(read(os.path.join(self.results, "experiment.json")))["base_commit"],
                         self.base)
        self.assertEqual(len(self.runner_calls()), 2)

        # --base that does not give the recorded base refuses.
        rc, out, err = self.drive("--max-runs", "1", "--base", "main")
        self.assertEqual(rc, 1)
        self.assertIn("refused", err)
        self.assertEqual(len(self.runner_calls()), 2)

        # A different Claude Code version refuses, in dry mode too.
        self.set_version("10.0.0 (Claude Code)")
        for extra in ((), ("--dry-run",)):
            rc, out, err = self.drive("--max-runs", "1", *extra)
            self.assertEqual(rc, 1)
            self.assertIn("version", err)
        self.assertEqual(len(self.runner_calls()), 2)

    def test_dry_run_with_stale_base_flag_refuses(self):
        self.make_repo()
        os.makedirs(self.results)
        write(os.path.join(self.results, "experiment.json"),
              json.dumps({"base_commit": self.b, "claude_version": VERSION}))
        rc, out, err = self.drive("--dry-run", "--base", "origin/main")
        self.assertEqual(rc, 1)
        self.assertIn("recorded base", err)
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("base commit: %s (recorded)" % self.b, out)

    def test_fresh_base_flag_is_merge_base_with_that_ref(self):
        self.make_repo(cand="seat v2\nadded\n")  # B's seat plus a line, as the dry run now checks
        rc, out, err = self.drive("--dry-run", "--base", "main")
        self.assertEqual(rc, 0, err)
        self.assertIn("base commit: %s" % self.b, out)


class ArmCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="abarms-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.a = os.path.join(self.tmp, "baseline")
        self.b = os.path.join(self.tmp, "candidate")
        for d in (self.a, self.b):
            write(os.path.join(d, "agents", "implementer.md"), "seat\n")
            write(os.path.join(d, "agents", "reviewer.md"), "reviewer\n")
            write(os.path.join(d, "skills", "x", "SKILL.md"), "skill\n")
        write(os.path.join(self.b, "agents", "implementer.md"), "seat plus paragraph\n")

    def test_arms_differing_only_in_the_seat_pass(self):
        self.assertEqual(abdriver.check_arms(self.a, self.b), [])

    def test_a_second_differing_file_refuses(self):
        write(os.path.join(self.b, "agents", "reviewer.md"), "reviewer changed\n")
        problems = abdriver.check_arms(self.a, self.b)
        self.assertEqual(len(problems), 1)
        self.assertIn("agents/reviewer.md", problems[0])

    def test_a_file_in_one_arm_only_refuses(self):
        write(os.path.join(self.a, "notes.txt"), "untracked\n")
        problems = abdriver.check_arms(self.a, self.b)
        self.assertTrue(problems)
        self.assertIn("notes.txt", problems[0])

    def test_a_nested_git_entry_counts(self):
        write(os.path.join(self.a, "sub", ".git"), "x\n")
        self.assertTrue(abdriver.check_arms(self.a, self.b))

    def test_seat_not_differing_refuses(self):
        write(os.path.join(self.b, "agents", "implementer.md"), "seat\n")
        problems = abdriver.check_arms(self.a, self.b)
        self.assertEqual(len(problems), 1)
        self.assertIn("does not differ", problems[0])

    def test_a_top_level_git_tests_or_docs_entry_refuses(self):
        """In both arms alike, so only the entry rule can see it; a file or a directory alike."""
        for name in (".git", "tests", "docs"):
            for kind in ("dir", "file"):
                with self.subTest(name=name, kind=kind):
                    for d in (self.a, self.b):
                        p = os.path.join(d, name)
                        if kind == "dir":
                            write(os.path.join(p, "x"), "x\n")
                        else:
                            write(p, "gitdir: /somewhere\n")
                    problems = abdriver.check_arms(self.a, self.b)
                    self.assertEqual(problems, ["the baseline arm holds %s" % name,
                                                "the candidate arm holds %s" % name])
                    for d in (self.a, self.b):
                        p = os.path.join(d, name)
                        shutil.rmtree(p) if kind == "dir" else os.remove(p)
        self.assertEqual(abdriver.check_arms(self.a, self.b), [])

    def test_a_top_level_entry_in_one_arm_only_refuses(self):
        os.makedirs(os.path.join(self.b, ".git", "objects"))
        problems = abdriver.check_arms(self.a, self.b)
        self.assertIn("the candidate arm holds .git", problems)
        self.assertNotIn("the baseline arm holds .git", problems)

    def test_tests_or_docs_below_the_top_level_pass(self):
        for d in (self.a, self.b):
            write(os.path.join(d, "skills", "x", "tests", "t.md"), "t\n")
            write(os.path.join(d, "skills", "x", "docs", "d.md"), "d\n")
        self.assertEqual(abdriver.check_arms(self.a, self.b), [])


class Running(DriverCase):
    def test_runs_get_the_contract_environment_and_layout(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "2")
        self.assertEqual(rc, 0, err)
        calls = self.runner_calls()
        self.assertEqual(len(calls), 2)
        want = expected_order()[:2]
        for call, line in zip(calls, want):
            fx, arm, sa = line.split()
            slot, attempt = sa[1], sa[-1]
            self.assertEqual(call, {
                "fixture": fx, "EVAL_ARM": arm, "EVAL_SLOT": slot, "EVAL_ATTEMPT": attempt,
                "EVAL_OUT": os.path.join(self.results, fx, arm, sa),
                "EVAL_PLUGIN_DIR": os.path.join(self.arms, arm), "EVAL_MAX_BUDGET": "2",
                "EVAL_CLAUDE_VERSION": VERSION, "CWD": "/",
            })
            self.assertTrue(os.path.isfile(os.path.join(self.results, fx, arm, sa, "metrics.json")))
        self.assertIn("spent: $1.00", out)
        self.assertIn("candidate arm: %s" % os.path.join(self.arms, "candidate"), out)
        self.assertIn("ab-compare.py %s" % self.results, out)
        # Runs are still owed, so no clean-up line: the arms are needed to resume.
        self.assertEqual([ln for ln in out.splitlines() if ln.startswith("clean up:")], [])
        # The next invocation resumes where this one stopped.
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(self.run_lines(out), expected_order()[2:])

    def test_the_runner_starts_outside_the_checkout(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        calls = self.runner_calls()
        self.assertEqual(len(calls), 1)
        cwd = os.path.realpath(calls[0]["CWD"])
        for checkout in (self.repo, THIS_REPO):
            inside = os.path.relpath(cwd, os.path.realpath(checkout))
            self.assertTrue(inside == ".." or inside.startswith(".." + os.sep), (cwd, checkout))
        self.assertEqual(cwd, "/")

    def test_the_clean_up_line_comes_only_once_no_run_is_owed(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "23")
        self.assertEqual(rc, 0, err)
        self.assertIn("stopped after 23 run(s)", out)
        self.assertNotIn("clean up:", out)
        rc, out, err = self.drive()
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 24)
        cleanup = [ln for ln in out.splitlines() if ln.startswith("clean up:")]
        self.assertEqual(cleanup, ["clean up: rm -rf -- %s" % self.arms])
        self.assertNotIn("git", cleanup[0].replace(self.arms, ""))

    def test_an_invalid_first_attempt_gets_its_second_right_away(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "3", STUB_VALID="false")
        self.assertEqual(rc, 0, err)
        got = [(c["fixture"], c["EVAL_ARM"], c["EVAL_SLOT"], c["EVAL_ATTEMPT"]) for c in self.runner_calls()]
        self.assertEqual(got, [("ab-reuse", "candidate", "1", "1"), ("ab-reuse", "candidate", "1", "2"),
                               ("ab-reuse", "baseline", "1", "1")])

    def test_an_exhausted_slot_does_not_stop_the_implementer_kind_which_refuses_accept_incomplete(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "2", STUB_VALID="false")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 2)
        rc, out, err = self.drive("--max-runs", "1", STUB_VALID="false")
        self.assertEqual(rc, 0, err)
        self.assertIn("exhausted: ab-reuse candidate s1 has two invalid attempts", out)
        self.assertNotIn("used both attempts", out)
        got = [(c["fixture"], c["EVAL_ARM"], c["EVAL_SLOT"], c["EVAL_ATTEMPT"]) for c in self.runner_calls()]
        self.assertEqual(got[2], ("ab-reuse", "baseline", "1", "1"))
        for extra in (("--dry-run",), ()):
            rc, out, err = self.drive("--accept-incomplete", *extra)
            self.assertEqual(rc, 2, out + err)
            self.assertIn("--accept-incomplete is not taken by the implementer kind", err)
        self.assertEqual(len(self.runner_calls()), 3)

    def test_runs_stop_at_the_budget(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "30", STUB_COST="10.5")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 4)  # $42 recorded; a fifth could pass $42
        self.assertIn("INCOMPLETE for budget", out)
        # Runs are still owed, but none can ever fit again: the arms are no longer needed.
        cleanup = [ln for ln in out.splitlines() if ln.startswith("clean up:")]
        self.assertEqual(cleanup, ["clean up: rm -rf -- %s" % self.arms])
        rc, out, err = self.drive("--max-runs", "30", STUB_COST="10.5")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 4)
        self.assertIn("INCOMPLETE for budget", out)
        self.assertEqual([ln for ln in out.splitlines() if ln.startswith("clean up:")], cleanup)

    def test_a_relative_runner_path_is_resolved_before_the_runner_starts_from_root(self):
        self.make_repo()
        rel = os.path.relpath(self.runner, self.tmp)
        self.assertFalse(os.path.isabs(rel))
        rc, out, err = self.drive("--max-runs", "1", cwd=self.tmp, AB_RUNNER=rel)
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 1)
        self.assertIn("runner exit status 7; valid", out)

    def test_an_unclean_arm_refuses_before_running(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        write(os.path.join(self.arms, "baseline", "stray.txt"), "x\n")
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1)
        self.assertIn("stray.txt", err)
        self.assertEqual(len(self.runner_calls()), 1)

    def test_a_base_holding_fixture_answers_and_docs_starts(self):
        self.make_repo(answers=True)
        rc, out, err = self.drive("--max-runs", "2")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 2)
        for arm in ("baseline", "candidate"):
            self.assertTrue(os.path.isfile(os.path.join(self.arms, arm, "skills", "x", "SKILL.md")), arm)

    def test_arms_are_plain_exports_without_git_tests_or_docs(self):
        self.make_repo(answers=True)
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        env = dict(os.environ, **GIT_ENV)
        env.pop("GIT_DIR", None)
        env.pop("GIT_WORK_TREE", None)
        for arm in ("baseline", "candidate"):
            root = os.path.join(self.arms, arm)
            self.assertEqual(sorted(os.listdir(root)), ["README.md", "agents", "skills"], arm)
            p = subprocess.run(["git", "-C", root, "rev-parse", "--git-dir"], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
            self.assertNotEqual(p.returncode, 0, (arm, p.stdout))
            self.assertIn("not a git repository", p.stderr)
            for dirpath, dirnames, filenames in os.walk(root):
                self.assertNotIn(".git", dirnames + filenames, dirpath)
                for n in filenames:
                    text = read(os.path.join(dirpath, n))
                    self.assertNotIn("HIDDEN-CHECK-7c1e", text, n)
                    self.assertNotIn("REFERENCE-SOLUTION-93ab", text, n)
        self.assertEqual(read(os.path.join(self.arms, "baseline", "agents", "implementer.md")), "seat v1\n")
        self.assertEqual(read(os.path.join(self.arms, "candidate", "agents", "implementer.md")),
                         CAND_SEAT)

    def test_an_arm_given_a_git_tests_or_docs_entry_refuses(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        for name in (".git", "tests", "docs"):
            with self.subTest(name=name):
                p = os.path.join(self.arms, "candidate", name)
                os.makedirs(p)
                rc, out, err = self.drive("--max-runs", "1")
                self.assertEqual(rc, 1)
                self.assertIn("the candidate arm holds %s" % name, err)
                os.rmdir(p)
        self.assertEqual(self.runner_calls(), [])

    def test_a_baseline_arm_altered_after_the_first_start_refuses(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        for arm in ("baseline", "candidate"):  # alike and the same size: only the digest can tell
            write(os.path.join(self.arms, arm, "README.md"), "README\n")
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1)
        self.assertIn("baseline", err)
        self.assertIn("README.md", err)
        self.assertEqual(self.runner_calls(), [])

    def test_a_missing_arm_is_rebuilt(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        for arm in ("candidate", "baseline"):
            shutil.rmtree(os.path.join(self.arms, arm))
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 1)
        self.assertEqual(read(os.path.join(self.arms, "candidate", "agents", "implementer.md")),
                         CAND_SEAT)
        self.assertEqual(read(os.path.join(self.arms, "baseline", "agents", "implementer.md")), "seat v1\n")

    def test_an_arm_changed_during_a_run_stops_the_next_one(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "3", STUB_TAMPER="1")
        self.assertEqual(rc, 1)
        self.assertIn("README.md", err)
        self.assertEqual(len(self.runner_calls()), 1)

    def test_a_rebuilt_baseline_that_misses_the_recorded_digest_refuses_and_is_removed(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        exp_path = os.path.join(self.results, "experiment.json")
        exp = json.loads(read(exp_path))
        exp["baseline_tree_sha256"] = "0" * 64
        write(exp_path, json.dumps(exp))
        shutil.rmtree(os.path.join(self.arms, "baseline"))
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1)
        self.assertIn("not the recorded %s" % ("0" * 64), err)
        self.assertIn("a fresh export of the base does not match", err)
        self.assertFalse(os.path.exists(os.path.join(self.arms, "baseline")))
        self.assertEqual(sorted(os.listdir(self.arms)), ["candidate"])
        self.assertEqual(self.runner_calls(), [])

    def test_removed_arms_are_rebuilt_from_the_stored_seat_whatever_the_checkout_says(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        shutil.rmtree(self.arms)
        write(os.path.join(self.repo, "agents", "implementer.md"), "seat v4 reworded\n")
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertEqual(read(os.path.join(self.arms, "candidate", "agents", "implementer.md")),
                         CAND_SEAT)
        self.assertEqual(read(os.path.join(self.arms, "baseline", "agents", "implementer.md")), "seat v1\n")
        self.assertEqual(len(self.runner_calls()), 2)

    def test_an_altered_stored_seat_refuses_the_resume(self):
        for how in ("altered", "removed"):
            with self.subTest(how=how):
                if os.path.exists(self.tmp):
                    shutil.rmtree(self.tmp)
                os.makedirs(self.tmp)
                write(self.runner, STUB_RUNNER)
                self.set_version(VERSION)
                self.make_repo()
                rc, out, err = self.drive("--max-runs", "0")
                self.assertEqual(rc, 0, err)
                copy = os.path.join(self.results, "candidate-seat.md")
                if how == "altered":
                    write(copy, "seat v3 working tree, edited\n")
                else:
                    os.remove(copy)
                for remove_candidate in (False, True):
                    if remove_candidate:
                        shutil.rmtree(os.path.join(self.arms, "candidate"))
                    rc, out, err = self.drive("--max-runs", "1")
                    self.assertEqual(rc, 1, out)
                    self.assertIn("candidate-seat.md", err)
                    self.assertNotIn("built arm", out)
                self.assertEqual(self.runner_calls(), [])

    def test_an_experiment_naming_another_seat_copy_refuses_the_resume(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        exp_path = os.path.join(self.results, "experiment.json")
        exp = json.loads(read(exp_path))
        exp["seat_copy"] = "other-seat.md"
        write(exp_path, json.dumps(exp))
        write(os.path.join(self.results, "other-seat.md"), CAND_SEAT)
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1, out)
        self.assertIn("records the seat copy as 'other-seat.md'", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(self.runner_calls(), [])

    def test_an_older_experiment_without_a_stored_seat_and_a_changed_seat_refuses(self):
        """Results recorded before the stored copy keep the earlier rule: the checkout's seat must match."""
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        exp_path = os.path.join(self.results, "experiment.json")
        exp = json.loads(read(exp_path))
        del exp["seat_copy"]
        write(exp_path, json.dumps(exp))
        os.remove(os.path.join(self.results, "candidate-seat.md"))
        shutil.rmtree(os.path.join(self.arms, "candidate"))
        write(os.path.join(self.repo, "agents", "implementer.md"), "seat v4 reworded\n")
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1)
        self.assertIn("the candidate arm is missing", err)
        self.assertIn("agents/implementer.md", err)
        self.assertIn("sha256", err)
        self.assertNotIn("built arm", out)
        self.assertEqual(self.runner_calls(), [])
        for dirpath, _, filenames in os.walk(self.arms):
            for n in filenames:
                self.assertNotIn("seat v4", read(os.path.join(dirpath, n)), os.path.join(dirpath, n))
        self.assertEqual(sorted(os.listdir(self.arms)), ["baseline"])
        # With the checkout's seat restored, the older experiment's candidate is rebuilt.
        write(os.path.join(self.repo, "agents", "implementer.md"), CAND_SEAT)
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 1)

    def test_an_existing_candidate_with_another_seat_refuses(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        write(os.path.join(self.arms, "candidate", "agents", "implementer.md"), "seat v4 reworded\n")
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1)
        self.assertIn("candidate", err)
        self.assertIn("sha256", err)
        self.assertEqual(self.runner_calls(), [])

    def test_first_start_refused_by_the_arm_check_leaves_nothing(self):
        self.make_repo()
        write(os.path.join(self.repo, "agents", "implementer.md"), "seat v1\n")  # the base's own seat
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1)
        self.assertIn("does not differ", err)
        self.assertFalse(os.path.exists(os.path.join(self.results, "experiment.json")))
        self.assertFalse(os.path.exists(self.results))
        self.assertFalse(os.path.exists(self.arms))
        self.assertEqual(self.runner_calls(), [])

    def test_first_start_with_an_existing_arm_refuses_and_keeps_it(self):
        self.make_repo()
        marker = os.path.join(self.arms, "baseline", "marker.txt")
        write(marker, "the user's own arm\n")
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1, out)
        self.assertIn("exists but no experiment.json records it", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(read(marker), "the user's own arm\n")
        self.assertEqual(sorted(os.listdir(self.arms)), ["baseline"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.arms, "baseline"))), ["marker.txt"])
        self.assertFalse(os.path.exists(self.results))
        self.assertEqual(self.runner_calls(), [])

    def test_resuming_an_experiment_recorded_before_the_arm_pins_refuses(self):
        self.make_repo()
        os.makedirs(self.results)
        write(os.path.join(self.results, "experiment.json"),
              json.dumps({"base_commit": self.base, "claude_version": VERSION}))
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1)
        self.assertIn("seat_sha256", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(self.runner_calls(), [])
        self.assertFalse(os.path.exists(self.arms))


class SessionLaunch(unittest.TestCase):
    """run-eval.sh's launch of claude, on a copy of the script beside a minimal fixture.

    The stand-in claude dumps its environment; no session runs and nothing is billed."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ablaunch-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        evals = os.path.join(self.tmp, "repo", "tests", "evals")
        self.script = os.path.join(evals, "run-eval.sh")
        os.makedirs(evals)
        shutil.copyfile(os.path.join(EVALS, "run-eval.sh"), self.script)
        fx = os.path.join(evals, "fixtures", "envprobe")
        write(os.path.join(fx, "prompt.txt"), "do nothing\n")
        write(os.path.join(fx, "check.py"), "print('check: ok')\n")
        write(os.path.join(fx, "seed", "README.md"), "seed\n")
        # A progress file for run-eval.sh to capture (no real fixture's seed has one; a session makes it).
        write(os.path.join(fx, "seed", ".fablepowers", "demo", "progress.md"), "progress\n")
        self.fx = fx
        write(os.path.join(fx, "post.sh"),
              'printf \'%s\\n\' "${EVAL_ARM-<unset>}" > "$OUT/post-eval-arm.txt"\n')
        self.plugin = os.path.join(self.tmp, "plugin")
        write(os.path.join(self.plugin, ".claude-plugin", "plugin.json"), '{"name": "fablepowers"}\n')
        self.dump = os.path.join(self.tmp, "claude-env.json")
        self.claude = os.path.join(self.tmp, "fake-claude")
        write(self.claude, "#!%s\nimport json, os\njson.dump({'cwd': os.getcwd(), 'env': dict(os.environ)}, "
                           "open(%r, 'w'))\n" % (sys.executable, self.dump))
        os.chmod(self.claude, 0o755)
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(os.path.join(self.tmp, "t"))
        os.makedirs(os.path.join(self.tmp, "home"))

    # Set by the tests on purpose and meant to reach the session, so left out of the check that no
    # value names a checkout: the caller's PATH may hold one (a virtualenv's bin, direnv's PATH_add),
    # and so may the interpreter in FABLEPOWERS_PYTHON.
    PASSED_THROUGH = {"PATH", "HOME", "FABLEPOWERS_PYTHON", "TMPDIR", "CLAUDE_CONFIG_DIR", "KEPT_BY_THE_SESSION"} \
        | set(GIT_ENV)

    def base_env(self):
        """A base the test controls, not the caller's whole environment: run-eval.sh passes every
        other variable through, and a host's own (CI's GITHUB_WORKSPACE, an exported EVAL_RECHECK)
        may name this checkout or change what the script does."""
        env = {"PATH": os.environ["PATH"], "HOME": os.path.join(self.tmp, "home"),
               "FABLEPOWERS_PYTHON": sys.executable, "TMPDIR": os.path.join(self.tmp, "t"),
               "CLAUDE_CONFIG_DIR": os.path.join(self.tmp, "config")}
        env.update(GIT_ENV)
        return env

    def test_claude_gets_no_eval_variables_or_oldpwd_while_post_sh_keeps_them(self):
        env = self.base_env()
        env.update({
            "EVAL_ARM": "baseline", "EVAL_SLOT": "1", "EVAL_ATTEMPT": "1", "EVAL_OUT": self.out,
            "EVAL_PLUGIN_DIR": self.plugin, "EVAL_MAX_BUDGET": "2", "EVAL_CLAUDE_VERSION": VERSION,
            "EVAL_SOMETHING_ELSE": "x", "CLAUDE_BIN": self.claude, "AB_RUNNER": "/nowhere/runner.sh",
            "OLDPWD": THIS_REPO, "KEPT_BY_THE_SESSION": "yes",
        })
        p = subprocess.run(["bash", self.script, "envprobe"], cwd=THIS_REPO, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout)
        got = json.loads(read(self.dump))
        names = sorted(got["env"])
        self.assertNotIn("OLDPWD", names)
        self.assertEqual([n for n in names if n.startswith("EVAL_")], [])
        for n in ("CLAUDE_BIN", "AB_RUNNER"):
            self.assertNotIn(n, names)
        # The plugin's interpreter override: its approval gate and plan-waves read it in the session.
        self.assertEqual(got["env"].get("FABLEPOWERS_PYTHON"), sys.executable)
        self.assertEqual(got["env"].get("KEPT_BY_THE_SESSION"), "yes")
        # No other value names a checkout: this one (through what the caller hands in), nor the
        # copy's root, which is the script's own REPO_ROOT (through what run-eval.sh itself adds).
        copy_root = os.path.join(self.tmp, "repo")
        needles = {THIS_REPO, os.path.realpath(THIS_REPO), copy_root, os.path.realpath(copy_root)}
        for name, value in got["env"].items():
            if name in self.PASSED_THROUGH:
                continue
            for needle in needles:
                self.assertNotIn(needle, value, "%s=%s names a checkout" % (name, value))
        self.assertTrue(os.path.basename(got["cwd"]) == "repo" and got["cwd"].startswith(
            os.path.realpath(os.path.join(self.tmp, "t"))), got["cwd"])
        self.assertEqual(read(os.path.join(self.out, "post-eval-arm.txt")), "baseline\n")
        self.assertIn("check: ok", p.stdout)


    def test_a_session_that_creates_nothing_still_gets_post_sh_and_the_checker(self):
        shutil.rmtree(os.path.join(self.fx, "seed", ".fablepowers"))
        dead = os.path.join(self.tmp, "dead-claude")
        write(dead, "#!/bin/sh\nexit 3\n")
        os.chmod(dead, 0o755)
        env = self.base_env()
        env.update({"EVAL_ARM": "candidate", "EVAL_OUT": self.out, "EVAL_PLUGIN_DIR": self.plugin,
                    "CLAUDE_BIN": dead})
        p = subprocess.run(["bash", self.script, "envprobe"], cwd=self.tmp, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, timeout=120)
        self.assertIn("claude exit status: 3", p.stdout)
        self.assertIn("transcript not found", p.stdout)
        self.assertEqual(read(os.path.join(self.out, "post-eval-arm.txt")), "candidate\n")
        self.assertEqual(read(os.path.join(self.out, "progress.md")), "")
        self.assertIn("check: ok", p.stdout)
        kept = [ln[len("kept: "):] for ln in p.stdout.splitlines() if ln.startswith("kept: ")]
        self.assertEqual(len(kept), 1, p.stdout)
        self.assertTrue(kept[0].startswith(os.path.join(self.tmp, "t") + os.sep), kept[0])
        self.assertTrue(os.path.isdir(os.path.join(kept[0], "repo")), kept[0])
        self.assertEqual(p.returncode, 0, p.stdout)


class Location(DriverCase):
    def test_results_inside_this_repository_refuse(self):
        self.make_repo()
        inside = os.path.join(THIS_REPO, ".ab-results-never-created", "r")
        rc, out, err = self.drive("--dry-run", results=inside)
        self.assertEqual(rc, 1)
        self.assertIn("inside a git repository", err)
        self.assertFalse(os.path.exists(os.path.dirname(inside)))

    def test_results_inside_another_work_tree_refuse(self):
        self.make_repo()
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        git(other, "init", "-q")
        for args in (("--dry-run",), ("--max-runs", "1")):
            rc, out, err = self.drive(*args, results=os.path.join(other, "deep", "results"))
            self.assertEqual(rc, 1)
            self.assertIn("inside a git repository", err)
        self.assertFalse(os.path.exists(os.path.join(other, "deep")))
        self.assertEqual(self.runner_calls(), [])


# A seat with a frontmatter (as agents/implementer.md has), a body line that looks like a model
# line (outside the frontmatter, never touched), and a candidate that only adds a line.
FM_BASE = ("---\nname: implementer\ndescription: a seat\nmodel: opus\ndisallowedTools: Agent\n---\n\n"
           "Body line one.\nmodel: this body line is not the frontmatter's\nBody line three.\n")
FM_CAND = FM_BASE.replace("Body line three.\n", "Body line three.\nThe added paragraph.\n")
DEFAULT_SETTINGS = ["settings: for a first start", "seat model: none (the seat's own pin)", "runs per cell: 3",
                    "cost limit: $45.00, reserve $3.00 (runs stop before passing $42.00)",
                    "candidate seat: this checkout's agents/implementer.md"]
NEW_KEYS = ("seat_model", "runs", "candidate_seat")


def resumed_settings(results):
    """DEFAULT_SETTINGS as a resume prints them: the candidate is the stored copy."""
    return (["settings: recorded in experiment.json"] + DEFAULT_SETTINGS[1:-1]
            + ["candidate seat: the stored copy %s, first taken from the checkout's agents/implementer.md "
               "at the first start" % os.path.join(results, "candidate-seat.md")])

ENV_RUNNER = r"""#!/usr/bin/env bash
set -euo pipefail
env -0 > "%s"
printf '{"valid": true, "cost_usd": 0.5}\n' > "$EVAL_OUT/metrics.json"
"""


def with_haiku(text):
    return text.replace("\nmodel: opus\n", "\nmodel: haiku\n", 1)


class Settings(DriverCase):
    def exp(self):
        return json.loads(read(os.path.join(self.results, "experiment.json")))

    def settings_lines(self, out):
        keep = ("settings:", "seat model:", "runs per cell:", "cost limit:", "candidate seat:")
        return [ln for ln in out.splitlines() if ln.startswith(keep)]

    def test_defaults_list_24_runs_print_the_settings_and_record_them(self):
        self.make_repo()
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), expected_order())
        self.assertEqual(self.settings_lines(out), DEFAULT_SETTINGS)
        # The settings come before the listing.
        self.assertLess(out.index("candidate seat:"), out.index(expected_order()[0]))
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        exp = self.exp()
        self.assertEqual({k: exp[k] for k in ("runs", "cap_usd", "reserve_usd", "seat_model", "candidate_seat")},
                         {"runs": 3, "cap_usd": 45, "reserve_usd": 3, "seat_model": None, "candidate_seat": None})
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(self.settings_lines(out), resumed_settings(self.results))

    def test_each_flag_is_recorded_kept_on_resume_and_a_different_value_refused(self):
        self.make_repo(seat=FM_BASE, cand="garbage, unusable as a candidate\n")
        cand = os.path.join(self.tmp, "cand.md")
        write(cand, FM_CAND)
        flags = ["--seat-model", "haiku", "--candidate-seat", cand, "--runs", "5", "--cap", "38", "--reserve", "0"]
        rc, out, err = self.drive("--max-runs", "1", *flags)
        self.assertEqual(rc, 0, err)
        exp = self.exp()
        self.assertEqual({k: exp[k] for k in ("seat_model", "candidate_seat", "runs", "cap_usd", "reserve_usd")},
                         {"seat_model": "haiku", "candidate_seat": cand, "runs": 5, "cap_usd": 38, "reserve_usd": 0})
        # A resume without flags continues with the recorded values.
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), expected_order(5)[1:])
        self.assertIn("seat model: haiku", out)
        self.assertIn("cost limit: $38.00, reserve $0.00 (runs stop before passing $38.00)", out)
        self.assertIn("candidate seat: the stored copy %s, first taken from %s\n"
                      % (os.path.join(self.results, "candidate-seat.md"), cand), out)
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 2)
        # Repeating every recorded value is accepted, the candidate file from another path too.
        same = os.path.join(self.tmp, "elsewhere", "same.md")
        write(same, FM_CAND)
        repeat = flags[:3] + [same] + flags[4:]
        for extra in (("--dry-run",), ("--max-runs", "1")):
            rc, out, err = self.drive(*(extra + tuple(repeat)))
            self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 3)
        # A different value for any one of them is refused, naming the setting and both values.
        other = os.path.join(self.tmp, "other.md")
        write(other, FM_CAND + "One more line.\n")
        for flag, value, key, recorded in (("--seat-model", "sonnet", "seat_model", "haiku"),
                                           ("--seat-model", "opus", "seat_model", "haiku"),
                                           ("--runs", "3", "runs", "5"), ("--cap", "45", "cap_usd", "38"),
                                           ("--reserve", "1", "reserve_usd", "0")):
            for extra in (("--dry-run",), ("--max-runs", "1")):
                with self.subTest(flag=flag, value=value, extra=extra):
                    rc, out, err = self.drive(flag, value, *extra)
                    self.assertEqual(rc, 1, out)
                    self.assertIn("%s %s differs from the recorded %s %s" % (flag, value, key, recorded), err)
        for extra in (("--dry-run",), ("--max-runs", "1")):
            rc, out, err = self.drive("--candidate-seat", other, *extra)
            self.assertEqual(rc, 1, out)
            self.assertIn("--candidate-seat %s" % other, err)
            self.assertIn("recorded candidate seat", err)
        self.assertEqual(len(self.runner_calls()), 3)

    def test_an_experiment_written_by_the_earlier_driver_resumes_with_the_defaults(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        exp_path = os.path.join(self.results, "experiment.json")
        exp = self.exp()
        for k in NEW_KEYS:  # what d37a5dc's driver wrote: these eight keys
            del exp[k]
        self.assertEqual(sorted(exp), sorted(["base_commit", "claude_version", "cap_usd", "reserve_usd",
                                              "run_cap_usd", "seat_sha256", "baseline_tree_sha256", "seat_copy"]))
        write(exp_path, json.dumps(exp))
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), expected_order()[1:])
        self.assertEqual(self.settings_lines(out), resumed_settings(self.results))
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 2)
        for extra in (("--dry-run",), ("--max-runs", "1")):
            rc, out, err = self.drive("--runs", "5", *extra)
            self.assertEqual(rc, 1, out)
            self.assertIn("--runs 5 differs from the recorded runs 3", err)
        self.assertEqual(len(self.runner_calls()), 2)
        self.assertEqual(json.loads(read(exp_path)), exp)

    def test_five_runs_list_40_in_the_order_rule_and_bad_runs_are_usage_errors(self):
        self.make_repo()
        rc, out, err = self.drive("--dry-run", "--runs", "5")
        self.assertEqual(rc, 0, err)
        want = []
        for slot in (1, 2, 3, 4, 5):
            for i, fx in enumerate(FIXTURES):
                arms = ["baseline", "candidate"] if (slot + i) % 2 == 0 else ["candidate", "baseline"]
                want += ["%s %s s%d-a1" % (fx, arm, slot) for arm in arms]
        self.assertEqual(len(want), 40)
        self.assertEqual(self.run_lines(out), want)
        self.assertEqual(self.run_lines(out)[32:36], ["ab-reuse candidate s5-a1", "ab-reuse baseline s5-a1",
                                                      "ab-stdlib baseline s5-a1", "ab-stdlib candidate s5-a1"])
        self.assertIn("runs per cell: 5", out)
        self.assertIn("owed: 40 run(s); 21 of them fit", out)
        for bad in ("4", "0", "x", "-1", "3.0", "true"):
            with self.subTest(runs=bad):
                rc, out, err = self.drive("--dry-run", "--runs=" + bad)
                self.assertEqual(rc, 2, out)
                self.assertIn("--runs", err)
                self.assertNotIn("Traceback", err)
        self.assertFalse(os.path.exists(self.results))

    def test_bad_settings_recorded_in_experiment_json_are_refused(self):
        self.make_repo()
        os.makedirs(self.results)
        exp_path = os.path.join(self.results, "experiment.json")
        for key, value in (("runs", 4), ("runs", 0), ("runs", True), ("runs", "3"), ("seat_model", "Sonnet"),
                           ("cap_usd", -1), ("reserve_usd", "3"), ("candidate_seat", 7)):
            with self.subTest(key=key, value=value):
                write(exp_path, json.dumps({"base_commit": self.base, "claude_version": VERSION, key: value}))
                rc, out, err = self.drive("--dry-run")
                self.assertEqual(rc, 1, out)
                self.assertIn("records %s as %s" % (key, json.dumps(value)), err)
                self.assertNotIn("Traceback", err)
                self.assertEqual(self.run_lines(out), [])
        write(exp_path, json.dumps({"base_commit": self.base, "claude_version": VERSION,
                                    "cap_usd": 5, "reserve_usd": 6}))
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 1, out)
        self.assertIn("reserve_usd above its cap_usd", err)

    def test_the_cap_and_reserve_set_the_budget_stop(self):
        self.make_repo()
        # $4.75 a run: under $38 the stop comes after 8 runs ($38.00 spent); under the default $42
        # it would come after 9, and under $38 with a $3 reserve after 7.
        rc, out, err = self.drive("--max-runs", "30", "--cap", "38", "--reserve", "0", STUB_COST="4.75")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 8)
        self.assertIn("INCOMPLETE for budget: $38.00 spent; one more run at its $2.00 cap would pass $38.00", out)

    def test_a_reserve_above_the_cap_is_a_usage_error(self):
        self.make_repo()
        for args in (("--cap", "5", "--reserve", "6"), ("--reserve", "46"), ("--cap", "2"),
                     ("--cap", "-1"), ("--cap", "x"), ("--reserve", "nan"), ("--cap", "1/2")):
            with self.subTest(args=args):
                rc, out, err = self.drive("--max-runs", "1", *args)
                self.assertEqual(rc, 2, out)
                self.assertNotIn("Traceback", err)
                self.assertFalse(os.path.exists(self.results))
                self.assertFalse(os.path.exists(self.arms))
        self.assertEqual(self.runner_calls(), [])
        rc, out, err = self.drive("--dry-run", "--cap", "2.5", "--reserve", "0.5")
        self.assertEqual(rc, 0, err)
        self.assertIn("cost limit: $2.50, reserve $0.50 (runs stop before passing $2.00)", out)
        self.assertIn("owed: 24 run(s); 1 of them fit", out)

    def test_a_resume_whose_recorded_cap_is_already_spent_starts_nothing(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0", "--cap", "4", "--reserve", "0")
        self.assertEqual(rc, 0, err)
        self.put_attempt("ab-control", "candidate", 3, 1, {"valid": True, "cost_usd": 5})
        rc, out, err = self.drive()
        self.assertEqual(rc, 0, err)
        self.assertIn("INCOMPLETE for budget: $5.00 spent; one more run at its $2.00 cap would pass $4.00", out)
        self.assertEqual(self.runner_calls(), [])
        self.assertIn("clean up:", out)


class SeatModel(DriverCase):
    def seat(self, arm):
        with open(os.path.join(self.arms, arm, "agents", "implementer.md"), "rb") as f:
            return f.read().decode()

    def test_both_arms_get_the_model_line_resume_and_rebuild(self):
        self.make_repo(seat=FM_BASE, cand=FM_CAND)
        rc, out, err = self.drive("--max-runs", "1", "--seat-model", "haiku")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.seat("baseline"), with_haiku(FM_BASE))
        self.assertEqual(self.seat("candidate"), with_haiku(FM_CAND))
        self.assertIn("model: this body line is not the frontmatter's\n", self.seat("candidate"))
        self.assertEqual(abdriver.check_arms(os.path.join(self.arms, "baseline"),
                                             os.path.join(self.arms, "candidate")), [])
        self.assertEqual(len(self.runner_calls()), 1)
        exp = json.loads(read(os.path.join(self.results, "experiment.json")))
        self.assertEqual(exp["seat_model"], "haiku")
        stored = read(os.path.join(self.results, "candidate-seat.md"))
        self.assertEqual(stored, FM_CAND)  # the file as given: still model: opus
        self.assertIn("\nmodel: opus\n", stored)
        self.assertEqual(exp["seat_sha256"], hashlib.sha256(FM_CAND.encode()).hexdigest())
        self.assertEqual(exp["baseline_tree_sha256"], abdriver.tree_digest(os.path.join(self.arms, "baseline")))
        # A second invocation with the arms in place resumes and runs.
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 2)
        # Without the arms, a resume rebuilds them with the recorded model line and runs.
        shutil.rmtree(self.arms)
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.seat("baseline"), with_haiku(FM_BASE))
        self.assertEqual(self.seat("candidate"), with_haiku(FM_CAND))
        self.assertEqual(len(self.runner_calls()), 3)

    def test_a_candidate_arm_holding_the_stored_copy_unchanged_is_refused(self):
        """Under a seat model the pin accepts the stored copy with the model line, and nothing else."""
        self.make_repo(seat=FM_BASE, cand=FM_CAND)
        rc, out, err = self.drive("--max-runs", "0", "--seat-model", "haiku")
        self.assertEqual(rc, 0, err)
        write(os.path.join(self.arms, "candidate", "agents", "implementer.md"), FM_CAND)
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1, out)
        self.assertIn("the stored copy with model: haiku", err)
        self.assertEqual(self.runner_calls(), [])

    def test_a_rebuilt_baseline_off_its_digest_is_diagnosed_against_an_export_with_the_model_line(self):
        self.make_repo(seat=FM_BASE, cand=FM_CAND)
        rc, out, err = self.drive("--max-runs", "0", "--seat-model", "haiku")
        self.assertEqual(rc, 0, err)
        write(os.path.join(self.arms, "baseline", "README.md"), "README\n")
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1, out)
        self.assertIn("it differs from the recorded base at: README.md", err)
        self.assertNotIn("agents/implementer.md", err)

    def test_seats_without_exactly_one_frontmatter_model_line_are_refused_before_any_arm(self):
        two = FM_BASE.replace("model: opus\n", "model: opus\nmodel: sonnet\n")
        none = FM_BASE.replace("model: opus\n", "")
        bodyonly = "no frontmatter\nmodel: opus\n"
        for name, seat, cand, what in (
                ("base without", none, none + "added\n", "the base's agents/implementer.md has no model:"),
                ("base with two", two, two + "added\n", "the base's agents/implementer.md has more than one"),
                ("base without frontmatter", bodyonly, bodyonly + "added\n", "the base's agents/implementer.md has no"),
                ("candidate without", FM_BASE, none + "added\n", "the candidate seat has no model:")):
            with self.subTest(name=name):
                if os.path.exists(self.tmp):
                    shutil.rmtree(self.tmp)
                os.makedirs(self.tmp)
                write(self.runner, STUB_RUNNER)
                self.set_version(VERSION)
                self.make_repo(seat=seat, cand=cand)
                rc, out, err = self.drive("--max-runs", "1", "--seat-model", "sonnet")
                self.assertEqual(rc, 1, out)
                self.assertIn(what, err)
                self.assertNotIn("built arm", out)
                self.assertFalse(os.path.exists(self.arms))
                self.assertFalse(os.path.exists(self.results))
                self.assertEqual(self.runner_calls(), [])

    def test_an_untidy_model_line_becomes_one_clean_line(self):
        for line in (b'model: "opus"   \n', b"model: opus  # the pin\n", b"model:opus\r\n", b"model : 'opus'\n"):
            with self.subTest(line=line):
                ending = b"\r\n" if line.endswith(b"\r\n") else b"\n"
                text = b"---\nname: x\n" + line + b"---\nmodel: body\n"
                self.assertEqual(abdriver.with_model(text, "haiku"),
                                 b"---\nname: x\nmodel: haiku" + ending + b"---\nmodel: body\n")
                # The base plus added lines check sets the model lines aside under a seat model.
                cand = b"---\nname: x\nmodel: opus\n---\nmodel: body\nadded\n"
                abdriver.check_candidate(text, cand, "haiku")
                with self.assertRaises(abdriver.Refused):
                    abdriver.check_candidate(text, cand, None)
        self.assertEqual(abdriver.with_model(b"anything\n", None), b"anything\n")


class CandidateSeat(DriverCase):
    def test_the_named_file_is_the_candidate_and_the_checkout_seat_is_not_read(self):
        for model in (None, "haiku"):
            with self.subTest(model=model):
                if os.path.exists(self.tmp):
                    shutil.rmtree(self.tmp)
                os.makedirs(self.tmp)
                write(self.runner, STUB_RUNNER)
                self.set_version(VERSION)
                self.make_repo(seat=FM_BASE, cand="garbage, not the base seat plus lines\n")
                cand = os.path.join(self.tmp, "cand.md")
                write(cand, FM_CAND)
                extra = ("--seat-model", model) if model else ()
                rc, out, err = self.drive("--max-runs", "1", "--candidate-seat", cand, *extra)
                self.assertEqual(rc, 0, err)
                got = read(os.path.join(self.arms, "candidate", "agents", "implementer.md"))
                self.assertEqual(got, with_haiku(FM_CAND) if model else FM_CAND)
                self.assertEqual(read(os.path.join(self.results, "candidate-seat.md")), FM_CAND)
                self.assertEqual(json.loads(read(os.path.join(self.results, "experiment.json")))["candidate_seat"],
                                 cand)
                self.assertEqual(len(self.runner_calls()), 1)

    def test_a_relative_candidate_path_is_recorded_absolute_and_a_resume_names_the_stored_copy(self):
        self.make_repo(seat=FM_BASE, cand="garbage, not the base seat plus lines\n")
        work = os.path.join(self.tmp, "work")
        write(os.path.join(work, "cand.md"), FM_CAND)
        rc, out, err = self.drive("--max-runs", "0", "--candidate-seat", "cand.md", cwd=work)
        self.assertEqual(rc, 0, err)
        recorded = json.loads(read(os.path.join(self.results, "experiment.json")))["candidate_seat"]
        self.assertTrue(os.path.isabs(recorded), recorded)
        self.assertEqual(os.path.realpath(recorded), os.path.realpath(os.path.join(work, "cand.md")))
        self.assertIn("candidate seat: %s\n" % recorded, out)
        # A resume from another directory, the file given and the checkout's seat both gone: the
        # candidate is the stored copy, and the settings line says so.
        os.remove(os.path.join(work, "cand.md"))
        os.remove(os.path.join(self.repo, "agents", "implementer.md"))
        shutil.rmtree(self.arms)
        stored = os.path.join(self.results, "candidate-seat.md")
        want = ["candidate seat: the stored copy %s, first taken from %s" % (stored, recorded)]
        for extra in (("--dry-run",), ("--max-runs", "1")):
            with self.subTest(extra=extra):
                rc, out, err = self.drive(*extra, cwd=self.repo)
                self.assertEqual(rc, 0, err)
                self.assertEqual([ln for ln in out.splitlines() if ln.startswith("candidate seat:")], want)
        self.assertEqual(read(os.path.join(self.arms, "candidate", "agents", "implementer.md")), FM_CAND)
        self.assertEqual(len(self.runner_calls()), 1)

    def test_a_resume_of_a_checkout_seat_candidate_names_the_stored_copy_not_the_checkout(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        self.assertIn("candidate seat: this checkout's agents/implementer.md\n", out)
        write(os.path.join(self.repo, "agents", "implementer.md"), "seat v1\nsomething else now\n")
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        lines = [ln for ln in out.splitlines() if ln.startswith("candidate seat:")]
        self.assertEqual(lines, ["candidate seat: the stored copy %s, first taken from the checkout's "
                                 "agents/implementer.md at the first start"
                                 % os.path.join(self.results, "candidate-seat.md")])
        self.assertNotIn("this checkout's", out)

    def check(self, cand, *extra):
        if os.path.exists(self.tmp):
            shutil.rmtree(self.tmp)
        os.makedirs(self.tmp)
        write(self.runner, STUB_RUNNER)
        self.set_version(VERSION)
        self.make_repo(seat=FM_BASE, cand=cand)
        return self.drive("--max-runs", "0", *extra)

    def test_only_a_base_plus_added_lines_candidate_is_accepted(self):
        lines = FM_BASE.splitlines(True)
        dropped = "".join(lines[:8] + lines[9:]) + "added\n"
        swapped = "".join(lines[:7] + [lines[8], lines[7]] + lines[9:]) + "added\n"
        for name, cand in (("drops a line", dropped), ("reorders two", swapped), ("equals the base", FM_BASE)):
            for extra in ((), ("--seat-model", "haiku")):
                with self.subTest(name=name, extra=extra):
                    rc, out, err = self.check(cand, *extra)
                    self.assertEqual(rc, 1, out)
                    self.assertIn("candidate seat", err)
                    self.assertFalse(os.path.exists(self.arms))
                    self.assertFalse(os.path.exists(self.results))
        for extra in ((), ("--seat-model", "haiku")):
            with self.subTest(name="adds lines", extra=extra):
                rc, out, err = self.check(FM_CAND.replace("\n\nBody", "\n\nA new first body line.\nBody")
                                          + "and a last one\n", *extra)
                self.assertEqual(rc, 0, err)

    def test_a_candidate_changing_its_own_model_line_needs_a_seat_model(self):
        sonnet_cand = FM_CAND.replace("\nmodel: opus\n", "\nmodel: sonnet\n")
        rc, out, err = self.check(sonnet_cand)
        self.assertEqual(rc, 1, out)
        self.assertIn("its line 4 ('model: opus\\n') is not found in order in the candidate", err)
        # Not named by --candidate-seat: no hint about a candidate file written on another seat.
        self.assertNotIn("another version of the seat", err)
        self.assertFalse(os.path.exists(self.arms))
        rc, out, err = self.check(sonnet_cand, "--seat-model", "haiku")
        self.assertEqual(rc, 0, err)
        for arm in ("baseline", "candidate"):
            self.assertIn("\nmodel: haiku\n", read(os.path.join(self.arms, arm, "agents", "implementer.md")))
        self.assertEqual(read(os.path.join(self.arms, "candidate", "agents", "implementer.md")), with_haiku(FM_CAND))


class FirstStartDryRun(DriverCase):
    """A first start's dry run refuses what the first start refuses, and still writes nothing."""

    def fresh(self):
        if os.path.exists(self.tmp):
            shutil.rmtree(self.tmp)
        os.makedirs(self.tmp)
        write(self.runner, STUB_RUNNER)
        self.set_version(VERSION)
        self.make_repo(seat=FM_BASE, cand=FM_CAND)

    def assert_refused_like_the_start(self, args, what):
        rc, out, dry_err = self.drive("--dry-run", *args)
        self.assertEqual(rc, 1, out)
        self.assertIn(what, dry_err)
        self.assertNotIn("Traceback", dry_err)
        self.assertEqual(self.run_lines(out), [])
        self.assertNotIn("owed:", out)
        self.assertFalse(os.path.exists(self.results))
        self.assertFalse(os.path.exists(self.arms))
        rc, out, start_err = self.drive("--max-runs", "0", *args)
        self.assertEqual(rc, 1, out)
        self.assertEqual(dry_err, start_err)
        self.assertFalse(os.path.exists(self.results))
        self.assertFalse(os.path.exists(self.arms))
        self.assertEqual(self.runner_calls(), [])

    def test_a_named_candidate_off_the_base_seat_outside_the_repo_points_at_the_stored_copy(self):
        # A candidate file outside the repository has no history to search: only the stored copy.
        lines = FM_BASE.splitlines(True)
        newer = "".join(lines[:8] + ["a line the newer seat changed\n"] + lines[9:]) + "added\n"
        self.fresh()
        cand = os.path.join(self.tmp, "cand.md")
        write(cand, newer)
        self.assert_refused_like_the_start(
            ("--candidate-seat", cand),
            "is not found in order in the candidate; %s may be written on another version of the seat: "
            "for an older --base, name that experiment's stored candidate-seat.md" % cand)
        rc, out, err = self.drive("--dry-run", "--candidate-seat", cand)
        self.assertNotIn("git ", err)

    def history_repo(self, at_base):
        """A: the seat FM_BASE (and, when at_base, the candidate file FM_CAND). Later commits: the
        candidate file as FM_CAND if not yet there, then the seat and the candidate file rewritten
        on a newer seat, as the committed candidate was after the recorded experiments' base.
        Returns (base commit, the candidate file's absolute path)."""
        rel = "tests/evals/candidates/c/implementer.md"
        cand = os.path.join(self.repo, rel)
        seat = os.path.join(self.repo, "agents", "implementer.md")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "T")
        git(self.repo, "config", "user.email", "t@example.invalid")
        write(seat, FM_BASE)
        write(os.path.join(self.repo, "README.md"), "readme\n")
        if at_base:
            write(cand, FM_CAND)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "A")
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "update-ref", "refs/remotes/origin/main", base)
        if not at_base:
            write(cand, FM_CAND)
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-qm", "the candidate on the base's seat")
        newer = FM_BASE.replace("Body line one.\n", "Body line one, newer.\n")
        write(seat, newer)
        write(cand, newer.replace("Body line three.\n", "Body line three.\nThe added paragraph.\n"))
        git(self.repo, "commit", "-qam", "the seat changed, the candidate rebuilt on it")
        return base, cand

    def test_the_refusal_s_instructions_give_a_candidate_the_base_takes(self):
        """Following the hint works whether or not the candidate file exists at the base: the
        command it names prints a text that the same run then takes as --candidate-seat."""
        for at_base in (False, True):
            with self.subTest(candidate_file_at_base=at_base):
                self.fresh()
                shutil.rmtree(self.repo, True)
                base, cand = self.history_repo(at_base)
                rc, out, err = self.drive("--dry-run", "--base", base, "--candidate-seat", cand)
                self.assertEqual(rc, 1, out)
                self.assertIn("%s may be written on another version of the seat" % cand, err)
                self.assertIn("stored candidate-seat.md", err)
                # The command the hint names, its placeholders (if any) filled as a reader would.
                m = re.search(r"`(git [^`]+)`|\((git show [^)]+)\)", err)
                self.assertIsNotNone(m, err)
                cmd = (m.group(1) or m.group(2)).replace("<base>", base).replace("<file>", cand)
                p = subprocess.run(shlex.split(cmd), cwd=self.repo, env=dict(os.environ, **GIT_ENV),
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   universal_newlines=True)
                self.assertEqual(p.returncode, 0, "%s: %s" % (cmd, p.stderr))
                older = os.path.join(self.tmp, "older.md")
                write(older, p.stdout)
                self.assertEqual(p.stdout, FM_CAND)
                rc, out, err = self.drive("--dry-run", "--base", base, "--candidate-seat", older)
                self.assertEqual(rc, 0, err)
                self.assertEqual(self.run_lines(out), expected_order())

    def test_a_history_with_no_version_the_base_takes_says_so(self):
        self.fresh()
        shutil.rmtree(self.repo, True)
        base, cand = self.history_repo(False)
        # Rewrite history's only base-fitting version away: the older commit's candidate also drops a line.
        git(self.repo, "reset", "-q", "--hard", base)
        rel = os.path.relpath(cand, self.repo)
        write(cand, FM_BASE.replace("Body line one.\n", "") + "added\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "a candidate the base does not take")
        rc, out, err = self.drive("--dry-run", "--base", base, "--candidate-seat", cand)
        self.assertEqual(rc, 1, out)
        self.assertIn("no version of %s in this repository's history is this base's seat plus added lines, "
                      "so name that experiment's stored candidate-seat.md" % rel, err)
        self.assertNotIn("`git", err)

    def test_bad_seat_inputs_are_refused_by_the_dry_run_with_the_start_s_message(self):
        lines = FM_BASE.splitlines(True)
        dropped = "".join(lines[:8] + lines[9:]) + "added\n"
        for name, text, extra, what in (
                ("missing file", None, (), "cannot read %s"),
                ("no model line", FM_CAND.replace("model: opus\n", ""), ("--seat-model", "sonnet"),
                 "the candidate seat has no model: line"),
                ("drops a base line", dropped, (), "the candidate seat is not the base's agents/implementer.md "
                                                   "plus added lines: its line 9")):
            with self.subTest(name=name):
                self.fresh()
                cand = os.path.join(self.tmp, "cand.md")
                if text is not None:
                    write(cand, text)
                self.assert_refused_like_the_start(("--candidate-seat", cand) + extra,
                                                   what % cand if "%s" in what else what)

    def test_the_checkout_seat_as_candidate_is_checked_too(self):
        self.fresh()
        write(os.path.join(self.repo, "agents", "implementer.md"), FM_BASE)  # no added line
        self.assert_refused_like_the_start((), "does not differ from the base's agents/implementer.md")

    def test_a_candidate_equal_to_the_base_is_refused_naming_the_candidate_seat_flag(self):
        """The refusal says the way out, in the dry run and the real start alike: without
        --candidate-seat, to name the candidate with it; with it, that the named file adds nothing."""
        how = ("name the candidate with --candidate-seat <file> "
               "(the default is this checkout's agents/implementer.md)")
        for given in (False, True):
            with self.subTest(given=given):
                self.fresh()
                write(os.path.join(self.repo, "agents", "implementer.md"), FM_BASE)
                args = ()
                if given:
                    cand = os.path.join(self.tmp, "cand.md")
                    write(cand, FM_BASE)
                    args = ("--candidate-seat", cand)
                    want, not_want = "%s, the file --candidate-seat names, adds nothing to the base seat" % cand, how
                else:
                    want, not_want = how, "--candidate-seat names"
                self.assert_refused_like_the_start(args, want)  # dry run first, then the real start
                rc, out, err = self.drive("--max-runs", "0", *args)
                self.assertEqual(rc, 1, out)
                self.assertIn(want, err)
                self.assertNotIn(not_want, err)

    def test_an_arm_left_without_an_experiment_is_refused(self):
        self.fresh()
        os.makedirs(os.path.join(self.arms, "baseline"))
        rc, out, dry_err = self.drive("--dry-run")
        self.assertEqual(rc, 1, out)
        self.assertIn("exists but no experiment.json records it", dry_err)
        self.assertEqual(self.run_lines(out), [])
        rc, out, start_err = self.drive("--max-runs", "0")
        self.assertEqual((rc, start_err), (1, dry_err))
        self.assertEqual(os.listdir(self.arms), ["baseline"])
        self.assertFalse(os.path.exists(self.results))

    def test_good_seat_inputs_still_list_the_runs_and_write_nothing(self):
        self.fresh()
        cand = os.path.join(self.tmp, "cand.md")
        write(cand, FM_CAND)
        rc, out, err = self.drive("--dry-run", "--seat-model", "sonnet", "--candidate-seat", cand)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), expected_order())
        self.assertFalse(os.path.exists(self.results))
        self.assertFalse(os.path.exists(self.arms))


class ResumeDryRun(DriverCase):
    """A resume's dry run checks the stored candidate copy as the resume does, and writes nothing."""

    def test_an_altered_stored_copy_is_refused_by_the_dry_run_with_the_resume_s_message(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        rc, out, err = self.drive("--dry-run")  # the copy intact: the owed runs, as before
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), expected_order())
        self.assertIn("owed: 24 run(s)", out)
        copy = os.path.join(self.results, "candidate-seat.md")
        write(copy, CAND_SEAT + "edited\n")
        candidate = os.path.join(self.arms, "candidate")
        shutil.rmtree(candidate)  # a resume would rebuild it; the dry run must not
        before = sorted(os.listdir(self.results))
        rc, out, dry_err = self.drive("--dry-run")
        self.assertEqual(rc, 1, out)
        self.assertIn("the stored candidate seat %s has sha256" % copy, dry_err)
        self.assertNotIn("Traceback", dry_err)
        self.assertEqual(self.run_lines(out), [])
        self.assertNotIn("owed:", out)
        self.assertEqual(sorted(os.listdir(self.results)), before)
        self.assertEqual(read(copy), CAND_SEAT + "edited\n")
        self.assertFalse(os.path.exists(candidate))
        rc, out, resume_err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1, out)
        self.assertEqual(dry_err, resume_err)
        self.assertFalse(os.path.exists(candidate))
        self.assertEqual(self.runner_calls(), [])

    def recorded(self, edit):
        """A first start under a seat model, then experiment.json edited by edit(exp)."""
        self.make_repo(seat=FM_BASE, cand=FM_CAND)
        rc, out, err = self.drive("--max-runs", "0", "--seat-model", "sonnet")
        self.assertEqual(rc, 0, err)
        exp_path = os.path.join(self.results, "experiment.json")
        exp = json.loads(read(exp_path))
        edit(exp)
        write(exp_path, json.dumps(exp))

    def test_without_pins_the_dry_run_does_not_check_the_stored_copy(self):
        def drop_pins(exp):
            del exp["seat_sha256"], exp["baseline_tree_sha256"]
        self.recorded(drop_pins)
        write(os.path.join(self.results, "candidate-seat.md"), "edited\n")
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(err, "")
        self.assertEqual(self.run_lines(out), expected_order())

    def test_without_a_stored_copy_the_dry_run_does_not_check_one(self):
        self.recorded(lambda exp: exp.pop("seat_copy"))
        os.remove(os.path.join(self.results, "candidate-seat.md"))
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(err, "")
        self.assertEqual(self.run_lines(out), expected_order())


class CleanStart(DriverCase):
    EVAL_NAMES = {"EVAL_ARM", "EVAL_SLOT", "EVAL_ATTEMPT", "EVAL_OUT", "EVAL_PLUGIN_DIR", "EVAL_MAX_BUDGET",
                  "EVAL_CLAUDE_VERSION"}
    BASH_OWN = {"PWD", "SHLVL", "_"}

    def setUp(self):
        super().setUp()
        self.dump = os.path.join(self.tmp, "runner-env")
        write(self.runner, ENV_RUNNER % self.dump)

    def runner_env(self):
        with open(self.dump, "rb") as f:
            pairs = [x.decode().partition("=") for x in f.read().split(b"\0") if x]
        return {k: v for k, _, v in pairs if k not in self.BASH_OWN}

    def base_env(self):
        # LC_ALL set: without it, a C locale makes the driver's own Python add LC_CTYPE (PEP 538).
        return {"PATH": os.environ["PATH"], "HOME": os.path.join(self.tmp, "home"), "LC_ALL": "C"}

    def test_the_runner_gets_only_the_allow_list(self):
        self.make_repo()
        env = self.base_env()
        env.update({"SOME_ARBITRARY_VAR": "x", "GITHUB_WORKSPACE": THIS_REPO, "OLDPWD": THIS_REPO,
                    "CLAUDE_CODE_CHILD_NOTES_DIR": THIS_REPO, "GIT_CEILING_DIRECTORIES": "/",
                    "FABLEPOWERS_PYTHON": sys.executable, "FABLEPOWERS_BASH": "/bin/bash", "TZ": "UTC",
                    "STUB_LOG": self.log})
        rc, out, err = self.drive("--max-runs", "1", base_env=env, AB_PASS_ENV="")
        self.assertEqual(rc, 0, err)
        got = self.runner_env()
        for name in ("SOME_ARBITRARY_VAR", "GITHUB_WORKSPACE", "OLDPWD", "CLAUDE_CODE_CHILD_NOTES_DIR",
                     "GIT_CEILING_DIRECTORIES", "AB_RUNNER", "AB_PASS_ENV", "GIT_CONFIG_GLOBAL", "STUB_LOG"):
            self.assertNotIn(name, got)
        self.assertEqual(set(got), self.EVAL_NAMES | {"PATH", "HOME", "CLAUDE_BIN", "FABLEPOWERS_PYTHON",
                                                      "FABLEPOWERS_BASH", "LC_ALL", "TZ"})
        self.assertEqual(got["CLAUDE_BIN"], self.claude)
        self.assertEqual(got["FABLEPOWERS_PYTHON"], sys.executable)
        self.assertEqual(got["EVAL_ARM"], "candidate")

    def test_ab_pass_env_adds_exactly_its_names(self):
        self.make_repo()
        env = self.base_env()
        env.update({"FOO": "1", "BAR": "2", "BAZ": "3"})
        rc, out, err = self.drive("--max-runs", "1", base_env=env, AB_PASS_ENV="FOO,BAR,ABSENT_NAME")
        self.assertEqual(rc, 0, err)
        got = self.runner_env()
        self.assertEqual(set(got), self.EVAL_NAMES | {"PATH", "HOME", "CLAUDE_BIN", "LC_ALL", "FOO", "BAR"})
        self.assertEqual((got["FOO"], got["BAR"]), ("1", "2"))
        for bad in ("EVAL_ARM", "A B", "FOO,1X", "FOO;BAR"):
            with self.subTest(bad=bad):
                for extra in (("--dry-run",), ("--max-runs", "1")):
                    rc, out, err = self.drive(*extra, base_env=env, AB_PASS_ENV=bad)
                    self.assertEqual(rc, 2, out)
                    self.assertIn("AB_PASS_ENV", err)
                    self.assertNotIn("Traceback", err)
        self.assertEqual(len(json.loads(read(os.path.join(self.results, "experiment.json")))), 11)

    def test_a_git_dir_exported_at_another_repository_changes_nothing(self):
        self.make_repo()
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        git(other, "init", "-q", "-b", "main")
        write(os.path.join(other, "f"), "f\n")
        git(other, "add", "-A")
        git(other, "-c", "user.name=O", "-c", "user.email=o@example.invalid", "commit", "-qm", "other")
        git(other, "update-ref", "refs/remotes/origin/main", "HEAD")

        def state():
            objects = sorted(os.path.relpath(os.path.join(d, n), other)
                             for d, _, ns in os.walk(os.path.join(other, ".git", "objects")) for n in ns)
            return git(other, "for-each-ref"), objects, read(os.path.join(other, ".git", "HEAD"))

        before = state()
        rc, plain, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        rc, out, err = self.drive("--dry-run", GIT_DIR=os.path.join(other, ".git"))
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, plain)
        self.assertIn("base commit: %s" % self.base, out)
        rc, out, err = self.drive("--max-runs", "1", GIT_DIR=os.path.join(other, ".git"),
                                  GIT_WORK_TREE=other, GIT_INDEX_FILE=os.path.join(other, ".git", "index"))
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 0)  # this runner writes no log; the run is in the results
        self.assertTrue(os.path.isfile(os.path.join(self.results, "ab-reuse", "candidate", "s1-a1", "metrics.json")))
        self.assertEqual(json.loads(read(os.path.join(self.results, "experiment.json")))["base_commit"], self.base)
        self.assertEqual(read(os.path.join(self.arms, "baseline", "agents", "implementer.md")), "seat v1\n")
        self.assertEqual(sorted(os.listdir(os.path.join(self.arms, "baseline"))), ["README.md", "agents", "skills"])
        self.assertEqual(state(), before)


if __name__ == "__main__":
    unittest.main()
