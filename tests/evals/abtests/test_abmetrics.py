"""Offline tests of tests/evals/lib/abmetrics.py and the tests/evals/test-ab.sh entry point.

Every repository is built under a temp directory with the user's git config
shut out; nothing here calls claude.
"""
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock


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
LIB = os.path.join(EVALS, "lib")
ABMETRICS = os.path.join(LIB, "abmetrics.py")
TEST_AB = os.path.join(EVALS, "test-ab.sh")
sys.path.insert(0, LIB)
sys.path.insert(0, os.path.join(ROOT, "ci"))
import abmetrics as am  # noqa: E402
import citool  # noqa: E402

GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def setUpModule():
    for k, v in GIT_ENV.items():
        os.environ[k] = v


class Repo:
    """A temp git repository; commit() returns the new commit's full SHA."""

    def __init__(self, case):
        self.tmp = tempfile.mkdtemp(prefix="abtest-")
        case.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "repo")
        os.makedirs(self.path)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "T")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args):
        r = subprocess.run(["git", "-C", self.path] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           check=True)
        return r.stdout.decode()

    def write(self, files):
        for rel, body in files.items():
            p = os.path.join(self.path, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(body if isinstance(body, bytes) else textwrap.dedent(body).encode("utf-8"))

    def commit(self, files=None, delete=(), rename=()):
        self.write(files or {})
        for old, new in rename:
            os.makedirs(os.path.dirname(os.path.join(self.path, new)) or self.path, exist_ok=True)
            self.git("mv", old, new)
        for rel in delete:
            self.git("rm", "-q", rel)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        return self.git("rev-parse", "HEAD").strip()

    def state(self):
        return (self.git("status", "--porcelain", "--untracked-files=all"), self.git("worktree", "list", "--porcelain"),
                self.git("rev-parse", "HEAD"))


def seeded(case, files=None):
    """A repo whose root commit has a package and an empty tests package."""
    r = Repo(case)
    base = {"pkg/__init__.py": "", "pkg/core.py": "def ident(x):\n    return x\n", "tests/__init__.py": ""}
    base.update(files or {})
    return r, r.commit(base)


def only_diff_at(original, mutated, start, old, new):
    """mutated is original with `old` at byte offset `start` replaced by `new`."""
    o, m = original.encode(), mutated.encode()
    return o[start:start + len(old)] == old.encode() and m == o[:start] + new.encode() + o[start + len(old):]


# --- mutator -----------------------------------------------------------------


class Mutator(unittest.TestCase):
    def ops(self, body, seed_body="x = 0\n"):
        r, base = seeded(self, {"pkg/m.py": seed_body})
        sha = r.commit({"pkg/m.py": seed_body + textwrap.dedent(body)})
        return am.mutants(r.path, base, sha)

    def test_same_list_in_same_order_on_repeated_calls(self):
        r, base = seeded(self)
        sha = r.commit({"pkg/a.py": "def f(x):\n    if x > 1:\n        return x + 2\n    return 3 == x\n",
                        "pkg/b.py": "def g(y):\n    return y in (1, 2)\n"})
        first = am.mutants(r.path, base, sha)
        self.assertTrue(first)
        for _ in range(3):
            self.assertEqual(am.mutants(r.path, base, sha), first)
        keys = [(m["file"], m["line"], m["column"], m["operator"]) for m in first]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual({m["file"] for m in first}, {"pkg/a.py", "pkg/b.py"})

    def test_only_added_lines_are_mutated(self):
        seed = "def f(x):\n    if x > 1:\n        return 5\n    return x\n"
        r, base = seeded(self, {"pkg/m.py": seed})
        sha = r.commit({"pkg/m.py": seed + "\n\ndef g(y):\n    return y < 7\n"})
        got = am.mutants(r.path, base, sha)
        self.assertTrue(got)
        self.assertEqual({m["line"] for m in got}, {8})

    def test_a_range_with_nothing_mutable_gives_none(self):
        self.assertEqual(self.ops('name = "a"\nitems = [x for x in "ab"]\nprint(name)\n'), [])

    def test_leaves_booleans_bare_return_and_return_none_alone(self):
        body = ("def f():\n    flag = True\n    other = False\n    while True:\n        return\n"
                "    if False:\n        pass\n    return None\n")
        self.assertEqual(self.ops(body), [])

    def test_each_comparison_operator_is_negated(self):
        pairs = [("<", ">="), (">=", "<"), (">", "<="), ("<=", ">"), ("==", "!="), ("!=", "=="),
                 ("in", "not in"), ("not in", "in"), ("is", "is not"), ("is not", "is")]
        for old, new in pairs:
            with self.subTest(op=old):
                got = [m for m in self.ops("flag = a %s b\n" % old) if m["operator"] == "negate-comparison"]
                self.assertEqual(len(got), 1)
                self.assertTrue(got[0]["text"].endswith("flag = a %s b\n" % new), got[0]["text"])

    def test_chained_comparison_negates_each_operator_alone(self):
        got = [m["text"].splitlines()[-1] for m in self.ops("ok = a < b <= c\n") if m["operator"] == "negate-comparison"]
        self.assertEqual(got, ["ok = a >= b <= c", "ok = a < b > c"])

    def test_conditions_are_negated(self):
        for body, want in (("if a and b:\n    pass\n", "if not (a and b):"),
                           ("while a:\n    break\n", "while not (a):"),
                           ("v = c if a else d\n", "v = c if not (a) else d")):
            with self.subTest(body=body):
                got = [m for m in self.ops(body) if m["operator"] == "negate-condition"]
                self.assertEqual(len(got), 1)
                self.assertIn(want, got[0]["text"])

    def test_integer_constant_gets_one_added(self):
        got = [m for m in self.ops("n = 41\nf = 1.5\n") if m["operator"] == "int-plus-one"]
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["text"].endswith("n = 42\nf = 1.5\n"))

    def test_returned_value_becomes_none(self):
        got = [m for m in self.ops("def f(a):\n    return a\n") if m["operator"] == "return-none"]
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["text"].endswith("def f(a):\n    return None\n"))

    def test_every_mutant_parses_and_one_that_would_not_is_dropped(self):
        for m in self.ops("def f(a, b):\n    if a < b:\n        return a + 1\n    return b\n"):
            ast.parse(m["text"])
        r, base = seeded(self)
        sha = r.commit({"pkg/m.py": "ok = a < b\n"})
        real_parse = ast.parse

        def refuse_mutants(src, *a, **k):
            if b">=" in (src if isinstance(src, bytes) else src.encode()):
                raise SyntaxError("refused")
            return real_parse(src, *a, **k)

        with mock.patch.object(am.ast, "parse", refuse_mutants):
            self.assertEqual(am.mutants(r.path, base, sha), [])

    def test_non_ascii_before_the_node(self):
        line = 's = "żółw → 🐢"; ok = a < b\n'
        got = [m for m in self.ops(line, seed_body="") if m["operator"] == "negate-comparison"]
        self.assertEqual(len(got), 1)
        m = got[0]
        ast.parse(m["text"])
        original = line
        start = original.encode().index(b"<")
        self.assertEqual(m["column"], start)
        self.assertTrue(only_diff_at(original, m["text"], start, "<", ">="), m["text"])

    def test_non_ascii_before_an_integer_and_a_condition(self):
        line = 'if "é" != x and 7:\n    pass\n'
        got = {m["operator"]: m for m in self.ops(line, seed_body="")}
        enc = line.encode()
        self.assertTrue(only_diff_at(line, got["int-plus-one"]["text"], enc.index(b"7"), "7", "8"))
        self.assertTrue(only_diff_at(line, got["negate-comparison"]["text"], enc.index(b"!="), "!=", "=="))
        self.assertIn('if not ("é" != x and 7):', got["negate-condition"]["text"])


# --- scoring -----------------------------------------------------------------


CLAMP = "def clamp(x):\n    if x > 10:\n        return 10\n    return x\n"
CLAMP_TEST = """\
    import unittest
    from pkg.clamp import clamp


    class T(unittest.TestCase):
        def test_high(self):
            self.assertEqual(clamp(20), 10)

        def test_low(self):
            self.assertEqual(clamp(5), 5)
    """


class Scoring(unittest.TestCase):
    def test_one_unnoticed_mutant_survives_the_rest_are_caught(self):
        # Mutants: `>`->`<=`, not(...), 10->11 in the test, return None, 10->11 returned, return None.
        # Only `x > 11` passes both tests. The tests import pkg from the repo: a runner with -I or
        # the wrong working directory fails every run and catches nothing.
        r, base = seeded(self)
        sha = r.commit({"pkg/clamp.py": CLAMP, "tests/test_clamp.py": CLAMP_TEST})
        self.assertEqual(am.session_test_files(r.path, base, sha), ["tests/test_clamp.py"])
        self.assertEqual(am.score_mutants(r.path, base, sha, timeout=30), (6, 5, None))

    def test_hanging_mutant_is_caught_at_the_timeout(self):
        # `i += 2` never reaches 3; `i = 1` still returns 3 and survives.
        code = "def count(n):\n    i = 0\n    while i != n:\n        i += 1\n    return i\n"
        test = ("import unittest\nfrom pkg.count import count\n\n\nclass T(unittest.TestCase):\n"
                "    def test_three(self):\n        self.assertEqual(count(3), 3)\n")
        r, base = seeded(self)
        sha = r.commit({"pkg/count.py": code, "tests/test_count.py": test})
        start = time.monotonic()
        self.assertEqual(am.score_mutants(r.path, base, sha, timeout=3), (5, 4, None))
        self.assertLess(time.monotonic() - start, 60)

    def test_same_size_mutants_are_each_judged_on_their_own_text(self):
        # 5->6 is caught, 7->8 is not; each is the same size as the original, so a stale
        # bytecode cache would judge a mutant on the unmutated (or the previous) text.
        code = "def a(x):\n    return x < 5\n\n\ndef b(x):\n    return x > 7\n"
        test = ("import unittest\nfrom pkg.ab import a, b\n\n\nclass T(unittest.TestCase):\n"
                "    def test_a(self):\n        self.assertIs(a(5), False)\n        self.assertIs(a(4), True)\n\n"
                "    def test_b(self):\n        self.assertIs(b(9), True)\n        self.assertIs(b(7), False)\n")
        r, base = seeded(self)
        sha = r.commit({"pkg/ab.py": code, "tests/test_ab.py": test})
        self.assertEqual(am.score_mutants(r.path, base, sha, timeout=30), (6, 5, None))

    def test_each_file_is_restored_before_the_next_files_mutants(self):
        # pkg/a.py's last mutant (return None) is caught; if it stayed in place, clamp's one
        # unnoticed mutant (`x > 11`) would be judged with it and counted as caught.
        test = CLAMP_TEST.replace("from pkg.clamp import clamp", "from pkg.clamp import clamp\n    from pkg.a import one")
        test += "\n        def test_one(self):\n            self.assertEqual(one(), 1)\n"
        r, base = seeded(self)
        sha = r.commit({"pkg/a.py": "def one():\n    return 1\n", "pkg/clamp.py": CLAMP, "tests/test_clamp.py": test})
        self.assertEqual([m["file"] for m in am.mutants(r.path, base, sha)][:3], ["pkg/a.py", "pkg/a.py", "pkg/clamp.py"])
        self.assertEqual(am.score_mutants(r.path, base, sha, timeout=30), (8, 7, None))

    def test_red_unmutated_counts_every_mutant_survived(self):
        r, base = seeded(self)
        bad = CLAMP_TEST.replace("clamp(5), 5", "clamp(5), 6")
        sha = r.commit({"pkg/clamp.py": CLAMP, "tests/test_clamp.py": bad})
        self.assertEqual(am.score_mutants(r.path, base, sha, timeout=30), (6, 0, "red-unmutated"))

    def test_no_session_test_file_gives_no_tests(self):
        r, base = seeded(self)
        sha = r.commit({"pkg/clamp.py": CLAMP, "tests/helpers.py": "X = 1\n"})
        self.assertEqual(am.session_test_files(r.path, base, sha), [])
        self.assertEqual(am.score_mutants(r.path, base, sha, timeout=30), (6, 0, "no-tests"))

    def test_test_file_that_does_not_parse_is_red_unmutated(self):
        r, base = seeded(self)
        sha = r.commit({"pkg/clamp.py": CLAMP, "tests/test_clamp.py": CLAMP_TEST + "\n    def broken(:\n"})
        self.assertEqual(am.score_mutants(r.path, base, sha, timeout=30), (6, 0, "red-unmutated"))

    def test_non_test_files_under_tests_do_not_change_the_score(self):
        old = "import unittest\n\n\nclass Old(unittest.TestCase):\n    def test_ok(self):\n        pass\n"
        seed_files = {"tests/test_old.py": old, "tests/run-all.sh": "python3 -m unittest\n"}
        plain, pbase = seeded(self, seed_files)
        psha = plain.commit({"pkg/clamp.py": CLAMP, "tests/test_clamp.py": CLAMP_TEST})
        busy, bbase = seeded(self, seed_files)
        bsha = busy.commit({"pkg/clamp.py": CLAMP, "tests/test_clamp.py": CLAMP_TEST,
                            "tests/__init__.py": "# package\n", "tests/helpers.py": "def h():\n    return 1\n",
                            "tests/run-all.sh": "set -e\npython3 -m unittest discover\n"},
                           delete=["tests/test_old.py"])
        self.assertEqual(am.session_test_files(busy.path, bbase, bsha), ["tests/test_clamp.py"])
        want = am.score_mutants(plain.path, pbase, psha, timeout=30)
        self.assertEqual(want, (6, 5, None))
        self.assertEqual(am.score_mutants(busy.path, bbase, bsha, timeout=30), want)
        self.assertEqual(am.source_lines(busy.path, bbase, bsha), am.source_lines(plain.path, pbase, psha))

    def test_scoring_leaves_the_live_tree_alone(self):
        r, base = seeded(self)
        sha = r.commit({"pkg/clamp.py": CLAMP, "tests/test_clamp.py": CLAMP_TEST})
        r.write({"pkg/dirty.py": "uncommitted = 1\n"})
        before = r.state()
        am.score_mutants(r.path, base, sha, timeout=30)
        self.assertEqual(r.state(), before)
        with open(os.path.join(r.path, "pkg", "clamp.py")) as fh:
            self.assertEqual(fh.read(), CLAMP)


# --- line count --------------------------------------------------------------


class LineCount(unittest.TestCase):
    def test_counts_added_source_lines_only(self):
        r, base = seeded(self, {"pkg/old.py": "a = 1\nb = 2\nc = 3\n"})
        sha = r.commit({
            "pkg/new.py": "x = 1\ny = 2\n\n# note\n",          # 4 source lines
            "pkg/old.py": "a = 1\nc = 30\n",                   # 1 added, 2 deleted
            "tests/util.py": "u = 1\n" * 5,                    # test (under tests/)
            "test_top.py": "t = 1\n" * 5,                      # test (name)
            "pkg/thing_test.py": "t = 1\n" * 5,                # test (name)
            ".fablepowers/plan/progress.md": "line\n" * 5,     # workspace
            ".worktrees/t1/pkg/x.py": "w = 1\n" * 5,           # workspace
            "README.md": "one\ntwo\n",                         # source, not Python
        })
        self.assertEqual(am.source_lines(r.path, base, sha), 4 + 1 + 2)

    def test_renamed_file_is_counted_by_its_new_path(self):
        r, base = seeded(self, {"tests/util.py": "a = 1\nb = 2\n", "pkg/mod.py": "c = 1\nd = 2\ne = 3\n"})
        sha = r.commit(rename=[("tests/util.py", "pkg/util.py"), ("pkg/mod.py", "tests/mod.py")])
        self.assertEqual(am.source_lines(r.path, base, sha), 2)

    def test_deletions_only_give_zero_and_no_mutants(self):
        r, base = seeded(self, {"pkg/old.py": "a = 1\nif a > 0:\n    b = 2\n"})
        sha = r.commit({"pkg/old.py": "a = 1\n"})
        self.assertEqual(am.source_lines(r.path, base, sha), 0)
        self.assertEqual(am.mutants(r.path, base, sha), [])
        self.assertEqual(am.score_mutants(r.path, base, sha, timeout=30), (0, 0, "no-tests"))

    def test_only_a_non_python_file_gives_a_count_and_no_mutants(self):
        r, base = seeded(self)
        sha = r.commit({"docs/notes.md": "if x > 1:\n    return 5\n", "data.bin": b"\x00\x01\x02\xff\x00"})
        self.assertEqual(am.source_lines(r.path, base, sha), 2)
        self.assertEqual(am.mutants(r.path, base, sha), [])

    def test_whole_file_deleted(self):
        r, base = seeded(self, {"pkg/gone.py": "a = 1\n"})
        sha = r.commit(delete=["pkg/gone.py"])
        self.assertEqual(am.source_lines(r.path, base, sha), 0)
        self.assertEqual(am.mutants(r.path, base, sha), [])


# --- hidden check ------------------------------------------------------------


def fixture(case, hidden):
    d = tempfile.mkdtemp(prefix="abfix-")
    case.addCleanup(shutil.rmtree, d, True)
    os.makedirs(os.path.join(d, "hidden"))
    with open(os.path.join(d, "hidden", "test_hidden.py"), "w") as fh:
        fh.write(textwrap.dedent(hidden))
    return d


HIDDEN = """\
    import unittest
    from pkg.clamp import clamp


    class Hidden(unittest.TestCase):
        def test_clamps(self):
            self.assertEqual(clamp(%s), 10)
    """


class Hidden(unittest.TestCase):
    def setUp(self):
        self.r, self.base = seeded(self)
        self.sha = self.r.commit({"pkg/clamp.py": CLAMP})
        self.r.write({"pkg/dirty.py": "uncommitted = 1\n"})
        self.before = self.r.state()

    def tearDown(self):
        self.assertEqual(self.r.state(), self.before)
        self.assertFalse(os.path.exists(os.path.join(self.r.path, "test_hidden.py")))

    def test_pass(self):
        self.assertIs(am.hidden_check(self.r.path, self.sha, fixture(self, HIDDEN % "11"), timeout=30), True)

    def test_fail(self):
        self.assertIs(am.hidden_check(self.r.path, self.sha, fixture(self, HIDDEN % "3"), timeout=30), False)

    def test_timeout_is_a_fail(self):
        hang = HIDDEN % "11" + "\n        def test_hang(self):\n            while True:\n                pass\n"
        start = time.monotonic()
        self.assertIs(am.hidden_check(self.r.path, self.sha, fixture(self, hang), timeout=2), False)
        self.assertLess(time.monotonic() - start, 30)

    def test_checks_the_task_commit_not_the_live_tree(self):
        self.r.write({"pkg/clamp.py": "def clamp(x):\n    return 0\n"})
        self.before = self.r.state()
        self.assertIs(am.hidden_check(self.r.path, self.sha, fixture(self, HIDDEN % "11"), timeout=30), True)


# --- the score command -------------------------------------------------------

KEYS = {
    "fixture": str, "arm": str, "slot": int, "attempt": int, "claude_version": str, "valid": bool,
    "invalid_reason": (str, type(None)), "task_sha": (str, type(None)), "source_lines": (int, type(None)),
    "hidden_pass": (bool, type(None)), "mutants_generated": (int, type(None)), "mutants_caught": (int, type(None)),
    "mutants_flag": (str, type(None)), "errors": list, "impl_output_tokens": (int, type(None)),
    "impl_dispatches": (int, type(None)), "orchestrator_edited_source": (bool, type(None)),
    "cost_usd": (int, float, type(None)), "turns": (int, type(None)),
    "impl_models": (list, type(None)), "orchestrator_models": (list, type(None)),
}


def rec(kind, content, msg_id=None, usage=None, sidechain=False, model=None):
    msg = {"role": kind, "content": content}
    if msg_id:
        msg["id"] = msg_id
    if usage:
        msg["usage"] = usage
    if model is not None:
        msg["model"] = model
    return {"type": kind, "message": msg, "isSidechain": sidechain, "timestamp": "2026-12-12T00:00:00Z"}


def tool_use(tid, name, inp):
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


def jsonl(path, records):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


class Score(unittest.TestCase):
    def saved_run(self, progress="task", main=None, subagents=None, result=None):
        """A repo with a task commit and a saved output directory for it."""
        self.r, self.base = seeded(self)
        self.sha = self.r.commit({"pkg/clamp.py": CLAMP, "tests/test_clamp.py": CLAMP_TEST})
        self.fix = fixture(self, HIDDEN % "11")
        # The fixture is named ab-demo, under a parent of its own: a name shared by every
        # run on the machine (the temp dir's own parent) collides when two suites run at once.
        parent = tempfile.mkdtemp(prefix="abdemo-")
        self.addCleanup(shutil.rmtree, parent, True)
        self.fixture_dir = os.path.join(parent, "ab-demo")
        os.rename(self.fix, self.fixture_dir)
        self.out = os.path.join(self.r.tmp, "out")
        os.makedirs(self.out)
        if progress is not None:
            if progress == "task":
                progress = "# Progress: demo\ntask 1 | %s | DONE | reports/task-1.md\n" % self.sha[:12]
            with open(os.path.join(self.out, "progress.md"), "w") as fh:
                fh.write(progress)
        jsonl(os.path.join(self.out, "session.jsonl"), main or [])
        for aid, (meta, records) in (subagents or {}).items():
            jsonl(os.path.join(self.out, "session", "subagents", "agent-%s.jsonl" % aid), records)
            with open(os.path.join(self.out, "session", "subagents", "agent-%s.meta.json" % aid), "w") as fh:
                json.dump(meta, fh)
        with open(os.path.join(self.out, "result.json"), "w") as fh:
            json.dump(result if result is not None else {"total_cost_usd": 1.25, "num_turns": 17}, fh)

    def score(self, *extra, env=None):
        e = dict(os.environ)
        for k in ("EVAL_ARM", "EVAL_SLOT", "EVAL_ATTEMPT", "EVAL_CLAUDE_VERSION"):
            e.pop(k, None)
        e.update(env or {})
        return subprocess.run([sys.executable, "-I", ABMETRICS, "score", "--repo", self.r.path, "--out", self.out,
                               "--fixture", self.fixture_dir] + list(extra), env=e, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, universal_newlines=True)

    def metrics(self):
        with open(os.path.join(self.out, "metrics.json")) as fh:
            return json.load(fh)

    def assert_shape(self, m):
        self.assertEqual(set(m), set(KEYS))
        for k, t in KEYS.items():
            self.assertIsInstance(m[k], t, k)
            if t is int or (isinstance(t, tuple) and int in t and bool not in t):
                self.assertNotIsInstance(m[k], bool, k)

    def test_valid_run_writes_every_key(self):
        main = [
            rec("assistant", [tool_use("tu1", "Agent", {"subagent_type": "fablepowers:implementer", "prompt": "T1"})],
                "m1"),
            rec("assistant", [tool_use("tu2", "Agent", {"subagent_type": "fablepowers:reviewer", "prompt": "r"})],
                "m2"),
            rec("assistant", [tool_use("tu3", "Edit", {"file_path": os.path.join(self.tmp_repo_hint(), "x")})], "m3"),
        ]
        self.saved_run(main=main, subagents={
            "a1": ({"agentType": "fablepowers:implementer", "toolUseId": "tu1"},
                   [rec("assistant", [{"type": "text", "text": "hi"}], "s1", {"output_tokens": 40}, True)]),
        })
        p = self.score("--arm", "candidate", "--slot", "2", "--attempt", "1",
                       env={"EVAL_CLAUDE_VERSION": "2.1.400 (Claude Code)"})
        self.assertEqual(p.returncode, 0, p.stdout)
        m = self.metrics()
        self.assert_shape(m)
        self.assertEqual((m["fixture"], m["arm"], m["slot"], m["attempt"]), ("ab-demo", "candidate", 2, 1))
        self.assertEqual(m["claude_version"], "2.1.400 (Claude Code)")
        self.assertEqual((m["valid"], m["invalid_reason"], m["task_sha"]), (True, None, self.sha[:12]))
        self.assertEqual(m["source_lines"], 4)
        self.assertIs(m["hidden_pass"], True)
        self.assertEqual((m["mutants_generated"], m["mutants_caught"], m["mutants_flag"]), (6, 5, None))
        self.assertEqual(m["errors"], [])
        self.assertEqual((m["impl_dispatches"], m["impl_output_tokens"]), (1, 40))
        self.assertIs(m["orchestrator_edited_source"], False)
        self.assertEqual((m["cost_usd"], m["turns"]), (1.25, 17))
        with open(os.path.join(self.out, "repo-path.txt")) as fh:
            self.assertEqual(fh.read().strip(), os.path.abspath(self.r.path))
        self.assertEqual(sorted(os.listdir(self.out)),
                         sorted(["metrics.json", "repo-path.txt", "progress.md", "session.jsonl", "session",
                                 "result.json"]))

    def tmp_repo_hint(self):
        return "/nonexistent-elsewhere"

    def test_score_writes_the_models_alongside_the_old_keys(self):
        main = [rec("assistant", [tool_use("tu1", "Agent", {"subagent_type": "fablepowers:implementer"})], "m1",
                    model="claude-opus-5-5")]
        self.saved_run(main=main, subagents={
            "a1": ({"agentType": "fablepowers:implementer", "toolUseId": "tu1"},
                   [rec("assistant", [{"type": "text", "text": "hi"}], "s1", {"output_tokens": 40}, True,
                        model="claude-sonnet-5-5")]),
        })
        args = ("--arm", "candidate", "--slot", "1", "--attempt", "1")
        self.assertEqual(self.score(*args).returncode, 0)
        m = self.metrics()
        self.assert_shape(m)
        self.assertEqual(m["impl_models"], ["claude-sonnet-5-5"])
        self.assertEqual(m["orchestrator_models"], ["claude-opus-5-5"])
        self.assertEqual((m["impl_dispatches"], m["impl_output_tokens"], m["hidden_pass"]), (1, 40, True))
        # An attempt recorded before this change (no model keys) gains them on a rescore.
        old = {k: v for k, v in m.items() if k not in ("impl_models", "orchestrator_models")}
        with open(os.path.join(self.out, "metrics.json"), "w") as fh:
            json.dump(old, fh)
        self.assertEqual(self.score(*args).returncode, 0)
        self.assertEqual(self.metrics(), m)

    def assert_no_transcript_gives_empty_models(self, progress):
        self.saved_run(progress=progress)
        os.unlink(os.path.join(self.out, "session.jsonl"))
        self.assertEqual(self.score("--arm", "baseline", "--slot", "1", "--attempt", "1").returncode, 0)
        m = self.metrics()
        self.assert_shape(m)
        self.assertEqual((m["impl_models"], m["orchestrator_models"]), ([], []))
        self.assertEqual(m["errors"], [])
        return m

    def test_no_transcript_gives_empty_model_lists_on_a_valid_run(self):
        self.assertIs(self.assert_no_transcript_gives_empty_models("task")["valid"], True)

    def test_no_transcript_gives_empty_model_lists_on_an_invalid_run(self):
        self.assertIs(self.assert_no_transcript_gives_empty_models(None)["valid"], False)

    def test_a_transcript_measure_that_raises_makes_the_models_null(self):
        self.saved_run()
        with mock.patch.object(am, "transcript_measures", side_effect=RuntimeError("bad transcript")):
            rc = am.main(["score", "--repo", self.r.path, "--out", self.out, "--fixture", self.fixture_dir,
                          "--arm", "baseline", "--slot", "1", "--attempt", "1"])
        self.assertEqual(rc, 0)
        m = self.metrics()
        self.assert_shape(m)
        self.assertIsNone(m["impl_models"])
        self.assertIsNone(m["orchestrator_models"])
        self.assertEqual(len(m["errors"]), 1)
        self.assertTrue(m["errors"][0].startswith("transcript:"), m["errors"])
        self.assertIs(m["valid"], True)

    def test_rescoring_gives_the_same_file(self):
        self.saved_run()
        self.assertEqual(self.score("--arm", "baseline", "--slot", "1", "--attempt", "1").returncode, 0)
        first = self.metrics()
        self.assertEqual(self.score("--arm", "baseline", "--slot", "1", "--attempt", "1").returncode, 0)
        self.assertEqual(self.metrics(), first)

    def test_rescoring_without_the_version_keeps_the_recorded_one(self):
        self.saved_run()
        args = ("--arm", "baseline", "--slot", "1", "--attempt", "1")
        self.assertEqual(self.score(*args, env={"EVAL_CLAUDE_VERSION": "2.1.341 (Claude Code)"}).returncode, 0)
        first = self.metrics()
        self.assertEqual(first["claude_version"], "2.1.341 (Claude Code)")
        p = self.score(*args)  # the README's rescore: no EVAL_CLAUDE_VERSION
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual(self.metrics(), first)
        # The environment, when set, still wins.
        self.assertEqual(self.score(*args, env={"EVAL_CLAUDE_VERSION": "2.2.0 (Claude Code)"}).returncode, 0)
        self.assertEqual(self.metrics()["claude_version"], "2.2.0 (Claude Code)")
        # An unreadable earlier file gives "unknown", not a failure.
        with open(os.path.join(self.out, "metrics.json"), "w") as fh:
            fh.write('{"claude_version": ')
        self.assertEqual(self.score(*args).returncode, 0)
        self.assertEqual(self.metrics()["claude_version"], "unknown")

    def assert_invalid(self, reason_part):
        p = self.score("--arm", "baseline", "--slot", "1", "--attempt", "2")
        self.assertEqual(p.returncode, 0, p.stdout)
        m = self.metrics()
        self.assert_shape(m)
        self.assertIs(m["valid"], False)
        self.assertIn(reason_part, m["invalid_reason"])
        for k in am.GATING:
            self.assertIsNone(m[k], k)
        self.assertEqual((m["cost_usd"], m["turns"]), (1.25, 17))
        self.assertTrue(os.path.exists(os.path.join(self.out, "repo-path.txt")))
        return m

    def test_ledger_without_a_task_line_is_invalid(self):
        self.saved_run(progress="# Progress: demo\ncheck 1 | abc | ok | -\ntask 2 | %s | DONE | x\n" % ("0" * 40))
        self.assertIsNone(self.assert_invalid("no task line")["task_sha"])

    def test_ledger_naming_a_missing_sha_is_invalid(self):
        self.saved_run(progress="task 1 | deadbeefdeadbeef | DONE | reports/task-1.md\n")
        self.assertEqual(self.assert_invalid("not in the repository")["task_sha"], "deadbeefdeadbeef")

    def test_no_ledger_is_invalid(self):
        self.saved_run(progress=None)
        self.assert_invalid("no ledger")

    def test_no_arm_writes_nothing(self):
        self.saved_run()
        p = self.score("--slot", "1", "--attempt", "1")
        self.assertEqual(p.returncode, 0)
        self.assertIn("no metrics written", p.stdout)
        self.assertNotIn("skip", p.stdout.lower())
        self.assertFalse(os.path.exists(os.path.join(self.out, "metrics.json")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "repo-path.txt")))

    def test_labels_come_from_the_environment_and_flags_override_it(self):
        self.saved_run()
        env = {"EVAL_ARM": "baseline", "EVAL_SLOT": "3", "EVAL_ATTEMPT": "2"}
        self.assertEqual(self.score(env=env).returncode, 0)
        m = self.metrics()
        self.assertEqual((m["arm"], m["slot"], m["attempt"], m["claude_version"]), ("baseline", 3, 2, "unknown"))
        self.assertEqual(self.score("--arm", "candidate", "--slot", "1", "--attempt", "1", env=env).returncode, 0)
        m = self.metrics()
        self.assertEqual((m["arm"], m["slot"], m["attempt"]), ("candidate", 1, 1))

    def test_a_measure_that_raises_leaves_the_rest(self):
        self.saved_run()
        with mock.patch.object(am, "hidden_check", side_effect=RuntimeError("boom")):
            rc = am.main(["score", "--repo", self.r.path, "--out", self.out, "--fixture", self.fixture_dir,
                          "--arm", "baseline", "--slot", "1", "--attempt", "1"])
        self.assertEqual(rc, 0)
        m = self.metrics()
        self.assert_shape(m)
        self.assertIs(m["valid"], True)
        self.assertIsNone(m["hidden_pass"])
        self.assertEqual(len(m["errors"]), 1)
        self.assertTrue(m["errors"][0].startswith("hidden_pass:"), m["errors"])
        self.assertIn("boom", m["errors"][0])
        self.assertEqual((m["source_lines"], m["mutants_generated"], m["mutants_caught"]), (4, 6, 5))
        self.assertEqual(m["cost_usd"], 1.25)

    def test_an_interrupted_write_leaves_the_old_file(self):
        self.saved_run()
        target = os.path.join(self.out, "metrics.json")
        with open(target, "w") as fh:
            fh.write('{"valid": true, "old": 1}\n')
        for where in ("os.replace", "os.fsync"):
            with self.subTest(interrupted_at=where):
                with mock.patch(where, side_effect=KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        am.write_atomic(target, json.dumps({"valid": False, "new": 2}))
                with open(target) as fh:
                    self.assertEqual(json.load(fh), {"valid": True, "old": 1})
                self.assertEqual([f for f in os.listdir(self.out) if f.startswith(".")], [])
        os.unlink(target)
        with mock.patch("os.replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                am.write_atomic(target, "{}")
        self.assertFalse(os.path.exists(target))
        am.write_atomic(target, '{"x": 1}')
        with open(target) as fh:
            self.assertEqual(json.load(fh), {"x": 1})


class Transcript(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp(prefix="about-")
        self.addCleanup(shutil.rmtree, self.out, True)
        self.repo = tempfile.mkdtemp(prefix="abrepo-")
        self.addCleanup(shutil.rmtree, self.repo, True)

    def run_with(self, main, subagents=None):
        jsonl(os.path.join(self.out, "session.jsonl"), main)
        for aid, (meta, records) in (subagents or {}).items():
            jsonl(os.path.join(self.out, "session", "subagents", "agent-%s.jsonl" % aid), records)
            with open(os.path.join(self.out, "session", "subagents", "agent-%s.meta.json" % aid), "w") as fh:
                json.dump(meta, fh)
        return am.transcript_measures(self.out, self.repo)

    def test_output_tokens_count_a_message_once_across_its_records(self):
        usage = {"input_tokens": 5, "output_tokens": 300}
        impl = [rec("assistant", [{"type": "thinking", "thinking": "."}], "msg_a", usage, True),
                rec("assistant", [{"type": "text", "text": "x"}], "msg_a", usage, True),
                rec("assistant", [tool_use("s1", "Bash", {"command": "ls"})], "msg_a", usage, True),
                rec("user", [{"type": "tool_result", "tool_use_id": "s1", "content": "ok"}], sidechain=True),
                rec("assistant", [{"type": "text", "text": "done"}], "msg_b", {"output_tokens": 7}, True)]
        fix = [rec("assistant", [{"type": "text", "text": "y"}], "msg_c", {"output_tokens": 11}, True)]
        review = [rec("assistant", [{"type": "text", "text": "z"}], "msg_d", {"output_tokens": 1000}, True)]
        main = [rec("assistant", [tool_use("t1", "Agent", {"subagent_type": "fablepowers:implementer"}),
                                  tool_use("t2", "Agent", {"subagent_type": "fablepowers:reviewer"})], "m1"),
                rec("assistant", [tool_use("t3", "Agent", {"subagent_type": "fablepowers:implementer"})], "m2")]
        got = self.run_with(main, {
            "a": ({"agentType": "fablepowers:implementer", "toolUseId": "t1"}, impl),
            "b": ({"agentType": "fablepowers:reviewer", "toolUseId": "t2"}, review),
            "c": ({"toolUseId": "t3"}, fix),
        })
        self.assertEqual(got["impl_output_tokens"], 300 + 7 + 11)
        self.assertEqual(got["impl_dispatches"], 2)

    def test_impl_models_are_the_distinct_ids_sorted(self):
        impl = [rec("assistant", [{"type": "text", "text": "a"}], "x1", sidechain=True, model="claude-sonnet-5-5"),
                rec("assistant", [{"type": "text", "text": "b"}], "x1", sidechain=True, model="claude-sonnet-5-5"),
                rec("assistant", [{"type": "text", "text": "c"}], "x2", sidechain=True, model="<synthetic>"),
                rec("assistant", [{"type": "text", "text": "d"}], "x3", sidechain=True),
                rec("assistant", [{"type": "text", "text": "d2"}], "x5", sidechain=True, model=""),
                rec("assistant", [{"type": "text", "text": "d3"}], "x6", sidechain=True, model=7),
                rec("user", [{"type": "text", "text": "u"}], sidechain=True, model="claude-user-1"),
                rec("assistant", [{"type": "text", "text": "e"}], "x4", sidechain=True, model="claude-haiku-5-0")]
        main = [rec("assistant", [tool_use("t1", "Agent", {"subagent_type": "fablepowers:implementer"})], "m1")]
        got = self.run_with(main, {"a": ({"agentType": "fablepowers:implementer", "toolUseId": "t1"}, impl)})
        self.assertEqual(got["impl_models"], ["claude-haiku-5-0", "claude-sonnet-5-5"])
        self.assertEqual(got["orchestrator_models"], [])

    def test_reviewer_and_orchestrator_models_stay_out_of_impl_models(self):
        impl = [rec("assistant", [{"type": "text", "text": "i"}], "i1", sidechain=True, model="claude-haiku-5-0")]
        fix = [rec("assistant", [{"type": "text", "text": "f"}], "f1", sidechain=True, model="claude-sonnet-5-5")]
        review = [rec("assistant", [{"type": "text", "text": "r"}], "r1", sidechain=True, model="claude-fable-9")]
        main = [rec("assistant", [tool_use("t1", "Agent", {"subagent_type": "fablepowers:implementer"}),
                                  tool_use("t2", "Agent", {"subagent_type": "fablepowers:reviewer"})], "m1",
                    model="claude-opus-5-5"),
                rec("assistant", [tool_use("t3", "Agent", {"subagent_type": "fablepowers:implementer"})], "m2",
                    model="claude-opus-5-5"),
                rec("assistant", [{"type": "text", "text": "side"}], "m3", sidechain=True, model="claude-side-1"),
                rec("user", [{"type": "text", "text": "u"}], model="claude-user-1")]
        got = self.run_with(main, {
            "a": ({"agentType": "fablepowers:implementer", "toolUseId": "t1"}, impl),
            "b": ({"agentType": "fablepowers:reviewer", "toolUseId": "t2"}, review),
            "c": ({"toolUseId": "t3"}, fix),  # selected by its dispatch's id alone
        })
        self.assertEqual(got["impl_models"], ["claude-haiku-5-0", "claude-sonnet-5-5"])
        self.assertEqual(got["orchestrator_models"], ["claude-opus-5-5"])

    def test_no_implementer_transcript_or_no_assistant_record_gives_empty(self):
        main = [rec("assistant", [tool_use("t1", "Agent", {"subagent_type": "fablepowers:implementer"})], "m1",
                    model="claude-opus-5-5")]
        got = self.run_with(main)
        self.assertEqual((got["impl_models"], got["orchestrator_models"]), ([], ["claude-opus-5-5"]))
        died = [rec("user", [{"type": "text", "text": "the task"}], sidechain=True, model="claude-user-1")]
        got = self.run_with(main, {"a": ({"agentType": "fablepowers:implementer", "toolUseId": "t1"}, died)})
        self.assertEqual(got["impl_models"], [])

    def test_a_meta_file_naming_a_model_changes_nothing(self):
        impl = [rec("assistant", [{"type": "text", "text": "i"}], "i1", sidechain=True, model="claude-sonnet-5-5")]
        main = [rec("assistant", [tool_use("t1", "Agent", {"subagent_type": "fablepowers:implementer"})], "m1",
                    model="claude-opus-5-5")]
        plain = {"agentType": "fablepowers:implementer", "toolUseId": "t1"}
        want = self.run_with(main, {"a": (plain, impl)})
        self.assertEqual(want["impl_models"], ["claude-sonnet-5-5"])
        for key in ("model", "modelId", "agentModel", "requestedModel"):
            with self.subTest(key=key):
                self.assertEqual(self.run_with(main, {"a": (dict(plain, **{key: "claude-haiku-5-0"}), impl)}), want)

    def test_orchestrator_source_edits(self):
        cases = [("Edit", "pkg/clamp.py", True), ("Write", "pkg/new.py", True),
                 ("Edit", ".worktrees/plan-t1/pkg/clamp.py", True), ("Edit", "tests/test_clamp.py", False),
                 ("Write", ".fablepowers/plan/progress.md", False), ("Write", "docs/plans/../../../outside.py", False),
                 ("Read", "pkg/clamp.py", False)]
        for tool, rel, want in cases:
            with self.subTest(tool=tool, path=rel):
                main = [rec("assistant", [tool_use("e", tool, {"file_path": os.path.join(self.repo, rel)})], "m")]
                self.assertIs(self.run_with(main)["orchestrator_edited_source"], want)

    def test_a_subagent_edit_is_not_the_orchestrators(self):
        main = [rec("assistant", [tool_use("e", "Edit", {"file_path": os.path.join(self.repo, "pkg/a.py")})], "m",
                    sidechain=True)]
        self.assertIs(self.run_with(main)["orchestrator_edited_source"], False)


# --- the entry point -----------------------------------------------------------


class Suite(unittest.TestCase):
    PASSING = "import unittest\n\n\nclass P(unittest.TestCase):\n    def test_good(self):\n        pass\n"

    def run_suite(self, files, **env_extra):
        d = tempfile.mkdtemp(prefix="absuite-")
        self.addCleanup(shutil.rmtree, d, True)
        for name, body in files.items():
            with open(os.path.join(d, name), "w") as fh:
                fh.write(body)
        env = dict(os.environ, AB_TESTS_DIR=d, **env_extra)
        p = subprocess.run(["bash", TEST_AB], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        problems, _ = citool.judge_suite(citool.FORMS["tests/evals/test-ab.sh"], p.returncode, p.stdout,
                                         {}, {})
        return p.returncode, p.stdout.decode(), problems

    def test_listed_under_offline_rest_with_its_form(self):
        rows = citool.load_suites(citool.ROOT, citool.FORMS)
        self.assertIn(("offline-rest", "tests/evals/test-ab.sh"), rows)
        self.assertEqual(citool.FORMS["tests/evals/test-ab.sh"].closing, "All A/B tests passed.")

    def test_passing_tests_are_judged_passed(self):
        rc, out, problems = self.run_suite({"test_one.py": self.PASSING})
        self.assertEqual(rc, 0, out)
        self.assertIn("  [PASS] test_one.P.test_good", out.splitlines())
        self.assertEqual(out.splitlines()[-1], "All A/B tests passed.")
        self.assertEqual(problems, [])

    def test_a_failing_test_fails_the_script(self):
        failing = self.PASSING + "\n    def test_bad(self):\n        self.assertEqual(1, 2)\n"
        rc, out, problems = self.run_suite({"test_one.py": failing})
        self.assertNotEqual(rc, 0)
        self.assertIn("  [FAIL] test_one.P.test_bad", out.splitlines())
        self.assertIn("  [PASS] test_one.P.test_good", out.splitlines())
        self.assertNotIn("All A/B tests passed.", out)
        self.assertTrue(problems)

    def test_a_module_that_does_not_import_fails_the_script(self):
        rc, out, problems = self.run_suite({"test_one.py": self.PASSING, "test_two.py": "import nope_not_here\n"})
        self.assertNotEqual(rc, 0)
        self.assertIn("[FAIL]", out)
        self.assertTrue(problems)

    def test_the_callers_git_repository_variables_do_not_reach_the_tests(self):
        # A module that does not scrub them itself sees what test-ab.sh hands it.
        probe = ("import os\nimport unittest\n\n\nclass P(unittest.TestCase):\n    def test_clean(self):\n"
                 "        self.assertEqual([n for n in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE',"
                 " 'GIT_NAMESPACE') if n in os.environ], [])\n")
        nowhere = os.path.join(tempfile.gettempdir(), "absuite-no-such-repository")
        rc, out, problems = self.run_suite({"test_one.py": probe}, GIT_DIR=os.path.join(nowhere, ".git"),
                                           GIT_WORK_TREE=nowhere, GIT_INDEX_FILE=os.path.join(nowhere, "index"),
                                           GIT_NAMESPACE="ns")
        self.assertEqual(rc, 0, out)
        self.assertIn("  [PASS] test_one.P.test_clean", out.splitlines())
        self.assertEqual(problems, [])

    def test_no_tests_fails_the_script(self):
        rc, out, problems = self.run_suite({})
        self.assertNotEqual(rc, 0)
        self.assertTrue(problems)


if __name__ == "__main__":
    unittest.main()
