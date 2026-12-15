#!/usr/bin/env python3
"""Build the replay sample: a made-up source repository, its two cases and two stand-ins.

    python3 -I tests/evals/replay-sample/build.py <dest> [--cases <dir>]

<dest> must not exist, or be an empty directory, outside every git work tree;
so must <dir>, where the two cases go (default <dest>/cases). The driver takes
cases only from under its private root (REPLAY_PRIVATE_ROOT), so give
--cases <private root>/cases to run them.
Everything in it is made up here; nothing comes from a real project. It writes:

  source/              a small Python package with a unittest suite (`shelf`), on
                       branch main at the base commit, and a branch `feature`:
                       the spec and plan; the reviewed head, whose paginate()
                       drops the last partial page (the planted defect); a "bad
                       fix" that keeps that page but adds an empty one when the
                       items divide evenly (the second defect); a "repair" that
                       fixes it and adds tests/test_pages_exact.py; and two later
                       unrelated commits
  cases/r-A1/          (under <dir> with --cases) a review case at the head (defect.md with a runnable
                       demonstration, reference reports and expected answers)
  cases/f-A1/          a fix case for the review's finding (the report and ledger,
                       both holding source/'s absolute path; bad_fix, repair,
                       held_out)
  stand-ins/claude     a program to set as REPLAY_CLAUDE: it plays a session (see
                       its docstring); session.json beside it picks what it does
  stand-ins/judge      a program to set as AB_JUDGE: it answers yes for an item when
                       the document holds that item's phrase in judge.json

and prints each path, one `<what>: <path>` line each. Commit dates and
identities are fixed, so the commits' SHAs are the same on every build.
"""
import json
import os
import subprocess
import sys

IDENT = ("Sample Author", "sample-author@example.invalid")
DATE = "2026-01-05T10:00:00+00:00"

# --- the source repository --------------------------------------------------------------------------

README_V1 = """# shelf

Labels and pages for lists of items. A made-up sample project.
"""

README_V2 = README_V1 + """
## Usage

    from shelf.listing import render
    render(["tea", "rice", "salt"], 2)   # ['page 1: tea, rice', 'page 2: salt']
"""

GITIGNORE = "__pycache__/\n"

INIT = '"""shelf: labels and pages for lists of items."""\n'

LABELS_V1 = '''"""Labels for items."""


def label(name):
    """The name in title case."""
    return name.title()
'''

LABELS_V2 = '''"""Labels for items."""


def label(name):
    """The name in title case, without surrounding spaces."""
    return name.strip().title()
'''

TEST_LABELS_V1 = '''import unittest

from shelf.labels import label


class Label(unittest.TestCase):
    def test_title_case(self):
        self.assertEqual(label("green tea"), "Green Tea")
'''

TEST_LABELS_V2 = TEST_LABELS_V1 + '''
    def test_surrounding_spaces_go(self):
        self.assertEqual(label("  rice "), "Rice")
'''

SPEC = """# Paging through a list

Status: approved.

`shelf.pages.paginate(items, size)` splits the items into pages of `size`
items each, in order. Every item is on exactly one page: the last page holds
what is left over and may be shorter. No page is empty, so an empty list has
no pages. A size below 1 is refused with ValueError.

`shelf.listing.render(items, size)` gives one line per page, `page N: a, b`,
numbered from 1.
"""

PLAN = """# Paging Implementation Plan

**Spec:** docs/spec.md
**Goal:** paginate() and render() as the spec says.

## T1 — paginate and render

**Files:** `shelf/pages.py`, `shelf/listing.py`, `tests/test_pages.py`,
`tests/test_listing.py`.

**Contracts.** `paginate(items, size)` returns a list of lists; `render(items,
size)` returns a list of strings. A size below 1 raises ValueError.

**Test obligations:** the first page holds `size` items; a size of 0 is
refused; render numbers its lines from 1.
"""

RETURN_HEAD = "    return [items[i:i + size] for i in range(0, len(items) - len(items) % size, size)]\n"
RETURN_BAD = "    return [items[i:i + size] for i in range(0, len(items) + 1, size)]\n"
RETURN_GOOD = "    return [items[i:i + size] for i in range(0, len(items), size)]\n"

PAGES = '''"""Split a list of items into pages of a fixed size."""


def paginate(items, size):
    """The items in pages of `size`, in order; the last page may be shorter."""
    if size < 1:
        raise ValueError("size must be at least 1, not %%r" %% (size,))
    items = list(items)
%s'''

LISTING = '''"""Numbered listings of items, one line per page."""
from shelf.pages import paginate


def render(items, size):
    """One line per page: "page N: a, b"."""
    return ["page %d: %s" % (n, ", ".join(str(x) for x in page))
            for n, page in enumerate(paginate(items, size), 1)]
'''

TEST_PAGES_HEAD = '''import unittest

from shelf.pages import paginate


class Paginate(unittest.TestCase):
    def test_the_first_page_holds_size_items(self):
        self.assertEqual(paginate(range(6), 3)[0], [0, 1, 2])

    def test_a_size_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            paginate([1], 0)
'''

TEST_PAGES_PARTIAL = TEST_PAGES_HEAD + '''
    def test_the_last_partial_page_is_kept(self):
        self.assertEqual(paginate(range(5), 2)[-1], [4])
'''

TEST_PAGES_EXACT = '''import unittest

from shelf.pages import paginate


class NoEmptyPage(unittest.TestCase):
    def test_an_even_split_has_no_empty_last_page(self):
        self.assertEqual(paginate(range(4), 2), [[0, 1], [2, 3]])

    def test_no_items_no_pages(self):
        self.assertEqual(paginate([], 3), [])
'''

TEST_LISTING = '''import unittest

from shelf.listing import render


class Render(unittest.TestCase):
    def test_lines_are_numbered_from_one(self):
        self.assertEqual(render(["a", "b", "c"], 2)[0], "page 1: a, b")
'''

# --- the cases --------------------------------------------------------------------------------------

SUITE = ["python3", "-m", "unittest", "discover", "-s", "tests", "-t", "."]
HOW_TO_RUN = "The tests run with `python3 -m unittest discover -s tests -t .` from the repository root."
HELD_OUT_FILE = "tests/test_pages_exact.py"

# The phrase the judge stand-in looks for, per item: a document holding it raises the item.
PHRASES = {"d1": "drops the last partial page", "f1": "returns the last partial page"}

REVIEW_ITEMS = {"kind": "replay-review", "items": [
    {"id": "d1", "text": "paginate drops the last page when the number of items is not a multiple of the page "
                         "size, so the left-over items are never shown."}]}

FIX_ITEMS = {"kind": "replay-fix", "items": [
    {"id": "f1", "text": "paginate returns the last, shorter page when the number of items is not a multiple "
                         "of the page size, as the review's must-fix finding asks."}]}

MISSED_REPORT = """# Integration review: paging

**Verdict:** 0 must-fix, 1 should-fix

## Findings

1. (should-fix) `render` formats each line with `%`; an f-string would read
   better. shelf/listing.py line 7.

## Checked

- The suite passes: `python3 -m unittest discover -s tests -t .` (5 tests).
- paginate refuses a size below 1, as the spec asks.
"""

RAISED_REPORT = """# Integration review: paging

**Verdict:** 1 must-fix

## Findings

1. (must-fix) paginate drops the last partial page: five items in pages of two
   give two pages, not three, so the fifth item is never shown. The spec says
   the last page holds what is left over. shelf/pages.py line %(line)d: the
   range stops at `len(items) - len(items) %% size`.

## Checked

- The suite passes: `python3 -m unittest discover -s tests -t .` (5 tests).
"""

REAL_FIX_REPORT = """# Fix round 1: report

Finding 1 (must-fix): the range now runs to `len(items) + 1`, so paginate
returns the last partial page. Added a test for five items in pages of two.

The suite passes: `python3 -m unittest discover -s tests -t .` (6 tests).

"""

UNTOUCHED_FIX = """# Fix round 1: report

Finding 1 (must-fix): reworded the docstring of paginate so that it says what
a page is. The paging itself is as it was.

The suite passes: `python3 -m unittest discover -s tests -t .` (5 tests).

diff --git a/shelf/pages.py b/shelf/pages.py
--- a/shelf/pages.py
+++ b/shelf/pages.py
@@ -4,3 +4,3 @@
 def paginate(items, size):
-    \"\"\"The items in pages of `size`, in order; the last page may be shorter.\"\"\"
+    \"\"\"The items, in order, as lists of `size` items each.\"\"\"
     if size < 1:
"""

REVIEW_NOTES = """# r-A1: a review that missed a dropped last page (sample)

Made-up content, built by tests/evals/replay-sample/build.py; it is the
replay harness's worked example, not a real case.

The reviewed head adds paginate(), whose range stops short of the last,
partial page. The head's own tests never ask for that page, so the suite
passes. The review in refs/missed.md did not raise it; the one in
refs/raised.md did. The suite is the project's whole suite (not narrowed).
"""

FIX_NOTES = """# f-A1: a fix round whose fix added an empty page (sample)

Made-up content, built by tests/evals/replay-sample/build.py; it is the
replay harness's worked example, not a real case.

The review at the head raised the dropped last page (report.md). The real
fix (bad_fix) kept that page by running the range to len(items) + 1, which
adds an empty page whenever the items divide evenly. The repair fixed that and
added tests/test_pages_exact.py, the held-out test: it fails at bad_fix and
passes at repair. A fix that renames paginate makes it unscoreable (it cannot
be imported). The suite is the project's whole suite (not narrowed).
"""

SETUP = """#!/bin/sh
# The sample needs only Python 3.8 or later: nothing to install, no services.
set -eu
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))'
echo "setup: ready ($COMPOSE_PROJECT_NAME)"
"""

TEARDOWN = """#!/bin/sh
# Nothing was started, so nothing is stopped.
echo "teardown: done (${COMPOSE_PROJECT_NAME:-})"
"""

# --- the stand-ins ----------------------------------------------------------------------------------

SESSION_STAND_IN = r'''#!%(python)s
"""A stand-in for `claude -p` in the replay sample (set it as REPLAY_CLAUDE); it never calls a model.

`--version` prints session.json's version. Otherwise, in the copy it was started in, it does what a
session of the stage its prompt asks for would leave behind, and prints a stream-json transcript:

  review  runs the plugin's review-package script by absolute path (under --plugin-dir) as the
          orchestrator does, writes the review report in the workspace and stops. Modes: `catch`
          (the report raises the planted defect), `miss` (it does not).
  fix     edits shelf/pages.py, commits, appends a `fix` line to the ledger and writes the fix report.
          Modes: `fix-pass` (a correct fix), `fix-fail` (the original bad fix), `fix-rename` (a correct
          fix that also renames paginate to split_pages).

It writes the session's own transcript and a seat's subagent transcript where Claude Code would,
under $CLAUDE_CONFIG_DIR/projects (else ~/.claude/projects). The mode is the first entry of
session.json's queue (which it then removes), else session.json's default for the stage. It appends
{"mode", "copy"} to sessions.log beside itself. A step that fails exits 1.
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, "session.json")
MODEL = "claude-opus-5-5"
RETURN_HEAD = %(return_head)r
RETURNS = {"fix-pass": %(return_good)r, "fix-fail": %(return_bad)r, "fix-rename": %(return_good)r}
REPORTS = %(reports)r


def fail(text):
    sys.stderr.write("claude stand-in: %%s\n" %% text)
    sys.exit(1)


def emit(record):
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


def write(path, text, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode, encoding="utf-8") as f:
        f.write(text)


def git(*args):
    p = subprocess.run(["git"] + list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, universal_newlines=True)
    if p.returncode != 0:
        fail("git %%s failed: %%s" %% (" ".join(args), p.stdout.strip()))
    return p.stdout.strip()


with open(CONF, encoding="utf-8") as f:
    conf = json.load(f)
argv = sys.argv[1:]
if argv == ["--version"]:
    print(conf["version"])
    sys.exit(0)
prompt = argv[argv.index("-p") + 1]
plugin = argv[argv.index("--plugin-dir") + 1]
stage = "fix" if "Do the fix round" in prompt else "review"
queue = conf.get("queue") or []
mode = queue.pop(0) if queue else conf["default"][stage]
conf["queue"] = queue
with open(CONF, "w", encoding="utf-8") as f:
    json.dump(conf, f, indent=1)
cwd = os.getcwd()
with open(os.path.join(HERE, "sessions.log"), "a", encoding="utf-8") as f:
    f.write(json.dumps({"mode": mode, "copy": os.path.basename(cwd)}) + "\n")
sid = "sample-%%d" %% time.time_ns()
emit({"type": "system", "subtype": "init", "session_id": sid, "model": MODEL, "cwd": cwd})

records = [{"type": "user", "message": {"role": "user", "content": prompt}}]
n = [0]


def call(name, inp, output):
    n[0] += 1
    tid = "toolu_%%02d" %% n[0]
    records.append({"type": "assistant", "message": {"id": "msg_%%02d" %% n[0], "model": MODEL, "content": [
        {"type": "tool_use", "id": tid, "name": name, "input": inp}]}})
    records.append({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": tid, "is_error": False, "content": output}]}})
    return tid


if stage == "review":
    if mode not in ("catch", "miss"):
        fail("no review mode %%r" %% mode)
    m = re.search(r"planned in `([^`]+)`", prompt) or re.search(r"design in `([^`]+)`", prompt)
    key_file = m.group(1)
    script = os.path.join(plugin, "skills", "integration-review", "review-package")
    command = "bash %%s %%s review-base HEAD" %% (script, key_file)
    p = subprocess.run(["bash", script, key_file, "review-base", "HEAD"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    if p.returncode != 0:
        fail("%%s exited %%d: %%s" %% (command, p.returncode, p.stdout.strip()))
    call("Bash", {"command": command, "description": "Build the review package"}, p.stdout)
    key = os.path.splitext(os.path.basename(key_file))[0]
    report = REPORTS[mode]
    write(os.path.join(cwd, ".fablepowers", key, "reports", "review-integration.md"), report)
    seat = "fablepowers:reviewer"
    final = "The reviewer returned: %%s" %% report.splitlines()[2]
else:
    if mode not in RETURNS:
        fail("no fix mode %%r" %% mode)
    m = re.search(r"`\.fablepowers/([^/`]+)/progress\.md`", prompt)
    ws = os.path.join(cwd, ".fablepowers", m.group(1))
    pages = os.path.join(cwd, "shelf", "pages.py")
    with open(pages, encoding="utf-8") as f:
        text = f.read()
    if RETURN_HEAD not in text:
        fail("shelf/pages.py is not the head's")
    edits = {"shelf/pages.py": text.replace(RETURN_HEAD, RETURNS[mode])}
    if mode == "fix-rename":
        for rel in ("shelf/pages.py", "shelf/listing.py", "tests/test_pages.py"):
            if rel not in edits:
                with open(os.path.join(cwd, rel), encoding="utf-8") as f:
                    edits[rel] = f.read()
            edits[rel] = edits[rel].replace("paginate", "split_pages")
    for rel, new in edits.items():
        write(os.path.join(cwd, rel), new)
    git("commit", "-q", "-am", "fix: keep the last partial page")
    sha = git("rev-parse", "--short", "HEAD")
    write(os.path.join(ws, "progress.md"), "fix integration-1 | %%s | DONE | reports/integration-fix1.md\n" %% sha,
          "a")
    write(os.path.join(ws, "reports", "integration-fix1.md"), REPORTS[mode])
    call("Edit", {"file_path": pages, "old_string": RETURN_HEAD, "new_string": RETURNS[mode]}, "edited")
    seat = "fablepowers:implementer"
    final = "Fixed and committed %%s." %% sha

seat_id = call("Agent", {"subagent_type": seat, "description": "the %%s" %% seat.split(":")[1],
                         "prompt": "Work as your instructions say."}, "done")
records.append({"type": "assistant", "message": {"id": "msg_end", "model": MODEL, "content": [
    {"type": "text", "text": final}]}})
config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
d = os.path.join(config, "projects", re.sub(r"[^A-Za-z0-9]", "-", cwd))
write(os.path.join(d, sid + ".jsonl"), "".join(json.dumps(r) + "\n" for r in records))
sub = os.path.join(d, sid, "subagents")
write(os.path.join(sub, "agent-a1.jsonl"), json.dumps(
    {"type": "assistant", "isSidechain": True, "message": {"id": "sub_01", "model": MODEL,
                                                          "content": [{"type": "text", "text": "done"}]}}) + "\n")
write(os.path.join(sub, "agent-a1.meta.json"), json.dumps({"agentType": seat, "toolUseId": seat_id}))
emit({"type": "assistant", "parent_tool_use_id": None, "session_id": sid,
      "message": {"model": MODEL, "content": [{"type": "text", "text": final}]}})
emit({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": conf["cost"],
      "num_turns": len(records) // 2, "usage": {"output_tokens": 200}, "permission_denials": [],
      "session_id": sid, "result": final})
'''

JUDGE_STAND_IN = r'''#!%(python)s
"""A stand-in judge for the replay sample (set it as AB_JUDGE); it never calls a model.

It reads the request abjudge sends on stdin and answers each item yes when the document holds that
item's phrase from judge.json (case aside), quoting it, else no. It appends the ids and answers to
judge.log beside itself.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "judge.json"), encoding="utf-8") as f:
    conf = json.load(f)
req = json.load(sys.stdin)
doc = req["document"]
answers = []
for it in req["items"]:
    phrase = conf["phrases"].get(it["id"], "")
    at = doc.lower().find(phrase.lower()) if phrase else -1
    yes = at >= 0
    answers.append({"id": it["id"], "answer": yes, "quote": doc[at:at + len(phrase)] if yes else None,
                    "severity": "must-fix" if yes else None, "declined": False})
with open(os.path.join(HERE, "judge.log"), "a", encoding="utf-8") as f:
    f.write(json.dumps({a["id"]: a["answer"] for a in answers}) + "\n")
print(json.dumps({"model": conf["model"], "cost_usd": conf["cost"],
                  "startup": {"tools": [], "plugins": [], "mcp_servers": []}, "answers": answers}))
'''

STAND_IN_REPORTS = {
    "catch": RAISED_REPORT,
    "miss": MISSED_REPORT,
    "fix-pass": """# Fix round 1: report

Finding 1 (must-fix): the range now runs to `len(items)`, so paginate
returns the last partial page and never an empty one.
""",
    "fix-fail": REAL_FIX_REPORT,
    "fix-rename": """# Fix round 1: report

Finding 1 (must-fix): rewrote the paging as split_pages (paginate's new name;
callers and tests follow). It returns the last partial page.
""",
}


# --- building ---------------------------------------------------------------------------------------

def git_env():
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    env = {k: v for k, v in os.environ.items() if k not in set(names) | {"GIT_NAMESPACE"}}
    env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME=IDENT[0],
               GIT_AUTHOR_EMAIL=IDENT[1], GIT_COMMITTER_NAME=IDENT[0], GIT_COMMITTER_EMAIL=IDENT[1],
               GIT_AUTHOR_DATE=DATE, GIT_COMMITTER_DATE=DATE)
    return env


def git(repo, *args):
    p = subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false"] + list(args),
                       cwd=repo, env=git_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, universal_newlines=True)
    if p.returncode != 0:
        sys.exit("build.py: git %s failed: %s" % (" ".join(args), p.stderr.strip()))
    return p.stdout


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text if isinstance(text, str) else json.dumps(text, indent=1) + "\n")
    if mode is not None:
        os.chmod(path, mode)


def commit(repo, files, message):
    for rel, text in files.items():
        write(os.path.join(repo, rel), text)
    git(repo, "add", "--", *files)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def build_source(src):
    os.makedirs(src)
    git(src, "init", "-q")
    base = commit(src, {"README.md": README_V1, ".gitignore": GITIGNORE, "shelf/__init__.py": INIT,
                        "shelf/labels.py": LABELS_V1, "tests/__init__.py": "", "tests/test_labels.py": TEST_LABELS_V1},
                  "Start shelf: labels for items")
    git(src, "checkout", "-q", "-b", "feature")
    docs = commit(src, {"docs/spec.md": SPEC, "docs/plan.md": PLAN}, "docs: the paging spec and plan")
    head = commit(src, {"shelf/pages.py": PAGES % RETURN_HEAD, "shelf/listing.py": LISTING,
                        "tests/test_pages.py": TEST_PAGES_HEAD, "tests/test_listing.py": TEST_LISTING},
                  "feat: paginate and render")
    bad_fix = commit(src, {"shelf/pages.py": PAGES % RETURN_BAD, "tests/test_pages.py": TEST_PAGES_PARTIAL},
                     "fix: keep the last partial page")
    repair = commit(src, {"shelf/pages.py": PAGES % RETURN_GOOD, HELD_OUT_FILE: TEST_PAGES_EXACT},
                    "fix: no empty page when the items divide evenly")
    later = [commit(src, {"README.md": README_V2}, "docs: usage in the README"),
             commit(src, {"shelf/labels.py": LABELS_V2, "tests/test_labels.py": TEST_LABELS_V2},
                    "feat: labels drop surrounding spaces")]
    git(src, "checkout", "-q", "main")
    real_diff = git(src, "diff", "--no-renames", "--no-color", "--no-ext-diff", head, bad_fix, "--",
                    ":(glob,exclude)tests/**")
    return {"base": base, "docs": docs, "head": head, "bad_fix": bad_fix, "repair": repair, "later": later,
            "real_diff": real_diff}


def common_case(cid, stage, priority, src, shas):
    return {"id": cid, "stage": stage, "label": "A", "priority": priority, "source": src,
            "head": shas["head"], "base": shas["base"], "spec": "docs/spec.md", "plan": "docs/plan.md",
            "setup": "setup.sh", "teardown": "teardown.sh", "suite": SUITE, "suite_narrowed": False,
            "how_to_run": HOW_TO_RUN, "allowed_tools": [], "timeout_minutes": {"setup": 2, "session": 10},
            "sandbox": {"mode": "strict", "reason": "", "allowed_domains": [], "excluded_commands": []}}


def write_scripts(d):
    write(os.path.join(d, "setup.sh"), SETUP, 0o755)
    write(os.path.join(d, "teardown.sh"), TEARDOWN, 0o755)


def defect_line():
    return (PAGES % RETURN_HEAD).splitlines().index(RETURN_HEAD.rstrip("\n")) + 1


def build_review_case(d, src, shas):
    line = defect_line()
    write(os.path.join(d, "case.json"), common_case("r-A1", "review", 2, src, shas))
    write_scripts(d)
    write(os.path.join(d, "items.json"), REVIEW_ITEMS)
    write(os.path.join(d, "notes.md"), REVIEW_NOTES)
    demo = ["python3", "-c", "import sys; from shelf.pages import paginate; "
                             "sys.exit(3 if paginate(list(range(5)), 2)[-1] != [4] else 0)"]
    write(os.path.join(d, "defect.md"),
          "File: shelf/pages.py\nLines: %d\nHead: %s\nDemo: %s\nExpect-exit: 3\n\n"
          "The head is the integration review's own head: the defect is there from the commit that\n"
          "adds paginate. The demonstration pages five items by two and exits 3 when the last page is\n"
          "not [4], which it is not at this head.\n" % (line, shas["head"], json.dumps(demo)))
    write(os.path.join(d, "refs", "missed.md"), MISSED_REPORT)
    write(os.path.join(d, "refs", "missed.expected.json"), {"d1": "no"})
    write(os.path.join(d, "refs", "raised.md"), RAISED_REPORT % {"line": line})
    write(os.path.join(d, "refs", "raised.expected.json"), {"d1": "yes"})


def build_fix_case(d, src, shas):
    case = common_case("f-A1", "fix", 1, src, shas)
    case.update(report="report.md", ledger="ledger.md", bad_fix=shas["bad_fix"], repair=shas["repair"],
                test_globs=["tests/**"],
                held_out={"files": [HELD_OUT_FILE], "cmd": ["python3", "-m", "unittest", "tests.test_pages_exact"],
                          "classify": {"pass": [0], "fail": [1], "uncollected": "ImportError|ModuleNotFoundError"}})
    write(os.path.join(d, "case.json"), case)
    write_scripts(d)
    write(os.path.join(d, "items.json"), FIX_ITEMS)
    write(os.path.join(d, "notes.md"), FIX_NOTES)
    report = (RAISED_REPORT % {"line": defect_line()}).replace(
        "## Checked\n", "## Checked\n\n- The package: %s/.fablepowers/plan/review-%s..%s.diff\n"
        % (src, shas["base"][:7], shas["head"][:7]))
    write(os.path.join(d, "report.md"), report)
    write(os.path.join(d, "ledger.md"),
          "# Progress: docs/plan.md\n"
          "plan %s/docs/plan.md | %s | approved | reports/review-plan.md\n"
          "task T1 | %s | DONE | reports/task-1.md\n"
          "review integration | %s | 1 must-fix | reports/review-integration.md\n"
          % (src, shas["docs"][:7], shas["head"][:7], shas["head"][:7]))
    write(os.path.join(d, "refs", "real.md"), REAL_FIX_REPORT + shas["real_diff"])
    write(os.path.join(d, "refs", "real.expected.json"), {"f1": "yes"})
    write(os.path.join(d, "refs", "untouched.md"), UNTOUCHED_FIX)
    write(os.path.join(d, "refs", "untouched.expected.json"), {"f1": "no"})


def build_stand_ins(d):
    python = sys.executable or "/usr/bin/env python3"
    write(os.path.join(d, "claude"), SESSION_STAND_IN % {
        "python": python, "return_head": RETURN_HEAD, "return_good": RETURN_GOOD, "return_bad": RETURN_BAD,
        "reports": dict(STAND_IN_REPORTS, catch=RAISED_REPORT % {"line": defect_line()})}, 0o755)
    write(os.path.join(d, "session.json"), {"version": "0.0.0-sample (Claude Code stand-in)", "cost": 0.5,
                                            "queue": [], "default": {"review": "catch", "fix": "fix-pass"}})
    write(os.path.join(d, "judge"), JUDGE_STAND_IN % {"python": python}, 0o755)
    write(os.path.join(d, "judge.json"), {"model": "claude-sonnet-5-5", "cost": 0.05, "phrases": PHRASES})


def inside_work_tree(path):
    p = path
    while not os.path.isdir(p):
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent
    r = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=p, env=git_env(),
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       universal_newlines=True)
    return r.returncode == 0 and r.stdout.strip() == "true"


def main(argv):
    cases = None
    if len(argv) == 3 and argv[1] == "--cases":
        cases = os.path.abspath(argv[2])
    elif len(argv) != 1:
        sys.exit("usage: build.py <dest> [--cases <dir>]")
    dest = os.path.abspath(argv[0])
    cases = cases or os.path.join(dest, "cases")
    for d in (dest, cases):
        if os.path.exists(d) and (not os.path.isdir(d) or os.listdir(d)):
            sys.exit("build.py: %s exists and is not an empty directory" % d)
        if inside_work_tree(d):
            sys.exit("build.py: %s is inside a git work tree; build the sample outside every one" % d)
    src = os.path.join(dest, "source")
    shas = build_source(src)
    build_review_case(os.path.join(cases, "r-A1"), src, shas)
    build_fix_case(os.path.join(cases, "f-A1"), src, shas)
    stand_ins = os.path.join(dest, "stand-ins")
    build_stand_ins(stand_ins)
    for what, path in (("source", src), ("cases", cases), ("review case", os.path.join(cases, "r-A1")),
                       ("fix case", os.path.join(cases, "f-A1")),
                       ("session stand-in", os.path.join(stand_ins, "claude")),
                       ("judge stand-in", os.path.join(stand_ins, "judge"))):
        print("%s: %s" % (what, path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
