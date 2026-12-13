"""Offline tests of the A/B driver (tests/evals/lib/abdriver.py, tests/evals/run-ab.sh).

Every repository here is a temporary one; the real claude and the real
run-eval.sh are never run: CLAUDE_BIN and AB_RUNNER point at stubs.
"""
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

STUB_RUNNER = r"""#!/usr/bin/env bash
set -euo pipefail
{
  printf 'RUN %s\n' "$1"
  for v in EVAL_ARM EVAL_SLOT EVAL_ATTEMPT EVAL_OUT EVAL_PLUGIN_DIR EVAL_MAX_BUDGET EVAL_CLAUDE_VERSION; do
    printf '%s=%s\n' "$v" "${!v-<unset>}"
  done
} >> "$STUB_LOG"
printf '{"valid": %s, "cost_usd": %s}\n' "${STUB_VALID:-true}" "${STUB_COST:-0.5}" > "$EVAL_OUT/metrics.json"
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

    def make_repo(self):
        """A on main = origin/main; B on the branch (the seat changed); local main moved past B."""
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "T")
        git(self.repo, "config", "user.email", "t@example.invalid")
        write(os.path.join(self.repo, "agents", "implementer.md"), "seat v1\n")
        write(os.path.join(self.repo, "README.md"), "readme\n")
        write(os.path.join(self.repo, "tests", "evals", "fixtures", "eval9", "check.py"), "pass\n")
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

    def drive(self, *args, results=None, wrapper=False, **env_extra):
        env = dict(os.environ, **GIT_ENV)
        env.update(CLAUDE_BIN=self.claude, AB_RUNNER=self.runner, STUB_LOG=self.log)
        env.update(env_extra)
        argv = [results or self.results, "--repo", self.repo] + list(args)
        cmd = (["bash", WRAPPER] if wrapper else [sys.executable, "-I", DRIVER]) + argv
        p = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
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
        self.assertIn("spent: $0.00", out)
        self.assertFalse(os.path.exists(self.results))
        self.assertFalse(os.path.exists(self.arms))
        self.assertEqual(self.runner_calls(), [])

    def test_wrapper_passes_arguments_through(self):
        self.make_repo()
        rc, out, err = self.drive("--dry-run", "--max-runs", "3", wrapper=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), expected_order()[:3])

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

    def test_budget_past_the_limit_lists_none_and_says_incomplete(self):
        self.make_repo()
        for i in range(20):
            fx, arm = FIXTURES[i % 4], ("baseline", "candidate")[(i // 4) % 2]
            slot, attempt = 1 + (i // 8) % 3, 1 + i // 16
            self.put_attempt(fx, arm, slot, attempt)
        self.put_attempt("ab-control", "candidate", 3, 1, {"valid": True, "cost_usd": 0.01})
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_lines(out), [])
        self.assertIn("INCOMPLETE for budget", out)
        self.assertIn("spent: $40.01", out)


class BaseAndVersion(DriverCase):
    def test_base_is_recorded_once_and_resume_checks_it(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        exp = json.loads(read(os.path.join(self.results, "experiment.json")))
        self.assertEqual(exp, {"base_commit": self.base, "claude_version": VERSION, "cap_usd": 45,
                               "reserve_usd": 3, "run_cap_usd": 2})
        self.assertIn("base commit: %s" % self.base, out)
        for arm in ("baseline", "candidate"):
            self.assertEqual(git(os.path.join(self.arms, arm), "rev-parse", "HEAD"), self.base)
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
            write(os.path.join(d, "tests", "evals", "fixtures", "eval9", "check.py"), "pass\n")
        write(os.path.join(self.a, ".git"), "gitdir: /somewhere/a\n")
        os.makedirs(os.path.join(self.b, ".git", "objects"))
        write(os.path.join(self.b, "agents", "implementer.md"), "seat plus paragraph\n")

    def test_arms_differing_only_in_the_seat_and_git_entry_pass(self):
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

    def test_hidden_or_refs_directory_in_both_arms_refuses(self):
        for name in ("hidden", "refs"):
            with self.subTest(name=name):
                for d in (self.a, self.b):
                    write(os.path.join(d, "tests", "evals", "fixtures", "ab-x", name, "t.py"), "x\n")
                problems = abdriver.check_arms(self.a, self.b)
                self.assertEqual(len(problems), 2, problems)
                self.assertTrue(all(name in p for p in problems))
                for d in (self.a, self.b):
                    shutil.rmtree(os.path.join(d, "tests", "evals", "fixtures", "ab-x"))
        self.assertEqual(abdriver.check_arms(self.a, self.b), [])

    def test_hidden_directory_deeper_in_a_fixture_refuses(self):
        os.makedirs(os.path.join(self.b, "tests", "evals", "fixtures", "ab-x", "seed", "refs"))
        os.makedirs(os.path.join(self.a, "tests", "evals", "fixtures", "ab-x", "seed", "refs"))
        self.assertEqual(len(abdriver.check_arms(self.a, self.b)), 2)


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
                "EVAL_CLAUDE_VERSION": VERSION,
            })
            self.assertTrue(os.path.isfile(os.path.join(self.results, fx, arm, sa, "metrics.json")))
        self.assertIn("spent: $1.00", out)
        self.assertIn("candidate arm: %s" % os.path.join(self.arms, "candidate"), out)
        self.assertIn("ab-compare.py %s" % self.results, out)
        self.assertEqual(out.count("worktree remove"), 2)
        # The next invocation resumes where this one stopped.
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(self.run_lines(out), expected_order()[2:])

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

    def test_an_unclean_arm_refuses_before_running(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        write(os.path.join(self.arms, "baseline", "stray.txt"), "x\n")
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1)
        self.assertIn("stray.txt", err)
        self.assertEqual(len(self.runner_calls()), 1)

    def test_an_arm_at_another_commit_refuses(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        git(os.path.join(self.arms, "baseline"), "checkout", "-q", "--detach", self.b)
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 1)
        self.assertIn("recorded base", err)
        self.assertEqual(self.runner_calls(), [])

    def test_a_missing_arm_is_rebuilt(self):
        self.make_repo()
        rc, out, err = self.drive("--max-runs", "0")
        self.assertEqual(rc, 0, err)
        shutil.rmtree(os.path.join(self.arms, "candidate"))
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 1)
        self.assertEqual(read(os.path.join(self.arms, "candidate", "agents", "implementer.md")),
                         "seat v3 working tree\n")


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
