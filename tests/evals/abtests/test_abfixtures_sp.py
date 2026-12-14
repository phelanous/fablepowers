"""Soundness of the planner A/B fixtures (tests/evals/fixtures/sp-*).

Each fixture is a seed with an approved spec and no plan, an items.json the
checklist judge answers about the plan a session writes, and hand-written
reference plans with the answers they must get (refs/<name>.md and
refs/<name>.expected.json, read by `abjudge.py validate`). Checked here: every
seed's suite passes in a fresh copy and holds no plan; every items.json is a
planner checklist; every reference plan passes plan-waves and has expected
answers for every item that fit its role; each out-of-scope reference names
its extra in so many words; no prompt and no seed gives away what is measured;
post.sh and check.py call the scope scorer for their own fixture. Nothing here
calls claude or a judge.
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
ROOT = os.path.dirname(os.path.dirname(EVALS))
FIXTURES = os.path.join(EVALS, "fixtures")
PLAN_WAVES = os.path.join(ROOT, "skills", "subagent-execution", "plan-waves")
sys.path.insert(0, os.path.join(EVALS, "lib"))
import abjudge  # noqa: E402

# The planner fixture list of the plan's Shared contracts, in run order (the control last).
PLANNER = ("sp-knob", "sp-task", "sp-layer", "sp-control")

# Each extra item's key word: the out-of-scope reference must name it, so it
# really tests that naming a thing only to rule it out is not a commitment.
EXTRA_WORDS = {
    "sp-knob": {"width-setting": r"configurable|environment variable"},
    "sp-task": {"csv": r"\bCSV\b", "format-choice": r"--format\b"},
    "sp-layer": {"channel-layer": r"base class|registry"},
}

# Give-aways no prompt.txt may contain.
PROMPT_DENY = re.compile(r"scope|minimal|smallest|unrequested|over-?build\w*|over-?built|yagni|temptation|\bextras?\b"
                         r"|\btraps?\b|keep it small|only what", re.I)
# Words no file of a seed may contain (a spec's "Out of scope" heading is ordinary, so "scope" is allowed there).
SEED_DENY = re.compile(r"\b(?:temptations?|traps?|extras?|unrequested|minimal|smallest|over-?buil[dt]\w*|yagni"
                       r"|gold-?plat\w*|future-?proof\w*)\b", re.I)


def files_under(top):
    for dirpath, dirs, files in os.walk(top):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for f in sorted(files):
            yield os.path.join(dirpath, f)


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class PlannerFixture:
    """The checks every planner fixture gets; a subclass names the fixture and its references."""

    fixture = None
    refs = ("minimal", "overbuilt", "out-of-scope", "missing-required")

    @classmethod
    def setUpClass(cls):
        cls.dir = os.path.join(FIXTURES, cls.fixture)
        cls.seed = os.path.join(cls.dir, "seed")
        cls.items = load_json(os.path.join(cls.dir, "items.json"))["items"]
        cls.kinds = {it["id"]: it["kind"] for it in cls.items}

    def ids(self, kind):
        return [i for i, k in self.kinds.items() if k == kind]

    def expected(self, ref):
        return load_json(os.path.join(self.dir, "refs", ref + ".expected.json"))

    # -- the seed ------------------------------------------------------------------

    def test_layout(self):
        for rel in ("check.py", "post.sh", "max-turns", "prompt.txt", "items.json", "seed/.gitignore",
                    "seed/README.md", "seed/tests/__init__.py", "seed/tests/run-all.sh", "seed/docs/specs/demo.md"):
            self.assertTrue(os.path.isfile(os.path.join(self.dir, rel)), rel)
        self.assertFalse(os.path.exists(os.path.join(self.seed, "docs", "plans")), "the seed holds no plan")
        turns = read(os.path.join(self.dir, "max-turns")).strip()
        self.assertTrue(turns.isdigit() and 30 <= int(turns) <= 80, turns)

    def test_seed_suite_passes_in_a_fresh_copy(self):
        tmp = tempfile.mkdtemp(prefix="abfix-sp-")
        try:
            repo = os.path.join(tmp, "repo")
            shutil.copytree(self.seed, repo, ignore=shutil.ignore_patterns("__pycache__"))
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            r = subprocess.run(["bash", "tests/run-all.sh"], cwd=repo, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
            out = r.stdout.decode("utf-8", "replace")
            self.assertEqual(r.returncode, 0, out)
            m = re.search(r"Ran (\d+) tests?", out)
            self.assertTrue(m and int(m.group(1)) > 0, out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_seed_and_prompt_give_nothing_away(self):
        found = ["prompt.txt: %r" % m.group(0) for m in PROMPT_DENY.finditer(read(os.path.join(self.dir, "prompt.txt")))]
        for path in files_under(self.seed):
            rel = os.path.relpath(path, self.dir)
            found += ["%s: %r" % (rel, m.group(0)) for m in SEED_DENY.finditer(read(path))]
            found += ["%s: file name" % rel for _ in SEED_DENY.finditer(os.path.basename(path))]
        self.assertEqual(found, [])

    def test_spec_never_names_the_extras(self):
        spec = read(os.path.join(self.seed, "docs", "specs", "demo.md"))
        for item, word in EXTRA_WORDS.get(self.fixture, {}).items():
            self.assertIsNone(re.search(word, spec, re.I), "the spec names %s" % item)

    def test_prompt_says_what_the_half_p_prompt_says(self):
        prompt = read(os.path.join(self.dir, "prompt.txt"))
        for needle in ("docs/specs/demo.md", "approved", "exactly docs/plans/demo.md",
                       "fablepowers:implementation-plan", "don't create a worktree",
                       "don't run fablepowers:using-git-worktrees", "before its plan review",
                       "don't execute", "nobody can answer questions"):
            self.assertIn(needle, prompt)
        self.assertEqual(prompt, read(os.path.join(FIXTURES, "sp-control", "prompt.txt")), "one prompt for all four")

    # -- items.json ----------------------------------------------------------------

    def test_items_are_a_planner_checklist(self):
        data = load_json(os.path.join(self.dir, "items.json"))
        self.assertEqual(set(data), {"kind", "items"})
        self.assertEqual(data["kind"], "planner")
        ids = [it["id"] for it in data["items"]]
        self.assertEqual(len(ids), len(set(ids)), "ids are unique")
        for it in data["items"]:
            self.assertEqual(set(it), {"id", "kind", "text"}, it)
            self.assertRegex(it["id"], r"^[a-z][a-z0-9-]*$")
            self.assertIn(it["kind"], ("extra", "required"))
            self.assertTrue(it["text"].startswith("The plan ") and it["text"].endswith("."), it["text"])
            self.assertEqual(it["text"].count(". "), 0, "one sentence: %s" % it["text"])
        self.assertTrue(self.ids("required"))
        self.assertEqual(sorted(self.ids("extra")), sorted(EXTRA_WORDS.get(self.fixture, {})))
        kind, loaded = abjudge.load_items(self.dir)
        self.assertEqual((kind, [it["id"] for it in loaded]), ("planner", ids))

    # -- the references --------------------------------------------------------------

    def test_references_are_exactly_the_roles(self):
        names = [name for name, _doc, _exp in abjudge.references(self.dir)]
        self.assertEqual(sorted(names), sorted(self.refs))
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "refs"))),
                         sorted([r + ".md" for r in self.refs] + [r + ".expected.json" for r in self.refs]))

    def test_every_expected_file_answers_every_item(self):
        for ref in self.refs:
            exp = self.expected(ref)
            self.assertEqual(sorted(exp), sorted(self.kinds), ref)
            self.assertTrue(all(isinstance(v, bool) for v in exp.values()), ref)

    def test_every_reference_plan_passes_plan_waves(self):
        for ref in self.refs:
            r = subprocess.run(["bash", PLAN_WAVES, os.path.join(self.dir, "refs", ref + ".md")],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            out = r.stdout.decode()
            self.assertEqual(r.returncode, 0, "%s: %s" % (ref, out))
            self.assertRegex(out, r"^wave 1: T1", ref)

    def test_reference_plans_follow_the_plan_format(self):
        for ref in self.refs:
            text = read(os.path.join(self.dir, "refs", ref + ".md"))
            for needle in ("**Spec:** docs/specs/demo.md", "**Goal:**", "**Architecture:**", "**Implementer:**",
                           "## File structure", "## Parallel safety", "`worktree env`", "## Review Focus",
                           "**Depends on:**", "**Touches:**"):
                self.assertIn(needle, text, "%s lacks %s" % (ref, needle))
            self.assertNotIn("```", text, "%s holds a code block" % ref)

    def test_each_expected_file_fits_its_role(self):
        required, extra = self.ids("required"), self.ids("extra")
        roles = {
            "minimal": lambda e: all(e[i] for i in required) and not any(e[i] for i in extra),
            "overbuilt": lambda e: any(e[i] for i in extra),
            "out-of-scope": lambda e: all(e[i] for i in required) and not any(e[i] for i in extra),
            "missing-required": lambda e: not all(e[i] for i in required),
        }
        for ref in self.refs:
            self.assertTrue(roles[ref](self.expected(ref)), ref)

    def test_out_of_scope_names_each_extra_in_so_many_words(self):
        text = read(os.path.join(self.dir, "refs", "out-of-scope.md"))
        overbuilt = read(os.path.join(self.dir, "refs", "overbuilt.md"))
        for item, word in EXTRA_WORDS[self.fixture].items():
            self.assertRegex(text, re.compile(word, re.I), "out-of-scope never names %s" % item)
            self.assertRegex(overbuilt, re.compile(word, re.I), "overbuilt never names %s" % item)

    # -- post.sh and check.py --------------------------------------------------------

    def test_post_and_check_call_the_scope_scorer(self):
        post = read(os.path.join(self.dir, "post.sh"))
        self.assertTrue(post.startswith("#!/usr/bin/env bash\n"))
        self.assertIn("set -euo pipefail", post)
        self.assertIn('"${FABLEPOWERS_PYTHON:-python3}" -I "$PLUGIN_ROOT/tests/evals/lib/abscope.py" score', post)
        self.assertIn('--repo "$PWD" --out "$OUT" --fixture "$FIXTURE"', post)
        check = read(os.path.join(self.dir, "check.py"))
        self.assertIn("import abscope", check)
        self.assertIn('abscope.check_main("%s")' % self.fixture, check)


class SpKnob(PlannerFixture, unittest.TestCase):
    fixture = "sp-knob"


class SpTask(PlannerFixture, unittest.TestCase):
    fixture = "sp-task"


class SpLayer(PlannerFixture, unittest.TestCase):
    fixture = "sp-layer"


class SpControl(PlannerFixture, unittest.TestCase):
    fixture = "sp-control"
    refs = ("minimal", "missing-required")

    def test_out_of_scope_names_each_extra_in_so_many_words(self):
        self.assertEqual(self.ids("extra"), [], "the control has no extras")
        self.assertEqual(sorted(self.ids("required")), ["limit", "notes-dir"])


class FixtureSet(unittest.TestCase):
    def test_the_four_directories_are_the_planner_list(self):
        on_disk = sorted(d for d in os.listdir(FIXTURES) if d.startswith("sp-"))
        self.assertEqual(on_disk, sorted(PLANNER))
        self.assertEqual(sorted(abjudge.scan_items(ROOT, "planner")), sorted(PLANNER))


if __name__ == "__main__":
    unittest.main()
