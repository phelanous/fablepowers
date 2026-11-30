"""Tests of ci/citool.py. Run: python3 -m unittest discover -s ci -p 'test_*.py'

They build throwaway suites and repos in temp directories; none runs the real
offline suites."""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import citool

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

GATE = "tests/hooks/test-approval-gate.sh"
POLLUTER = "tests/systematic-debugging/test-find-polluter.sh"
TIMELINE = "tests/scripts/test-session-timeline.sh"
ANALYZE = "tests/analysis/test-analyze.sh"
PRIVACY = "tests/analysis/test-fixture-privacy.sh"
PI = "tests/pi/run.sh"
OPENCODE = "tests/opencode/run.sh"

GATE_OK = "  [PASS] one\nAll approval-gate tests passed."


def node_out(lines="✔ a test (1.2ms)", tests=1, pass_=1, fail=0, cancelled=0, skipped=0, todo=0):
    return (f"{lines}\nℹ tests {tests}\nℹ suites 0\nℹ pass {pass_}\nℹ fail {fail}\n"
            f"ℹ cancelled {cancelled}\nℹ skipped {skipped}\nℹ todo {todo}\nℹ duration_ms 12.5")


def run(root, *argv, forms=None):
    out = io.BytesIO()
    if argv[0] == "suites" and forms is not None:
        rc = citool.cmd_suites(Path(root), list(argv[1:]), out, forms)
    else:
        rc = citool.main(list(argv), root=root, out=out)
    return rc, out.getvalue().decode("utf-8", "replace")


class Repo:
    """A temp dir laid out like this repo, with fake suites at the real entry points."""

    def __init__(self, tc):
        self.root = Path(tempfile.mkdtemp(prefix="citool-test-"))
        tc.addCleanup(shutil.rmtree, self.root, True)
        self.ran = self.root / "ran.log"

    def write(self, rel, text, mode=None):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode())
        if mode:
            p.chmod(mode)
        return p

    def suite(self, rel, output, rc=0):
        """A suite that records that it ran, prints `output` exactly, exits rc."""
        data = output.encode() if isinstance(output, str) else output
        self.write(rel + ".out", data)
        self.write(rel, f'echo {rel} >> "{self.ran}"\ncat "{self.root / (rel + ".out")}"\nexit {rc}\n')

    def lists(self, suites, skips=""):
        self.write("ci/suites.txt", textwrap.dedent(suites))
        self.write("ci/skips.txt", textwrap.dedent(skips))

    def ran_suites(self):
        return self.ran.read_text().split() if self.ran.exists() else []


class SuitesRun(unittest.TestCase):
    def one(self, rel, output, rc=0, skips=""):
        r = Repo(self)
        r.suite(rel, output, rc)
        r.lists(f"offline-rest {rel}\n", skips)
        return run(r.root, "suites", "offline-rest")

    def assertRed(self, res, needle):
        rc, out = res
        self.assertNotEqual(rc, 0, out)
        self.assertIn(needle, out)
        self.assertNotIn("Traceback", out)

    def assertGreen(self, res):
        rc, out = res
        self.assertEqual(rc, 0, out)
        self.assertIn("ok: all", out)

    def test_green_suite_passes_and_its_output_is_streamed(self):
        rc, out = self.one(GATE, GATE_OK)
        self.assertEqual(rc, 0, out)
        self.assertIn("  [PASS] one\n", out)
        self.assertRegex(out, r"PASS  tests/hooks/test-approval-gate.sh  [0-9.]+s  1 tests")

    def test_failing_suite_is_red_and_later_suites_still_run(self):
        r = Repo(self)
        r.suite(GATE, GATE_OK, rc=1)
        r.suite(POLLUTER, "  [PASS] x\nAll tests passed")
        r.lists(f"offline-rest {GATE}\noffline-rest {POLLUTER}\n")
        rc, out = run(r.root, "suites", "offline-rest")
        self.assertEqual(rc, 1, out)
        self.assertEqual(r.ran_suites(), [GATE, POLLUTER])
        self.assertIn(f"FAIL: {GATE}: exit status 1", out)
        self.assertNotIn(f"FAIL: {POLLUTER}", out)

    def test_exit_zero_without_closing_line_is_red(self):
        self.assertRed(self.one(GATE, "  [PASS] one\n"), "closing line 'All approval-gate tests passed.' not found")

    def test_closing_line_not_last_is_red(self):
        self.assertRed(self.one(GATE, GATE_OK + "\nmore\n"), "not found")

    def test_closing_line_without_any_pass_mark_is_red(self):
        self.assertRed(self.one(GATE, "All approval-gate tests passed."), "no [PASS] line")

    def test_a_fail_mark_is_red_even_with_closing_line(self):
        self.assertRed(self.one(GATE, "  [FAIL] two\n" + GATE_OK), "[FAIL] line")

    def test_count_zero_is_red(self):
        self.assertRed(self.one(ANALYZE, "0 passed, 0 failed"), "0 passed: no test ran")
        self.assertRed(self.one(PRIVACY, "PASS: 0 fixture files clean (0 SQL files loaded and scanned)"),
                       "0 fixture files scanned")
        self.assertRed(self.one(PI, node_out(lines="", tests=0, pass_=0)), "pass 0: no test ran")

    def test_count_forms_green(self):
        self.assertGreen(self.one(ANALYZE, "ok   a\nok   b\n\n2 passed, 0 failed"))
        self.assertGreen(self.one(PRIVACY, "PASS: 3 fixture files clean (1 SQL files loaded and scanned)"))

    def test_count_forms_closing_line_must_be_last(self):
        self.assertRed(self.one(ANALYZE, "ok   a\n\n1 passed, 0 failed\nlater output"), "closing line `N passed")
        self.assertRed(self.one(PRIVACY, "PASS: 3 fixture files clean (1 SQL files loaded and scanned)\nlater"),
                       "closing `PASS: N fixture files clean` line not found")
        self.assertRed(self.one(PRIVACY, "nothing"), "closing `PASS: N fixture files clean` line not found")

    def test_analysis_count_must_match_ok_lines_and_have_no_failures(self):
        self.assertRed(self.one(ANALYZE, "ok   a\n\n2 passed, 0 failed"), "2 passed but 1 `ok` lines")
        self.assertRed(self.one(ANALYZE, "ok   a\nFAIL b\n\n1 passed, 1 failed"), "1 failed")
        self.assertRed(self.one(ANALYZE, "ok   a\n\n1 passed, 1 failed"), "FAIL: tests/analysis/test-analyze.sh: 1 failed")
        self.assertRed(self.one(ANALYZE, "ok   a\nFAIL b\n\n1 passed, 0 failed"), "a FAIL line was printed")
        self.assertRed(self.one(PRIVACY, "FAIL: x\nPASS: 3 fixture files clean (1 SQL files loaded and scanned)"),
                       "a FAIL line was printed")

    def test_each_skip_form_is_detected_red_when_unlisted_green_when_listed(self):
        cases = [
            (OPENCODE, "SKIP: node not found; tests need Node.js", node_out(),
             "node not found; tests need Node.js"),
            (GATE, "  [SKIP] no dash here\n" + GATE_OK, None, "no dash here"),
            (GATE, "  [PASS]   (skipped: running as root)\n" + GATE_OK, None, "running as root"),
            (ANALYZE, "ok   a\nskip real snapshot (set X=1)\n\n1 passed, 0 failed", None, "real snapshot (set X=1)"),
            (PI, None, node_out("✔ a (1ms)\n﹣ npm pack lists files (0.1ms) # npm not installed",
                                tests=2, skipped=1), "npm pack lists files"),
        ]
        for rel, output, node_tail, text in cases:
            with self.subTest(text=text):
                if output is None:
                    output = node_tail
                elif node_tail:
                    output = output + "\n" + node_tail
                self.assertRed(self.one(rel, output), f"skip not in ci/skips.txt: {text!r}")
                self.assertGreen(self.one(rel, output, skips=f"skip {rel} {text}\n"))

    def test_listed_skip_that_does_not_happen_is_red(self):
        self.assertRed(self.one(GATE, GATE_OK, skips=f"skip {GATE} running as root\n"),
                       "skip listed in ci/skips.txt did not happen: 'running as root'")

    def test_skip_counts_as_a_multiset(self):
        out = "  [SKIP] x\n  [SKIP] x\n" + GATE_OK
        self.assertRed(self.one(GATE, out, skips=f"skip {GATE} x\n"), "2 times, listed 1")
        self.assertGreen(self.one(GATE, out, skips=f"skip {GATE} x\nskip {GATE} x\n"))

    def test_passing_test_whose_name_contains_skipped_is_not_a_skip(self):
        self.assertGreen(self.one(GATE, "  [PASS] fenced lines are skipped\n" + GATE_OK))
        self.assertGreen(self.one(ANALYZE, "ok   a .zst rollout skipped with a note\n\n1 passed, 0 failed"))
        self.assertGreen(self.one(PI, node_out("✔ rows are skipped when empty (1ms)")))

    def test_skip_like_line_of_unknown_form_is_red_unless_listed_as_not_a_skip(self):
        out = "Test 4: a file with no timestamps is skipped\n  [PASS] x\nAll tests passed"
        self.assertRed(self.one(TIMELINE, out), "looks like a skip and is not a known form")
        self.assertGreen(self.one(TIMELINE, out, skips=f"not-a-skip {TIMELINE} "
                                                       "Test 4: a file with no timestamps is skipped\n"))
        # A pass mark of another suite's form is not a pass mark here.
        self.assertRed(self.one(GATE, "ok   a skipped thing\n" + GATE_OK), "looks like a skip")
        self.assertRed(self.one(GATE, "# SKIP tap style\n" + GATE_OK), "looks like a skip")
        # A pass mark whose text opens with "(skip" in another wording is not a pass mark either.
        self.assertRed(self.one(GATE, "  [PASS] (skipping: no tool)\n" + GATE_OK), "looks like a skip")

    def test_not_a_skip_listed_but_not_printed_is_red(self):
        self.assertRed(self.one(GATE, GATE_OK, skips=f"not-a-skip {GATE} Section: skipped rows\n"),
                       "not-a-skip line listed in ci/skips.txt not printed")

    def test_node_summaries(self):
        self.assertGreen(self.one(PI, node_out()))
        for kw, needle in [({"skipped": 1, "tests": 2}, "skipped 1 but 0 skip mark"),
                           ({"todo": 1, "tests": 2}, "todo 1"),
                           ({"cancelled": 1, "tests": 2}, "cancelled 1"),
                           ({"fail": 1, "tests": 2}, "fail 1"),
                           ({"pass_": 0}, "pass 0")]:
            with self.subTest(kw=kw):
                self.assertRed(self.one(PI, node_out(**kw)), needle)

    def test_node_summary_missing_or_not_last_is_red(self):
        self.assertRed(self.one(PI, "✔ a (1ms)\n"), "node's test summary not found")
        self.assertRed(self.one(PI, node_out() + "\nafter"), "not the end of the output")
        self.assertRed(self.one(PI, node_out().replace("ℹ fail 0\n", "")), "(fail)")
        self.assertRed(self.one(PI, "✖ a (1ms)\n" + node_out()), "failing test mark")

    def test_undecodable_byte_and_ansi_wrapped_skip_marker(self):
        out = (b"\xff\xfe garbage \x80\n\x1b[33m  [SKIP] coloured skip\x1b[0m\n"
               b"\x1b[32m  [PASS] one\x1b[0m\n\x1b[1mAll approval-gate tests passed.\x1b[0m\n")
        rc, text = self.one(GATE, out)
        self.assertEqual(rc, 1, text)
        self.assertIn("skip not in ci/skips.txt: 'coloured skip'", text)
        self.assertNotIn("Traceback", text)
        self.assertGreen(self.one(GATE, out, skips=f"skip {GATE} coloured skip\n"))

    def test_bad_utf8_inside_a_skip_marker_is_still_seen(self):
        self.assertRed(self.one(GATE, b"  [SKIP] bad \xff byte\n" + GATE_OK.encode()), "skip not in")

    def test_analyze_real_does_not_reach_a_suite(self):
        r = Repo(self)
        r.write("ci/citool.py", (HERE / "citool.py").read_bytes())
        r.write(GATE, 'if [ -n "${ANALYZE_REAL+set}" ]; then echo "  [FAIL] ANALYZE_REAL is set"; exit 1; fi\n'
                      'echo "  [PASS] ANALYZE_REAL unset"\necho "All approval-gate tests passed."\n')
        r.lists(f"offline-gate {GATE}\n")
        env = dict(os.environ, ANALYZE_REAL="1")
        p = subprocess.run([sys.executable, str(r.root / "ci/citool.py"), "suites", "offline-gate"],
                           cwd="/", env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("[PASS] ANALYZE_REAL unset", p.stdout)


class ListsAgainstDisk(unittest.TestCase):
    def setUp(self):
        self.r = Repo(self)
        self.r.suite(GATE, GATE_OK)
        self.r.suite(POLLUTER, "  [PASS] x\nAll tests passed")

    def red_and_nothing_ran(self, needle, job="offline-rest"):
        rc, out = run(self.r.root, "suites", job)
        self.assertNotEqual(rc, 0, out)
        self.assertIn(needle, out)
        self.assertNotIn("Traceback", out)
        self.assertEqual(self.r.ran_suites(), [], out)
        self.assertNotIn("ok:", out)

    def test_baseline_is_green(self):
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER}\n")
        rc, out = run(self.r.root, "suites", "offline-rest")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.r.ran_suites(), [POLLUTER])

    def test_unlisted_entry_point(self):
        self.r.lists(f"offline-rest {POLLUTER}\n")
        self.red_and_nothing_ran(f"{GATE}: an entry point on disk that no job in ci/suites.txt lists")

    def test_unlisted_run_sh_entry_point(self):
        self.r.suite("tests/new/run.sh", "x")
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER}\n")
        self.red_and_nothing_ran("tests/new/run.sh: an entry point on disk")

    def test_missing_file(self):
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER}\noffline-rest tests/pi/run.sh\n")
        self.red_and_nothing_ran("tests/pi/run.sh: listed in ci/suites.txt but no such file")

    def test_duplicate_in_one_job_and_across_jobs(self):
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER}\noffline-rest {POLLUTER}\n")
        self.red_and_nothing_ran(f"{POLLUTER} is listed twice")
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER}\noffline-gate {POLLUTER}\n")
        self.red_and_nothing_ran(f"{POLLUTER} is listed twice")

    def test_job_with_no_suites(self):
        self.r.lists(f"offline-rest {GATE}\noffline-rest {POLLUTER}\n")
        self.red_and_nothing_ran("job 'offline-gate' has no suite", job="offline-gate")

    def test_empty_suites_file(self):
        self.r.write(GATE, "x")  # still on disk, but the empty list must say so itself
        self.r.lists("# nothing here\n\n")
        self.red_and_nothing_ran("ci/suites.txt: lists no suite")
        shutil.rmtree(self.r.root / "tests")
        self.red_and_nothing_ran("ci/suites.txt: lists no suite")

    def test_listed_file_that_is_not_an_entry_point(self):
        self.r.suite("tests/evals/run-eval.sh", "x")
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER}\noffline-rest tests/evals/run-eval.sh\n")
        self.red_and_nothing_ran("tests/evals/run-eval.sh: listed in ci/suites.txt but not an entry point")

    def test_suite_without_a_known_form(self):
        self.r.suite("tests/new/test-new.sh", "x")
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER}\noffline-rest tests/new/test-new.sh\n")
        self.red_and_nothing_ran("tests/new/test-new.sh: no output form known")

    def test_malformed_line(self):
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER} extra\n")
        self.red_and_nothing_ran("ci/suites.txt:2: expected `<job id> <entry point>`")

    def test_missing_lists(self):
        self.red_and_nothing_ran("FAIL: ci/suites.txt: missing")
        self.r.write("ci/suites.txt", f"offline-gate {GATE}\noffline-rest {POLLUTER}\n")
        self.red_and_nothing_ran("FAIL: ci/skips.txt: missing")

    def test_bad_skips_lines(self):
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER}\n", "skip tests/nope.sh x\n")
        self.red_and_nothing_ran("tests/nope.sh is not a suite in ci/suites.txt")
        self.r.lists(f"offline-gate {GATE}\noffline-rest {POLLUTER}\n", f"skipped {POLLUTER} x\n")
        self.red_and_nothing_ran("ci/skips.txt:1: expected")

    def test_lists_not_utf8(self):
        self.r.write("ci/suites.txt", b"offline-rest \xff\n")
        self.red_and_nothing_ran("ci/suites.txt: not UTF-8")


class CommittedLists(unittest.TestCase):
    def rows(self):
        return citool.load_suites(ROOT, citool.FORMS)

    def test_suites_txt_names_exactly_the_entry_points_on_disk(self):
        self.assertEqual({e for _, e in self.rows()}, citool.entry_points_on_disk(ROOT))

    def test_jobs(self):
        rows = self.rows()
        self.assertEqual([e for j, e in rows if j == "offline-gate"], [GATE])
        rest = [e for j, e in rows if j == "offline-rest"]
        self.assertEqual(len(rest), 10)
        self.assertEqual(set(rest), citool.entry_points_on_disk(ROOT) - {GATE})
        self.assertEqual({j for j, _ in rows}, {"offline-gate", "offline-rest"})

    def test_readme_tests_block_names_the_same_suites(self):
        readme = (ROOT / "README.md").read_text()
        m = re.search(r"^## Tests\n.*?^```\n(.*?)^```", readme, re.S | re.M)
        self.assertIsNotNone(m, "no fenced block under ## Tests in README.md")
        named = re.findall(r"^bash (\S+)", m.group(1), re.M)
        self.assertEqual(len(named), len(set(named)))
        self.assertEqual(set(named), {e for _, e in self.rows()})

    def test_every_form_is_for_a_listed_suite_and_skips_load(self):
        listed = {e for _, e in self.rows()}
        self.assertEqual(set(citool.FORMS), listed)
        skips = citool.load_skips(ROOT, listed)
        self.assertEqual(sum(skips[ANALYZE][0].values()), 1)


class Consistency(unittest.TestCase):
    def make(self, version="1.2.3"):
        r = Repo(self)
        r.write("package.json", json.dumps({"name": "fablepowers", "version": version}))
        r.write(".claude-plugin/plugin.json", json.dumps({"name": "fablepowers", "version": version}))
        r.write(".claude-plugin/marketplace.json", json.dumps(
            {"plugins": [{"name": "other", "version": "9.9.9"}, {"name": "fablepowers", "version": version}]}))
        r.write("CHANGELOG.md", f"# Changelog\n\n## {version} — 2026-01-01\n\n- x\n")
        r.write("scripts/gen-pi-skills.sh", 'mkdir -p "$1/fablepowers-a" "$1/fablepowers-b"\n'
                                            'printf "A\\n" > "$1/fablepowers-a/SKILL.md"\n'
                                            'printf "B\\n" > "$1/fablepowers-b/SKILL.md"\n')
        r.write("pi/skills/fablepowers-a/SKILL.md", "A\n")
        r.write("pi/skills/fablepowers-b/SKILL.md", "B\n")
        return r

    def check(self, r, *needles, ok=0):
        rc, out = run(r.root, "consistency")
        self.assertNotIn("Traceback", out)
        if not needles:
            self.assertEqual(rc, 0, out)
            self.assertEqual(out.count("ok: "), 3, out)
            return out
        self.assertEqual(rc, 1, out)
        for n in needles:
            self.assertIn(n, out)
        self.assertEqual(out.count("ok: "), ok, out)
        return out

    def edit_json(self, r, rel, fn):
        p = r.root / rel
        obj = json.loads(p.read_text())
        fn(obj)
        p.write_text(json.dumps(obj))

    def test_baseline_green_and_writes_nothing_in_the_repo(self):
        r = self.make()
        before = sorted(p.relative_to(r.root).as_posix() for p in r.root.rglob("*"))
        self.check(r)
        self.assertEqual(sorted(p.relative_to(r.root).as_posix() for p in r.root.rglob("*")), before)

    def test_committed_repo_passes(self):
        rc, out = run(ROOT, "consistency")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("ok: "), 3, out)

    def test_each_version_string_differing(self):
        for rel, fn in [("package.json", lambda o: o.update(version="1.2.4")),
                        (".claude-plugin/plugin.json", lambda o: o.update(version="1.2.4")),
                        (".claude-plugin/marketplace.json", lambda o: o["plugins"][1].update(version="1.2.4"))]:
            with self.subTest(rel=rel):
                r = self.make()
                self.edit_json(r, rel, fn)
                self.check(r, "FAIL: version strings: versions differ", "1.2.4",
                           "FAIL: changelog heading: no agreed version", ok=1)

    def test_missing_key_non_string_bad_form(self):
        for rel, fn, needle in [
            ("package.json", lambda o: o.pop("version"), "package.json: no `version` key"),
            (".claude-plugin/plugin.json", lambda o: o.update(version=123), "plugin.json: `version` is not a string"),
            (".claude-plugin/marketplace.json", lambda o: o["plugins"][1].pop("version"),
             "marketplace.json (plugins: fablepowers): no `version` key"),
            (".claude-plugin/marketplace.json", lambda o: o["plugins"][1].update(version=None),
             "is not a string (null)"),
            ("package.json", lambda o: o.update(version="1.2"), "'1.2' is not of the form X.Y.Z"),
            ("package.json", lambda o: o.update(version="1.2.3-rc1"), "is not of the form X.Y.Z"),
        ]:
            with self.subTest(needle=needle):
                r = self.make()
                self.edit_json(r, rel, fn)
                self.check(r, needle, ok=1)

    def test_marketplace_entries(self):
        for plugins, needle in [([{"name": "other", "version": "1.2.3"}], "0 `fablepowers` entries"),
                                ([{"name": "fablepowers", "version": "1.2.3"}] * 2, "2 `fablepowers` entries"),
                                (None, "no `plugins` list")]:
            with self.subTest(needle=needle):
                r = self.make()
                self.edit_json(r, ".claude-plugin/marketplace.json", lambda o: o.update(plugins=plugins))
                self.check(r, "marketplace.json: " + needle, ok=1)

    def test_bad_or_missing_manifest(self):
        r = self.make()
        r.write("package.json", "{not json")
        self.check(r, "package.json: not valid JSON", ok=1)
        (r.root / "package.json").unlink()
        self.check(r, "package.json: missing", ok=1)
        r.write("package.json", b'{"version": "1.2.3\xff"}')
        self.check(r, "package.json: not UTF-8", ok=1)

    def test_changelog_heading(self):
        r = self.make()
        r.write("CHANGELOG.md", "# Changelog\n\nThe 1.2.3 release.\n### 1.2.3\n")
        self.check(r, "CHANGELOG.md: no `## 1.2.3` heading", ok=2)
        r.write("CHANGELOG.md", "## 1.2.3\n")
        self.check(r)
        (r.root / "CHANGELOG.md").unlink()
        self.check(r, "CHANGELOG.md: missing", ok=2)

    def test_longer_version_heading_is_not_a_match(self):
        r = self.make("0.8.1")
        r.write("CHANGELOG.md", "## 0.8.10 — 2026-01-01\n## 0.8.1x\n")
        self.check(r, "no `## 0.8.1` heading", ok=2)

    def test_pi_skills_drift(self):
        for change, needle in [
            (lambda r: r.write("pi/skills/fablepowers-a/SKILL.md", "A changed\n"),
             "pi/skills/fablepowers-a/SKILL.md: differs"),
            (lambda r: (r.root / "pi/skills/fablepowers-b/SKILL.md").unlink(),
             "pi/skills/fablepowers-b/SKILL.md: the generator writes it, it is not committed"),
            (lambda r: r.write("pi/skills/fablepowers-c/SKILL.md", "C\n"),
             "pi/skills/fablepowers-c/SKILL.md: committed, the generator does not write it"),
            (lambda r: r.write("pi/skills/README", "x"), "pi/skills/README: committed"),
            (lambda r: shutil.rmtree(r.root / "pi/skills"), "pi/skills/: missing"),
        ]:
            with self.subTest(needle=needle):
                r = self.make()
                change(r)
                self.check(r, "FAIL: pi/skills: " + needle, ok=2)

    def test_generator_failures(self):
        r = self.make()
        r.write("scripts/gen-pi-skills.sh", 'echo "no description" >&2\nexit 3\n')
        self.check(r, "scripts/gen-pi-skills.sh exited 3: no description", ok=2)
        r.write("scripts/gen-pi-skills.sh", "exit 0\n")
        self.check(r, "scripts/gen-pi-skills.sh wrote no wrapper", ok=2)
        (r.root / "scripts/gen-pi-skills.sh").unlink()
        self.check(r, "scripts/gen-pi-skills.sh exited 127", ok=2)


class Shellcheck(unittest.TestCase):
    def setUp(self):
        self.r = Repo(self)
        subprocess.run(["git", "init", "-q", str(self.r.root)], check=True)
        bin_ = self.r.root.parent / (self.r.root.name + "-bin")
        bin_.mkdir()
        self.addCleanup(shutil.rmtree, bin_, True)
        self.log = bin_ / "args.log"
        (bin_ / "shellcheck").write_text(textwrap.dedent(f"""\
            #!/bin/sh
            if [ "$1" = --version ]; then
              printf 'ShellCheck - shell script analysis tool\\nversion: %s\\nlicense: GPLv3\\n' "$FAKE_VERSION"
              exit 0
            fi
            printf '%s\\n' "$@" > "{self.log}"
            [ -n "$FAKE_FINDINGS" ] && {{ printf '%s\\n' "$FAKE_FINDINGS"; exit 1; }}
            exit "${{FAKE_RC:-0}}"
            """))
        (bin_ / "shellcheck").chmod(0o755)
        self.env = {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "FAKE_VERSION": "0.11.0",
                    "SHELLCHECK_VERSION": "0.11.0", "FAKE_FINDINGS": ""}

    def add(self, rel, text):
        self.r.write(rel, text)
        subprocess.run(["git", "-C", str(self.r.root), "add", rel], check=True)

    def run_sc(self, **env):
        merged = {**self.env, **env}
        with mock.patch.dict(os.environ, {k: v for k, v in merged.items() if v is not None}):
            for k in [k for k, v in merged.items() if v is None]:
                os.environ.pop(k, None)
            return run(self.r.root, "shellcheck")

    def checked(self):
        return self.log.read_text().split("\n")[:-1] if self.log.exists() else None

    def files(self):
        self.add("a.sh", "echo a\n")
        self.add("bin/tool", "#!/usr/bin/env bash\necho t\n")
        self.add("bin/posix", "#!/bin/sh -e\necho p\n")
        self.add("bin/py", "#!/usr/bin/env python3\nprint()\n")
        self.add("bin/zsh", "#!/bin/zsh\necho z\n")
        self.add("README", "sh\n")
        self.r.write("untracked.sh", "echo u\n")

    def test_green_checks_tracked_shell_files_only(self):
        self.files()
        rc, out = self.run_sc()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.checked(), ["-S", "warning", "--", "a.sh", "bin/posix", "bin/tool"])
        self.assertIn("ok: shellcheck found nothing in 3 files", out)

    def test_shebang_only_file_is_included(self):
        self.add("hook", "#!/bin/bash\necho h\n")
        rc, out = self.run_sc()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.checked()[-1], "hook")

    def test_no_shell_files(self):
        self.add("README", "text\n")
        rc, out = self.run_sc()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL: no tracked shell files found", out)
        self.assertIsNone(self.checked())

    def test_version_unset_or_empty(self):
        self.files()
        for env in ({"SHELLCHECK_VERSION": None}, {"SHELLCHECK_VERSION": ""}):
            with self.subTest(env=env):
                rc, out = self.run_sc(**env)
                self.assertEqual(rc, 1, out)
                self.assertIn("FAIL: SHELLCHECK_VERSION is not set", out)
                self.assertIsNone(self.checked())

    def test_version_mismatch(self):
        self.files()
        rc, out = self.run_sc(FAKE_VERSION="0.10.0")
        self.assertEqual(rc, 1, out)
        self.assertIn("shellcheck reports version 0.10.0, SHELLCHECK_VERSION is 0.11.0", out)
        self.assertIsNone(self.checked())

    def test_findings(self):
        self.files()
        rc, out = self.run_sc(FAKE_FINDINGS="a.sh:1:1: warning: SC2034 x appears unused")
        self.assertEqual(rc, 1, out)
        self.assertIn("SC2034", out)
        self.assertIn("FAIL: shellcheck exited 1 with findings", out)

    def test_silent_non_zero_exit(self):
        self.files()
        rc, out = self.run_sc(FAKE_RC="3")
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL: shellcheck exited 3", out)

    def test_shellcheck_missing(self):
        self.files()
        only_git = self.r.root.parent / (self.r.root.name + "-gitonly")
        only_git.mkdir()
        self.addCleanup(shutil.rmtree, only_git, True)
        (only_git / "git").symlink_to(shutil.which("git"))
        rc, out = self.run_sc(PATH=str(only_git))
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL: cannot run shellcheck", out)

    def test_real_repo_list(self):
        files = citool.shell_files(ROOT)
        self.assertIn("hooks/session-start", files)
        self.assertIn("tests/hooks/test-approval-gate.sh", files)
        self.assertGreater(len(files), 20)


class EntryPoint(unittest.TestCase):
    def test_unknown_command_and_bad_arguments(self):
        for argv in (["nope"], ["suites"], ["suites", "a", "b"], ["consistency", "x"], ["shellcheck", "x"]):
            with self.subTest(argv=argv):
                rc, out = run(ROOT, *argv)
                self.assertEqual(rc, 2, out)
                self.assertIn("FAIL: usage", out)
        p = subprocess.run([sys.executable, str(HERE / "citool.py")], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)

    def test_runs_from_any_directory(self):
        p = subprocess.run([sys.executable, str(HERE / "citool.py"), "consistency"], cwd="/",
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
