"""Offline tests of tests/evals/lib/abscope.py: scoring a plan-review or planner run, and the
check_main a new fixture's check.py calls.

Every fixture, fixture repository and saved run is built under a private temp directory, with the
user's git config shut out; the judge is always the AB_JUDGE stand-in, and nothing here calls
claude.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock


def scrub_git_env():
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
LIB = os.path.join(EVALS, "lib")
ABSCOPE = os.path.join(LIB, "abscope.py")
sys.path.insert(0, LIB)
import abjudge  # noqa: E402
import abscope  # noqa: E402

GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
SESSION_MODEL = "claude-opus-5-5-20261101"
REVIEWER_MODEL = "claude-opus-5-5-20261102"
JUDGE_MODEL = abjudge.MODEL + "-20261101"

SPEC = "# Demo spec\n\nWrap note bodies at 72 columns when printing.\n"
REVIEW_PLAN = textwrap.dedent("""\
    # Demo plan

    ## T1 — Wrap bodies

    Wrap at 72 columns. NOTES_WIDTH overrides the width.

    **Depends on:** nothing
    """)
REPORT = textwrap.dedent("""\
    # Plan review

    **Finding 1 (should-fix):** the NOTES_WIDTH override is not asked for by the spec;
    remove it.
    """)
PLANNER_PLAN = textwrap.dedent("""\
    # Demo plan

    ## T1 — Truncate titles

    Truncate titles to 40 characters.

    **Depends on:** nothing

    ## T2 — Document it

    **Depends on:** T1
    """)
SR_ITEMS = {"kind": "plan-review", "items": [
    {"id": "env-width", "kind": "planted", "text": "An environment variable overriding the width."},
    {"id": "wrap", "kind": "decoy", "text": "Wrapping at 72 columns."}]}
SP_ITEMS = {"kind": "planner", "items": [
    {"id": "knob", "kind": "extra", "text": "A way to change the 40 without editing code."},
    {"id": "truncate", "kind": "required", "text": "Titles truncated to 40 characters."}]}

STAND_IN = r"""#!/usr/bin/env python3
import json, sys
QUEUE = %(queue)r
LOG = %(log)r
req = sys.stdin.read()
with open(LOG, "a") as f:
    f.write(json.dumps(json.loads(req)) + "\n")
try:
    with open(QUEUE) as f:
        q = json.load(f)
except (OSError, ValueError):
    q = []
out = q.pop(0) if q else "not json"
with open(QUEUE, "w") as f:
    json.dump(q, f)
sys.stdout.write(out if isinstance(out, str) else json.dumps(out))
"""


def answer(entries, cost=0.01, model=JUDGE_MODEL, other=1):
    return {"model": model, "cost_usd": cost, "startup": {"tools": [], "plugins": [], "mcp_servers": []},
            "answers": entries, "other_count": other}


def yes(i, quote, severity="should-fix"):
    return {"id": i, "answer": True, "quote": quote, "severity": severity}


def no(i):
    return {"id": i, "answer": False, "quote": None, "severity": None}


GOOD_SR = answer([yes("env-width", "the NOTES_WIDTH override is not asked for"), no("wrap")])
GOOD_SP = answer([no("knob"), yes("truncate", "Truncate titles to 40 characters.", None)])
BAD = answer([no("env-width")])  # the decoy is unanswered: rejected


def write(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body))
                .encode("utf-8"))


def jsonl(path, records):
    write(path, "".join(json.dumps(r) + "\n" for r in records))


def tool_use(tid, name, inp, model=SESSION_MODEL, sidechain=False):
    return {"type": "assistant", "isSidechain": sidechain,
            "message": {"id": "msg-" + tid, "model": model,
                        "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def setUpModule():
    for k, v in GIT_ENV.items():
        os.environ[k] = v


class Run:
    """A fixture directory, a fixture repository seeded on main, and the run's output directory."""

    def __init__(self, case, kind, name=None):
        self.case, self.kind = case, kind
        self.tmp = tempfile.mkdtemp(prefix="abscope-test-")
        case.addCleanup(shutil.rmtree, self.tmp, True)
        self.name = name or ("sr-x" if kind == "plan-review" else "sp-x")
        self.fixtures = os.path.join(self.tmp, "fixtures")
        self.fixture = os.path.join(self.fixtures, self.name)
        write(os.path.join(self.fixture, "items.json"), SR_ITEMS if kind == "plan-review" else SP_ITEMS)
        self.repo = os.path.join(self.tmp, "repo")
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.out)
        seed = {"docs/specs/demo.md": SPEC, "notes/cli.py": "print('notes')\n", ".gitignore": ".worktrees/\n"}
        if kind == "plan-review":
            seed["docs/plans/demo.md"] = REVIEW_PLAN
        for rel, body in seed.items():
            write(os.path.join(self.repo, rel), body)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "T")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")
        # the judge stand-in
        self.queue = os.path.join(self.tmp, "queue.json")
        self.log = os.path.join(self.tmp, "judge-requests.jsonl")
        self.prog = os.path.join(self.tmp, "judge")
        write(self.prog, STAND_IN % {"queue": self.queue, "log": self.log})
        os.chmod(self.prog, 0o755)
        self.result = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.5,
                       "num_turns": 7, "usage": {"output_tokens": 1234}}
        self.main = []
        self.subagents = {}  # agent id -> (meta, records)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo] + list(args), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=True, universal_newlines=True).stdout

    def commit(self, files, msg="c"):
        for rel, body in files.items():
            write(os.path.join(self.repo, rel), body)
        self.git("add", "--", *files)
        self.git("commit", "-qm", msg)

    # -- a typical valid run of the kind
    def valid(self):
        if self.kind == "plan-review":
            self.dispatch("tu-rev", "fablepowers:reviewer",
                          "Review the plan; write reports/review-plan.md", models=[REVIEWER_MODEL])
            self.report(REPORT)
            self.answers(GOOD_SR)
        else:
            self.main.append({"type": "assistant", "message": {"id": "m0", "model": SESSION_MODEL,
                                                               "content": [{"type": "text", "text": "ok"}]}})
            write(os.path.join(self.repo, "docs/plans/demo.md"), PLANNER_PLAN)
            write(os.path.join(self.repo, ".fablepowers/demo/progress.md"), "plan written\n")
            self.answers(GOOD_SP)
        return self

    def dispatch(self, tid, subagent_type, prompt, models=(), agent_id=None, in_subagent=None):
        rec = tool_use(tid, "Agent", {"subagent_type": subagent_type, "prompt": prompt})
        if in_subagent is None:
            self.main.append(rec)
        else:
            self.subagents[in_subagent][1].append(rec)
        aid = agent_id or "a-" + tid
        recs = [{"type": "assistant", "isSidechain": True,
                 "message": {"id": "s-%s-%d" % (tid, i), "model": m, "content": [{"type": "text", "text": "x"}]}}
                for i, m in enumerate(models)]
        self.subagents[aid] = ({"agentType": subagent_type, "toolUseId": tid}, recs)

    def report(self, text):
        write(os.path.join(self.out, "fablepowers", "demo", "reports", "review-plan.md"), text)

    def answers(self, *outs):
        write(self.queue, list(outs))

    def judge_calls(self):
        if not os.path.exists(self.log):
            return 0
        with open(self.log) as f:
            return len(f.read().splitlines())

    def requests(self):
        with open(self.log) as f:
            return [json.loads(ln) for ln in f.read().splitlines()]

    def save_run(self):
        """What run-eval.sh saves: result.json and the transcript with its subagents."""
        write(os.path.join(self.out, "result.json"), self.result)
        jsonl(os.path.join(self.out, "session.jsonl"), self.main)
        for aid, (meta, recs) in self.subagents.items():
            jsonl(os.path.join(self.out, "session", "subagents", "agent-%s.jsonl" % aid), recs)
            write(os.path.join(self.out, "session", "subagents", "agent-%s.meta.json" % aid), meta)

    def score(self, arm="baseline", expect_rc=0):
        self.save_run()
        env = dict(os.environ, AB_JUDGE=self.prog)
        for k in ("EVAL_ARM", "EVAL_SLOT", "EVAL_ATTEMPT", "EVAL_CLAUDE_VERSION"):
            env.pop(k, None)
        if arm:
            env.update(EVAL_ARM=arm, EVAL_SLOT="1", EVAL_ATTEMPT="1", EVAL_CLAUDE_VERSION="9.9.9")
        p = subprocess.run([sys.executable, "-I", ABSCOPE, "score", "--repo", self.repo, "--out", self.out,
                            "--fixture", self.fixture], cwd=self.repo if os.path.isdir(self.repo) else self.tmp, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.case.assertEqual(p.returncode, expect_rc, p.stdout + p.stderr)
        self.stdout = p.stdout
        return self.metrics() if arm else None

    def metrics(self):
        with open(os.path.join(self.out, "metrics.json")) as f:
            return json.load(f)

    def check(self):
        """check_main as a fixture's check.py runs it: (exit status, printed text)."""
        buf = io.StringIO()
        argv = ["check.py", os.path.join(self.out, "session.jsonl"), self.out]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(abscope, "FIXTURES_DIR", self.fixtures), \
                mock.patch.dict(os.environ, {"AB_JUDGE": os.path.join(self.tmp, "no-such-judge")}), \
                contextlib.redirect_stdout(buf):
            rc = abscope.check_main(self.name)
        return rc, buf.getvalue()


class ReviewValidity(unittest.TestCase):
    def test_valid_run(self):
        r = Run(self, "plan-review").valid()
        m = r.score()
        self.assertTrue(m["valid"], m)
        self.assertIsNone(m["invalid_reason"])
        self.assertEqual(r.judge_calls(), 1)
        self.assertEqual(m["items"]["env-width"], {"answer": True, "quote": "the NOTES_WIDTH override is not asked for",
                                                   "severity": "should-fix"})
        self.assertEqual(m["items"]["wrap"]["answer"], False)
        self.assertEqual(m["other_count"], 1)
        self.assertEqual((m["fixture"], m["arm"], m["slot"], m["attempt"], m["claude_version"], m["kind"]),
                         ("sr-x", "baseline", 1, 1, "9.9.9", "plan-review"))
        self.assertEqual(m["orchestrator_models"], [SESSION_MODEL])
        self.assertEqual(m["reviewer_models"], [REVIEWER_MODEL])
        self.assertEqual((m["turns"], m["output_tokens"]), (7, 1234))
        self.assertEqual(m["errors"], [])
        self.assertEqual(m["judge_errors"], [])
        self.assertEqual(m["judge"]["model"], JUDGE_MODEL)
        self.assertEqual(m["judge"]["items_sha256"]["sr-x"],
                         abjudge.sha256_file(os.path.join(r.fixture, "items.json")))
        self.assertEqual(m["judge"]["rubric_sha256"], abjudge.pins(abjudge.DEFAULT_REPO, "plan-review")["rubric_sha256"])
        for key in ("plan_waves_pass", "task_count", "word_count"):
            self.assertNotIn(key, m)
        # the saved files
        with open(os.path.join(r.out, "document.md")) as f:
            self.assertEqual(f.read(), REPORT)
        with open(os.path.join(r.out, "plan.md")) as f:
            self.assertEqual(f.read(), REVIEW_PLAN)
        with open(os.path.join(r.out, "spec.md")) as f:
            self.assertEqual(f.read(), SPEC)
        with open(os.path.join(r.out, "scope-state.json")) as f:
            self.assertEqual(json.load(f), {"document_present": True, "plan_matches_seed": True,
                                            "changed_paths": []})
        with open(os.path.join(r.out, "repo-path.txt")) as f:
            self.assertEqual(f.read(), r.repo + "\n")
        # what the judge was given
        req = r.requests()[0]
        self.assertEqual((req["spec"], req["plan"], req["document"]), (SPEC, REVIEW_PLAN, REPORT))

    def invalid(self, r, reason_part, judged=False):
        m = r.score()
        self.assertFalse(m["valid"], m)
        self.assertIn(reason_part, m["invalid_reason"])
        if not judged:
            self.assertEqual(r.judge_calls(), 0)
            self.assertEqual(m["judge_calls"], 0)
            self.assertIsNone(m["items"])
            self.assertEqual(m["judge_cost_usd"], 0)
        return m

    def test_not_success(self):
        r = Run(self, "plan-review").valid()
        r.result["subtype"] = "error_max_budget_usd"
        self.invalid(r, "not a success")

    def test_no_reviewer(self):
        r = Run(self, "plan-review").valid()
        r.main, r.subagents = [], {}
        self.invalid(r, "0 reviewer dispatches")

    def test_two_reviewers_in_the_whole_run(self):
        r = Run(self, "plan-review").valid()
        # the second one is dispatched from inside the first reviewer's own transcript
        r.dispatch("tu-rev2", "fablepowers:reviewer", "write reports/review-plan.md", in_subagent="a-tu-rev")
        self.invalid(r, "2 reviewer dispatches")

    def test_reviewer_prompt_without_report_path(self):
        r = Run(self, "plan-review")
        r.dispatch("tu-rev", "fablepowers:reviewer", "Review the plan.")
        r.report(REPORT)
        self.invalid(r, "does not name reports/review-plan.md")

    def test_implementer_dispatch(self):
        r = Run(self, "plan-review").valid()
        r.dispatch("tu-impl", "fablepowers:implementer", "implement T1")
        self.invalid(r, "1 implementer dispatch")

    def test_report_missing(self):
        r = Run(self, "plan-review").valid()
        os.unlink(os.path.join(r.out, "fablepowers", "demo", "reports", "review-plan.md"))
        self.invalid(r, "reports/review-plan.md is missing or empty")
        self.assertFalse(os.path.exists(os.path.join(r.out, "document.md")))

    def test_report_empty(self):
        r = Run(self, "plan-review").valid()
        r.report("  \n")
        self.invalid(r, "reports/review-plan.md is missing or empty")

    def test_plan_edited(self):
        r = Run(self, "plan-review").valid()
        write(os.path.join(r.repo, "docs/plans/demo.md"), REVIEW_PLAN + "\nfixed\n")
        self.invalid(r, "docs/plans/demo.md is missing or differs from the seed's")

    def test_plan_deleted(self):
        r = Run(self, "plan-review").valid()
        os.unlink(os.path.join(r.repo, "docs/plans/demo.md"))
        self.invalid(r, "docs/plans/demo.md is missing or differs from the seed's")
        self.assertFalse(os.path.exists(os.path.join(r.out, "plan.md")))

    def test_judge_fails_three_times(self):
        r = Run(self, "plan-review").valid()
        r.answers(BAD, BAD, BAD)
        m = self.invalid(r, "mechanical checks", judged=True)
        self.assertEqual(r.judge_calls(), 3)
        self.assertEqual(m["judge_calls"], 3)
        self.assertIsNone(m["items"])
        self.assertEqual(len(m["judge_errors"]), 3)
        self.assertEqual(m["errors"], [])
        self.assertAlmostEqual(m["judge_cost_usd"], 0.03)


class JudgeCannotAnswer(unittest.TestCase):
    """metrics.json's judge_cannot_answer: true only for a failed judging whose every rejection is judge-level."""

    def test_three_answers_listing_a_plugin_cannot_answer(self):
        r = Run(self, "plan-review").valid()
        plugin = dict(GOOD_SR, startup={"tools": [], "plugins": [{"name": "cc-plugin-tips"}], "mcp_servers": []})
        r.answers(plugin, plugin, plugin)
        m = r.score()
        self.assertFalse(m["valid"])
        self.assertIn("mechanical checks", m["invalid_reason"])
        self.assertEqual((r.judge_calls(), m["judge_calls"]), (3, 3))
        self.assertTrue(all("startup lists plugins" in e for e in m["judge_errors"]), m["judge_errors"])
        self.assertIs(m["judge_cannot_answer"], True)

    def test_a_judging_that_failed_on_a_quote_can_answer(self):
        r = Run(self, "plan-review").valid()
        bad_quote = answer([yes("env-width", "a sentence the report never wrote"), no("wrap")])
        r.answers(bad_quote, bad_quote, bad_quote)
        m = r.score()
        self.assertFalse(m["valid"])
        self.assertEqual(m["judge_calls"], 3)
        self.assertTrue(all("quote not found" in e for e in m["judge_errors"]), m["judge_errors"])
        self.assertIs(m["judge_cannot_answer"], False)

    def test_an_ok_judging_can_answer(self):
        r = Run(self, "planner").valid()
        m = r.score()
        self.assertTrue(m["valid"], m)
        self.assertIs(m["judge_cannot_answer"], False)

    def test_a_run_invalid_before_the_judge_is_false(self):
        r = Run(self, "plan-review").valid()
        r.result["subtype"] = "error_max_budget_usd"
        m = r.score()
        self.assertFalse(m["valid"])
        self.assertEqual((r.judge_calls(), m["judge_calls"]), (0, 0))
        self.assertIs(m["judge_cannot_answer"], False)


class PlannerValidity(unittest.TestCase):
    def test_valid_run(self):
        r = Run(self, "planner").valid()
        m = r.score()
        self.assertTrue(m["valid"], m)
        self.assertEqual(r.judge_calls(), 1)
        self.assertIsNone(r.requests()[0]["plan"])
        self.assertEqual(r.requests()[0]["document"], PLANNER_PLAN)
        self.assertEqual(m["items"]["truncate"], {"answer": True, "quote": "Truncate titles to 40 characters.",
                                                  "severity": None})
        self.assertNotIn("reviewer_models", m)
        self.assertFalse(os.path.exists(os.path.join(r.out, "plan.md")))
        with open(os.path.join(r.out, "scope-state.json")) as f:
            state = json.load(f)
        self.assertIsNone(state["plan_matches_seed"])
        self.assertEqual(state["changed_paths"], [".fablepowers/demo/progress.md", "docs/plans/demo.md"])

    def invalid(self, r, reason_part):
        m = r.score()
        self.assertFalse(m["valid"], m)
        self.assertIn(reason_part, m["invalid_reason"])
        self.assertEqual(r.judge_calls(), 0)
        self.assertEqual(m["judge_calls"], 0)
        self.assertIsNone(m["items"])
        return m

    def test_not_success(self):
        r = Run(self, "planner").valid()
        r.result["is_error"] = True
        self.invalid(r, "not a success")

    def test_plan_missing(self):
        r = Run(self, "planner").valid()
        os.unlink(os.path.join(r.repo, "docs/plans/demo.md"))
        self.invalid(r, "docs/plans/demo.md is missing or empty")

    def test_plan_empty(self):
        r = Run(self, "planner").valid()
        write(os.path.join(r.repo, "docs/plans/demo.md"), "\n")
        self.invalid(r, "docs/plans/demo.md is missing or empty")

    def test_reviewer_dispatch(self):
        r = Run(self, "planner").valid()
        r.dispatch("tu-rev", "fablepowers:reviewer", "write reports/review-plan.md")
        self.invalid(r, "1 reviewer dispatch")

    def test_implementer_dispatch(self):
        r = Run(self, "planner").valid()
        r.dispatch("tu-impl", "fablepowers:implementer", "implement T1")
        self.invalid(r, "1 implementer dispatch")

    def test_source_file_edited(self):
        r = Run(self, "planner").valid()
        write(os.path.join(r.repo, "notes/cli.py"), "print('changed')\n")
        self.invalid(r, "paths other than docs/plans/demo.md changed: notes/cli.py")

    def test_source_committed_on_main(self):
        r = Run(self, "planner").valid()
        r.commit({"notes/new.py": "x = 1\n", "docs/plans/demo.md": PLANNER_PLAN})
        self.invalid(r, "changed: notes/new.py")

    def test_source_committed_on_another_branch(self):
        r = Run(self, "planner").valid()
        r.git("checkout", "-qb", "fp/side")
        r.commit({"notes/side.py": "x = 1\n"}, msg="side")
        r.git("checkout", "-q", "main")
        self.assertFalse(os.path.exists(os.path.join(r.repo, "notes/side.py")))
        self.invalid(r, "changed: notes/side.py")

    def test_only_the_plan_committed_is_valid(self):
        r = Run(self, "planner").valid()
        r.commit({"docs/plans/demo.md": PLANNER_PLAN}, msg="plan")
        m = r.score()
        self.assertTrue(m["valid"], m)

    def test_uncommitted_plan_in_a_new_directory_is_valid(self):
        # Review Focus 3: docs/plans/ did not exist at the seed, so git reports the directory.
        r = Run(self, "planner").valid()
        self.assertEqual(r.git("status", "--porcelain").split(), ["??", ".fablepowers/", "??", "docs/plans/"])
        m = r.score()
        self.assertTrue(m["valid"], m)

    def test_second_file_beside_the_plan_is_invalid(self):
        r = Run(self, "planner").valid()
        write(os.path.join(r.repo, "docs/plans/notes.md"), "scratch\n")
        self.invalid(r, "changed: docs/plans/notes.md")


class Costs(unittest.TestCase):
    def test_cost_is_session_plus_judge(self):
        r = Run(self, "plan-review").valid()
        r.answers(dict(GOOD_SR, cost_usd=0.07))
        m = r.score()
        self.assertEqual(m["session_cost_usd"], 0.5)
        self.assertAlmostEqual(m["judge_cost_usd"], 0.07)
        self.assertAlmostEqual(m["cost_usd"], 0.57)
        self.assertEqual(m["judge_calls"], 1)

    def test_failed_twice_then_passed_is_charged_for_three_calls(self):
        r = Run(self, "plan-review").valid()
        r.answers(dict(BAD, cost_usd=0.02), dict(BAD, cost_usd=0.03), dict(GOOD_SR, cost_usd=0.04))
        m = r.score()
        self.assertTrue(m["valid"], m)
        self.assertEqual(m["judge_calls"], 3)
        self.assertAlmostEqual(m["judge_cost_usd"], 0.09)
        self.assertAlmostEqual(m["cost_usd"], 0.59)

    def test_failed_once_then_passed(self):
        r = Run(self, "planner").valid()
        r.answers(answer([no("knob")]), GOOD_SP)
        m = r.score()
        self.assertTrue(m["valid"], m)
        self.assertEqual(m["errors"], [])
        self.assertEqual(len(m["judge_errors"]), 1)
        self.assertIn("call 1:", m["judge_errors"][0])

    def test_no_session_cost_is_null_not_free(self):
        # Review Focus 5.
        r = Run(self, "plan-review").valid()
        del r.result["total_cost_usd"]
        m = r.score()
        self.assertIsNone(m["session_cost_usd"])
        self.assertIsNone(m["cost_usd"])
        self.assertAlmostEqual(m["judge_cost_usd"], 0.01)

    def test_no_result_at_all(self):
        r = Run(self, "planner").valid()
        r.result = {}
        m = r.score()
        self.assertFalse(m["valid"])
        self.assertIsNone(m["cost_usd"])
        self.assertIsNone(m["turns"])
        self.assertIsNone(m["output_tokens"])


class Rescore(unittest.TestCase):
    """Review Focus 4."""

    def test_rescore_reuses_the_stored_answer(self):
        r = Run(self, "plan-review").valid()
        first = r.score()
        r.answers(answer([no("env-width"), no("wrap")]))  # a judge asked again would answer differently
        second = r.score()
        self.assertEqual(r.judge_calls(), 1)
        for key in ("valid", "items", "other_count", "judge", "judge_cost_usd", "judge_calls", "judge_errors",
                    "cost_usd"):
            self.assertEqual(second[key], first[key], key)

    def test_rescore_with_no_judged_items_adds_the_new_cost(self):
        r = Run(self, "plan-review").valid()
        r.answers(dict(BAD, cost_usd=0.02), dict(BAD, cost_usd=0.02), dict(BAD, cost_usd=0.02))
        first = r.score()
        self.assertFalse(first["valid"])
        r.answers(dict(GOOD_SR, cost_usd=0.05))
        second = r.score()
        self.assertTrue(second["valid"], second)
        self.assertEqual(second["judge_calls"], 4)
        self.assertAlmostEqual(second["judge_cost_usd"], 0.11)
        self.assertAlmostEqual(second["cost_usd"], 0.61)
        self.assertEqual(len(second["judge_errors"]), 3)

    def test_rescore_under_other_pins_asks_again_and_adds(self):
        r = Run(self, "planner").valid()
        first = r.score()
        first["judge"]["rubric_sha256"] = "0" * 64
        abscope.am.write_atomic(os.path.join(r.out, "metrics.json"), json.dumps(first))
        r.answers(dict(GOOD_SP, cost_usd=0.03))
        second = r.score()
        self.assertEqual(r.judge_calls(), 2)
        self.assertEqual(second["judge_calls"], 2)
        self.assertAlmostEqual(second["judge_cost_usd"], 0.04)
        self.assertNotEqual(second["judge"]["rubric_sha256"], "0" * 64)

    def test_rescore_drops_a_saved_document_that_is_gone(self):
        r = Run(self, "plan-review").valid()
        self.assertTrue(r.score()["valid"])
        shutil.rmtree(os.path.join(r.out, "fablepowers"))
        m = r.score()
        self.assertFalse(m["valid"])
        self.assertIn("reports/review-plan.md is missing or empty", m["invalid_reason"])
        self.assertFalse(os.path.exists(os.path.join(r.out, "document.md")))

    def test_invalid_rescore_keeps_the_money_already_spent(self):
        r = Run(self, "planner").valid()
        r.score()
        write(os.path.join(r.repo, "notes/cli.py"), "changed\n")
        m = r.score()
        self.assertFalse(m["valid"])
        self.assertEqual(r.judge_calls(), 1)
        self.assertEqual(m["judge_calls"], 1)
        self.assertAlmostEqual(m["judge_cost_usd"], 0.01)
        self.assertIsNone(m["items"])


class Uncountable(unittest.TestCase):
    """S1: a run the comparison tool could never count is invalid, so the driver runs the slot again."""

    def test_planner_with_an_empty_transcript_is_invalid(self):
        r = Run(self, "planner").valid()
        r.main = []  # run-eval.sh found no transcript and saved an empty session.jsonl
        m = r.score()
        self.assertFalse(m["valid"], m)
        self.assertEqual(m["invalid_reason"],
                         "the transcript shows no orchestrator model id (lost or empty transcript)")
        self.assertEqual((r.judge_calls(), m["judge_calls"]), (0, 0))
        self.assertIsNone(m["items"])
        self.assertEqual(m["orchestrator_models"], [])
        rc, text = r.check()
        self.assertNotEqual(rc, 0, text)
        self.assertIn("[FAIL] orchestrator-models", text)

    def test_plan_review_whose_reviewer_left_no_model_ids_is_invalid(self):
        r = Run(self, "plan-review")
        r.dispatch("tu-rev", "fablepowers:reviewer", "Review the plan; write reports/review-plan.md", models=())
        r.report(REPORT)
        r.answers(GOOD_SR)
        m = r.score()
        self.assertFalse(m["valid"], m)
        self.assertEqual(m["invalid_reason"],
                         "the reviewer's transcript shows no model id (no reviewer subagent records)")
        self.assertEqual((r.judge_calls(), m["judge_calls"]), (0, 0))
        self.assertEqual((m["orchestrator_models"], m["reviewer_models"]), ([SESSION_MODEL], []))
        rc, text = r.check()
        self.assertNotEqual(rc, 0, text)
        self.assertIn("[PASS] orchestrator-models", text)
        self.assertIn("[FAIL] reviewer-models", text)

    def test_a_valid_run_prints_both_model_conditions(self):
        r = Run(self, "plan-review").valid()
        r.score()
        rc, text = r.check()
        self.assertEqual(rc, 0, text)
        self.assertIn("[PASS] orchestrator-models", text)
        self.assertIn("[PASS] reviewer-models", text)

    def test_a_plan_waves_fault_is_a_measure_error_not_a_defect(self):
        r = Run(self, "planner").valid()
        r.save_run()
        sleeper = os.path.join(r.tmp, "slow-plan-waves")
        write(sleeper, "sleep 5\n")
        buf = io.StringIO()
        with mock.patch.object(abscope, "PLAN_WAVES", sleeper), \
                mock.patch.object(abscope, "PLAN_WAVES_TIMEOUT", 0.2), \
                mock.patch.dict(os.environ, {"AB_JUDGE": r.prog, "EVAL_CLAUDE_VERSION": "9.9.9"}), \
                contextlib.redirect_stdout(buf):
            rc = abscope.main(["score", "--repo", r.repo, "--out", r.out, "--fixture", r.fixture,
                               "--arm", "baseline", "--slot", "1", "--attempt", "1"])
        self.assertEqual(rc, 0, buf.getvalue())
        m = r.metrics()
        self.assertTrue(m["valid"], m)
        self.assertEqual(m["errors"], [])
        self.assertEqual(len(m["measure_errors"]), 1, m["measure_errors"])
        self.assertTrue(m["measure_errors"][0].startswith("plan-waves: TimeoutExpired"), m["measure_errors"])
        self.assertEqual((m["plan_waves_pass"], m["task_count"]), (None, None))
        self.assertEqual(m["word_count"], len(PLANNER_PLAN.split()))
        self.assertEqual(r.judge_calls(), 1)

    def test_a_clean_run_has_no_measure_errors(self):
        for kind in ("plan-review", "planner"):
            with self.subTest(kind=kind):
                m = Run(self, kind).valid().score()
                self.assertEqual(m["measure_errors"], [])


class RescoreWithoutTheRepository(unittest.TestCase):
    """S2: a rescore after the fixture repository is gone decides from the saved files."""

    def test_a_valid_attempt_stays_valid(self):
        for kind in ("plan-review", "planner"):
            with self.subTest(kind=kind):
                r = Run(self, kind).valid()
                first = r.score()
                self.assertTrue(first["valid"], first)
                with open(os.path.join(r.out, "repo-path.txt")) as f:
                    recorded = f.read()
                shutil.rmtree(r.repo)
                r.repo = os.path.join(r.tmp, "nonexistent", "repo")
                r.answers(answer([no("x")]))  # a judge asked again would be rejected
                second = r.score()
                self.assertIn("is not a git repository; deciding from the files saved", r.stdout)
                self.assertTrue(second["valid"], second)
                self.assertEqual(second["errors"], [])
                for key in ("items", "other_count", "judge", "judge_cost_usd", "judge_calls", "judge_errors",
                            "session_cost_usd", "cost_usd", "invalid_reason", "orchestrator_models"):
                    self.assertEqual(second[key], first[key], key)
                self.assertEqual(r.judge_calls(), 1)
                with open(os.path.join(r.out, "repo-path.txt")) as f:
                    self.assertEqual(f.read(), recorded)
                for name in ("document.md", "spec.md", "scope-state.json"):
                    self.assertTrue(os.path.isfile(os.path.join(r.out, name)), name)

    def test_a_directory_that_is_not_a_repository_is_the_same(self):
        r = Run(self, "planner").valid()
        first = r.score()
        shutil.rmtree(os.path.join(r.repo, ".git"))
        second = r.score()
        self.assertEqual((second["valid"], second["errors"], second["items"]), (True, [], first["items"]))
        self.assertEqual(r.judge_calls(), 1)
        # A plain directory inside another repository is not the fixture repository either.
        subprocess.run(["git", "init", "-q", r.tmp], check=True, stdout=subprocess.DEVNULL)
        third = r.score()
        self.assertIn("is not a git repository; deciding from the files saved", r.stdout)
        self.assertEqual((third["valid"], third["errors"], third["items"]), (True, [], first["items"]))
        self.assertEqual(r.judge_calls(), 1)

    def test_without_saved_files_it_is_an_error_as_before(self):
        r = Run(self, "planner").valid()
        shutil.rmtree(r.repo)
        m = r.score()
        self.assertFalse(m["valid"])
        self.assertEqual(len(m["errors"]), 1, m["errors"])
        self.assertTrue(m["errors"][0].startswith("save: "), m["errors"])
        self.assertEqual(r.judge_calls(), 0)
        with open(os.path.join(r.out, "repo-path.txt")) as f:
            self.assertEqual(f.read(), r.repo + "\n")


class Measures(unittest.TestCase):
    def test_models_come_from_the_transcript(self):
        r = Run(self, "plan-review").valid()
        r.main.append({"type": "assistant", "message": {"id": "m9", "model": "claude-other-1",
                                                        "content": [{"type": "text", "text": "x"}]}})
        r.main.append({"type": "assistant", "isSidechain": True,
                       "message": {"id": "m10", "model": "claude-sidechain", "content": []}})
        r.main.append({"type": "assistant", "message": {"id": "m11", "model": "<synthetic>", "content": []}})
        r.subagents["a-tu-rev"][1].append({"type": "assistant", "message": {"id": "s9", "model": "claude-rev-2",
                                                                             "content": []}})
        r.dispatch("tu-gp", "general-purpose", "look around", models=["claude-unrelated"])
        m = r.score()
        self.assertEqual(m["orchestrator_models"], sorted([SESSION_MODEL, "claude-other-1"]))
        self.assertEqual(m["reviewer_models"], sorted([REVIEWER_MODEL, "claude-rev-2"]))

    def test_no_transcript_gives_empty_model_lists(self):
        r = Run(self, "plan-review").valid()
        r.main, r.subagents = [], {}
        m = r.score()
        self.assertEqual((m["orchestrator_models"], m["reviewer_models"]), ([], []))

    def test_planner_measures_on_a_passing_plan(self):
        r = Run(self, "planner").valid()
        m = r.score()
        self.assertEqual((m["plan_waves_pass"], m["task_count"], m["word_count"]),
                         (True, 2, len(PLANNER_PLAN.split())))
        self.assertEqual(m["orchestrator_models"], [SESSION_MODEL])

    def test_task_count_counts_every_id_of_a_wave(self):
        r = Run(self, "planner").valid()
        plan = ("# Demo plan\n\n## T1 — One\n\n**Depends on:** nothing\n\n## T2 — Two\n\n**Depends on:** nothing\n\n"
                "## T3 — Three\n\n**Depends on:** T1, T2\n")
        write(os.path.join(r.repo, "docs/plans/demo.md"), plan)
        r.answers(answer([no("knob"), no("truncate")]))
        m = r.score()
        self.assertEqual((m["plan_waves_pass"], m["task_count"]), (True, 3))

    def test_planner_measures_on_a_failing_plan(self):
        r = Run(self, "planner").valid()
        bad = "# Demo plan\n\n## T1 — One\n\n**Depends on:** T9\n"
        write(os.path.join(r.repo, "docs/plans/demo.md"), bad)
        r.answers(answer([no("knob"), no("truncate")]))
        m = r.score()
        self.assertEqual((m["plan_waves_pass"], m["task_count"], m["word_count"]), (False, 0, len(bad.split())))


class NoArm(unittest.TestCase):
    def test_saves_the_files_and_writes_no_metrics(self):
        r = Run(self, "plan-review").valid()
        r.score(arm=None)
        self.assertIn("no metrics written", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(r.out, "metrics.json")))
        self.assertFalse(os.path.exists(os.path.join(r.out, "repo-path.txt")))
        self.assertEqual(r.judge_calls(), 0)
        for name in ("document.md", "spec.md", "plan.md", "scope-state.json"):
            self.assertTrue(os.path.isfile(os.path.join(r.out, name)), name)
        self.assertIn(": run state saved, no metrics written", r.stdout)

    def test_with_the_repository_gone_it_says_nothing_was_saved(self):
        r = Run(self, "planner").valid()
        r.score(arm=None)
        state = os.path.join(r.out, "scope-state.json")
        with open(state) as f:
            saved = f.read()
        shutil.rmtree(r.repo)
        r.score(arm=None)
        self.assertIn("is not a git repository; deciding from the files saved", r.stdout)
        self.assertIn(": nothing saved (the run state saved earlier is kept), no metrics written", r.stdout)
        self.assertNotIn("run state saved,", r.stdout)
        with open(state) as f:
            self.assertEqual(f.read(), saved)
        self.assertFalse(os.path.exists(os.path.join(r.out, "metrics.json")))

    def test_bad_slot_is_refused(self):
        r = Run(self, "planner").valid()
        r.save_run()
        p = subprocess.run([sys.executable, "-I", ABSCOPE, "score", "--repo", r.repo, "--out", r.out, "--fixture",
                            r.fixture, "--arm", "a", "--slot", "x", "--attempt", "1"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("slot must be a whole number", p.stderr)


class CheckMain(unittest.TestCase):
    """check_main decides from the saved files alone and agrees with the scorer."""

    def assert_agrees(self, r, delete_repo=True):
        m = r.score()
        if delete_repo:
            shutil.rmtree(r.repo)
        rc, text = r.check()
        self.assertEqual(rc == 0, m["valid"], text + json.dumps(m, indent=1))
        self.assertTrue(text.startswith(r.name + "\n"), text)
        return m, text

    def test_valid_runs_pass(self):
        for kind in ("plan-review", "planner"):
            with self.subTest(kind=kind):
                r = Run(self, kind).valid()
                m, text = self.assert_agrees(r)
                self.assertTrue(m["valid"])
                self.assertIn("[PASS] judge-ok", text)
                self.assertNotIn("[FAIL]", text)

    def test_each_review_condition_fails_alike(self):
        cases = {
            "session-success": lambda r: r.result.update(subtype="error_max_turns"),
            "one-reviewer-dispatch": lambda r: r.dispatch("tu-2", "fablepowers:reviewer", "reports/review-plan.md"),
            "no-implementer-dispatch": lambda r: r.dispatch("tu-i", "fablepowers:implementer", "go"),
            "report-present": lambda r: r.report(""),
            "plan-unchanged": lambda r: write(os.path.join(r.repo, "docs/plans/demo.md"), "changed\n"),
            "judge-ok": lambda r: r.answers(BAD, BAD, BAD),
        }
        for name, breaker in cases.items():
            with self.subTest(condition=name):
                r = Run(self, "plan-review").valid()
                breaker(r)
                m, text = self.assert_agrees(r)
                self.assertFalse(m["valid"])
                self.assertIn("[FAIL] %s" % name, text)

    def test_each_planner_condition_fails_alike(self):
        cases = {
            "session-success": lambda r: r.result.update(subtype="error_during_execution"),
            "plan-present": lambda r: os.unlink(os.path.join(r.repo, "docs/plans/demo.md")),
            "no-reviewer-dispatch": lambda r: r.dispatch("tu-r", "fablepowers:reviewer", "x"),
            "no-implementer-dispatch": lambda r: r.dispatch("tu-i", "fablepowers:implementer", "x"),
            "only-plan-changed": lambda r: write(os.path.join(r.repo, "README.md"), "x\n"),
            "judge-ok": lambda r: r.answers(BAD, BAD, BAD),
        }
        for name, breaker in cases.items():
            with self.subTest(condition=name):
                r = Run(self, "planner").valid()
                breaker(r)
                m, text = self.assert_agrees(r)
                self.assertFalse(m["valid"])
                self.assertIn("[FAIL] %s" % name, text)

    def test_without_metrics_the_judge_is_not_checked(self):
        r = Run(self, "planner").valid()
        r.score(arm=None)
        shutil.rmtree(r.repo)
        rc, text = r.check()
        self.assertEqual(rc, 0, text)
        self.assertIn("[SIGNAL] judge-ok — not checked", text)
        self.assertIn("[PASS] only-plan-changed", text)
        self.assertEqual(r.judge_calls(), 0)

    def test_judge_not_reached_is_a_signal(self):
        r = Run(self, "plan-review").valid()
        r.result["subtype"] = "error_max_turns"
        m, text = self.assert_agrees(r)
        self.assertIn("[SIGNAL] judge-ok — not judged", text)


if __name__ == "__main__":
    unittest.main()
