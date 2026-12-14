"""Offline tests of the A/B driver's experiment kinds (tests/evals/lib/abdriver.py, run-ab.sh, run-eval.sh).

The plan-review and planner kinds: candidate directories, the session model, the run cap, the
judge's pins, worst-case gating and --size-from. Every repository is a temporary one; no claude
session runs: CLAUDE_BIN and AB_RUNNER point at stand-ins. The judge module is a stand-in too: each
test copies the driver (and run-ab.sh) into a private directory beside a stand-in abjudge.py whose
pins(repo, kind) scans the temporary repository as the real one is specified to.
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


def scrub_git_env():
    """Drop every variable that points git at another repository (as test_abdriver.py does)."""
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
THIS_REPO = os.path.dirname(os.path.dirname(EVALS))
REAL_DRIVER = os.path.join(EVALS, "lib", "abdriver.py")
OPUS_FIXTURE = os.path.join(HERE, "fixtures", "opus-2026-12-13")

GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
VERSION = "9.9.9 (Claude Code)"
SESSION_MODEL = "claude-opus-5-5"
REVIEWER = "agents/reviewer.md"
SKILL = "skills/implementation-plan/SKILL.md"
SEAT = "agents/implementer.md"
BASE_TEXT = {SEAT: "seat v1\n", REVIEWER: "reviewer line 1\nreviewer line 2\n",
             SKILL: "# Implementation plan\n\nTask granularity.\n\nPlan review.\n"}
ADDED = {REVIEWER: "reviewer line 1\n  Scope nobody asked for.\nreviewer line 2\n",
         SKILL: "# Implementation plan\n\nTask granularity.\n\n## Does it need to exist\n\nPlan review.\n"}
KIND_FIXTURES = {"plan-review": ["sr-knob", "sr-task", "sr-layer", "sr-control"],
                 "planner": ["sp-knob", "sp-task", "sp-layer", "sp-control"]}
LINE_RE = re.compile(r"^(s[pr]-[a-z]+) (baseline|candidate) s([0-9]+)-a([0-9]+)$")
STUB_PASS = "STUB_LOG,STUB_VALID,STUB_COST,STUB_TOUCH"

STUB_JUDGE = r'''"""A stand-in for tests/evals/lib/abjudge.py: pins(repo, kind) per the plan's Shared contracts."""
import glob
import hashlib
import json
import os


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def pins(repo, kind):
    items = {}
    for p in sorted(glob.glob(os.path.join(repo, "tests", "evals", "fixtures", "*", "items.json"))):
        with open(p) as f:
            if json.load(f).get("kind") == kind:
                items[os.path.basename(os.path.dirname(p))] = _sha(p)
    return {"model": "claude-sonnet-5-5", "argv": ["-p", "--model", "claude-sonnet-5-5", "--tools", ""],
            "cap_usd": 0.25, "rubric_sha256": _sha(os.path.join(repo, "tests", "evals", "judge", "rubric.md")),
            "items_sha256": items}
'''

STUB_RUNNER = r"""#!/usr/bin/env bash
set -euo pipefail
{
  printf 'RUN %s\n' "$1"
  for v in EVAL_ARM EVAL_SLOT EVAL_ATTEMPT EVAL_OUT EVAL_PLUGIN_DIR EVAL_MAX_BUDGET EVAL_CLAUDE_VERSION EVAL_MODEL AB_JUDGE; do
    printf '%s=%s\n' "$v" "${!v-<unset>}"
  done
} >> "$STUB_LOG"
printf '{"valid": %s, "cost_usd": %s}\n' "${STUB_VALID:-true}" "${STUB_COST:-0.5}" > "$EVAL_OUT/metrics.json"
if [ -n "${STUB_TOUCH:-}" ]; then  # something the next run's checks must catch
  printf 'changed during a run\n' >> "$STUB_TOUCH"
fi
"""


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


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def snapshot(root):
    """Every path under root with its bytes (None for a directory), to show nothing was written."""
    out = {}
    for d, dirs, files in os.walk(root):
        for n in dirs:
            out[os.path.relpath(os.path.join(d, n), root)] = None
        for n in files:
            with open(os.path.join(d, n), "rb") as f:
                out[os.path.relpath(os.path.join(d, n), root)] = f.read()
    return out


def expected_order(kind, runs=3):
    out = []
    for slot in range(1, runs + 1):
        for i, fx in enumerate(KIND_FIXTURES[kind]):
            arms = ["baseline", "candidate"] if (slot + i) % 2 == 0 else ["candidate", "baseline"]
            out += ["%s %s s%d-a1" % (fx, arm, slot) for arm in arms]
    return out


class KindCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="abkinds-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # The driver and run-ab.sh, copied beside a stand-in judge module.
        evals = os.path.join(self.tmp, "evals")
        os.makedirs(os.path.join(evals, "lib"))
        shutil.copyfile(REAL_DRIVER, os.path.join(evals, "lib", "abdriver.py"))
        shutil.copyfile(os.path.join(EVALS, "run-ab.sh"), os.path.join(evals, "run-ab.sh"))
        write(os.path.join(evals, "lib", "abjudge.py"), STUB_JUDGE)
        self.driver = os.path.join(evals, "lib", "abdriver.py")
        self.wrapper = os.path.join(evals, "run-ab.sh")
        self.repo = os.path.join(self.tmp, "repo")
        self.results = os.path.join(self.tmp, "results")
        self.arms = self.results + "-arms"
        self.log = os.path.join(self.tmp, "runner.log")
        self.claude = os.path.join(self.tmp, "claude")
        write(self.claude, "#!/bin/sh\necho '%s'\n" % VERSION)
        os.chmod(self.claude, 0o755)
        self.runner = os.path.join(self.tmp, "runner.sh")
        write(self.runner, STUB_RUNNER)

    def make_repo(self, without=()):
        """The base commit: the three plugin files (less those in without), README, the eight
        fixtures' items.json and the rubric; origin/main is that commit."""
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "T")
        git(self.repo, "config", "user.email", "t@example.invalid")
        for rel, text in BASE_TEXT.items():
            if rel not in without:
                write(os.path.join(self.repo, rel), text)
        write(os.path.join(self.repo, "README.md"), "readme\n")
        for kind, fixtures in KIND_FIXTURES.items():
            for fx in fixtures:
                write(self.items(fx), json.dumps({"kind": kind, "items": [{"id": "a", "kind": "x", "text": fx}]}))
        write(self.rubric(), "rubric v1\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.base)

    def items(self, fixture):
        return os.path.join(self.repo, "tests", "evals", "fixtures", fixture, "items.json")

    def rubric(self):
        return os.path.join(self.repo, "tests", "evals", "judge", "rubric.md")

    def cand_dir(self, name="cand", files=None):
        """A candidate directory holding files ({plugin path: text}; default both added-line files)."""
        d = os.path.join(self.tmp, name)
        os.makedirs(d)
        for rel, text in (ADDED if files is None else files).items():
            write(os.path.join(d, rel), text)
        return d

    def new_kind_args(self, kind="plan-review", cand=None, extra=()):
        if cand is None:
            cand = self.cand_dir(files=ADDED if kind == "plan-review" else {SKILL: ADDED[SKILL]})
        return ["--kind", kind, "--candidate-dir", cand, "--session-model", SESSION_MODEL] + list(extra)

    def drive(self, *args, results=None, wrapper=False, positional=True, base_env=None, **env_extra):
        env = dict(os.environ if base_env is None else base_env, **GIT_ENV)
        env.update(CLAUDE_BIN=self.claude, AB_RUNNER=self.runner, STUB_LOG=self.log, AB_PASS_ENV=STUB_PASS)
        env.update(env_extra)
        argv = ([results or self.results] if positional else []) + ["--repo", self.repo] + list(args)
        cmd = (["bash", self.wrapper] if wrapper else [sys.executable, "-I", self.driver]) + argv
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

    def exp(self):
        return json.loads(read(os.path.join(self.results, "experiment.json")))

    def put_attempt(self, fixture, arm, slot, attempt, metrics=None, raw=None, results=None):
        d = os.path.join(results or self.results, fixture, arm, "s%d-a%d" % (slot, attempt))
        os.makedirs(d)
        if raw is not None:
            write(os.path.join(d, "metrics.json"), raw)
        elif metrics is not None:
            write(os.path.join(d, "metrics.json"), json.dumps(metrics))
        return d

    def assert_refused_before_any_run(self, args, what, rc_want=1):
        """Refused by the dry run and by the start alike, naming what; nothing written, nothing run."""
        before = os.path.exists(self.results) and snapshot(self.results)
        calls = len(self.runner_calls())
        for extra in (("--dry-run",), ("--max-runs", "1")):
            rc, out, err = self.drive(*(extra + tuple(args)))
            self.assertEqual(rc, rc_want, out + err)
            self.assertIn(what, err)
            self.assertNotIn("Traceback", err)
            self.assertEqual(self.run_lines(out), [])
            if before is False:
                self.assertFalse(os.path.exists(self.results))
                self.assertFalse(os.path.exists(self.arms))
            else:
                self.assertEqual(snapshot(self.results), before)
        self.assertEqual(len(self.runner_calls()), calls)


class FlagRules(KindCase):
    def test_each_kind_takes_only_its_flags_and_a_new_kind_needs_its_two(self):
        self.make_repo()
        cand = self.cand_dir()
        for kind in ("plan-review", "planner"):
            with self.subTest(kind=kind, lacks="--candidate-dir"):
                self.assert_refused_before_any_run(["--kind", kind, "--session-model", SESSION_MODEL],
                                                   "needs --candidate-dir", 2)
            with self.subTest(kind=kind, lacks="--session-model"):
                self.assert_refused_before_any_run(["--kind", kind, "--candidate-dir", cand],
                                                   "needs --session-model", 2)
            for flag, value in (("--candidate-seat", os.path.join(self.repo, SEAT)), ("--seat-model", "opus")):
                with self.subTest(kind=kind, flag=flag):
                    self.assert_refused_before_any_run(
                        ["--kind", kind, "--candidate-dir", cand, "--session-model", SESSION_MODEL, flag, value],
                        "%s is not taken by the %s kind" % (flag, kind), 2)
        for flag, value in (("--run-cap", "2"), ("--candidate-dir", cand), ("--session-model", SESSION_MODEL)):
            for kind_args in ((), ("--kind", "implementer")):
                with self.subTest(implementer=flag, kind_args=kind_args):
                    self.assert_refused_before_any_run(list(kind_args) + [flag, value],
                                                       "%s is not taken by the implementer kind" % flag, 2)
        for kind_args in ((), ("--kind", "implementer")):
            with self.subTest(implementer="--accept-incomplete", kind_args=kind_args):
                self.assert_refused_before_any_run(list(kind_args) + ["--accept-incomplete"],
                                                   "--accept-incomplete is not taken by the implementer kind", 2)

    def test_a_run_cap_above_3_is_refused_and_3_is_taken(self):
        self.make_repo()
        cand = self.cand_dir(files={SKILL: ADDED[SKILL]})
        for value in ("3.01", "4"):
            with self.subTest(run_cap=value):
                self.assert_refused_before_any_run(self.new_kind_args("planner", cand, ["--run-cap", value]),
                                                   "--run-cap %s is above $3.00" % value, 2)
        rc, out, err = self.drive("--dry-run", *self.new_kind_args("planner", cand, ["--run-cap", "3"]))
        self.assertEqual(rc, 0, err)
        self.assertIn("run cap: $3.00 a session; worst case $3.75 a run", out)

    def test_an_unknown_kind_is_a_usage_error(self):
        self.make_repo()
        rc, out, err = self.drive("--dry-run", "--kind", "reviewer")
        self.assertEqual(rc, 2, out)
        self.assertIn("--kind", err)


class CandidateDirectory(KindCase):
    def test_bad_candidate_directories_are_refused_naming_the_file(self):
        self.make_repo()
        outside = os.path.join(self.tmp, "outside")
        write(os.path.join(outside, "reviewer.md"), ADDED[REVIEWER])
        cases = [
            ("not on the list", "planner", {SKILL: ADDED[SKILL], REVIEWER: ADDED[REVIEWER]}, None,
             [os.path.join("NAME", REVIEWER), "which a planner candidate may not change"]),
            ("the seat, for a new kind", "plan-review", {SEAT: "seat v1\nmore\n"}, None,
             [os.path.join("NAME", SEAT), "which a plan-review candidate may not change"]),
            ("a base line changed", "plan-review", {REVIEWER: "reviewer line 1\nreviewer line TWO\n"}, None,
             [os.path.join("NAME", REVIEWER), "is not the base's %s plus added lines" % REVIEWER]),
            ("a base line removed", "planner", {SKILL: ADDED[SKILL].replace("Plan review.\n", "")}, None,
             [os.path.join("NAME", SKILL), "plus added lines"]),
            ("no line added", "planner", {SKILL: BASE_TEXT[SKILL]}, None,
             [os.path.join("NAME", SKILL), "adds no line"]),
            ("no file", "planner", {}, None, ["NAME holds no file"]),
            ("a link inside", "plan-review", {SKILL: ADDED[SKILL]}, ("agents/reviewer.md", "../" + SKILL),
             [os.path.join("NAME", REVIEWER), "symbolic link", "inside the candidate"]),
            ("a link leaving the directory", "plan-review", {SKILL: ADDED[SKILL]}, ("agents", outside),
             [os.path.join("NAME", "agents"), "symbolic link", "a path that leaves"]),
        ]
        for n, (label, kind, files, link, wants) in enumerate(cases):
            with self.subTest(label):
                cand = self.cand_dir("cand%d" % n, files)
                if link is not None:
                    path = os.path.join(cand, link[0])
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    os.symlink(link[1], path)
                args = ["--kind", kind, "--candidate-dir", cand, "--session-model", SESSION_MODEL]
                for want in wants:
                    self.assert_refused_before_any_run(args, want.replace("NAME", cand))

    def test_a_file_the_base_commit_lacks_is_refused_naming_it(self):
        self.make_repo(without=(REVIEWER,))
        cand = self.cand_dir()
        self.assert_refused_before_any_run(
            self.new_kind_args("plan-review", cand),
            "candidate file %s is %s, which does not exist at the base commit %s"
            % (os.path.join(cand, REVIEWER), REVIEWER, self.base))

    def test_the_judge_pins_must_cover_exactly_the_kind_s_fixtures(self):
        self.make_repo()
        cand = self.cand_dir()
        os.remove(self.items("sr-layer"))
        self.assert_refused_before_any_run(self.new_kind_args("plan-review", cand),
                                           "the judge's pins cover the fixtures sr-control, sr-knob, sr-task, "
                                           "not the plan-review fixtures")
        write(self.items("sr-layer"), json.dumps({"kind": "plan-review", "items": []}))
        write(self.items("sr-extra"), json.dumps({"kind": "plan-review", "items": []}))
        self.assert_refused_before_any_run(self.new_kind_args("plan-review", cand), "sr-extra")
        os.remove(self.items("sr-extra"))
        rc, out, err = self.drive("--dry-run", *self.new_kind_args("plan-review", cand))
        self.assertEqual(rc, 0, err)


class Accepted(KindCase):
    def test_a_first_start_records_the_contract_keys_and_the_arms_differ_in_exactly_the_candidate(self):
        self.make_repo()
        for kind, files in (("plan-review", ADDED), ("planner", {SKILL: ADDED[SKILL]})):
            with self.subTest(kind=kind):
                for p in (self.results, self.arms):
                    shutil.rmtree(p, True)
                cand = self.cand_dir("cand-" + kind, files)
                rc, out, err = self.drive("--max-runs", "0", *self.new_kind_args(kind, cand))
                self.assertEqual(rc, 0, err)
                exp = self.exp()
                self.assertEqual(sorted(exp), sorted([
                    "base_commit", "claude_version", "cap_usd", "reserve_usd", "run_cap_usd",
                    "baseline_tree_sha256", "runs", "kind", "session_model", "candidate_dir",
                    "candidate_copy", "candidate_files", "judge"]))
                for absent in ("seat_copy", "seat_sha256", "seat_model", "candidate_seat"):
                    self.assertNotIn(absent, exp)
                self.assertEqual((exp["kind"], exp["session_model"], exp["run_cap_usd"], exp["runs"]),
                                 (kind, SESSION_MODEL, 2, 3))
                self.assertEqual((exp["candidate_dir"], exp["candidate_copy"]), (cand, "candidate"))
                self.assertEqual(exp["candidate_files"], {rel: sha(text) for rel, text in files.items()})
                self.assertEqual(exp["judge"]["rubric_sha256"], sha("rubric v1\n"))
                self.assertEqual(sorted(exp["judge"]["items_sha256"]), sorted(KIND_FIXTURES[kind]))
                self.assertEqual(exp["judge"]["cap_usd"], 0.25)
                for rel, text in files.items():
                    self.assertEqual(read(os.path.join(self.results, "candidate", rel)), text)
                    self.assertEqual(read(os.path.join(self.arms, "candidate", rel)), text)
                    self.assertEqual(read(os.path.join(self.arms, "baseline", rel)), BASE_TEXT[rel])
                b, c = (snapshot(os.path.join(self.arms, a)) for a in ("baseline", "candidate"))
                self.assertEqual(sorted(p for p in set(b) | set(c) if b.get(p) != c.get(p)), sorted(files))
                self.assertEqual(sorted(b), sorted(["README.md", "agents", "agents/implementer.md",
                                                    "agents/reviewer.md", "skills", "skills/implementation-plan",
                                                    SKILL]))

    def test_the_settings_printout_and_the_run_order(self):
        self.make_repo()
        cand = self.cand_dir(files={SKILL: ADDED[SKILL]})
        rc, out, err = self.drive("--dry-run", *self.new_kind_args("planner", cand, ["--cap", "40", "--reserve", "0"]))
        self.assertEqual(rc, 0, err)
        keep = ("settings:", "kind:", "session model:", "seat model:", "runs per cell:", "cost limit:",
                "run cap:", "candidate")
        self.assertEqual([ln for ln in out.splitlines() if ln.startswith(keep)], [
            "settings: for a first start", "kind: planner", "session model: claude-opus-5-5", "runs per cell: 3",
            "cost limit: $40.00, reserve $0.00 (runs stop before passing $40.00)",
            "run cap: $2.00 a session; worst case $2.75 a run (the run cap and 3 judge calls)",
            "candidate directory: %s" % cand])
        self.assertEqual(self.run_lines(out), expected_order("planner"))
        rc, out, err = self.drive("--max-runs", "1", *self.new_kind_args("planner", cand, ["--cap", "40", "--reserve", "0"]))
        self.assertEqual(rc, 0, err)
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("settings: recorded in experiment.json\nkind: planner\nsession model: claude-opus-5-5\n", out)
        self.assertIn("candidate directory: the stored copy %s, first taken from %s\n"
                      % (os.path.join(self.results, "candidate"), cand), out)
        self.assertEqual(self.run_lines(out), expected_order("planner")[1:])

    def test_the_wrapper_passes_the_new_flags_through(self):
        self.make_repo()
        cand = self.cand_dir()
        rc, out, err = self.drive("--dry-run", *self.new_kind_args("plan-review", cand, ["--run-cap", "2.5"]),
                                  wrapper=True)
        self.assertEqual(rc, 0, err)
        self.assertIn("kind: plan-review", out)
        self.assertIn("run cap: $2.50 a session; worst case $3.25 a run", out)
        self.assertEqual(self.run_lines(out), expected_order("plan-review"))


class ArmCheckForAFileSet(unittest.TestCase):
    """The arm check, generalised: the arms must differ in exactly the candidate's paths."""

    def setUp(self):
        sys.path.insert(0, os.path.join(EVALS, "lib"))
        self.addCleanup(sys.path.remove, os.path.join(EVALS, "lib"))
        import abdriver
        self.check = abdriver.check_arms
        self.tmp = tempfile.mkdtemp(prefix="abkinds-arms-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.a, self.b = os.path.join(self.tmp, "baseline"), os.path.join(self.tmp, "candidate")
        for d in (self.a, self.b):
            for rel, text in BASE_TEXT.items():
                write(os.path.join(d, rel), text)
        for rel, text in ADDED.items():
            write(os.path.join(self.b, rel), text)

    def test_exactly_the_candidate_paths_pass(self):
        self.assertEqual(self.check(self.a, self.b, (REVIEWER, SKILL)), [])

    def test_another_differing_file_refuses(self):
        write(os.path.join(self.b, SEAT), "seat v2\n")
        problems = self.check(self.a, self.b, (REVIEWER, SKILL))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("differ outside %s, %s: %s" % (REVIEWER, SKILL, SEAT), problems[0])

    def test_a_candidate_path_that_does_not_differ_refuses(self):
        write(os.path.join(self.b, REVIEWER), BASE_TEXT[REVIEWER])
        problems = self.check(self.a, self.b, (REVIEWER, SKILL))
        self.assertEqual(problems, ["%s does not differ between the arms" % REVIEWER])


class Resume(KindCase):
    def start(self, kind="plan-review", extra=("--run-cap", "2.5", "--cap", "30", "--reserve", "1")):
        self.cand = self.cand_dir(files=ADDED if kind == "plan-review" else {SKILL: ADDED[SKILL]})
        self.flags = self.new_kind_args(kind, self.cand, extra)
        rc, out, err = self.drive("--max-runs", "1", *self.flags)
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 1)

    def test_a_resume_with_any_changed_setting_is_refused_naming_the_flag(self):
        self.make_repo()
        self.start()
        other = self.cand_dir("other", {REVIEWER: ADDED[REVIEWER]})
        for flag, value, words in (
                ("--kind", "planner", "--kind planner differs from the recorded kind plan-review"),
                ("--kind", "implementer", "--kind implementer differs from the recorded kind plan-review"),
                ("--session-model", "claude-fable-5-2",
                 "--session-model claude-fable-5-2 differs from the recorded session_model claude-opus-5-5"),
                ("--runs", "5", "--runs 5 differs from the recorded runs 3"),
                ("--cap", "31", "--cap 31 differs from the recorded cap_usd 30"),
                ("--reserve", "0", "--reserve 0 differs from the recorded reserve_usd 1"),
                ("--run-cap", "2", "--run-cap 2 differs from the recorded run_cap_usd 2.5"),
                ("--candidate-dir", other, "--candidate-dir %s is not the recorded candidate: it differs in %s"
                 % (other, SKILL))):
            with self.subTest(flag=flag, value=value):
                self.assert_refused_before_any_run([flag, value], words)
        # The same values, the candidate from another path with the same files, are accepted.
        same = self.cand_dir("same")
        rc, out, err = self.drive("--max-runs", "1", *(self.flags[:3] + [same] + self.flags[4:]))
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 2)

    def test_a_changed_judge_pin_is_refused_on_a_resume(self):
        self.make_repo()
        self.start()
        write(self.rubric(), "rubric v2\n")
        self.assert_refused_before_any_run([], "differ from the recorded ones (rubric_sha256)")
        write(self.rubric(), "rubric v1\n")
        write(self.items("sr-task"), json.dumps({"kind": "plan-review", "items": []}))
        self.assert_refused_before_any_run([], "differ from the recorded ones (items_sha256 of sr-task)")
        # Another kind's items are not this experiment's pins.
        git(self.repo, "checkout", "-q", "--", "tests")
        write(self.items("sp-task"), json.dumps({"kind": "planner", "items": []}))
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 2)

    def test_a_judge_pin_changed_during_a_run_stops_the_next_one(self):
        self.make_repo()
        self.start()
        rc, out, err = self.drive("--max-runs", "3", STUB_TOUCH=self.rubric())
        self.assertEqual(rc, 1, out)
        self.assertIn("rubric_sha256", err)
        self.assertEqual(len(self.runner_calls()), 2)

    def test_a_stored_candidate_file_changed_on_disk_is_refused(self):
        self.make_repo()
        self.start()
        stored = os.path.join(self.results, "candidate", SKILL)
        write(stored, ADDED[SKILL] + "tampered\n")
        self.assert_refused_before_any_run([], "the stored candidate file %s has sha256" % stored)
        os.remove(stored)
        self.assert_refused_before_any_run([], "the stored candidate file %s cannot be read" % stored)

    def test_a_candidate_arm_file_edited_between_runs_is_refused_before_the_next_run(self):
        self.make_repo()
        self.start()
        arm_file = os.path.join(self.arms, "candidate", REVIEWER)
        rc, out, err = self.drive("--max-runs", "3", STUB_TOUCH=arm_file)
        self.assertEqual(rc, 1, out)
        self.assertIn("the candidate arm's %s has sha256" % REVIEWER, err)
        self.assertEqual(len(self.runner_calls()), 2)

    def test_a_missing_candidate_arm_is_rebuilt_from_the_stored_copy(self):
        self.make_repo()
        self.start()
        shutil.rmtree(self.cand)
        shutil.rmtree(os.path.join(self.arms, "candidate"))
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        self.assertIn("built arm %s" % os.path.join(self.arms, "candidate"), out)
        for rel, text in ADDED.items():
            self.assertEqual(read(os.path.join(self.arms, "candidate", rel)), text)
        self.assertEqual(len(self.runner_calls()), 2)


class RunnerEnvironment(KindCase):
    def test_the_runner_gets_the_recorded_session_model_and_run_cap(self):
        self.make_repo()
        cand = self.cand_dir()
        rc, out, err = self.drive("--max-runs", "1", *self.new_kind_args("plan-review", cand, ["--run-cap", "2.5"]),
                                  AB_JUDGE="/stand/in/judge")
        self.assertEqual(rc, 0, err)
        rc, out, err = self.drive("--max-runs", "1", AB_JUDGE="/stand/in/judge")  # a resume: the record
        self.assertEqual(rc, 0, err)
        calls = self.runner_calls()
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual((call["EVAL_MODEL"], call["EVAL_MAX_BUDGET"], call["AB_JUDGE"]),
                             (SESSION_MODEL, "2.5", "/stand/in/judge"))
        self.assertEqual([c["fixture"] for c in calls], ["sr-knob", "sr-knob"])

    def test_the_implementer_kind_gives_no_session_model_and_the_fixed_budget(self):
        self.make_repo()
        write(os.path.join(self.repo, SEAT), "seat v1\nadded\n")
        rc, out, err = self.drive("--max-runs", "1")
        self.assertEqual(rc, 0, err)
        call = self.runner_calls()[0]
        self.assertEqual((call["fixture"], call["EVAL_MODEL"], call["EVAL_MAX_BUDGET"]), ("ab-reuse", "<unset>", "2"))
        self.assertNotIn("kind", self.exp())


class SessionLaunch(unittest.TestCase):
    """run-eval.sh's claude call, on a copy of the script; the stand-in claude records its arguments
    and environment."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="abkinds-launch-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        evals = os.path.join(self.tmp, "repo", "tests", "evals")
        self.script = os.path.join(evals, "run-eval.sh")
        os.makedirs(evals)
        shutil.copyfile(os.path.join(EVALS, "run-eval.sh"), self.script)
        fx = os.path.join(evals, "fixtures", "probe")
        write(os.path.join(fx, "prompt.txt"), "do nothing\n")
        write(os.path.join(fx, "check.py"), "print('check: ok')\n")
        write(os.path.join(fx, "seed", "README.md"), "seed\n")
        self.plugin = os.path.join(self.tmp, "plugin")
        write(os.path.join(self.plugin, ".claude-plugin", "plugin.json"), '{"name": "fablepowers"}\n')
        self.dump = os.path.join(self.tmp, "claude-call.json")
        self.claude = os.path.join(self.tmp, "fake-claude")
        write(self.claude, "#!%s\nimport json, os, sys\njson.dump({'argv': sys.argv[1:], 'env': dict(os.environ)}, "
                           "open(%r, 'w'))\n" % (sys.executable, self.dump))
        os.chmod(self.claude, 0o755)
        os.makedirs(os.path.join(self.tmp, "t"))
        os.makedirs(os.path.join(self.tmp, "home"))

    def launch(self, **extra):
        env = {"PATH": os.environ["PATH"], "HOME": os.path.join(self.tmp, "home"),
               "FABLEPOWERS_PYTHON": sys.executable, "TMPDIR": os.path.join(self.tmp, "t"),
               "CLAUDE_CONFIG_DIR": os.path.join(self.tmp, "config"), "CLAUDE_BIN": self.claude,
               "EVAL_PLUGIN_DIR": self.plugin, "EVAL_OUT": os.path.join(self.tmp, "out"),
               "AB_JUDGE": "/stand/in/judge"}
        env.update(GIT_ENV)
        env.update(extra)
        p = subprocess.run(["bash", self.script, "probe"], cwd=self.tmp, env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout)
        return json.loads(read(self.dump))

    def test_eval_model_becomes_model_and_ab_judge_never_reaches_the_session(self):
        got = self.launch(EVAL_MODEL="claude-fable-5-2", EVAL_MAX_BUDGET="2.5")
        argv = got["argv"]
        self.assertEqual(argv.count("--model"), 1)
        self.assertEqual(argv[argv.index("--model") + 1], "claude-fable-5-2")
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "2.5")
        self.assertNotIn("AB_JUDGE", got["env"])
        self.assertNotIn("EVAL_MODEL", got["env"])

    def test_without_eval_model_the_call_has_no_model_flag(self):
        for extra in ({}, {"EVAL_MODEL": ""}):
            with self.subTest(extra=extra):
                got = self.launch(**extra)
                self.assertNotIn("--model", got["argv"])
                self.assertNotIn("AB_JUDGE", got["env"])
                self.assertEqual(got["argv"][0], "-p")
                self.assertEqual(got["argv"][got["argv"].index("--max-budget-usd") + 1], "3")


class WorstCase(KindCase):
    """Worst case for one run: run cap $2 + 3 x the judge's $0.25 = $2.75."""

    def first_start(self, *extra):
        cand = self.cand_dir()
        self.flags = self.new_kind_args("plan-review", cand, ["--reserve", "0"] + list(extra))

    def test_a_run_starts_only_when_its_worst_case_fits(self):
        self.make_repo()
        # $2 a run under $10: after 4 runs $8 spent, and $8 + $2.75 passes $10 (the run cap alone would not).
        self.first_start("--cap", "10")
        rc, out, err = self.drive("--max-runs", "30", *self.flags, STUB_COST="2")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 4)
        self.assertIn("INCOMPLETE for budget: $8.00 spent; one more run at its $2.75 worst case would pass "
                      "$10.00", out)

    def test_a_worst_case_exactly_at_the_limit_still_starts(self):
        self.make_repo()
        self.first_start("--cap", "10.75")
        rc, out, err = self.drive("--max-runs", "30", *self.flags, STUB_COST="2")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 5)
        self.assertIn("INCOMPLETE for budget: $10.00 spent", out)

    def test_a_run_whose_cost_is_null_is_charged_the_worst_case(self):
        self.make_repo()
        # Charged $2.75 each: two runs ($5.50) fit under $6, a third would pass it.
        self.first_start("--cap", "6")
        rc, out, err = self.drive("--max-runs", "30", *self.flags, STUB_COST="null")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.runner_calls()), 2)
        self.assertIn("INCOMPLETE for budget: $5.50 spent", out)

    def test_unreadable_and_null_cost_attempts_are_charged_the_worst_case_by_the_dry_run(self):
        self.make_repo()
        self.first_start("--cap", "10")
        rc, out, err = self.drive("--max-runs", "0", *self.flags)
        self.assertEqual(rc, 0, err)
        rc, out, err = self.drive("--dry-run")
        self.assertIn("owed: 24 run(s); 3 of them fit under the cost limit if each costs its $2.75 worst case",
                      out)
        self.put_attempt("sr-knob", "candidate", 1, 1, raw='{"valid": tr')
        self.put_attempt("sr-knob", "candidate", 1, 2, {"valid": True, "cost_usd": None})
        self.put_attempt("sr-task", "baseline", 1, 1, {"valid": True})
        self.put_attempt("sr-task", "candidate", 1, 1, {"valid": True, "cost_usd": 1})
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("spent: $9.25", out)  # 2.75 x 3 + 1
        self.assertIn("owed: 21 run(s); 0 of them fit", out)
        self.assertIn("INCOMPLETE for budget: $9.25 spent; one more run at its $2.75 worst case would pass", out)

    def test_the_dry_run_counts_a_judging_again_before_the_runs(self):
        self.make_repo()
        self.first_start("--cap", "10")
        rc, out, err = self.drive("--max-runs", "0", *self.flags)
        self.assertEqual(rc, 0, err)
        # an attempt awaiting its judge, $1.50 spent: its judging again ($0.75) fits the $8.50 left, and
        # leaves $7.75, room for two runs at $2.75 (three without the judging)
        self.put_attempt("sr-knob", "candidate", 1, 1, {"valid": False, "judge_cannot_answer": True, "cost_usd": 1.5})
        rc, out, err = self.drive("--dry-run")
        self.assertEqual(rc, 0, err)
        lines = out.splitlines()
        self.assertIn("judge again: sr-knob candidate s1-a1", lines)
        self.assertNotIn("sr-knob candidate s1-a2", lines)
        self.assertIn("judge again: 1 stopped run(s); 1 of them fit under the cost limit if each costs its $0.75"
                      " worst case (3 judge calls), counted before the runs", out)
        self.assertIn("owed: 23 run(s); 2 of them fit", out)


class SizeFrom(KindCase):
    """m = 1 (pilot runs at $0.50 and $1.50), w = $2.75: 40 runs need 39 x 1.15 + 2.75 = $47.60,
    24 runs need 23 x 1.15 + 2.75 = $29.20."""

    def setUp(self):
        super().setUp()
        self.make_repo()
        self.pilot = os.path.join(self.tmp, "pilot")
        self.put_attempt("sp-knob", "baseline", 1, 1, {"valid": True, "cost_usd": 0.5}, results=self.pilot)
        self.put_attempt("sp-control", "candidate", 1, 1, {"valid": True, "cost_usd": 1.5}, results=self.pilot)

    def size(self, *args, **kw):
        return self.drive("--size-from", self.pilot, *args, positional=False, **kw)

    def per_cell(self, out):
        return [ln for ln in out.splitlines() if ln.startswith("runs per cell:")]

    def test_each_side_of_both_boundaries(self):
        for cap, run_cap, want in (("47.6", None, "5"), ("47.59", None, "3"), ("29.2", None, "3"),
                                   ("29.19", None, "none"), ("48.6", "3", "5"), ("48.59", "3", "3"),
                                   ("30.2", "3", "3"), ("30.19", "3", "none")):
            with self.subTest(cap=cap, run_cap=run_cap):
                before = snapshot(self.tmp)
                extra = ["--run-cap", run_cap] if run_cap else []
                rc, out, err = self.size("--kind", "planner", "--cap", cap, *extra)
                self.assertEqual(rc, 0, err)
                self.assertEqual(self.per_cell(out), ["runs per cell: %s" % want])
                self.assertEqual(snapshot(self.tmp), before)  # it writes nothing
        self.assertEqual(self.runner_calls(), [])

    def test_unreadable_attempts_are_left_out_and_a_null_cost_counts_as_the_worst_case(self):
        self.put_attempt("sp-task", "baseline", 1, 1, raw="not json", results=self.pilot)
        rc, out, err = self.size("--kind", "planner", "--cap", "47.6", wrapper=True)
        self.assertEqual(rc, 0, err)
        self.assertIn("2 readable attempt(s), 1 unreadable and left out; mean cost $1.00", out)
        self.assertEqual(self.per_cell(out), ["runs per cell: 5"])
        self.put_attempt("sp-task", "candidate", 1, 1, {"valid": False, "cost_usd": None}, results=self.pilot)
        rc, out, err = self.size("--kind", "planner", "--cap", "47.6")
        self.assertEqual(rc, 0, err)
        self.assertIn("3 readable attempt(s)", out)  # mean (0.5 + 1.5 + 2.75) / 3
        self.assertEqual(self.per_cell(out), ["runs per cell: 3"])

    def test_no_readable_attempt_is_refused(self):
        rc, out, err = self.size("--kind", "plan-review", "--cap", "55")  # the pilot holds planner fixtures
        self.assertEqual(rc, 1, out)
        self.assertIn("holds no readable plan-review attempt", err)
        self.assertEqual(self.per_cell(out), [])

    def test_its_usage(self):
        for args, positional, words in ((("--cap", "40"), False, "--size-from needs --kind"),
                                        (("--kind", "implementer", "--cap", "40"), False, "--size-from needs --kind"),
                                        (("--kind", "planner"), False, "--size-from needs --cap"),
                                        (("--kind", "planner", "--cap", "40"), True, "takes no results directory")):
            with self.subTest(args=args, positional=positional):
                rc, out, err = self.drive("--size-from", self.pilot, *args, positional=positional)
                self.assertEqual(rc, 2, out)
                self.assertIn(words, err)
        self.assertFalse(os.path.exists(self.results))


class SavedImplementerExperiments(unittest.TestCase):
    """Criterion 1: the committed Opus experiment (no kind, no new key) dry-runs as at the base commit."""

    BASE_OUTPUT = """base commit: b4dbd637828e51a8a8640959bf9fc04e2657fcec (recorded)
claude version: 2.1.341 (Claude Code)
settings: recorded in experiment.json
seat model: none (the seat's own pin)
runs per cell: 3
cost limit: $45.00, reserve $3.00 (runs stop before passing $42.00)
candidate seat: this checkout's agents/implementer.md
owed: 0 run(s); 0 of them fit under the cost limit if each costs its $2.00 cap
spent: $19.60
"""

    def test_the_opus_fixture_dry_runs_with_its_base_commit_output(self):
        tmp = tempfile.mkdtemp(prefix="abkinds-opus-")
        self.addCleanup(shutil.rmtree, tmp, True)
        results = os.path.join(tmp, "opus")
        shutil.copytree(OPUS_FIXTURE, results)
        exp = json.loads(read(os.path.join(results, "experiment.json")))
        for key in ("kind", "session_model", "candidate_dir", "candidate_files", "judge"):
            self.assertNotIn(key, exp)
        claude = os.path.join(tmp, "claude")
        write(claude, "#!/bin/sh\necho '2.1.341 (Claude Code)'\n")
        os.chmod(claude, 0o755)
        env = dict(os.environ, CLAUDE_BIN=claude, **GIT_ENV)
        p = subprocess.run([sys.executable, "-I", REAL_DRIVER, results, "--repo", THIS_REPO, "--dry-run"],
                           env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=120)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertEqual(p.stdout, self.BASE_OUTPUT)


if __name__ == "__main__":
    unittest.main()
