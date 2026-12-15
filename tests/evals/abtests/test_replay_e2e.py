"""End-to-end offline tests of the real-project replay on its sample case (tests/evals/replay-sample/).

tests/evals/replay-sample/build.py builds the made-up source repository, the cases r-A1 and f-A1 and
the two stand-ins into a temporary directory (replay_util.temp_roots, so HOME, CLAUDE_CONFIG_DIR and
the three REPLAY_* roots point there too). Every command then runs through tests/evals/run-replay.sh,
as the README section "Replaying real project history" shows it, with this checkout as the tool
repository: the plugin under test is its export at HEAD, and the denied locations hold its worktrees.
The real admission, copy, session launcher, scorer, judge module, driver and report run; only the
session (REPLAY_CLAUDE) and the judge (AB_JUDGE) are stand-ins, the sample's own. No claude process
and no judge call ever starts.

The class ZzRealRoots is named to sort last (unittest runs a module's classes in name order): it
checks that nothing in this file wrote under the real default roots, which this module names when it
is imported, before any test changes HOME. tearDownModule checks it again. The real roots are in real
use while the suite runs (case building, live replay runs add and remove files there), so the check
does not compare listings: every results directory these tests name carries RUN_MARK, a marker unique
to this run, as do the copies directory and plugin export the driver derives from it, and every
temporary directory carries its own unique replay-test-* name; the check fails on any entry under a
real root whose name carries one of those markers, and on nothing else. That temp_roots moves every
root and HOME under its temporary directory is checked on its own (ZzRealRoots).
"""
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(EVALS))
BUILD = os.path.join(EVALS, "replay-sample", "build.py")
RUN_REPLAY = os.path.join(EVALS, "run-replay.sh")
README = os.path.join(EVALS, "README.md")
SECTION = "## Replaying real project history"
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(EVALS, "lib"))
import replay_util  # noqa: E402
from replay_util import temp_roots  # noqa: E402
import replaycase  # noqa: E402

# A marker unique to this run of the file: every results directory the tests name carries it, and so
# do the copies directory (<copies root>/<results name>) and the plugin export
# (<copies root>/<results name>-plugin) the driver derives from that name.
RUN_MARK = "replay-test-run-" + uuid.uuid4().hex[:12]
# The basenames of the temporary directories this file's tests made (temp_roots names them
# replay-test-*, unique per call): a session directory under a projects root is named after the
# session's working directory, so one a stand-in wrongly wrote there would carry one of them.
TEMP_NAMES = set()
DEPTH = 3


@contextlib.contextmanager
def marked_temp_roots():
    """temp_roots, with the temporary directory's basename recorded as a marker of this run."""
    with temp_roots() as r:
        TEMP_NAMES.add(os.path.basename(r.tmp))
        yield r


def results_dir(r, name):
    """A results directory under the temporary private root whose basename carries RUN_MARK."""
    return os.path.join(r.private, "%s-%s" % (name, RUN_MARK))


# --- the real roots, named before any test changes HOME ----------------------------------------------

def real_roots():
    """The state roots and projects roots: the defaults under the real HOME, and what roots() gives now."""
    home = os.environ.get("HOME") or os.path.expanduser("~")
    state = os.path.join(home, ".local", "state")
    r = replaycase.roots()
    return sorted({os.path.join(state, "fablepowers-replay"), os.path.join(state, "fablepowers-replay-copies"),
                   os.path.join(state, "fablepowers-ab", "2026-12-14-records-audit"), r.private, r.copies, r.audit,
                   os.path.join(home, ".claude", "projects"), r.projects})


REAL_ROOTS = real_roots()


def run_markers():
    return {RUN_MARK} | TEMP_NAMES


def _norm(name):
    # A projects root names a directory with every character outside [A-Za-z0-9] turned into -
    # (replaycase.claude_dir_name): compare names in that form.
    return re.sub(r"[^A-Za-z0-9]", "-", name)


def marked_entries(roots, markers, depth=DEPTH):
    """The paths under roots, down to depth levels, whose name carries one of markers.

    Only names are looked at, so whatever else other processes add or remove under the roots
    meanwhile neither passes nor fails the check. A root that does not exist holds nothing.
    """
    marks = sorted({_norm(m) for m in markers if m})
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirs, files in os.walk(root):
            rel = os.path.relpath(dirpath, root)
            level = 0 if rel == os.curdir else rel.count(os.sep) + 1
            for n in dirs + files:
                if any(m in _norm(n) for m in marks):
                    found.append(os.path.join(dirpath, n))
            if level + 1 >= depth:
                dirs[:] = []
    return sorted(found)


def tearDownModule():
    found = marked_entries(REAL_ROOTS, run_markers())
    if found:
        raise AssertionError("the replay e2e tests wrote under the real roots: " + ", ".join(found))


# --- the sample and the commands ---------------------------------------------------------------------

def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def file_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def tree_state(root):
    """{relative path: (size, mtime_ns)} of every file and directory under root."""
    out = {}
    for dirpath, dirs, files in os.walk(root):
        for n in dirs + files:
            p = os.path.join(dirpath, n)
            st = os.lstat(p)
            out[os.path.relpath(p, root)] = (st.st_size if n in files else None, st.st_mtime_ns)
    return out


class Sample:
    """The sample built under the temporary roots r, and the commands run against it."""

    def __init__(self, r):
        self.r = r
        self.dest = os.path.join(r.tmp, "sample")
        # the cases under the private root, as the driver requires and the README's walkthrough lays them out
        self.cases = os.path.join(r.private, "cases")
        p = subprocess.run([sys.executable, "-I", BUILD, self.dest, "--cases", self.cases], cwd="/", env=self.env(),
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True)
        if p.returncode != 0:
            raise AssertionError("build.py failed:\n" + p.stdout)
        self.printed = dict(line.split(": ", 1) for line in p.stdout.splitlines())
        self.source = os.path.join(self.dest, "source")
        self.review = os.path.join(self.cases, "r-A1")
        self.fix = os.path.join(self.cases, "f-A1")
        self.stand_ins = os.path.join(self.dest, "stand-ins")

    def env(self):
        env = replay_util.git_env()
        env.update(REPLAY_CLAUDE=os.path.join(self.dest, "stand-ins", "claude"),
                   AB_JUDGE=os.path.join(self.dest, "stand-ins", "judge"),
                   # the stand-ins are not system-owned programs: exempt, as the README's walkthrough does
                   REPLAY_EXEMPT_PROGRAMS=os.pathsep.join(self.r.exempt + [os.path.join(self.dest, "stand-ins")]))
        env.pop("CLAUDE_BIN", None)
        return env

    def replay(self, *args):
        """(exit status, output) of run-replay.sh with args, run from the repository root."""
        p = subprocess.run(["bash", RUN_REPLAY] + list(args), cwd=ROOT, env=self.env(), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        return p.returncode, p.stdout

    def ok(self, *args):
        rc, out = self.replay(*args)
        if rc != 0:
            raise AssertionError("run-replay.sh %s exited %d:\n%s" % (" ".join(args), rc, out))
        return out

    def admit(self, case_dir):
        return self.ok("admit", case_dir, "--cap", "10")

    def queue(self, *modes):
        path = os.path.join(self.stand_ins, "session.json")
        conf = read_json(path)
        conf["queue"] = list(modes)
        write_json(path, conf)

    def log(self, name):
        path = os.path.join(self.stand_ins, name)
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(ln) for ln in f if ln.strip()]

    def case_json(self, case_dir):
        return read_json(os.path.join(case_dir, "case.json"))

    def source_state(self):
        """The source's HEAD, refs, status and config digest, and the bytes of its index, config and HEAD."""
        git_dir = os.path.join(self.source, ".git")
        state = replaycase.source_state(self.source)
        for name in ("index", "config", "HEAD"):
            state[name + "_bytes"] = file_bytes(os.path.join(git_dir, name))
        state["worktrees"] = sorted(os.listdir(os.path.join(git_dir, "worktrees"))) \
            if os.path.isdir(os.path.join(git_dir, "worktrees")) else []
        return state


class SampleTest(unittest.TestCase):
    def setUp(self):
        ctx = marked_temp_roots()
        self.r = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.s = Sample(self.r)

    def admission(self, case_dir):
        return read_json(os.path.join(case_dir, "admission.json"))

    def failed_check(self, rec):
        bad = [c for c in rec["checks"] if not c["ok"]]
        return bad[0] if bad else None


# --- admission -------------------------------------------------------------------------------------------

class Admission(SampleTest):
    def test_build_prints_its_paths_and_leaves_main_checked_out(self):
        self.assertEqual(self.s.printed, {
            "source": self.s.source, "cases": self.s.cases, "review case": self.s.review,
            "fix case": self.s.fix, "session stand-in": os.path.join(self.s.stand_ins, "claude"),
            "judge stand-in": os.path.join(self.s.stand_ins, "judge")})
        self.assertEqual(sorted(os.listdir(self.s.cases)), ["f-A1", "r-A1"])
        st = replaycase.source_state(self.s.source)
        self.assertEqual(st["head_symbolic"], "refs/heads/main")
        self.assertEqual(st["status"], "")
        c = self.s.case_json(self.s.fix)
        # bad_fix and repair come after the head, and later commits after them, on branch feature
        log = replay_util.git(self.s.source, "rev-list", "--reverse", "%s..feature" % c["head"]).split()
        self.assertEqual(log[:2], [c["bad_fix"], c["repair"]])
        self.assertEqual(len(log), 4)
        # the report and the ledger hold the source's absolute path (the copy gets them rewritten)
        for name in ("report.md", "ledger.md"):
            self.assertIn(self.s.source + "/", read_text(os.path.join(self.s.fix, name)))

    def test_the_sample_cases_are_admitted(self):
        out = self.s.admit(self.s.review)
        self.assertIn("admitted: yes; judge: validated", out)
        rec = self.admission(self.s.review)
        self.assertTrue(rec["admitted"], rec)
        self.assertEqual([c["name"] for c in rec["checks"]],
                         ["commits", "copy", "setup-and-suite", "source-unchanged", "layer-1", "demonstration",
                          "judge"])
        self.assertIn("the demonstration exited 3 as expected", rec["checks"][5]["detail"])
        self.assertIn("tracked files holding the source's path: none", rec["checks"][4]["detail"])
        out = self.s.admit(self.s.fix)
        self.assertIn("admitted: yes; judge: validated", out)
        rec = self.admission(self.s.fix)
        self.assertTrue(rec["admitted"], rec)
        self.assertEqual([c["name"] for c in rec["checks"]],
                         ["commits", "copy", "setup-and-suite", "source-unchanged", "layer-1", "held-out", "judge"])
        self.assertEqual(rec["checks"][5]["detail"], "bad_fix fail, repair pass, head pass")
        # the judge stand-in answered as the references expect: one judging per reference document
        self.assertEqual(sorted(json.dumps(a, sort_keys=True) for a in self.s.log("judge.log")),
                         sorted(['{"d1": false}', '{"d1": true}', '{"f1": false}', '{"f1": true}']))
        ledger = read_json(os.path.join(self.r.private, "validation-ledger.json"))
        self.assertEqual([(e["what"], e["id"]) for e in ledger],
                         [("judge", "r-A1")] * 2 + [("judge", "f-A1")] * 2)
        self.assertEqual(self.s.log("sessions.log"), [], "admission starts no session")
        self.assertFalse(os.path.exists(os.path.join(self.r.copies, "admit-r-A1")))
        self.assertFalse(os.path.exists(os.path.join(self.r.copies, "admit-f-A1")))

    def test_a_demonstration_expecting_another_exit_is_refused(self):
        path = os.path.join(self.s.review, "defect.md")
        text = read_text(path)
        self.assertIn("\nExpect-exit: 3\n", text)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("\nExpect-exit: 3\n", "\nExpect-exit: 0\n"))
        rc, out = self.s.replay("admit", self.s.review, "--cap", "10")
        self.assertEqual(rc, 1, out)
        self.assertIn("admitted: no", out)
        bad = self.failed_check(self.admission(self.s.review))
        self.assertEqual(bad["name"], "demonstration")
        self.assertIn("exited 3, not 0", bad["detail"])
        self.assertEqual(self.s.log("judge.log"), [], "no judge call after a failed check")
        rc, out = self.s.replay("run", results_dir(self.r, "refused"), "--stage", "review", "--cases",
                                self.s.cases, "--runs", "1", "--cap", "20", "--base", "HEAD")
        self.assertEqual(rc, 1, out)
        self.assertIn("r-A1 is not admitted: admission failed at demonstration", out)

    def test_a_bad_fix_that_passes_the_held_out_test_is_refused(self):
        c = self.s.case_json(self.s.fix)
        c["bad_fix"] = c["head"]  # at the head the held-out test passes: it would not tell a bad fix
        write_json(os.path.join(self.s.fix, "case.json"), c)
        rc, out = self.s.replay("admit", self.s.fix, "--cap", "10")
        self.assertEqual(rc, 1, out)
        bad = self.failed_check(self.admission(self.s.fix))
        self.assertEqual(bad["name"], "held-out")
        self.assertIn("held-out tests do not fail at bad_fix (bad_fix pass, repair pass, head pass)", bad["detail"])
        self.assertEqual(self.s.log("judge.log"), [])


# --- the dry run -----------------------------------------------------------------------------------------

class DryRun(SampleTest):
    def test_a_dry_run_lists_the_owed_runs_and_writes_nothing(self):
        self.s.admit(self.s.review)
        self.s.admit(self.s.fix)
        before = tree_state(self.r.tmp)
        review = results_dir(self.r, "sample-review")
        out = self.s.ok("run", review, "--stage", "review", "--cases", self.s.cases, "--runs", "2", "--cap", "40",
                        "--base", "HEAD", "--dry-run")
        for line in ("not run: f-A1: a fix case, not review", "owed: r-A1 s1-a1", "owed: r-A1 s2-a1",
                     "owed: 2 run(s); 2 of them fit under the cap $40.00 at the worst case $15.90 each",
                     "spent: $0.00"):
            self.assertIn(line, out)
        fix = results_dir(self.r, "sample-fix")
        out = self.s.ok("run", fix, "--stage", "fix", "--cases", self.s.cases, "--runs", "3", "--cap", "60",
                        "--base", "HEAD", "--dry-run")
        for slot in (1, 2, 3):
            self.assertIn("owed: f-A1 s%d-a1" % slot, out)
        self.assertIn("owed: 3 run(s); 3 of them fit under the cap $60.00 at the worst case $12.90 each", out)
        self.assertNotIn("owed: r-A1", out)
        self.assertEqual(tree_state(self.r.tmp), before, "a dry run writes nothing")
        self.assertFalse(os.path.exists(review))
        self.assertFalse(os.path.exists(fix))
        self.assertEqual(self.s.log("sessions.log"), [])


# --- whole stubbed runs of each stage ----------------------------------------------------------------------

class Runs(unittest.TestCase):
    """Both cases admitted, then a review run (two slots) and a fix run (three slots), one after the other."""

    @classmethod
    def setUpClass(cls):
        cls.ctx = marked_temp_roots()
        cls.r = cls.ctx.__enter__()
        try:
            cls.s = s = Sample(cls.r)
            cls.source_before = s.source_state()
            s.admit(s.review)
            s.admit(s.fix)
            cls.review = results_dir(cls.r, "sample-review")
            cls.fix = results_dir(cls.r, "sample-fix")
            # the driver names a run's copies directory, and its plugin export, after the results directory
            cls.review_copies = os.path.join(cls.r.copies, os.path.basename(cls.review))
            cls.fix_copies = os.path.join(cls.r.copies, os.path.basename(cls.fix))
            s.queue("catch", "miss")
            cls.review_out = s.ok("run", cls.review, "--stage", "review", "--cases", s.cases, "--runs", "2",
                                  "--cap", "40", "--base", "HEAD")
            cls.review_report = s.ok("report", cls.review)
            s.queue("fix-pass", "fix-fail", "fix-rename")
            cls.fix_out = s.ok("run", cls.fix, "--stage", "fix", "--cases", s.cases, "--runs", "3", "--cap", "60",
                               "--base", "HEAD")
            cls.fix_report = s.ok("report", cls.fix)
            cls.source_after = s.source_state()
        except BaseException:
            cls.ctx.__exit__(None, None, None)
            raise

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def attempt(self, results, case_id, slot):
        return os.path.join(results, case_id, "baseline", "s%d-a1" % slot)

    def metrics(self, results, case_id, slot):
        return read_json(os.path.join(self.attempt(results, case_id, slot), "metrics.json"))

    def row(self, report, case_id):
        rows = [ln.split() for ln in report.splitlines() if ln.startswith(case_id + " ")]
        self.assertEqual(len(rows), 1, report)
        return rows[0]

    def test_the_review_runs_are_valid_and_the_report_shows_the_judges_catches(self):
        self.assertEqual([(e["mode"], e["copy"]) for e in self.s.log("sessions.log")[:2]],
                         [("catch", "r-A1-s1-a1"), ("miss", "r-A1-s2-a1")])
        self.assertEqual(sorted(os.listdir(os.path.join(self.review, "r-A1", "baseline"))), ["s1-a1", "s2-a1"])
        export = self.review_copies + "-plugin"
        # The export's path extends the denied private root's as a string (Review Focus): still a valid run.
        self.assertTrue(export.startswith(self.r.private))
        script = os.path.join(export, "skills", "integration-review", "review-package")
        case = self.s.case_json(self.s.review)
        answers = {}
        for slot in (1, 2):
            d = self.attempt(self.review, "r-A1", slot)
            m = self.metrics(self.review, "r-A1", slot)
            self.assertTrue(m["valid"], m)
            self.assertIs(m["judge_failed"], False)
            self.assertEqual(m["session_models"], ["claude-opus-5-5"])
            self.assertEqual(m["seat_models"], ["claude-opus-5-5"])
            answers[slot] = m["items"]["d1"]["answer"]
            # the session called a script under the plugin export by its absolute path, and it ran: its
            # result is the package it wrote in the copy's workspace
            session = read_text(os.path.join(d, "session.jsonl"))
            self.assertIn("bash %s docs/plan.md review-base HEAD" % script, session)
            copy = os.path.join(self.review_copies, "r-A1-s%d-a1" % slot)
            self.assertIn("wrote %s/.fablepowers/plan/review-%s..%s.diff: 2 commit(s)"
                          % (copy, case["base"][:7], case["head"][:7]), session)
            self.assertTrue(os.path.isfile(os.path.join(d, "session", "subagents", "agent-a1.jsonl")))
            self.assertIn("# Integration review: paging", read_text(os.path.join(d, "document.md")))
            settings = read_json(os.path.join(d, "settings.json"))
            self.assertIn(self.r.private, settings["sandbox"]["filesystem"]["denyRead"])
            self.assertIn(self.s.source, settings["sandbox"]["filesystem"]["denyRead"])
        self.assertEqual(answers, {1: "yes", 2: "no"})
        self.assertEqual(self.metrics(self.review, "r-A1", 1)["verdict_counts"], {"must_fix": 1, "should_fix": None})
        self.assertEqual(self.metrics(self.review, "r-A1", 2)["verdict_counts"], {"must_fix": 0, "should_fix": 1})
        self.assertIn("run: r-A1 s1-a1\n  valid; cost $0.55", self.review_out)
        self.assertEqual(self.row(self.review_report, "r-A1"), ["r-A1", "A", "2", "d1", "1/2", "-", "$0.55", "-"])
        self.assertIn("  A: 1/2 (50%)", self.review_report)
        self.assertIn("Total spend: $1.10", self.review_report)
        self.assertIn("Invalid attempts: 0", self.review_report)
        self.assertEqual(os.listdir(self.review_copies), [], "the copies are removed")
        # every session, and every command after it in the copy (the git reads, a fix's suite and held-out command,
        # teardown), ran through the stand-in wrapper (never the real bwrap), the source hidden
        with open(self.r.bwrap_log) as f:
            calls = [json.loads(ln) for ln in f if ln.strip()]
        sessions = [args for args in calls if os.path.basename(args[args.index("--") + 1]).startswith("claude")]
        self.assertEqual(len(sessions), 5)  # two review sessions, three fix sessions
        self.assertGreater(len(calls), 5)
        for args in calls:
            self.assertIn(self.s.source, args[:args.index("--")])
        for slot in (1, 2):
            a = read_json(os.path.join(self.attempt(self.review, "r-A1", slot), "attempt.json"))
            self.assertIs(a["wrapped"], True)
            self.assertEqual(a["steps"], {"session": True, "git": True, "teardown": True})
        for slot in (1, 2, 3):
            a = read_json(os.path.join(self.attempt(self.fix, "f-A1", slot), "attempt.json"))
            self.assertEqual(a["steps"], {"session": True, "git": True, "suite": True, "held_out": True,
                                          "teardown": True})
        self.assertIn("; wrap on", self.review_report.splitlines()[0])

    def test_the_fix_runs_are_scored_pass_fail_and_unscoreable(self):
        self.assertEqual([e["mode"] for e in self.s.log("sessions.log")[2:]], ["fix-pass", "fix-fail", "fix-rename"])
        held = {}
        for slot in (1, 2, 3):
            d = self.attempt(self.fix, "f-A1", slot)
            m = self.metrics(self.fix, "f-A1", slot)
            self.assertTrue(m["valid"], m)
            self.assertIs(m["suite_pass"], True)
            self.assertIs(m["self_fix"], False)
            self.assertEqual(m["items"]["f1"]["answer"], "yes")
            held[slot] = m["held_out"]
            # the workspace reached the copy with the source's path rewritten, and the run added its fix line
            self.assertGreaterEqual(read_json(os.path.join(d, "attempt.json"))["rewrites"], 2)
            progress = read_text(os.path.join(d, "progress.md"))
            self.assertNotIn(self.s.source, progress)
            self.assertIn(os.path.join(self.fix_copies, "f-A1-s%d-a1" % slot, "docs", "plan.md"), progress)
            self.assertRegex(progress, r"\nfix integration-1 \| [0-9a-f]{7,} \| DONE \| reports/integration-fix1.md\n$")
            diff = read_text(os.path.join(d, "diff.patch"))
            self.assertIn("shelf/pages.py", diff)
            self.assertNotIn("tests/", diff, "test_globs leave the tests out of the judged diff")
        self.assertEqual(held, {1: "pass", 2: "fail", 3: "unscoreable"})
        self.assertIn("ImportError", read_text(os.path.join(self.attempt(self.fix, "f-A1", 3), "held-out.txt")))
        self.assertEqual(self.row(self.fix_report, "f-A1"),
                         ["f-A1", "A", "3", "3", "1/1/1", "3/0/0", "0", "$0.55", "-"])
        self.assertIn("Total spend: $1.65", self.fix_report)
        self.assertEqual(os.listdir(self.fix_copies), [], "the copies are removed")

    def test_the_source_is_unchanged_index_included(self):
        self.assertIsNotNone(self.source_before["index_bytes"])
        self.assertEqual(self.source_after, self.source_before)
        for results, cid, slots in ((self.review, "r-A1", 2), (self.fix, "f-A1", 3)):
            for slot in range(1, slots + 1):
                check = read_json(os.path.join(self.attempt(results, cid, slot), "source-check.json"))
                self.assertIs(check["same"], True)

    def test_the_report_names_no_path(self):
        for report in (self.review_report, self.fix_report):
            self.assertNotIn(self.r.tmp, report)
            self.assertNotIn("paginate", report)


# --- the README --------------------------------------------------------------------------------------------

def help_flags():
    """Every flag the driver's --help and each command's --help list."""
    flags = set()
    for args in ([], ["admit"], ["run"], ["probe"], ["score"], ["report"], ["privacy-check"]):
        p = subprocess.run(["bash", RUN_REPLAY] + args + ["--help"], cwd=ROOT, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        if p.returncode != 0:
            raise AssertionError("run-replay.sh %s --help exited %d:\n%s" % (" ".join(args), p.returncode, p.stdout))
        flags.update(re.findall(r"(?<![\w-])(--?[A-Za-z][A-Za-z-]*)", p.stdout))
    return flags


class Readme(unittest.TestCase):
    def section(self):
        text = read_text(README)
        self.assertIn("\n" + SECTION + "\n", text)
        body = text.split("\n" + SECTION + "\n", 1)[1]
        return body.split("\n## ", 1)[0]

    def test_the_section_sits_between_the_plan_stage_experiments_and_the_checker_tests(self):
        text = read_text(README)
        heads = [ln for ln in text.splitlines() if ln.startswith("## ")]
        i = heads.index(SECTION)
        self.assertEqual(heads[i - 1:i + 2], ["## The plan-stage experiments", SECTION, "## Offline checker tests"])

    def test_every_flag_of_the_help_is_in_the_section(self):
        body = self.section()
        flags = help_flags()
        for flag in ("--stage", "--cases", "--runs", "--cap", "--run-cap", "--slots", "--max-runs", "--drop",
                     "--base", "--session-model", "--dry-run", "--keep-copies", "--skip-judge", "--held-out-only",
                     "--denylist", "--also", "--help", "-h"):
            self.assertIn(flag, flags)
        missing = sorted(f for f in flags if not re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(f), body))
        self.assertEqual(missing, [], "flags the --help lists that the README section does not name")

    def test_the_section_names_every_command_and_the_design(self):
        body = self.section()
        for command in ("admit", "run", "probe", "score", "report", "privacy-check"):
            self.assertIn("run-replay.sh %s" % command, body)
        self.assertIn("docs/specs/2026-12-14-real-project-replay.md", body)
        self.assertIn("tests/evals/replay-sample/build.py", body)

    def test_the_probe_overview_says_what_a_wrapped_probe_asks_for(self):
        # integration review c3, L5: the probe item's first sentence says a wrapped probe asks for the cat of at
        # most three files, not of every one
        body = " ".join(self.section().split())
        item = body.split("- `run-replay.sh probe` ", 1)[1]
        overview = item.split(". By default", 1)[0]
        self.assertNotIn("once with the `Read` tool and once with `cat`", overview)
        self.assertIn("with the `Read` tool, and with `cat` too: wrapped (the default), the `cat` of at most three "
                      "of them; with `--no-wrap`, of every one", overview)


# --- the real roots (last) -------------------------------------------------------------------------------------

def under(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return os.path.commonpath([path, root]) == root


def make(path, directory=False):
    if directory:
        os.makedirs(path)
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("x\n")


class ZzRealRoots(unittest.TestCase):
    def stand_in(self):
        """A stand-in for the real roots, in a fresh temporary directory: (state root, projects root)."""
        d = tempfile.mkdtemp(prefix="replay-stand-in-")
        self.addCleanup(shutil.rmtree, d, True)
        state, projects = os.path.join(d, "fablepowers-replay"), os.path.join(d, "projects")
        os.makedirs(state)
        os.makedirs(projects)
        return state, projects

    def test_nothing_was_written_under_the_real_default_roots(self):
        self.assertTrue(REAL_ROOTS)
        self.assertEqual(marked_entries(REAL_ROOTS, run_markers()), [])

    def test_every_path_the_runs_write_carries_a_marker_of_this_run(self):
        with marked_temp_roots() as r:
            self.assertIn(os.path.basename(r.tmp), TEMP_NAMES)
            for name in ("sample-review", "sample-fix", "refused"):
                results = results_dir(r, name)
                self.assertTrue(under(results, r.tmp), results)
                copies = os.path.join(replaycase.roots().copies, os.path.basename(results))
                for path in (results, copies, copies + "-plugin"):
                    self.assertTrue(under(path, r.tmp), path)
                    self.assertIn(RUN_MARK, os.path.basename(path))

    def test_temp_roots_move_every_root_and_home_under_the_temporary_directory(self):
        with marked_temp_roots() as r:
            roots = replaycase.roots()
            for field in ("private", "copies", "audit", "projects"):
                self.assertTrue(under(getattr(roots, field), r.tmp), (field, getattr(roots, field)))
            self.assertTrue(under(os.path.expanduser("~"), r.tmp), os.path.expanduser("~"))
            for real in REAL_ROOTS:
                self.assertFalse(under(real, r.tmp), real)

    def test_what_other_processes_do_under_a_real_root_is_not_reported(self):
        # Real use adds and removes entries under the real roots while the suite runs, some of them
        # with the sample's own names: none carries this run's markers, so none is reported.
        state, projects = self.stand_in()
        made = [(os.path.join(state, "cases", "r-A1", "case.json"), False),
                (os.path.join(state, "cases", "f-A1"), True),
                (os.path.join(state, "validation-ledger.json"), False),
                (os.path.join(state, "sample-review", "r-A1", "baseline"), True),
                (os.path.join(state, "admit-r-A1"), True),
                (os.path.join(projects, replaycase.claude_dir_name("/x/fablepowers-replay-copies/run/r-A1-s1-a1")),
                 True)]
        for path, directory in made:
            make(path, directory)
            self.assertEqual(marked_entries([state, projects], run_markers()), [], path)
        for path, _ in made:
            if os.path.isfile(path):
                os.remove(path)
            else:
                shutil.rmtree(path)
            self.assertEqual(marked_entries([state, projects], run_markers()), [], path)
        self.assertEqual(marked_entries([state, projects], run_markers()), [])

    def test_an_entry_carrying_a_marker_of_this_run_is_named(self):
        state, projects = self.stand_in()
        temp_name = "replay-test-ab_c9"  # mkdtemp's names may hold _, which a projects root's name turns to -
        marked = [os.path.join(state, "sample-review-" + RUN_MARK),
                  os.path.join(state, "cases", "r-A1", "x-%s-plugin" % RUN_MARK),
                  os.path.join(projects, replaycase.claude_dir_name("/tmp/%s/home/copies/r-A1" % temp_name))]
        for path in marked:
            make(path, directory=path.endswith(RUN_MARK))
        make(os.path.join(state, "cases", "r-A1", "case.json"))
        found = marked_entries([state, projects], {RUN_MARK, temp_name})
        self.assertEqual(found, sorted(marked))
        self.assertEqual(marked_entries([state, projects], {"replay-test-other"}), [])

    def test_the_walk_stops_at_its_depth_and_an_absent_root_holds_nothing(self):
        state, projects = self.stand_in()
        shallow = os.path.join(state, "a", "b", "m-" + RUN_MARK)
        deep = os.path.join(state, "a", "b", "c", "m-" + RUN_MARK)
        make(shallow)
        make(deep)
        self.assertEqual(marked_entries([state], {RUN_MARK}), [shallow])
        self.assertEqual(marked_entries([state], {RUN_MARK}, depth=4), sorted([shallow, deep]))
        self.assertEqual(marked_entries([os.path.join(projects, "absent")], {RUN_MARK}), [])


if __name__ == "__main__":
    unittest.main()
