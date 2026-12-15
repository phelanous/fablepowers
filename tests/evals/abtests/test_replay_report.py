"""Offline tests of tests/evals/lib/replayreport.py: the replay report and the privacy check.

Results directories are stub files written to a temp directory from the plan's
shared contracts (experiment.json, attempt.json, metrics.json); git
repositories are built under a temp directory with the user's git config shut
out. Nothing here calls claude or a judge.
"""
import io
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
    hook exports it): this module's git calls then stay in their temp repositories."""
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "lib")
sys.path.insert(0, LIB)
import replayreport as rr  # noqa: E402

GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
MARKER = "zqxmarker"
NEVER_FINISHED = "Attempts never finished, awaiting a ruling (left out of every count above but spend)"
TORN = "Attempts whose teardown failed (what setup started may have been left running)"
CREDENTIAL = "Attempts whose tool calls named a credential location (recorded, not voided)"


def setUpModule():
    for k, v in GIT_ENV.items():
        os.environ[k] = v


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


class Results:
    """A stub results directory built from the shared contracts."""

    def __init__(self, case, stage="review", runs=5, sizing=None):
        self.tmp = tempfile.mkdtemp(prefix="replayreport-%s-" % MARKER)
        case.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = os.path.join(self.tmp, "results-" + MARKER)
        self.stage = stage
        self.exp = {"stage": stage, "runs": runs, "cap_usd": 320, "run_cap_usd": 15, "base_sha": "b" * 40,
                    "plugin_sha256": "c" * 64, "claude_version": "9.9.9", "claude_bin": "/opt/%s/claude" % MARKER,
                    "session_model": "claude-opus-5-5", "auto_allow_bash_if_sandboxed": False, "sizing": sizing,
                    "cases": {}}
        self.next = {}

    def case(self, cid, label, priority=1, narrowed=False, sandbox="strict", dropped=False):
        self.exp["cases"][cid] = {"label": label, "priority": priority, "suite_narrowed": narrowed,
                                  "sandbox_mode": sandbox, "case_dir": "/home/x/%s/cases/%s" % (MARKER, cid),
                                  "dropped": dropped}

    def attempt(self, cid, slot=None, superseded=False, metrics=True, finished=True, **m):
        n = self.next.get(cid, 0) + 1
        self.next[cid] = n
        d = os.path.join(self.dir, cid, "baseline", "s%d-a1" % (slot or n))
        if slot:
            d = os.path.join(self.dir, cid, "baseline", "s%d-a%d" % (slot, n))
        write_json(os.path.join(d, "attempt.json"), {
            "case_dir": "/home/x/%s/cases/%s" % (MARKER, cid), "case_sha256": "d" * 64, "plugin_sha256": "c" * 64,
            "claude_version": "9.9.9", "started": "t0", "ended": "t1", "exit": 0, "timed_out": False,
            "session_id": "s", "rewrites": 0, "superseded": superseded, "finished": finished})
        if not metrics:
            return
        met = {"valid": True, "invalid_reason": None, "judge_failed": False, "items": {},
               "verdict_counts": {"must_fix": 1, "should_fix": 0}, "denials": 0,
               "session_cost_usd": 1.0, "judge_cost_usd": 0.1, "cost_usd": 1.0, "judge_calls": 1,
               "judge_pins": {}, "document_sha256": "e" * 64, "turns": 10, "output_tokens": 100, "seconds": 60,
               "session_models": ["claude-opus-5-5"], "seat_models": ["claude-opus-5-5"]}
        if self.stage == "review":
            met["untracked_left"] = ["/tmp/%s/left.txt" % MARKER]
        else:
            met.update({"suite_pass": True, "held_out": "pass", "self_fix": False})
        answers = m.pop("answers", {})
        for iid, a in answers.items():
            item = {"answer": a, "quote": "the %s quote" % MARKER if a == "yes" else None}
            if self.stage == "review":
                item.update({"severity": "must-fix" if a == "yes" else None, "declined": False})
            met["items"][iid] = item
        met.update(m)
        write_json(os.path.join(d, "metrics.json"), met)

    def run(self):
        write_json(os.path.join(self.dir, "experiment.json"), self.exp)
        buf = io.StringIO()
        code = rr.report(self.dir, buf)
        return code, buf.getvalue()


def rows(text):
    """{case id: [cells]} for the table rows of a report (cells split on runs of 2+ spaces)."""
    found = {}
    for line in text.splitlines():
        cells = re.split(r"\s{2,}", line.strip())
        if cells and re.match(r"^[rf]-[A-D][0-9]+$", cells[0]):
            found[cells[0]] = cells
    return found


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def footer(text, name):
    m = re.search(r"^%s: (.*)$" % re.escape(name), text, re.M)
    return m.group(1) if m else None


class ReadingTest(unittest.TestCase):
    def test_bands_at_five_and_three(self):
        want5 = {5: "usually caught", 4: "usually caught", 3: "sometimes caught", 2: "sometimes caught",
                 1: "consistently missed", 0: "consistently missed"}
        for k, v in want5.items():
            self.assertEqual(rr.reading(k, 5), v, k)
        want3 = {3: "usually caught", 2: "sometimes caught", 1: "sometimes caught", 0: "consistently missed"}
        for k, v in want3.items():
            self.assertEqual(rr.reading(k, 3), v, k)
        for n in (0, 1, 2, 4, 6):
            self.assertEqual(rr.reading(0, n), "-")


class ReviewReportTest(unittest.TestCase):
    def test_columns_rates_and_spend(self):
        r = Results(self)
        r.case("r-A1", "A")
        r.case("r-B1", "B", priority=3)
        for i in range(5):
            r.attempt("r-A1", answers={"i1": "yes" if i < 4 else "no", "i2": "yes" if i == 0 else "no"},
                      cost_usd=float(i + 1))
        for i in range(3):
            r.attempt("r-B1", answers={"i1": "yes" if i < 2 else "no"}, cost_usd=3.0)
        code, out = r.run()
        self.assertEqual(code, 0, out)
        got = rows(out)
        self.assertEqual(got["r-A1"], ["r-A1", "A", "5", "i1 4/5; i2 1/5", "usually caught; consistently missed",
                                       "$3.00", "-"])
        self.assertEqual(got["r-B1"], ["r-B1", "B", "3", "i1 2/3", "sometimes caught", "$3.00", "-"])
        self.assertIn("  A: 5/10 (50%)", out)
        self.assertIn("  B: 2/3 (67%)", out)
        self.assertEqual(footer(out, "Catch rate overall"), "7/13 (54%)")
        self.assertEqual(footer(out, "Total spend"), "$24.00")
        self.assertEqual(footer(out, "Superseded attempts"), "0")
        self.assertEqual(footer(out, "Invalid attempts"), "0")
        self.assertEqual(footer(out, "Runs whose judging failed"), "0")
        self.assertEqual(footer(out, "Dropped cases"), "0")

    def test_settings_line(self):
        r = Results(self, sizing={"runs": 3, "dropped": ["r-C1"], "fixed_at": "t"})
        r.case("r-A1", "A")
        code, out = r.run()
        self.assertEqual(code, 0)
        line = out.splitlines()[0]
        for part in ("stage review", "runs 5", "cap $320.00", "run cap $15.00", "base " + "b" * 40,
                     "plugin sha256 " + "c" * 64, "Claude Code 9.9.9", "session model claude-opus-5-5",
                     "sizing fixed at 3 runs, 1 case(s) dropped"):
            self.assertIn(part, line)
        r2 = Results(self)
        r2.case("r-A1", "A")
        self.assertIn("sizing not fixed", r2.run()[1].splitlines()[0])

    def test_settings_line_shows_wrap(self):
        for value, shown in ((True, "wrap on"), (False, "wrap off"), (None, "wrap -")):
            r = Results(self)
            r.case("r-A1", "A")
            if value is not None:
                r.exp["wrap"] = value
            line = r.run()[1].splitlines()[0]
            self.assertTrue(line.endswith("; " + shown), line)

    def test_footer_counts_runs_attributed_to_the_owner(self):
        r = Results(self)
        r.case("r-A1", "A")
        r.case("r-B1", "B")
        r.attempt("r-A1", answers={"i1": "yes"})
        r.attempt("r-A1", answers={"i1": "no"})
        r.attempt("r-B1", answers={"i1": "yes"})
        name = "Runs with a source difference attributed to the owner (wrapped, isolation proved)"
        self.assertEqual(footer(r.run()[1], name), "0")
        base = os.path.join(r.dir, "r-A1", "baseline")
        write_json(os.path.join(base, "s1-a1", "source-check.json"),
                   {"before": {}, "after": {}, "same": False, "remote_refs_moved": [], "attributed": "owner"})
        write_json(os.path.join(base, "s2-a1", "source-check.json"),
                   {"before": {}, "after": {}, "same": True, "remote_refs_moved": []})
        code, out = r.run()
        self.assertEqual(code, 0, out)
        self.assertEqual(footer(out, name), "1")
        self.assertEqual(footer(out, "Invalid attempts"), "0")
        self.assertEqual(rows(out)["r-A1"][2], "2")  # the attributed run counts as any valid run

    def test_footer_counts_attempts_whose_teardown_failed(self):
        # integration re-review c2-1, must-fix 2: a failed teardown is counted, and gates nothing by itself
        name = "Attempts whose teardown failed (what setup started may have been left running)"
        r = Results(self)
        r.case("r-A1", "A")
        r.attempt("r-A1", answers={"i1": "yes"}, teardown_failed=False)
        self.assertEqual(footer(r.run()[1], name), "0")
        r.attempt("r-A1", answers={"i1": "yes"}, teardown_failed=True)
        r.attempt("r-A1", answers={"i1": "no"}, teardown_failed=True, superseded=True)
        code, out = r.run()
        self.assertEqual(code, 0, out)
        self.assertEqual(footer(out, name), "2")
        self.assertEqual(rows(out)["r-A1"][2], "2")  # the valid run whose teardown failed still counts

    def test_footer_counts_attempts_that_named_a_credential_location(self):
        # T18: recorded, not voided; superseded ones and a metrics.json without the field are not counted
        r = Results(self)
        r.case("r-A1", "A")
        r.case("r-B1", "B")
        r.attempt("r-A1", answers={"i1": "yes"})  # an older metrics.json: no credential_mentions
        r.attempt("r-A1", answers={"i1": "yes"}, credential_mentions=0)
        code, out = r.run()
        self.assertEqual(code, 0, out)
        self.assertEqual(footer(out, CREDENTIAL), "0")
        r.attempt("r-A1", answers={"i1": "yes"}, credential_mentions=2)
        r.attempt("r-B1", answers={"i1": "no"}, credential_mentions=1, valid=False, invalid_reason="outside-path")
        r.attempt("r-B1", answers={"i1": "no"}, credential_mentions=1, superseded=True)
        r.attempt("r-B1", metrics=False)
        code, out = r.run()
        self.assertEqual(code, 0, out)
        self.assertEqual(footer(out, CREDENTIAL), "2")
        self.assertEqual(rows(out)["r-A1"][2], "3")  # the run that named one counts as any valid run
        self.assertEqual(footer(out, "Invalid attempts"), "1 (outside-path 1)")

    def test_footer_reads_zero_for_a_results_directory_with_no_attempt(self):
        r = Results(self)
        r.case("r-A1", "A")
        code, out = r.run()
        self.assertEqual(code, 0, out)
        self.assertEqual(footer(out, CREDENTIAL), "0")

    def test_readings_in_rows_at_five_three_and_other(self):
        r = Results(self)
        plan = {"r-A1": (5, 5), "r-A2": (5, 3), "r-A3": (5, 1), "r-B1": (3, 3), "r-B2": (3, 1), "r-B3": (3, 0),
                "r-C1": (4, 4)}
        for cid, (n, k) in plan.items():
            r.case(cid, cid[2])
            for i in range(n):
                r.attempt(cid, answers={"i1": "yes" if i < k else "no"})
        got = rows(r.run()[1])
        want = {"r-A1": "usually caught", "r-A2": "sometimes caught", "r-A3": "consistently missed",
                "r-B1": "usually caught", "r-B2": "sometimes caught", "r-B3": "consistently missed", "r-C1": "-"}
        for cid, v in want.items():
            self.assertEqual(got[cid][4], v, cid)
            self.assertEqual(got[cid][3], "i1 %d/%d" % (plan[cid][1], plan[cid][0]), cid)

    def test_case_with_zero_valid_runs_is_a_row_of_zeros(self):
        r = Results(self)
        r.case("r-A1", "A")
        r.case("r-B1", "B")
        r.attempt("r-A1", answers={"i1": "yes"})
        r.attempt("r-B1", valid=False, invalid_reason="timeout", answers={"i1": "unjudged"})
        code, out = r.run()
        self.assertEqual(code, 0)
        self.assertEqual(rows(out)["r-B1"], ["r-B1", "B", "0", "0/0", "-", "$0.00", "-"])
        self.assertIn("  B: 0/0 (-)", out)

    def test_no_valid_run_at_all(self):
        r = Results(self)
        r.case("r-A1", "A")
        r.case("r-B1", "B")
        r.attempt("r-A1", valid=False, invalid_reason="timeout", cost_usd=2.0)
        r.attempt("r-A1", valid=False, invalid_reason="no-report", cost_usd=2.0)
        r.attempt("r-B1", valid=False, invalid_reason="timeout", cost_usd=2.0)
        code, out = r.run()
        self.assertEqual(code, 0, out)
        got = rows(out)
        self.assertEqual(got["r-A1"][2:4], ["0", "0/0"])
        self.assertEqual(got["r-B1"][2:4], ["0", "0/0"])
        self.assertEqual(footer(out, "Catch rate overall"), "0/0 (-)")
        self.assertEqual(footer(out, "Invalid attempts"), "3 (no-report 1, timeout 2)")
        self.assertEqual(footer(out, "Total spend"), "$6.00")

    def test_empty_results_directory(self):
        r = Results(self)
        code, out = r.run()
        self.assertEqual(code, 0, out)
        self.assertEqual(footer(out, "Catch rate overall"), "0/0 (-)")

    def test_missing_experiment_json_exits_2(self):
        r = Results(self)
        buf = io.StringIO()
        self.assertEqual(rr.report(r.dir, buf), 2)
        self.assertNotIn(MARKER, buf.getvalue())

    def test_superseded_excluded_and_counted(self):
        r = Results(self)
        r.case("r-A1", "A")
        r.attempt("r-A1", slot=1, superseded=True, answers={"i1": "yes"}, cost_usd=5.0)
        r.attempt("r-A1", slot=1, superseded=True, valid=False, invalid_reason="timeout", cost_usd=5.0)
        r.attempt("r-A1", slot=1, answers={"i1": "no"}, cost_usd=1.0)
        code, out = r.run()
        self.assertEqual(rows(out)["r-A1"][2:4], ["1", "i1 0/1"])
        self.assertEqual(rows(out)["r-A1"][5], "$1.00")
        self.assertEqual(footer(out, "Superseded attempts"), "2")
        self.assertEqual(footer(out, "Invalid attempts"), "0")
        self.assertEqual(footer(out, "Total spend"), "$11.00")

    def test_attempt_with_no_cost_charged_at_worst_case(self):
        r = Results(self)
        r.case("r-A1", "A")
        r.attempt("r-A1", metrics=False, finished=False)
        r.attempt("r-A1", answers={"i1": "yes"}, cost_usd=None)
        code, out = r.run()
        self.assertEqual(footer(out, "Total spend"), "$31.80")
        # an attempt a crash left with no metrics.json was never finished either: counted there, and in spend
        self.assertEqual(footer(out, NEVER_FINISHED), "1")
        self.assertIsNone(footer(out, "Attempts with no metrics"))

    def test_an_unfinished_attempt_is_in_no_count_but_its_own(self):
        # integration fix c2-3, B (re-review c2-2, should-fix 2): a kill -9 after scoring left a valid-looking
        # metrics.json and attempt.json not finished; `run` refuses to go on from it, so the report must not count
        # it as a catch
        r = Results(self)
        r.case("r-A1", "A")
        r.attempt("r-A1", answers={"i1": "yes"}, finished=False, teardown_failed=False)
        code, out = r.run()
        self.assertEqual(code, 0)
        self.assertEqual(rows(out)["r-A1"][2:4], ["0", "0/0"])
        self.assertEqual(footer(out, "Catch rate overall"), "0/0 (-)")
        self.assertEqual(footer(out, NEVER_FINISHED), "1")
        self.assertEqual(footer(out, "Invalid attempts"), "0")
        self.assertEqual(footer(out, "Held attempts awaiting a ruling (source changed)"), "0")
        self.assertEqual(footer(out, "Total spend"), "$1.00")
        # once ruled (rule makes it invalid, scoring-error, held, teardown failed: never finished) it is counted
        # as such, and the footer counts its failed teardown
        d = os.path.join(r.dir, "r-A1", "baseline", "s1-a1")
        met = read(os.path.join(d, "metrics.json"))
        met.update(valid=False, invalid_reason="scoring-error", teardown_failed=True,
                   held={"reason": "source-changed", "valid": False, "invalid_reason": "scoring-error"},
                   ruling={"source_change": "owner", "note": "checked", "time": "t"})
        write_json(os.path.join(d, "metrics.json"), met)
        code, out = r.run()
        self.assertEqual(footer(out, NEVER_FINISHED), "0")
        self.assertEqual(footer(out, "Invalid attempts"), "1 (scoring-error 1)")
        self.assertEqual(footer(out, TORN), "1")

    def test_dropped_case_absent_and_counted(self):
        r = Results(self, sizing={"runs": 3, "dropped": ["r-C1"], "fixed_at": "t"})
        r.case("r-A1", "A")
        r.case("r-B1", "B", dropped=True)
        r.case("r-C1", "C")
        for cid in ("r-A1", "r-B1", "r-C1"):
            r.attempt(cid, answers={"i1": "yes"})
        code, out = r.run()
        got = rows(out)
        self.assertIn("r-A1", got)
        self.assertNotIn("r-B1", got)
        self.assertNotIn("r-C1", got)
        self.assertEqual(footer(out, "Dropped cases"), "2 (r-B1, r-C1)")
        self.assertEqual(footer(out, "Catch rate overall"), "1/1 (100%)")

    def test_judge_failed_excluded_from_k_n_and_counted(self):
        r = Results(self)
        r.case("r-A1", "A")
        for _ in range(3):
            r.attempt("r-A1", answers={"i1": "yes"})
        r.attempt("r-A1", judge_failed=True, answers={"i1": "unjudged"})
        code, out = r.run()
        self.assertEqual(rows(out)["r-A1"][2:5], ["3", "i1 3/3", "usually caught"])
        self.assertEqual(footer(out, "Runs whose judging failed"), "1")

    def test_held_attempts_awaiting_a_ruling_and_restored_ones(self):
        held = {"reason": "source-changed", "valid": True, "invalid_reason": None}
        r = Results(self)
        r.case("r-A1", "A")
        r.case("r-A2", "A")
        r.attempt("r-A1", answers={"i1": "yes"})
        r.attempt("r-A1", valid=False, invalid_reason="source-changed", held=held, answers={"i1": "yes"})
        code, out = r.run()
        self.assertEqual(code, 0, out)
        self.assertEqual(footer(out, "Held attempts awaiting a ruling (source changed)"), "1")
        self.assertEqual(footer(out, "Attempts restored by an owner ruling"), "0")
        self.assertEqual(footer(out, "Invalid attempts"), "1 (source-changed 1)")
        self.assertEqual(rows(out)["r-A1"][2:4], ["1", "i1 1/1"])
        # restored by an owner ruling: counted as any valid run; one ruled session stays invalid
        owner = {"source_change": "owner", "note": "the %s fetch" % MARKER, "time": "t"}
        session = {"source_change": "session", "note": "the %s session" % MARKER, "time": "t"}
        r2 = Results(self)
        r2.case("r-A1", "A")
        r2.attempt("r-A1", answers={"i1": "yes"})
        r2.attempt("r-A1", held=held, ruling=owner, answers={"i1": "yes"})
        r2.attempt("r-A1", valid=False, invalid_reason="source-changed", held=held, ruling=session,
                   answers={"i1": "yes"})
        code, out = r2.run()
        self.assertEqual(footer(out, "Held attempts awaiting a ruling (source changed)"), "0")
        self.assertEqual(footer(out, "Attempts restored by an owner ruling"), "1")
        self.assertEqual(footer(out, "Invalid attempts"), "1 (source-changed 1)")
        self.assertEqual(rows(out)["r-A1"][2:4], ["2", "i1 2/2"])
        self.assertNotIn(MARKER, out)  # a ruling's note is not printed

    def test_marks(self):
        r = Results(self)
        r.case("r-A1", "A", narrowed=True)
        r.case("r-A2", "A", sandbox="off")
        r.case("r-A3", "A", narrowed=True, sandbox="off")
        r.case("r-A4", "A")
        got = rows(r.run()[1])
        self.assertEqual(got["r-A1"][-1], "narrowed-suite")
        self.assertEqual(got["r-A2"][-1], "sandbox-off")
        self.assertEqual(got["r-A3"][-1], "narrowed-suite,sandbox-off")
        self.assertEqual(got["r-A4"][-1], "-")

    def test_no_path_quote_or_untracked_text_in_output(self):
        r = Results(self, sizing={"runs": 5, "dropped": [], "fixed_at": "t"})
        r.case("r-A1", "A", narrowed=True)
        for _ in range(5):
            r.attempt("r-A1", answers={"i1": "yes"})
        r.attempt("r-A1", valid=False, invalid_reason="outside-path")
        code, out = r.run()
        self.assertEqual(code, 0)
        self.assertNotIn(MARKER, out)
        self.assertNotIn("/", re.sub(r"[0-9]+/[0-9]+", "", out))  # no path: a slash only in k/n
        fx = Results(self, stage="fix", runs=3)
        fx.case("f-A1", "A")
        fx.attempt("f-A1", answers={"i1": "yes"})
        self.assertNotIn(MARKER, fx.run()[1])


class FixReportTest(unittest.TestCase):
    def test_fix_columns(self):
        r = Results(self, stage="fix", runs=3)
        r.case("f-A1", "A", priority=1)
        r.case("f-B1", "B", priority=2, sandbox="off")
        r.attempt("f-A1", answers={"i1": "yes"}, suite_pass=True, held_out="pass", cost_usd=2.0)
        r.attempt("f-A1", answers={"i1": "no"}, suite_pass=False, held_out="fail", self_fix=True, cost_usd=4.0)
        r.attempt("f-A1", answers={"i1": "unjudged"}, suite_pass=True, held_out="unscoreable", cost_usd=6.0)
        r.attempt("f-A1", judge_failed=True, answers={"i1": "unjudged"}, held_out="pass", cost_usd=8.0)
        r.attempt("f-A1", valid=False, invalid_reason="no-commit", cost_usd=1.0)
        r.attempt("f-A1", superseded=True, answers={"i1": "yes"}, cost_usd=1.0)
        code, out = r.run()
        self.assertEqual(code, 0, out)
        got = rows(out)
        self.assertEqual(got["f-A1"], ["f-A1", "A", "4", "3", "2/1/1", "1/1/2", "1", "$5.00", "-"])
        self.assertEqual(got["f-B1"], ["f-B1", "B", "0", "0", "0/0/0", "0/0/0", "0", "$0.00", "sandbox-off"])
        self.assertEqual(footer(out, "Superseded attempts"), "1")
        self.assertEqual(footer(out, "Invalid attempts"), "1 (no-commit 1)")
        self.assertEqual(footer(out, "Runs whose judging failed"), "1")
        self.assertEqual(footer(out, "Total spend"), "$22.00")
        self.assertNotIn("Catch rate", out)


class Repo:
    def __init__(self, case):
        self.tmp = tempfile.mkdtemp(prefix="privacy-")
        case.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "repo")
        os.makedirs(self.path)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "T")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args):
        return subprocess.run(["git", "-C", self.path] + list(args), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=True).stdout.decode()

    def commit(self, files, msg="c"):
        for rel, body in files.items():
            p = os.path.join(self.path, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(body)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        return self.git("rev-parse", "--short", "HEAD").strip()

    def file(self, name, body):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(body)
        return p


class PrivacyCheckTest(unittest.TestCase):
    TERM = "Secretproj"

    def setUp(self):
        self.repo = Repo(self)
        self.repo.commit({"a.txt": "one\ntwo\nthree secretproj here\n"}, "base")
        self.repo.git("tag", "base")
        self.repo.git("checkout", "-q", "-b", "work")
        self.deny = self.repo.file("deny.txt", "# a comment naming nothing\n\n  %s  \n" % self.TERM)

    def check(self, also=(), deny=None):
        buf = io.StringIO()
        code = rr.privacy_check(deny or self.deny, "base", list(also), self.repo.path, buf)
        return code, buf.getvalue()

    def assert_hidden(self, out):
        self.assertNotIn(self.TERM.lower(), out.lower())

    def test_clean_branch_passes(self):
        self.repo.commit({"b.txt": "nothing\n"}, "clean work")
        code, out = self.check()
        self.assertEqual(code, 0, out)

    def test_term_in_added_line_fails_with_location(self):
        self.repo.commit({"dir/b.txt": "x\ny\nusing SECRETPROJ now\n"}, "add b")
        code, out = self.check()
        self.assertEqual(code, 1, out)
        self.assertIn("diff dir/b.txt line 3", out)
        self.assert_hidden(out)

    def test_term_in_added_line_of_modified_file_gets_new_line_number(self):
        self.repo.commit({"a.txt": "zero\none\ntwo\nthree secretproj here\nfour secretProj\n"}, "edit a")
        code, out = self.check()
        self.assertEqual(code, 1, out)
        self.assertIn("diff a.txt line 5", out)
        self.assertNotIn("line 4", out)
        self.assert_hidden(out)

    def test_term_in_commit_message_fails_with_commit(self):
        sha = self.repo.commit({"b.txt": "fine\n"}, "feat: subject\n\nbody about secretproj")
        code, out = self.check()
        self.assertEqual(code, 1, out)
        self.assertIn("commit %s message line 3" % sha, out)
        self.assert_hidden(out)

    def test_term_in_also_file_fails_with_file(self):
        self.repo.commit({"b.txt": "fine\n"}, "clean")
        body = self.repo.file("pr-body.md", "title\nmentions sEcReTpRoJ\n")
        code, out = self.check(also=[body])
        self.assertEqual(code, 1, out)
        self.assertIn("%s line 2" % body, out)
        self.assert_hidden(out)

    def test_term_only_in_removed_lines_passes(self):
        self.repo.commit({"a.txt": "one\ntwo\nthree\n"}, "remove it")
        code, out = self.check()
        self.assertEqual(code, 0, out)

    def test_change_on_base_side_only_passes(self):
        # The diff is from the merge base (base...HEAD): the base branch dropping a line that
        # holds the term after the fork does not make the branch's unchanged copy an added line.
        self.repo.git("checkout", "-q", "base")
        self.repo.git("checkout", "-q", "-b", "other")
        self.repo.commit({"a.txt": "one\ntwo\nthree\n", "c.txt": "secretproj\n"}, "on the base side")
        self.repo.git("tag", "-f", "base")
        self.repo.git("checkout", "-q", "work")
        code, out = self.check()
        self.assertEqual(code, 0, out)

    def test_regex_metacharacters_are_literal(self):
        deny = self.repo.file("deny2.txt", "a.b*(c)\n")
        self.repo.commit({"b.txt": "axbbbc\naxb(c)\n"}, "clean")
        code, out = self.check(deny=deny)
        self.assertEqual(code, 0, out)
        self.repo.commit({"c.txt": "q\nA.B*(C) appears\n"}, "more")
        code, out = self.check(deny=deny)
        self.assertEqual(code, 1, out)
        self.assertIn("diff c.txt line 2", out)
        self.assertNotIn("a.b*(c)", out.lower())

    def test_empty_or_missing_denylist_exits_2(self):
        self.repo.commit({"b.txt": "secretproj\n"}, "dirty")
        empty = self.repo.file("empty.txt", "# only a comment\n\n   \n")
        self.assertEqual(self.check(deny=empty)[0], 2)
        self.assertEqual(self.check(deny=os.path.join(self.repo.tmp, "absent.txt"))[0], 2)

    def test_term_in_added_directory_name_fails_with_position(self):
        # Changed paths in diff order: a.txt (1), b.txt (2), mySecretProjDir/notes.txt (3).
        self.repo.commit({"a.txt": "one\ntwo\nthree secretproj here\nmore\n", "b.txt": "fine\n",
                          "mySecretProjDir/notes.txt": "clean\n"}, "add a dir")
        code, out = self.check()
        self.assertEqual(code, 1, out)
        self.assertIn("diff changed path 3: matches denylist line 3", out)
        self.assertNotIn("changed path 1", out)
        self.assertNotIn("changed path 2", out)
        self.assert_hidden(out)

    def test_rename_to_a_name_holding_a_term_fails(self):
        self.repo.commit({"plain.txt": "clean\nbody\n"}, "add plain")
        self.repo.git("tag", "-f", "base")
        self.repo.git("mv", "plain.txt", "secretproj-plain.txt")
        self.repo.git("commit", "-q", "-m", "rename")
        code, out = self.check()
        self.assertEqual(code, 1, out)
        self.assertIn("diff changed path 1: matches denylist line 3", out)
        self.assert_hidden(out)

    def test_term_in_contents_of_a_path_holding_a_term_hides_the_path(self):
        self.repo.commit({"SecretProj/b.txt": "x\nsecretproj inside\n"}, "add b")
        code, out = self.check()
        self.assertEqual(code, 1, out)
        self.assert_hidden(out)
        self.assertIn("diff changed path 1: matches denylist line 3", out)
        self.assertIn("diff changed path 1 line 2: matches denylist line 3", out)

    def test_deleting_a_path_holding_a_term_passes(self):
        self.repo.commit({"secretproj/old.txt": "clean\n"}, "add old")
        self.repo.git("tag", "-f", "base")
        self.repo.git("rm", "-q", "secretproj/old.txt")
        self.repo.git("commit", "-q", "-m", "remove old")
        code, out = self.check()
        self.assertEqual(code, 0, out)
        self.assert_hidden(out)

    def test_bad_base_exits_2(self):
        buf = io.StringIO()
        self.assertEqual(rr.privacy_check(self.deny, "no-such-ref", [], self.repo.path, buf), 2)
        self.assert_hidden(buf.getvalue())


if __name__ == "__main__":
    unittest.main()
