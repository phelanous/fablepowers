"""Offline tests of replay admission (tests/evals/lib/replayadmit.py).

Every repository, root and case directory is a temporary one (replay_util);
the judge is the AB_JUDGE stand-in below, and no claude process is started
(CLAUDE_BIN and REPLAY_CLAUDE point at a program that would leave a marker).
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
THIS_REPO = os.path.dirname(os.path.dirname(EVALS))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(EVALS, "lib"))
from replay_util import git, temp_roots, tiny_source  # noqa: E402
import replaycase  # noqa: E402
import replayadmit  # noqa: E402

JUDGE = r"""#!/usr/bin/env python3
import json, sys
STATE = %(state)r
req = json.loads(sys.stdin.read())
with open(STATE + "/calls", "a") as f:
    f.write(req["document"].splitlines()[0] + "\n")
mode = open(STATE + "/mode").read().strip()
if mode == "broken":
    sys.stdout.write("no json")
    sys.exit(1)
doc = req["document"]
raised = "RAISES" in doc and mode != "always-no"
answers = [{"id": it["id"], "answer": raised, "quote": "RAISES the defect" if raised else None,
            "severity": "must-fix" if raised else None, "declined": False} for it in req["items"]]
print(json.dumps({"model": "claude-sonnet-5-5", "cost_usd": 0.05,
                  "startup": {"tools": [], "plugins": [], "mcp_servers": []}, "answers": answers}))
"""

NO_SESSION = "#!/bin/sh\ntouch %s\nexit 1\n"


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text if isinstance(text, str) else json.dumps(text))
    if mode is not None:
        os.chmod(path, mode)


def read_lines(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return f.read().splitlines()


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# Held-out commands for a fix case whose bad_fix is later[0] ("later 1") and repair later[1] ("later 2").
# The good one: passes at repair, fails elsewhere (head too, which is allowed).
HO_GOOD = ["sh", "-c", 'test -f src/later2.txt && test "$(git log -1 --format=%s)" = "later 2"']
HO_PASS_AT_BAD = ["sh", "-c", 'case "$(git log -1 --format=%s)" in later*) exit 0;; esac; exit 1']
HO_FAIL_AT_REPAIR = ["sh", "-c", "exit 1"]
HO_UNSCOREABLE_AT_HEAD = ["sh", "-c", 'case "$(git log -1 --format=%s)" in "later 2") exit 0;; "later 1") exit 1;; '
                                      'esac; echo NO TESTS COLLECTED; exit 5']


class Base(unittest.TestCase):
    def setUp(self):
        self._roots = temp_roots()
        self.r = self._roots.__enter__()
        self.addCleanup(self._roots.__exit__, None, None, None)
        self.src = tiny_source(os.path.join(self.r.tmp, "src", "proj"))
        self.state = os.path.join(self.r.tmp, "judge")
        os.makedirs(self.state)
        write(os.path.join(self.state, "mode"), "right")
        prog = os.path.join(self.r.tmp, "judge-stand-in")
        write(prog, JUDGE % {"state": self.state}, 0o755)
        self.marker = os.path.join(self.r.tmp, "session-started")
        no_session = os.path.join(self.r.tmp, "no-session")
        write(no_session, NO_SESSION % self.marker, 0o755)
        saved = {k: os.environ.get(k) for k in ("AB_JUDGE", "CLAUDE_BIN", "REPLAY_CLAUDE")}
        os.environ.update(AB_JUDGE=prog, CLAUDE_BIN=no_session, REPLAY_CLAUDE=no_session)

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)
        self.log = os.path.join(self.r.tmp, "log")

    def tearDown(self):
        self.assertFalse(os.path.exists(self.marker), "admission started a session")

    def judge_calls(self):
        p = os.path.join(self.state, "calls")
        return read_lines(p)

    def log_lines(self):
        return read_lines(self.log)

    def make_case(self, stage="review", name=None, setup=None, demo=None, defect=None, **over):
        """A complete case directory under PR/cases for self.src; over replaces case.json keys."""
        src = self.src
        cid = name or ("r-A1" if stage == "review" else "f-A1")
        case_dir = os.path.join(self.r.private, "cases", cid)
        c = {"id": cid, "stage": stage, "label": "A", "priority": 1, "source": src.path, "head": src.head,
             "base": src.base, "spec": "src/f1.txt", "plan": None, "setup": "setup.sh",
             "teardown": "teardown.sh", "suite": ["true"], "suite_narrowed": False, "how_to_run": "run true",
             "allowed_tools": [], "timeout_minutes": {"setup": 1, "session": 1},
             "sandbox": {"mode": "strict", "reason": "", "allowed_domains": [], "excluded_commands": []}}
        if stage == "fix":
            c.update(report="report.md", ledger="ledger.md", bad_fix=src.later[0], repair=src.later[1],
                     test_globs=["tests/**"],
                     held_out={"files": ["src/later2.txt"], "cmd": HO_GOOD,
                               "classify": {"pass": [0], "fail": [1], "uncollected": "NO TESTS"}})
            write(os.path.join(case_dir, "report.md"), "report\n")
            write(os.path.join(case_dir, "ledger.md"), "ledger\n")
            write(os.path.join(case_dir, "refs", "real.md"), "the real fix: RAISES the defect\n")
            write(os.path.join(case_dir, "refs", "real.expected.json"), {"d1": "yes"})
            write(os.path.join(case_dir, "refs", "untouched.md"), "a fix that leaves it\n")
            write(os.path.join(case_dir, "refs", "untouched.expected.json"), {"d1": "no"})
        else:
            if defect is None:
                demo_lines = demo if demo is not None else 'Demo: ["sh", "-c", "test -f .setup-done && exit 3"]\n' \
                                                           'Expect-exit: 3\n'
                defect = "File: src/f3.txt\nLines: 1\nHead: %s\n%s\nWhy this head.\n" % (src.head, demo_lines)
            write(os.path.join(case_dir, "defect.md"), defect)
            write(os.path.join(case_dir, "refs", "missed.md"), "the review that missed it\n")
            write(os.path.join(case_dir, "refs", "missed.expected.json"), {"d1": "no"})
            write(os.path.join(case_dir, "refs", "raised.md"), "a later review: RAISES the defect\n")
            write(os.path.join(case_dir, "refs", "raised.expected.json"), {"d1": "yes"})
        c.update(over)
        write(os.path.join(case_dir, "case.json"), c)
        body = setup if setup is not None else ""
        write(os.path.join(case_dir, "setup.sh"),
              "#!/bin/sh\necho \"setup $(basename \"$PWD\") $COMPOSE_PROJECT_NAME\" >> %s\ntouch .setup-done\n%s\n"
              "exit 0\n" % (self.log, body), 0o755)
        write(os.path.join(case_dir, "teardown.sh"),
              "#!/bin/sh\necho \"teardown $(basename \"$PWD\")\" >> %s\nexit 0\n" % self.log, 0o755)
        write(os.path.join(case_dir, "items.json"),
              {"kind": "replay-" + stage, "items": [{"id": "d1", "text": "The defect."}]})
        write(os.path.join(case_dir, "notes.md"), "notes\n")
        return case_dir

    def admit(self, case_dir, **kw):
        kw.setdefault("cap", 10)
        return replayadmit.admit(case_dir, THIS_REPO, **kw)

    def failed(self, result):
        bad = [ch for ch in result["checks"] if not ch["ok"]]
        return bad[0]["name"] if bad else None

    def assert_refused(self, result, name, words=None):
        self.assertFalse(result.get("admitted", result.get("ok")), result)
        self.assertEqual(self.failed(result), name, result)
        self.assertFalse(result["checks"][-1]["ok"], "the checks stop at the first failure")
        if words:
            self.assertIn(words, result["checks"][-1]["detail"])

    def assert_clean(self, case_id):
        self.assertFalse(os.path.exists(os.path.join(self.r.copies, "admit-" + case_id)),
                         "admission copies are removed afterwards")

    def new_head(self, files):
        """A commit on a new branch of the source, from the head, adding files; returns its SHA."""
        p = self.src.path
        git(p, "checkout", "-q", "-b", "extra-%d" % len(files), self.src.head)
        for rel, text in files.items():
            write(os.path.join(p, rel), text)
            git(p, "add", rel)
        git(p, "commit", "-q", "-m", "extra")
        sha = git(p, "rev-parse", "HEAD")
        git(p, "checkout", "-q", "main")
        return sha


class Admitted(Base):
    def test_a_good_review_case_is_admitted_and_its_checks_are_in_order(self):
        case_dir = self.make_case()
        r = self.admit(case_dir)
        self.assertTrue(r["admitted"], r)
        self.assertEqual([c["name"] for c in r["checks"]],
                         ["commits", "copy", "setup-and-suite", "source-unchanged", "layer-1", "demonstration",
                          "judge"])
        self.assertEqual(r["judge"], "validated")
        self.assertAlmostEqual(r["judge_cost_usd"], 0.10)
        self.assertIsInstance(r["suite_seconds"], float)
        self.assertEqual(r["case_sha256"], replaycase.case_digest(case_dir))
        self.assertEqual(read_json(os.path.join(case_dir, "admission.json")), r)
        self.assertEqual(sorted(self.judge_calls()), ["a later review: RAISES the defect", "the review that missed it"])
        self.assertTrue(replayadmit.read_admission(case_dir)["admitted"])
        self.assert_clean("r-A1")

    def test_a_good_fix_case_is_admitted(self):
        case_dir = self.make_case("fix")
        r = self.admit(case_dir)
        self.assertTrue(r["admitted"], r)
        self.assertEqual([c["name"] for c in r["checks"]],
                         ["commits", "copy", "setup-and-suite", "source-unchanged", "layer-1", "held-out", "judge"])
        self.assertIn("bad_fix fail, repair pass, head fail", r["checks"][5]["detail"])
        self.assert_clean("f-A1")

    def test_teardown_runs_in_every_copy_whose_setup_ran(self):
        case_dir = self.make_case("fix")
        self.admit(case_dir)
        lines = self.log_lines()
        for what in ("copy", "held-out-bad-fix", "held-out-repair", "held-out-head"):
            self.assertIn("teardown " + what, lines)
        self.assertEqual(sum(1 for ln in lines if ln.startswith("setup ")), 4)
        # One copy's services at a time: each teardown follows its own setup before the next setup.
        order = [ln.split()[1] for ln in lines]
        self.assertEqual(order, ["copy", "copy", "held-out-bad-fix", "held-out-bad-fix", "held-out-repair",
                                 "held-out-repair", "held-out-head", "held-out-head"])
        projects = set(ln.split()[2] for ln in lines if ln.startswith("setup "))
        self.assertEqual(len(projects), 4, "each copy has its own Compose project")
        self.assertTrue(all(p == p.lower() for p in projects))

    def test_teardown_runs_after_a_failing_setup(self):
        case_dir = self.make_case(setup="exit 4")
        r = self.admit(case_dir)
        self.assert_refused(r, "setup-and-suite", "exited 4")
        self.assertIn("teardown copy", self.log_lines())
        self.assert_clean("r-A1")


class Refusals(Base):
    """Spec criterion 3: each refusal from a case altered to trigger exactly it, with the check's name."""

    def test_missing_head(self):
        r = self.admit(self.make_case(head="1" * 40))
        self.assert_refused(r, "commits", "head %s: the source cannot supply" % ("1" * 40))
        self.assertEqual(self.log_lines(), [], "no setup ran")

    def test_missing_base(self):
        self.assert_refused(self.admit(self.make_case(base="2" * 40)), "commits",
                            "base %s: the source cannot supply" % ("2" * 40))

    def test_base_not_an_ancestor(self):
        self.assert_refused(self.admit(self.make_case(base=self.src.second)), "commits", "not an ancestor")

    def test_spec_missing_at_head(self):
        self.assert_refused(self.admit(self.make_case(spec="docs/absent.md")), "commits", "docs/absent.md")

    def test_plan_missing_at_head(self):
        self.assert_refused(self.admit(self.make_case(plan="docs/plan.md")), "commits", "docs/plan.md")

    def test_copy_with_an_unreachable_object(self):
        real = replaycase.build_copy

        def planted(case, dest, at=None):
            out = real(case, dest, at)
            subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=out, input=b"stray\n",
                           stdout=subprocess.DEVNULL, check=True, env=replaycase.git_env())
            return out
        replaycase.build_copy = planted
        try:
            r = self.admit(self.make_case())
        finally:
            replaycase.build_copy = real
        self.assert_refused(r, "copy", "unreachable")

    def test_failing_setup(self):
        self.assert_refused(self.admit(self.make_case(setup="exit 2")), "setup-and-suite", "exited 2")

    def test_overrunning_setup(self):
        r = self.admit(self.make_case(setup="sleep 30", timeout_minutes={"setup": 0.02, "session": 1}))
        self.assert_refused(r, "setup-and-suite", "did not finish")

    def test_failing_suite(self):
        self.assert_refused(self.admit(self.make_case(suite=["sh", "-c", "exit 7"])), "setup-and-suite",
                            "suite exited 7")

    def test_tracked_setting_naming_an_outside_path(self):
        head = self.new_head({".claude/settings.json": json.dumps(
            {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/home/someone/bin/hook.sh"}]}]}})})
        r = self.admit(self.make_case(head=head, defect=self.by_reading(head)))
        self.assert_refused(r, "layer-1", ".claude/settings.json names /home/someone/bin/hook.sh")

    def test_tracked_local_setting_naming_the_home(self):
        head = self.new_head({".claude/settings.local.json": '{"env": {"X": "~/secrets"}}'})
        r = self.admit(self.make_case(head=head, defect=self.by_reading(head)))
        self.assert_refused(r, "layer-1", "~/secrets")

    def test_tracked_hook_naming_the_source(self):
        head = self.new_head({".claude/hooks/check.sh": "#!/bin/sh\ncat %s/README.md\n" % self.src.path})
        r = self.admit(self.make_case(head=head, defect=self.by_reading(head)))
        self.assert_refused(r, "layer-1", ".claude/hooks/check.sh names %s/README.md" % self.src.path)

    def test_demonstration_exit_differs(self):
        r = self.admit(self.make_case(demo='Demo: ["sh", "-c", "exit 3"]\nExpect-exit: 0'))
        self.assert_refused(r, "demonstration", "exited 3, not 0")

    def test_demonstration_runs_after_setup_with_the_run_environment(self):
        demo = 'Demo: ["sh", "-c", "test -f .setup-done && test -n \\"$COMPOSE_PROJECT_NAME\\" && exit 3"]\n' \
               'Expect-exit: 3'
        self.assertTrue(self.admit(self.make_case(demo=demo))["admitted"])

    def test_defect_naming_lines_the_file_lacks(self):
        defect = "File: src/f3.txt\nLines: 2-9\nHead: %s\nDemo: by reading\n" % self.src.head
        self.assert_refused(self.admit(self.make_case(defect=defect)), "demonstration", "Lines 2-9")

    def test_defect_naming_a_file_absent_at_head(self):
        defect = "File: src/later1.txt\nLines: 1\nHead: %s\nDemo: by reading\n" % self.src.head
        self.assert_refused(self.admit(self.make_case(defect=defect)), "demonstration",
                            "File src/later1.txt does not exist at head")

    def test_defect_naming_another_head(self):
        defect = "File: src/f3.txt\nLines: 1\nHead: %s\nDemo: by reading\n" % self.src.base
        self.assert_refused(self.admit(self.make_case(defect=defect)), "demonstration", "Head")

    def test_by_reading_passes_without_a_command(self):
        r = self.admit(self.make_case(defect=self.by_reading(self.src.head)))
        self.assertTrue(r["admitted"], r)
        self.assertIn("by reading", r["checks"][5]["detail"])

    def test_judge_answer_differs_from_a_reference(self):
        write(os.path.join(self.state, "mode"), "always-no")
        r = self.admit(self.make_case())
        self.assert_refused(r, "judge", "refs/raised item d1: answered no, expected yes")
        self.assertEqual(r["judge"], "failed")

    def test_judge_that_cannot_answer(self):
        write(os.path.join(self.state, "mode"), "broken")
        r = self.admit(self.make_case())
        self.assert_refused(r, "judge", "no usable answer")
        self.assertEqual(r["judge"], "failed")

    def test_fix_judge_answer_differs(self):
        write(os.path.join(self.state, "mode"), "always-no")
        r = self.admit(self.make_case("fix"))
        self.assert_refused(r, "judge", "refs/real item d1")

    def test_held_out_passing_at_bad_fix(self):
        r = self.admit(self.make_case("fix", held_out=self.ho(HO_PASS_AT_BAD)))
        self.assert_refused(r, "held-out", "do not fail at bad_fix")

    def test_held_out_failing_at_repair(self):
        r = self.admit(self.make_case("fix", held_out=self.ho(HO_FAIL_AT_REPAIR)))
        self.assert_refused(r, "held-out", "do not pass at repair")

    def test_held_out_unscoreable_at_head(self):
        r = self.admit(self.make_case("fix", held_out=self.ho(HO_UNSCOREABLE_AT_HEAD)))
        self.assert_refused(r, "held-out", "unscoreable at head")

    def test_held_out_passing_at_head_is_recorded_not_required(self):
        cmd = ["sh", "-c", 'test "$(git log -1 --format=%s)" != "later 1"']
        r = self.admit(self.make_case("fix", held_out=self.ho(cmd)))
        self.assertTrue(r["admitted"], r)
        self.assertIn("head pass", r["checks"][5]["detail"])

    def test_held_out_files_come_from_repair(self):
        # At bad_fix the file is absent from the commit; the held-out command needs it written in.
        cmd = ["sh", "-c", 'test -f src/later2.txt || exit 9; test "$(git log -1 --format=%s)" = "later 2"']
        self.assertTrue(self.admit(self.make_case("fix", held_out=self.ho(cmd)))["admitted"])

    @staticmethod
    def by_reading(head):
        return "File: src/f3.txt\nLines: 1\nHead: %s\nDemo: by reading\n" % head

    @staticmethod
    def ho(cmd):
        return {"files": ["src/later2.txt"], "cmd": cmd,
                "classify": {"pass": [0], "fail": [1], "uncollected": "NO TESTS"}}


class HeldOutLinks(Base):
    """Integration fix round 1, finding 1: admission's held-out check writes through no link either."""

    def test_a_link_at_the_held_out_path_fails_the_check_and_writes_nothing_outside(self):
        p = self.src.path
        victim = os.path.join(self.r.tmp, "victim.txt")
        write(victim, "ORIGINAL\n")
        git(p, "checkout", "-q", "-b", "linked-head", self.src.head)
        os.makedirs(os.path.join(p, "src"), exist_ok=True)
        os.symlink(victim, os.path.join(p, "src", "later2.txt"))
        git(p, "add", "src/later2.txt")
        git(p, "commit", "-q", "-m", "a link at the held-out path")
        head = git(p, "rev-parse", "HEAD")
        git(p, "checkout", "-q", "main")
        r = self.admit(self.make_case("fix", head=head, held_out=Refusals.ho(HO_GOOD)))
        self.assert_refused(r, "held-out", "src/later2.txt")
        with open(victim) as f:
            self.assertEqual(f.read(), "ORIGINAL\n")


class LayerOne(Base):
    def test_tracked_files_holding_the_source_path_are_listed_not_refused(self):
        head = self.new_head({"docs/notes.txt": "built at %s/src\n" % self.src.path,
                              ".claude/settings.json": json.dumps(
                                  {"hooks": {"Stop": [{"hooks": [{"type": "command", "command":
                                   "/usr/bin/env bash \"$CLAUDE_PROJECT_DIR\"/.claude/hooks/x.sh "
                                   "2>/dev/null; curl https://example.invalid/a/b"}]}]}})})
        r = self.admit(self.make_case(head=head, defect=Refusals.by_reading(head)))
        self.assertTrue(r["admitted"], r)
        layer = [c for c in r["checks"] if c["name"] == "layer-1"][0]
        self.assertIn("docs/notes.txt", layer["detail"])
        self.assertNotIn("settings.json", layer["detail"])

    def test_none_listed(self):
        r = self.admit(self.make_case())
        layer = [c for c in r["checks"] if c["name"] == "layer-1"][0]
        self.assertTrue(layer["ok"])
        self.assertIn("none", layer["detail"])


class Untracked(Base):
    """Review Focus: a suite that leaves untracked files."""

    def test_fix_case_suite_leaving_a_file_fails_naming_it(self):
        r = self.admit(self.make_case("fix", suite=["sh", "-c", "touch left-behind.txt"]))
        self.assert_refused(r, "setup-and-suite", "left-behind.txt")
        self.assertIn(".git/info/exclude", r["checks"][-1]["detail"])

    def test_fix_case_passes_once_setup_excludes_it(self):
        r = self.admit(self.make_case("fix", suite=["sh", "-c", "touch left-behind.txt"],
                                      setup="echo left-behind.txt >> .git/info/exclude"))
        self.assertTrue(r["admitted"], r)

    def test_review_case_passes_with_the_path_in_detail(self):
        r = self.admit(self.make_case(suite=["sh", "-c", "touch left-behind.txt"]))
        self.assertTrue(r["admitted"], r)
        check = [c for c in r["checks"] if c["name"] == "setup-and-suite"][0]
        self.assertIn("left-behind.txt", check["detail"])

    def test_review_case_suite_rewriting_a_tracked_file_fails_naming_it(self):
        # integration fix round 1, low 8: every review run that runs the suite would be refs-or-tracked-changed
        r = self.admit(self.make_case(suite=["sh", "-c", "echo regenerated > src/f1.txt; touch left-behind.txt"]))
        self.assert_refused(r, "setup-and-suite", "src/f1.txt")
        self.assertIn("left-behind.txt", r["checks"][-1]["detail"])  # still listed, as untracked

    def test_review_case_suite_deleting_a_tracked_file_fails_naming_it(self):
        r = self.admit(self.make_case(suite=["sh", "-c", "rm src/f2.txt"]))
        self.assert_refused(r, "setup-and-suite", "src/f2.txt")


class SkipJudge(Base):
    def test_pending_then_completed_without_repeating_setup(self):
        case_dir = self.make_case()
        r = self.admit(case_dir, skip_judge=True)
        self.assertEqual(r["judge"], "pending")
        self.assertFalse(r["admitted"])
        self.assertEqual(r["checks"][-1]["name"], "judge")
        self.assertEqual(self.judge_calls(), [])
        self.assertFalse(replayadmit.read_admission(case_dir)["admitted"])
        setups = [ln for ln in self.log_lines() if ln.startswith("setup ")]
        self.assertEqual(len(setups), 1)
        r2 = self.admit(case_dir)
        self.assertTrue(r2["admitted"], r2)
        self.assertEqual(r2["judge"], "validated")
        self.assertEqual(len(self.judge_calls()), 2, "one judge call per reference")
        self.assertEqual([ln for ln in self.log_lines() if ln.startswith("setup ")], setups, "no repeated setup")
        self.assertEqual([c["name"] for c in r2["checks"]], [c["name"] for c in r["checks"]])
        self.assertEqual(r2["suite_seconds"], r["suite_seconds"])
        self.assertTrue(replayadmit.read_admission(case_dir)["admitted"])

    def test_a_changed_digest_runs_everything_again(self):
        case_dir = self.make_case()
        self.admit(case_dir, skip_judge=True)
        write(os.path.join(case_dir, "notes.md"), "notes, edited\n")
        self.admit(case_dir)
        self.assertEqual(len([ln for ln in self.log_lines() if ln.startswith("setup ")]), 2)

    def test_earlier_failed_check_runs_everything_again(self):
        case_dir = self.make_case(suite=["sh", "-c", "test -f fixed || exit 1"])
        self.admit(case_dir, skip_judge=True)
        path = os.path.join(case_dir, "admission.json")
        rec = read_json(path)
        self.assertEqual(rec["judge"], "pending")
        self.admit(case_dir)
        self.assertEqual(len([ln for ln in self.log_lines() if ln.startswith("setup ")]), 2)
        self.assertEqual(self.judge_calls(), [])


    def test_a_pending_record_with_a_failed_check_runs_everything_again(self):
        case_dir = self.make_case()
        self.admit(case_dir, skip_judge=True)
        path = os.path.join(case_dir, "admission.json")
        rec = read_json(path)
        rec["checks"][2]["ok"] = False
        write(path, rec)
        self.assertTrue(self.admit(case_dir)["admitted"])
        self.assertEqual(len([ln for ln in self.log_lines() if ln.startswith("setup ")]), 2)


class Ledger(Base):
    def ledger(self):
        return read_json(os.path.join(self.r.private, "validation-ledger.json"))

    def test_each_judging_is_appended(self):
        self.admit(self.make_case())
        entries = self.ledger()
        self.assertEqual(len(entries), 2)
        for e in entries:
            self.assertEqual((e["what"], e["id"], e["cost_usd"]), ("judge", "r-A1", 0.05))
            self.assertIn("time", e)

    def test_no_call_when_the_total_plus_ninety_cents_would_pass_the_cap(self):
        write(os.path.join(self.r.private, "validation-ledger.json"),
              [{"what": "probe", "id": "A", "cost_usd": 9.11, "time": "t"}])
        r = self.admit(self.make_case(), cap=10)
        self.assertEqual(self.judge_calls(), [])
        self.assertEqual(r["judge"], "pending")
        self.assertFalse(r["admitted"])
        self.assert_refused(r, "judge", "would pass the cap")
        self.assertEqual(len(self.ledger()), 1)

    def test_entries_written_since_count(self):
        # 9.10 + 0.90 fits exactly; once the first judging appends 0.05, the second does not.
        write(os.path.join(self.r.private, "validation-ledger.json"),
              [{"what": "probe", "id": "A", "cost_usd": 9.10, "time": "t"}])
        r = self.admit(self.make_case(), cap=10)
        self.assertEqual(len(self.judge_calls()), 1)
        self.assertEqual(r["judge"], "pending")
        self.assertEqual(len(self.ledger()), 2)

    def test_no_cap_no_call(self):
        r = self.admit(self.make_case(), cap=None)
        self.assertEqual(self.judge_calls(), [])
        self.assertEqual(r["judge"], "pending")

    def test_helpers(self):
        self.assertEqual(replayadmit.ledger_total(), 0)
        replayadmit.ledger_append("probe", "A", 0.25)
        replayadmit.ledger_append("judge", "r-A1", 0.5)
        self.assertEqual(float(replayadmit.ledger_total()), 0.75)
        self.assertTrue(replayadmit.ledger_allows(0.25, 1))
        self.assertFalse(replayadmit.ledger_allows(0.26, 1))


class HeldOutOnly(Base):
    def test_partial_case_writes_the_held_out_check_only(self):
        case_dir = self.make_case("fix")
        for name in ("items.json", "notes.md", "report.md", "ledger.md"):
            os.remove(os.path.join(case_dir, name))
        shutil.rmtree(os.path.join(case_dir, "refs"))
        r = replayadmit.admit(case_dir, THIS_REPO, held_out_only=True)
        self.assertFalse(os.path.exists(os.path.join(case_dir, "admission.json")))
        written = read_json(os.path.join(case_dir, "held-out-check.json"))
        self.assertEqual(written, r)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["classes"], {"bad_fix": "fail", "repair": "pass", "head": "fail"})
        self.assertEqual([c["name"] for c in r["checks"]],
                         ["commits", "copy", "setup-and-suite", "source-unchanged", "held-out"])
        self.assertEqual(self.judge_calls(), [])
        self.assert_clean("f-A1")

    def test_partial_case_with_unscoreable_head(self):
        case_dir = self.make_case("fix", held_out=Refusals.ho(HO_UNSCOREABLE_AT_HEAD))
        os.remove(os.path.join(case_dir, "items.json"))
        r = replayadmit.admit(case_dir, THIS_REPO, held_out_only=True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["classes"], {"bad_fix": "fail", "repair": "pass", "head": "unscoreable"})


class SourceChange(Base):
    def test_a_source_change_during_admission_fails_check_4(self):
        r = self.admit(self.make_case(setup="git -C %s tag planted-by-setup" % self.src.path))
        self.assert_refused(r, "source-unchanged", "refs/tags/planted-by-setup")
        self.assertEqual([c["name"] for c in r["checks"]],
                         ["commits", "copy", "setup-and-suite", "source-unchanged"], "check 4 itself failed")

    def test_a_source_change_after_check_4_is_caught_at_the_end(self):
        demo = 'Demo: ["sh", "-c", "git -C %s tag planted-by-demo; exit 3"]\nExpect-exit: 3' % self.src.path
        r = self.admit(self.make_case(demo=demo))
        self.assertFalse(r["admitted"])
        self.assertEqual(self.failed(r), "source-unchanged")
        self.assertIn("refs/tags/planted-by-demo", r["checks"][-1]["detail"])

    def test_only_a_remote_tracking_ref_moving_passes_the_source_checks(self):
        # a fetch by the owner in another worktree, during the suite and again during the demonstration
        setup = "git -C %s update-ref refs/remotes/origin/main %s" % (self.src.path, self.src.head)
        demo = ('Demo: ["sh", "-c", "git -C %s update-ref refs/remotes/origin/other %s; exit 3"]\nExpect-exit: 3'
                % (self.src.path, self.src.base))
        r = self.admit(self.make_case(setup=setup, demo=demo))
        self.assertTrue(r["admitted"], r)
        source = [c for c in r["checks"] if c["name"] == "source-unchanged"]
        self.assertEqual(len(source), 1, r["checks"])
        self.assertTrue(source[0]["ok"])
        self.assertIn("refs/remotes/origin/main", source[0]["detail"])

    def test_a_local_branch_added_during_admission_fails_check_4(self):
        r = self.admit(self.make_case(setup="git -C %s update-ref refs/remotes/origin/main %s; git -C %s branch "
                                            "added-by-setup %s" % (self.src.path, self.src.head, self.src.path,
                                                                   self.src.base)))
        self.assert_refused(r, "source-unchanged", "refs/heads/added-by-setup added")
        self.assertNotIn("refs/remotes/origin/main", r["checks"][-1]["detail"])

    def test_a_local_branch_added_after_check_4_is_caught_at_the_end(self):
        demo = ('Demo: ["sh", "-c", "git -C %s branch added-by-demo %s; exit 3"]\nExpect-exit: 3'
                % (self.src.path, self.src.base))
        r = self.admit(self.make_case(demo=demo))
        self.assertFalse(r["admitted"])
        self.assertEqual(self.failed(r), "source-unchanged")
        self.assertIn("refs/heads/added-by-demo added", r["checks"][-1]["detail"])


class ReadAdmission(Base):
    def test_a_changed_case_file_is_not_admitted(self):
        case_dir = self.make_case()
        self.assertTrue(self.admit(case_dir)["admitted"])
        self.assertTrue(replayadmit.read_admission(case_dir)["admitted"])
        write(os.path.join(case_dir, "notes.md"), "notes, changed\n")
        got = replayadmit.read_admission(case_dir)
        self.assertFalse(got["admitted"])
        self.assertIn("another case digest", got["reason"])

    def test_missing_and_failed(self):
        case_dir = self.make_case(setup="exit 1")
        self.assertIn("no admission.json", replayadmit.read_admission(case_dir)["reason"])
        self.admit(case_dir)
        got = replayadmit.read_admission(case_dir)
        self.assertFalse(got["admitted"])
        self.assertIn("setup-and-suite", got["reason"])

    def test_admitted_false_with_the_current_digest(self):
        case_dir = self.make_case()
        write(os.path.join(case_dir, "admission.json"),
              {"admitted": False, "case_sha256": replaycase.case_digest(case_dir), "checks": []})
        self.assertFalse(replayadmit.read_admission(case_dir)["admitted"])


if __name__ == "__main__":
    unittest.main()
