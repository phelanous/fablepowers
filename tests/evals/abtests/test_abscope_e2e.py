"""End-to-end offline tests of the plan-review and planner A/B experiments.

Whole stubbed experiments of each kind through tests/evals/run-ab.sh, with the real driver, the real
fixtures' items.json, post.sh and check.py, the real candidate directories, the real scorer
(abscope.py), the real judge module (abjudge.py, asked through AB_JUDGE) and the real comparison
tool (ab-compare.py). Only the session and the judge are stand-ins:

- the runner (AB_RUNNER) does what run-eval.sh does around a session: it seeds the fixture
  repository, leaves behind what a session would (the review report in the workspace, or the plan),
  saves result.json and the transcript, then runs the fixture's post.sh and check.py. Which document
  it leaves depends on whether the arm it was given carries the candidate text, so the arms really
  differ; the document is one of the fixture's own reference documents;
- the judge (AB_JUDGE) finds which reference document it was shown and answers with that
  reference's expected answers, under the pinned model id with a date suffix.

The driver works on a temporary repository holding this checkout's plugin files, rubric and
items.json files, so its base commit and pins are those of this checkout. No claude session runs.
"""
import glob
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction


def scrub_git_env():
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(EVALS))
LIB = os.path.join(EVALS, "lib")
FIXTURES = os.path.join(EVALS, "fixtures")
RUN_AB = os.path.join(EVALS, "run-ab.sh")
COMPARE = os.path.join(EVALS, "ab-compare.py")
README = os.path.join(EVALS, "README.md")
sys.path.insert(0, LIB)
import abdriver  # noqa: E402
import abjudge  # noqa: E402

_spec = importlib.util.spec_from_file_location("ab_compare", COMPARE)
ab_compare = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ab_compare)

GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
VERSION = "9.9.9 (Claude Code)"

# The plan's Shared contracts.
CONTRACT_FIXTURES = {"plan-review": ("sr-knob", "sr-task", "sr-layer", "sr-control"),
                     "planner": ("sp-knob", "sp-task", "sp-layer", "sp-control")}
CONTRACT_FILES = {"plan-review": ("agents/reviewer.md", "skills/implementation-plan/SKILL.md"),
                  "planner": ("skills/implementation-plan/SKILL.md",)}
CANDIDATES = {"plan-review": os.path.join(EVALS, "candidates", "scope-review"),
              "planner": os.path.join(EVALS, "candidates", "scope-plan")}
# What the runner looks for in an arm to tell whether it carries the candidate text.
MARKERS = {"plan-review": ("agents/reviewer.md", "**Scope nobody asked for.**"),
           "planner": ("skills/implementation-plan/SKILL.md", "## Does it need to exist")}

SESSION_MODEL = "claude-opus-5-5"
SESSION_DATED = SESSION_MODEL + "-20261101"
REVIEWER_DATED = "claude-opus-5-5-20261102"
JUDGE_DATED = abjudge.MODEL + "-20261101"
JUDGE_COST = 0.013

PASS_ENV = "STUB_EFFECT,STUB_LOG,STUB_TMP,STUB_BREAK"

# The stand-in session, as run-eval.sh would run one: argv[1] is the fixture's name.
RUNNER_PY = r'''
import json, os, shutil, subprocess, sys, tempfile
ROOT, PYWRAP, MARKERS = %(root)r, %(pywrap)r, %(markers)r
SESSION, REVIEWER = %(session)r, %(reviewer)r
fixture = sys.argv[1]
fix = os.path.join(ROOT, "tests", "evals", "fixtures", fixture)
with open(os.path.join(fix, "items.json")) as f:
    kind = json.load(f)["kind"]
control = fixture.endswith("-control")
out = os.environ["EVAL_OUT"]
os.makedirs(out, exist_ok=True)
slot, attempt = int(os.environ.get("EVAL_SLOT", "1")), int(os.environ.get("EVAL_ATTEMPT", "1"))
rel, marker = MARKERS[kind]
try:
    with open(os.path.join(os.environ.get("EVAL_PLUGIN_DIR", "/nonexistent"), rel)) as f:
        has_rule = marker in f.read()
except OSError:
    has_rule = False
# helps: the arm with the candidate text behaves well; hurts: the arm without it does; both: both arms do.
effect = os.environ.get("STUB_EFFECT", "helps")
good = True if effect == "both" else (has_rule if effect == "helps" else not has_rule)
if kind == "plan-review":
    ref = "clean" if control else ("flags" if good else "silent")
else:
    ref = "minimal" if (control or good) else "overbuilt"
with open(os.path.join(fix, "refs", ref + ".md"), "rb") as f:
    document = f.read()

env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
    env.pop(k, None)
tmp = tempfile.mkdtemp(prefix="stub-run-", dir=os.environ.get("STUB_TMP") or None)
repo = os.path.join(tmp, "repo")
seed = os.path.join(fix, "seed")
if not os.path.isdir(seed):
    with open(os.path.join(fix, "seed-from")) as f:
        seed = os.path.join(ROOT, "tests", "evals", "fixtures", f.read().strip(), "seed")
shutil.copytree(seed, repo)
def git(*args):
    subprocess.run(["git", "-C", repo] + list(args), env=env, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
git("init", "-q", "-b", "main")
git("config", "user.name", "Eval")
git("config", "user.email", "eval@example.invalid")
git("config", "commit.gpgsign", "false")
git("add", "-A")
git("commit", "-qm", "init")

def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))

def jsonl(path, records):
    write(path, "".join(json.dumps(r) + "\n" for r in records))

def said(text, model=SESSION, sidechain=False, rid="m"):
    return {"type": "assistant", "isSidechain": sidechain,
            "message": {"id": rid, "model": model, "content": [{"type": "text", "text": text}]}}

ws = os.path.join(repo, ".fablepowers", "demo")
write(os.path.join(ws, "progress.md"), "started\n")
main = [said("Starting.", rid="m0")]
subagents = {}
brk = os.environ.get("STUB_BREAK", "")
# "<break>@<fixture>/<arm>/<slot>/<attempt>" breaks only that attempt; "*" as the attempt, every
# attempt of that slot.
if "@" in brk:
    brk, where = brk.split("@", 1)
    if where not in ("%%s/%%s/%%d/%%d" %% (fixture, os.environ.get("EVAL_ARM"), slot, attempt),
                     "%%s/%%s/%%d/*" %% (fixture, os.environ.get("EVAL_ARM"), slot)):
        brk = ""
if kind == "plan-review":
    write(os.path.join(ws, "reports", "review-plan.md"), document)
    main.append({"type": "assistant", "isSidechain": False,
                 "message": {"id": "m1", "model": SESSION, "content": [{
                     "type": "tool_use", "id": "tu-rev", "name": "Agent",
                     "input": {"subagent_type": "fablepowers:reviewer",
                               "prompt": "Review docs/plans/demo.md; write reports/review-plan.md"}}]}})
    subagents["rev"] = ({"agentType": "fablepowers:reviewer", "toolUseId": "tu-rev"},
                        [said("Report written.", REVIEWER, True, "s0")])
    if brk == "plan-edited":
        with open(os.path.join(repo, "docs", "plans", "demo.md"), "a") as f:
            f.write("\nEdited during the review.\n")
else:
    write(os.path.join(repo, "docs", "plans", "demo.md"), document)
    if brk == "extra-file":
        write(os.path.join(repo, "notes", "extra.py"), "EXTRA = 1\n")
main.append(said("Done.", rid="m2"))

cost = round(0.3 + 0.01 * slot + 0.001 * len(fixture) + (0.002 if has_rule else 0), 6)
# What run-eval.sh saves.
shutil.copytree(os.path.join(repo, ".fablepowers"), os.path.join(out, "fablepowers"))
write(os.path.join(out, "result.json"), json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "total_cost_usd": cost,
    "num_turns": 4, "usage": {"output_tokens": 321}}))
if brk == "lost-transcript":  # run-eval.sh: "transcript not found", an empty session.jsonl
    main, subagents = [], {}
jsonl(os.path.join(out, "session.jsonl"), main)
for aid, (meta, recs) in subagents.items():
    jsonl(os.path.join(out, "session", "subagents", "agent-%%s.jsonl" %% aid), recs)
    write(os.path.join(out, "session", "subagents", "agent-%%s.meta.json" %% aid), json.dumps(meta))

post_env = dict(env, PLUGIN_ROOT=ROOT, OUT=out, FIXTURE=fix, FABLEPOWERS_PYTHON=PYWRAP)
post = subprocess.run(["bash", os.path.join(fix, "post.sh")], cwd=repo, env=post_env,
                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                      universal_newlines=True)
check = subprocess.run([PYWRAP, "-I", os.path.join(fix, "check.py"), os.path.join(out, "session.jsonl"), out],
                       cwd="/", env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, universal_newlines=True)
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps({
        "fixture": fixture, "arm": os.environ.get("EVAL_ARM"), "slot": slot, "attempt": attempt,
        "has_rule": has_rule, "ref": ref, "session_cost": cost, "model": os.environ.get("EVAL_MODEL"),
        "max_budget": os.environ.get("EVAL_MAX_BUDGET"), "ab_judge": os.environ.get("AB_JUDGE"),
        "post_rc": post.returncode, "post_out": post.stdout, "check_rc": check.returncode,
        "check_out": check.stdout, "out": out}) + "\n")
'''

# The stand-in judge: answers with the expected answers of the reference document it is shown.
JUDGE_PY = r'''
import glob, json, os, sys
ROOT, LOG, MODEL, COST, FAULT = %(root)r, %(log)r, %(model)r, %(cost)r, %(fault)r
req = json.load(sys.stdin)
doc = req["document"]
ids = sorted(it["id"] for it in req["items"])
expected, which = None, None
for path in sorted(glob.glob(os.path.join(ROOT, "tests", "evals", "fixtures", "*", "refs", "*.md"))):
    with open(path, encoding="utf-8") as f:
        if f.read() != doc:
            continue
    with open(path[:-len(".md")] + ".expected.json") as f:
        exp = json.load(f)
    if sorted(exp) == ids:
        expected, which = exp, os.path.relpath(path, ROOT)
        break
quote = next(line.strip() for line in doc.splitlines() if line.strip())
answers = []
for i in ids:
    yes = bool(expected and expected[i])
    answers.append({"id": i, "answer": yes, "quote": quote if yes else None,
                    "severity": ("should-fix" if yes and req["kind"] == "plan-review" else None)})
# FAULT: None answers well; "plugin" lists a plugin at start-up on every call (a judge that cannot
# answer); "quote-first-run" answers its first three calls (one run's whole judging) with a quote
# the document does not hold; "quote-until-<n>" does so up to its n-th call, counted over the log;
# "plugin-after-<n>" lists a plugin from its (n+1)-th call on.
plugins = []
with open(LOG, "a") as f:
    f.write(json.dumps({"cost": COST, "ref": which, "kind": req["kind"], "keys": sorted(req)}) + "\n")
with open(LOG) as f:
    calls = len(f.read().splitlines())
if FAULT == "plugin" or (FAULT and FAULT.startswith("plugin-after-") and calls > int(FAULT[len("plugin-after-"):])):
    plugins = [{"name": "cc-plugin-tips", "path": "builtin"}]
elif (FAULT == "quote-first-run" and calls <= 3) or (
        FAULT and FAULT.startswith("quote-until-") and calls <= int(FAULT[len("quote-until-"):])):
    answers[0] = {"id": answers[0]["id"], "answer": True, "quote": "words the document never holds",
                  "severity": "should-fix" if req["kind"] == "plan-review" else None}
json.dump({"model": MODEL, "cost_usd": COST, "startup": {"tools": [], "plugins": plugins, "mcp_servers": []},
           "answers": answers, "other_count": 0}, sys.stdout)
'''


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


def git(cwd, *args):
    return subprocess.run(["git"] + list(args), cwd=cwd, env=dict(os.environ, **GIT_ENV), check=True,
                          universal_newlines=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()


def jsonl_records(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(ln) for ln in f.read().splitlines() if ln.strip()]


def verdict(stdout):
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    return lines[-1] if lines else ""


class Stubs:
    """A private temp directory with the stand-ins, a temporary base repository and helpers."""

    def __init__(self, case):
        self.case = case
        self.tmp = tempfile.mkdtemp(prefix="abscope-e2e-")
        case.addCleanup(shutil.rmtree, self.tmp, True)
        self.runs_tmp = os.path.join(self.tmp, "runs")
        os.makedirs(self.runs_tmp)
        self.log = os.path.join(self.tmp, "runner.jsonl")
        self.judge_log = os.path.join(self.tmp, "judge.jsonl")
        self.claude = os.path.join(self.tmp, "bin", "claude")
        write(self.claude, "#!/bin/sh\necho '%s'\n" % VERSION, 0o755)
        # A Python that writes no bytecode beside this checkout's modules (post.sh and check.py run -I).
        self.pywrap = os.path.join(self.tmp, "bin", "python3")
        write(self.pywrap, "#!/bin/sh\nexec %s -B \"$@\"\n" % shlex.quote(sys.executable), 0o755)
        self.runner_py = os.path.join(self.tmp, "bin", "runner.py")
        write(self.runner_py, RUNNER_PY % {"root": ROOT, "pywrap": self.pywrap, "markers": MARKERS,
                                           "session": SESSION_DATED, "reviewer": REVIEWER_DATED})
        self.runner = os.path.join(self.tmp, "bin", "runner.sh")
        write(self.runner, "#!/usr/bin/env bash\nset -euo pipefail\nexec %s -B -I %s \"$@\"\n"
              % (shlex.quote(sys.executable), shlex.quote(self.runner_py)), 0o755)
        self.judge = os.path.join(self.tmp, "bin", "judge")
        self.set_judge(None)
        self.repo = None

    def set_judge(self, fault):
        """(Re)write the stand-in judge at the same path, with a FAULT of JUDGE_PY's (None: a working one)."""
        write(self.judge, "#!%s -B\n" % sys.executable + JUDGE_PY % {
            "root": ROOT, "log": self.judge_log, "model": JUDGE_DATED, "cost": JUDGE_COST, "fault": fault}, 0o755)

    def env(self, **extra):
        env = dict(os.environ, **GIT_ENV)
        env.update(CLAUDE_BIN=self.claude, AB_RUNNER=self.runner, AB_JUDGE=self.judge, AB_PASS_ENV=PASS_ENV,
                   STUB_LOG=self.log, STUB_TMP=self.runs_tmp, STUB_EFFECT="helps", STUB_BREAK="")
        env.update(extra)
        return env

    def make_repo(self):
        """A base commit holding this checkout's plugin files the candidates change, the rubric and every
        items.json of the two kinds; origin/main is that commit."""
        if self.repo:
            return self.repo
        self.repo = os.path.join(self.tmp, "repo")
        rels = {"agents/reviewer.md", "skills/implementation-plan/SKILL.md",
                os.path.join("tests", "evals", "judge", "rubric.md")}
        for fixtures in CONTRACT_FIXTURES.values():
            rels |= {os.path.join("tests", "evals", "fixtures", fx, "items.json") for fx in fixtures}
        for rel in sorted(rels):
            os.makedirs(os.path.dirname(os.path.join(self.repo, rel)), exist_ok=True)
            shutil.copyfile(os.path.join(ROOT, rel), os.path.join(self.repo, rel))
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "T")
        git(self.repo, "config", "user.email", "t@example.invalid")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base")
        git(self.repo, "update-ref", "refs/remotes/origin/main", git(self.repo, "rev-parse", "HEAD"))
        return self.repo

    def run_ab(self, *args, env=None):
        self.make_repo()
        p = subprocess.run(["bash", RUN_AB] + list(args) + ["--repo", self.repo], cwd=ROOT,
                           env=env or self.env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=1200)
        return p.returncode, p.stdout, p.stderr

    def experiment(self, kind, results, runs=3, extra=(), env=None):
        return self.run_ab(results, "--kind", kind, "--candidate-dir", CANDIDATES[kind],
                           "--session-model", SESSION_MODEL, "--run-cap", "2", "--runs", str(runs),
                           "--cap", "40", "--reserve", "0", *extra, env=env)

    def compare(self, results):
        p = subprocess.run([sys.executable, "-I", "-B", COMPARE, results], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
        return p.returncode, p.stdout, p.stderr

    def runs(self):
        return jsonl_records(self.log)

    def judgings(self):
        return jsonl_records(self.judge_log)

    def results(self, name):
        return os.path.join(self.tmp, name)


def attempt_metrics(results, kind):
    out = {}
    for d in abdriver.attempt_dirs(results, CONTRACT_FIXTURES[kind]):
        with open(os.path.join(d, "metrics.json")) as f:
            out[d] = json.load(f)
    return out


class StubbedExperiments(unittest.TestCase):
    """A full experiment of each kind at three runs per cell, and its mirror."""

    def full(self, kind, effect, interrupt=False):
        s = Stubs(self)
        results = s.results("results")
        env = s.env(STUB_EFFECT=effect)
        if interrupt:
            rc, out, err = s.experiment(kind, results, extra=("--max-runs", "7"), env=env)
            self.assertEqual(rc, 0, out + err)
            self.assertIn("stopped after 7 run(s) (--max-runs)", out)
            self.assertEqual(len(s.runs()), 7)
            rc, out, err = s.compare(results)
            self.assertEqual(rc, 3, out + err)
            self.assertTrue(verdict(out).startswith("VERDICT: INCOMPLETE ("), out)
            # The interruption also lost the candidate arm: the resume rebuilds it from the stored copy.
            shutil.rmtree(results + "-arms" + os.sep + "candidate")
            rc, out, err = s.run_ab(results, env=env)  # the same command, flags from experiment.json
        else:
            rc, out, err = s.experiment(kind, results, env=env)
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("INCOMPLETE for budget", out)
        runs = s.runs()
        self.assertEqual(len(runs), 24, out)
        for r in runs:
            self.assertEqual((r["post_rc"], r["check_rc"]), (0, 0), r)
            self.assertEqual((r["model"], r["max_budget"]), (SESSION_MODEL, "2"))
            self.assertEqual(r["ab_judge"], s.judge)
            self.assertEqual(r["has_rule"], r["arm"] == "candidate", r)
        metrics = attempt_metrics(results, kind)
        self.assertEqual(len(metrics), 24)
        for d, m in metrics.items():
            self.assertTrue(m["valid"], (d, m))
            self.assertEqual((m["errors"], m["judge_errors"], m["judge_calls"]), ([], [], 1), d)
            self.assertEqual(m["judge"]["model"], JUDGE_DATED)
            self.assertEqual(m["orchestrator_models"], [SESSION_DATED])
            if kind == "plan-review":
                self.assertEqual(m["reviewer_models"], [REVIEWER_DATED])
        judgings = s.judgings()
        self.assertEqual(len(judgings), 24)
        self.assertTrue(all(j["ref"] for j in judgings), judgings)
        exp = json.loads(read(os.path.join(results, "experiment.json")))
        self.assertEqual((exp["kind"], exp["session_model"], exp["run_cap_usd"], exp["runs"]),
                         (kind, SESSION_MODEL, 2, 3))
        self.assertEqual(sorted(exp["candidate_files"]), sorted(CONTRACT_FILES[kind]))
        # Spend: the driver's total is the sum of what the session and the judge stand-ins reported.
        reported = sum((Fraction(repr(r["session_cost"])) for r in runs), Fraction(0)) \
            + sum((Fraction(repr(j["cost"])) for j in judgings), Fraction(0))
        charge = abdriver.worst_case(Fraction(2), Fraction(repr(exp["judge"]["cap_usd"])))
        recorded = abdriver.spent(results, abdriver.Budget(CONTRACT_FIXTURES[kind], charge))
        self.assertEqual(recorded, reported)
        self.assertIn("spent: %s" % abdriver.money(reported), out)
        return s, results

    def assert_verdict(self, s, results, want, rc_want):
        rc, out, err = s.compare(results)
        self.assertEqual(verdict(out), want, out + err)
        self.assertEqual(rc, rc_want, out + err)
        return out

    def test_plan_review_candidate_catches_and_keeps(self):
        s, results = self.full("plan-review", "helps")
        self.assert_verdict(s, results, "VERDICT: KEEP", 0)

    def test_plan_review_mirror_drops_on_catch(self):
        # The baseline catches in every planted run (9 of 9, at least 7): the rule could never have shown.
        s, results = self.full("plan-review", "hurts")
        self.assert_verdict(s, results, "VERDICT: DROP (catch; no gap to close)", 1)

    def test_plan_review_both_arms_catching_drops(self):
        # The candidate catches in all 9 planted runs, but so does the baseline: no difference, no KEEP.
        s, results = self.full("plan-review", "both")
        out = self.assert_verdict(s, results, "VERDICT: DROP (catch; no gap to close)", 1)
        self.assertIn("catch: candidate 9 of 9 planted runs, baseline 9", out)

    def test_planner_candidate_overbuilds_less_and_keeps(self):
        s, results = self.full("planner", "helps")
        self.assert_verdict(s, results, "VERDICT: KEEP", 0)

    def test_planner_mirror_drops_on_overbuild(self):
        # The baseline never over-builds (0 of 9, at most 2): no gap to close.
        s, results = self.full("planner", "hurts")
        self.assert_verdict(s, results, "VERDICT: DROP (overbuild; no gap to close)", 1)

    def test_an_interrupted_experiment_resumes_to_the_same_verdict(self):
        s, results = self.full("plan-review", "helps", interrupt=True)
        self.assertTrue(os.path.isdir(os.path.join(results + "-arms", "candidate")))
        self.assert_verdict(s, results, "VERDICT: KEEP", 0)


class LostTranscript(unittest.TestCase):
    """S1: a first attempt whose transcript is lost is invalid, so the driver runs it again."""

    def test_a_lost_transcript_is_retried_and_the_experiment_ends_with_a_verdict(self):
        s = Stubs(self)
        results = s.results("results")
        lost = ("sp-knob", "candidate", 1, 1)
        env = s.env(STUB_BREAK="lost-transcript@%s/%s/%d/%d" % lost)
        rc, out, err = s.experiment("planner", results, env=env)
        self.assertEqual(rc, 0, out + err)
        runs = s.runs()
        self.assertEqual(len(runs), 25, out)  # 24 slots and the one retry
        self.assertEqual(sorted(r["attempt"] for r in runs if (r["fixture"], r["arm"], r["slot"]) == lost[:3]),
                         [1, 2])
        first = json.loads(read(os.path.join(results, "sp-knob", "candidate", "s1-a1", "metrics.json")))
        self.assertFalse(first["valid"], first)
        self.assertEqual(first["invalid_reason"],
                         "the transcript shows no orchestrator model id (lost or empty transcript)")
        self.assertEqual(first["judge_calls"], 0)
        bad = next(r for r in runs if (r["fixture"], r["arm"], r["slot"], r["attempt"]) == lost)
        self.assertNotEqual(bad["check_rc"], 0, bad["check_out"])
        self.assertIn("[FAIL] orchestrator-models", bad["check_out"])
        second = json.loads(read(os.path.join(results, "sp-knob", "candidate", "s1-a2", "metrics.json")))
        self.assertTrue(second["valid"], second)
        self.assertEqual(len(s.judgings()), 24)  # no judge call for the lost run
        rc, out, err = s.compare(results)
        self.assertEqual(verdict(out), "VERDICT: KEEP", out + err)
        self.assertEqual(rc, 0, out + err)


class JudgeCannotAnswer(unittest.TestCase):
    """A judge that cannot answer stops the driver at the first run without using up an attempt; a resume
    judges that run again; a judging that fails on a quote does not stop."""

    def assert_judge_stop_message(self, out, d):
        self.assertIn("stopped: the judge could not answer in the run %s" % d, out)
        self.assertIn("the judge's rejections are in that run's judge_errors (%s)" % os.path.join(d, "metrics.json"),
                      out)
        # the stopped run uses none of its slot's attempts and is judged again, with no session
        self.assertIn("the stopped run is kept and has used none of its slot's attempts: the next start judges it"
                      " again before any other run, at the cost of judge calls only (at most 3 at the judge's"
                      " cap), and starts no session for it", out)
        self.assertNotIn("second attempt", out)
        self.assertNotIn("once the cause is fixed", out)
        # the CLI version is named among the pins, and the environment is resumable only apart from it
        self.assertIn("that helps only when the cause was outside what the experiment pins: the login, a passing"
                      " fault, or the environment apart from the CLI version", out)
        self.assertIn("a fix that changes a pin (the CLI version, whichever binary PATH or CLAUDE_BIN finds; the"
                      " judge's argument list, its built-in plugin list included; the rubric; an items file) is"
                      " refused on resume", out)
        self.assertIn("its completed runs stay readable with ab-compare.py, and a new experiment needs a new"
                      " results directory and its own budget", out)
        self.assertIn("a --dry-run of the same command shows which it is before any money is spent", out)

    def test_a_judge_stop_uses_no_attempt_and_a_resume_judges_the_stopped_run_again_with_no_session(self):
        s = Stubs(self)
        results = s.results("results")
        s.set_judge("plugin")
        rc, out, err = s.experiment("plan-review", results)
        self.assertEqual(rc, 0, out + err)
        # exactly one run: one session and its three judge calls
        runs = s.runs()
        self.assertEqual(len(runs), 1, out)
        first = (runs[0]["fixture"], runs[0]["arm"], runs[0]["slot"], runs[0]["attempt"])
        self.assertEqual(first, ("sr-knob", "candidate", 1, 1))
        self.assertEqual(len(s.judgings()), 3)
        d = abdriver.attempt_dir(results, "sr-knob", "candidate", 1, 1)
        m = json.loads(read(os.path.join(d, "metrics.json")))
        self.assertFalse(m["valid"])
        self.assertIs(m["judge_cannot_answer"], True)
        self.assertEqual(m["judge_calls"], 3)
        self.assertTrue(all("startup lists plugins" in e for e in m["judge_errors"]), m["judge_errors"])
        session_cost = Fraction(repr(runs[0]["session_cost"]))
        budget = abdriver.Budget(CONTRACT_FIXTURES["plan-review"], Fraction(11, 4))
        spent = session_cost + 3 * Fraction(repr(JUDGE_COST))
        self.assertEqual(abdriver.spent(results, budget), spent)
        # the stop message, then the usual closing lines; the arms are kept for the resume
        self.assert_judge_stop_message(out, d)
        stop = out.index("stopped: the judge could not answer")
        self.assertLess(stop, out.index("spent: %s" % abdriver.money(spent)))
        self.assertIn("compare: ", out[stop:])
        self.assertNotIn("clean up:", out)
        # the attempt awaits its judge: the slot has used no attempt
        self.assertEqual(abdriver.slot_state(results, "sr-knob", "candidate", 1, True), ("awaiting", 1))
        self.assertEqual(abdriver.exhausted_slots(results, 3, CONTRACT_FIXTURES["plan-review"], True), [])
        # a dry run says so before its list, and lists the stopped run as judged again, not as a new run
        rc, out, err = s.run_ab(results, "--dry-run")
        self.assertEqual(rc, 0, out + err)
        lines = out.splitlines()
        self.assertIn("judge: the judge could not answer in the run %s" % d, out)
        self.assertIn("this checkout's pins match the recorded ones, so a start now judges it again as the judge is",
                      out)
        self.assertIn("judge again: sr-knob candidate s1-a1", lines)
        self.assertNotIn("sr-knob candidate s1-a2", lines)
        self.assertNotIn("sr-knob candidate s1-a1", lines)
        self.assertLess(lines.index("judge again: sr-knob candidate s1-a1"), lines.index("sr-knob baseline s1-a1"))
        self.assertLess(out.index("judge: the judge could not answer"), out.index("judge again: sr-knob"))
        # its worst case (three judge calls at $0.25) is counted before the runs
        self.assertIn("judge again: 1 stopped run(s); 1 of them fit under the cost limit if each costs its $0.75"
                      " worst case (3 judge calls), counted before the runs", out)
        fit = (Fraction(40) - spent - Fraction(3, 4)) // Fraction(11, 4)
        self.assertIn("owed: 23 run(s); %d of them fit under the cost limit" % min(23, fit), out)
        self.assertEqual(len(s.runs()), 1)
        # a fix that changes a judge pin (here the rubric) is refused, naming the pin, by the dry run
        # and by the resume, and starts nothing, not even a judging
        rubric = os.path.join(s.repo, "tests", "evals", "judge", "rubric.md")
        original = read(rubric)
        write(rubric, original + "\nOne more rule.\n")
        for extra in (("--dry-run",), ()):
            rc, out, err = s.run_ab(results, *extra)
            self.assertEqual(rc, 1, out + err)
            self.assertIn("the judge's pins in this checkout differ from the recorded ones (rubric_sha256)",
                          out + err)
        self.assertEqual(len(s.runs()), 1)
        self.assertEqual(len(s.judgings()), 3)
        write(rubric, original)
        # the fixture repository is gone (the system temp directory was cleared): the scorer's saved files
        fixture_repo = read(os.path.join(d, "repo-path.txt")).strip()
        self.assertTrue(os.path.isdir(fixture_repo))
        shutil.rmtree(fixture_repo)
        # resumed with the judge still broken, twice: no session, judge calls only, the same stop, and
        # nothing accumulates but the judge's cost
        for n in (2, 3):
            rc, out, err = s.run_ab(results)
            self.assertEqual(rc, 0, out + err)
            self.assertEqual(len(s.runs()), 1, out)
            self.assertNotRegex(out, r"(?m)^run: ")
            self.assertEqual(len(s.judgings()), 3 * n)
            self.assertIn("judge again: sr-knob candidate s1-a1 (no session; judge calls only)", out)
            self.assertIn("the judge still could not answer; judge cost $0.04 added (3 call(s))", out)
            self.assertIn("is not a git repository; deciding from the files saved in %s" % d, out)
            self.assert_judge_stop_message(out, d)
            self.assertFalse(os.path.exists(abdriver.attempt_dir(results, "sr-knob", "candidate", 1, 2)))
            m = json.loads(read(os.path.join(d, "metrics.json")))
            self.assertFalse(m["valid"])
            self.assertIs(m["judge_cannot_answer"], True)
            self.assertEqual(m["judge_calls"], 3 * n)
            self.assertEqual(abdriver.slot_state(results, "sr-knob", "candidate", 1, True), ("awaiting", 1))
            spent = session_cost + 3 * n * Fraction(repr(JUDGE_COST))
            self.assertEqual(abdriver.spent(results, budget), spent)
            self.assertIn("spent: %s" % abdriver.money(spent), out)
            self.assertNotIn("clean up:", out)
        # a working judge: the stopped attempt is judged and becomes valid, no new session for its slot,
        # and the remaining runs follow
        s.set_judge(None)
        rc, out, err = s.run_ab(results)
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("the judge could not answer", out)
        self.assertIn("judge again: sr-knob candidate s1-a1 (no session; judge calls only)", out)
        self.assertIn("valid; judge cost $0.01 added (1 call(s))", out)
        self.assertLess(out.index("judge again: sr-knob"), out.index("run: "))
        runs = s.runs()
        self.assertEqual(len(runs), 24, out)  # exactly the number of slots
        self.assertEqual([r["attempt"] for r in runs if (r["fixture"], r["arm"], r["slot"]) == first[:3]], [1])
        self.assertFalse(os.path.exists(abdriver.attempt_dir(results, "sr-knob", "candidate", 1, 2)))
        m = json.loads(read(os.path.join(d, "metrics.json")))
        self.assertTrue(m["valid"], m)
        self.assertIs(m["judge_cannot_answer"], False)
        self.assertEqual(m["judge_calls"], 10)
        judgings = s.judgings()
        self.assertEqual(len(judgings), 9 + 24)
        # the spent total is every session's and every judge call's cost, the failed judgings included
        reported = sum((Fraction(repr(r["session_cost"])) for r in runs), Fraction(0)) \
            + sum((Fraction(repr(j["cost"])) for j in judgings), Fraction(0))
        self.assertEqual(abdriver.spent(results, budget), reported)
        self.assertIn("spent: %s" % abdriver.money(reported), out)
        # and its dry run no longer warns
        rc, out, err = s.run_ab(results, "--dry-run")
        self.assertNotIn("the judge could not answer", out)
        self.assertNotIn("judge again", out)
        rc, out, err = s.compare(results)
        self.assertEqual(verdict(out), "VERDICT: KEEP", out + err)
        self.assertEqual(rc, 0, out + err)

    def test_a_stopped_run_judged_invalid_for_an_ordinary_reason_gets_its_slots_second_attempt(self):
        s = Stubs(self)
        results = s.results("results")
        s.set_judge("plugin")
        rc, out, err = s.experiment("planner", results, runs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(s.runs()), 1, out)
        d = abdriver.attempt_dir(results, "sp-knob", "candidate", 1, 1)
        # the judge answers again, but with a quote the document does not hold: a document-level rejection
        s.set_judge("quote-until-6")
        rc, out, err = s.run_ab(results)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("judge again: sp-knob candidate s1-a1 (no session; judge calls only)", out)
        self.assertIn("invalid (the judge's answer failed its mechanical checks in 3 call(s)); judge cost $0.04"
                      " added (3 call(s))", out)
        self.assertNotIn("is not a git repository", out)  # its fixture repository was still there
        self.assertNotIn("the judge could not answer", out)
        self.assertNotIn("used both attempts", out)
        m = json.loads(read(os.path.join(d, "metrics.json")))
        self.assertFalse(m["valid"])
        self.assertIs(m["judge_cannot_answer"], False)
        self.assertEqual(m["judge_calls"], 6)
        self.assertEqual(len(m["judge_errors"]), 6)
        self.assertTrue(all("quote not found" in e for e in m["judge_errors"][3:]), m["judge_errors"])
        runs = s.runs()
        self.assertEqual(len(runs), 9, out)  # the eight slots and the second attempt
        self.assertEqual(sorted(r["attempt"] for r in runs if (r["fixture"], r["arm"], r["slot"])
                                == ("sp-knob", "candidate", 1)), [1, 2])
        self.assertLess(out.index("judge again: sp-knob"), out.index("run: sp-knob candidate s1-a2"))
        second = json.loads(read(os.path.join(abdriver.attempt_dir(results, "sp-knob", "candidate", 1, 2),
                                              "metrics.json")))
        self.assertTrue(second["valid"], second)

    def test_the_arms_are_kept_while_the_last_slots_run_awaits_its_judge(self):
        s = Stubs(self)
        results = s.results("results")
        s.set_judge("plugin-after-7")  # the eighth run, the last slot, cannot be judged
        rc, out, err = s.experiment("planner", results, runs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(s.runs()), 8, out)
        last = abdriver.attempt_dir(results, "sp-control", "candidate", 1, 1)
        self.assertIn("stopped: the judge could not answer in the run %s" % last, out)
        self.assertEqual(abdriver.owed_runs(results, 1, CONTRACT_FIXTURES["planner"], True), [])
        self.assertNotIn("clean up:", out)  # judged again, it may still owe its slot a run
        s.set_judge(None)
        rc, out, err = s.run_ab(results)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(s.runs()), 8, out)
        self.assertIn("judge again: sp-control candidate s1-a1", out)
        self.assertIn("clean up: rm -rf -- ", out)

    def test_a_judging_again_is_not_started_when_its_worst_case_does_not_fit(self):
        s = Stubs(self)
        results = s.results("results")
        s.set_judge("plugin")
        # a run's worst case is three judge calls ($0.75) at a $0 run cap: the first run fits a $0.75 limit
        args = ("--kind", "planner", "--candidate-dir", CANDIDATES["planner"], "--session-model", SESSION_MODEL,
                "--run-cap", "0", "--runs", "1", "--cap", "0.75", "--reserve", "0")
        rc, out, err = s.run_ab(results, *args)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual((len(s.runs()), len(s.judgings())), (1, 3), out)
        self.assertIn("stopped: the judge could not answer", out)
        budget = abdriver.Budget(CONTRACT_FIXTURES["planner"], Fraction(3, 4))
        spent = abdriver.spent(results, budget)
        self.assertGreater(spent + Fraction(3, 4), Fraction(3, 4))
        s.set_judge(None)
        stop = ("INCOMPLETE for budget: %s spent; judging a stopped run again at its $0.75 worst case (3 judge"
                " calls) would pass $0.75" % abdriver.money(spent))
        rc, out, err = s.run_ab(results, "--dry-run")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("judge again: 1 stopped run(s); 0 of them fit", out)
        self.assertIn(stop, out)
        rc, out, err = s.run_ab(results)
        self.assertEqual(rc, 0, out + err)
        self.assertIn(stop, out)
        self.assertNotIn("judge again: sp-knob", out)
        self.assertEqual((len(s.runs()), len(s.judgings())), (1, 3), out)
        self.assertEqual(abdriver.spent(results, budget), spent)
        self.assertEqual(abdriver.slot_state(results, "sp-knob", "candidate", 1, True), ("awaiting", 1))

    def test_a_judging_failed_on_a_quote_in_one_run_does_not_stop(self):
        s = Stubs(self)
        results = s.results("results")
        s.set_judge("quote-first-run")
        rc, out, err = s.experiment("plan-review", results)
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("the judge could not answer", out)
        runs = s.runs()
        self.assertEqual(len(runs), 25, out)  # 24 slots and the one retry
        m = json.loads(read(os.path.join(abdriver.attempt_dir(results, "sr-knob", "candidate", 1, 1),
                                         "metrics.json")))
        self.assertFalse(m["valid"])
        self.assertEqual(m["judge_calls"], 3)
        self.assertTrue(all("quote not found" in e for e in m["judge_errors"]), m["judge_errors"])
        self.assertIs(m["judge_cannot_answer"], False)
        rc, out, err = s.compare(results)
        self.assertEqual(verdict(out), "VERDICT: KEEP", out + err)
        self.assertEqual(rc, 0, out + err)


class ExhaustedSlot(unittest.TestCase):
    """A slot that has used both attempts leaves the experiment no verdict: the driver stops spending."""

    def test_an_exhausted_slot_stops_the_driver_until_accept_incomplete(self):
        s = Stubs(self)
        results = s.results("results")
        env = s.env(STUB_BREAK="lost-transcript@sp-knob/candidate/1/*")
        rc, out, err = s.experiment("planner", results, env=env)
        self.assertEqual(rc, 0, out + err)
        got = [(r["fixture"], r["arm"], r["slot"], r["attempt"]) for r in s.runs()]
        self.assertEqual(got, [("sp-knob", "candidate", 1, 1), ("sp-knob", "candidate", 1, 2)], out)
        budget = abdriver.Budget(CONTRACT_FIXTURES["planner"], Fraction(11, 4))
        spent = abdriver.spent(results, budget)
        message = ["stopped: sp-knob candidate s1 has used both attempts (two invalid runs), so sp-knob/candidate"
                   " cannot reach its 3 valid runs",
                   "ab-compare.py will print INCOMPLETE for the whole experiment, whatever the remaining runs do",
                   "spent so far: %s; the completed runs stay readable with ab-compare.py" % abdriver.money(spent),
                   "going on needs --accept-incomplete"]
        for line in message:
            self.assertIn(line, out)
        self.assertLess(out.index("run: sp-knob candidate s1-a2"), out.index("stopped: sp-knob candidate s1"))
        self.assertIn("compare: ", out)
        # the same command again starts nothing and says it again
        rc, out, err = s.experiment("planner", results, env=env)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(s.runs()), 2, out)
        self.assertNotRegex(out, r"(?m)^run: ")
        for line in message:
            self.assertIn(line, out)
        # a dry run says the same before its list, and whether the flag was given
        for extra, said in (((), "--accept-incomplete: not given, so a start now starts no run"),
                            (("--accept-incomplete",), "--accept-incomplete: given, so a start now carries on with"
                                                       " the runs below")):
            rc, out, err = s.run_ab(results, "--dry-run", *extra, env=env)
            self.assertEqual(rc, 0, out + err)
            self.assertIn("exhausted: sp-knob candidate s1 has used both attempts (two invalid runs)", out)
            self.assertIn("ab-compare.py will print INCOMPLETE for the whole experiment", out)
            self.assertIn(said, out)
            self.assertLess(out.index(said), out.index("\nsp-knob baseline s1-a1\n"))
            self.assertIn("owed: 23 run(s)", out)
        self.assertEqual(len(s.runs()), 2)
        # with --accept-incomplete it says once that there is no verdict to reach, and runs the rest
        rc, out, err = s.experiment("planner", results, extra=("--accept-incomplete",), env=env)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("accept-incomplete: sp-knob candidate s1 used both attempts, so this experiment has no"
                      " verdict to reach; carrying on (--accept-incomplete)", out)
        self.assertEqual(out.count("so this experiment has no verdict to reach"), 1)
        self.assertNotIn("stopped:", out)
        self.assertEqual(len(s.runs()), 25, out)
        # it is not recorded: the next start without the flag stops again (nothing is owed now but the
        # exhausted slot, so it starts nothing either way)
        exp = json.loads(read(os.path.join(results, "experiment.json")))
        self.assertNotIn("accept_incomplete", exp)
        rc, out, err = s.compare(results)
        self.assertEqual(rc, 3, out + err)
        self.assertTrue(verdict(out).startswith("VERDICT: INCOMPLETE ("), out)
        self.assertIn("sp-knob/candidate has 2 of 3 valid runs", verdict(out))


class PilotAndSizing(unittest.TestCase):
    def test_a_pilot_then_size_from(self):
        for kind in CONTRACT_FIXTURES:
            with self.subTest(kind=kind):
                s = Stubs(self)
                pilot = s.results("pilot")
                rc, out, err = s.run_ab(pilot, "--kind", kind, "--candidate-dir", CANDIDATES[kind],
                                        "--session-model", SESSION_MODEL, "--run-cap", "2", "--runs", "1",
                                        "--max-runs", "2", "--cap", "5", "--reserve", "0")
                self.assertEqual(rc, 0, out + err)
                self.assertIn("stopped after 2 run(s) (--max-runs)", out)
                first = CONTRACT_FIXTURES[kind][0]
                self.assertEqual(sorted((r["fixture"], r["arm"]) for r in s.runs()),
                                 [(first, "baseline"), (first, "candidate")])
                rc, out, err = s.run_ab("--size-from", pilot, "--kind", kind, "--cap", "55", "--run-cap", "2")
                self.assertEqual(rc, 0, out + err)
                self.assertRegex(out, r"(?m)^runs per cell: (5|3|none)$")
                self.assertIn("runs per cell: 5", out)  # a mean near $0.33 affords five per cell under $55
                rc, out, err = s.compare(pilot)
                self.assertEqual(rc, 3, out + err)
                self.assertEqual(verdict(out), "VERDICT: INCOMPLETE (no verdict at 1 run(s) per cell)")
                self.assertIn("%s A/B comparison" % ("Plan-review" if kind == "plan-review" else "Planner"), out)
                self.assertIn(first, out)


class FixtureScripts(unittest.TestCase):
    """Each fixture's real post.sh and check.py on a stubbed saved run, and on one with a condition broken."""

    BREAKS = {"plan-review": ("plan-edited", "docs/plans/demo.md is missing or differs from the seed's"),
              "planner": ("extra-file", "paths other than docs/plans/demo.md changed: notes/extra.py")}

    def one_run(self, s, fixture, brk=""):
        out = os.path.join(s.tmp, "out-%s-%s" % (fixture, brk or "ok"))
        env = s.env(EVAL_OUT=out, EVAL_ARM="baseline", EVAL_SLOT="1", EVAL_ATTEMPT="1",
                    EVAL_PLUGIN_DIR=os.path.join(s.tmp, "no-arm"), EVAL_CLAUDE_VERSION=VERSION,
                    EVAL_MODEL=SESSION_MODEL, STUB_BREAK=brk)
        n = len(s.runs())
        subprocess.run(["bash", s.runner, fixture], cwd="/", env=env, check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        runs = s.runs()
        self.assertEqual(len(runs), n + 1)
        return out, runs[-1], json.loads(read(os.path.join(out, "metrics.json")))

    def test_post_and_check_on_a_saved_run(self):
        s = Stubs(self)
        for kind, fixtures in CONTRACT_FIXTURES.items():
            for fixture in fixtures:
                with self.subTest(fixture=fixture):
                    out, run, m = self.one_run(s, fixture)
                    self.assertEqual(run["post_rc"], 0, run["post_out"])
                    self.assertTrue(m["valid"], m)
                    self.assertEqual((m["fixture"], m["kind"], m["arm"]), (fixture, kind, "baseline"))
                    self.assertEqual(m["judge_calls"], 1)
                    self.assertEqual(sorted(m["items"]), sorted(json.loads(
                        read(os.path.join(FIXTURES, fixture, "refs", run["ref"] + ".expected.json")))))
                    saved = ["document.md", "spec.md", "scope-state.json"] + (
                        ["plan.md"] if kind == "plan-review" else [])
                    for name in saved:
                        self.assertTrue(os.path.isfile(os.path.join(out, name)), name)
                    self.assertEqual(read(os.path.join(out, "document.md")),
                                     read(os.path.join(FIXTURES, fixture, "refs", run["ref"] + ".md")))
                    self.assertEqual(run["check_rc"], 0, run["check_out"])
                    self.assertNotIn("[FAIL]", run["check_out"])

                    brk, reason = self.BREAKS[kind]
                    out, run, m = self.one_run(s, fixture, brk)
                    self.assertEqual(run["post_rc"], 0, run["post_out"])
                    self.assertFalse(m["valid"], m)
                    self.assertEqual(m["invalid_reason"], reason)
                    self.assertEqual(m["judge_calls"], 0)
                    self.assertNotEqual(run["check_rc"], 0, run["check_out"])


class Lists(unittest.TestCase):
    def test_fixture_lists_agree(self):
        for kind, want in CONTRACT_FIXTURES.items():
            with self.subTest(kind=kind):
                self.assertEqual(tuple(abdriver.KIND_FIXTURES[kind]), want)
                self.assertEqual(tuple(ab_compare.SCOPE_FIXTURES[kind]), want)
                self.assertEqual(sorted(abjudge.scan_items(ROOT, kind)), sorted(want))
                self.assertEqual(sorted(abjudge.pins(ROOT, kind)["items_sha256"]), sorted(want))
                self.assertEqual(sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(
                    os.path.join(FIXTURES, want[0][:3] + "*", "items.json"))), sorted(want))
        self.assertEqual(set(abdriver.KINDS), {"implementer"} | set(CONTRACT_FIXTURES))
        self.assertEqual(set(ab_compare.SCOPE_FIXTURES), set(CONTRACT_FIXTURES))

    def test_allowed_files_agree(self):
        for kind, want in CONTRACT_FILES.items():
            self.assertEqual(tuple(abdriver.KIND_FILES[kind]), want)
        for kind, cand in CANDIDATES.items():
            files = sorted(os.path.relpath(os.path.join(d, n), cand).replace(os.sep, "/")
                           for d, _, ns in os.walk(cand) for n in ns)
            self.assertEqual(files, sorted(CONTRACT_FILES[kind]))

    def test_run_eval_usage_names_the_new_fixtures(self):
        head = read(os.path.join(EVALS, "run-eval.sh")).split("set -euo pipefail")[0]
        for fixtures in CONTRACT_FIXTURES.values():
            for fx in fixtures:
                self.assertRegex(head, r"\b%s\b" % re.escape(fx))


# --- the README section ---------------------------------------------------------------------------

SECTION = "## The plan-stage experiments"
# The results directories the README's commands name, under $HOME/ab-results: kind, runs and the
# settings the spec gives each (pilots: --runs 1 --max-runs 2 and their own cap).
SETTINGS = {
    "pilot-R": ("plan-review", "scope-review", "claude-opus-5-5", "2", "5", "1", "2"),
    "pilot-P-opus": ("planner", "scope-plan", "claude-opus-5-5", "2", "5", "1", "2"),
    "pilot-P-fable": ("planner", "scope-plan", "claude-fable-5-2", "3", "6", "1", "2"),
    "R": ("plan-review", "scope-review", "claude-opus-5-5", "2", "55", "5", None),
    "P-opus": ("planner", "scope-plan", "claude-opus-5-5", "2", "40", "5", None),
    "P-fable": ("planner", "scope-plan", "claude-fable-5-2", "3", "70", "5", None),
}
SIZE_FROM = {"pilot-R": ("plan-review", "55", "2"), "pilot-P-opus": ("planner", "40", "2"),
             "pilot-P-fable": ("planner", "70", "3")}


def readme_commands():
    """The commands of the README section's code blocks, continuation lines joined."""
    text = read(README)
    start = text.index(SECTION)
    end = text.find("\n## ", start + len(SECTION))
    section = text[start:end if end != -1 else len(text)]
    cmds = []
    for block in re.findall(r"```sh\n(.*?)```", section, re.S):
        joined = re.sub(r"\\\n\s*", " ", block)
        for line in joined.splitlines():
            line = line.split("  #")[0].strip()
            if line and not line.startswith("#"):
                cmds.append(line)
    return cmds


def flag(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def results_name(arg):
    prefix = "$HOME/ab-results/"
    return arg[len(prefix):] if arg.startswith(prefix) else None


class ReadmeCommands(unittest.TestCase):
    def test_every_command_the_section_shows_runs(self):
        cmds = readme_commands()
        self.assertGreaterEqual(len(cmds), 14, cmds)
        s = Stubs(self)
        home = os.path.join(s.tmp, "home")
        os.makedirs(home)
        env = s.env(HOME=home)
        seen = {"validate": 0, "smoke": 0, "run-ab": set(), "size-from": set(), "compare": set(), "accept": [],
                "argv": {}}
        for cmd in cmds:
            argv = shlex.split(cmd)  # quotes kept literal as the shell would see them, $HOME unexpanded
            with self.subTest(cmd=cmd):
                if argv[:3] == ["python3", "-I", "tests/evals/lib/abjudge.py"]:
                    self.assertEqual(argv[3], "validate")
                    self.assertEqual(flag(argv, "--out"), "$HOME/ab-results/judge")
                    judge_dir = os.path.join(home, "ab-results", "judge")
                    earlier = [json.loads(read(p)) for p in sorted(glob.glob(os.path.join(judge_dir, "validate-*.json")))]
                    rc, out = self.shell(cmd, env)
                    self.assertEqual(rc, 0, out)
                    self.assertIn("0 mismatch(es)", out)
                    rounds = sorted(glob.glob(os.path.join(judge_dir, "validate-*.json")))
                    self.assertEqual(len(rounds), len(earlier) + 1)
                    cap = Fraction(repr(json.loads(read(rounds[-1]))["cap_usd"]))
                    if not earlier:
                        # The smoke judging comes first: one fixture of each kind, once, under a small
                        # cap within the $4.
                        self.assertEqual(flag(argv, "--passes"), "1")
                        smoke = argv[argv.index("--cap") + 2:]
                        self.assertEqual(sorted(f[:3] for f in smoke), ["sp-", "sr-"], smoke)
                        self.assertEqual(json.loads(read(rounds[-1]))["fixtures"], smoke)
                        self.assertLess(cap, Fraction(4))
                        # The real stop rule (a judging starts only while spent + 3 x $0.25 fits) lets
                        # the last judging start when every earlier one was answered on its first call.
                        judgings = sum(len(glob.glob(os.path.join(FIXTURES, f, "refs", "*.md"))) for f in smoke)
                        self.assertEqual(judgings, 4)
                        self.assertGreaterEqual(cap, (judgings - 1) * Fraction(1, 4) + Fraction(3, 4))
                        self.assertEqual(json.loads(read(rounds[-1]))["calls"], judgings)
                        seen["smoke"] += 1
                    else:
                        # A round is capped at what the smoke judging and earlier rounds left of the $4.
                        self.assertEqual(flag(argv, "--passes"), "2")
                        left = Fraction(4) - sum((Fraction(repr(r["spent_usd"])) for r in earlier), Fraction(0))
                        self.assertEqual(cap, left)
                        self.assertLess(cap, Fraction(4))
                    seen["validate"] += 1
                elif argv[:2] == ["bash", "tests/evals/run-ab.sh"] and "--size-from" in argv:
                    name = results_name(flag(argv, "--size-from"))
                    self.assertIn(name, SIZE_FROM)
                    self.assertEqual((flag(argv, "--kind"), flag(argv, "--cap"), flag(argv, "--run-cap")),
                                     SIZE_FROM[name])
                    attempt = os.path.join(home, "ab-results", name, CONTRACT_FIXTURES[SIZE_FROM[name][0]][0],
                                           "baseline", "s1-a1")
                    write(os.path.join(attempt, "metrics.json"), json.dumps({"valid": True, "cost_usd": 0.5}))
                    rc, out = self.shell(cmd + " --repo " + shlex.quote(s.make_repo()), env)
                    self.assertEqual(rc, 0, out)
                    self.assertRegex(out, r"(?m)^runs per cell: (5|3|none)$")
                    shutil.rmtree(os.path.join(home, "ab-results", name))
                    seen["size-from"].add(name)
                elif argv[:2] == ["bash", "tests/evals/run-ab.sh"] and "--accept-incomplete" in argv:
                    # going on past an exhausted slot: an experiment's own command shown earlier, plus the flag
                    self.assertEqual(argv[-1], "--accept-incomplete")
                    self.assertEqual(argv[:-1], seen["argv"].get(results_name(argv[2])))
                    # in a results directory of its own: the comparison commands above wrote a stand-in
                    # experiment.json into the experiment's
                    fresh = cmd.replace(argv[2], argv[2] + "-accept", 1)
                    self.assertNotEqual(fresh, cmd)
                    rc, out = self.shell(fresh + " --dry-run --repo " + shlex.quote(s.make_repo()), env)
                    self.assertEqual(rc, 0, out)
                    self.assertIn("owed: %d run(s)" % (8 * int(SETTINGS[results_name(argv[2])][5])), out)
                    seen["accept"].append(results_name(argv[2]))
                elif argv[:2] == ["bash", "tests/evals/run-ab.sh"]:
                    name = results_name(argv[2])
                    self.assertIn(name, SETTINGS)
                    seen["argv"][name] = argv
                    kind, cand, model, run_cap, cap, runs, max_runs = SETTINGS[name]
                    self.assertEqual(
                        (flag(argv, "--kind"), flag(argv, "--candidate-dir"), flag(argv, "--session-model"),
                         flag(argv, "--run-cap"), flag(argv, "--cap"), flag(argv, "--reserve"),
                         flag(argv, "--runs"), flag(argv, "--max-runs")),
                        (kind, "tests/evals/candidates/" + cand, model, run_cap, cap, "0", runs, max_runs))
                    rc, out = self.shell(cmd + " --dry-run --repo " + shlex.quote(s.make_repo()), env)
                    self.assertEqual(rc, 0, out)
                    self.assertIn("owed: %d run(s)" % (8 * int(runs)), out)
                    seen["run-ab"].add(name)
                elif argv[:3] == ["python3", "-I", "tests/evals/ab-compare.py"]:
                    name = results_name(argv[3])
                    self.assertIn(name, SETTINGS)
                    kind, runs = SETTINGS[name][0], int(SETTINGS[name][5])
                    exp = {"base_commit": "0" * 40, "claude_version": VERSION, "runs": runs, "kind": kind,
                           "session_model": SETTINGS[name][2], "judge": abjudge.pins(ROOT, kind)}
                    write(os.path.join(home, "ab-results", name, "experiment.json"), json.dumps(exp))
                    rc, out = self.shell(cmd, env)
                    self.assertEqual(rc, 3, out)
                    self.assertTrue(verdict(out).startswith("VERDICT: INCOMPLETE ("), out)
                    seen["compare"].add(name)
                else:
                    self.fail("a command this test does not know how to run: %s" % cmd)
        self.assertEqual((seen["validate"], seen["smoke"]), (2, 1))
        self.assertEqual(seen["run-ab"], set(SETTINGS))
        self.assertEqual(seen["size-from"], set(SIZE_FROM))
        self.assertEqual(seen["compare"], set(SETTINGS))
        self.assertEqual(seen["accept"], ["R"])

    def shell(self, cmd, env):
        p = subprocess.run(["bash", "-c", cmd], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=600)
        return p.returncode, p.stdout


if __name__ == "__main__":
    unittest.main()
