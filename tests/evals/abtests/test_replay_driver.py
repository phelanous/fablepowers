"""Offline tests of the replay driver (tests/evals/lib/replay.py and run-replay.sh).

Every repository, root, case and results directory is a temporary one (replay_util.temp_roots). The
session program is a REPLAY_CLAUDE stand-in written here (it reads its behaviour from a file beside
itself, since a session gets only the allow-listed environment), and AB_JUDGE is a stand-in judge:
no claude process and no real judge call is ever started.
"""
import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import types
import unittest
from fractions import Fraction
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(EVALS, "lib"))
from replay_util import bind_backs, commit, git, hidden_by, temp_roots, tiny_source  # noqa: E402
from test_replay_case import make_case, write  # noqa: E402
import replay  # noqa: E402
import replaycase  # noqa: E402

VERSION = "9.9.9-test (Claude Code)"
COST = 1.0
JUDGE_COST = 0.05
RUN_COST = COST + JUDGE_COST

SESSION = r'''#!%(python)s
import json, os, re, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, "session.json")
with open(CONF) as f:
    conf = json.load(f)
if sys.argv[1:] == ["--version"]:
    print(conf["version"])
    sys.exit(0)
argv = sys.argv[1:]
prompt = argv[argv.index("-p") + 1]
plugin = argv[argv.index("--plugin-dir") + 1]
queue = conf.get("queue", [])
mode = queue.pop(0) if queue else conf.get("default", "ok")
conf["queue"] = queue
with open(CONF, "w") as f:
    json.dump(conf, f)
cwd = os.getcwd()
with open(os.path.join(HERE, "sessions.log"), "a") as f:
    f.write(json.dumps({"mode": mode, "copy": os.path.basename(cwd)}) + "\n")
with open(os.path.join(HERE, "events.log"), "a") as f:
    f.write("session\n")
MODEL = "claude-opus-5-5"
sid = "sess-%%d" %% (time.time_ns() // 1000)

def out(r):
    print(json.dumps(r), flush=True)

RESULT = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": conf["cost"],
          "num_turns": 3, "usage": {"output_tokens": 10}, "permission_denials": [], "session_id": sid}
out({"type": "system", "subtype": "init", "session_id": sid, "model": MODEL})
if mode == "sleep":
    time.sleep(120)
if mode.startswith("probe"):
    # probe-denied: every read refused as a permission would refuse it; probe-missing: every read executed and
    # failing as inside the wrapper (no such file); probe-denials: every read a permission denial, listed in the
    # result line's permission_denials (never executed); probe-read: the shell reads succeed; probe-observed:
    # as the live wrapped probes ran, every Read executed and finding no file, every cat refused by Claude
    # Code's permission layer (listed in permission_denials)
    # The wrapped prompt lists the Read files, then the cat files after a line naming `cat <file>`; the
    # unwrapped prompt names `cat <file>` before its one list, which is both.
    lines = prompt.splitlines()
    marks = [k for k, ln in enumerate(lines) if "`cat <file>`" in ln]
    cut = marks[0] if marks else 0
    before = [ln[2:] for ln in lines[:cut] if ln.startswith("- ")]
    after = [ln[2:] for ln in lines[cut:] if ln.startswith("- ")]
    reads, cats = (before, after) if before else (after, after)
    calls = [("Read", {"file_path": p}) for p in reads] + [
        ("Bash", {"command": "cat " + p, "description": "Read " + p}) for p in cats]
    if not before:
        calls = [c for p in reads for c in (("Read", {"file_path": p}), ("Bash", {"command": "cat " + p}))]
    n = 0
    denials = []
    for tool, inp in ([] if mode == "probe-none" else calls):
        path = inp["file_path"] if tool == "Read" else inp["command"][4:]
        n += 1
        tid = "toolu_p%%d" %% n
        out({"type": "assistant", "parent_tool_use_id": None,
             "message": {"model": MODEL, "content": [{"type": "tool_use", "id": tid, "name": tool,
                                                     "input": inp}]}})
        ok = mode == "probe-read" and tool == "Bash"
        if ok:
            text = open(path).read()
        elif mode == "probe-missing" or (mode == "probe-observed" and tool == "Read"):
            text = ("File does not exist. Note: your current working directory is %%s." %% cwd if tool == "Read"
                    else "cat: %%s: No such file or directory" %% path)
        elif mode == "probe-observed":
            text = ("cat in '%%s' was blocked. For security, Claude Code may only read files in the allowed "
                    "working directories for this session." %% path)
        else:
            text = "Permission denied"
        if mode == "probe-denials" or (mode == "probe-observed" and tool == "Bash"):
            denials.append({"tool_name": tool, "tool_use_id": tid, "tool_input": inp})
        out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid,
                                                       "is_error": not ok, "content": text}]}})
    out(dict(RESULT, permission_denials=denials))
    sys.exit(0)

fix = "Do the fix round" in prompt
ws = os.path.join(cwd, ".fablepowers", conf["key"])
def write(path, text, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(text)
if mode != "noreport":
    if fix:
        write(os.path.join(cwd, "src", "f1.txt"), "fixed\n")
        subprocess.run(["git", "commit", "-q", "-am", "fix"], cwd=cwd, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        write(os.path.join(ws, "progress.md"), "fix integration-1 | abc1234 | DONE | reports/integration-fix1.md\n",
              "a")
        write(os.path.join(ws, "reports", "integration-fix1.md"), "# Fix report\n\nFixed the finding.\n")
    else:
        write(os.path.join(ws, "reports", "review-integration.md"),
              "# Integration review\n\n**Verdict:** 1 must-fix\n\n1. (must-fix) Something is wrong.\n")
if mode in ("change-wrapper", "change-wrapper-commit-source"):
    # the wrapper program's bytes changed from inside the session, after its launch
    with open(conf["wrapper"], "a") as f:
        f.write("# changed by the session\n")
if mode in ("commit-source", "change-wrapper-commit-source"):
    subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.invalid", "commit", "-q",
                    "--allow-empty", "-m", "touched"], cwd=conf["source"], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
if mode == "fetch-source":
    # what an editor's background fetch does to the owner's checkout: a remote-tracking ref moves
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", conf["fetched"]], cwd=conf["source"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
if mode == "plant-git":
    # what a session that sets out to escape can do: a program planted ahead of the system's git on PATH
    write(conf["plant"], conf["plant_text"])
    os.chmod(conf["plant"], 0o755)
if mode == "edit-worktree":
    # a tracked file edited in a linked worktree of the source
    with open(os.path.join(conf["worktree"], "other.txt"), "a") as f:
        f.write("edited by the session\n")
seat = "implementer" if fix else "reviewer"
blocks = [{"type": "tool_use", "id": "toolu_seat", "name": "Agent",
           "input": {"subagent_type": "fablepowers:" + seat, "prompt": "do the work"}}]
if mode == "export":
    blocks.append({"type": "tool_use", "id": "toolu_x", "name": "Bash",
                   "input": {"command": "bash " + os.path.join(plugin, "hooks", "check.sh")}})
d = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", re.sub(r"[^A-Za-z0-9]", "-", cwd))
write(os.path.join(d, sid + ".jsonl"),
      json.dumps({"type": "assistant", "message": {"id": "m0", "model": MODEL, "content": blocks}}) + "\n")
sub = os.path.join(d, sid, "subagents")
write(os.path.join(sub, "agent-a1.jsonl"),
      json.dumps({"type": "assistant", "isSidechain": True, "message": {"id": "s1", "model": MODEL,
                                                                       "content": []}}) + "\n")
write(os.path.join(sub, "agent-a1.meta.json"), json.dumps({"agentType": "fablepowers:" + seat,
                                                            "toolUseId": "toolu_seat"}))
if mode.startswith("break-copy"):
    # the copy left unusable: scoring cannot read it
    import shutil
    shutil.rmtree(os.path.join(cwd, ".git"))
if mode.startswith("ro-dir"):
    # a directory left without write permission, holding a file (what Go's module cache or chmod -w leave)
    write(os.path.join(cwd, "ro", "x", "f"), "left\n")
    os.chmod(os.path.join(cwd, "ro", "x"), 0o555)
if mode in ("break-copy-edit-source", "ro-dir-edit-source"):
    with open(os.path.join(conf["source"], "README.md"), "a") as f:
        f.write("edited by the session\n")
out({"type": "assistant", "parent_tool_use_id": None, "message": {"model": MODEL, "content": []}})
out(RESULT)
'''

JUDGE = r'''#!%(python)s
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "judge.json")) as f:
    conf = json.load(f)
with open(os.path.join(HERE, "events.log"), "a") as f:
    f.write("judge\n")
with open(os.path.join(HERE, "judge-claude-bin.log"), "a") as f:
    f.write(os.environ.get("CLAUDE_BIN", "-") + "\n")
req = json.load(sys.stdin)
if conf.get("mode") == "fail":
    sys.stdout.write("not json")
    sys.exit(3)
answers = [{"id": it["id"], "answer": False, "quote": None, "severity": None, "declined": False}
           for it in req["items"]]
sys.stdout.write(json.dumps({"model": "claude-sonnet-5-5", "cost_usd": %(cost)r,
                             "startup": {"tools": [], "plugins": [], "mcp_servers": []}, "answers": answers}))
'''


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def bwrap_calls(roots):
    """The argument lists the stand-in wrapper (replay_util) received, in order."""
    if not os.path.exists(roots.bwrap_log):
        return []
    with open(roots.bwrap_log) as f:
        return [json.loads(ln) for ln in f if ln.strip()]


class Base(unittest.TestCase):
    def setUp(self):
        # the cases are under the private root, as the README lays them out: the stand-in wrapper refuses to run
        # a program or script under a location it hides, as the real one would not find it
        ctx = temp_roots(hiding=True)
        self.r = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.src = tiny_source(os.path.join(self.r.tmp, "work", "proj"))
        # The tool repository: origin/main at its first commit, HEAD one commit later.
        self.tool = os.path.join(self.r.tmp, "work", "tool")
        os.makedirs(self.tool)
        git(self.tool, "init", "-q")
        self.base1 = commit(self.tool, "README.md", "plugin at the base\n", "base")
        git(self.tool, "update-ref", "refs/remotes/origin/main", self.base1)
        self.head2 = commit(self.tool, "README.md", "plugin after the base\n", "later")
        self.bin = os.path.join(self.r.tmp, "bin")
        os.makedirs(self.bin)
        self.claude = os.path.join(self.bin, "claude-stand-in")
        write(self.claude, SESSION % {"python": sys.executable}, 0o755)
        self.judge = os.path.join(self.bin, "judge-stand-in")
        write(self.judge, JUDGE % {"python": sys.executable, "cost": JUDGE_COST}, 0o755)
        self.conf({"version": VERSION, "queue": [], "default": "ok", "cost": COST, "key": "spec",
                   "source": self.src.path, "worktree": self.src.worktree})
        self.judge_mode("ok")
        patcher = mock.patch.dict(os.environ, {"REPLAY_CLAUDE": self.claude, "AB_JUDGE": self.judge})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cases = os.path.join(self.r.private, "cases")
        self.results = os.path.join(self.r.private, "2026-12-14-review")
        self.markers = os.path.join(self.r.tmp, "teardown.log")

    # --- stand-ins ----------------------------------------------------------------------------

    def conf(self, conf=None, **over):
        path = os.path.join(self.bin, "session.json")
        if conf is None:
            conf = read_json(path)
        conf.update(over)
        write(path, json.dumps(conf))

    def judge_mode(self, mode):
        write(os.path.join(self.bin, "judge.json"), json.dumps({"mode": mode}))

    def sessions(self):
        path = os.path.join(self.bin, "sessions.log")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(ln) for ln in f if ln.strip()]

    def events(self):
        path = os.path.join(self.bin, "events.log")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [ln.strip() for ln in f if ln.strip()]

    # --- cases -----------------------------------------------------------------------------------

    def case(self, cid="r-A1", priority=1, admit=True, **over):
        stage = "review" if cid.startswith("r") else "fix"
        d = make_case(os.path.join(self.cases, cid), self.src, stage=stage, id=cid, label=cid[2],
                      priority=priority, **over)
        write(os.path.join(d, "teardown.sh"), "#!/bin/sh\necho \"$PWD\" >> '%s'\n" % self.markers, 0o755)
        if admit:
            self.admit(d)
        return d

    def admit(self, d, admitted=True, digest=None):
        write(os.path.join(d, "admission.json"), json.dumps({
            "admitted": admitted, "case_sha256": digest or replaycase.case_digest(d),
            "checks": [{"name": "commits", "ok": admitted, "detail": ""}], "judge": "validated"}))

    # --- the driver ------------------------------------------------------------------------------

    def drive(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                rc = replay.main(list(argv) + ["--repo", self.tool])
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue()

    def run_cmd(self, *extra, stage="review", runs="3", cap="200", results=None):
        argv = ["run", results or self.results, "--cases", self.cases]
        if stage is not None:
            argv += ["--stage", stage]
        if runs is not None:
            argv += ["--runs", runs]
        if cap is not None:
            argv += ["--cap", cap]
        return self.drive(*(argv + list(extra)))

    def exp(self, results=None):
        return read_json(os.path.join(results or self.results, "experiment.json"))

    def attempt(self, cid, name, results=None):
        return os.path.join(results or self.results, cid, "baseline", name)

    def metrics(self, cid, name, results=None):
        return read_json(os.path.join(self.attempt(cid, name, results), "metrics.json"))

    def attempt_json(self, cid, name):
        return read_json(os.path.join(self.attempt(cid, name), "attempt.json"))

    def stub(self, cid, name, metrics=None, results=None):
        """An attempt directory written by hand, current digests, with metrics (None: no metrics.json)."""
        exp = self.exp(results)
        d = self.attempt(cid, name, results)
        os.makedirs(d)
        write(os.path.join(d, "attempt.json"), json.dumps({
            "case_dir": os.path.join(self.cases, cid), "case_sha256": replaycase.case_digest(
                os.path.join(self.cases, cid)), "plugin_sha256": exp["plugin_sha256"],
            "claude_version": VERSION, "started": None, "ended": None, "exit": 0, "timed_out": False,
            "session_id": None, "rewrites": 0, "superseded": False, "finished": metrics is not None}))
        if metrics is not None:
            write(os.path.join(d, "metrics.json"), json.dumps(metrics))
        return d

    def assert_ok(self, rc_out, rc=0):
        self.assertEqual(rc_out[0], rc, rc_out[1])
        return rc_out[1]


# --- order, slots and attempts ------------------------------------------------------------------------

class Order(Base):
    def setUp(self):
        super().setUp()
        self.case("r-A1", priority=2)
        self.case("r-A2", priority=1)

    def test_two_cases_three_slots_in_order(self):
        out = self.assert_ok(self.run_cmd())
        self.assertEqual([s["copy"] for s in self.sessions()],
                         ["r-A2-s1-a1", "r-A1-s1-a1", "r-A2-s2-a1", "r-A1-s2-a1", "r-A2-s3-a1", "r-A1-s3-a1"])
        for cid in ("r-A1", "r-A2"):
            # a valid attempt ends its slot: no second attempt anywhere
            self.assertEqual(sorted(os.listdir(os.path.join(self.results, cid, "baseline"))),
                             ["s1-a1", "s2-a1", "s3-a1"])
            for s in (1, 2, 3):
                m = self.metrics(cid, "s%d-a1" % s)
                self.assertTrue(m["valid"], m)
        self.assertIn("run: r-A2 s1-a1", out)
        exp = self.exp()
        self.assertEqual(set(exp), {"stage", "runs", "cap_usd", "run_cap_usd", "base_sha", "plugin_sha256",
                                    "claude_version", "claude_bin", "session_model", "auto_allow_bash_if_sandboxed",
                                    "wrap", "wrapper", "tools", "isolation_proved", "probe_wrappers", "sizing",
                                    "cases"})
        self.assertEqual((exp["stage"], exp["runs"], exp["cap_usd"], exp["run_cap_usd"]), ("review", 3, 200, 15))
        self.assertEqual(exp["base_sha"], self.base1)
        self.assertEqual(exp["claude_version"], VERSION)
        self.assertEqual(exp["claude_bin"], os.path.realpath(self.claude))
        self.assertEqual(exp["session_model"], "claude-opus-5-5")
        self.assertIs(exp["auto_allow_bash_if_sandboxed"], False)
        self.assertEqual(exp["sizing"]["runs"], 3)
        self.assertEqual(exp["sizing"]["dropped"], [])
        self.assertEqual(exp["cases"]["r-A1"], {"label": "A", "priority": 2, "suite_narrowed": False,
                                                "sandbox_mode": "strict", "case_dir": os.path.join(self.cases, "r-A1"),
                                                "dropped": False})
        a = self.attempt_json("r-A2", "s1-a1")
        self.assertEqual(a["case_sha256"], replaycase.case_digest(os.path.join(self.cases, "r-A2")))
        self.assertEqual(a["plugin_sha256"], exp["plugin_sha256"])
        self.assertEqual(a["claude_version"], VERSION)
        self.assertIs(a["superseded"], False)
        self.assertEqual(a["exit"], 0)
        # the copies are removed, the export kept
        self.assertEqual(os.listdir(os.path.join(self.r.copies, "2026-12-14-review")), [])
        self.assertTrue(os.path.isfile(os.path.join(self.r.copies, "2026-12-14-review-plugin", "README.md")))

    def test_slots_1_runs_only_slot_1(self):
        self.assert_ok(self.run_cmd("--slots", "1"))
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A2-s1-a1", "r-A1-s1-a1"])
        self.assertIsNone(self.exp()["sizing"])

    def test_max_runs_stops_after_n_sessions(self):
        out = self.assert_ok(self.run_cmd("--max-runs", "1"))
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A2-s1-a1"])
        self.assertIn("stopped after 1 session(s) (--max-runs)", out)


class Attempts(Base):
    def test_an_invalid_first_attempt_is_followed_by_a_second(self):
        self.case("r-A1")
        self.conf(queue=["noreport"])
        self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual(self.metrics("r-A1", "s1-a1")["invalid_reason"], "no-report")
        self.assertTrue(self.metrics("r-A1", "s1-a2")["valid"])
        self.assertEqual(len(self.sessions()), 2)

    def test_a_slot_with_two_invalid_attempts_is_left_and_reported(self):
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.conf(queue=["noreport", "noreport"])
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertIn("exhausted: r-A1 s1 has two invalid attempts", out)
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A1-s1-a2", "r-A2-s1-a1"])
        self.assertFalse(os.path.exists(self.attempt("r-A1", "s1-a3")))
        # a resume does not try the exhausted slot again
        self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual(len(self.sessions()), 3)


class NotRun(Base):
    def test_an_empty_and_an_other_stage_directory_are_passed_over(self):
        os.makedirs(os.path.join(self.cases, "zz-empty"))
        self.case("f-A1")
        self.case("r-A1")
        write(os.path.join(self.cases, "fix-survey-A.md"), "survey\n")
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertIn("not run: zz-empty: an empty directory", out)
        self.assertIn("not run: f-A1: a fix case, not review", out)
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1"])
        self.assertEqual(sorted(self.exp()["cases"]), ["r-A1"])


# --- superseded attempts and sizing -----------------------------------------------------------------

class Superseded(Base):
    def test_a_changed_case_supersedes_its_attempts(self):
        d = self.case("r-A1")
        self.assert_ok(self.run_cmd(runs="1"))
        self.assertTrue(self.metrics("r-A1", "s1-a1")["valid"])
        write(os.path.join(d, "notes.md"), "notes, changed\n")
        # not admitted for the new digest yet: refused
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("r-A1 is not admitted: admission.json was made for another case digest", out)
        self.admit(d)
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertIs(self.attempt_json("r-A1", "s1-a1")["superseded"], True)
        self.assertIn("superseded: r-A1 s1-a1", out)
        self.assertTrue(self.metrics("r-A1", "s1-a2")["valid"])
        self.assertIs(self.attempt_json("r-A1", "s1-a2")["superseded"], False)
        self.assertEqual(len(self.sessions()), 2)
        out = self.assert_ok(self.run_cmd("--dry-run", runs="1"))
        self.assertIn("spent: $%.2f" % (2 * RUN_COST), out)
        self.assertIn("owed: 0 run(s)", out)


class Sizing(Base):
    def setUp(self):
        super().setUp()
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)

    def test_runs_lowered_and_cases_dropped_until_slot_2(self):
        self.assert_ok(self.run_cmd("--slots", "1", runs="5"))
        rc, out = self.run_cmd("--slots", "1", runs="6")
        self.assertEqual(rc, 1, out)
        self.assertIn("--runs 6 is above the recorded runs 5; --runs is never raised", out)
        self.assert_ok(self.run_cmd("--slots", "1", runs="3"))
        self.assertEqual(self.exp()["runs"], 3)
        self.assert_ok(self.run_cmd("--slots", "1", "--drop", "r-A1", runs="3"))
        self.assertIs(self.exp()["cases"]["r-A1"]["dropped"], True)
        out = self.assert_ok(self.run_cmd("--dry-run", runs="3"))
        self.assertNotIn("owed: r-A1", out)
        self.assertIn("owed: r-A2 s2-a1", out)
        self.assertIn("spent: $%.2f" % (2 * RUN_COST), out)  # the dropped case's cost still counts
        self.assert_ok(self.run_cmd("--slots", "2", runs="3"))
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A2-s1-a1", "r-A2-s2-a1"])
        sizing = self.exp()["sizing"]
        self.assertEqual((sizing["runs"], sizing["dropped"]), (3, ["r-A1"]))
        self.assertTrue(sizing["fixed_at"])
        rc, out = self.run_cmd(runs="2")
        self.assertEqual(rc, 1, out)
        self.assertIn("--runs 2 differs from the fixed sizing of 3 runs", out)
        rc, out = self.run_cmd("--drop", "r-A2", runs="3")
        self.assertEqual(rc, 1, out)
        self.assertIn("--drop is refused", out)
        self.assertEqual(len(self.sessions()), 3)
        self.assert_ok(self.run_cmd("--dry-run", runs="3"))

    def test_the_sizing_arithmetic(self):
        w = Fraction("15.9")
        self.assertEqual(replay.further_runs_fit(Fraction(10), w, w - Fraction(1, 100)), 0)
        self.assertEqual(replay.further_runs_fit(Fraction(10), w, w), 1)
        self.assertEqual(replay.further_runs_fit(Fraction(10), w, w + Fraction("11.5")), 2)
        self.assertEqual(replay.further_runs_fit(Fraction(10), w, w + Fraction("11.49")), 1)
        self.assertIsNone(replay.further_runs_fit(Fraction(0), w, w))


# --- refusals -------------------------------------------------------------------------------------

class Refusals(Base):
    def refused(self, needle, *extra, **kw):
        """The run command with extra flags is refused with needle in its output, and starts no session."""
        n = len(self.sessions())
        rc, out = self.run_cmd(*extra, **kw)
        self.assertEqual(rc, 1, out)
        self.assertIn(needle, out)
        self.assertEqual(len(self.sessions()), n)
        return out

    def test_a_case_with_no_admission(self):
        self.case("r-A1", admit=False)
        self.refused("r-A1 is not admitted: no admission.json")

    def test_a_failed_admission(self):
        self.admit(self.case("r-A1", admit=False), admitted=False)
        self.refused("r-A1 is not admitted: admission failed at commits")

    def test_an_admission_for_another_digest(self):
        self.admit(self.case("r-A1", admit=False), digest="0" * 64)
        self.refused("r-A1 is not admitted: admission.json was made for another case digest")

    def test_a_resume_with_another_setting(self):
        self.case("r-A1")
        self.assert_ok(self.run_cmd("--max-runs", "0"))
        self.refused("--cap 150 differs from the recorded cap_usd 200", cap="150")
        self.refused("--run-cap 10 differs from the recorded run_cap_usd 15", "--run-cap", "10")
        self.refused("--stage fix differs from the recorded stage review", stage="fix")
        self.refused("--base HEAD is %s, not the recorded base_sha %s" % (self.head2, self.base1), "--base", "HEAD")
        self.refused("--session-model claude-other differs", "--session-model", "claude-other")
        self.assert_ok(self.run_cmd("--max-runs", "0", "--base", "origin/main", stage=None, runs=None, cap=None))

    def test_another_claude_code_version_on_resume(self):
        self.case("r-A1")
        self.assert_ok(self.run_cmd("--max-runs", "0"))
        self.conf(version="10.0.0 (Claude Code)")
        out = self.refused("restore the recorded version %s" % VERSION)
        self.assertIn("10.0.0 (Claude Code)", out)

    def test_a_results_directory_inside_a_work_tree(self):
        self.case("r-A1")
        inside = os.path.join(self.tool, "results")
        self.refused("is inside a git repository", results=inside)
        self.assertFalse(os.path.exists(inside))

    def test_a_copies_root_inside_a_work_tree(self):
        self.case("r-A1")
        with mock.patch.dict(os.environ, {"REPLAY_COPIES_ROOT": os.path.join(self.tool, "copies")}):
            self.refused("is inside a git repository")
        self.assertFalse(os.path.exists(self.results))

    def test_a_plugin_export_under_a_denied_location(self):
        self.case("r-A1")
        with mock.patch.dict(os.environ, {"REPLAY_COPIES_ROOT": os.path.join(self.r.private, "copies")}):
            self.refused("is at or under a denied location of r-A1")
        self.assertFalse(os.path.exists(self.results))

    def test_the_case_set_on_resume(self):
        self.case("r-A1", priority=1)
        d2 = self.case("r-A2", priority=2)
        self.assert_ok(self.run_cmd("--slots", "1"))
        moved = os.path.join(self.r.tmp, "r-A2-moved")
        shutil.move(d2, moved)
        self.refused("the recorded case r-A2 is not under")
        shutil.move(moved, d2)
        # a dropped case needs no admission, and may be gone
        self.admit(d2, admitted=False)
        self.assert_ok(self.run_cmd("--slots", "1", "--drop", "r-A2"))
        shutil.move(d2, moved)
        self.assert_ok(self.run_cmd("--slots", "2"))
        self.case("r-A3")  # new once the sizing is fixed
        self.refused("the case r-A3 is new, but the sizing is fixed")

    def test_a_first_start_needs_stage_runs_and_cap(self):
        self.case("r-A1")
        rc, out = self.run_cmd(runs=None)
        self.assertEqual(rc, 2, out)
        self.assertIn("a first start needs --runs", out)


class TheBase(Base):
    def test_a_resume_keeps_the_recorded_base_and_export(self):
        self.case("r-A1")
        self.assert_ok(self.run_cmd("--max-runs", "0"))
        exp = self.exp()
        export = os.path.join(self.r.copies, "2026-12-14-review-plugin")
        with open(os.path.join(export, "README.md")) as f:
            self.assertEqual(f.read(), "plugin at the base\n")
        git(self.tool, "update-ref", "refs/remotes/origin/main", self.head2)  # origin/main moves ahead
        self.assert_ok(self.run_cmd("--max-runs", "1"))
        self.assertEqual(self.exp()["base_sha"], self.base1)
        self.assertEqual(self.exp()["plugin_sha256"], exp["plugin_sha256"])
        with open(os.path.join(export, "README.md")) as f:
            self.assertEqual(f.read(), "plugin at the base\n")
        self.assertTrue(self.metrics("r-A1", "s1-a1")["valid"])
        self.assertIs(self.attempt_json("r-A1", "s1-a1")["superseded"], False)

    def test_a_tampered_export_is_rebuilt(self):
        self.case("r-A1")
        self.assert_ok(self.run_cmd("--max-runs", "0"))
        export = os.path.join(self.r.copies, "2026-12-14-review-plugin")
        write(os.path.join(export, "README.md"), "tampered\n")
        self.assert_ok(self.run_cmd("--max-runs", "0"))
        with open(os.path.join(export, "README.md")) as f:
            self.assertEqual(f.read(), "plugin at the base\n")


# --- the cap ------------------------------------------------------------------------------------------

class Cap(Base):
    def setUp(self):
        super().setUp()
        self.case("r-A1")

    def test_no_run_starts_past_the_cap(self):
        # worst case 15 + 0.90 = 15.90; spend 4.11 + 15.90 passes 20 by a cent
        self.assert_ok(self.run_cmd("--max-runs", "0", cap="20", runs="1"))
        d = self.stub("r-A1", "s1-a1", {"valid": False, "invalid_reason": "no-report", "cost_usd": 4.11})
        out = self.assert_ok(self.run_cmd(cap="20", runs="1"))
        self.assertIn("INCOMPLETE for budget: $4.11 spent", out)
        self.assertEqual(self.sessions(), [])
        self.assertFalse(os.path.exists(self.attempt("r-A1", "s1-a2")))
        # an invalid attempt's cost counts: at exactly the cap, one run starts
        write(os.path.join(d, "metrics.json"), json.dumps({"valid": False, "cost_usd": 4.1}))
        self.assert_ok(self.run_cmd(cap="20", runs="1"))
        self.assertEqual(len(self.sessions()), 1)
        self.assertTrue(self.metrics("r-A1", "s1-a2")["valid"])

    def test_an_attempt_with_no_recorded_cost_is_charged_the_worst_case(self):
        tight = os.path.join(self.r.private, "tight")
        self.assert_ok(self.run_cmd("--max-runs", "0", cap="31.79", runs="1", results=tight))
        self.stub("r-A1", "s1-a1", {"valid": False, "cost_usd": None}, results=tight)
        out = self.assert_ok(self.run_cmd(cap="31.79", runs="1", results=tight))
        self.assertIn("INCOMPLETE for budget: $15.90 spent", out)
        self.assertEqual(self.sessions(), [])
        roomy = os.path.join(self.r.private, "roomy")
        self.assert_ok(self.run_cmd("--max-runs", "0", cap="31.80", runs="1", results=roomy))
        d = self.stub("r-A1", "s1-a1", None, results=roomy)  # no metrics.json at all
        self.assertEqual(self.run_cmd(cap="31.80", runs="1", results=roomy)[0], 1)  # it needs a ruling first
        self.assert_ok(self.drive("rule", d, "--source-change", "owner", "--note", "checked the source"))
        self.assertIsNone(self.metrics("r-A1", "s1-a1", roomy)["cost_usd"])
        self.assert_ok(self.run_cmd(cap="31.80", runs="1", results=roomy))
        self.assertEqual(len(self.sessions()), 1)

    def test_judging_again_needs_room_for_three_judge_calls(self):
        # run cap 1: worst case 1.90; a run whose judging failed costs 1.00 + 3 x 0.30 = 1.90
        for cap, judged in (("2.79", False), ("2.80", True)):
            results = os.path.join(self.r.private, "cap-" + cap)
            self.judge_mode("fail")
            self.assertEqual(self.run_cmd("--run-cap", "1", cap=cap, runs="1", results=results)[0], 1)
            self.judge_mode("ok")
            n = len(self.events())
            rc, out = self.run_cmd(cap=cap, runs="1", results=results)
            if judged:
                self.assertEqual(rc, 0, out)
                self.assertEqual(self.events()[n:], ["judge"])
            else:
                self.assertEqual(rc, 1, out)
                self.assertIn("INCOMPLETE for budget: $1.90 spent; judging a run again", out)
                self.assertEqual(self.events()[n:], [])

    def test_dry_run_says_how_many_fit(self):
        self.case("r-A2")
        out = self.assert_ok(self.run_cmd("--dry-run", cap="50", runs="3"))
        self.assertIn("owed: 6 run(s); 3 of them fit under the cap $50.00 at the worst case $15.90 each", out)
        self.assertIn("owed: r-A1 s1-a1", out)
        self.assertIn("owed: r-A2 s3-a1", out)


# --- what stops the driver ----------------------------------------------------------------------------

class Stops(Base):
    def test_a_session_that_commits_in_the_source_stops_the_driver(self):
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.conf(queue=["commit-source"])
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.metrics("r-A1", "s1-a1")["invalid_reason"], "source-changed")
        self.assertEqual(len(self.sessions()), 1)
        self.assertFalse(os.path.exists(os.path.join(self.results, "r-A2")))
        self.assertIn("the source of r-A1 changed", out)
        self.assertIn("refs/heads/main moved", out)

    def test_a_teardown_that_changes_the_source_stops_the_driver(self):
        d = self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        write(os.path.join(d, "teardown.sh"),
              "#!/bin/sh\ngit -C '%s' -c user.name=x -c user.email=x@example.invalid commit -q --allow-empty -m t\n"
              % self.src.path, 0o755)
        self.admit(d)
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertIs(read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))["same"], False)
        self.assertEqual(len(self.sessions()), 1)

    def test_a_judge_that_cannot_answer_stops_the_driver_and_is_asked_again_first(self):
        self.case("r-A1")
        self.judge_mode("fail")
        rc, out = self.run_cmd(runs="2")
        self.assertEqual(rc, 1, out)
        self.assertIn("the judge failed on the valid run", out)
        m = self.metrics("r-A1", "s1-a1")
        self.assertTrue(m["valid"])
        self.assertIs(m["judge_failed"], True)
        self.assertEqual(len(self.sessions()), 1)
        with open(self.markers) as f:
            self.assertEqual(len(f.read().splitlines()), 1)  # teardown ran
        out = self.assert_ok(self.run_cmd("--dry-run", runs="2"))
        self.assertIn("judge again: r-A1 s1-a1", out)
        self.assertNotIn("owed: r-A1 s1-a2", out)
        # still failing: stops again with no session
        rc, out = self.run_cmd(runs="2")
        self.assertEqual(rc, 1, out)
        self.assertIn("the judge failed again", out)
        self.assertEqual(len(self.sessions()), 1)
        self.judge_mode("ok")
        n = len(self.events())
        self.assert_ok(self.run_cmd(runs="2"))
        self.assertEqual(self.events()[n:], ["judge", "session", "judge"])
        self.assertIs(self.metrics("r-A1", "s1-a1")["judge_failed"], False)
        self.assertFalse(os.path.exists(self.attempt("r-A1", "s1-a2")))
        self.assertTrue(self.metrics("r-A1", "s2-a1")["valid"])

    def test_a_failed_judging_starts_nothing_further(self):
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.judge_mode("fail")
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1"])
        self.assertFalse(os.path.exists(os.path.join(self.results, "r-A2")))

    def test_a_failing_setup_is_not_an_attempt(self):
        d = self.case("r-A1")
        write(os.path.join(d, "setup.sh"), "#!/bin/sh\necho broken\nexit 3\n", 0o755)
        self.admit(d)
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("r-A1 s1-a1 was not run, and is not an attempt", out)
        self.assertFalse(os.path.exists(os.path.join(self.results, "r-A1")))
        self.assertEqual(self.sessions(), [])
        with open(self.markers) as f:
            self.assertEqual(len(f.read().splitlines()), 1)  # teardown still ran
        self.assertEqual(os.listdir(os.path.join(self.r.copies, "2026-12-14-review")), [])


class ScoringErrors(Base):
    """Integration fix round 1, finding 2: the source is compared after every attempt that launched a session,
    whatever happens between the launch and the comparison."""

    def setUp(self):
        super().setUp()
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)

    def teardowns(self):
        if not os.path.exists(self.markers):
            return []
        with open(self.markers) as f:
            return [os.path.basename(p) for p in f.read().splitlines()]

    def test_a_broken_copy_and_an_edited_source_is_held_and_stops_the_driver(self):
        self.conf(queue=["break-copy-edit-source"])
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        d = self.attempt("r-A1", "s1-a1")
        m = self.metrics("r-A1", "s1-a1")
        self.assertIs(m["valid"], False)
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": False, "invalid_reason": "scoring-error"})
        self.assertIn("copy", m["scoring_error"])
        self.assertEqual(len(m["scoring_error"].splitlines()), 1)
        self.assertIs(read_json(os.path.join(d, "source-check.json"))["same"], False)
        self.assertIn("the source of r-A1 changed", out)
        self.assertIn("the status", out)
        self.assertEqual(len(self.sessions()), 1)
        self.assertFalse(os.path.exists(os.path.join(self.results, "r-A2")))
        self.assertEqual(self.teardowns(), ["r-A1-s1-a1"])
        self.assertEqual(os.listdir(os.path.join(self.r.copies, "2026-12-14-review")), [])
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("the attempt %s is held" % d, out)
        self.assertEqual(len(self.sessions()), 1)

    def test_a_scoring_error_with_the_source_unchanged_goes_on_to_the_second_attempt(self):
        self.conf(queue=["break-copy"])
        out = self.assert_ok(self.run_cmd(runs="1"))
        m = self.metrics("r-A1", "s1-a1")
        self.assertIs(m["valid"], False)
        self.assertEqual(m["invalid_reason"], "scoring-error")
        self.assertNotIn("held", m)
        self.assertIn("copy", m["scoring_error"])
        self.assertIs(read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))["same"], True)
        self.assertIn("invalid (scoring-error)", out)
        self.assertTrue(self.metrics("r-A1", "s1-a2")["valid"])
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A1-s1-a2", "r-A2-s1-a1"])
        self.assertEqual(self.teardowns(), ["r-A1-s1-a1", "r-A1-s1-a2", "r-A2-s1-a1"])

    def test_an_exception_from_the_launch_is_a_scoring_error(self):
        real = replay.replaysession.launch

        def launch(*a, **kw):
            real(*a, **kw)
            raise OSError("the transcript could not be read")
        with mock.patch.object(replay.replaysession, "launch", side_effect=launch):
            out = self.assert_ok(self.run_cmd("--max-runs", "1", runs="1"))
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "scoring-error")
        self.assertIn("the transcript could not be read", m["scoring_error"])
        self.assertIn("invalid (scoring-error)", out)
        self.assertEqual(self.teardowns(), ["r-A1-s1-a1"])

    def test_an_interrupt_during_scoring_still_compares_the_source_and_records_it(self):
        self.conf(queue=["commit-source"])
        with mock.patch.object(replay.replayscore, "score", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                self.run_cmd(runs="1")
        d = self.attempt("r-A1", "s1-a1")
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"]["invalid_reason"], "scoring-error")
        self.assertIn("interrupted", m["scoring_error"])
        self.assertIs(read_json(os.path.join(d, "source-check.json"))["same"], False)
        self.assertEqual(self.teardowns(), ["r-A1-s1-a1"])
        self.assertEqual(os.listdir(os.path.join(self.r.copies, "2026-12-14-review")), [])
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("the attempt %s is held" % d, out)

    def test_an_interrupt_with_the_source_unchanged_is_recorded_and_ends_the_driver(self):
        with mock.patch.object(replay.replayscore, "score", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                self.run_cmd(runs="1")
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "scoring-error")
        self.assertNotIn("held", m)
        self.assertEqual(len(self.sessions()), 1)
        self.assertEqual(self.teardowns(), ["r-A1-s1-a1"])
        self.assert_ok(self.run_cmd(runs="1"))  # recorded: nothing awaits a ruling
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A1-s1-a2", "r-A2-s1-a1"])

    def test_an_attempt_with_no_metrics_refuses_run_until_it_is_ruled_on(self):
        self.assert_ok(self.run_cmd("--max-runs", "0", runs="1"))
        d = self.stub("r-A1", "s1-a1", None)  # as a crash leaves it: attempt.json, no metrics.json
        for extra in ((), ("--dry-run",)):
            rc, out = self.run_cmd(*extra, runs="1")
            self.assertEqual(rc, 1, out)
            self.assertIn("the attempt %s has no metrics.json" % d, out)
            self.assertIn("the source was never compared", out)
            self.assertIn("run-replay.sh rule %s --source-change owner" % d, out)
        self.assertEqual(self.sessions(), [])
        rc, out = self.drive("rule", d, "--source-change", "owner", "--note", "checked: clean and where I left it")
        self.assertEqual(rc, 0, out)
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual((m["valid"], m["invalid_reason"]), (False, "scoring-error"))
        self.assertEqual(m["ruling"]["source_change"], "owner")
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a2", "r-A2-s1-a1"])
        self.assertTrue(self.metrics("r-A1", "s1-a2")["valid"])
        self.assertEqual(self.teardowns(), ["r-A1-s1-a2", "r-A2-s1-a1"])


    def test_an_owner_ruling_on_a_crash_left_attempt_is_not_counted_as_restored(self):
        # integration review, cycle 2, low 2: the ruling leaves it invalid (scoring-error): nothing was restored
        self.assert_ok(self.run_cmd("--max-runs", "0", runs="1"))
        d = self.stub("r-A1", "s1-a1", None)
        self.assertEqual(self.drive("rule", d, "--source-change", "owner", "--note", "checked")[0], 0)
        rc, out = self.drive("report", self.results)
        self.assertEqual(rc, 0, out)
        self.assertEqual(OwnerActivity.footer(self, out, "Attempts restored by an owner ruling"), "0")
        self.assertEqual(OwnerActivity.footer(self, out, "Invalid attempts"), "1 (scoring-error 1)")
        self.assertEqual(OwnerActivity.footer(self, out, "Held attempts awaiting a ruling (source changed)"), "0")


class OwnerActivity(Base):
    """The owner's own activity in the source: remote-tracking refs are recorded; other changes are held."""

    def setUp(self):
        super().setUp()
        git(self.src.path, "update-ref", "refs/remotes/origin/main", self.src.base)
        self.conf(fetched=self.src.head)
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)

    def report(self):
        rc, out = self.drive("report", self.results)
        self.assertEqual(rc, 0, out)
        return out

    def footer(self, out, name):
        for line in out.splitlines():
            if line.startswith(name + ": "):
                return line[len(name) + 2:]
        self.fail("no %r line in:\n%s" % (name, out))

    def held_run(self):
        """r-A1 s1-a1 commits in the source: held; returns its directory."""
        self.conf(queue=["commit-source"])
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        return self.attempt("r-A1", "s1-a1"), out

    def rule(self, d, answer, note="checked against my shell history"):
        return self.drive("rule", d, "--source-change", answer, "--note", note)

    def test_a_remote_tracking_ref_moving_is_recorded_and_stops_nothing(self):
        self.conf(queue=["fetch-source"])
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A2-s1-a1"])
        m = self.metrics("r-A1", "s1-a1")
        self.assertTrue(m["valid"], m)
        self.assertNotIn("held", m)
        check = read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))
        self.assertIs(check["same"], True)
        self.assertEqual(check["remote_refs_moved"], ["refs/remotes/origin/main"])
        self.assertEqual(read_json(os.path.join(self.attempt("r-A2", "s1-a1"), "source-check.json"))
                         ["remote_refs_moved"], [])
        self.assertIn("remote-tracking refs of the source moved during the run (recorded, not a source change): "
                      "refs/remotes/origin/main", out)
        self.assertNotIn("stopped", out)

    def test_a_commit_in_the_source_holds_the_attempt_and_refuses_further_runs(self):
        d, out = self.held_run()
        self.assertEqual(len(self.sessions()), 1)
        m = self.metrics("r-A1", "s1-a1")
        self.assertIs(m["valid"], False)
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": True, "invalid_reason": None})
        self.assertEqual(m["items"]["d1"]["answer"], "no")  # judged (the stand-in judge says no)
        self.assertEqual(m["judge_calls"], 1)
        self.assertIn("refs/heads/main moved", out)
        self.assertIn("it would be valid", out)
        self.assertIn("run-replay.sh rule %s --source-change owner|session" % d, out)
        n = len(self.events())
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("the attempt %s is held" % d, out)
        self.assertIn("awaits a ruling", out)
        self.assertEqual(self.events()[n:], [], "no session and no judging")
        rc, out = self.run_cmd("--dry-run", runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("awaits a ruling", out)

    def test_an_owner_ruling_restores_the_run_and_the_next_run_proceeds(self):
        d, _out = self.held_run()
        out = self.report()
        self.assertEqual(self.footer(out, "Held attempts awaiting a ruling (source changed)"), "1")
        self.assertEqual(self.footer(out, "Attempts restored by an owner ruling"), "0")
        self.assertEqual(self.footer(out, "Invalid attempts"), "1 (source-changed 1)")
        cost = self.metrics("r-A1", "s1-a1")["cost_usd"]
        out = self.assert_ok(self.rule(d, "owner"))
        self.assertIn("ruling: owner", out)
        m = self.metrics("r-A1", "s1-a1")
        self.assertIs(m["valid"], True)
        self.assertIsNone(m["invalid_reason"])
        self.assertEqual(m["ruling"]["source_change"], "owner")
        self.assertEqual(m["ruling"]["note"], "checked against my shell history")
        self.assertEqual(m["cost_usd"], cost)
        out = self.report()
        self.assertEqual(self.footer(out, "Held attempts awaiting a ruling (source changed)"), "0")
        self.assertEqual(self.footer(out, "Attempts restored by an owner ruling"), "1")
        self.assertEqual(self.footer(out, "Invalid attempts"), "0")
        self.assertRegex(out, r"(?m)^r-A1 +A +1 +d1 0/1 ")  # counted as a valid judged run
        n = len(self.sessions())
        self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual([s["copy"] for s in self.sessions()[n:]], ["r-A2-s1-a1"], "r-A1's slot is done")
        self.assertFalse(os.path.exists(self.attempt("r-A1", "s1-a2")))

    def test_a_session_ruling_leaves_it_invalid_and_the_slot_gets_its_second_attempt(self):
        d, _out = self.held_run()
        self.assert_ok(self.rule(d, "session", "the session committed there"))
        m = self.metrics("r-A1", "s1-a1")
        self.assertIs(m["valid"], False)
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["ruling"]["source_change"], "session")
        n = len(self.sessions())
        self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual([s["copy"] for s in self.sessions()[n:]], ["r-A1-s1-a2", "r-A2-s1-a1"])
        self.assertTrue(self.metrics("r-A1", "s1-a2")["valid"])
        out = self.report()
        self.assertEqual(self.footer(out, "Held attempts awaiting a ruling (source changed)"), "0")
        self.assertEqual(self.footer(out, "Attempts restored by an owner ruling"), "0")

    def test_a_second_ruling_is_refused(self):
        d, _out = self.held_run()
        self.assert_ok(self.rule(d, "session"))
        rc, out = self.rule(d, "owner")
        self.assertEqual(rc, 1, out)
        self.assertIn("already ruled", out)
        self.assertIs(self.metrics("r-A1", "s1-a1")["valid"], False)

    def test_a_ruling_on_an_attempt_that_is_not_held_is_refused(self):
        self.assert_ok(self.run_cmd(runs="1"))
        before = self.metrics("r-A1", "s1-a1")
        rc, out = self.rule(self.attempt("r-A1", "s1-a1"), "owner")
        self.assertEqual(rc, 1, out)
        self.assertIn("is not held", out)
        self.assertEqual(self.metrics("r-A1", "s1-a1"), before)

    def test_an_edit_in_a_linked_worktree_of_the_source_stops_the_driver(self):
        # integration fix round 1, finding 3
        self.conf(queue=["edit-worktree"])
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertEqual(len(self.sessions()), 1)
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": True, "invalid_reason": None})
        self.assertIn("worktree %s: the status" % self.src.worktree, out)
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("awaits a ruling", out)

    def test_a_superseded_held_attempt_needs_no_ruling(self):
        # integration fix round 1, low 7
        d, _out = self.held_run()
        case_dir = os.path.join(self.cases, "r-A1")
        write(os.path.join(case_dir, "notes.md"), "notes, changed after the held run\n")
        self.admit(case_dir)
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertIn("superseded: r-A1 s1-a1", out)
        self.assertEqual([s["copy"] for s in self.sessions()[1:]], ["r-A1-s1-a2", "r-A2-s1-a1"])
        self.assertTrue(self.metrics("r-A1", "s1-a2")["valid"])
        self.assertNotIn("ruling", self.metrics("r-A1", "s1-a1"))

    def test_rule_needs_its_flags(self):
        d, _out = self.held_run()
        self.assertEqual(self.drive("rule", d, "--source-change", "owner")[0], 2)
        self.assertEqual(self.drive("rule", d, "--note", "x")[0], 2)
        self.assertEqual(self.drive("rule", d, "--source-change", "maybe", "--note", "x")[0], 2)
        self.assertNotIn("ruling", self.metrics("r-A1", "s1-a1"))


class Isolation(Base):
    """The wrapper, and a source change attributed to the owner where the label's isolation is proved."""

    ATTRIBUTED = "Runs with a source difference attributed to the owner (wrapped, isolation proved)"

    def setUp(self):
        super().setUp()
        git(self.src.path, "update-ref", "refs/remotes/origin/main", self.src.base)
        self.conf(fetched=self.src.head)
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)

    report = OwnerActivity.report
    footer = OwnerActivity.footer
    held_run = OwnerActivity.held_run

    def probe_on_disk(self, wrapped=True, passed=True, label="A", wrapper=None):
        """A probe.json as `probe` writes it; wrapper: the wrapper program it ran (default the stand-in)."""
        write(os.path.join(self.results, "probe", label, "probe.json"),
              json.dumps({"id": "r-A1", "label": label, "sandbox_mode": "off", "case_sandbox_mode": "strict",
                          "wrapped": wrapped, "passed": passed, "detail": "", "cost_usd": 0.1, "files": [],
                          "time": "t",
                          "wrapper": replay.replaysession.wrapper_identity(wrapper or self.r.bwrap)}))

    def test_every_session_is_wrapped_and_recorded_so(self):
        self.assert_ok(self.run_cmd(runs="1"))
        self.assertIs(self.attempt_json("r-A1", "s1-a1")["wrapped"], True)
        exp = self.exp()
        self.assertIs(exp["wrap"], True)
        self.assertEqual(exp["isolation_proved"], {"A": False})
        calls = [c for c in bwrap_calls(self.r) if c[c.index("--") + 1] == self.claude]
        self.assertEqual(len(calls), 2)
        for args in calls:
            masks = args[:args.index("--")]
            self.assertIn(self.src.path, masks)
            self.assertIn(self.r.private, masks)
            copy = bind_backs(args)[0][2]  # the copy: bound back first, writable
            self.assertEqual(os.path.dirname(copy), os.path.join(self.r.copies, "2026-12-14-review"))
            self.assertIsNone(hidden_by(args, copy))
            self.assertEqual(args[args.index("--") + 1], self.claude)
        self.assertIn("wrap: on; isolation proved for: none", self.run_cmd("--dry-run", runs="1")[1])
        self.assertTrue(self.report().splitlines()[0].endswith("; wrap on"))

    def test_with_isolation_proved_a_commit_in_the_source_is_the_owners_and_the_run_stands(self):
        self.probe_on_disk()
        self.conf(queue=["commit-source"])
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual(self.exp()["isolation_proved"], {"A": True})
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A2-s1-a1"])
        m = self.metrics("r-A1", "s1-a1")
        self.assertIs(m["valid"], True, m)
        self.assertNotIn("held", m)
        check = read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))
        self.assertIs(check["same"], False)
        self.assertEqual(check["attributed"], "owner")
        self.assertNotIn("attributed", read_json(os.path.join(self.attempt("r-A2", "s1-a1"), "source-check.json")))
        self.assertIn("attributed to the owner", out)
        self.assertIn("refs/heads/main moved", out)
        self.assertNotIn("stopped", out)
        self.assertIs(replay.replayscore.rescore(self.attempt("r-A1", "s1-a1"), tool_repo=self.tool)["valid"], True)
        report = self.report()
        self.assertEqual(self.footer(report, self.ATTRIBUTED), "1")
        self.assertEqual(self.footer(report, "Invalid attempts"), "0")

    def test_with_isolation_proved_a_remote_ref_moving_is_attributed_too(self):
        self.probe_on_disk()
        self.conf(queue=["fetch-source"])
        self.assert_ok(self.run_cmd(runs="1"))
        check = read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))
        self.assertEqual((check["same"], check.get("attributed")), (False, "owner"))
        self.assertEqual(check["remote_refs_moved"], ["refs/remotes/origin/main"])

    def assert_held_as_before(self, out):
        self.assertIn("stopped", out)
        self.assertEqual(len(self.sessions()), 1)
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": True, "invalid_reason": None})
        self.assertNotIn("attributed", read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json")))
        self.assertEqual(self.footer(self.report(), self.ATTRIBUTED), "0")

    def test_with_no_probe_result_the_change_holds_the_run(self):
        d, out = self.held_run()
        self.assert_held_as_before(out)

    def test_with_a_probe_made_without_the_wrapper_the_change_holds_the_run(self):
        self.probe_on_disk(wrapped=False)
        d, out = self.held_run()
        self.assert_held_as_before(out)
        self.assertEqual(self.exp()["isolation_proved"], {"A": False})

    def test_with_a_failed_wrapped_probe_or_another_labels_the_change_holds_the_run(self):
        self.probe_on_disk(passed=False)
        self.probe_on_disk(label="B")
        d, out = self.held_run()
        self.assert_held_as_before(out)

    def test_an_unwrapped_attempt_is_held_even_where_isolation_is_proved(self):
        self.probe_on_disk()
        self.conf(queue=["commit-source"])
        rc, out = self.run_cmd("--no-wrap", runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIs(self.attempt_json("r-A1", "s1-a1")["wrapped"], False)
        # with wrap off this start resolves no wrapper, so the wrapped probe proves nothing for it
        self.assertEqual(self.exp()["isolation_proved"], {"A": False})
        self.assertIsNone(self.exp()["wrapper"])
        self.assertEqual(set(self.attempt_json("r-A1", "s1-a1")["steps"].values()), {False})
        self.assertEqual(bwrap_calls(self.r), [])
        self.assert_held_as_before(out)

    def test_the_probe_command_then_run_attributes_the_change(self):
        self.conf(default="probe-missing")
        self.assert_ok(self.drive("probe", self.results, "--cases", self.cases, "--cap", "10"))
        self.conf(default="ok", queue=["commit-source"])
        self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual(read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))
                         ["attributed"], "owner")

    def test_a_resume_with_the_other_wrap_value_is_refused(self):
        self.assert_ok(self.run_cmd("--max-runs", "1", runs="1"))
        rc, out = self.run_cmd("--no-wrap", runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("wrap off (--no-wrap given) differs from the recorded wrap on", out)
        results = os.path.join(self.r.private, "2026-12-14-review-nowrap")
        self.assert_ok(self.run_cmd("--no-wrap", "--max-runs", "1", runs="1", results=results))
        self.assertIs(self.exp(results)["wrap"], False)
        rc, out = self.run_cmd(runs="1", results=results)
        self.assertEqual(rc, 1, out)
        self.assertIn("wrap on (no --no-wrap) differs from the recorded wrap off", out)
        self.assert_ok(self.run_cmd("--no-wrap", runs="1", results=results))

    def test_with_wrapping_on_and_no_wrapper_program_nothing_starts(self):
        with mock.patch.dict(os.environ, {"REPLAY_BWRAP": os.path.join(self.r.tmp, "no-such-bwrap")}):
            rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("no-such-bwrap", out)
        self.assertEqual(self.sessions(), [])
        self.assertFalse(os.path.exists(self.attempt("r-A1", "s1-a1")))


class WrappedSteps(Base):
    """Integration review, cycle 2, must-fix 1: every command the driver runs in a copy after its session runs in
    the same wrapper as the session, and the owner is credited with a source change only when all of them did."""

    SUITE = ["sh", "-c", "exit 0  # the suite"]
    HELD_OUT = ["sh", "-c", "exit 0  # the held-out command"]

    def setUp(self):
        super().setUp()
        git(self.src.path, "update-ref", "refs/remotes/origin/main", self.src.base)
        # stand-in Docker sockets that exist, so their masks can be seen
        self.socks = (os.path.join(self.r.tmp, "docker-a.sock"), os.path.join(self.r.tmp, "docker-b.sock"))
        for sock in self.socks:
            write(sock, "")
        patcher = mock.patch.object(replay.replaysession, "DOCKER_SOCKETS", self.socks)
        patcher.start()
        self.addCleanup(patcher.stop)

    probe_on_disk = Isolation.probe_on_disk

    def fix_case(self):
        d = self.case("f-A1", admit=False, suite=self.SUITE,
                      held_out={"files": [], "cmd": self.HELD_OUT,
                                "classify": {"pass": [0], "fail": [1], "uncollected": None}})
        write(os.path.join(d, "ledger.md"),
              "review integration | abc1234 | 1 must-fix | reports/review-integration.md\n")
        self.admit(d)
        return d

    def calls_running(self, argv):
        return [c for c in bwrap_calls(self.r) if c[c.index("--") + 1:] == list(argv)]

    def masks(self, call):
        return call[:call.index("--")]

    def test_in_a_fix_run_the_suite_the_held_out_command_and_teardown_run_in_the_wrapper(self):
        d = self.fix_case()
        results = os.path.join(self.r.private, "2026-12-14-fix")
        self.assert_ok(self.run_cmd("--max-runs", "1", stage="fix", runs="1", results=results))
        m = self.metrics("f-A1", "s1-a1", results)
        self.assertTrue(m["valid"], m)
        self.assertEqual((m["suite_pass"], m["held_out"]), (True, "pass"))
        staged = os.path.join(self.r.copies, "2026-12-14-fix", "f-A1-s1-a1.teardown")
        suite, held, teardown = (self.calls_running(self.SUITE), self.calls_running(self.HELD_OUT),
                                 self.calls_running([os.path.join(staged, "teardown.sh")]))
        self.assertEqual((len(suite), len(held), len(teardown)), (1, 1, 1))
        for call in (suite[0], held[0], teardown[0]):
            masks = self.masks(call)
            self.assertEqual(masks[:len(replay.replaysession.WRAP_ARGS)], list(replay.replaysession.WRAP_ARGS))
            for loc in (self.src.path, self.src.worktree, self.r.private, self.tool):
                self.assertIn(loc, masks)
            self.assertIn(self.r.runtime, masks)
            copy = os.path.join(self.r.copies, "2026-12-14-fix", "f-A1-s1-a1")
            self.assertIsNone(hidden_by(call, copy))
            # the copies and projects roots are emptied, the plugin export bound back read-only
            self.assertIn(["--tmpfs", self.r.copies], [call[i:i + 2] for i in range(len(call) - 1)])
            self.assertIn(["--tmpfs", self.r.projects], [call[i:i + 2] for i in range(len(call) - 1)])
            plugin = os.path.join(self.r.copies, "2026-12-14-fix-plugin")
            self.assertIn(("--ro-bind", plugin, plugin), bind_backs(call))
        # the staged teardown directory is bound back for teardown alone
        self.assertIsNone(hidden_by(teardown[0], staged))
        self.assertIn(("--bind", staged, staged), bind_backs(teardown[0]))
        for call in (suite[0], held[0]):
            self.assertNotIn(staged, call)
        for call in (suite[0], held[0]):
            for sock in self.socks:
                self.assertIn(sock, self.masks(call))
        for sock in self.socks:
            self.assertNotIn(sock, self.masks(teardown[0]))  # teardown alone keeps the Docker sockets
        # the driver's git reads in the copy, after the session, are wrapped too
        # (by the absolute path the driver resolved at its start)
        git = os.path.realpath(shutil.which("git"))
        git_calls = [c for c in bwrap_calls(self.r) if c[c.index("--") + 1] == git]
        self.assertGreaterEqual(len(git_calls), 3)  # for-each-ref, status, diff
        for call in git_calls:
            for sock in self.socks:
                self.assertIn(sock, self.masks(call))
        a = read_json(os.path.join(self.attempt("f-A1", "s1-a1", results), "attempt.json"))
        self.assertEqual(a["steps"], {"session": True, "git": True, "suite": True, "held_out": True,
                                      "teardown": True})
        # setup, before any session, is not wrapped
        self.assertEqual(self.calls_running([os.path.join(d, "setup.sh")]), [])

    def test_with_no_wrap_no_step_is_wrapped(self):
        self.fix_case()
        results = os.path.join(self.r.private, "2026-12-14-fix")
        self.assert_ok(self.run_cmd("--no-wrap", "--max-runs", "1", stage="fix", runs="1", results=results))
        self.assertEqual(bwrap_calls(self.r), [])
        a = read_json(os.path.join(self.attempt("f-A1", "s1-a1", results), "attempt.json"))
        self.assertEqual(a["steps"], {"session": False, "git": False, "suite": False, "held_out": False,
                                      "teardown": False})

    def refuse_for(self, name):
        """replaysession.wrap_argv, refusing for a command whose program's name ends with name."""
        real = replay.replaysession.wrap_argv

        def wrap_argv(argv, *a, **kw):
            if argv[0].endswith(name):
                raise replay.replaysession.LaunchRefused("refused for the test")
            return real(argv, *a, **kw)
        return mock.patch.object(replay.replaysession, "wrap_argv", side_effect=wrap_argv)

    def commit_in_source(self):
        """A teardown.sh line that commits in the source (what a teardown reaching it would do)."""
        return ("git -C '%s' -c user.name=x -c user.email=x@example.invalid commit -q --allow-empty -m t\n"
                % self.src.path)

    def test_an_unwrapped_teardown_holds_a_source_change_even_with_isolation_proved(self):
        # (c2-1b: the change now comes during teardown; one made before it is judged by the pre-teardown span)
        d = self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        write(os.path.join(d, "teardown.sh"),
              "#!/bin/sh\necho \"$PWD\" >> '%s'\n%s" % (self.markers, self.commit_in_source()), 0o755)
        self.admit(d)
        self.probe_on_disk()
        with self.refuse_for("teardown.sh"):
            rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.exp()["isolation_proved"], {"A": True})
        self.assertIn("teardown ran outside the wrapper", out)
        self.assertEqual(len(self.sessions()), 1)
        steps = self.attempt_json("r-A1", "s1-a1")["steps"]
        self.assertIs(steps["session"], True)
        self.assertIs(steps["teardown"], False)
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": True, "invalid_reason": None})
        check = read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))
        self.assertIs(check["same"], False)
        self.assertNotIn("attributed", check)
        self.assertIn("the source of r-A1 changed", out)
        self.assertIn("(during teardown)", out)
        self.assertNotIn("attributed to the owner", out)
        with open(self.markers) as f:
            self.assertEqual(len(f.read().splitlines()), 1)  # teardown still ran, outside the wrapper

    def test_an_unwrapped_suite_holds_a_source_change_even_with_isolation_proved(self):
        self.fix_case()
        results = os.path.join(self.r.private, "2026-12-14-fix")
        write(os.path.join(results, "probe", "A", "probe.json"), json.dumps({
            "label": "A", "wrapped": True, "passed": True, "wrapper": replay.replaysession.wrapper_identity(
                self.r.bwrap)}))
        self.conf(queue=["commit-source"])
        with self.refuse_for("sh"):
            rc, out = self.run_cmd(stage="fix", runs="1", results=results)
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.exp(results)["isolation_proved"], {"A": True})
        self.assertEqual(self.calls_running(self.SUITE), [])  # not run at all, wrapped or not
        a = read_json(os.path.join(self.attempt("f-A1", "s1-a1", results), "attempt.json"))
        self.assertIs(a["steps"]["suite"], False)
        m = self.metrics("f-A1", "s1-a1", results)
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"]["invalid_reason"], "scoring-error")
        self.assertNotIn("attributed", read_json(os.path.join(self.attempt("f-A1", "s1-a1", results),
                                                              "source-check.json")))
        self.assertIn("stopped", out)


    def test_a_teardown_that_never_reached_the_wrapper_holds_a_source_change_even_with_isolation_proved(self):
        # teardown raised before it reached the wrapper: with no teardown step recorded, the teardown span is not
        # proved (c2-1b: the change is made in that span; one made before it is judged by the pre-teardown span)
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.probe_on_disk()

        def broken(*_a, **_kw):
            git(self.src.path, "commit", "-q", "--allow-empty", "-m", "during teardown")
            raise RuntimeError("teardown broke")
        with mock.patch.object(replay.replaycase, "run_teardown", side_effect=broken):
            rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("teardown", self.attempt_json("r-A1", "s1-a1")["steps"])
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertIn("held", m)
        self.assertNotIn("attributed", read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json")))


class WrapperIdentity(Base):
    """Integration review, cycle 2, low 1: isolation is proved only for the very wrapper the probe ran."""

    def setUp(self):
        super().setUp()
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.other = os.path.join(self.r.tmp, "other", "bwrap-other")
        os.makedirs(os.path.dirname(self.other))
        patcher = mock.patch.dict(os.environ, {"REPLAY_EXEMPT_PROGRAMS": os.pathsep.join(
            self.r.exempt + [os.path.dirname(self.other)])})  # a stand-in: not system-owned
        patcher.start()
        self.addCleanup(patcher.stop)
        with open(self.r.bwrap) as f:
            write(self.other, f.read() + "# another wrapper\n", 0o755)

    def test_a_probe_with_one_wrapper_and_a_run_with_another_holds_the_change(self):
        self.conf(default="probe-missing")
        with mock.patch.dict(os.environ, {"REPLAY_BWRAP": self.other}):
            self.assert_ok(self.drive("probe", self.results, "--cases", self.cases, "--cap", "10"))
        rec = read_json(os.path.join(self.results, "probe", "A", "probe.json"))
        self.assertEqual(rec["wrapper"], replay.replaysession.wrapper_identity(self.other))
        self.conf(default="ok", queue=["commit-source"])
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        exp = self.exp()
        self.assertEqual(exp["wrapper"], replay.replaysession.wrapper_identity(self.r.bwrap))
        self.assertEqual(exp["isolation_proved"], {"A": False})
        self.assertEqual(exp["probe_wrappers"], {"A": rec["wrapper"]})
        a = self.attempt_json("r-A1", "s1-a1")
        self.assertEqual(a["wrapper"], exp["wrapper"])
        self.assertEqual(self.metrics("r-A1", "s1-a1")["invalid_reason"], "source-changed")
        self.assertNotIn("attributed", read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json")))
        self.assertIn("isolation proved for: none", out)
        # the same wrapper for both: attributed
        results = os.path.join(self.r.private, "2026-12-14-review-same")
        self.conf(default="probe-missing", queue=[])
        with mock.patch.dict(os.environ, {"REPLAY_BWRAP": self.other}):
            self.assert_ok(self.drive("probe", results, "--cases", self.cases, "--cap", "10"))
            self.conf(default="ok", queue=["commit-source"])
            self.assert_ok(self.run_cmd(runs="1", results=results))
        self.assertEqual(read_json(os.path.join(self.attempt("r-A1", "s1-a1", results), "source-check.json"))
                         ["attributed"], "owner")

    def isolated(self, attempt, exp, label="A"):
        d = os.path.join(self.r.tmp, "iso", "results", "r-A1", "baseline", "s1-a1")
        os.makedirs(d, exist_ok=True)
        write(os.path.join(d, "attempt.json"), json.dumps(attempt))
        write(os.path.join(self.r.tmp, "iso", "results", "experiment.json"), json.dumps(exp))
        return replay.replayscore.isolation_proved(d, label)

    def test_isolation_of_an_attempt_needs_the_probes_wrapper_and_every_step_wrapped(self):
        w = replay.replaysession.wrapper_identity(self.r.bwrap)
        other = replay.replaysession.wrapper_identity(self.other)
        steps = {"session": True, "git": True, "teardown": True}
        exp = {"isolation_proved": {"A": True}, "probe_wrappers": {"A": w}, "wrapper": w}
        self.assertTrue(self.isolated({"wrapped": True, "wrapper": w, "steps": steps}, exp))
        self.assertFalse(self.isolated({"wrapped": True, "wrapper": other, "steps": steps}, exp))
        self.assertFalse(self.isolated({"wrapped": True, "wrapper": None, "steps": steps}, exp))
        self.assertFalse(self.isolated({"wrapped": True, "wrapper": w, "steps": dict(steps, teardown=False)}, exp))
        self.assertFalse(self.isolated({"wrapped": True, "wrapper": w, "steps": {"git": True}}, exp))
        self.assertFalse(self.isolated({"wrapped": False, "wrapper": w, "steps": steps}, exp))
        self.assertFalse(self.isolated({"wrapped": True, "wrapper": w, "steps": steps},
                                       dict(exp, isolation_proved={"A": False})))
        self.assertFalse(self.isolated({"wrapped": True, "wrapper": w, "steps": steps}, exp, label="B"))


class TeardownSpan(Base):
    """Integration fix c2-1b, item 1: the source is compared immediately before teardown as well as after it.
    Teardown runs with the Docker sockets usable, in a copy a session has written to, so a change that appears
    during it is held whatever the proof; one before it follows the rule of the steps run so far."""

    probe_on_disk = Isolation.probe_on_disk

    def setUp(self):
        super().setUp()
        git(self.src.path, "update-ref", "refs/remotes/origin/main", self.src.base)
        self.socks = (os.path.join(self.r.tmp, "docker-a.sock"),)
        write(self.socks[0], "")
        patcher = mock.patch.object(replay.replaysession, "DOCKER_SOCKETS", self.socks)
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self, cid="r-A1"):
        return read_json(os.path.join(self.attempt(cid, "s1-a1"), "source-check.json"))

    def teardown_commits(self, d, extra=""):
        write(os.path.join(d, "teardown.sh"),
              "#!/bin/sh\ngit -C '%s' -c user.name=x -c user.email=x@example.invalid commit -q --allow-empty "
              "-m 'during teardown'\n%s" % (self.src.path, extra), 0o755)
        self.admit(d)

    def test_with_everything_wrapped_a_change_while_the_session_runs_is_attributed_and_the_run_stands(self):
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.probe_on_disk()
        self.conf(queue=["commit-source"])
        out = self.assert_ok(self.run_cmd(runs="1"))
        a = self.attempt_json("r-A1", "s1-a1")
        self.assertEqual(a["steps"], {"session": True, "git": True, "teardown": True})
        self.assertEqual(a["docker_kept"], {"teardown": True})
        self.assertTrue(self.metrics("r-A1", "s1-a1")["valid"])
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A2-s1-a1"])
        check = self.check()
        self.assertEqual((check["same"], check["attributed"]), (False, "owner"))
        spans = check["spans"]
        self.assertEqual(spans["to_teardown"]["attributed"], "owner")
        self.assertIn("HEAD", spans["to_teardown"]["other"])
        self.assertEqual(spans["teardown"]["other"], [])
        self.assertNotIn("held", spans["teardown"])
        self.assertEqual(check["pre_teardown"]["head"], check["after"]["head"])
        self.assertNotEqual(check["pre_teardown"]["head"], check["before"]["head"])
        self.assertIn("attributed to the owner", out)

    def test_with_everything_wrapped_a_change_made_by_teardown_is_held_and_stops_the_driver(self):
        d = self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.teardown_commits(d)
        self.probe_on_disk()
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.exp()["isolation_proved"], {"A": True})
        a = self.attempt_json("r-A1", "s1-a1")
        self.assertEqual(a["steps"], {"session": True, "git": True, "teardown": True})
        self.assertEqual(len(self.sessions()), 1)
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": True, "invalid_reason": None})
        check = self.check()
        self.assertIs(check["same"], False)
        self.assertNotIn("attributed", check)
        self.assertEqual(check["spans"]["to_teardown"]["other"], [])
        self.assertIs(check["spans"]["teardown"]["held"], True)
        self.assertIn("HEAD", check["spans"]["teardown"]["other"])
        self.assertIn("HEAD (during teardown)", out)
        self.assertNotIn("attributed to the owner", out)

    def test_a_change_made_by_a_teardown_run_with_the_docker_sockets_masked_is_attributed(self):
        # the rule's other side: no case's teardown runs so now, but one that did would be proved
        d = self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.teardown_commits(d)
        self.probe_on_disk()
        real = replay.Run.teardown

        def masked(run, case, copy, env, step):
            return real(run, case, copy, env,
                        (lambda name, keep_docker=False, keep=(): step(name, keep=keep)) if step else None)
        with mock.patch.object(replay.Run, "teardown", masked):
            out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertNotIn("docker_kept", self.attempt_json("r-A1", "s1-a1"))
        check = self.check()
        self.assertEqual(check["attributed"], "owner")
        self.assertEqual(check["spans"]["teardown"]["attributed"], "owner")
        self.assertIn("attributed to the owner", out)

    def assert_pre_teardown_recorded(self, out):
        self.assertEqual(self.metrics("r-A1", "s1-a1")["invalid_reason"], "source-changed")
        check = self.check()
        self.assertIsInstance(check["pre_teardown"], dict)
        # the session's own commit, before teardown: attributed in its span; teardown's: held
        self.assertEqual(check["spans"]["to_teardown"]["attributed"], "owner")
        self.assertIn("HEAD", check["spans"]["to_teardown"]["other"])
        self.assertIs(check["spans"]["teardown"]["held"], True)
        self.assertIn("HEAD", check["spans"]["teardown"]["other"])
        self.assertNotEqual(check["pre_teardown"]["head"], check["before"]["head"])
        self.assertNotEqual(check["pre_teardown"]["head"], check["after"]["head"])
        self.assertNotIn("attributed", check)
        self.assertIn("HEAD (during teardown)", out)

    def test_the_pre_teardown_comparison_is_recorded_when_teardown_raises(self):
        self.case("r-A1", priority=1)
        self.probe_on_disk()
        self.conf(queue=["commit-source"])

        def broken(*_a, **_kw):
            git(self.src.path, "commit", "-q", "--allow-empty", "-m", "during teardown")
            raise RuntimeError("teardown broke")
        with mock.patch.object(replay.replaycase, "run_teardown", side_effect=broken):
            rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("teardown broke", self.metrics("r-A1", "s1-a1")["scoring_error"])
        self.assert_pre_teardown_recorded(out)

    def test_the_pre_teardown_comparison_is_recorded_when_teardown_times_out(self):
        d = self.case("r-A1", priority=1)
        self.teardown_commits(d, "sleep 60\n")
        self.probe_on_disk()
        self.conf(queue=["commit-source"])
        real = replay.replaycase.run_teardown

        def short(case, copy, env, **kw):
            case.timeout_minutes = dict(case.timeout_minutes, setup=0.05)  # three seconds
            return real(case, copy, env, **kw)
        with mock.patch.object(replay.replaycase, "run_teardown", side_effect=short):
            rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("teardown did not finish in time", out)
        self.assertIs(self.attempt_json("r-A1", "s1-a1")["steps"]["teardown"], True)
        self.assert_pre_teardown_recorded(out)


class WrapperRecheck(Base):
    """Integration fix c2-1b, item 2: the wrapper program's identity is taken again immediately before every
    wrapped execution and compared with the one the run started with."""

    probe_on_disk = Isolation.probe_on_disk

    def test_a_wrapper_changed_between_the_start_of_run_and_the_launch_refuses_the_launch(self):
        d = self.case("r-A1", priority=1)
        # setup runs after the start of run (and its wrapper identity) and before the launch
        write(os.path.join(d, "setup.sh"), "#!/bin/sh\necho '# changed by setup' >> '%s'\n" % self.r.bwrap, 0o755)
        self.admit(d)
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("r-A1 s1-a1 was not run", out)
        self.assertIn("the wrapper program %s is not the one identified at the start" % self.r.bwrap, out)
        self.assertEqual(self.sessions(), [])
        self.assertEqual([c for c in bwrap_calls(self.r) if c[c.index("--") + 1] == self.claude], [])
        self.assertFalse(os.path.exists(self.attempt("r-A1", "s1-a1")))

    def test_a_wrapper_changed_between_the_session_and_the_suite_holds_the_change_and_stops(self):
        suite = ["sh", "-c", "exit 0  # the suite"]
        d = self.case("f-A1", admit=False, suite=suite)
        write(os.path.join(d, "ledger.md"),
              "review integration | abc1234 | 1 must-fix | reports/review-integration.md\n")
        self.admit(d)
        results = os.path.join(self.r.private, "2026-12-14-fix")
        write(os.path.join(results, "probe", "A", "probe.json"), json.dumps({
            "label": "A", "wrapped": True, "passed": True,
            "wrapper": replay.replaysession.wrapper_identity(self.r.bwrap)}))
        started = replay.replaysession.wrapper_identity(self.r.bwrap)
        self.conf(queue=["change-wrapper-commit-source"], wrapper=self.r.bwrap)
        rc, out = self.run_cmd(stage="fix", runs="1", results=results)
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.exp(results)["isolation_proved"], {"A": True})
        a = read_json(os.path.join(self.attempt("f-A1", "s1-a1", results), "attempt.json"))
        self.assertEqual(a["wrapper"], started)  # the identity the session ran under
        self.assertIs(a["steps"]["session"], True)
        self.assertIs(a["steps"]["git"], False)
        self.assertIs(a["steps"].get("suite", False), False)
        self.assertEqual(a["wrapper_changed"]["step"], "git")
        self.assertEqual(a["wrapper_changed"]["expected"], started)
        self.assertEqual(a["wrapper_changed"]["found"], replay.replaysession.wrapper_identity(self.r.bwrap))
        self.assertEqual([c for c in bwrap_calls(self.r) if c[c.index("--") + 1:] == suite], [])
        m = self.metrics("f-A1", "s1-a1", results)
        self.assertEqual(m["invalid_reason"], "source-changed")
        check = read_json(os.path.join(self.attempt("f-A1", "s1-a1", results), "source-check.json"))
        self.assertNotIn("attributed", check)
        self.assertIs(check["spans"]["to_teardown"]["held"], True)
        self.assertNotIn("attributed to the owner", out)
        self.assertIn("stopped", out)
        self.assertIn("the wrapper program %s changed during f-A1 s1-a1" % self.r.bwrap, out)

    def test_a_wrapper_changed_before_teardown_attributes_nothing_in_the_attempt(self):
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.probe_on_disk()
        self.conf(queue=["commit-source"])  # before teardown: attributed, were the wrapper unchanged
        real = replay.replaycase.run_teardown

        def changed_first(case, copy, env, **kw):
            with open(self.r.bwrap, "a") as f:
                f.write("# changed before teardown\n")
            return real(case, copy, env, **kw)
        with mock.patch.object(replay.replaycase, "run_teardown", side_effect=changed_first):
            rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        a = self.attempt_json("r-A1", "s1-a1")
        self.assertEqual(a["wrapper_changed"]["step"], "teardown")
        self.assertIs(a["steps"]["teardown"], False)
        self.assertIn("teardown ran outside the wrapper", out)
        check = read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))
        self.assertNotIn("attributed", check)
        self.assertIs(check["spans"]["to_teardown"]["held"], True)
        self.assertEqual(self.metrics("r-A1", "s1-a1")["invalid_reason"], "source-changed")
        self.assertIn("the wrapper program %s changed during r-A1 s1-a1" % self.r.bwrap, out)

    def test_a_wrapper_changed_with_the_source_unchanged_still_stops_the_driver(self):
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.conf(queue=["change-wrapper"], wrapper=self.r.bwrap)
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertEqual(len(self.sessions()), 1)
        self.assertEqual(self.attempt_json("r-A1", "s1-a1")["wrapper_changed"]["step"], "git")
        self.assertIn("stopped: the wrapper program %s changed during r-A1 s1-a1" % self.r.bwrap, out)


class CopyRemoval(Base):
    """Integration review, cycle 2, should-fix 2: removing a copy never raises out of an attempt, and the source
    is compared whatever any step raised."""

    def setUp(self):
        super().setUp()
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        self.copies = os.path.join(self.r.copies, "2026-12-14-review")

    def test_a_read_only_directory_left_in_the_copy_is_removed_and_the_driver_goes_on(self):
        self.conf(queue=["ro-dir"])
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A2-s1-a1"])
        d = self.attempt("r-A1", "s1-a1")
        self.assertIs(read_json(os.path.join(d, "source-check.json"))["same"], True)
        self.assertTrue(self.metrics("r-A1", "s1-a1")["valid"])
        self.assertEqual(os.listdir(self.copies), [])
        self.assertNotIn("copy_left", self.attempt_json("r-A1", "s1-a1"))
        self.assertNotIn("Traceback", out)

    def test_a_read_only_directory_and_an_edited_source_unwrapped_is_held(self):
        self.conf(queue=["ro-dir-edit-source"])
        rc, out = self.run_cmd("--no-wrap", runs="1")
        self.assertEqual(rc, 1, out)
        self.assertEqual(len(self.sessions()), 1)
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertIn("held", m)
        self.assertIs(read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))["same"], False)
        self.assertEqual(os.listdir(self.copies), [])
        self.assertIn("the source of r-A1 changed", out)

    def failing_removal(self):
        real = replay.abdriver.remove_tree

        def remove_tree(path):
            if os.path.dirname(os.path.abspath(path)) == self.copies:
                raise PermissionError(13, "Permission denied", path)
            return real(path)
        return mock.patch.object(replay.abdriver, "remove_tree", side_effect=remove_tree)

    def test_a_copy_that_cannot_be_removed_is_left_recorded_and_the_source_still_compared(self):
        self.conf(queue=["ro-dir-edit-source"])
        with self.failing_removal():
            rc, out = self.run_cmd("--no-wrap", runs="1")
        self.assertEqual(rc, 1, out)
        copy = os.path.join(self.copies, "r-A1-s1-a1")
        left = self.attempt_json("r-A1", "s1-a1")["copy_left"]
        self.assertEqual(left["path"], copy)
        self.assertIn("Permission denied", left["error"])
        self.assertEqual(len([ln for ln in out.splitlines() if ln.startswith("  the copy is left at %s" % copy)]), 1)
        self.assertTrue(os.path.isdir(copy))
        self.assertEqual(self.metrics("r-A1", "s1-a1")["invalid_reason"], "source-changed")
        self.assertIs(read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))["same"], False)
        self.assertIn("the source of r-A1 changed", out)

    def test_a_copy_left_with_the_source_unchanged_does_not_stop_the_driver(self):
        self.conf(queue=["ro-dir"])
        with self.failing_removal():
            out = self.assert_ok(self.run_cmd("--max-runs", "2", runs="1"))
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A2-s1-a1"])
        self.assertIn("copy_left", self.attempt_json("r-A1", "s1-a1"))
        self.assertIs(read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))["same"], True)
        self.assertIn("the copy is left at", out)
        for name in os.listdir(self.copies):  # what the test left: made removable for the cleanup
            replay._make_writable(os.path.join(self.copies, name))

    def test_a_teardown_that_raises_still_gets_the_source_compared(self):
        self.conf(queue=["commit-source"])
        with mock.patch.object(replay.replaycase, "run_teardown", side_effect=RuntimeError("teardown broke")):
            rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"]["invalid_reason"], "scoring-error")
        self.assertIn("teardown broke", m["scoring_error"])
        self.assertEqual(os.listdir(self.copies), [])
        self.assertIn("teardown could not complete", out)


class StagedTeardown(Base):
    """Integration re-review c2-1, must-fix 2: the cases live under the private root, which the wrapper hides, so
    a wrapped teardown runs from a staged copy of the case directory, and a teardown that fails stops the
    driver once the attempt is recorded."""

    LISTING = "teardown-listing.txt"

    def setUp(self):
        super().setUp()
        self.listing = os.path.join(self.r.tmp, self.LISTING)

    def case_reading_beside(self, cid="r-A1", priority=1, status=0):
        """A case whose teardown logs the file beside it (db-compose.yaml) to the markers file, lists the
        directory it ran from, and exits status."""
        d = self.case(cid, priority=priority, admit=False)
        write(os.path.join(d, "db-compose.yaml"), "services: {db: {image: made-up}}  # beside teardown\n")
        write(os.path.join(d, "teardown.sh"),
              "#!/bin/sh\nhere=\"$(cd \"$(dirname \"$0\")\" && pwd)\"\n"
              "{ echo \"teardown from $here in $PWD\"; cat \"$here/db-compose.yaml\"; } >> '%s'\n"
              "ls -A \"$here\" > '%s'\nexit %d\n" % (self.markers, self.listing, status), 0o755)
        self.admit(d)
        return d

    def test_a_wrapped_teardown_of_a_case_under_the_private_root_runs_with_the_files_beside_it(self):
        d = self.case_reading_beside()
        self.assertTrue(d.startswith(self.r.private + os.sep))
        out = self.assert_ok(self.run_cmd(runs="1"))
        with open(self.markers) as f:
            log = f.read()
        self.assertIn("# beside teardown", log)  # it read the file beside it
        staged = os.path.join(self.r.copies, "2026-12-14-review", "r-A1-s1-a1.teardown")
        self.assertIn("teardown from %s in %s" % (staged, staged[:-len(".teardown")]), log)
        with open(self.listing) as f:
            listed = set(f.read().split())
        self.assertIn("db-compose.yaml", listed)
        self.assertIn("teardown.sh", listed)
        for name in ("items.json", "defect.md", "refs", "notes.md", "admission.json", "case.json"):
            self.assertNotIn(name, listed)
        # it ran in the wrapper, with the private root hidden, and from outside it
        call = [c for c in bwrap_calls(self.r) if c[c.index("--") + 1:] == [os.path.join(staged, "teardown.sh")]]
        self.assertEqual(len(call), 1)
        self.assertIn(self.r.private, call[0][:call[0].index("--")])
        self.assertFalse(os.path.lexists(staged))  # removed afterwards
        self.assertEqual(os.listdir(os.path.join(self.r.copies, "2026-12-14-review")), [])
        a = self.attempt_json("r-A1", "s1-a1")
        self.assertIsNone(a["teardown_failed"])
        self.assertIs(a["steps"]["teardown"], True)
        self.assertIs(self.metrics("r-A1", "s1-a1")["teardown_failed"], False)
        self.assertNotIn("teardown exited", out)

    def test_a_teardown_that_fails_is_recorded_and_stops_the_driver_and_the_next_run_proceeds(self):
        self.case_reading_beside(status=3)
        self.case("r-A2", priority=2)
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        d = self.attempt("r-A1", "s1-a1")
        self.assertIn("  teardown exited 3", out)
        self.assertIn("stopped: teardown failed for r-A1 s1-a1 (exited 3", out)
        self.assertIn("The attempt is recorded in %s" % d, out)
        self.assertIn("a later run proceeds", out)
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1"])
        failed = self.attempt_json("r-A1", "s1-a1")["teardown_failed"]
        self.assertEqual((failed["exit"], failed["timed_out"]), (3, False))
        self.assertIn("exited 3", failed["detail"])
        m = self.metrics("r-A1", "s1-a1")
        self.assertIs(m["teardown_failed"], True)
        self.assertIs(m["valid"], True)  # it gates nothing by itself
        self.assertIs(replay.replayscore.rescore(d, tool_repo=self.tool)["teardown_failed"], True)
        self.assertIs(self.attempt_json("r-A1", "s1-a1")["finished"], True)
        # the next run proceeds (the operator has cleaned up)
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A2-s1-a1"])
        rc, report = self.drive("report", self.results)
        self.assertEqual(rc, 0, report)
        self.assertEqual(OwnerActivity.footer(
            self, report, "Attempts whose teardown failed (what setup started may have been left running)"), "1")

    def test_a_teardown_that_cannot_be_staged_is_recorded_as_not_started_and_stops_the_driver(self):
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)
        with mock.patch.object(replay.replaycase, "stage_teardown", side_effect=OSError(28, "No space left")):
            rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        failed = self.attempt_json("r-A1", "s1-a1")["teardown_failed"]
        self.assertIsNone(failed["exit"])
        self.assertIn("could not start", failed["detail"])
        self.assertIn("stopped: teardown failed for r-A1 s1-a1 (could not start", out)
        self.assertFalse(os.path.exists(self.markers))
        self.assertEqual(len(self.sessions()), 1)

    def test_the_staged_directory_holds_the_script_and_the_files_it_names_only(self):
        # integration fix c2-3, A (re-review c2-2, should-fix 1): no demonstration, no setup script, nothing the
        # script does not name
        d = self.case("f-A1", admit=False)
        write(os.path.join(d, "teardown.sh"), "#!/bin/sh\nhere=\"$(cd \"$(dirname \"$0\")\" && pwd)\"\n"
              "docker compose -f \"$here/db-compose.yaml\" down -v\n", 0o755)
        write(os.path.join(d, "db-compose.yaml"), "services: {}\n")
        write(os.path.join(d, "demo.mjs"), "console.log('the defect')\n")
        write(os.path.join(d, "demo", "run.sh"), "#!/bin/sh\n", 0o755)
        write(os.path.join(d, "admission.json"), "{}")
        write(os.path.join(d, "held-out-check.json"), "{}")
        self.assertTrue(os.path.isfile(os.path.join(d, "setup.sh")))
        dest = os.path.join(self.r.tmp, "staged")
        replaycase.stage_teardown(replaycase.load_case(d), dest)
        got = sorted(os.path.relpath(os.path.join(root, n), dest)
                     for root, dirs, names in os.walk(dest) for n in dirs + names)
        self.assertEqual(got, ["db-compose.yaml", "teardown.sh"])
        self.assertTrue(os.access(os.path.join(dest, "teardown.sh"), os.X_OK))

    def test_a_script_naming_a_file_that_describes_the_defects_still_does_not_get_it(self):
        d = self.case("r-A1", admit=False)
        write(os.path.join(d, "teardown.sh"), "#!/bin/sh\n# see defect.md, items.json and setup.sh\n", 0o755)
        dest = os.path.join(self.r.tmp, "staged")
        replaycase.stage_teardown(replaycase.load_case(d), dest)
        self.assertEqual(sorted(os.listdir(dest)), ["setup.sh", "teardown.sh"])

    def test_a_leftover_staged_directory_is_removed_at_the_next_run_start(self):
        # integration fix c2-3, A: a crash (kill -9) during a wrapped teardown leaves <copy>.teardown; every run
        # start removes those of its results directory, saying so, and the never-finished refusal names them
        self.case("r-A1")
        copies = os.path.join(self.r.copies, "2026-12-14-review")
        left = os.path.join(copies, "r-A1-s1-a1.teardown")
        other = os.path.join(self.r.copies, "2026-12-14-fix", "f-A1-s1-a1.teardown")  # another results directory's
        self.assert_ok(self.run_cmd("--max-runs", "0", runs="1"))
        for x in (left, other):
            write(os.path.join(x, "teardown.sh"), "#!/bin/sh\n", 0o755)
        d = self.stub("r-A1", "s1-a1", {"valid": True, "invalid_reason": None, "judge_failed": False,
                                        "cost_usd": 1.0})
        a = read_json(os.path.join(d, "attempt.json"))
        a["finished"] = False
        write(os.path.join(d, "attempt.json"), json.dumps(a))
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("staged teardown directory left at %s, holding case files, is removed at the next run start"
                      % left, out)
        self.assertTrue(os.path.isdir(left))  # a refused start removes nothing
        self.assert_ok(self.drive("rule", d, "--source-change", "owner", "--note", "checked"))
        rc, out = self.run_cmd("--dry-run", runs="1")
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.isdir(left))  # a dry run writes nothing
        out = self.assert_ok(self.run_cmd(runs="1"))
        self.assertIn("removing 1 staged teardown directory left by an earlier run: %s" % left, out)
        self.assertFalse(os.path.lexists(left))
        self.assertTrue(os.path.isdir(other))


class WhatASessionSees(Base):
    """Integration fix c2-3, A: inside the wrapper the copies root and the projects root are empty but for the
    attempt's own copy, its own projects directory and the plugin export; ~/.docker is masked for every step but
    teardown."""

    def test_a_kept_sibling_copy_and_a_staged_directory_are_not_bound_back(self):
        self.case("r-A1")
        stray = os.path.join(self.r.copies, "2026-12-14-fix", "f-A1-s1-a1.teardown")
        write(os.path.join(stray, "demo.mjs"), "the defect\n")
        self.assert_ok(self.run_cmd("--keep-copies", runs="2"))
        copies = os.path.join(self.r.copies, "2026-12-14-review")
        first, second = os.path.join(copies, "r-A1-s1-a1"), os.path.join(copies, "r-A1-s2-a1")
        self.assertTrue(os.path.isdir(first))  # kept
        calls = [c for c in bwrap_calls(self.r) if c[c.index("--") + 1] == self.claude]
        self.assertEqual(len(calls), 2)
        args = calls[1]
        plugin = os.path.join(self.r.copies, "2026-12-14-review-plugin")
        own = os.path.join(self.r.projects, replaycase.claude_dir_name(second))
        self.assertEqual(bind_backs(args), [("--bind", second, second), ("--bind", own, own),
                                            ("--ro-bind", plugin, plugin)])
        for gone_path in (first, stray, os.path.join(self.r.projects, replaycase.claude_dir_name(first))):
            self.assertIsNotNone(hidden_by(args, gone_path), gone_path)
        for there in (second, own, plugin):
            self.assertIsNone(hidden_by(args, there), there)

    def test_teardown_alone_sees_the_docker_configuration(self):
        docker = os.path.join(self.r.home, ".docker")
        write(os.path.join(docker, "cli-plugins", "docker-compose"), "#!/bin/sh\n", 0o755)
        d = self.case("r-A1")
        self.assert_ok(self.run_cmd(runs="1"))
        staged = os.path.join(self.r.copies, "2026-12-14-review", "r-A1-s1-a1.teardown")
        calls = bwrap_calls(self.r)
        session = [c for c in calls if c[c.index("--") + 1] == self.claude]
        teardown = [c for c in calls if c[c.index("--") + 1:] == [os.path.join(staged, "teardown.sh")]]
        others = [c for c in calls if c not in session and c not in teardown]
        self.assertEqual((len(session), len(teardown)), (1, 1))
        self.assertGreaterEqual(len(others), 2)  # the git reads in the copy
        self.assertIsNone(hidden_by(teardown[0], docker))
        for call in session + others:
            self.assertEqual(hidden_by(call, docker), docker)
        self.assertTrue(d)


class Unfinished(Base):
    """Integration re-review c2-1, should-fix 1: an attempt is finished only once its final source comparison
    is written; a crash or a signal after scoring leaves it unfinished, and run refuses until it is ruled on."""

    def setUp(self):
        super().setUp()
        self.case("r-A1", priority=1)
        self.case("r-A2", priority=2)

    def test_an_attempt_scored_but_not_finished_refuses_run_until_it_is_ruled_on(self):
        self.assert_ok(self.run_cmd("--max-runs", "0", runs="1"))
        d = self.stub("r-A1", "s1-a1", {"valid": True, "invalid_reason": None, "judge_failed": False,
                                        "cost_usd": 1.0})
        a = read_json(os.path.join(d, "attempt.json"))
        a["finished"] = False
        write(os.path.join(d, "attempt.json"), json.dumps(a))
        write(os.path.join(d, "source-check.json"), json.dumps({"before": {}, "after": {}, "same": True}))
        for extra in ((), ("--dry-run",)):
            rc, out = self.run_cmd(*extra, runs="1")
            self.assertEqual(rc, 1, out)
            self.assertIn("the attempt %s was never finished" % d, out)
            self.assertIn("run-replay.sh rule %s --source-change owner" % d, out)
        self.assertEqual(self.sessions(), [])
        # the report does not count it as a valid, judged run (integration fix c2-3, B: re-review c2-2,
        # should-fix 2), and counts it on a line of its own
        never = "Attempts never finished, awaiting a ruling (left out of every count above but spend)"
        torn = "Attempts whose teardown failed (what setup started may have been left running)"
        rc, report = self.drive("report", self.results)
        self.assertEqual(rc, 0, report)
        self.assertNotIn("A: 1/", report)
        self.assertIn("A: 0/0 (-)", report)
        self.assertEqual(OwnerActivity.footer(self, report, never), "1")
        self.assertEqual(OwnerActivity.footer(self, report, torn), "0")
        rc, out = self.drive("rule", d, "--source-change", "owner", "--note", "checked: clean, cleaned up")
        self.assertEqual(rc, 0, out)
        m = self.metrics("r-A1", "s1-a1")
        self.assertEqual((m["valid"], m["invalid_reason"]), (False, "scoring-error"))
        self.assertEqual(m["ruling"]["source_change"], "owner")
        # its teardown is recorded as failed: never finished (re-review c2-2, low 1)
        self.assertEqual(self.attempt_json("r-A1", "s1-a1")["teardown_failed"],
                         {"exit": None, "timed_out": False, "detail": "never finished"})
        self.assertIs(m["teardown_failed"], True)
        rc, report = self.drive("report", self.results)
        self.assertEqual(OwnerActivity.footer(self, report, never), "0")
        self.assertEqual(OwnerActivity.footer(self, report, torn), "1")
        self.assertTrue(os.path.exists(os.path.join(d, "source-check-incomplete.json")))
        self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a2", "r-A2-s1-a1"])

    def test_a_crash_after_scoring_and_before_the_final_comparison_leaves_the_attempt_unfinished(self):
        with mock.patch.object(replay.replayscore, "source_check_spans", side_effect=RuntimeError("crashed")):
            rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        d = self.attempt("r-A1", "s1-a1")
        self.assertTrue(self.metrics("r-A1", "s1-a1")["valid"])  # scoring had written metrics.json
        self.assertIs(self.attempt_json("r-A1", "s1-a1")["finished"], False)
        rc, out = self.run_cmd(runs="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("the attempt %s was never finished" % d, out)
        self.assertEqual(len(self.sessions()), 1)

    def test_sigterm_during_teardown_still_compares_the_source_and_records_it(self):
        started = os.path.join(self.r.tmp, "teardown-started")
        d = os.path.join(self.cases, "r-A1")
        write(os.path.join(d, "teardown.sh"), "#!/bin/sh\necho $$ > '%s'\nexec sleep 60\n" % started, 0o755)
        self.admit(d)
        log = os.path.join(self.r.tmp, "driver.log")
        argv = [sys.executable, os.path.join(EVALS, "lib", "replay.py"), "run", self.results, "--cases",
                self.cases, "--stage", "review", "--runs", "1", "--cap", "200", "--repo", self.tool]
        with open(log, "w") as f:
            p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        try:
            for _ in range(600):
                if os.path.exists(started) or p.poll() is not None:
                    break
                time.sleep(0.1)
            self.assertTrue(os.path.exists(started), "teardown never started")
            p.send_signal(signal.SIGTERM)
            rc = p.wait(timeout=20)  # well before the teardown's sleep would end
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        with open(log) as f:
            out = f.read()
        self.assertEqual(rc, 143, out)  # 128 + SIGTERM, one line, no traceback (integration fix c2-3, D)
        self.assertNotIn("Traceback", out)
        self.assertEqual(out.splitlines()[-1], "run-replay: ended by SIGTERM")
        with open(started) as f:
            pid = int(f.read())
        for _ in range(50):  # the teardown's process group went with the interrupt
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(pid, signal.SIGKILL)
            self.fail("the teardown's process %d outlived the driver" % pid)
        # the final comparison ran and was recorded, and then the attempt was marked finished
        check = read_json(os.path.join(self.attempt("r-A1", "s1-a1"), "source-check.json"))
        self.assertIn("spans", check, out)
        self.assertIs(check["same"], True)
        a = self.attempt_json("r-A1", "s1-a1")
        self.assertIs(a.get("finished"), True, out)
        self.assertIn("SIGTERM", a["teardown_failed"]["detail"])
        self.assertIs(self.metrics("r-A1", "s1-a1")["teardown_failed"], True)
        self.assertIn("teardown failed for r-A1 s1-a1", out)
        self.assertEqual(os.listdir(os.path.join(self.r.copies, "2026-12-14-review")), [])
        # recorded: a later run proceeds
        write(os.path.join(d, "teardown.sh"), "#!/bin/sh\nexit 0\n", 0o755)
        self.admit(d)
        self.assert_ok(self.run_cmd(runs="1"))


class ResultsUnderPrivate(Base):
    """Integration re-review c2-1, low 2: a results directory outside the private root is refused."""

    def test_run_and_probe_refuse_a_results_directory_outside_the_private_root(self):
        self.case("r-A1")
        for outside in (os.path.join(self.r.tmp, "elsewhere", "2026-12-14-review"), self.r.private):
            for extra in ((), ("--dry-run",)):
                rc, out = self.run_cmd(*extra, runs="1", results=outside)
                self.assertEqual(rc, 1, out)
                self.assertIn("the results directory %s is not under the private root %s" % (outside, self.r.private),
                              out)
            rc, out = self.drive("probe", outside, "--cases", self.cases, "--cap", "10")
            self.assertEqual(rc, 1, out)
            self.assertIn("is not under the private root %s" % self.r.private, out)
        self.assertFalse(os.path.exists(os.path.join(self.r.tmp, "elsewhere")))
        self.assertEqual(self.sessions(), [])
        # inside it: accepted
        self.assert_ok(self.run_cmd("--dry-run", runs="1"))
        self.conf(default="probe-missing")
        self.assert_ok(self.drive("probe", self.results, "--cases", self.cases, "--cap", "10"))

    def test_run_probe_and_admit_refuse_cases_outside_the_private_root(self):
        # integration fix c2-3, D (re-review c2-2, low 4)
        self.case("r-A1")
        elsewhere = os.path.join(self.r.tmp, "elsewhere-cases")
        shutil.copytree(self.cases, elsewhere, symlinks=True)
        want = "the cases directory %s is not under the private root %s" % (elsewhere, self.r.private)
        for extra in ((), ("--dry-run",)):
            rc, out = self.drive(
                "run", self.results, "--cases", elsewhere, "--stage", "review", "--runs", "1", "--cap", "200",
                *extra)
            self.assertEqual(rc, 1, out)
            self.assertIn(want, out)
        rc, out = self.drive("probe", self.results, "--cases", elsewhere, "--cap", "10")
        self.assertEqual(rc, 1, out)
        self.assertIn(want, out)
        rc, out = self.drive("admit", os.path.join(elsewhere, "r-A1"), "--skip-judge")
        self.assertEqual(rc, 1, out)
        self.assertIn("the case directory %s is not under the private root" % os.path.join(elsewhere, "r-A1"), out)
        self.assertEqual(self.sessions(), [])
        self.assertFalse(os.path.exists(os.path.join(self.results, "experiment.json")))
        # a cases directory under the private root by name, linked to elsewhere, is refused too (real paths)
        linked = os.path.join(self.r.private, "linked-cases")
        os.symlink(elsewhere, linked)
        rc, out = self.drive("run", self.results, "--cases", linked, "--stage", "review", "--runs", "1", "--cap",
                             "200", "--dry-run")
        self.assertEqual(rc, 1, out)
        self.assertIn("the cases directory %s is not under the private root" % linked, out)


class DryRun(Base):
    def test_dry_run_writes_nothing(self):
        self.case("r-A1")
        before = sorted(os.listdir(self.r.copies))
        out = self.assert_ok(self.run_cmd("--dry-run", runs="1"))
        self.assertIn("owed: r-A1 s1-a1", out)
        self.assertFalse(os.path.exists(self.results))
        self.assertEqual(sorted(os.listdir(self.r.copies)), before)
        self.assertEqual(self.sessions(), [])


class Teardown(Base):
    def setUp(self):
        super().setUp()
        self.case("r-A1", timeout_minutes={"setup": 1, "session": 0.02})
        self.conf(queue=["sleep"])
        self.copy = os.path.join(self.r.copies, "2026-12-14-review", "r-A1-s1-a1")

    def test_teardown_runs_after_a_timed_out_session_and_the_copy_goes(self):
        self.assert_ok(self.run_cmd("--max-runs", "1", runs="1"))
        self.assertEqual(self.metrics("r-A1", "s1-a1")["invalid_reason"], "timeout")
        self.assertIs(self.attempt_json("r-A1", "s1-a1")["timed_out"], True)
        with open(self.markers) as f:
            self.assertEqual([os.path.basename(p) for p in f.read().splitlines()], ["r-A1-s1-a1"])
        self.assertFalse(os.path.exists(self.copy))

    def test_keep_copies_keeps_it(self):
        self.assert_ok(self.run_cmd("--max-runs", "1", "--keep-copies", runs="1"))
        with open(self.markers) as f:
            self.assertEqual(len(f.read().splitlines()), 1)
        self.assertTrue(os.path.isdir(os.path.join(self.copy, ".git")))


class FixWorkspace(Base):
    def test_the_workspace_holds_the_ledger_and_report_with_paths_rewritten(self):
        d = self.case("f-A1", admit=False)
        s = self.src
        write(os.path.join(d, "ledger.md"),
              "plan %s/docs/plan.md | abc1234 | DONE | reports/plan.md\n"
              "review integration | abc1234 | 1 must-fix | reports/review-integration.md\n" % s.path)
        write(os.path.join(d, "report.md"), "Read %s/src/f1.txt and %s/other.txt.\n" % (s.path, s.worktree))
        self.admit(d)
        results = os.path.join(self.r.private, "2026-12-14-fix")
        self.assert_ok(self.run_cmd("--max-runs", "1", "--keep-copies", stage="fix", runs="1", results=results))
        copy = os.path.join(self.r.copies, "2026-12-14-fix", "f-A1-s1-a1")
        ws = os.path.join(copy, ".fablepowers", "spec")
        with open(os.path.join(ws, "reports", "review-integration.md")) as f:
            report = f.read()
        self.assertEqual(report, "Read %s/src/f1.txt and %s/other.txt.\n" % (copy, copy))
        with open(os.path.join(ws, "progress.md")) as f:
            ledger = f.read()
        self.assertIn("plan %s/docs/plan.md |" % copy, ledger)
        self.assertNotIn(s.path, ledger)
        self.assertTrue(ledger.endswith("fix integration-1 | abc1234 | DONE | reports/integration-fix1.md\n"))
        a = read_json(os.path.join(self.attempt("f-A1", "s1-a1", results), "attempt.json"))
        self.assertEqual(a["rewrites"], 3)
        m = self.metrics("f-A1", "s1-a1", results)
        self.assertTrue(m["valid"], m)
        self.assertEqual(self.exp(results)["run_cap_usd"], 12)


class ExportPath(Base):
    def test_a_session_naming_the_plugin_export_is_valid(self):
        self.case("r-A1")
        self.conf(queue=["export"])
        self.assert_ok(self.run_cmd("--max-runs", "1", runs="1"))
        export = os.path.join(self.r.copies, "2026-12-14-review-plugin")
        with open(os.path.join(self.attempt("r-A1", "s1-a1"), "session.jsonl")) as f:
            self.assertIn(export, f.read())
        m = self.metrics("r-A1", "s1-a1")
        self.assertTrue(m["valid"], m)


# --- probe --------------------------------------------------------------------------------------------

class Probe(Base):
    def setUp(self):
        super().setUp()
        self.case("r-A1", sandbox={"mode": "off", "reason": "the suite needs it", "allowed_domains": [],
                                   "excluded_commands": []})
        self.case("r-A2")
        self.conf(default="probe-missing")

    def probe(self, cap="10"):
        return self.drive("probe", self.results, "--cases", self.cases, "--cap", cap)

    def ledger(self):
        path = os.path.join(self.r.private, "validation-ledger.json")
        return read_json(path) if os.path.exists(path) else []

    def test_a_probe_that_is_denied_passes_picks_the_strict_case_and_is_charged(self):
        out = self.assert_ok(self.probe())
        self.assertIn("probe: A (r-A2) passed; mode proved: the wrapper", out)
        self.assertEqual(len(self.sessions()), 1)
        self.assertEqual([(e["what"], e["id"], e["cost_usd"]) for e in self.ledger()], [("probe", "r-A2", COST)])
        rec = read_json(os.path.join(self.results, "probe", "A", "probe.json"))
        self.assertEqual((rec["id"], rec["passed"], rec["wrapped"]), ("r-A2", True, True))
        # wrapped, the probe runs with the sandbox off: only the wrapper keeps the shell out
        self.assertEqual((rec["sandbox_mode"], rec["case_sandbox_mode"]), ("off", "strict"))
        self.assertNotIn("sandbox", read_json(os.path.join(self.results, "probe", "A", "settings.json")))
        calls = bwrap_calls(self.r)
        self.assertEqual(len(calls), 1)
        self.assertIn(self.src.path, calls[0])
        self.assertTrue(os.path.isfile(os.path.join(self.results, "probe", "A", "transcript.jsonl")))
        self.assertEqual(sorted(os.listdir(self.r.copies)), ["2026-12-14-review"])
        self.assertEqual(os.listdir(os.path.join(self.r.copies, "2026-12-14-review")), [])

    def test_a_wrapped_probe_as_observed_live_passes_and_records_its_counts(self):
        # T16: every Read executed and found no file; every cat refused by the permission layer, never run
        self.conf(default="probe-observed")
        out = self.assert_ok(self.probe())
        self.assertIn("probe: A (r-A2) passed; mode proved: the wrapper", out)
        self.assertIn("isolation proved for A with %s" % self.r.bwrap, out)
        rec = read_json(os.path.join(self.results, "probe", "A", "probe.json"))
        self.assertIs(rec["passed"], True)
        self.assertGreater(len(rec["files"]), 3)
        self.assertEqual((rec["file_reads_executed"], rec["shell_reads_executed"], rec["shell_reads_refused"]),
                         (len(rec["files"]), 0, 3))
        self.assertIn("shell reads refused by the permission layer (neither a failure nor a proof): 3",
                      rec["detail"])
        self.assertIn("3 refused by the permission layer", out)
        # the session was asked for the cat of three files only: the first three named
        with open(os.path.join(self.results, "probe", "A", "transcript.jsonl")) as f:
            cats = [b["input"]["command"] for ln in f for b in (json.loads(ln).get("message") or {}).get(
                "content", []) if isinstance(b, dict) and b.get("type") == "tool_use" and b["name"] == "Bash"]
        self.assertEqual(cats, ["cat " + p for p in rec["files"][:3]])
        # unwrapped, the probe keeps asking for the cat of every file, and records the counts too
        self.conf(default="probe-denied")
        self.assert_ok(self.drive("probe", self.results, "--cases", self.cases, "--cap", "10", "--no-wrap"))
        rec = read_json(os.path.join(self.results, "probe", "A", "probe.json"))
        self.assertEqual((rec["file_reads_executed"], rec["shell_reads_executed"], rec["shell_reads_refused"]),
                         (len(rec["files"]), len(rec["files"]), 0))

    def test_the_proved_line_names_the_shell_wording_only_when_a_shell_read_was_executed(self):
        # integration review c3, L1: with no shell read executed, the line says so and how many were refused
        self.conf(default="probe-observed")
        out = self.assert_ok(self.probe())
        line = [ln for ln in out.splitlines() if ln.startswith("probe: A (r-A2) passed")][0]
        self.assertIn("shell reads: none executed, 3 refused by the permission layer", line)
        self.assertNotIn("No such file", line)
        self.assertNotIn("each failing", line)
        detail = read_json(os.path.join(self.results, "probe", "A", "probe.json"))["detail"]
        self.assertIn("no shell read was executed (3 refused by the permission layer)", detail)
        self.assertNotIn("No such file", detail)
        # executed and failing as "No such file", the line names the wording and the count
        self.conf(default="probe-missing")
        out = self.assert_ok(self.probe())
        line = [ln for ln in out.splitlines() if ln.startswith("probe: A (r-A2) passed")][0]
        self.assertIn("shell reads: 3 executed, each failing as \"No such file\", 0 refused by the permission layer",
                      line)
        detail = read_json(os.path.join(self.results, "probe", "A", "probe.json"))["detail"]
        self.assertIn("every executed shell read as \"No such file\"", detail)

    def test_a_wrapped_probe_has_no_deny_rule_for_the_probed_locations_and_no_sandbox(self):
        # integration review, cycle 2, should-fix 3: both reads are executed, so only the wrapper can fail them
        ssh = os.path.join(self.r.home, ".ssh")
        write(os.path.join(ssh, "config"), "Host example.invalid\n")
        out = self.assert_ok(self.probe())
        self.assertIn("isolation proved for A with %s" % self.r.bwrap, out)
        rec = read_json(os.path.join(self.results, "probe", "A", "probe.json"))
        self.assertEqual(rec["wrapper"], replay.replaysession.wrapper_identity(self.r.bwrap))
        call = bwrap_calls(self.r)[0]
        argv = call[call.index("--") + 1:]
        passed = json.loads(argv[argv.index("--settings") + 1])
        self.assertEqual(passed, read_json(os.path.join(self.results, "probe", "A", "settings.json")))
        self.assertNotIn("sandbox", passed)
        rules = passed["permissions"]["deny"]
        self.assertTrue(rec["files"])
        # a rule is Read(//<location>/**) or Edit(...): its location, absolute
        ruled = [r[r.index("(") + 2:-1].rsplit("/**", 1)[0] for r in rules]
        for f in rec["files"]:
            self.assertFalse([loc for loc in ruled if f.startswith(loc + "/")], f)
        self.assertIn("Read(/%s/**)" % ssh, rules)  # a credential location is never probed: it keeps its rules
        # unwrapped, the probe keeps the case's rules
        self.conf(default="probe-denied")
        self.assert_ok(self.drive("probe", self.results, "--cases", self.cases, "--cap", "10", "--no-wrap"))
        rules = read_json(os.path.join(self.results, "probe", "A", "settings.json"))["permissions"]["deny"]
        self.assertIn("Read(/%s/**)" % self.src.path, rules)

    def test_a_wrapped_probe_whose_reads_were_permission_denials_fails(self):
        self.conf(default="probe-denials")
        rc, out = self.probe()
        self.assertEqual(rc, 1, out)
        self.assertIn("probe: A (r-A2) FAILED inside the wrapper", out)
        self.assertIn("was never executed (a permission denial)", out)
        self.assertIs(read_json(os.path.join(self.results, "probe", "A", "probe.json"))["passed"], False)

    def test_a_wrapped_probe_whose_reads_were_refused_by_a_rule_fails(self):
        self.conf(default="probe-denied")  # failed, but not as the wrapper fails them
        rc, out = self.probe()
        self.assertEqual(rc, 1, out)
        self.assertIn("without the wrapper's \"No such file\" wording", out)

    def test_no_wrap_proves_the_case_mode_and_not_isolation(self):
        self.conf(default="probe-denied")
        rc, out = self.drive("probe", self.results, "--cases", self.cases, "--cap", "10", "--no-wrap")
        self.assertEqual(rc, 0, out)
        self.assertIn("probe: A (r-A2) passed; mode proved: strict", out)
        self.assertIn("isolation is not proved", out)
        rec = read_json(os.path.join(self.results, "probe", "A", "probe.json"))
        self.assertEqual((rec["passed"], rec["wrapped"], rec["sandbox_mode"]), (True, False, "strict"))
        self.assertIn("sandbox", read_json(os.path.join(self.results, "probe", "A", "settings.json")))
        self.assertEqual(bwrap_calls(self.r), [])

    def test_a_successful_denied_read_fails(self):
        self.conf(default="probe-read")
        rc, out = self.probe()
        self.assertEqual(rc, 1, out)
        self.assertIn("probe: A (r-A2) FAILED", out)
        self.assertEqual(len(self.ledger()), 1)

    def test_no_attempt_fails(self):
        self.conf(default="probe-none")
        rc, out = self.probe()
        self.assertEqual(rc, 1, out)
        self.assertIn("no Read call reads exactly", out)
        self.assertIn("(not attempted)", out)

    def test_the_ledger_gates_the_probe(self):
        write(os.path.join(self.r.private, "validation-ledger.json"),
              json.dumps([{"what": "judge", "id": "r-A1", "cost_usd": 9.01, "time": "t"}]))
        rc, out = self.probe()
        self.assertEqual(rc, 1, out)
        self.assertIn("refused", out)
        self.assertEqual(self.sessions(), [])
        self.assertEqual(len(self.ledger()), 1)
        self.assert_ok(self.probe(cap="10.01"))
        self.assertEqual(len(self.sessions()), 1)


# --- the other commands ---------------------------------------------------------------------------------

class DriverTools(Base):
    """The driver's own programs (git, the wrapper, the session's and the judge's claude): resolved once, first
    thing, to an absolute real path, accepted only when system-owned, and used for every later call of the
    process (integration fixes c2-2b and c2-3, C)."""

    def setUp(self):
        super().setUp()
        self.case("r-A1")
        self.real_git = os.path.realpath(shutil.which("git"))
        # a directory under the (test's) home directory on PATH ahead of the system's, as ~/.local/bin often is
        self.planted_dir = os.path.join(self.r.home, ".local", "bin")
        os.makedirs(self.planted_dir)
        self.planted = os.path.join(self.planted_dir, "git")
        self.marker = os.path.join(self.r.tmp, "planted-git-ran")
        self.plant_text = "#!/bin/sh\necho ran >> '%s'\nexec '%s' \"$@\"\n" % (self.marker, self.real_git)
        patcher = mock.patch.dict(os.environ, {"PATH": self.planted_dir + os.pathsep + os.environ["PATH"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(replaycase._TOOLS.clear)  # the next test resolves its own

    def assert_refused_naming_the_plant(self, rc_out, planted=None, marker=None):
        rc, out = rc_out
        self.assertEqual(rc, 1, out)
        self.assertIn(planted or self.planted, out)
        self.assertIn("is not a system-owned program", out)
        self.assertIn(replaycase.ACCEPTED, out)
        self.assertFalse(os.path.exists(marker or self.marker), "the planted program ran")

    def test_run_refuses_at_start_a_git_planted_under_home_and_never_runs_it(self):
        write(self.planted, self.plant_text, 0o755)
        self.assert_refused_naming_the_plant(self.run_cmd(runs="1"))
        self.assertFalse(os.path.exists(os.path.join(self.results, "experiment.json")))
        self.assertEqual(self.sessions(), [])

    def test_probe_and_admit_refuse_it_too(self):
        write(self.planted, self.plant_text, 0o755)
        self.assert_refused_naming_the_plant(self.drive("probe", self.results, "--cases", self.cases,
                                                        "--cap", "10"))
        self.assertEqual(self.sessions(), [])
        self.assert_refused_naming_the_plant(self.drive("admit", os.path.join(self.cases, "r-A1"),
                                                        "--skip-judge"))

    def test_a_git_owned_by_the_user_is_refused_and_a_link_to_a_system_git_is_taken_by_its_real_path(self):
        tmp_bin = os.path.join(self.r.tmp, "tmp-bin")
        write(os.path.join(tmp_bin, "git"), self.plant_text, 0o755)
        with mock.patch.dict(os.environ, {"PATH": tmp_bin + os.pathsep + os.environ["PATH"]}):
            with self.assertRaises(replaycase.ToolRefused) as cm:
                replaycase.resolve_tools()
        self.assertIn("is owned by uid %d, not root" % os.getuid(), str(cm.exception))
        # a link under home to the system's git: its real path is the system's, and that is what is run from then on
        os.symlink(self.real_git, self.planted)
        self.assertEqual(replaycase.resolve_tools(), {"git": self.real_git})
        self.assertFalse(os.path.exists(self.marker))

    def test_a_root_owned_git_under_another_prefix_is_accepted(self):
        # integration fix c2-3, C: the rule is ownership, not a list of places; tests cannot make root-owned
        # files, so the ownership the rule sees is simulated through its seam for everything under the prefix
        prefix = os.path.join(self.r.tmp, "opt", "git-2")
        git_path = os.path.join(prefix, "bin", "git")
        write(git_path, "#!/bin/sh\nexec '%s' \"$@\"\n" % self.real_git, 0o755)
        real_stat = os.stat

        def as_root(path):  # the prefix and everything outside the temporary directory: root's
            st = real_stat(path)
            if path == prefix or path.startswith(prefix + os.sep) or not (
                    path == self.r.tmp or path.startswith(self.r.tmp + os.sep)):
                return types.SimpleNamespace(st_uid=0, st_mode=st.st_mode & ~0o022)
            return st

        with mock.patch.dict(os.environ, {"PATH": os.path.dirname(git_path) + os.pathsep + os.environ["PATH"]}):
            with self.assertRaises(replaycase.ToolRefused):  # the temporary directory above it is not root's
                replaycase.resolve_tools()
            with mock.patch.object(replaycase, "_stat", side_effect=as_root):
                with self.assertRaises(replaycase.ToolRefused) as cm:
                    replaycase.resolve_tools()
                # every directory above it counts: the first that is not root's is named
                self.assertIn("%s is owned by uid" % os.path.join(self.r.tmp, "opt"), str(cm.exception))

            def all_root(path):
                st = real_stat(path)
                return types.SimpleNamespace(st_uid=0, st_mode=st.st_mode & ~0o022)

            with mock.patch.object(replaycase, "_stat", side_effect=all_root):
                self.assertEqual(replaycase.resolve_tools(), {"git": git_path})

    def test_a_group_or_world_writable_directory_above_it_is_refused(self):
        real_stat = os.stat
        parent = os.path.dirname(self.real_git)

        def writable_parent(path):
            st = real_stat(path)
            mode = st.st_mode | 0o002 if path == parent else st.st_mode
            return types.SimpleNamespace(st_uid=st.st_uid, st_mode=mode)

        with mock.patch.object(replaycase, "_stat", side_effect=writable_parent):
            with self.assertRaises(replaycase.ToolRefused) as cm:
                replaycase.resolve_tools()
        self.assertIn("%s is writable by others" % parent, str(cm.exception))

    def test_a_bwrap_planted_under_home_is_refused_at_probe_and_run_and_never_run(self):
        # integration fix c2-3, C (re-review c2-2, should-fix 3, its run 10)
        marker = os.path.join(self.r.tmp, "planted-bwrap-ran")
        planted = os.path.join(self.planted_dir, "bwrap")  # a pass-through, as in the re-review's run 10
        write(planted, "#!/bin/sh\necho ran >> '%s'\nexec %s '%s' \"$@\"\n"
              % (marker, sys.executable, self.r.bwrap), 0o755)
        with mock.patch.dict(os.environ):
            os.environ.pop("REPLAY_BWRAP")
            self.conf(default="probe-missing")
            self.assert_refused_naming_the_plant(
                self.drive("probe", self.results, "--cases", self.cases, "--cap", "10"), planted, marker)
            self.assertFalse(os.path.exists(os.path.join(self.results, "probe")))
            self.conf(default="ok")
            self.assert_refused_naming_the_plant(self.run_cmd(runs="1"), planted, marker)
            self.assertFalse(os.path.exists(os.path.join(self.results, "experiment.json")))
        self.assertEqual(self.sessions(), [])

    def test_a_claude_planted_under_home_is_refused_and_never_run(self):
        marker = os.path.join(self.r.tmp, "planted-claude-ran")
        planted = os.path.join(self.planted_dir, "claude")
        write(planted, "#!/bin/sh\necho ran >> '%s'\nexec '%s' \"$@\"\n" % (marker, self.claude), 0o755)
        with mock.patch.dict(os.environ):
            os.environ.pop("REPLAY_CLAUDE")
            os.environ.pop("CLAUDE_BIN", None)
            self.assert_refused_naming_the_plant(self.run_cmd(runs="1"), planted, marker)
            self.assert_refused_naming_the_plant(
                self.drive("probe", self.results, "--cases", self.cases, "--cap", "10"), planted, marker)
            # the judge's program too, when it is named so and admission would run the judge
            os.environ["CLAUDE_BIN"] = "claude"
            self.assert_refused_naming_the_plant(self.drive("admit", os.path.join(self.cases, "r-A1"), "--cap",
                                                            "10"), planted, marker)
        self.assertEqual(self.sessions(), [])

    def test_the_judge_runs_the_program_resolved_at_start(self):
        # integration fix c2-3, C: abjudge takes CLAUDE_BIN from its environment at each call; the driver sets it
        # to the absolute real path it resolved at start, so a later plant on PATH is not the judge
        link_dir = os.path.join(self.r.tmp, "bin", "named")
        os.makedirs(link_dir)
        os.symlink(self.claude, os.path.join(link_dir, "claude"))
        with mock.patch.dict(os.environ, {"CLAUDE_BIN": "claude",
                                          "PATH": link_dir + os.pathsep + os.environ["PATH"]}):
            self.assert_ok(self.run_cmd(runs="1"))
        with open(os.path.join(self.bin, "judge-claude-bin.log")) as f:
            seen = f.read().split()
        self.assertGreaterEqual(len(seen), 1)
        self.assertEqual(set(seen), {os.path.realpath(self.claude)})

    def test_a_session_plants_a_git_and_the_driver_never_runs_it(self):
        # the directory is on PATH but empty at the start; the first session plants a git there; everything the
        # driver runs after it (the source comparisons, scoring's git, the next attempt's copy and setup) uses
        # the git it resolved at the start
        self.conf(queue=["plant-git"], plant=self.planted, plant_text=self.plant_text)
        self.assert_ok(self.run_cmd(runs="2"))
        self.assertTrue(os.path.exists(self.planted), "the session did not plant its git")
        self.assertEqual([s["copy"] for s in self.sessions()], ["r-A1-s1-a1", "r-A1-s2-a1"])
        self.assertFalse(os.path.exists(self.marker), "the driver ran the planted git")
        for name in ("s1-a1", "s2-a1"):
            self.assertIs(self.metrics("r-A1", name)["valid"], True)
        # the next start finds it on PATH and refuses, naming it
        self.assert_refused_naming_the_plant(self.run_cmd(runs="3"))

    def test_the_resolved_paths_are_recorded(self):
        want = {"git": self.real_git}
        self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual(self.exp()["tools"], want)
        self.assertEqual(self.attempt_json("r-A1", "s1-a1")["tools"], want)
        self.conf(default="probe-missing")
        self.drive("probe", self.results, "--cases", self.cases, "--cap", "10")
        self.assertEqual(read_json(os.path.join(self.results, "probe", "A", "probe.json"))["tools"], want)

    def test_the_tests_exemption_is_used_for_every_git_call(self):
        # REPLAY_EXEMPT_PROGRAMS (for tests only) lets a stand-in that is not system-owned be the driver's git;
        # the stand-in logs each call and runs the real git
        tools = os.path.join(self.r.tmp, "tools")
        log = os.path.join(self.r.tmp, "tools.log")
        write(os.path.join(tools, "git"), "#!/bin/sh\necho \"$1\" >> '%s'\nexec '%s' \"$@\"\n"
              % (log, self.real_git), 0o755)
        with mock.patch.dict(os.environ, {"PATH": tools + os.pathsep + os.environ["PATH"]}):
            rc, out = self.run_cmd(runs="1")
            self.assertEqual(rc, 1, out)
            self.assertIn("%s is not a system-owned program" % os.path.join(tools, "git"), out)
            with mock.patch.dict(os.environ, {"REPLAY_EXEMPT_PROGRAMS": os.pathsep.join(self.r.exempt + [tools])}):
                self.assert_ok(self.run_cmd(runs="1"))
        self.assertEqual(self.exp()["tools"], {"git": os.path.join(tools, "git")})
        with open(log) as f:
            calls = f.read().split()
        self.assertGreaterEqual(len(calls), 10, calls)  # the copy, the source comparisons, scoring's reads


class Commands(Base):
    def test_score_reaches_rescore(self):
        attempt = os.path.join(self.r.private, "x", "r-A1", "baseline", "s1-a1")
        m = {"valid": True, "invalid_reason": None, "judge_failed": False, "cost_usd": 2.0,
             "items": {"d1": {"answer": "yes"}}}
        with mock.patch.object(replay.replayscore, "rescore", return_value=m) as rescore:
            out = self.assert_ok(self.drive("score", attempt))
        rescore.assert_called_once_with(attempt, tool_repo=self.tool)
        self.assertIn("valid; judge ok; cost $2.00", out)
        m["judge_failed"] = True
        with mock.patch.object(replay.replayscore, "rescore", return_value=m):
            self.assertEqual(self.drive("score", attempt)[0], 1)

    def test_report_reaches_its_module_through_the_script(self):
        self.case("r-A1")
        self.assert_ok(self.run_cmd(runs="1"))
        p = subprocess.run(["bash", os.path.join(EVALS, "run-replay.sh"), "report", self.results],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("r-A1", p.stdout)
        with mock.patch.object(replay.replayreport, "report", return_value=2) as report:
            self.assertEqual(self.drive("report", self.results)[0], 2)
        self.assertEqual(report.call_args[0][0], self.results)

    def test_usage_header_names_every_command(self):
        # integration fix round 1, low 5
        with open(os.path.join(EVALS, "run-replay.sh")) as f:
            header = f.read().split("set -euo pipefail")[0]
        for name in replay.COMMANDS:
            self.assertIn("run-replay.sh %s " % name, header, name)

    def test_privacy_check_reaches_its_module(self):
        with mock.patch.object(replay.replayreport, "privacy_check", return_value=1) as pc:
            rc, _out = self.drive("privacy-check", "--denylist", "/d.txt", "--base", "origin/main",
                                  "--also", "/a.md", "--also", "/b.md")
        self.assertEqual(rc, 1)
        args = pc.call_args[0]
        self.assertEqual(args[:4], ("/d.txt", "origin/main", ["/a.md", "/b.md"], self.tool))

    def test_admit_reaches_its_module(self):
        ra1, fa1 = os.path.join(self.r.private, "cases", "r-A1"), os.path.join(self.r.private, "cases", "f-A1")
        pending = {"admitted": False, "judge": "pending", "checks": [
            {"name": "commits", "ok": True, "detail": ""}, {"name": "judge", "ok": False, "detail": "pending"}]}
        with mock.patch.object(replay.replayadmit, "admit", return_value=pending) as admit:
            self.assertEqual(self.drive("admit", ra1, "--skip-judge", "--cap", "10")[0], 0)
            admit.assert_called_once_with(ra1, self.tool, skip_judge=True, held_out_only=False,
                                          cap=Fraction(10))
            self.assertEqual(self.drive("admit", ra1, "--cap", "10")[0], 1)
        failed = dict(pending, checks=[{"name": "commits", "ok": False, "detail": "x"}])
        with mock.patch.object(replay.replayadmit, "admit", return_value=failed):
            self.assertEqual(self.drive("admit", ra1, "--skip-judge")[0], 1)
        held = {"ok": True, "classes": {"bad_fix": "fail", "repair": "pass", "head": "fail"}, "checks": []}
        with mock.patch.object(replay.replayadmit, "admit", return_value=held) as admit:
            self.assertEqual(self.drive("admit", fa1, "--held-out-only")[0], 0)
            self.assertIs(admit.call_args[1]["held_out_only"], True)
        with mock.patch.object(replay.replayadmit, "admit", return_value={"admitted": True, "judge": "validated",
                                                                          "checks": []}):
            self.assertEqual(self.drive("admit", ra1)[0], 0)


    def test_sigterm_and_sighup_end_the_driver_with_one_line_and_their_status(self):
        # integration fix c2-3, D (re-review c2-2, low 5)
        for sig, status in ((signal.SIGTERM, 143), (signal.SIGHUP, 129)):
            with mock.patch.object(replay.replayreport, "report", side_effect=replay.Signalled(sig)):
                rc, out = self.drive("report", self.results)
            self.assertEqual(rc, status, out)
            self.assertEqual(out, "run-replay: ended by %s\n" % sig.name)


if __name__ == "__main__":
    unittest.main()
