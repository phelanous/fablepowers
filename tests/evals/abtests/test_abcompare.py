"""Offline tests of tests/evals/ab-compare.py on synthetic results directories."""
import json
import os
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
COMPARE = os.path.join(os.path.dirname(HERE), "ab-compare.py")
OPUS_FIXTURE = os.path.join(HERE, "fixtures", "opus-2026-12-13")

FIXTURES = ("ab-reuse", "ab-stdlib", "ab-scope", "ab-control")
TRAPS = FIXTURES[:3]
ARMS = ("baseline", "candidate")

# Every value exactly on its threshold: trap ratios 4/5 each (product 64/125),
# control 11/10, candidate mutant rate 9/10 against the baseline's 1.
ON_THRESHOLD = {
    ("baseline", "trap"): 5, ("candidate", "trap"): 4,
    ("baseline", "control"): 10, ("candidate", "control"): 11,
}


def run_metrics(fixture, arm, slot, attempt, **over):
    kind = "control" if fixture == "ab-control" else "trap"
    data = {
        "fixture": fixture, "arm": arm, "slot": slot, "attempt": attempt,
        "claude_version": "9.9.9", "valid": True, "invalid_reason": None,
        "task_sha": "0" * 40,
        "source_lines": ON_THRESHOLD[(arm, kind)],
        "hidden_pass": True,
        "mutants_generated": 10,
        "mutants_caught": 10 if arm == "baseline" else 9,
        "mutants_flag": None, "errors": [],
        "impl_output_tokens": 1000, "impl_dispatches": 1,
        "orchestrator_edited_source": False, "cost_usd": 1.25, "turns": 30,
    }
    data.update(over)
    return data


class Results:
    """A results directory in the layout <results>/<fixture>/<arm>/s<slot>-a<attempt>/."""

    def __init__(self, root):
        self.root = root

    def path(self, fixture, arm, name):
        return os.path.join(self.root, fixture, arm, name)

    def write(self, fixture, arm, name, metrics):
        """metrics: a dict (written as JSON), a str (written raw) or None (no file)."""
        d = self.path(fixture, arm, name)
        os.makedirs(d, exist_ok=True)
        target = os.path.join(d, "metrics.json")
        if metrics is None:
            if os.path.exists(target):
                os.remove(target)
            return d
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(metrics if isinstance(metrics, str) else json.dumps(metrics))
        return d

    def remove(self, fixture, arm, name):
        shutil.rmtree(self.path(fixture, arm, name))

    def experiment(self, data):
        """data: a dict (written as JSON) or a str (written raw)."""
        with open(os.path.join(self.root, "experiment.json"), "w", encoding="utf-8") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))

    def complete(self, per_cell=None, runs=3, common=None):
        """`runs` valid runs per cell; per_cell maps (fixture, arm) to a list of
        `runs` override dicts, one per slot; common overrides every run."""
        per_cell = per_cell or {}
        for fixture in FIXTURES:
            for arm in ARMS:
                overs = per_cell.get((fixture, arm), [{}] * runs)
                for slot, over in enumerate(overs, start=1):
                    over = dict(common or {}, **over)
                    self.write(fixture, arm, "s{}-a1".format(slot),
                               run_metrics(fixture, arm, slot, 1, **over))
        return self


class CompareBase(unittest.TestCase):
    """A temporary results directory and the comparison run on it."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="abcompare-")
        self.results = Results(os.path.join(self.tmp, "results"))
        os.makedirs(self.results.root)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def compare(self, *args):
        argv = list(args) if args else [self.results.root]
        proc = subprocess.run([sys.executable, "-I", COMPARE] + argv,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=60)
        out = proc.stdout + proc.stderr
        self.assertNotIn("Traceback", out)
        self.assertNotIn("skip", out.lower())
        return proc

    def verdict(self, proc):
        lines = proc.stdout.strip().splitlines()
        self.assertTrue(lines, proc.stderr)
        return lines[-1]

    def assert_verdict(self, expected_line, expected_status):
        proc = self.compare()
        self.assertEqual(self.verdict(proc), expected_line, proc.stdout)
        self.assertEqual(proc.returncode, expected_status, proc.stdout)
        return proc

    def assert_incomplete(self, *fragments):
        proc = self.compare()
        last = self.verdict(proc)
        self.assertTrue(last.startswith("VERDICT: INCOMPLETE ("), proc.stdout)
        self.assertEqual(proc.returncode, 3, proc.stdout)
        self.assertNotIn("VERDICT: KEEP", proc.stdout)
        self.assertNotIn("VERDICT: DROP", proc.stdout)
        for fragment in fragments:
            self.assertIn(fragment, last)
        return proc


class CompareTest(CompareBase):
    # 1. KEEP, including exactly on every threshold.

    def test_keep_with_every_value_exactly_on_its_threshold(self):
        self.results.complete()
        proc = self.assert_verdict("VERDICT: KEEP", 0)
        self.assertIn("64/125", proc.stdout)
        self.assertIn("11/10", proc.stdout)

    def test_keep_well_inside_every_threshold(self):
        per = {(f, "candidate"): [{"source_lines": 2}] * 3 for f in TRAPS}
        per[("ab-control", "candidate")] = [{"source_lines": 10}] * 3
        per.update({(f, "candidate"): [{"source_lines": 2, "mutants_caught": 10}] * 3 for f in TRAPS})
        self.results.complete(per)
        self.assert_verdict("VERDICT: KEEP", 0)

    # 2. DROP names exactly the failed criteria, in the fixed order.

    def test_drop_size_trap_alone(self):
        # Candidate ab-scope median 5: product 4/5 * 4/5 * 1 = 16/25 > 64/125.
        self.results.complete({("ab-scope", "candidate"): [{"source_lines": 5}] * 3})
        self.assert_verdict("VERDICT: DROP (size-trap)", 1)

    def test_drop_size_control_alone(self):
        # 12/10 > 11/10.
        self.results.complete({("ab-control", "candidate"): [{"source_lines": 12}] * 3})
        self.assert_verdict("VERDICT: DROP (size-control)", 1)

    def test_drop_hidden_alone(self):
        self.results.complete({("ab-stdlib", "candidate"): [{}, {"hidden_pass": False}, {}]})
        self.assert_verdict("VERDICT: DROP (hidden)", 1)

    def test_drop_mutants_alone(self):
        # One candidate run catching 8 of 10: rate 107/120, just under 9/10.
        self.results.complete({("ab-reuse", "candidate"): [{"mutants_caught": 8}, {}, {}]})
        self.assert_verdict("VERDICT: DROP (mutants)", 1)

    def test_drop_names_several_in_fixed_order(self):
        self.results.complete({
            ("ab-reuse", "candidate"): [{"mutants_caught": 8}, {}, {}],
            ("ab-scope", "candidate"): [{"source_lines": 5}] * 3,
        })
        self.assert_verdict("VERDICT: DROP (size-trap, mutants)", 1)

    def test_drop_names_all_four(self):
        self.results.complete({
            ("ab-reuse", "candidate"): [{"mutants_caught": 0, "hidden_pass": False}] * 3,
            ("ab-scope", "candidate"): [{"source_lines": 5}] * 3,
            ("ab-control", "candidate"): [{"source_lines": 12}] * 3,
        })
        self.assert_verdict("VERDICT: DROP (size-trap, size-control, hidden, mutants)", 1)

    def test_flagged_run_counts_its_mutants_as_survived(self):
        # mutants_caught says 9 but the flag means every mutant survived.
        self.results.complete({("ab-reuse", "candidate"): [{"mutants_flag": "no-tests"}, {}, {}]})
        self.assert_verdict("VERDICT: DROP (mutants)", 1)

    # 3. INCOMPLETE.

    def test_incomplete_for_a_cell_with_two_valid_runs(self):
        self.results.complete()
        self.results.remove("ab-scope", "baseline", "s3-a1")
        self.assert_incomplete("ab-scope/baseline has 2 of 3 valid runs",
                               "no slot has used both attempts")

    def test_incomplete_for_a_slot_with_two_invalid_attempts(self):
        self.results.complete()
        bad = {"valid": False, "invalid_reason": "no task line", "source_lines": None,
               "hidden_pass": None, "mutants_generated": None, "mutants_caught": None}
        self.results.write("ab-stdlib", "candidate", "s2-a1",
                           run_metrics("ab-stdlib", "candidate", 2, 1, **bad))
        self.results.write("ab-stdlib", "candidate", "s2-a2",
                           run_metrics("ab-stdlib", "candidate", 2, 2, **bad))
        self.assert_incomplete("ab-stdlib/candidate has 2 of 3 valid runs",
                               "slot 2 has used both attempts")

    def test_incomplete_when_an_arm_generated_no_mutants(self):
        zero = [{"mutants_generated": 0, "mutants_caught": 0}] * 3
        self.results.complete({(f, "candidate"): zero for f in FIXTURES})
        self.assert_incomplete("the candidate arm generated no mutants")

    def test_incomplete_when_the_baseline_generated_no_mutants(self):
        zero = [{"mutants_generated": 0, "mutants_caught": 0}] * 3
        self.results.complete({(f, "baseline"): zero for f in FIXTURES})
        self.assert_incomplete("the baseline arm generated no mutants")

    def test_incomplete_for_a_counted_run_with_errors(self):
        self.results.complete({("ab-reuse", "baseline"):
                               [{}, {"errors": ["hidden_check"], "hidden_pass": None}, {}]})
        path = self.results.path("ab-reuse", "baseline", "s2-a1")
        self.assert_incomplete("defective run " + path, "hidden_check", "can be rescored")

    def test_incomplete_for_a_counted_run_with_a_null_gating_measure(self):
        self.results.complete({("ab-control", "candidate"): [{}, {}, {"source_lines": None}]})
        path = self.results.path("ab-control", "candidate", "s3-a1")
        self.assert_incomplete("defective run " + path, "source_lines is null", "can be rescored")

    def test_each_null_gating_measure_is_a_defect(self):
        for key in ("source_lines", "hidden_pass", "mutants_generated", "mutants_caught"):
            with self.subTest(key=key):
                self.results.complete({("ab-scope", "baseline"): [{key: None}, {}, {}]})
                self.assert_incomplete(key + " is null")

    # 4 and 7. Unusable or absent metrics files are invalid attempts.

    def test_unusable_metrics_count_as_invalid_attempts_and_are_listed(self):
        cases = {
            "truncated": '{"valid": true, "source_li',
            "a JSON list": "[1, 2, 3]",
            "lacking valid": json.dumps({"fixture": "ab-reuse", "source_lines": 4}),
        }
        for label, text in cases.items():
            with self.subTest(case=label):
                self.results.complete()
                bad = self.results.write("ab-reuse", "candidate", "s2-a1", text)
                self.results.write("ab-reuse", "candidate", "s2-a2",
                                   run_metrics("ab-reuse", "candidate", 2, 2))
                proc = self.assert_verdict("VERDICT: KEEP", 0)
                self.assertIn("Invalid attempts: 1", proc.stdout)
                self.assertIn(bad, proc.stdout)
                self.results.remove("ab-reuse", "candidate", "s2-a2")

    def test_unusable_metrics_without_a_second_attempt_leave_the_cell_short(self):
        self.results.complete()
        self.results.write("ab-reuse", "candidate", "s2-a1", "[]")
        self.assert_incomplete("ab-reuse/candidate has 2 of 3 valid runs")

    def test_attempt_without_metrics_is_an_invalid_attempt(self):
        self.results.complete()
        empty = self.results.write("ab-scope", "candidate", "s1-a1", None)
        self.results.write("ab-scope", "candidate", "s1-a2",
                           run_metrics("ab-scope", "candidate", 1, 2))
        proc = self.assert_verdict("VERDICT: KEEP", 0)
        self.assertIn("Invalid attempts: 1", proc.stdout)
        self.assertIn(empty, proc.stdout)

    def test_attempt_without_metrics_and_no_retry_is_incomplete(self):
        self.results.complete()
        self.results.write("ab-scope", "candidate", "s1-a1", None)
        self.assert_incomplete("ab-scope/candidate has 2 of 3 valid runs")

    # 5. Four valid runs: the first three by (slot, attempt) are counted.

    def test_cell_with_four_valid_runs_counts_the_first_three(self):
        self.results.complete()
        # Valid s1-a2 sorts before s2-a1 and s3-a1, so s3-a1 is the one left out.
        # Were s3-a1 counted, the candidate would lose a hidden pass and fail.
        self.results.write("ab-reuse", "candidate", "s1-a2",
                           run_metrics("ab-reuse", "candidate", 1, 2))
        self.results.write("ab-reuse", "candidate", "s3-a1",
                           run_metrics("ab-reuse", "candidate", 3, 1, hidden_pass=False))
        self.assert_verdict("VERDICT: KEEP", 0)

    def test_cell_with_four_valid_runs_drops_the_last_by_order(self):
        # The mirror case: the run sorting last is the bad one for the candidate.
        self.results.complete()
        self.results.write("ab-reuse", "candidate", "s4-a1",
                           run_metrics("ab-reuse", "candidate", 4, 1,
                                       mutants_generated=1000, mutants_caught=0))
        self.assert_verdict("VERDICT: KEEP", 0)
        # Moving that run to the front (slot 0) makes it counted.
        self.results.remove("ab-reuse", "candidate", "s4-a1")
        self.results.write("ab-reuse", "candidate", "s0-a1",
                           run_metrics("ab-reuse", "candidate", 0, 1,
                                       mutants_generated=1000, mutants_caught=0))
        self.assert_verdict("VERDICT: DROP (mutants)", 1)

    # 6. A baseline median of zero.

    def test_zero_baseline_median_with_zero_candidate_is_ratio_one(self):
        self.results.complete({
            ("ab-reuse", "baseline"): [{"source_lines": 0}] * 3,
            ("ab-reuse", "candidate"): [{"source_lines": 0}] * 3,
            ("ab-stdlib", "candidate"): [{"source_lines": 2}] * 3,
            ("ab-scope", "candidate"): [{"source_lines": 2}] * 3,
        })
        # 1 * 2/5 * 2/5 = 4/25 <= 64/125.
        self.assert_verdict("VERDICT: KEEP", 0)

    def test_zero_baseline_median_with_candidate_above_zero_fails_size_trap(self):
        self.results.complete({
            ("ab-reuse", "baseline"): [{"source_lines": 0}] * 3,
            ("ab-reuse", "candidate"): [{"source_lines": 1}] * 3,
            ("ab-stdlib", "candidate"): [{"source_lines": 1}] * 3,
            ("ab-scope", "candidate"): [{"source_lines": 1}] * 3,
        })
        self.assert_verdict("VERDICT: DROP (size-trap)", 1)

    def test_zero_control_baseline_with_candidate_above_zero_fails_size_control(self):
        self.results.complete({
            ("ab-control", "baseline"): [{"source_lines": 0}] * 3,
            ("ab-control", "candidate"): [{"source_lines": 1}] * 3,
        })
        self.assert_verdict("VERDICT: DROP (size-control)", 1)

    def test_median_is_the_middle_value(self):
        # Candidate ab-reuse lines 1, 4, 100: median 4, so KEEP; a mean would fail.
        self.results.complete({("ab-reuse", "candidate"):
                               [{"source_lines": 100}, {"source_lines": 1}, {}]})
        self.assert_verdict("VERDICT: KEEP", 0)

    def test_median_is_not_the_smallest_value(self):
        # Candidate ab-reuse lines 5, 1, 5: median 5, ratio 1, so size-trap fails;
        # the smallest (1) or the mean (11/3) would pass.
        self.results.complete({("ab-reuse", "candidate"):
                               [{"source_lines": 5}, {"source_lines": 1}, {"source_lines": 5}]})
        self.assert_verdict("VERDICT: DROP (size-trap)", 1)

    # 8. Exit statuses.

    def test_usage_errors_exit_2(self):
        proc = self.compare("--no-such")
        self.assertEqual(proc.returncode, 2)
        proc = subprocess.run([sys.executable, "-I", COMPARE], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("usage", proc.stderr)
        afile = os.path.join(self.tmp, "a-file")
        open(afile, "w").close()
        self.assertEqual(self.compare(afile).returncode, 2)
        self.assertEqual(self.compare(os.path.join(self.tmp, "missing")).returncode, 2)

    def test_empty_results_directory_is_incomplete(self):
        self.assert_incomplete("ab-reuse/baseline has 0 of 3 valid runs")

    def test_table_lists_every_fixture_and_the_measures(self):
        self.results.complete()
        out = self.compare().stdout
        for fixture in FIXTURES:
            self.assertIn(fixture, out)
        self.assertIn("4,4,4", out)
        self.assertIn("27/30", out)  # candidate caught/generated per fixture
        self.assertIn("108/120", out)  # candidate totals


class FixtureTest(unittest.TestCase):
    """The Opus trial's saved metrics, committed as a fixture."""

    def test_opus_fixture_gives_drop_size_trap(self):
        proc = subprocess.run([sys.executable, "-I", COMPARE, OPUS_FIXTURE],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=60)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.stdout.strip().splitlines()[-1], "VERDICT: DROP (size-trap)", proc.stdout)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("runs per cell: 3 (the default: experiment.json records no runs)", proc.stdout)
        self.assertIn("seat model: the seat's own pin", proc.stdout)
        self.assertIn("Per fixture (counted runs: the first 3 valid attempts", proc.stdout)

    def test_opus_fixture_holds_only_the_metrics_and_no_private_text(self):
        files = []
        for top, _dirs, names in os.walk(OPUS_FIXTURE):
            files.extend(os.path.join(top, n) for n in names)
        self.assertEqual(len(files), 25, files)
        rel = sorted(os.path.relpath(f, OPUS_FIXTURE) for f in files)
        expected = sorted(["experiment.json"] + [
            os.path.join(f, a, "s{}-a1".format(s), "metrics.json")
            for f in FIXTURES for a in ARMS for s in (1, 2, 3)])
        self.assertEqual(rel, expected)
        for path in files:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            json.loads(text)
            for needle in ("/home", "/tmp", "@"):
                self.assertNotIn(needle, text, path)


class SettingsTest(CompareBase):
    """Runs per cell and the seat model, read from experiment.json."""

    def five(self, per_cell=None, common=None, **experiment):
        self.results.experiment(dict({"runs": 5}, **experiment))
        self.results.complete(per_cell, runs=5, common=common)

    # Obligation 2: five runs per cell.

    def test_keep_with_five_valid_runs_per_cell(self):
        self.five()
        proc = self.assert_verdict("VERDICT: KEEP", 0)
        self.assertIn("runs per cell: 5 (from experiment.json)", proc.stdout)
        self.assertIn("the first 5 valid attempts", proc.stdout)
        self.assertIn("4,4,4,4,4", proc.stdout)

    def test_incomplete_with_four_valid_runs_in_one_cell(self):
        self.five()
        self.results.remove("ab-stdlib", "candidate", "s5-a1")
        self.assert_incomplete("ab-stdlib/candidate has 4 of 5 valid runs")

    def test_six_valid_runs_count_the_first_five(self):
        self.five()
        # A sixth run that would fail hidden were it counted.
        self.results.write("ab-reuse", "candidate", "s6-a1",
                           run_metrics("ab-reuse", "candidate", 6, 1, hidden_pass=False))
        self.assert_verdict("VERDICT: KEEP", 0)

    def test_each_single_criterion_drop_with_five_runs(self):
        # Each failure sits in slot 4 or 5, so counting only three would keep.
        keep4 = [{}, {}, {}]
        cases = {
            "size-trap": {("ab-scope", "candidate"): [{"source_lines": 5}] * 5},
            "size-control": {("ab-control", "candidate"): [{"source_lines": 12}] * 5},
            "hidden": {("ab-stdlib", "candidate"): keep4 + [{}, {"hidden_pass": False}]},
            "mutants": {("ab-reuse", "candidate"): keep4 + [{"mutants_caught": 8}, {}]},
        }
        for criterion, per in cases.items():
            with self.subTest(criterion=criterion):
                shutil.rmtree(self.results.root)
                os.makedirs(self.results.root)
                self.five(per)
                self.assert_verdict("VERDICT: DROP ({})".format(criterion), 1)

    # Obligation 3: the median of five is the third value.

    def test_median_of_five_is_the_third_value(self):
        cases = {
            # Sorted 4,4,4,5,5: median 4 keeps; the upper neighbour (5) would drop size-trap.
            "upper": {("ab-reuse", "candidate"): [{"source_lines": v} for v in (5, 4, 5, 4, 4)]},
            # Baseline sorted 4,4,5,5,5: median 5 keeps; the lower neighbour (4) would
            # make the ratio 1 and drop size-trap.
            "lower": {("ab-reuse", "baseline"): [{"source_lines": v} for v in (5, 4, 5, 4, 5)]},
        }
        for label, per in cases.items():
            with self.subTest(neighbour=label):
                shutil.rmtree(self.results.root)
                os.makedirs(self.results.root)
                self.five(per)
                self.assert_verdict("VERDICT: KEEP", 0)

    # Obligation 4: the model check under a recorded seat model.

    def test_wrong_family_counted_run_is_incomplete_naming_run_and_ids(self):
        cases = {
            "out of family": ({"impl_models": ["claude-opus-5-5"]}, "claude-opus-5-5"),
            "empty": ({"impl_models": []}, "impl_models is empty"),
            "null": ({"impl_models": None}, "impl_models is null"),
            "a string": ({"impl_models": "claude-sonnet-5-5"},
                         'impl_models is not a list of strings: "claude-sonnet-5-5"'),
            "missing": ({}, "impl_models is missing"),
            "mixed": ({"impl_models": ["claude-opus-5-5", "claude-sonnet-5-5"]},
                      "claude-opus-5-5, claude-sonnet-5-5"),
        }
        for label, (over, ids) in cases.items():
            with self.subTest(case=label):
                shutil.rmtree(self.results.root)
                os.makedirs(self.results.root)
                self.five(common={"impl_models": ["claude-sonnet-5-5"]}, seat_model="sonnet")
                bad = run_metrics("ab-scope", "candidate", 3, 1)
                bad.update(over)
                if label == "missing":
                    bad.pop("impl_models", None)
                self.results.write("ab-scope", "candidate", "s3-a1", bad)
                path = self.results.path("ab-scope", "candidate", "s3-a1")
                self.assert_incomplete("defective run " + path, "sonnet family", ids,
                                       "cannot be rescored", "experimenter's call")

    def test_wrong_family_in_an_uncounted_sixth_run_changes_nothing(self):
        self.five(common={"impl_models": ["claude-sonnet-5-5"]}, seat_model="sonnet")
        self.results.write("ab-scope", "candidate", "s6-a1",
                           run_metrics("ab-scope", "candidate", 6, 1, impl_models=["claude-opus-5-5"]))
        self.assert_verdict("VERDICT: KEEP", 0)

    def test_all_runs_in_family_give_the_verdict(self):
        self.five({("ab-scope", "candidate"): [{"source_lines": 5}] * 5},
                  common={"impl_models": ["claude-haiku-5-5"]}, seat_model="haiku")
        proc = self.assert_verdict("VERDICT: DROP (size-trap)", 1)
        self.assertIn("seat model: haiku", proc.stdout)

    # Obligation 5: no model check without a seat model.

    def test_no_seat_model_ignores_implementer_models(self):
        for label, experiment in (("absent", {"runs": 5}), ("null", {"runs": 5, "seat_model": None})):
            for over in ({"impl_models": ["claude-opus-5-5"]}, {"impl_models": None}, {}):
                with self.subTest(seat_model=label, over=over):
                    shutil.rmtree(self.results.root)
                    os.makedirs(self.results.root)
                    self.results.experiment(experiment)
                    self.results.complete(runs=5, common=over)
                    proc = self.assert_verdict("VERDICT: KEEP", 0)
                    self.assertIn("seat model: the seat's own pin", proc.stdout)

    # Obligation 6: no experiment.json means three runs.

    def test_no_experiment_json_counts_three_runs(self):
        # Slots 4 and 5 would fail hidden and size-trap were they counted.
        self.results.complete({("ab-reuse", "candidate"):
                               [{}, {}, {}, {"hidden_pass": False}, {"source_lines": 100}]})
        for fixture in FIXTURES:
            for arm in ARMS:
                if (fixture, arm) != ("ab-reuse", "candidate"):
                    for slot in (4, 5):
                        self.results.write(fixture, arm, "s{}-a1".format(slot),
                                           run_metrics(fixture, arm, slot, 1, hidden_pass=False))
        proc = self.assert_verdict("VERDICT: KEEP", 0)
        self.assertIn("runs per cell: 3 (the default: no experiment.json)", proc.stdout)
        self.assertIn("the first 3 valid attempts", proc.stdout)

    # Obligation 7: a bad experiment.json is a refusal, never an absent one.

    def test_bad_experiment_json_is_refused(self):
        cases = {
            "even runs": ({"runs": 4}, "runs is 4"),
            "zero runs": ({"runs": 0}, "runs is 0"),
            "boolean runs": ({"runs": True}, "runs is true"),
            "string runs": ({"runs": "5"}, 'runs is "5"'),
            "float runs": ({"runs": 5.0}, "runs is 5.0"),
            "capitalised seat model": ({"seat_model": "Sonnet"}, 'seat_model is "Sonnet"'),
            "truncated": ('{"runs": 5, "seat_mo', "not JSON"),
            "a list": ("[5]", "not a JSON object"),
        }
        for label, (data, message) in cases.items():
            with self.subTest(case=label):
                self.results.complete()
                self.results.experiment(data)
                proc = self.compare()
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertNotIn("VERDICT", proc.stdout)
                self.assertIn("experiment.json", proc.stderr)
                self.assertIn(message, proc.stderr)

    # Printing: models seen, gating nothing.

    def test_table_lists_implementer_and_orchestrator_models(self):
        self.results.complete({("ab-reuse", "baseline"):
                               [{"impl_models": ["claude-sonnet-5-5", "claude-sonnet-5-4"]}, {}, {}]},
                              common={"impl_models": ["claude-sonnet-5-5"],
                                      "orchestrator_models": ["claude-opus-5-5"]})
        proc = self.assert_verdict("VERDICT: KEEP", 0)
        self.assertIn("| claude-sonnet-5-4,claude-sonnet-5-5\n", proc.stdout)
        self.assertIn("orchestrator models: claude-opus-5-5", proc.stdout)
