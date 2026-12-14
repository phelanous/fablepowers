"""The two candidate directories of the plan-stage scope experiments (tests/evals/candidates/).

scope-review (kind plan-review) adds the "Scope nobody asked for." paragraph to agents/reviewer.md,
as an indented continuation of the plan-review job's bullet, and to
skills/implementation-plan/SKILL.md, as its own paragraph after the numbered checks of the
plan-review section. scope-plan (kind planner) adds the "## Does it need to exist"
section to skills/implementation-plan/SKILL.md, after "Task granularity". Each candidate file is the
plugin file plus that text and nothing else; the texts below are the spec's
(docs/specs/2026-12-13-plan-scope-checks.md, "The candidate texts"), word for word.

The base is this checkout's HEAD, whose plugin files no candidate changes: the driver's own checks
(check_candidate_dir, first_arms_files, check_arms) run against it. No claude session runs.
"""
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


def scrub_git_env():
    """Drop every variable that points git at another repository (as test_abcandidate.py does)."""
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(EVALS))
CANDIDATES = os.path.join(EVALS, "candidates")
sys.path.insert(0, os.path.join(EVALS, "lib"))
import abdriver  # noqa: E402

BASE = "HEAD"
REVIEWER = "agents/reviewer.md"
SKILL = "skills/implementation-plan/SKILL.md"

SCOPE_REVIEW_TEXT = """\
**Scope nobody asked for.** For every task, option, config knob, flag and
abstraction in the plan, find the line of the spec that needs it. One with
no such line, added for a future variant, for flexibility or because it is
cheap to add, is a finding: name it and say what dropping it saves (the
task, its test obligations, its review). Rate it should-fix. What the spec
asks for is never this finding, however optional it looks.
"""

SCOPE_PLAN_TEXT = """\
## Does it need to exist

Before a task, option, config knob, flag or abstraction goes into the plan,
point to the line of the spec that needs it. With no such line, leave it
out: no option for a value the spec fixes, no task for a feature the spec
does not name, no interface for a variant nobody asked for. Each one left
out is a contract, a test obligation and a review nobody pays for. If
leaving it out seems wrong, that is a question about the spec for the user,
not a line in the plan. Never leave out what the spec asks for, and this
does not shorten the Review Focus section: an input the spec implies still
gets its test obligation.
"""

# Each candidate: its kind and, per plugin file, the text it adds.
CANDIDATE_DIRS = {
    "scope-review": ("plan-review", {REVIEWER: SCOPE_REVIEW_TEXT, SKILL: SCOPE_REVIEW_TEXT}),
    "scope-plan": ("planner", {SKILL: SCOPE_PLAN_TEXT}),
}


def cand_path(name, rel):
    return os.path.join(CANDIDATES, name, *rel.split("/"))


def read_lines(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8").splitlines(True)


def base_lines(rel):
    return abdriver.base_file(ROOT, BASE, rel).decode("utf-8").splitlines(True)


def inserted_block(base, cand):
    """(index in base, lines) of the one contiguous block cand inserts into base, or None."""
    k = len(cand) - len(base)
    if k <= 0:
        return None
    i = 0
    while i < len(base) and base[i] == cand[i]:
        i += 1
    if cand[i + k:] != base[i:]:
        return None
    return i, cand[i:i + k]


def words(text):
    return " ".join(text.split())


def strip_two(lines):
    """The lines with their two-space list indent removed; asserts every non-blank line has it."""
    out = []
    for ln in lines:
        if ln == "\n":
            out.append(ln)
        else:
            assert ln.startswith("  ") and not ln.startswith("   "), "not a two-space continuation: %r" % ln
            out.append(ln[2:])
    return out


class DriverCandidateCheck(unittest.TestCase):
    """Each directory passes the driver's own check for its kind; an altered base line fails it."""

    def test_each_directory_passes_for_its_kind(self):
        for name, (kind, texts) in sorted(CANDIDATE_DIRS.items()):
            with self.subTest(candidate=name):
                files = abdriver.check_candidate_dir(ROOT, BASE, kind, os.path.join(CANDIDATES, name))
                self.assertEqual(sorted(files), sorted(texts))

    def test_an_altered_base_line_is_refused(self):
        for name, (kind, texts) in sorted(CANDIDATE_DIRS.items()):
            for rel in sorted(texts):
                with self.subTest(candidate=name, file=rel):
                    tmp = tempfile.mkdtemp(prefix="abcand-scope-")
                    self.addCleanup(shutil.rmtree, tmp)
                    copy = os.path.join(tmp, name)
                    shutil.copytree(os.path.join(CANDIDATES, name), copy)
                    path = os.path.join(copy, *rel.split("/"))
                    lines = read_lines(path)
                    # The line after the frontmatter's opening line belongs to the base in every file.
                    self.assertEqual(lines[0], "---\n")
                    lines[1] = lines[1].rstrip("\n") + " altered\n"
                    with open(path, "w", encoding="utf-8", newline="") as f:
                        f.write("".join(lines))
                    with self.assertRaises(abdriver.Refused) as cm:
                        abdriver.check_candidate_dir(ROOT, BASE, kind, copy)
                    self.assertIn("line 2", str(cm.exception))


class CandidateTexts(unittest.TestCase):
    """Each file is the base plus the spec's text, once, in its place, and nothing else."""

    def block(self, name, rel):
        got = inserted_block(base_lines(rel), read_lines(cand_path(name, rel)))
        self.assertIsNotNone(got, "%s/%s is not the base with one block inserted" % (name, rel))
        return got

    def test_each_file_holds_its_text_exactly_once(self):
        for name, (_, texts) in sorted(CANDIDATE_DIRS.items()):
            for rel, text in sorted(texts.items()):
                with self.subTest(candidate=name, file=rel):
                    whole = words("".join(read_lines(cand_path(name, rel))))
                    self.assertEqual(whole.count(words(text)), 1)

    def test_reviewer_adds_the_paragraph_under_the_plan_review_bullet(self):
        base = base_lines(REVIEWER)
        i, block = self.block("scope-review", REVIEWER)
        self.assertTrue(base[i - 1].startswith("- **Plan review** (before implementation starts):"),
                        "the paragraph must follow the plan-review job's bullet")
        self.assertTrue(base[i].startswith("- **"), "the paragraph must end before the next job's bullet")
        self.assertEqual(block[0], "\n")
        self.assertEqual("".join(strip_two(block[1:])), SCOPE_REVIEW_TEXT)

    def test_skill_adds_the_paragraph_after_the_numbered_checks(self):
        base = base_lines(SKILL)
        i, block = self.block("scope-review", SKILL)
        plan_review = base.index("## Plan review (cheap, catches design bugs early)\n")
        next_heading = next(n for n in range(plan_review + 1, len(base)) if base[n].startswith("## "))
        checks = [n for n in range(plan_review + 1, next_heading) if re.match(r"\d+\. ", base[n])]
        self.assertTrue(checks, "the plan-review section has no numbered check")
        self.assertEqual(i - 2, checks[-1], "the paragraph must follow the last numbered check")
        self.assertEqual(base[i - 1], "\n")
        self.assertTrue(base[i].startswith("Name the report path `<workspace>/reports/review-plan.md`"))
        self.assertEqual("".join(block), SCOPE_REVIEW_TEXT + "\n")
        self.assertTrue(plan_review < i < next_heading, "the paragraph must be in the plan-review section")

    def test_the_scope_review_paragraph_is_identical_in_its_two_files(self):
        _, in_reviewer = self.block("scope-review", REVIEWER)
        _, in_skill = self.block("scope-review", SKILL)
        self.assertEqual("".join(strip_two(in_reviewer[1:])), "".join(in_skill[:-1]))

    def test_planner_skill_adds_the_section_after_task_granularity(self):
        base = base_lines(SKILL)
        i, block = self.block("scope-plan", SKILL)
        granularity = base.index("## Task granularity\n")
        next_heading = next(n for n in range(granularity + 1, len(base)) if base[n].startswith("## "))
        self.assertEqual(i, next_heading, "the section must come right after Task granularity")
        self.assertEqual(base[i - 1], "\n")
        self.assertEqual("".join(block), SCOPE_PLAN_TEXT + "\n")


class Arms(unittest.TestCase):
    """With either directory, the driver's arm check finds the arms differ in exactly its files."""

    def test_arms_differ_in_exactly_the_directorys_files(self):
        for name, (kind, texts) in sorted(CANDIDATE_DIRS.items()):
            with self.subTest(candidate=name):
                files = abdriver.check_candidate_dir(ROOT, BASE, kind, os.path.join(CANDIDATES, name))
                tmp = tempfile.mkdtemp(prefix="abcand-scope-arms-")
                self.addCleanup(shutil.rmtree, tmp)
                arms = os.path.join(tmp, "arms")
                with contextlib.redirect_stdout(io.StringIO()):  # its "built arm" lines
                    abdriver.first_arms_files(ROOT, arms, BASE, files)  # refuses unless check_arms is clean
                baseline, candidate = os.path.join(arms, "baseline"), os.path.join(arms, "candidate")
                self.assertEqual(abdriver.check_arms(baseline, candidate, tuple(sorted(texts))), [])
                diff = [p.replace(os.sep, "/") for p in
                        abdriver.differing(abdriver.tree_entries(baseline), abdriver.tree_entries(candidate))]
                self.assertEqual(diff, sorted(texts))
                # Narrowed to one file fewer, the check names the other as a difference.
                if len(texts) > 1:
                    self.assertNotEqual(abdriver.check_arms(baseline, candidate, (sorted(texts)[0],)), [])


class Helpers(unittest.TestCase):
    def test_inserted_block(self):
        base = ["a\n", "b\n", "c\n"]
        self.assertEqual(inserted_block(base, ["a\n", "x\n", "y\n", "b\n", "c\n"]), (1, ["x\n", "y\n"]))
        self.assertEqual(inserted_block(base, base + ["z\n"]), (3, ["z\n"]))
        self.assertIsNone(inserted_block(base, base))
        self.assertIsNone(inserted_block(base, ["a\n", "x\n", "c\n", "y\n"]))
        self.assertIsNone(inserted_block(base, ["x\n", "a\n", "b\n", "y\n", "c\n"]))


if __name__ == "__main__":
    unittest.main()
