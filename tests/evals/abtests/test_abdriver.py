"""Offline tests of the A/B driver (tests/evals/lib/abdriver.py, tests/evals/run-ab.sh).

Every repository here is a temporary one; the real claude and the real
run-eval.sh are never run: CLAUDE_BIN and AB_RUNNER point at stubs.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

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


def expected_order():
    out = []
    for slot in (1, 2, 3):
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

    def make_repo(self, answers=False):
        """A on main = origin/main; B on the branch (the seat changed); local main moved past B.

        With answers, A also holds what an arm must never carry: a fixture's hidden check and
        reference, and docs/ describing them (main once the fixtures are merged)."""
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "T")
        git(self.repo, "config", "user.email", "t@example.invalid")
        write(os.path.join(self.repo, "agents", "implementer.md"), "seat v1\n")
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
        write(os.path.join(self.repo, "agents", "implementer.md"), "seat v3 working tree\n")

    def drive(self, *args, results=None, wrapper=False, cwd=None, **env_extra):
        env = dict(os.environ, **GIT_ENV)
        env.update(CLAUDE_BIN=self.claude, AB_RUNNER=self.runner, STUB_LOG=self.log)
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


class BaseAndVersion(DriverCase):
    def test_base_is_recorded_once_and_resume_checks_it(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        exp = json.loads(read(os.path.join(self.results, "experiment.json")))
        self.assertEqual(exp, {"base_commit": self.base, "claude_version": VERSION, "cap_usd": 45,
                               "reserve_usd": 3, "run_cap_usd": 2,
                               "seat_sha256": hashlib.sha256(b"seat v3 working tree\n").hexdigest(),
                               "baseline_tree_sha256": abdriver.tree_digest(os.path.join(self.arms, "baseline")),
                               "seat_copy": "candidate-seat.md"})
        self.assertEqual(read(os.path.join(self.results, "candidate-seat.md")), "seat v3 working tree\n")
        self.assertIn("base commit: %s" % self.base, out)
        self.assertEqual(read(os.path.join(self.arms, "baseline", "README.md")), "readme\n")
        self.assertEqual(read(os.path.join(self.arms, "candidate", "agents", "implementer.md")),
                         "seat v3 working tree\n")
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
        self.make_repo()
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
                         "seat v3 working tree\n")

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
                         "seat v3 working tree\n")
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
                         "seat v3 working tree\n")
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
        write(os.path.join(self.results, "other-seat.md"), "seat v3 working tree\n")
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
        write(os.path.join(self.repo, "agents", "implementer.md"), "seat v3 working tree\n")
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

    def test_claude_gets_no_eval_variables_or_oldpwd_while_post_sh_keeps_them(self):
        # A base the test controls, not the caller's whole environment: run-eval.sh passes every
        # other variable through, and a host's own (CI's GITHUB_WORKSPACE) may name this checkout.
        env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
        env.update(GIT_ENV)
        env.update({
            "EVAL_ARM": "baseline", "EVAL_SLOT": "1", "EVAL_ATTEMPT": "1", "EVAL_OUT": self.out,
            "EVAL_PLUGIN_DIR": self.plugin, "EVAL_MAX_BUDGET": "2", "EVAL_CLAUDE_VERSION": VERSION,
            "EVAL_SOMETHING_ELSE": "x", "CLAUDE_BIN": self.claude, "AB_RUNNER": "/nowhere/runner.sh",
            "FABLEPOWERS_PYTHON": sys.executable, "OLDPWD": THIS_REPO,
            "TMPDIR": os.path.join(self.tmp, "t"), "CLAUDE_CONFIG_DIR": os.path.join(self.tmp, "config"),
            "KEPT_BY_THE_SESSION": "yes",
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
        self.assertNotIn(os.path.realpath(THIS_REPO), json.dumps(got["env"]))
        self.assertTrue(os.path.basename(got["cwd"]) == "repo" and got["cwd"].startswith(
            os.path.realpath(os.path.join(self.tmp, "t"))), got["cwd"])
        self.assertEqual(read(os.path.join(self.out, "post-eval-arm.txt")), "baseline\n")
        self.assertIn("check: ok", p.stdout)


    def test_a_session_that_creates_nothing_still_gets_post_sh_and_the_checker(self):
        shutil.rmtree(os.path.join(self.fx, "seed", ".fablepowers"))
        dead = os.path.join(self.tmp, "dead-claude")
        write(dead, "#!/bin/sh\nexit 3\n")
        os.chmod(dead, 0o755)
        env = dict(os.environ, **GIT_ENV)
        env.update({"EVAL_ARM": "candidate", "EVAL_OUT": self.out, "EVAL_PLUGIN_DIR": self.plugin,
                    "CLAUDE_BIN": dead, "FABLEPOWERS_PYTHON": sys.executable,
                    "TMPDIR": os.path.join(self.tmp, "t"), "CLAUDE_CONFIG_DIR": os.path.join(self.tmp, "config")})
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


if __name__ == "__main__":
    unittest.main()
