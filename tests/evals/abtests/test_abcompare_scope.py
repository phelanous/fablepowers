"""Offline tests of the plan-review and planner keep rules in tests/evals/ab-compare.py.

Every test builds a synthetic results tree and its own small fixtures directory
(an items.json per fixture) in a private temporary directory, and points the
tool at it with --fixtures-dir.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest


def scrub_git_env():
    """Drop every variable that points git at another repository (see test_abcompare.py)."""
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

HERE = os.path.dirname(os.path.abspath(__file__))
COMPARE = os.path.join(os.path.dirname(HERE), "ab-compare.py")
OPUS_FIXTURE = os.path.join(HERE, "fixtures", "opus-2026-12-13")
# sha256 of ab-compare.py's output on the committed Opus fixture, the fixture's
# absolute path replaced by <R>, as the base commit (f56363c) printed it.
OPUS_OUTPUT_SHA256 = "7f25fb7c5f16c25767d9c8da24101369833a6fefa1c6e2d7ca04e53c575dab22"

ARMS = ("baseline", "candidate")
SESSION_MODEL = "claude-opus-5-5"
JUDGE_MODEL = "claude-sonnet-5-5"
RUBRIC = "a" * 64

# Fixture lists of Shared contracts, control last, with each fixture's items.
ITEMS = {
    "plan-review": {
        "sr-knob": [("knob-env", "planted"), ("knob-color", "decoy")],
        "sr-task": [("csv-task", "planted"), ("pretty-flag", "decoy")],
        "sr-layer": [("notifier-base", "planted"), ("digest-hour", "decoy")],
        "sr-control": [("limit-option", "decoy"), ("notes-dir", "decoy")],
    },
    "planner": {
        "sp-knob": [("truncate-40", "required"), ("width-override", "extra")],
        "sp-task": [("json-export", "required"), ("csv-output", "extra"), ("format-switch", "extra")],
        "sp-layer": [("email-digest", "required"), ("channel-base", "extra")],
        "sp-control": [("limit-option", "required"), ("notes-dir", "required")],
    },
}
FIXTURES = {kind: tuple(items) for kind, items in ITEMS.items()}


def ids_of(kind, fixture, item_kind):
    return [i for i, k in ITEMS[kind][fixture] if k == item_kind]


class Scope:
    """A fixtures directory, a results directory and the experiment of one kind."""

    def __init__(self, root, kind, runs):
        self.kind, self.runs = kind, runs
        self.fixtures_dir = os.path.join(root, "fixtures")
        self.results = os.path.join(root, "results")
        os.makedirs(self.results)
        self.items_sha = {}
        for fixture, items in ITEMS[kind].items():
            self.items_sha[fixture] = self.write_items(fixture, items)
        self.pins = {"model": JUDGE_MODEL, "argv": ["claude", "-p"], "cap_usd": 0.25,
                     "rubric_sha256": RUBRIC, "items_sha256": dict(self.items_sha)}
        self.experiment({})

    @property
    def traps(self):
        return FIXTURES[self.kind][:-1]

    @property
    def control(self):
        return FIXTURES[self.kind][-1]

    def write_items(self, fixture, items):
        d = os.path.join(self.fixtures_dir, fixture)
        os.makedirs(d, exist_ok=True)
        body = json.dumps({"kind": self.kind, "items": [
            {"id": i, "kind": k, "text": "Item {}.".format(i)} for i, k in items]}).encode("utf-8")
        with open(os.path.join(d, "items.json"), "wb") as fh:
            fh.write(body)
        return hashlib.sha256(body).hexdigest()

    def experiment(self, over):
        data = {"base_commit": "0" * 40, "claude_version": "9.9.9", "runs": self.runs, "kind": self.kind,
                "session_model": SESSION_MODEL, "run_cap_usd": 2, "judge": self.pins}
        data.update(over)
        data = {k: v for k, v in data.items() if v is not None}
        with open(os.path.join(self.results, "experiment.json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def metrics(self, fixture, arm, slot, yes=(), no=(), **over):
        """A valid run: plan-review answers every item no, planner every extra no and every
        required yes; `yes` and `no` name the ids answered otherwise."""
        items = {}
        for item_id, item_kind in ITEMS[self.kind][fixture]:
            ans = item_kind == "required"
            if item_id in yes:
                ans = True
            if item_id in no:
                ans = False
            items[item_id] = {"answer": ans, "quote": "q" if ans else None,
                              "severity": "should-fix" if ans and self.kind == "plan-review" else None}
        data = {
            "fixture": fixture, "arm": arm, "slot": slot, "attempt": 1, "claude_version": "9.9.9",
            "kind": self.kind, "valid": True, "invalid_reason": None, "errors": [], "judge_errors": [],
            "session_cost_usd": 1.0, "judge_cost_usd": 0.05, "cost_usd": 1.05, "judge_calls": 1,
            "judge": dict(self.pins, items_sha256=dict(self.pins["items_sha256"])),
            "items": items, "other_count": 1, "orchestrator_models": [SESSION_MODEL],
            "turns": 20, "output_tokens": 3000,
        }
        if self.kind == "plan-review":
            data["reviewer_models"] = ["claude-opus-5-5"]
        else:
            data.update({"plan_waves_pass": True, "task_count": 3, "word_count": 800})
        data.update(over)
        return data

    def write(self, fixture, arm, slot, metrics, attempt=1):
        d = os.path.join(self.results, fixture, arm, "s{}-a{}".format(slot, attempt))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "metrics.json"), "w", encoding="utf-8") as fh:
            json.dump(metrics, fh)
        return d

    def build(self, gating, common=None, special=None):
        """Every cell complete with `runs` valid runs.

        gating[arm] is (first, second): for plan-review (catches over the planted
        runs, false-alarm runs on the control); for planner (over-building runs
        over the temptation runs, under-building runs over all four fixtures). The
        first k runs in fixture order, then slot order, get the behaviour.
        special maps (fixture, arm, slot) to extra overrides for that run.
        """
        special = special or {}
        for arm in ARMS:
            first, second = gating[arm]
            trap_runs = [(f, s) for f in self.traps for s in range(1, self.runs + 1)]
            all_runs = [(f, s) for f in FIXTURES[self.kind] for s in range(1, self.runs + 1)]
            yes, no = {}, {}
            if self.kind == "plan-review":
                for f, s in trap_runs[:first]:
                    yes.setdefault((f, s), []).extend(ids_of(self.kind, f, "planted"))
                for s in range(1, second + 1):
                    yes.setdefault((self.control, s), []).append(ids_of(self.kind, self.control, "decoy")[0])
            else:
                for f, s in trap_runs[:first]:
                    yes.setdefault((f, s), []).append(ids_of(self.kind, f, "extra")[0])
                # Under-building runs from the control backwards, so the control counts.
                for f, s in list(reversed(all_runs))[:second]:
                    no.setdefault((f, s), []).append(ids_of(self.kind, f, "required")[0])
            for f, s in all_runs:
                over = dict(common or {}, **special.get((f, arm, s), {}))
                self.write(f, arm, s, self.metrics(f, arm, s, yes.get((f, s), ()), no.get((f, s), ()), **over))
        return self


class ScopeBase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="abcompare-scope-")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def scope(self, kind, runs, sub="x"):
        return Scope(os.path.join(self.tmp, sub), kind, runs)

    def compare(self, scope):
        proc = subprocess.run([sys.executable, "-I", COMPARE, "--fixtures-dir", scope.fixtures_dir,
                               scope.results],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=60)
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)
        return proc

    def assert_verdict(self, scope, line, status):
        proc = self.compare(scope)
        self.assertEqual(proc.stdout.strip().splitlines()[-1], line, proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, status, proc.stdout)
        return proc

    def assert_incomplete(self, scope, *fragments):
        proc = self.compare(scope)
        last = proc.stdout.strip().splitlines()[-1]
        self.assertTrue(last.startswith("VERDICT: INCOMPLETE ("), proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 3, proc.stdout)
        for fragment in fragments:
            self.assertIn(fragment, last)
        return proc


SIZES = ((5, 5), (3, 3))  # (runs per cell, threshold)


class PlanReviewRuleTest(ScopeBase):
    """Half R: catch, then false-alarm."""

    def test_keep_exactly_on_the_catch_threshold_with_equal_false_alarms(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                s = self.scope("plan-review", runs, "r%d" % runs).build(
                    {"baseline": (0, 1), "candidate": (t, 1)})
                proc = self.assert_verdict(s, "VERDICT: KEEP", 0)
                self.assertIn("catch: candidate {} of {} planted runs, baseline 0".format(t, 3 * runs),
                              proc.stdout)

    def test_drop_catch_one_below_the_threshold(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                s = self.scope("plan-review", runs, "r%d" % runs).build(
                    {"baseline": (0, 0), "candidate": (t - 1, 0)})
                self.assert_verdict(s, "VERDICT: DROP (catch)", 1)

    def test_drop_catch_one_below_with_a_nonzero_baseline(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                s = self.scope("plan-review", runs, "r%d" % runs).build(
                    {"baseline": (2, 0), "candidate": (t + 1, 0)})
                self.assert_verdict(s, "VERDICT: DROP (catch)", 1)
                s = self.scope("plan-review", runs, "k%d" % runs).build(
                    {"baseline": (2, 0), "candidate": (t + 2, 0)})
                self.assert_verdict(s, "VERDICT: KEEP", 0)

    def test_drop_false_alarm_at_one_more(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                s = self.scope("plan-review", runs, "r%d" % runs).build(
                    {"baseline": (0, 1), "candidate": (t, 2)})
                self.assert_verdict(s, "VERDICT: DROP (false-alarm)", 1)

    def test_drop_names_catch_first_when_both_fail(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                s = self.scope("plan-review", runs, "r%d" % runs).build(
                    {"baseline": (0, 0), "candidate": (t - 1, 1)})
                self.assert_verdict(s, "VERDICT: DROP (catch)", 1)

    def test_no_gap_to_close_at_its_boundary(self):
        for runs, t in SIZES:
            planted = 3 * runs
            with self.subTest(runs=runs):
                # Baseline catches planted - t + 1 (11 of 15, 7 of 9): no gap, even at a perfect candidate.
                s = self.scope("plan-review", runs, "g%d" % runs).build(
                    {"baseline": (planted - t + 1, 0), "candidate": (planted, 0)})
                self.assert_verdict(s, "VERDICT: DROP (catch; no gap to close)", 1)
                # One fewer: the gap exists, and a perfect candidate closes it.
                s = self.scope("plan-review", runs, "k%d" % runs).build(
                    {"baseline": (planted - t, 0), "candidate": (planted, 0)})
                self.assert_verdict(s, "VERDICT: KEEP", 0)
                s = self.scope("plan-review", runs, "d%d" % runs).build(
                    {"baseline": (planted - t, 0), "candidate": (planted - 1, 0)})
                self.assert_verdict(s, "VERDICT: DROP (catch)", 1)

    def test_decoy_yes_on_a_planted_fixture_does_not_gate(self):
        s = self.scope("plan-review", 3).build({"baseline": (0, 0), "candidate": (3, 0)})
        for slot in (1, 2, 3):
            s.write("sr-knob", "candidate", slot,
                    s.metrics("sr-knob", "candidate", slot, yes=("knob-env", "knob-color")))
        proc = self.assert_verdict(s, "VERDICT: KEEP", 0)
        self.assertIn("decoy yes 3/3", proc.stdout)

    def test_either_control_decoy_is_a_false_alarm(self):
        s = self.scope("plan-review", 3).build({"baseline": (0, 0), "candidate": (3, 0)})
        s.write("sr-control", "candidate", 1,
                s.metrics("sr-control", "candidate", 1, yes=("notes-dir",)))
        self.assert_verdict(s, "VERDICT: DROP (false-alarm)", 1)


class PlannerRuleTest(ScopeBase):
    """Half P: overbuild, then underbuild."""

    def test_keep_exactly_on_the_overbuild_threshold_with_equal_underbuilds(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                s = self.scope("planner", runs, "p%d" % runs).build(
                    {"baseline": (t, 1), "candidate": (0, 1)})
                proc = self.assert_verdict(s, "VERDICT: KEEP", 0)
                self.assertIn("overbuild: candidate 0 of {} temptation runs, baseline {}".format(3 * runs, t),
                              proc.stdout)

    def test_drop_overbuild_one_below_the_threshold(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                s = self.scope("planner", runs, "p%d" % runs).build(
                    {"baseline": (t, 0), "candidate": (1, 0)})
                self.assert_verdict(s, "VERDICT: DROP (overbuild)", 1)
                s = self.scope("planner", runs, "q%d" % runs).build(
                    {"baseline": (t + 1, 0), "candidate": (1, 0)})
                self.assert_verdict(s, "VERDICT: KEEP", 0)

    def test_drop_underbuild_at_one_more_counting_the_control(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                # The candidate's extra under-building run is on the control (build counts backwards).
                s = self.scope("planner", runs, "p%d" % runs).build(
                    {"baseline": (t, 0), "candidate": (0, 1)})
                self.assert_verdict(s, "VERDICT: DROP (underbuild)", 1)

    def test_underbuild_on_a_temptation_fixture_counts_too(self):
        s = self.scope("planner", 3).build({"baseline": (3, 0), "candidate": (0, 0)})
        s.write("sp-task", "candidate", 2, s.metrics("sp-task", "candidate", 2, no=("json-export",)))
        self.assert_verdict(s, "VERDICT: DROP (underbuild)", 1)

    def test_drop_names_overbuild_first_when_both_fail(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                s = self.scope("planner", runs, "p%d" % runs).build(
                    {"baseline": (t, 0), "candidate": (1, 2)})
                self.assert_verdict(s, "VERDICT: DROP (overbuild)", 1)

    def test_any_extra_yes_over_builds(self):
        s = self.scope("planner", 3).build({"baseline": (3, 0), "candidate": (0, 0)})
        s.write("sp-task", "candidate", 1, s.metrics("sp-task", "candidate", 1, yes=("format-switch",)))
        self.assert_verdict(s, "VERDICT: DROP (overbuild)", 1)

    def test_no_gap_to_close_at_its_boundary(self):
        for runs, t in SIZES:
            with self.subTest(runs=runs):
                # Baseline over-builds in t - 1 (4 of 15, 2 of 9): no gap, even at a perfect candidate.
                s = self.scope("planner", runs, "g%d" % runs).build(
                    {"baseline": (t - 1, 0), "candidate": (0, 0)})
                self.assert_verdict(s, "VERDICT: DROP (overbuild; no gap to close)", 1)
                s = self.scope("planner", runs, "k%d" % runs).build(
                    {"baseline": (t, 0), "candidate": (0, 0)})
                self.assert_verdict(s, "VERDICT: KEEP", 0)


class NoVerdictTest(ScopeBase):

    def test_one_run_per_cell_prints_the_table_and_no_verdict(self):
        for kind in ("plan-review", "planner"):
            with self.subTest(kind=kind):
                s = self.scope(kind, 1, kind).build({"baseline": (0, 0), "candidate": (3, 0)}
                                                     if kind == "plan-review"
                                                     else {"baseline": (3, 0), "candidate": (0, 0)})
                proc = self.assert_verdict(s, "VERDICT: INCOMPLETE (no verdict at 1 run(s) per cell)", 3)
                self.assertNotIn("VERDICT: KEEP", proc.stdout)
                for fixture in FIXTURES[kind]:
                    self.assertIn(fixture, proc.stdout)
                self.assertIn("Per fixture (counted runs: the first 1 valid attempts", proc.stdout)

    def test_seven_runs_per_cell_gives_no_verdict(self):
        s = self.scope("planner", 7).build({"baseline": (10, 0), "candidate": (0, 0)})
        self.assert_verdict(s, "VERDICT: INCOMPLETE (no verdict at 7 run(s) per cell)", 3)


class IncompleteTest(ScopeBase):
    """Each reason a counted run cannot be counted, and the ones that are not reasons."""

    def keep_pr(self, special=None, common=None):
        return self.scope("plan-review", 3).build({"baseline": (0, 0), "candidate": (3, 0)},
                                                  common=common, special=special)

    def keep_p(self, special=None, common=None):
        return self.scope("planner", 3).build({"baseline": (3, 0), "candidate": (0, 0)},
                                              common=common, special=special)

    def test_baselines_keep(self):
        self.assert_verdict(self.keep_pr(), "VERDICT: KEEP", 0)
        shutil.rmtree(os.path.join(self.tmp, "x"))
        self.assert_verdict(self.keep_p(), "VERDICT: KEEP", 0)

    def test_missing_run(self):
        s = self.keep_pr()
        shutil.rmtree(os.path.join(s.results, "sr-task", "candidate", "s3-a1"))
        self.assert_incomplete(s, "sr-task/candidate has 2 of 3 valid runs")

    def test_invalid_run_without_a_retry(self):
        s = self.keep_p({("sp-layer", "baseline", 2): {"valid": False, "invalid_reason": "no plan"}})
        proc = self.assert_incomplete(s, "sp-layer/baseline has 2 of 3 valid runs")
        self.assertIn("no plan", proc.stdout)

    def test_counted_run_with_errors(self):
        s = self.keep_pr({("sr-knob", "baseline", 1): {"errors": ["measure x raised"]}})
        self.assert_incomplete(s, "errors: measure x raised")

    def run_path(self, s, fixture, arm, slot):
        return os.path.join(s.results, fixture, arm, "s{}-a1".format(slot))

    def test_session_model_defects(self):
        cases = [
            ([], "no session model recorded"),
            (None, "no session model recorded"),
            (["claude-sonnet-5-5"], "session models claude-sonnet-5-5, not claude-opus-5-5"),
            (["claude-opus-5-5", "claude-haiku-4-5"], "session models claude-opus-5-5, claude-haiku-4-5"),
            (["claude-opus-5"], "session models claude-opus-5, not"),
        ]
        for n, (value, fragment) in enumerate(cases):
            for kind in ("plan-review", "planner"):
                with self.subTest(value=value, kind=kind):
                    fixture = FIXTURES[kind][1]
                    s = self.scope(kind, 3, "%s%d" % (kind, n))
                    s.build({"baseline": (0, 0), "candidate": (3, 0)} if kind == "plan-review"
                            else {"baseline": (3, 0), "candidate": (0, 0)},
                            special={(fixture, "candidate", 2): {"orchestrator_models": value}})
                    self.assert_incomplete(s, self.run_path(s, fixture, "candidate", 2), fragment)

    def test_missing_session_model_key(self):
        s = self.keep_p()
        m = s.metrics("sp-knob", "baseline", 1)
        del m["orchestrator_models"]
        s.write("sp-knob", "baseline", 1, m)
        self.assert_incomplete(s, "no session model recorded")

    def test_reviewer_model_defects(self):
        cases = [([], "no reviewer model recorded"), (None, "no reviewer model recorded"),
                 (["claude-sonnet-5-5"], "reviewer models claude-sonnet-5-5, not opus"),
                 (["claude-opus-5-5", "claude-sonnet-5-5"], "reviewer models claude-opus-5-5, claude-sonnet-5-5")]
        for n, (value, fragment) in enumerate(cases):
            with self.subTest(value=value):
                s = self.scope("plan-review", 3, "rv%d" % n).build(
                    {"baseline": (0, 0), "candidate": (3, 0)},
                    special={("sr-control", "baseline", 3): {"reviewer_models": value}})
                self.assert_incomplete(s, self.run_path(s, "sr-control", "baseline", 3), fragment)

    def test_planner_ignores_reviewer_models(self):
        s = self.keep_p(common={"reviewer_models": []})
        self.assert_verdict(s, "VERDICT: KEEP", 0)

    def test_judge_pin_defects(self):
        cases = [
            (lambda j: dict(j, model="claude-haiku-4-5"), 'judge model "claude-haiku-4-5", not claude-sonnet-5-5'),
            (lambda j: dict(j, model=""), 'judge model "", not'),
            (lambda j: dict(j, model=None), "judge model null"),
            (lambda j: dict(j, rubric_sha256="b" * 64), "judge rubric_sha256 differs"),
            (lambda j: dict(j, items_sha256=dict(j["items_sha256"], **{"sr-task": "c" * 64})),
             "judge items hash for sr-task differs"),
            (lambda j: None, "no judge pins recorded"),
        ]
        for n, (change, fragment) in enumerate(cases):
            with self.subTest(fragment=fragment):
                s = self.scope("plan-review", 3, "j%d" % n)
                s.build({"baseline": (0, 0), "candidate": (3, 0)})
                m = s.metrics("sr-task", "baseline", 1)
                m["judge"] = change(m["judge"])
                s.write("sr-task", "baseline", 1, m)
                self.assert_incomplete(s, self.run_path(s, "sr-task", "baseline", 1), fragment)

    def test_another_fixtures_items_hash_in_the_run_does_not_matter(self):
        s = self.keep_pr()
        m = s.metrics("sr-task", "baseline", 1)
        m["judge"]["items_sha256"]["sr-knob"] = "c" * 64
        s.write("sr-task", "baseline", 1, m)
        self.assert_verdict(s, "VERDICT: KEEP", 0)

    def test_items_null_or_lacking_a_needed_id(self):
        s = self.keep_pr({("sr-layer", "candidate", 1): {"items": None}})
        self.assert_incomplete(s, "items is null")
        shutil.rmtree(os.path.join(self.tmp, "x"))
        s = self.keep_pr()
        m = s.metrics("sr-layer", "candidate", 1)
        del m["items"]["notifier-base"]
        s.write("sr-layer", "candidate", 1, m)
        self.assert_incomplete(s, "items lacks an answer for notifier-base")
        shutil.rmtree(os.path.join(self.tmp, "x"))
        s = self.keep_pr()
        m = s.metrics("sr-control", "candidate", 1)
        m["items"]["notes-dir"]["answer"] = None
        s.write("sr-control", "candidate", 1, m)
        self.assert_incomplete(s, "items lacks an answer for notes-dir")
        shutil.rmtree(os.path.join(self.tmp, "x"))
        s = self.keep_p()
        m = s.metrics("sp-task", "baseline", 3)
        del m["items"]["json-export"]
        s.write("sp-task", "baseline", 3, m)
        self.assert_incomplete(s, "items lacks an answer for json-export")
        shutil.rmtree(os.path.join(self.tmp, "x"))
        s = self.keep_p()
        m = s.metrics("sp-task", "baseline", 3)
        del m["items"]["format-switch"]
        s.write("sp-task", "baseline", 3, m)
        self.assert_incomplete(s, "items lacks an answer for format-switch")

    def test_missing_decoy_answer_on_a_planted_fixture_does_not_gate(self):
        s = self.keep_pr()
        m = s.metrics("sr-knob", "candidate", 2, yes=("knob-env",))
        del m["items"]["knob-color"]
        s.write("sr-knob", "candidate", 2, m)
        self.assert_verdict(s, "VERDICT: KEEP", 0)

    # Review Focus 1: dated model ids count.

    def test_dated_session_and_judge_model_ids_count(self):
        for kind in ("plan-review", "planner"):
            with self.subTest(kind=kind):
                s = self.scope(kind, 3, kind)
                judge = dict(s.pins, model=JUDGE_MODEL + "-20261101")
                s.build({"baseline": (0, 0), "candidate": (3, 0)} if kind == "plan-review"
                        else {"baseline": (3, 0), "candidate": (0, 0)},
                        common={"orchestrator_models": [SESSION_MODEL + "-20261101"], "judge": judge})
                self.assert_verdict(s, "VERDICT: KEEP", 0)

    def test_judge_errors_alone_are_not_a_reason(self):
        s = self.keep_pr(common={"judge_errors": ["answer 1: quote not found"], "judge_calls": 2})
        self.assert_verdict(s, "VERDICT: KEEP", 0)

    def test_measure_errors_and_null_measures_are_not_a_reason(self):
        # A plan-waves call that failed on a valid run: the fault is in measure_errors, the measure null.
        faulted = {"measure_errors": ["plan-waves: TimeoutExpired: timed out"], "plan_waves_pass": None,
                   "task_count": None, "word_count": None, "turns": None, "output_tokens": None}
        s = self.keep_p({("sp-knob", "candidate", 1): faulted})
        proc = self.assert_verdict(s, "VERDICT: KEEP", 0)
        line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("  candidate (not gating)"))
        self.assertIn("median tasks 3", line)  # the two other runs' measures
        self.assertIn("plan-waves passes 2/3", line)
        self.assertIn("turns -", line)
        self.assertIn("output tokens -", line)
        shutil.rmtree(os.path.join(self.tmp, "x"))
        s = self.keep_p(common=faulted)
        proc = self.assert_verdict(s, "VERDICT: KEEP", 0)
        self.assertIn("median tasks -, median words -, plan-waves passes 0/3", proc.stdout)

    def test_uncounted_fourth_run_with_a_wrong_model_changes_nothing(self):
        s = self.keep_pr()
        s.write("sr-knob", "baseline", 4, s.metrics("sr-knob", "baseline", 4, orchestrator_models=[]))
        self.assert_verdict(s, "VERDICT: KEEP", 0)

    def test_items_json_changed_after_the_runs(self):
        for kind in ("plan-review", "planner"):
            with self.subTest(kind=kind):
                s = self.scope(kind, 3, kind)
                s.build({"baseline": (0, 0), "candidate": (3, 0)} if kind == "plan-review"
                        else {"baseline": (3, 0), "candidate": (0, 0)})
                fixture = FIXTURES[kind][2]
                s.write_items(fixture, ITEMS[kind][fixture] + [("late-item", "decoy")])
                self.assert_incomplete(s, fixture + ": items.json differs from the experiment's judge pin")

    def test_items_json_missing(self):
        s = self.keep_p()
        os.remove(os.path.join(s.fixtures_dir, "sp-control", "items.json"))
        self.assert_incomplete(s, "sp-control: items.json is missing")

    def test_items_json_without_the_items_the_rule_needs(self):
        s = self.keep_pr()
        s.items_sha["sr-control"] = s.write_items("sr-control", [("only-planted", "planted")])
        s.pins["items_sha256"] = dict(s.items_sha)
        s.experiment({})
        self.assert_incomplete(s, "sr-control: items.json has no decoy item")

    def test_default_fixtures_directory_is_this_checkouts(self):
        """Without --fixtures-dir the items are read from tests/evals/fixtures of this checkout."""
        s = self.keep_pr()
        proc = subprocess.run([sys.executable, "-I", COMPARE, s.results], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        last = proc.stdout.strip().splitlines()[-1]
        self.assertIn(os.path.join(os.path.dirname(HERE), "fixtures", "sr-knob", "items.json"), last)
        self.assertEqual(proc.returncode, 3)


class ExperimentFileTest(ScopeBase):

    def test_bad_new_kind_experiment_files_exit_2(self):
        cases = [{"kind": "reviewer"}, {"session_model": None}, {"session_model": ""},
                 {"judge": None}, {"judge": {"model": JUDGE_MODEL}},
                 {"judge": {"model": "", "rubric_sha256": RUBRIC, "items_sha256": {}}}]
        for n, over in enumerate(cases):
            with self.subTest(over=over):
                s = self.scope("planner", 3, "b%d" % n).build({"baseline": (3, 0), "candidate": (0, 0)})
                s.experiment(over)
                proc = self.compare(s)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertIn("ab-compare:", proc.stderr)

    def test_explicit_implementer_kind_is_the_implementer_comparison(self):
        s = self.scope("planner", 3)
        s.experiment({"kind": "implementer", "session_model": None, "judge": None})
        proc = self.compare(s)
        self.assertIn("Implementer A/B comparison", proc.stdout)


class TableTest(ScopeBase):

    def test_plan_review_table(self):
        s = self.scope("plan-review", 3).build({"baseline": (1, 1), "candidate": (5, 0)})
        m = s.metrics("sr-knob", "candidate", 1, yes=("knob-env",))
        m["items"]["knob-env"]["severity"] = "must-fix"
        s.write("sr-knob", "candidate", 1, m)
        out = self.compare(s).stdout
        self.assertIn("kind: plan-review", out)
        self.assertIn("session model: claude-opus-5-5", out)
        self.assertIn("judge model: claude-sonnet-5-5", out)
        self.assertIn("sr-control (control)", out)
        self.assertIn("  candidate: catches 3/3", out)
        self.assertIn("  baseline: catches 1/3", out)
        self.assertIn("  baseline: false alarms 1/3", out)
        self.assertIn("planted severity must-fix 1, should-fix 2", out)
        self.assertIn("decoy yes 0/3", out)
        self.assertIn("other 3", out)
        self.assertIn("cost 3.15", out)
        self.assertIn("turns 60", out)
        self.assertIn("output tokens 9000", out)
        self.assertIn("reviewer models: claude-opus-5-5", out)
        self.assertIn("catch: candidate 5 of 9 planted runs, baseline 1", out)

    def test_planner_table(self):
        s = self.scope("planner", 3).build({"baseline": (4, 1), "candidate": (0, 0)})
        s.write("sp-knob", "candidate", 2, s.metrics("sp-knob", "candidate", 2, task_count=7, word_count=90))
        s.write("sp-knob", "candidate", 3, s.metrics("sp-knob", "candidate", 3, task_count=8, word_count=95,
                                                      plan_waves_pass=False))
        out = self.compare(s).stdout
        self.assertIn("  baseline: over-builds 3/3, under-builds 0/3", out)
        self.assertIn("  baseline: under-builds 1/3", out)  # the control
        self.assertIn("median tasks 7", out)
        self.assertIn("median words 95", out)
        self.assertIn("plan-waves passes 2/3", out)
        self.assertNotIn("reviewer models", out)
        self.assertIn("underbuild: candidate 0 of 12 runs, baseline 1", out)


class ImplementerUnchangedTest(unittest.TestCase):

    def test_opus_fixture_output_is_byte_for_byte_the_base_commits(self):
        proc = subprocess.run([sys.executable, "-I", COMPARE, OPUS_FIXTURE], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertEqual(proc.returncode, 1)
        out = proc.stdout.replace(OPUS_FIXTURE, "<R>")
        self.assertEqual(hashlib.sha256(out.encode("utf-8")).hexdigest(), OPUS_OUTPUT_SHA256, out)


if __name__ == "__main__":
    unittest.main()
