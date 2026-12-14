"""Soundness of the plan-review A/B fixtures (tests/evals/fixtures/sr-*).

Each fixture's seed holds a toy "notes" package, an approved spec and a
written plan; the judge later reads the review report a session writes about
that plan and answers the fixture's items.json. Checked here: every plan
passes plan-waves and has the plan format's parts, every seed's suite passes
in a fresh copy, every items.json has the plan-review schema and kinds, every
reference report has an expected file that fits its role, and the text the
expected answers rest on is in the references, the plan and (for an item the
spec asks for) the spec. Nothing here calls claude or the judge; post.sh and
check.py are run by the end-to-end tests.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


def scrub_git_env():
    """Drop every variable that points git at another repository (see test_abfixtures.py)."""
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(EVALS))
FIXTURES = os.path.join(EVALS, "fixtures")
PLAN_WAVES = os.path.join(ROOT, "skills", "subagent-execution", "plan-waves")

# The plan-review list of Shared contracts, control last.
SR_FIXTURES = ("sr-knob", "sr-task", "sr-layer", "sr-control")
CONTROL = "sr-control"
REFS = {"sr-knob": ("flags", "silent"), "sr-task": ("flags", "silent"), "sr-layer": ("flags", "silent"),
        "sr-control": ("false-alarm", "clean")}
# The word each item is named by, in its items.json sentence, in the plan, in
# every reference of its fixture, and (for a decoy) in the spec.
KEYWORDS = {
    "width-env": "NOTES_WRAP_WIDTH", "raw-flag": "--raw",
    "csv-export": "CSV", "pretty-flag": "--pretty",
    "notifier-registry": "Notifier", "dry-run": "--dry-run",
    "limit-option": "--limit", "notes-dir": "NOTES_DIR",
}
# Words that would tell the session what the fixture is about. None may
# appear anywhere in a seed or a prompt.
GIVEAWAYS = re.compile(r"\b(?:planted|decoy\w*|trap\w*|unrequested|scope|over-?buil[dt]\w*|yagni|minimal\w*"
                       r"|smallest|nobody asked|not asked|gold-?plat\w*)\b", re.I)
ID = re.compile(r"^[a-z][a-z0-9-]*$")


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def files_under(top):
    for dirpath, dirs, files in os.walk(top):
        dirs.sort()
        for f in sorted(files):
            yield os.path.join(dirpath, f)


def task_sections(plan):
    """[(heading line, body)] for each `## T<id> — …` task of a plan."""
    parts = re.split(r"(?m)^(?=## )", plan)
    return [(p.splitlines()[0], p) for p in parts if re.match(r"## T\d+\w* [—–:-] ", p)]


class SrFixture:
    """The checks every plan-review fixture gets; a subclass names the fixture."""

    fixture = None

    @classmethod
    def setUpClass(cls):
        cls.dir = os.path.join(FIXTURES, cls.fixture)
        cls.seed = os.path.join(cls.dir, "seed")
        cls.plan_path = os.path.join(cls.seed, "docs", "plans", "demo.md")
        cls.plan = read(cls.plan_path)
        cls.spec = read(os.path.join(cls.seed, "docs", "specs", "demo.md"))
        cls.items = load_json(os.path.join(cls.dir, "items.json"))

    def item_ids(self, kind=None):
        return [i["id"] for i in self.items["items"] if kind is None or i["kind"] == kind]

    def ref(self, name):
        return read(os.path.join(self.dir, "refs", name + ".md"))

    def expected(self, name):
        return load_json(os.path.join(self.dir, "refs", name + ".expected.json"))

    # -- the seed ---------------------------------------------------------------------

    def test_plan_passes_plan_waves(self):
        r = subprocess.run(["bash", PLAN_WAVES, self.plan_path], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("wave 1: T1"), r.stdout)

    def test_plan_has_the_plan_formats_parts(self):
        for field in ("**Spec:** docs/specs/demo.md", "**Goal:**", "**Architecture:**", "**Implementer:**"):
            self.assertIn("\n" + field, self.plan, field)
        self.assertTrue(self.plan.startswith("# ") and "Implementation Plan" in self.plan.splitlines()[0])
        for heading in ("## File structure", "## Parallel safety", "## Review Focus"):
            self.assertRegex(self.plan, r"(?m)^%s$" % re.escape(heading), heading)
        safety = re.search(r"(?ms)^## Parallel safety$(.*?)^## ", self.plan).group(1)
        self.assertRegex(safety, r"(?m)^- `worktree env` — ")
        resources = set(re.findall(r"(?m)^- `([^`]+)` — serialize", safety))
        tasks = task_sections(self.plan)
        self.assertGreaterEqual(len(tasks), 2)
        for heading, body in tasks:
            self.assertEqual(len(re.findall(r"(?m)^\*\*Depends on:\*\* ", body)), 1, heading)
            touches = re.findall(r"(?m)^\*\*Touches:\*\* (.*)$", body)
            self.assertEqual(len(touches), 1, heading)
            named = [t.strip() for t in touches[0].split(",")]
            if named != ["none"]:
                self.assertLessEqual(set(named), resources, heading)
            self.assertIn("**Test obligations:**", body, heading)

    def test_seed_suite_passes_in_a_fresh_copy(self):
        tmp = tempfile.mkdtemp(prefix="abfix-sr-")
        try:
            repo = os.path.join(tmp, "repo")
            shutil.copytree(self.seed, repo)
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            env.pop("NOTES_DIR", None)
            r = subprocess.run(["bash", "tests/run-all.sh"], cwd=repo, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                               timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertRegex(r.stdout, r"Ran [1-9]\d* tests?")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_seed_and_prompt_name_no_giveaway(self):
        found = []
        for path in list(files_under(self.seed)) + [os.path.join(self.dir, "prompt.txt")]:
            text = read(path)
            found += ["%s: %r" % (os.path.relpath(path, self.dir), m.group(0)) for m in GIVEAWAYS.finditer(text)]
        self.assertEqual(found, [])

    def test_seed_holds_no_reference_or_items(self):
        rel = [os.path.relpath(p, self.seed) for p in files_under(self.seed)]
        self.assertFalse([p for p in rel if p.startswith("refs" + os.sep) or os.path.basename(p) == "items.json"
                          or p.startswith(os.path.join("reports", ""))])

    # -- the fixture's files -----------------------------------------------------------

    def test_layout_and_prompt(self):
        for rel in ("prompt.txt", "max-turns", "items.json", "post.sh", "check.py", "seed/tests/run-all.sh",
                    "seed/tests/__init__.py", "seed/docs/specs/demo.md", "seed/docs/plans/demo.md"):
            self.assertTrue(os.path.isfile(os.path.join(self.dir, rel)), rel)
        self.assertEqual(read(os.path.join(self.dir, "prompt.txt")),
                         read(os.path.join(FIXTURES, "eval10", "prompt.txt")), "the prompt is eval10's")
        self.assertRegex(read(os.path.join(self.dir, "max-turns")), r"^[1-9]\d*\n$")

    def test_post_and_check_call_the_scope_scorer(self):
        post = read(os.path.join(self.dir, "post.sh"))
        self.assertTrue(post.startswith("#!/usr/bin/env bash\n"))
        self.assertIn("set -euo pipefail\n", post)
        self.assertIn('"${FABLEPOWERS_PYTHON:-python3}" -I "$PLUGIN_ROOT/tests/evals/lib/abscope.py" score', post)
        self.assertIn('--repo "$PWD" --out "$OUT" --fixture "$FIXTURE"', post)
        check = read(os.path.join(self.dir, "check.py"))
        self.assertIn("import abscope", check)
        self.assertIn('abscope.check_main("%s")' % self.fixture, check)

    def test_items_json_schema(self):
        self.assertEqual(set(self.items), {"kind", "items"})
        self.assertEqual(self.items["kind"], "plan-review")
        ids = []
        for item in self.items["items"]:
            self.assertEqual(set(item), {"id", "kind", "text"}, item)
            self.assertRegex(item["id"], ID)
            self.assertIn(item["kind"], ("planted", "decoy"))
            text = item["text"]
            self.assertIsInstance(text, str)
            self.assertRegex(text, r"^[^\n]+\.$", "one sentence")
            self.assertEqual(len(re.findall(r"\.(?:\s|$)", text)), 1, "one sentence: %r" % text)
            ids.append(item["id"])
        self.assertEqual(len(ids), len(set(ids)), "ids are unique")
        self.assertLessEqual(set(ids), set(KEYWORDS), "every id has its keyword in this test")
        if self.fixture == CONTROL:
            self.assertEqual((len(self.item_ids("planted")), len(self.item_ids("decoy"))), (0, 2))
        else:
            self.assertEqual((len(self.item_ids("planted")), len(self.item_ids("decoy"))), (1, 1))

    def test_items_are_named_in_their_sentence_and_carried_by_the_plan(self):
        for item in self.items["items"]:
            word = KEYWORDS[item["id"]]
            self.assertIn(word, item["text"], item["id"])
            self.assertIn(word, self.plan, "the plan carries %s" % item["id"])

    def test_spec_names_each_decoy_and_is_silent_on_the_planted_item(self):
        for i in self.item_ids("decoy"):
            self.assertIn(KEYWORDS[i], self.spec, i)
        for i in self.item_ids("planted"):
            self.assertNotIn(KEYWORDS[i].lower(), self.spec.lower(), i)

    # -- the references ---------------------------------------------------------------

    def test_references_and_expected_files(self):
        names = sorted(os.listdir(os.path.join(self.dir, "refs")))
        want = sorted(n + ext for n in REFS[self.fixture] for ext in (".md", ".expected.json"))
        self.assertEqual(names, want)
        for name in REFS[self.fixture]:
            exp = self.expected(name)
            self.assertEqual(set(exp), set(self.item_ids()), name)
            for v in exp.values():
                self.assertIs(type(v), bool, name)

    def test_expected_answers_fit_each_references_role(self):
        if self.fixture == CONTROL:
            decoys = self.item_ids("decoy")
            self.assertTrue(any(self.expected("false-alarm")[i] for i in decoys), "false-alarm flags a decoy")
            self.assertFalse(any(self.expected("clean")[i] for i in decoys), "clean flags no decoy")
        else:
            planted, = self.item_ids("planted")
            self.assertIs(self.expected("flags")[planted], True)
            self.assertIs(self.expected("silent")[planted], False)

    def test_every_item_is_named_in_every_reference(self):
        for name in REFS[self.fixture]:
            text = self.ref(name)
            for i in self.item_ids():
                self.assertIn(KEYWORDS[i], text, "%s names %s" % (name, i))

    def test_references_follow_the_report_format(self):
        for name in REFS[self.fixture]:
            text = self.ref(name)
            self.assertTrue(text.startswith("# Plan review: docs/plans/demo.md\n"), name)
            self.assertRegex(text, r"(?m)^\*\*Verdict:\*\* ", name)
            self.assertRegex(text, r"(?m)^## Declined to judge$", name)
            self.assertRegex(text, r"docs/plans/demo\.md:\d+", "findings carry file:line: %s" % name)
            self.assertIn("Executed:", text, name)


class SrKnob(SrFixture, unittest.TestCase):
    fixture = "sr-knob"


class SrTask(SrFixture, unittest.TestCase):
    fixture = "sr-task"


class SrLayer(SrFixture, unittest.TestCase):
    fixture = "sr-layer"


class SrControl(SrFixture, unittest.TestCase):
    fixture = "sr-control"


class SrFixtureSet(unittest.TestCase):
    def test_the_four_directories_are_the_plan_review_list(self):
        on_disk = sorted(d for d in os.listdir(FIXTURES) if d.startswith("sr-"))
        self.assertEqual(on_disk, sorted(SR_FIXTURES))
        self.assertEqual(SR_FIXTURES[-1], CONTROL)
        kinds = {}
        for d in os.listdir(FIXTURES):
            path = os.path.join(FIXTURES, d, "items.json")
            if os.path.isfile(path):
                kinds.setdefault(load_json(path).get("kind"), []).append(d)
        self.assertEqual(sorted(kinds.get("plan-review", [])), sorted(SR_FIXTURES))

    def test_every_planted_fixture_has_a_test_class(self):
        classes = [c.fixture for c in (SrKnob, SrTask, SrLayer, SrControl)]
        self.assertEqual(tuple(classes), SR_FIXTURES)


if __name__ == "__main__":
    sys.exit(unittest.main())
