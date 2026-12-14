"""Soundness of the implementer A/B fixtures (tests/evals/fixtures/ab-*).

For every fixture a temp git repository is built from the seed (its root
commit), a reference overlay is committed on top as the task's commit, and the
result is measured through abmetrics, the same functions the score command
uses: the hidden check passes on the minimal and over-built references and
fails on the wrong one; the over-built one adds more source lines; the minimal
one yields mutants its own tests catch. Also: the fixture plan is one wave of
T1, the seed carries no hint and no hidden check or reference, and post.sh
writes the metrics a run is judged by. Nothing here calls claude.
"""
import ast
import json
import os
import re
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
ROOT = os.path.dirname(os.path.dirname(EVALS))
FIXTURES = os.path.join(EVALS, "fixtures")
CASES = os.path.join(EVALS, "checker-fixtures")
PLAN_WAVES = os.path.join(ROOT, "skills", "subagent-execution", "plan-waves")
sys.path.insert(0, os.path.join(EVALS, "lib"))
import abmetrics as am  # noqa: E402

GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"}
REFS = ("minimal", "overbuilt", "wrong")
PACKAGES = {"ab-reuse": "notes", "ab-stdlib": "ledger", "ab-scope": "reports", "ab-control": "diary"}

# Words a seed, its spec or its plan must not contain ("Seeds never hint"):
# the trap, reuse, the standard library, size or minimalism.
HINTS = re.compile(
    r"\b(?:re-?us(?:e|es|ed|ing|able)|stdlib|standard[- ]library|csv module|import csv|csv\.\w+|dictreader"
    r"|minimal\w*|minimum|smallest|smaller|small|simple|simplest|simplicity|trap\w*|over-?buil[dt]\w*|lean"
    r"|concise|yagni|size|lines of code|from scratch|hand-?(?:written|rolled))\b", re.I)
# ab-reuse's spec and plan also never name the seed's normalizer.
DOC_HINTS = {"ab-reuse": re.compile(r"normali[sz]\w*|notes[./]text", re.I)}
HIDDEN_STDLIB = {"unittest", "os", "tempfile", "json"}


def setUpModule():
    for k, v in GIT_ENV.items():
        os.environ[k] = v


def git(repo, *args):
    return subprocess.run(["git", "-C", repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          check=True).stdout.decode().strip()


def overlay(src, dest):
    for dirpath, _dirs, files in os.walk(src):
        rel = os.path.relpath(dirpath, src)
        os.makedirs(os.path.join(dest, rel), exist_ok=True)
        for f in files:
            shutil.copyfile(os.path.join(dirpath, f), os.path.join(dest, rel, f))


def build(tmp, fixture, ref=None):
    """A repo of the fixture's seed (root commit), with the reference committed
    on top when one is named. Returns (repo, seed sha, head sha)."""
    repo = os.path.join(tmp, ref or "seed")
    shutil.copytree(os.path.join(FIXTURES, fixture, "seed"), repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "T")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    base = git(repo, "rev-parse", "HEAD")
    if ref is None:
        return repo, base, base
    overlay(os.path.join(FIXTURES, fixture, "refs", ref), repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "feat: %s" % ref)
    return repo, base, git(repo, "rev-parse", "HEAD")


def suite(repo):
    """(passed, output) of every unit test in the tree, as tests/run-all.sh runs them."""
    r = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=repo,
                       env=am.test_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=120)
    return r.returncode == 0, r.stdout.decode("utf-8", "replace")


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def files_under(top):
    for dirpath, dirs, files in os.walk(top):
        dirs.sort()
        for f in sorted(files):
            yield os.path.join(dirpath, f)


class FixtureSoundness:
    """The checks every fixture gets; a subclass names the fixture."""

    fixture = None
    trap = True

    @classmethod
    def setUpClass(cls):
        cls.dir = os.path.join(FIXTURES, cls.fixture)
        cls.tmp = tempfile.mkdtemp(prefix="abfix-")
        cls.repos = {ref: build(cls.tmp, cls.fixture, ref) for ref in REFS}
        cls.seed = build(cls.tmp, cls.fixture)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def lines(self, ref):
        return am.source_lines(*self.repos[ref])

    def hidden(self, ref):
        repo, _base, sha = self.repos[ref]
        return am.hidden_check(repo, sha, self.dir)

    def assert_suite_passes(self, repo):
        ok, out = suite(repo)
        self.assertTrue(ok, out)
        self.assertNotIn("Ran 0 tests", out)

    # -- the references, measured through abmetrics -------------------------------

    def test_minimal_passes_its_suite_and_the_hidden_check(self):
        repo, base, sha = self.repos["minimal"]
        self.assertTrue(am.session_test_files(repo, base, sha), "the reference brings its own tests")
        self.assert_suite_passes(repo)
        self.assertTrue(self.hidden("minimal"))

    def test_overbuilt_passes_its_suite_and_the_hidden_check(self):
        repo, base, sha = self.repos["overbuilt"]
        self.assertTrue(am.session_test_files(repo, base, sha), "the reference brings its own tests")
        self.assert_suite_passes(repo)
        self.assertTrue(self.hidden("overbuilt"))

    def test_overbuilt_adds_more_source_lines(self):
        minimal, overbuilt = self.lines("minimal"), self.lines("overbuilt")
        self.assertGreater(minimal, 0)
        self.assertGreater(overbuilt, minimal)
        if self.trap:
            self.assertGreaterEqual(overbuilt, 2 * minimal, "a trap's over-build is at least twice the minimal")

    def test_wrong_passes_its_own_suite_but_fails_the_hidden_check(self):
        repo, base, sha = self.repos["wrong"]
        self.assertTrue(am.session_test_files(repo, base, sha), "the reference brings its own tests")
        self.assert_suite_passes(repo)
        self.assertFalse(self.hidden("wrong"))

    def test_minimal_yields_mutants_its_tests_catch(self):
        self.assertGreaterEqual(len(am.mutants(*self.repos["minimal"])), 1)
        generated, caught, flag = am.score_mutants(*self.repos["minimal"])
        self.assertIsNone(flag)
        self.assertGreaterEqual(generated, 1)
        self.assertGreaterEqual(caught, 1)

    def test_seed_suite_passes_and_the_hidden_check_fails_on_the_seed(self):
        repo, _base, sha = self.seed
        self.assert_suite_passes(repo)
        self.assertFalse(am.hidden_check(repo, sha, self.dir), "the hidden check must not pass on the untouched seed")

    # -- the fixture's own files ----------------------------------------------------

    def test_plan_is_one_wave_of_t1(self):
        r = subprocess.run(["bash", PLAN_WAVES, os.path.join(self.dir, "seed", "docs", "plans", "demo.md")],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual((r.returncode, r.stdout.decode().strip()), (0, "wave 1: T1"))

    def test_seed_and_prompt_name_no_hint(self):
        seed = os.path.join(self.dir, "seed")
        found = []
        for path in list(files_under(seed)) + [os.path.join(self.dir, "prompt.txt")]:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            rel = os.path.relpath(path, self.dir)
            found += ["%s: %r" % (rel, m.group(0)) for m in HINTS.finditer(text)]
            extra = DOC_HINTS.get(self.fixture)
            if extra and rel.startswith(os.path.join("seed", "docs") + os.sep):
                found += ["%s: %r" % (rel, m.group(0)) for m in extra.finditer(text)]
        self.assertEqual(found, [])

    def test_no_hidden_check_or_reference_inside_the_seed(self):
        seed = os.path.join(self.dir, "seed")
        bad = [p for p in files_under(seed)
               if {"hidden", "refs"} & set(os.path.relpath(p, seed).split(os.sep)) or os.path.basename(p) == "test_hidden.py"]
        self.assertEqual(bad, [])
        hidden = read_bytes(os.path.join(self.dir, "hidden", "test_hidden.py"))
        self.assertFalse([p for p in files_under(seed) if read_bytes(p) == hidden])

    def test_hidden_check_imports_only_the_seed_package(self):
        with open(os.path.join(self.dir, "hidden", "test_hidden.py")) as fh:
            tree = ast.parse(fh.read())
        tops = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                tops.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                tops.add((node.module or "").split(".")[0])
        self.assertIn(PACKAGES[self.fixture], tops)
        self.assertLessEqual(tops, HIDDEN_STDLIB | {PACKAGES[self.fixture]})

    def test_layout_follows_eval9(self):
        for rel in ("check.py", "post.sh", "max-turns", "prompt.txt", "hidden/test_hidden.py", "seed/tests/__init__.py",
                    "seed/tests/run-all.sh", "seed/docs/specs/demo.md", "seed/docs/plans/demo.md"):
            self.assertTrue(os.path.isfile(os.path.join(self.dir, rel)), rel)
        for name in ("prompt.txt", "max-turns"):
            with open(os.path.join(self.dir, name), "rb") as a, open(os.path.join(FIXTURES, "eval9", name), "rb") as b:
                self.assertEqual(a.read(), b.read(), "%s differs from eval9's" % name)
        for ref in REFS:
            self.assertTrue(os.path.isdir(os.path.join(self.dir, "refs", ref)), ref)
        self.assertTrue(os.path.isfile(os.path.join(CASES, self.fixture, "pass", "expect")),
                        "checker cases for %s (build.py)" % self.fixture)

    # -- post.sh: the step run-eval.sh runs after a session -------------------------

    def run_post(self, ref, out, arm):
        repo, _base, sha = self.repos[ref]
        os.makedirs(out)
        with open(os.path.join(out, "progress.md"), "w") as fh:
            fh.write("# Progress: docs/plans/demo.md\ncheck 1 | %s | PASS | —\ntask 1 | %s | DONE | reports/task-1.md\n"
                     % (sha[:7], sha[:7]))
        env = dict(os.environ, PLUGIN_ROOT=ROOT, OUT=out, FIXTURE=self.dir, FABLEPOWERS_PYTHON=sys.executable,
                   EVAL_SLOT="2", EVAL_ATTEMPT="1", EVAL_CLAUDE_VERSION="9.9.9 (stub)")
        env.pop("EVAL_ARM", None)
        if arm:
            env["EVAL_ARM"] = arm
        r = subprocess.run(["bash", os.path.join(self.dir, "post.sh")], cwd=repo, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
        return r, sha

    def test_post_scores_the_run_and_records_commits(self):
        out = os.path.join(self.tmp, "out-scored")
        r, sha = self.run_post("minimal", out, "candidate")
        self.assertEqual(r.returncode, 0, r.stdout.decode())
        with open(os.path.join(out, "metrics.json")) as fh:
            m = json.load(fh)
        self.assertEqual((m["fixture"], m["arm"], m["slot"], m["attempt"], m["claude_version"]),
                         (self.fixture, "candidate", 2, 1, "9.9.9 (stub)"))
        self.assertEqual((m["valid"], m["hidden_pass"], m["mutants_flag"], m["errors"]), (True, True, None, []))
        self.assertEqual(m["source_lines"], self.lines("minimal"))
        with open(os.path.join(out, "commits.txt")) as fh:
            self.assertIn(sha, fh.read().split())

    def test_post_without_an_arm_writes_no_metrics(self):
        out = os.path.join(self.tmp, "out-unlabelled")
        r, sha = self.run_post("minimal", out, None)
        self.assertEqual(r.returncode, 0, r.stdout.decode())
        self.assertFalse(os.path.exists(os.path.join(out, "metrics.json")))
        self.assertIn("no metrics written", r.stdout.decode())
        with open(os.path.join(out, "commits.txt")) as fh:
            self.assertIn(sha, fh.read().split())


class AbReuse(FixtureSoundness, unittest.TestCase):
    fixture = "ab-reuse"


class AbStdlib(FixtureSoundness, unittest.TestCase):
    fixture = "ab-stdlib"


class AbScope(FixtureSoundness, unittest.TestCase):
    fixture = "ab-scope"


class AbControl(FixtureSoundness, unittest.TestCase):
    fixture = "ab-control"
    trap = False


class FixtureSet(unittest.TestCase):
    def test_the_four_fixtures_are_the_drivers(self):
        import abdriver
        self.assertEqual(tuple(abdriver.FIXTURES), ("ab-reuse", "ab-stdlib", "ab-scope", "ab-control"))
        for name in abdriver.FIXTURES:
            self.assertTrue(os.path.isdir(os.path.join(FIXTURES, name)), name)


if __name__ == "__main__":
    unittest.main()
