"""The candidate seat file (tests/evals/candidates/smallest-complete-solution/).

Holds the candidate to its definition, so it cannot drift from the seat it is a
candidate for: agents/implementer.md plus added lines only, all of them between
the seat's step 2 and step 3 of "How you work"; the added text is the paragraph
quoted in docs/rationale.md (Decisions 2026-12-13), word for word; the
frontmatter is the seat's, byte for byte. Reads tracked files only.
"""
import os
import re
import subprocess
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
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SEAT = os.path.join(ROOT, "agents", "implementer.md")
CANDIDATE = os.path.join(ROOT, "tests", "evals", "candidates", "smallest-complete-solution", "implementer.md")
RATIONALE = os.path.join(ROOT, "docs", "rationale.md")
HEADING = "## Decisions (2026-12-13): the smallest complete solution"


def lines(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8").splitlines(keepends=True)


def is_subsequence(short, long):
    it = iter(long)
    return all(any(x == y for y in it) for x in short)


def step_index(seat, number):
    """Index of the seat's "How you work" step `number` (a line starting `N. `)."""
    start = seat.index("## How you work\n")
    for i in range(start, len(seat)):
        if seat[i].startswith("%d. " % number):
            return i
    raise AssertionError("the seat has no step %d under How you work" % number)


def added_block(seat, cand):
    """The candidate's lines inserted before the seat's step 3, or None if it is not exactly that."""
    i3 = step_index(seat, 3)
    k = len(cand) - len(seat)
    if k <= 0 or cand[:i3] != seat[:i3] or cand[i3 + k:] != seat[i3:]:
        return None
    return cand[i3:i3 + k]


def frontmatter(text_lines):
    if not text_lines or text_lines[0] != "---\n":
        raise AssertionError("no frontmatter")
    end = text_lines.index("---\n", 1)
    return "".join(text_lines[:end + 1])


def quoted_words(rationale_lines, heading=HEADING):
    """Words of the first `>` block under the line `heading` (matched whole), markers removed."""
    found = [i for i, ln in enumerate(rationale_lines) if ln.rstrip("\n") == heading]
    if len(found) != 1:
        raise AssertionError("expected exactly one heading line %r, found %d" % (heading, len(found)))
    i = found[0] + 1
    while i < len(rationale_lines) and not rationale_lines[i].startswith(">"):
        if rationale_lines[i].startswith("## "):
            raise AssertionError("no quote under %r" % heading)
        i += 1
    words = []
    while i < len(rationale_lines) and rationale_lines[i].startswith(">"):
        words.extend(re.sub(r"^>", "", rationale_lines[i]).split())
        i += 1
    if not words:
        raise AssertionError("no quote under %r" % heading)
    return words


class CandidateSeat(unittest.TestCase):
    def setUp(self):
        self.seat = lines(SEAT)
        self.cand = lines(CANDIDATE)

    def test_seat_lines_in_order_plus_more(self):
        self.assertTrue(is_subsequence(self.seat, self.cand),
                        "a line of agents/implementer.md is missing from the candidate or out of order")
        self.assertGreater(len(self.cand), len(self.seat))

    def test_added_lines_lie_between_step_2_and_step_3(self):
        block = added_block(self.seat, self.cand)
        self.assertIsNotNone(block, "the candidate is not the seat with one block inserted before step 3")
        self.assertEqual(step_index(self.seat, 2), step_index(self.seat, 3) - 1,
                         "the insertion point must follow the line holding step 2")
        self.assertTrue(self.seat[step_index(self.seat, 2)].startswith("2. **Implement the task.**"))
        for ln in block:  # indented to stay inside step 2's list item
            self.assertTrue(ln == "\n" or ln.startswith("   "), "added line not indented: %r" % ln)

    def test_added_text_is_the_rationale_quote_word_for_word(self):
        block = added_block(self.seat, self.cand)
        self.assertIsNotNone(block)
        self.assertEqual(" ".join(block).split(), quoted_words(lines(RATIONALE)))

    def test_frontmatter_is_the_seats(self):
        self.assertEqual(frontmatter(self.cand).encode("utf-8"), frontmatter(self.seat).encode("utf-8"))


class Helpers(unittest.TestCase):
    """The readers above, on small synthetic inputs."""

    def test_heading_is_matched_whole_not_by_prefix(self):
        doc = [HEADING + ", revisited\n", "\n", "> wrong words\n", "\n",
               HEADING + "\n", "\n", "> right\n", ">\n", "> 1. words\n", "\n", "> later quote\n"]
        self.assertEqual(quoted_words(doc), ["right", "1.", "words"])
        with self.assertRaises(AssertionError):
            quoted_words(doc[:4])

    def test_a_quote_under_the_next_heading_is_not_taken(self):
        with self.assertRaises(AssertionError):
            quoted_words([HEADING + "\n", "text\n", "## Other\n", "> quote\n"])

    def test_added_block_refuses_other_shapes(self):
        seat = ["---\n", "model: opus\n", "---\n", "## How you work\n", "1. a\n", "2. b\n", "3. c\n", "4. d\n"]
        ok = seat[:6] + ["   x\n"] + seat[6:]
        self.assertEqual(added_block(seat, ok), ["   x\n"])
        self.assertIsNone(added_block(seat, seat))                            # equal
        self.assertIsNone(added_block(seat, seat[:5] + ["   x\n"] + seat[5:]))  # before step 2
        self.assertIsNone(added_block(seat, seat[:7] + ["   x\n"] + seat[7:]))  # after step 3
        self.assertIsNone(added_block(seat, ok[:4] + ok[5:] + ["y\n"]))        # drops a line
        self.assertFalse(is_subsequence(seat, seat[:4] + [seat[5], seat[4]] + seat[6:] + ["y\n"]))


if __name__ == "__main__":
    unittest.main()
