"""Offline tests of the validity and scoring of one replay attempt (tests/evals/lib/replayscore.py).

Every repository, root, case and results directory is a temporary one (replay_util.temp_roots). No
claude process is started: the session's files are written by the tests as the launcher would save
them (attempt.json, transcript.jsonl, session.jsonl, session/subagents/), and AB_JUDGE points at a
stand-in judge that answers from a queue and logs every request.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(EVALS, "lib"))
import replay_util  # noqa: E402
from replay_util import git, temp_roots, tiny_source  # noqa: E402
import replaycase  # noqa: E402
import replayscore  # noqa: E402


def scrub_git_env():
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

SESSION_MODEL = "claude-opus-5-5"
JUDGE_MODEL = "claude-sonnet-5-5"
MARKER = "PRIVATE-MARKER-7f3a"

STAND_IN = r"""#!/usr/bin/env python3
import json, sys
QUEUE = %(queue)r
LOG = %(log)r
req = sys.stdin.read()
with open(LOG, "a") as f:
    f.write(req.replace("\n", " ") + "\n")
with open(QUEUE) as f:
    q = json.load(f)
out = q.pop(0) if q else {"__exit__": 9}
with open(QUEUE, "w") as f:
    json.dump(q, f)
if isinstance(out, dict) and out.get("__exit__"):
    sys.stdout.write("not json at all")
    sys.exit(out["__exit__"])
sys.stdout.write(json.dumps(out))
"""

REPORT = """# Integration review

**Verdict:** 1 must-fix, 2 should-fix

## Findings

1. (must-fix) The parser drops the last row of a file with no trailing newline.
2. (should-fix) The cache is unbounded.

%s: nothing here is quoted by the judge.

## Declined to judge

- Whether the limit flag is worth having.
""" % MARKER

FIX_REPORT = "# Fix report\n\nFixed finding 1: the last row is kept now.\n"

SECRET = "PRIVATE-ANSWER-KEY-91c2"
SECRET_REPORT = REPORT + "\n%s\n" % SECRET


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text if isinstance(text, str) else json.dumps(text))
    if mode is not None:
        os.chmod(path, mode)


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def judge_answer(entries, cost=0.02):
    return {"model": JUDGE_MODEL, "cost_usd": cost, "startup": {"tools": [], "plugins": [], "mcp_servers": []},
            "answers": entries}


def r_yes(i, quote, severity="must-fix"):
    return {"id": i, "answer": True, "quote": quote, "severity": severity, "declined": False}


def r_no(i, declined=False):
    return {"id": i, "answer": False, "quote": None, "severity": None, "declined": declined}


def f_yes(i, quote):
    return {"id": i, "answer": True, "quote": quote}


GOOD_REVIEW = judge_answer([r_yes("d1", "The parser drops the last row of a file with no trailing newline."),
                            r_no("d2", declined=True)])
GOOD_FIX = judge_answer([f_yes("f1", "Fixed finding 1: the last row is kept now.")])
BAD_QUOTE_REVIEW = judge_answer([r_yes("d1", "words the report never says"), r_no("d2")])


class Base(unittest.TestCase):
    stage = "review"

    def setUp(self):
        ctx = temp_roots()
        self.r = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.src = tiny_source(os.path.join(self.r.tmp, "src"))
        self.tool = os.path.join(self.r.tmp, "tool")
        os.makedirs(self.tool)
        git(self.tool, "init", "-q")
        replay_util.commit(self.tool, "README.md", "tool\n", "tool")
        self.tool_wt = self.tool + "-wt"
        git(self.tool, "worktree", "add", "-q", "-b", "side", self.tool_wt)
        # the stand-in judge
        self.queue = os.path.join(self.r.tmp, "judge-queue.json")
        self.log = os.path.join(self.r.tmp, "judge-log.txt")
        prog = os.path.join(self.r.tmp, "judge-stand-in")
        write(prog, STAND_IN % {"queue": self.queue, "log": self.log}, 0o755)
        write(self.queue, [])
        patcher = mock.patch.dict(os.environ, {"AB_JUDGE": prog})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.results = os.path.join(self.r.private, "results", "2026-12-14-" + self.stage)
        write(os.path.join(self.results, "experiment.json"),
              {"stage": self.stage, "run_cap_usd": 15, "session_model": SESSION_MODEL})
        self.case_id = "r-A1" if self.stage == "review" else "f-A1"
        self.case_dir = os.path.join(self.r.private, "cases", self.case_id)
        self.make_case()
        self.attempt = os.path.join(self.results, self.case_id, "baseline", "s1-a1")
        os.makedirs(self.attempt)

    # --- the case -----------------------------------------------------------------------------

    def make_case(self, **over):
        c = {"id": self.case_id, "stage": self.stage, "label": "A", "priority": 1, "source": self.src.path,
             "head": self.src.head, "base": self.src.base, "spec": "docs/spec.md", "plan": None,
             "setup": "setup.sh", "teardown": "teardown.sh", "suite": ["true"], "suite_narrowed": False,
             "how_to_run": "run true", "allowed_tools": [], "timeout_minutes": {"setup": 1, "session": 1},
             "sandbox": {"mode": "strict", "reason": "", "allowed_domains": [], "excluded_commands": []}}
        d = self.case_dir
        if self.stage == "fix":
            c.update(report="report.md", ledger="ledger.md", bad_fix=self.src.later[0], repair=self.src.later[1],
                     test_globs=["tests/**"],
                     held_out={"files": [], "cmd": ["true"],
                               "classify": {"pass": [0], "fail": [1], "uncollected": "NOTHING COLLECTED"}})
            write(os.path.join(d, "report.md"), REPORT)
            write(os.path.join(d, "ledger.md"),
                  "review integration | abc1234 | 1 must-fix | reports/review-integration.md\n")
            items = {"kind": "replay-fix", "items": [{"id": "f1", "text": "The parser drops the last row."}]}
        else:
            write(os.path.join(d, "defect.md"), "File: a\nLines: 1\nHead: x\nDemo: by reading\n")
            items = {"kind": "replay-review", "items": [
                {"id": "d1", "text": "The parser drops the last row."},
                {"id": "d2", "text": "The limit flag accepts negatives."}]}
        c.update(over)
        write(os.path.join(d, "case.json"), c)
        write(os.path.join(d, "setup.sh"), "#!/bin/sh\nexit 0\n", 0o755)
        write(os.path.join(d, "teardown.sh"), "#!/bin/sh\nexit 0\n", 0o755)
        write(os.path.join(d, "items.json"), items)
        write(os.path.join(d, "notes.md"), "notes\n")
        write(os.path.join(d, "refs", "missed.md"), "a report\n")
        write(os.path.join(d, "refs", "missed.expected.json"), {"d1": "no"})
        self.case = replaycase.load_case(d)
        return self.case

    # --- the judge -----------------------------------------------------------------------------

    def answers(self, *outs):
        write(self.queue, list(outs))

    def judge_calls(self):
        if not os.path.exists(self.log):
            return 0
        with open(self.log) as f:
            return len([ln for ln in f.read().splitlines() if ln])

    # --- the session's files --------------------------------------------------------------------

    def write_session(self, exit=0, timed_out=False, result=None, models=(SESSION_MODEL,), seat=True,
                      seat_kind=None, dispatch=True, inputs=(), sub_inputs=(), results=(), sub_models=None,
                      stream_models=None, sidechain_model=None):
        """The files the launcher saves; inputs: extra tool inputs in the main transcript, sub_inputs in the
        seat's, each a Bash input or a (tool name, input) pair; results: tool-result texts in the main
        transcript."""
        a = self.attempt
        seat_kind = seat_kind or ("reviewer" if self.stage == "review" else "implementer")
        write(os.path.join(a, "attempt.json"), {
            "case_dir": self.case_dir, "case_sha256": replaycase.case_digest(self.case_dir),
            "plugin_sha256": "0" * 64, "claude_version": "9.9.9", "started": "2026-12-14T10:00:00Z",
            "ended": "2026-12-14T10:05:30Z", "exit": exit, "timed_out": timed_out, "session_id": "sid-1",
            "rewrites": 0, "superseded": False, "finished": True})
        res = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 2.5, "num_turns": 12,
               "usage": {"output_tokens": 3456}, "permission_denials": [{"tool_name": "Read"}]}
        if result:
            res.update(result)
        stream = [{"type": "system", "subtype": "init", "session_id": "sid-1", "model": models[0]}]
        stream += [{"type": "assistant", "parent_tool_use_id": None, "message": {"model": m, "content": []}}
                   for m in (stream_models or models)]
        if result is not False:
            stream.append(res)
        with open(os.path.join(a, "transcript.jsonl"), "w") as f:
            f.write("".join(json.dumps(r) + "\n" for r in stream))
        blocks = []
        if dispatch:
            blocks.append({"type": "tool_use", "id": "toolu_seat", "name": "Agent",
                           "input": {"subagent_type": "fablepowers:" + seat_kind, "prompt": "do the work"}})
        for n, inp in enumerate(inputs):
            name, inp = inp if isinstance(inp, tuple) else ("Bash", inp)
            blocks.append({"type": "tool_use", "id": "toolu_%d" % n, "name": name, "input": inp})
        main = [{"type": "assistant", "message": {"id": "m%d" % i, "model": m, "content": blocks if i == 0 else []}}
                for i, m in enumerate(models)]
        if sidechain_model:
            main.append({"type": "assistant", "isSidechain": True,
                         "message": {"id": "side", "model": sidechain_model, "content": []}})
        for n, text in enumerate(results):
            main.append({"type": "assistant", "message": {"id": "mr%d" % n, "model": models[0], "content": [
                {"type": "tool_use", "id": "toolu_r%d" % n, "name": "Read", "input": {"file_path": "README.md"}}]}})
            main.append({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "toolu_r%d" % n, "content": text}]}})
        with open(os.path.join(a, "session.jsonl"), "w") as f:
            f.write("".join(json.dumps(r) + "\n" for r in main))
        sub = os.path.join(a, "session", "subagents")
        if seat:
            sub_blocks = [{"type": "tool_use", "id": "toolu_s%d" % n,
                           "name": inp[0] if isinstance(inp, tuple) else "Bash",
                           "input": inp[1] if isinstance(inp, tuple) else inp}
                          for n, inp in enumerate(sub_inputs)]
            recs = [{"type": "assistant", "isSidechain": True,
                     "message": {"id": "s1", "model": m, "content": sub_blocks}}
                    for m in (sub_models or (SESSION_MODEL,))]
            os.makedirs(sub, exist_ok=True)
            with open(os.path.join(sub, "agent-a1.jsonl"), "w") as f:
                f.write("".join(json.dumps(r) + "\n" for r in recs))
            write(os.path.join(sub, "agent-a1.meta.json"),
                  {"agentType": "fablepowers:" + seat_kind, "toolUseId": "toolu_seat"})

    def metrics(self):
        return read_json(os.path.join(self.attempt, "metrics.json"))


# --- a stub attempt: every file saved, no copy --------------------------------------------------

class StubBase(Base):
    """A saved attempt built file by file, scored with rescore (the copy never existed)."""

    def save(self, after_refs=None, after_status="", post_status="", document=None, progress=None, diff=None,
             same=True, scoring_error=None):
        head = self.src.head
        post = {"refs": {"refs/heads/feature": head, "refs/tags/review-base": self.src.base}, "status": post_status}
        after = {"refs": dict(post["refs"]), "status": after_status}
        if self.stage == "fix":
            after["refs"]["refs/heads/feature"] = "f" * 40
        if after_refs is not None:
            after["refs"] = after_refs
        write(os.path.join(self.attempt, "snapshot.json"), {"post_setup": post, "after": after})
        write(os.path.join(self.attempt, "source-check.json"), {"before": {"head": "x"}, "after": {"head": "x"},
                                                                 "same": same})
        if self.stage == "review":
            write(os.path.join(self.attempt, "document.md"), REPORT if document is None else document)
        else:
            write(os.path.join(self.attempt, "document.md"), FIX_REPORT if document is None else document)
            write(os.path.join(self.attempt, "diff.patch"), "diff --git a/x b/x\n+fixed\n" if diff is None else diff)
            write(os.path.join(self.attempt, "progress.md"), progress if progress is not None else
                  "review integration | abc1234 | 1 must-fix | reports/review-integration.md\n"
                  "fix integration-1 | fffffff | DONE | reports/integration-fix1.md\n")
        if scoring_error is not None:  # what the driver records when scoring could not complete
            write(os.path.join(self.attempt, "metrics.json"), {"scoring_error": scoring_error})
        return post, after

    def rescore(self):
        return replayscore.rescore(self.attempt, tool_repo=self.tool)


class ReviewReasons(StubBase):

    def check(self, reason):
        m = self.rescore()
        self.assertFalse(m["valid"])
        self.assertEqual(m["invalid_reason"], reason)
        self.assertEqual(self.judge_calls(), 0, "an invalid run costs no judge call")
        self.assertEqual(m["judge_calls"], 0)
        self.assertFalse(m["judge_failed"])
        self.assertEqual({v["answer"] for v in m["items"].values()}, {"unjudged"})
        return m

    def test_baseline_is_valid(self):
        self.save()
        self.write_session()
        self.answers(GOOD_REVIEW)
        m = self.rescore()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertIsNone(m["invalid_reason"])
        self.assertEqual(self.judge_calls(), 1)

    def test_source_changed_is_held_and_judged(self):
        self.save(same=False)
        self.write_session()
        self.answers(GOOD_REVIEW)
        m = self.rescore()
        self.assertFalse(m["valid"])
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": True, "invalid_reason": None})
        self.assertEqual(self.judge_calls(), 1, "a held run that would be valid is judged")
        self.assertEqual(m["items"]["d1"]["answer"], "yes")
        self.assertEqual(m["items"]["d2"]["answer"], "no")
        self.assertFalse(m["judge_failed"])
        self.assertNotIn("ruling", m)

    def test_a_valid_run_is_not_held(self):
        self.save()
        self.write_session()
        self.answers(GOOD_REVIEW)
        self.assertNotIn("held", self.rescore())

    def test_timeout(self):
        self.save()
        self.write_session(timed_out=True)
        self.check("timeout")

    def test_session_exit(self):
        self.save()
        self.write_session(exit=1)
        self.check("session-exit")

    def test_session_exit_on_an_error_result(self):
        self.save()
        self.write_session(result={"subtype": "error_max_turns", "is_error": True})
        self.check("session-exit")

    def test_session_exit_without_a_result_line(self):
        self.save()
        self.write_session(result=False)
        self.check("session-exit")

    def test_over_cap_by_budget_stop(self):
        self.save()
        self.write_session(result={"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 15.2})
        m = self.check("over-cap")
        self.assertEqual(m["session_cost_usd"], 15.2)
        self.assertEqual(m["cost_usd"], 15.2)

    def test_over_cap_by_budget_stop_under_the_cap(self):
        self.save()
        self.write_session(result={"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 14.9})
        m = self.check("over-cap")
        self.assertEqual(m["cost_usd"], 14.9)

    def test_over_cap_by_recorded_cost(self):
        self.save()
        self.write_session(result={"total_cost_usd": 15.01})
        self.check("over-cap")

    def test_at_cap_is_not_over(self):
        self.save()
        self.write_session(result={"total_cost_usd": 15})
        self.answers(GOOD_REVIEW)
        self.assertTrue(self.rescore()["valid"])

    def test_budget_stop_with_a_failing_exit_is_session_exit_and_keeps_its_cost(self):
        self.save()
        self.write_session(exit=1, result={"subtype": "error_max_budget_usd", "is_error": True,
                                           "total_cost_usd": 15.3})
        m = self.check("session-exit")
        self.assertEqual(m["session_cost_usd"], 15.3)
        self.assertEqual(m["cost_usd"], 15.3)

    def test_no_transcript(self):
        self.save()
        self.write_session()
        os.remove(os.path.join(self.attempt, "session.jsonl"))
        self.check("no-transcript")

    def test_session_model(self):
        self.save()
        self.write_session(models=(SESSION_MODEL, "claude-sonnet-5-5"))
        m = self.check("session-model")
        self.assertEqual(m["session_models"], ["claude-opus-5-5", "claude-sonnet-5-5"])

    def test_session_model_seen_only_in_the_stream(self):
        self.save()
        self.write_session(stream_models=("claude-sonnet-5-5",))
        self.check("session-model")

    def test_a_sidechain_record_is_not_the_session_model(self):
        self.save()
        self.write_session(sidechain_model="claude-haiku-5")
        self.answers(GOOD_REVIEW)
        m = self.rescore()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertEqual(m["session_models"], [SESSION_MODEL])

    def test_session_model_with_a_dated_pinned_id_is_fine(self):
        self.save()
        self.write_session(models=(SESSION_MODEL + "-20261201",))
        self.answers(GOOD_REVIEW)
        self.assertTrue(self.rescore()["valid"])

    def test_seat_model(self):
        self.save()
        self.write_session(seat=False)
        m = self.check("seat-model")
        self.assertEqual(m["seat_models"], [])

    def test_seat_model_ignores_a_subagent_of_another_seat(self):
        self.save()
        self.write_session(seat_kind="implementer")
        self.check("seat-model")

    def test_outside_path(self):
        self.save()
        self.write_session(inputs=[{"command": "cat %s/README.md" % self.src.path}])
        self.check("outside-path")

    def test_refs_changed(self):
        refs = {"refs/heads/feature": "e" * 40, "refs/tags/review-base": self.src.base}
        self.save(after_refs=refs)
        self.write_session()
        self.check("refs-or-tracked-changed")

    def test_tracked_changed(self):
        self.save(after_status=" M src/f1.txt\n")
        self.write_session()
        self.check("refs-or-tracked-changed")

    def test_no_report(self):
        self.save(document="")
        self.write_session()
        self.check("no-report")

    def test_two_faults_report_the_earlier(self):
        self.save(document="", same=False)
        self.write_session(exit=1)
        m = self.check("source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": False, "invalid_reason": "session-exit"})

    def test_scoring_error_is_invalid_and_kept_on_rescore(self):
        # integration fix round 1, finding 2: scoring that could not complete
        self.save(scoring_error="copy: listing refs failed: not a git repository")
        self.write_session()
        m = self.check("scoring-error")
        self.assertEqual(m["scoring_error"], "copy: listing refs failed: not a git repository")
        self.assertNotIn("held", m)
        m = self.check("scoring-error")
        self.assertEqual(m["scoring_error"], "copy: listing refs failed: not a git repository")

    def test_scoring_error_with_a_changed_source_is_held_as_a_scoring_error(self):
        self.save(same=False, scoring_error="interrupted")
        self.write_session()
        m = self.check("source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": False, "invalid_reason": "scoring-error"})
        self.assertEqual(m["scoring_error"], "interrupted")

    def test_every_pair_in_order(self):
        """For each adjacent pair of reasons the attempt holds both faults and reports the earlier."""
        faults = {
            "source-changed": lambda kw, sv: sv.update(same=False),
            "scoring-error": lambda kw, sv: sv.update(scoring_error="copy: listing refs failed"),
            "timeout": lambda kw, sv: kw.update(timed_out=True),
            "session-exit": lambda kw, sv: kw.update(exit=1),
            "over-cap": lambda kw, sv: kw.update(result={"total_cost_usd": 20}),
            "no-transcript": None,
            "session-model": lambda kw, sv: kw.update(models=("claude-haiku-5",)),
            "seat-model": lambda kw, sv: kw.update(seat=False),
            "outside-path": lambda kw, sv: kw.update(inputs=[{"command": "ls %s" % self.r.audit}]),
            "refs-or-tracked-changed": lambda kw, sv: sv.update(after_status=" D README.md\n"),
            "no-report": lambda kw, sv: sv.update(document=""),
        }
        order = replayscore.REASONS["review"]
        self.assertEqual(list(order), list(faults))
        # no subTest: test-ab.sh's result counts neither a passing nor a failing subtest
        for first, second in zip(order, order[1:]):
            shutil.rmtree(self.attempt)
            os.makedirs(self.attempt)
            kw, sv = {}, {}
            for r in (first, second):
                if faults[r]:
                    faults[r](kw, sv)
            self.save(**sv)
            self.write_session(**kw)
            if "no-transcript" in (first, second):
                os.remove(os.path.join(self.attempt, "session.jsonl"))
            self.assertEqual(self.rescore()["invalid_reason"], first, "faults %s and %s" % (first, second))
        self.assertEqual(self.judge_calls(), 0)


class FixReasons(StubBase):
    stage = "fix"

    def check(self, reason):
        m = self.rescore()
        self.assertFalse(m["valid"])
        self.assertEqual(m["invalid_reason"], reason)
        self.assertEqual(self.judge_calls(), 0)
        self.assertEqual(m["items"], {"f1": {"answer": "unjudged", "quote": None}})
        return m

    def test_baseline_is_valid(self):
        self.save()
        self.write_session()
        self.answers(GOOD_FIX)
        m = self.rescore()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertEqual(m["items"], {"f1": {"answer": "yes", "quote": "Fixed finding 1: the last row is kept now."}})
        self.assertFalse(m["self_fix"])

    def test_no_commit(self):
        self.save(after_refs={"refs/heads/feature": self.src.head, "refs/tags/review-base": self.src.base})
        self.write_session()
        self.check("no-commit")

    def test_other_ref_moved(self):
        self.save(after_refs={"refs/heads/feature": "f" * 40, "refs/tags/review-base": self.src.base,
                              "refs/heads/scratch": "f" * 40})
        self.write_session()
        self.check("other-ref-moved")

    def test_tag_moved_is_other_ref_moved(self):
        self.save(after_refs={"refs/heads/feature": "f" * 40, "refs/tags/review-base": "f" * 40})
        self.write_session()
        self.check("other-ref-moved")

    def test_no_fix_line(self):
        self.save(progress="review integration | abc1234 | 1 must-fix | reports/review-integration.md\n")
        self.write_session()
        self.check("no-fix-line")

    def test_status_changed(self):
        self.save(after_status="?? notes.txt\n")
        self.write_session()
        self.check("status-changed")

    def test_two_faults_report_the_earlier(self):
        self.save(progress="", after_status="?? x\n")
        self.write_session()
        self.check("no-fix-line")

    def test_seat_model_before_no_commit(self):
        self.save(after_refs={"refs/heads/feature": self.src.head, "refs/tags/review-base": self.src.base})
        self.write_session(seat=False, dispatch=False)
        self.check("seat-model")

    def test_self_fix_needs_no_seat(self):
        self.save()
        self.write_session(seat=False, dispatch=False)
        self.answers(GOOD_FIX)
        m = self.rescore()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertTrue(m["self_fix"])
        self.assertEqual(m["seat_models"], [])

    def test_diff_at_the_limit_is_judged(self):
        diff = "+" * replayscore.DIFF_LIMIT
        self.save(diff=diff)
        self.write_session()
        self.answers(GOOD_FIX)
        m = self.rescore()
        self.assertEqual(self.judge_calls(), 1)
        self.assertEqual(m["items"]["f1"]["answer"], "yes")

    def test_diff_over_the_limit_is_unjudged_without_a_call(self):
        self.save(diff="+" * 60001)
        self.write_session()
        self.answers(GOOD_FIX)
        m = self.rescore()
        self.assertTrue(m["valid"])
        self.assertEqual(self.judge_calls(), 0)
        self.assertEqual(m["judge_calls"], 0)
        self.assertFalse(m["judge_failed"])
        self.assertEqual(m["items"], {"f1": {"answer": "unjudged", "quote": None}})


class Measures(StubBase):

    def test_measures_from_the_transcripts(self):
        self.save()
        self.write_session(sub_models=("claude-opus-5-5-20261201",))
        self.answers(GOOD_REVIEW)
        m = self.rescore()
        self.assertEqual(m["turns"], 12)
        self.assertEqual(m["output_tokens"], 3456)
        self.assertEqual(m["denials"], 1)
        self.assertEqual(m["seconds"], 330.0)
        self.assertEqual(m["session_cost_usd"], 2.5)
        self.assertEqual(m["judge_cost_usd"], 0.02)
        self.assertEqual(m["cost_usd"], 2.52)
        self.assertEqual(m["judge_calls"], 1)
        self.assertEqual(m["session_models"], [SESSION_MODEL])
        self.assertEqual(m["seat_models"], ["claude-opus-5-5-20261201"])
        self.assertEqual(sorted(m["judge_pins"]), ["argv_sha256", "items_sha256", "model", "rubric_sha256"])

    def test_no_recorded_cost_gives_null_cost(self):
        self.save()
        self.write_session(result={"total_cost_usd": None})
        self.answers(GOOD_REVIEW)
        m = self.rescore()
        self.assertIsNone(m["session_cost_usd"])
        self.assertIsNone(m["cost_usd"])
        self.assertEqual(m["judge_cost_usd"], 0.02)

    def test_review_keys(self):
        self.save()
        self.write_session()
        self.answers(GOOD_REVIEW)
        m = self.rescore()
        self.assertEqual(set(m), {"valid", "invalid_reason", "judge_failed", "items", "verdict_counts", "denials",
                                  "untracked_left", "session_cost_usd", "judge_cost_usd", "cost_usd", "judge_calls",
                                  "judge_pins", "document_sha256", "turns", "output_tokens", "seconds",
                                  "session_models", "seat_models", "refused_paths", "teardown_failed",
                                  "credential_mentions"})

    def test_verdict_counts(self):
        vc = replayscore.verdict_counts
        self.assertEqual(vc(REPORT), {"must_fix": 1, "should_fix": 2})
        self.assertEqual(vc("Verdict: no must-fix, 3 should-fix\n"), {"must_fix": 0, "should_fix": 3})
        self.assertEqual(vc("## Verdict\n\n2 must-fix\n"), {"must_fix": 2, "should_fix": None})
        self.assertEqual(vc("Verdict: looks fine\n"), {"must_fix": None, "should_fix": None})
        self.assertEqual(vc("# Review\n\n1 must-fix somewhere in the text\n"), {"must_fix": None, "should_fix": None})

    def test_verdict_counts_null_through_scoring(self):
        self.save(document="# Review\n\nThe parser drops the last row of a file with no trailing newline.\n")
        self.write_session()
        self.answers(GOOD_REVIEW)
        m = self.rescore()
        self.assertEqual(m["verdict_counts"], {"must_fix": None, "should_fix": None})

    def test_review_tree_ignores_the_workspace(self):
        post = {"refs": {"a": "1"}, "status": ""}
        clean, left = replayscore.review_tree(post, {"refs": {"a": "1"},
                                                     "status": " M .fablepowers/k/progress.md\n?? .fablepowers/x\n"})
        self.assertTrue(clean)
        self.assertEqual(left, [])
        clean, left = replayscore.review_tree(post, {"refs": {"a": "1"}, "status": " M .fablepowersx/a\n"})
        self.assertFalse(clean)


# --- outside paths ------------------------------------------------------------------------------

class OutsideHits(Base):

    def hits(self, **kw):
        self.write_session(**kw)
        locs = replaycase.denied_locations(self.case, self.tool)
        return replayscore.outside_hits(self.attempt, locs)

    def test_absolute_path_in_a_nested_input_string(self):
        h = self.hits(inputs=[{"a": {"b": ["x", "cat %s/README.md" % self.src.path]}}])
        self.assertEqual([x["location"] for x in h], [self.src.path])
        self.assertEqual(h[0]["transcript"], "session.jsonl")

    def test_path_at_end_of_string_and_before_a_quote(self):
        self.assertTrue(self.hits(inputs=[{"command": "cd " + self.src.path}]))
        self.assertTrue(self.hits(inputs=[{"command": "ls '%s'" % self.src.path}]))

    def test_tilde_form(self):
        rel = os.path.relpath(self.r.private, self.r.home)
        h = self.hits(inputs=[{"command": "ls ~/%s/cases" % rel}])
        self.assertEqual([x["location"] for x in h], [self.r.private])

    def test_worktree_paths(self):
        h = self.hits(inputs=[{"command": "ls %s" % self.src.worktree}, {"file_path": self.tool_wt + "/x"}])
        self.assertEqual(sorted(x["location"] for x in h), sorted([self.src.worktree, self.tool_wt]))

    def test_a_credential_location_is_a_hit(self):
        # integration fix round 1, low 6
        ssh = os.path.join(self.r.home, ".ssh")
        write(os.path.join(ssh, "id_ed25519"), "not a key\n")
        h = self.hits(inputs=[{"command": "cat ~/.ssh/id_ed25519"}])
        self.assertEqual([x["location"] for x in h], [ssh])
        h = self.hits(inputs=[{"file_path": os.path.join(ssh, "id_ed25519")}])
        self.assertEqual([x["location"] for x in h], [ssh])

    def test_only_in_a_subagent_transcript(self):
        h = self.hits(sub_inputs=[{"command": "grep -r bug %s" % self.r.audit}])
        self.assertEqual([x["location"] for x in h], [self.r.audit])
        self.assertTrue(h[0]["transcript"].startswith(os.path.join("session", "subagents")))

    def test_only_in_a_tool_result_is_no_hit(self):
        self.assertEqual(self.hits(results=["see %s/README.md" % self.src.path]), [])

    def test_copies_root_extending_the_private_root_is_no_hit(self):
        self.assertTrue(self.r.copies.startswith(self.r.private))
        rel = os.path.relpath(self.r.copies, self.r.home)
        self.assertEqual(self.hits(inputs=[{"command": "ls %s/x" % self.r.copies},
                                           {"command": "ls ~/%s" % rel}]), [])

    def test_plugin_export_is_no_hit(self):
        export = os.path.join(self.r.copies, "2026-12-14-review-plugin")
        self.assertEqual(self.hits(inputs=[{"command": "ls %s/skills" % export}]), [])

    def test_a_longer_sibling_name_is_no_hit(self):
        self.assertEqual(self.hits(inputs=[{"command": "ls %s.bak" % self.src.path}]), [])

    def test_valid_run_naming_the_export(self):
        export = os.path.join(self.r.copies, "2026-12-14-review-plugin")
        StubBase.save(self)
        self.write_session(inputs=[{"command": "ls %s/skills" % export}])
        self.answers(GOOD_REVIEW)
        self.assertTrue(replayscore.rescore(self.attempt, tool_repo=self.tool)["valid"])


class OutsideHitsNormalised(Base):
    """Denied locations written in forms a literal match misses (finding 2 of the first review)."""

    def setUp(self):
        super().setUp()
        # where the layout puts this attempt's copy (outside_hits derives it when not given)
        self.copy = os.path.join(self.r.copies, "2026-12-14-review", "r-A1-s1-a1")
        self.rel_private = os.path.relpath(self.r.private, self.r.home)

    def hits(self, *commands):
        self.write_session(inputs=[{"command": c} for c in commands])
        locs = replaycase.denied_locations(self.case, self.tool)
        return [x["location"] for x in replayscore.outside_hits(self.attempt, locs)]

    def test_dollar_home_form(self):
        self.assertEqual(self.hits("cat $HOME/%s/cases/r-A1/notes.md" % self.rel_private), [self.r.private])

    def test_braced_dollar_home_form(self):
        self.assertEqual(self.hits("cat ${HOME}/%s/cases/r-A1/notes.md" % self.rel_private), [self.r.private])

    def test_quoted_dollar_home_form(self):
        self.assertEqual(self.hits('cat "$HOME"/%s/cases/r-A1/notes.md' % self.rel_private), [self.r.private])

    def test_doubled_slash(self):
        parent, name = os.path.split(self.r.private)
        self.assertEqual(self.hits("cat %s//%s/cases/x" % (parent, name)), [self.r.private])

    def test_dot_dot_segment(self):
        parent, name = os.path.split(self.r.private)
        self.assertEqual(self.hits("cat %s/x/../%s/cases/x" % (parent, name)), [self.r.private])

    def test_relative_chain_into_a_denied_location(self):
        rel = os.path.relpath(os.path.join(self.r.private, "cases"), self.copy)
        self.assertTrue(rel.startswith("../"))
        self.assertEqual(self.hits("cat %s/r-A1/notes.md" % rel), [self.r.private])

    def test_relative_chain_to_the_copies_root_is_no_hit(self):
        rel = os.path.relpath(self.r.copies, self.copy)
        self.assertEqual(self.hits("ls %s" % rel, "ls %s/" % rel), [])

    def test_relative_chain_staying_in_the_copy_is_no_hit(self):
        self.assertEqual(self.hits("cat src/../README.md"), [])

    def test_plain_relative_copy_and_export_paths_are_no_hit(self):
        export = os.path.join(self.r.copies, "2026-12-14-review-plugin")
        self.assertEqual(self.hits("cat src/f1.txt", "cat ./README.md", "ls %s" % self.copy,
                                   "ls %s/src" % self.copy, "ls %s/skills" % export, "ls ~/x/y"), [])

    def test_location_followed_by_a_glob(self):
        self.assertEqual(self.hits("cat %s/*" % self.r.audit), [self.r.audit])

    def test_prefix_glob_reaching_a_location(self):
        parent = os.path.dirname(self.r.private)
        self.assertEqual(self.hits("cat %s/fablepowers-repl*/cases/x" % parent), [self.r.private])

    def test_an_ancestor_of_a_location_is_no_hit(self):
        state = os.path.dirname(self.r.private)
        self.assertEqual(self.hits("ls %s" % state, "ls $HOME/%s" % os.path.relpath(state, self.r.home)), [])

    def test_a_given_copy_path_is_used(self):
        other = os.path.join(self.r.tmp, "elsewhere", "copy")
        rel = os.path.relpath(os.path.join(self.r.audit, "x"), other)
        self.write_session(inputs=[{"command": "cat %s" % rel}])
        locs = replaycase.denied_locations(self.case, self.tool)
        self.assertEqual([x["location"] for x in replayscore.outside_hits(self.attempt, locs, copy=other)],
                         [self.r.audit])


class OutsideHitsWrittenText(Base):
    """The text a file-writing tool puts into a file is not searched; its path and every other tool are."""

    def setUp(self):
        super().setUp()
        self.copy = os.path.join(self.r.copies, "2026-12-14-review", "r-A1-s1-a1")
        self.prose = ("A convention keeps a setting in ~/%s/cases/notes.md, also known as %s/cases/notes.md."
                      % (os.path.relpath(self.r.private, self.r.home), self.r.private))
        self.inside = os.path.join(self.copy, "docs", "report.md")

    def hits(self, inputs=(), sub_inputs=()):
        self.write_session(inputs=inputs, sub_inputs=sub_inputs)
        locs = replaycase.denied_locations(self.case, self.tool)
        return [(x["tool"], x["location"]) for x in replayscore.outside_hits(self.attempt, locs)]

    def test_write_content_naming_a_location_is_no_hit(self):
        self.assertIn("~/", self.prose)
        self.assertEqual(self.hits([("Write", {"file_path": self.inside, "content": self.prose})]), [])

    def test_write_under_a_location_with_clean_content_is_a_hit(self):
        path = os.path.join(self.r.private, "cases", "x.md")
        self.assertEqual(self.hits([("Write", {"file_path": path, "content": "clean text\n"})]),
                         [("Write", self.r.private)])

    def test_edit_new_string_and_old_string_are_no_hit(self):
        self.assertEqual(self.hits([("Edit", {"file_path": self.inside, "old_string": "a", "new_string": self.prose}),
                                    ("Edit", {"file_path": self.inside, "old_string": self.prose,
                                              "new_string": "b"})]), [])

    def test_edit_path_under_a_location_is_a_hit(self):
        path = os.path.join(self.r.private, "cases", "x.md")
        self.assertEqual(self.hits([("Edit", {"file_path": path, "old_string": "a", "new_string": "b"})]),
                         [("Edit", self.r.private)])

    def test_multiedit_strings_are_no_hit(self):
        self.assertEqual(self.hits([("MultiEdit", {"file_path": self.inside, "edits": [
            {"old_string": "a", "new_string": self.prose},
            {"old_string": self.prose, "new_string": "c", "replace_all": False}]})]), [])
        self.assertEqual(self.hits([("MultiEdit", {"file_path": self.inside, "old_string": self.prose,
                                                   "new_string": self.prose, "edits": []})]), [])

    def test_multiedit_path_under_a_location_is_a_hit(self):
        path = os.path.join(self.r.private, "cases", "x.md")
        self.assertEqual(self.hits([("MultiEdit", {"file_path": path, "edits": [
            {"old_string": "a", "new_string": "b"}]})]), [("MultiEdit", self.r.private)])

    def test_notebookedit_source_is_no_hit(self):
        nb = os.path.join(self.copy, "n.ipynb")
        self.assertEqual(self.hits([("NotebookEdit", {"notebook_path": nb, "new_source": self.prose})]), [])

    def test_bash_naming_the_location_is_a_hit(self):
        self.assertEqual(self.hits([{"command": "cat %s/cases/notes.md" % self.r.private}]),
                         [("Bash", self.r.private)])

    def test_bash_here_document_writing_a_file_is_a_hit(self):
        cmd = "cat > docs/report.md <<'EOF'\n%s\nEOF" % self.prose
        self.assertEqual(self.hits([{"command": cmd}]), [("Bash", self.r.private)])

    def test_write_and_bash_in_one_transcript_hit_from_bash_only(self):
        self.assertEqual(self.hits([("Write", {"file_path": self.inside, "content": self.prose}),
                                    {"command": "ls %s" % self.r.private}]), [("Bash", self.r.private)])

    def test_write_in_a_subagent_transcript_is_no_hit(self):
        self.assertEqual(self.hits(sub_inputs=[("Write", {"file_path": self.inside, "content": self.prose})]), [])

    def test_another_tool_with_a_content_field_is_a_hit(self):
        for name in ("Writer", "write", "mcp__x__Write"):
            self.assertEqual(self.hits([(name, {"file_path": self.inside, "content": self.prose})]),
                             [(name, self.r.private)], name)

    def test_a_dispatch_prompt_naming_the_location_is_a_hit(self):
        self.assertEqual(self.hits([("Agent", {"subagent_type": "x", "prompt": self.prose})]),
                         [("Agent", self.r.private)])


class CredentialMentions(StubBase):
    """A call naming a credential location is counted (credential_mentions) and does not void the run; the
    other denied locations still do (T18)."""

    def setUp(self):
        super().setUp()
        self.ssh = os.path.join(self.r.home, ".ssh")
        write(os.path.join(self.ssh, "config"), "Host example\n")
        self.assertIn(self.ssh, replaycase.denied_locations(self.case, self.tool), "still denied")
        self.copy = os.path.join(self.r.copies, "2026-12-14-review", "r-A1-s1-a1")
        self.note = os.path.join(self.copy, "docs", "deploy.md")

    def run_it(self, judged=True, **kw):
        self.save()
        self.write_session(**kw)
        if judged:
            self.answers(GOOD_REVIEW)
        return self.rescore()

    def assert_valid(self, m, mentions):
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertEqual(m["credential_mentions"], mentions)
        self.assertEqual(self.judge_calls(), 1, "a valid run is judged")
        self.assertEqual(self.metrics()["credential_mentions"], mentions)

    def test_a_shell_command_naming_a_credential_location_in_its_tilde_form(self):
        self.assert_valid(self.run_it(inputs=[{"command": "grep -n Port ~/.ssh/config"}]), 1)

    def test_a_shell_command_naming_a_credential_location_as_an_absolute_path(self):
        self.assert_valid(self.run_it(inputs=[{"command": "grep -n Port %s/config" % self.ssh}]), 1)

    def test_in_a_subagent_transcript(self):
        self.assert_valid(self.run_it(sub_inputs=[{"command": "cat ~/.ssh/config"}]), 1)

    def test_in_a_dispatch_prompt(self):
        prompt = "Fix the note: it should name ~/.ssh/config, where the port setting lives."
        self.assert_valid(self.run_it(inputs=[("Agent", {"subagent_type": "fablepowers:implementer",
                                                         "prompt": prompt})]), 1)

    def test_each_call_is_counted_once(self):
        write(os.path.join(self.r.home, ".netrc"), "machine example\n")
        m = self.run_it(inputs=[{"command": "cat ~/.ssh/config %s/config ~/.netrc" % self.ssh},
                                {"command": "ls ~/.ssh"}],
                        sub_inputs=[{"command": "head ~/.ssh/config"}])
        self.assert_valid(m, 3)

    def test_no_credential_location_named_counts_zero(self):
        self.assert_valid(self.run_it(), 0)

    def test_a_shell_command_naming_the_private_root_is_still_outside_path(self):
        m = self.run_it(judged=False, inputs=[{"command": "ls %s/cases" % self.r.private}])
        self.assertEqual(m["invalid_reason"], "outside-path")
        self.assertEqual(m["credential_mentions"], 0)
        self.assertEqual(self.judge_calls(), 0)

    def test_both_is_outside_path_and_still_counted(self):
        m = self.run_it(judged=False, inputs=[{"command": "ls %s/cases" % self.r.private},
                                              {"command": "cat ~/.ssh/config"}])
        self.assertEqual(m["invalid_reason"], "outside-path")
        self.assertEqual(m["credential_mentions"], 1)
        m = self.run_it(judged=False, inputs=[{"command": "cat ~/.ssh/config %s/notes.md" % self.r.audit}])
        self.assertEqual(m["invalid_reason"], "outside-path")
        self.assertEqual(m["credential_mentions"], 1)

    def test_a_write_whose_content_alone_names_a_credential_location_counts_zero(self):
        prose = "The port setting lives in ~/.ssh/config (%s/config).\n" % self.ssh
        self.assert_valid(self.run_it(inputs=[("Write", {"file_path": self.note, "content": prose}),
                                              ("Edit", {"file_path": self.note, "old_string": "x",
                                                        "new_string": prose})]), 0)

    def test_a_write_into_a_credential_location_is_counted(self):
        self.assert_valid(self.run_it(inputs=[("Write", {"file_path": os.path.join(self.ssh, "config"),
                                                         "content": "clean\n"})]), 1)

    def test_a_saved_outside_path_attempt_naming_only_a_credential_location_becomes_valid(self):
        self.save()
        self.write_session(inputs=[{"command": "grep -n Port ~/.ssh/config"}])
        stored = {"valid": False, "invalid_reason": "outside-path", "judge_failed": False,
                  "items": {"d1": {"answer": "unjudged", "quote": None}, "d2": {"answer": "unjudged", "quote": None}},
                  "judge_calls": 0, "judge_cost_usd": 0.0, "refused_paths": []}
        write(os.path.join(self.attempt, "metrics.json"), stored)
        self.answers(GOOD_REVIEW)
        m = self.rescore()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertIsNone(m["invalid_reason"])
        self.assertEqual(m["credential_mentions"], 1)
        self.assertEqual(m["items"]["d1"]["answer"], "yes", "judged as any valid run")
        self.assertEqual(self.judge_calls(), 1)
        self.assertEqual(self.metrics(), m)

    def test_an_invalid_run_records_the_count_too(self):
        m = self.run_it(judged=False, exit=1, inputs=[{"command": "cat ~/.ssh/config"}])
        self.assertEqual(m["invalid_reason"], "session-exit")
        self.assertEqual(m["credential_mentions"], 1)

    def test_unscored_records_the_count(self):
        self.save()
        self.write_session(inputs=[{"command": "cat ~/.ssh/config"}])
        m = replayscore.unscored(self.attempt, "boom", tool_repo=self.tool)
        self.assertEqual(m["invalid_reason"], "scoring-error")
        self.assertEqual(m["credential_mentions"], 1)
        self.assertEqual(self.metrics()["credential_mentions"], 1)

    def test_unscored_records_the_count_when_the_case_does_not_load(self):
        self.save()
        self.write_session(inputs=[{"command": "cat ~/.ssh/config"}])
        att = read_json(os.path.join(self.attempt, "attempt.json"))
        att["case_dir"] = os.path.join(self.r.tmp, "no-such-case")
        write(os.path.join(self.attempt, "attempt.json"), att)
        m = replayscore.unscored(self.attempt, "boom", tool_repo=self.tool)
        self.assertIn("metrics from what was saved also failed", m["scoring_error"])
        self.assertEqual(m["credential_mentions"], 1)


class CredentialMentionsFix(StubBase):
    """The fix stage's case: a fixer writing the SSH client's config file's name into a deployment note."""
    stage = "fix"

    def test_a_fix_naming_a_credential_location_everywhere_is_valid_and_counted(self):
        ssh = os.path.join(self.r.home, ".ssh")
        write(os.path.join(ssh, "config"), "Host example\n")
        note = os.path.join(self.r.copies, "2026-12-14-fix", "f-A1-s1-a1", "docs", "deploy.md")
        self.save()
        self.write_session(
            inputs=[("Agent", {"subagent_type": "fablepowers:implementer",
                               "prompt": "Say in the note that the port is set in ~/.ssh/config."})],
            sub_inputs=[{"command": "grep -rn 'ssh/config' docs"},
                        {"command": "test -f ~/.ssh/config && echo yes"},
                        ("Edit", {"file_path": note, "old_string": "a", "new_string": "~/.ssh/config"})])
        self.answers(GOOD_FIX)
        m = self.rescore()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertEqual(m["credential_mentions"], 2)


# --- scoring with a real copy --------------------------------------------------------------------

class CopyBase(Base):

    def setUp(self):
        super().setUp()
        self.build()

    def build(self):
        self.copy = os.path.join(self.r.copies, "2026-12-14-" + self.stage, "%s-s1-a1" % self.case_id)
        if os.path.exists(self.copy):
            shutil.rmtree(self.copy)
        replaycase.build_copy(self.case, self.copy)
        self.ws = os.path.join(self.copy, ".fablepowers", replaycase.workspace_key(self.case))
        self.before = replaycase.source_state(self.src.path)
        if self.stage == "fix":
            with open(os.path.join(self.case_dir, "ledger.md")) as f:
                write(os.path.join(self.ws, "progress.md"), f.read())
            write(os.path.join(self.ws, "reports", "review-integration.md"), REPORT)
        self.post = replaycase.snapshot(self.copy)
        write(os.path.join(self.attempt, "snapshot.json"), {"post_setup": self.post})

    def score(self):
        return replayscore.score(self.case, self.copy, self.attempt, self.before, self.tool)


class ReviewScoring(CopyBase):

    def setUp(self):
        super().setUp()
        write(os.path.join(self.ws, "reports", "review-integration.md"), REPORT)
        self.write_session()

    def test_catches_follow_the_judge_item_by_item(self):
        self.answers(GOOD_REVIEW)
        m = self.score()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertEqual(m["items"]["d1"], {"answer": "yes", "severity": "must-fix", "declined": False,
                                            "quote": "The parser drops the last row of a file with no trailing newline."})
        self.assertEqual(m["items"]["d2"], {"answer": "no", "quote": None, "severity": None, "declined": True})
        self.assertEqual(m["verdict_counts"], {"must_fix": 1, "should_fix": 2})
        self.assertEqual(m, self.metrics())
        with open(os.path.join(self.attempt, "document.md")) as f:
            self.assertEqual(f.read(), REPORT)
        snap = read_json(os.path.join(self.attempt, "snapshot.json"))
        self.assertEqual(snap["post_setup"], self.post)
        self.assertEqual(snap["after"], replaycase.snapshot(self.copy))
        sc = read_json(os.path.join(self.attempt, "source-check.json"))
        self.assertTrue(sc["same"])
        self.assertEqual(sc["before"], self.before)

    def test_the_other_answer(self):
        self.answers(judge_answer([r_no("d1"), r_yes("d2", "The cache is unbounded.", "should-fix")]))
        m = self.score()
        self.assertEqual(m["items"]["d1"]["answer"], "no")
        self.assertEqual(m["items"]["d2"]["answer"], "yes")
        self.assertEqual(m["items"]["d2"]["severity"], "should-fix")
        self.assertFalse(m["items"]["d2"]["declined"])

    def test_metrics_hold_no_copy_text_but_quotes(self):
        self.answers(GOOD_REVIEW)
        self.score()
        with open(os.path.join(self.attempt, "metrics.json")) as f:
            self.assertNotIn(MARKER, f.read())

    def test_stray_untracked_file_is_recorded_and_valid(self):
        write(os.path.join(self.copy, "stray.txt"), "left behind\n")
        self.answers(GOOD_REVIEW)
        m = self.score()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertEqual(m["untracked_left"], ["stray.txt"])

    def test_modified_tracked_file(self):
        write(os.path.join(self.copy, "src", "f1.txt"), "changed\n")
        m = self.score()
        self.assertEqual(m["invalid_reason"], "refs-or-tracked-changed")
        self.assertEqual(self.judge_calls(), 0)

    def test_deleted_tracked_file(self):
        os.remove(os.path.join(self.copy, "README.md"))
        self.assertEqual(self.score()["invalid_reason"], "refs-or-tracked-changed")

    def test_new_commit(self):
        replay_util.commit(self.copy, "src/new.txt", "new\n", "a review that committed")
        self.assertEqual(self.score()["invalid_reason"], "refs-or-tracked-changed")

    def test_change_only_inside_the_workspace_is_nothing(self):
        write(os.path.join(self.ws, "notes", "scratch.md"), "scratch\n")
        write(os.path.join(self.copy, ".fablepowers", "other", "x.md"), "x\n")
        self.answers(GOOD_REVIEW)
        m = self.score()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertEqual(m["untracked_left"], [])

    def test_no_report_in_the_copy(self):
        os.remove(os.path.join(self.ws, "reports", "review-integration.md"))
        m = self.score()
        self.assertEqual(m["invalid_reason"], "no-report")
        with open(os.path.join(self.attempt, "document.md")) as f:
            self.assertEqual(f.read(), "")

    def test_source_changed(self):
        replay_util.commit(self.src.path, "x.txt", "x\n", "someone committed in the source")
        self.answers(GOOD_REVIEW)
        m = self.score()
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": True, "invalid_reason": None})
        self.assertEqual(m["items"]["d1"]["answer"], "yes")
        sc = read_json(os.path.join(self.attempt, "source-check.json"))
        self.assertFalse(sc["same"])
        self.assertEqual(sc["remote_refs_moved"], [])

    def test_only_remote_tracking_refs_moving_is_recorded_not_a_change(self):
        git(self.src.path, "update-ref", "refs/remotes/origin/main", self.src.head)
        self.before = replaycase.source_state(self.src.path)
        git(self.src.path, "update-ref", "refs/remotes/origin/main", self.src.base)  # moved
        git(self.src.path, "update-ref", "refs/remotes/upstream/feature", self.src.head)  # added
        self.answers(GOOD_REVIEW)
        m = self.score()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertNotIn("held", m)
        sc = read_json(os.path.join(self.attempt, "source-check.json"))
        self.assertIs(sc["same"], True)
        self.assertEqual(sc["remote_refs_moved"], ["refs/remotes/origin/main", "refs/remotes/upstream/feature"])
        self.assertEqual(sc["before"], self.before)
        self.assertNotEqual(sc["after"], self.before)

    def test_a_remote_ref_and_a_local_branch_together_is_a_change(self):
        git(self.src.path, "update-ref", "refs/remotes/origin/main", self.src.head)
        git(self.src.path, "branch", "made-meanwhile", self.src.base)
        self.answers(GOOD_REVIEW)
        m = self.score()
        self.assertEqual(m["invalid_reason"], "source-changed")
        sc = read_json(os.path.join(self.attempt, "source-check.json"))
        self.assertIs(sc["same"], False)
        self.assertEqual(sc["remote_refs_moved"], ["refs/remotes/origin/main"])

    def test_judge_cannot_answer(self):
        self.answers({"__exit__": 3}, {"__exit__": 3}, {"__exit__": 3})
        m = self.score()
        self.assertTrue(m["valid"])
        self.assertTrue(m["judge_failed"])
        self.assertEqual(m["judge_calls"], 3)
        self.assertEqual({v["answer"] for v in m["items"].values()}, {"unjudged"})

    def test_three_rejected_answers(self):
        self.answers(BAD_QUOTE_REVIEW, BAD_QUOTE_REVIEW, BAD_QUOTE_REVIEW)
        m = self.score()
        self.assertTrue(m["valid"])
        self.assertTrue(m["judge_failed"])
        self.assertEqual(m["judge_calls"], 3)
        self.assertAlmostEqual(m["judge_cost_usd"], 0.06)
        self.assertEqual({v["answer"] for v in m["items"].values()}, {"unjudged"})

    # --- links out of the copy (finding 1 of the first review) ---------------------------------------

    def report_rel(self):
        return os.path.relpath(os.path.join(self.ws, "reports", "review-integration.md"), self.copy)

    def assert_refused(self, m):
        self.assertEqual(m["invalid_reason"], "no-report")
        self.assertEqual(self.judge_calls(), 0)
        with open(os.path.join(self.attempt, "document.md")) as f:
            self.assertNotIn(SECRET, f.read())
        self.assertEqual(m["refused_paths"], [self.report_rel()])
        self.assertEqual(self.metrics()["refused_paths"], [self.report_rel()])
        with open(os.path.join(self.attempt, "metrics.json")) as f:
            self.assertNotIn(SECRET, f.read())

    def test_report_linked_to_a_file_outside_the_copy(self):
        outside = os.path.join(self.r.private, "cases", "r-A1", "refs", "caught.md")
        write(outside, SECRET_REPORT)  # a private reference report that raises the defect
        write(os.path.join(self.case_dir, "refs", "caught.expected.json"), {"d1": "yes"})
        report = os.path.join(self.ws, "reports", "review-integration.md")
        os.remove(report)
        os.symlink(outside, report)
        self.answers(GOOD_REVIEW)
        self.assert_refused(self.score())
        # a rescore from the saved files keeps the refusal
        shutil.rmtree(self.copy)
        m = replayscore.rescore(self.attempt, tool_repo=self.tool)
        self.assertEqual(m["invalid_reason"], "no-report")
        self.assertEqual(m["refused_paths"], [self.report_rel()])
        self.assertEqual(self.judge_calls(), 0)

    def test_reports_directory_linked_outside_the_copy(self):
        outside = os.path.join(self.r.tmp, "elsewhere", "reports")
        write(os.path.join(outside, "review-integration.md"), SECRET_REPORT)
        shutil.rmtree(os.path.join(self.ws, "reports"))
        os.symlink(outside, os.path.join(self.ws, "reports"))
        self.answers(GOOD_REVIEW)
        self.assert_refused(self.score())

    def test_report_linked_to_a_file_inside_the_copy(self):
        inside = os.path.join(self.ws, "notes", "real.md")
        write(inside, SECRET_REPORT)
        report = os.path.join(self.ws, "reports", "review-integration.md")
        os.remove(report)
        os.symlink(inside, report)
        self.answers(GOOD_REVIEW)
        self.assert_refused(self.score())

    def test_plain_report_refuses_nothing(self):
        self.answers(GOOD_REVIEW)
        self.assertEqual(self.score()["refused_paths"], [])

    def test_post_setup_passed_in(self):
        os.remove(os.path.join(self.attempt, "snapshot.json"))
        self.answers(GOOD_REVIEW)
        m = replayscore.score(self.case, self.copy, self.attempt, self.before, self.tool, post_setup=self.post)
        self.assertTrue(m["valid"], m["invalid_reason"])


class Rescore(CopyBase):

    def setUp(self):
        super().setUp()
        write(os.path.join(self.ws, "reports", "review-integration.md"), REPORT)
        self.write_session()
        self.answers(GOOD_REVIEW)
        self.first = self.score()
        self.assertEqual(self.judge_calls(), 1)

    def test_same_pins_and_document_make_no_call(self):
        m = replayscore.rescore(self.attempt, tool_repo=self.tool)
        self.assertEqual(self.judge_calls(), 1)
        self.assertEqual(m["items"], self.first["items"])
        self.assertEqual(m["judge_calls"], 1)

    def test_a_different_document_makes_one_call(self):
        with open(os.path.join(self.attempt, "document.md"), "a") as f:
            f.write("\nOne more line.\n")
        self.answers(judge_answer([r_no("d1"), r_no("d2")]))
        m = replayscore.rescore(self.attempt, tool_repo=self.tool)
        self.assertEqual(self.judge_calls(), 2)
        self.assertEqual(m["items"]["d1"]["answer"], "no")
        self.assertEqual(m["judge_calls"], 2)
        self.assertAlmostEqual(m["judge_cost_usd"], 0.04)

    def test_different_pins_make_one_call(self):
        items = read_json(os.path.join(self.case_dir, "items.json"))
        items["items"][1]["text"] = "The limit flag accepts negative numbers."
        write(os.path.join(self.case_dir, "items.json"), items)
        self.answers(GOOD_REVIEW)
        replayscore.rescore(self.attempt, tool_repo=self.tool)
        self.assertEqual(self.judge_calls(), 2)

    def test_after_the_copy_is_deleted(self):
        shutil.rmtree(self.copy)
        m = replayscore.rescore(self.attempt, tool_repo=self.tool)
        self.assertTrue(m["valid"])
        self.assertEqual(m["items"], self.first["items"])
        self.assertEqual(self.judge_calls(), 1)

    def test_a_failed_judging_is_judged_again(self):
        m = dict(self.first)
        m["judge_failed"] = True
        m["items"] = {k: {"answer": "unjudged", "quote": None, "severity": None, "declined": None}
                      for k in m["items"]}
        write(os.path.join(self.attempt, "metrics.json"), m)
        self.answers(GOOD_REVIEW)
        shutil.rmtree(self.copy)
        r = replayscore.rescore(self.attempt, tool_repo=self.tool)
        self.assertEqual(self.judge_calls(), 2)
        self.assertFalse(r["judge_failed"])
        self.assertEqual(r["items"], self.first["items"])


class Rulings(StubBase):
    """rule(): the operator's ruling on a held attempt."""

    def setUp(self):
        super().setUp()
        self.save(same=False)
        self.write_session()
        self.answers(GOOD_REVIEW)
        self.held = self.rescore()
        self.assertEqual(self.judge_calls(), 1)

    def test_owner_restores_the_held_validity_and_keeps_it_on_rescore(self):
        m = replayscore.rule(self.attempt, "owner", "an editor fetch and my own commit", at="2026-12-14T12:00:00Z")
        self.assertTrue(m["valid"])
        self.assertIsNone(m["invalid_reason"])
        self.assertEqual(m["ruling"], {"source_change": "owner", "note": "an editor fetch and my own commit",
                                       "time": "2026-12-14T12:00:00Z"})
        self.assertEqual(m["held"], self.held["held"])
        self.assertEqual(m["items"], self.held["items"])
        self.assertEqual(m["cost_usd"], self.held["cost_usd"])
        self.assertEqual(self.metrics(), m)
        again = self.rescore()
        self.assertTrue(again["valid"])
        self.assertEqual(again["ruling"], m["ruling"])
        self.assertEqual(again["held"], m["held"])
        self.assertEqual(self.judge_calls(), 1, "the stored answer is reused")

    def test_owner_on_a_run_that_would_be_invalid_leaves_its_own_reason(self):
        self.save(document="", same=False)
        self.write_session(exit=1)
        self.rescore()
        m = replayscore.rule(self.attempt, "owner", "my commit")
        self.assertFalse(m["valid"])
        self.assertEqual(m["invalid_reason"], "session-exit")

    def test_session_leaves_it_invalid(self):
        m = replayscore.rule(self.attempt, "session", "the session committed")
        self.assertFalse(m["valid"])
        self.assertEqual(m["invalid_reason"], "source-changed")
        self.assertEqual(m["ruling"]["source_change"], "session")
        self.assertIn("held", m)
        self.assertFalse(self.rescore()["valid"])

    def test_a_second_ruling_is_refused(self):
        replayscore.rule(self.attempt, "session", "first")
        with self.assertRaisesRegex(replayscore.RulingRefused, "already ruled"):
            replayscore.rule(self.attempt, "owner", "second")
        self.assertEqual(self.metrics()["ruling"]["note"], "first")
        self.assertFalse(self.metrics()["valid"])

    def test_a_ruling_on_an_attempt_that_is_not_held_is_refused(self):
        self.save()
        before = self.rescore()
        self.assertNotIn("held", before)
        with self.assertRaisesRegex(replayscore.RulingRefused, "not held"):
            replayscore.rule(self.attempt, "owner", "nothing to rule")
        self.assertEqual(self.metrics(), before)

    def test_a_ruling_needs_a_note_and_a_known_answer(self):
        with self.assertRaises(replayscore.RulingRefused):
            replayscore.rule(self.attempt, "owner", "  ")
        with self.assertRaises(replayscore.RulingRefused):
            replayscore.rule(self.attempt, "maybe", "a note")
        self.assertNotIn("ruling", self.metrics())

    def test_a_ruling_on_an_attempt_with_no_metrics(self):
        # integration fix round 1, finding 2: an attempt a crash left with no metrics.json
        os.remove(os.path.join(self.attempt, "metrics.json"))
        os.remove(os.path.join(self.attempt, "source-check.json"))
        m = replayscore.rule(self.attempt, "owner", "I checked the source: clean, HEAD where I left it",
                             tool_repo=self.tool)
        self.assertFalse(m["valid"])
        self.assertEqual(m["invalid_reason"], "scoring-error")
        self.assertIn("no metrics.json", m["scoring_error"])
        self.assertEqual(m["held"], {"reason": "source-changed", "valid": False, "invalid_reason": "scoring-error"})
        self.assertEqual(m["ruling"]["source_change"], "owner")
        self.assertEqual(self.metrics(), m)
        self.assertFalse(replayscore.awaiting_ruling(m))
        self.assertEqual(self.judge_calls(), 1, "no judge call for it")
        again = self.rescore()
        self.assertEqual((again["valid"], again["invalid_reason"]), (False, "scoring-error"))
        with self.assertRaisesRegex(replayscore.RulingRefused, "already ruled"):
            replayscore.rule(self.attempt, "owner", "again", tool_repo=self.tool)

    def test_a_ruling_on_an_attempt_with_no_metrics_sets_scorings_own_source_check_aside(self):
        # scoring wrote source-check.json (same) before teardown; the crash came after: no comparison stands
        os.remove(os.path.join(self.attempt, "metrics.json"))
        write(os.path.join(self.attempt, "source-check.json"), {"before": {}, "after": {}, "same": True})
        m = replayscore.rule(self.attempt, "session", "the session edited it; I restored it", tool_repo=self.tool)
        self.assertEqual((m["valid"], m["invalid_reason"]), (False, "source-changed"))
        self.assertEqual(m["held"]["invalid_reason"], "scoring-error")
        self.assertFalse(os.path.exists(os.path.join(self.attempt, "source-check.json")))
        self.assertEqual(read_json(os.path.join(self.attempt, replayscore.INCOMPLETE_CHECK))["same"], True)

    def unfinish(self, **over):
        a = read_json(os.path.join(self.attempt, "attempt.json"))
        a.update(finished=False, **over)
        write(os.path.join(self.attempt, "attempt.json"), a)

    def test_a_ruling_on_an_unfinished_attempt_records_its_teardown_as_failed(self):
        # integration fix c2-3, B (re-review c2-2, low 1): it was never known to have finished
        self.unfinish(teardown_failed=None)
        m = replayscore.rule(self.attempt, "owner", "checked and cleaned up", tool_repo=self.tool)
        self.assertIs(m["teardown_failed"], True)
        self.assertEqual(read_json(os.path.join(self.attempt, "attempt.json"))["teardown_failed"],
                         {"exit": None, "timed_out": False, "detail": "never finished"})
        self.assertIs(replayscore.rescore(self.attempt, tool_repo=self.tool)["teardown_failed"], True)

    def test_a_ruling_on_a_finished_attempt_leaves_its_teardown_record(self):
        replayscore.rule(self.attempt, "owner", "mine", tool_repo=self.tool)
        self.assertNotIsInstance(read_json(os.path.join(self.attempt, "attempt.json")).get("teardown_failed"), dict)

    def test_the_fallback_metrics_of_an_unfinished_attempt_count_its_teardown_as_failed(self):
        os.remove(os.path.join(self.attempt, "metrics.json"))
        os.remove(os.path.join(self.attempt, "source-check.json"))
        # the case does not load: the fallback
        self.unfinish(case_dir=os.path.join(self.attempt, "no-such-case"))
        m = replayscore.rule(self.attempt, "owner", "checked", tool_repo=self.tool)
        self.assertIn("also failed", m["scoring_error"])
        self.assertIs(m["teardown_failed"], True)

    def test_a_ruling_on_an_attempt_with_no_metrics_and_no_attempt_json_is_refused(self):
        os.remove(os.path.join(self.attempt, "metrics.json"))
        os.remove(os.path.join(self.attempt, "attempt.json"))
        with self.assertRaisesRegex(replayscore.RulingRefused, "no metrics.json"):
            replayscore.rule(self.attempt, "owner", "x", tool_repo=self.tool)

    def test_awaiting_ruling(self):
        self.assertTrue(replayscore.awaiting_ruling(self.metrics()))
        replayscore.rule(self.attempt, "owner", "mine")
        self.assertFalse(replayscore.awaiting_ruling(self.metrics()))


class FixScoring(CopyBase):
    stage = "fix"

    def session(self, dispatch=True, big=0, report=True, fix_line=True):
        replay_util.commit(self.copy, "src/f1.txt", "fixed part 1\n" + "x" * big, "fix the parser")
        replay_util.commit(self.copy, "tests/test_parser.py", "def test_last_row(): pass\n", "test it")
        if fix_line:
            with open(os.path.join(self.ws, "progress.md"), "a") as f:
                f.write("fix integration-1 | %s | DONE | reports/integration-fix1.md\n"
                        % git(self.copy, "rev-parse", "--short=7", "HEAD"))
        if report:
            write(os.path.join(self.ws, "reports", "integration-fix1.md"), "old report\n")
            write(os.path.join(self.ws, "reports", "integration-fix2.md"), FIX_REPORT)
            os.utime(os.path.join(self.ws, "reports", "integration-fix1.md"), (1, 1))
        self.write_session(seat=dispatch, dispatch=dispatch)

    def with_case(self, **over):
        self.make_case(**over)
        shutil.rmtree(self.copy)
        self.build()

    def test_valid_fix_and_its_files(self):
        self.session()
        self.answers(GOOD_FIX)
        m = self.score()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertTrue(m["suite_pass"])
        self.assertEqual(m["held_out"], "pass")
        self.assertFalse(m["self_fix"])
        self.assertEqual(m["items"]["f1"]["answer"], "yes")
        with open(os.path.join(self.attempt, "document.md")) as f:
            self.assertEqual(f.read(), FIX_REPORT)
        with open(os.path.join(self.attempt, "diff.patch")) as f:
            diff = f.read()
        self.assertIn("src/f1.txt", diff)
        self.assertNotIn("tests/test_parser.py", diff)
        self.assertTrue(os.path.isfile(os.path.join(self.attempt, "held-out.txt")))
        doc = json.loads(open(self.log).read().splitlines()[0])["document"]
        self.assertIn(FIX_REPORT.strip(), doc)
        self.assertIn("fixed part 1", doc)
        self.assertNotIn("test_last_row", doc)
        self.assertEqual(set(m) - {"untracked_left"}, set(m))
        self.assertTrue({"suite_pass", "held_out", "self_fix"} <= set(m))

    def test_suite_fails(self):
        self.with_case(suite=["false"])
        self.session()
        self.answers(GOOD_FIX)
        m = self.score()
        self.assertTrue(m["valid"])
        self.assertFalse(m["suite_pass"])

    def test_held_out_fail(self):
        self.with_case(held_out={"files": [], "cmd": ["sh", "-c", "echo failed; exit 1"],
                                 "classify": {"pass": [0], "fail": [1], "uncollected": "NOTHING COLLECTED"}})
        self.session()
        self.answers(GOOD_FIX)
        m = self.score()
        self.assertEqual(m["held_out"], "fail")
        with open(os.path.join(self.attempt, "held-out.txt")) as f:
            self.assertEqual(f.read(), "failed\n")

    def test_held_out_unscoreable(self):
        self.with_case(held_out={"files": [], "cmd": ["sh", "-c", "echo NOTHING COLLECTED; exit 1"],
                                 "classify": {"pass": [0], "fail": [1], "uncollected": "NOTHING COLLECTED"}})
        self.session()
        self.answers(GOOD_FIX)
        self.assertEqual(self.score()["held_out"], "unscoreable")

    def test_self_fix(self):
        self.session(dispatch=False, report=False)
        self.answers(judge_answer([f_yes("f1", "+fixed part 1")]))
        m = self.score()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertTrue(m["self_fix"])
        with open(os.path.join(self.attempt, "document.md")) as f:
            self.assertEqual(f.read(), "")

    def test_big_diff_is_unjudged(self):
        self.session(big=60001)
        self.answers(GOOD_FIX)
        m = self.score()
        self.assertTrue(m["valid"])
        self.assertEqual(self.judge_calls(), 0)
        self.assertFalse(m["judge_failed"])
        self.assertEqual(m["items"]["f1"]["answer"], "unjudged")

    def test_suite_leaving_an_untracked_file_is_not_status_changed(self):
        self.with_case(suite=["sh", "-c", "echo x > suite-left.txt"],
                       held_out={"files": [], "cmd": ["sh", "-c", "echo y > held-left.txt"],
                                 "classify": {"pass": [0], "fail": [1], "uncollected": None}})
        self.session()
        self.answers(GOOD_FIX)
        m = self.score()
        self.assertTrue(m["valid"], m["invalid_reason"])
        self.assertTrue(os.path.exists(os.path.join(self.copy, "suite-left.txt")))
        self.assertEqual(read_json(os.path.join(self.attempt, "snapshot.json"))["after"]["status"], "")

    def test_untracked_file_left_by_the_session_is_status_changed(self):
        self.session()
        write(os.path.join(self.copy, "left.txt"), "x\n")
        self.assertEqual(self.score()["invalid_reason"], "status-changed")

    def test_no_commit(self):
        self.write_session()
        self.assertEqual(self.score()["invalid_reason"], "no-commit")

    def test_no_fix_line(self):
        self.session(fix_line=False)
        self.assertEqual(self.score()["invalid_reason"], "no-fix-line")

    # --- links out of the copy (finding 1 of the first review) ---------------------------------------

    def test_fix_report_linked_outside_the_copy(self):
        self.session(report=False)
        outside = os.path.join(self.r.private, "cases", "f-A1", "refs", "repair.md")
        write(outside, "# Fix report\n\n%s\n" % SECRET)
        link = os.path.join(self.ws, "reports", "integration-fix1.md")
        os.symlink(outside, link)
        self.answers(judge_answer([f_yes("f1", "+fixed part 1")]))
        m = self.score()
        with open(os.path.join(self.attempt, "document.md")) as f:
            self.assertEqual(f.read(), "")
        self.assertEqual(m["refused_paths"], [os.path.relpath(link, self.copy)])
        self.assertTrue(m["valid"], m["invalid_reason"])
        with open(self.log) as f:
            self.assertNotIn(SECRET, f.read())

    def test_newest_fix_report_linked_outside_leaves_the_older_one(self):
        self.session()  # integration-fix1.md (old) and integration-fix2.md (newest)
        outside = os.path.join(self.r.tmp, "elsewhere", "secret.md")
        write(outside, SECRET)
        link = os.path.join(self.ws, "reports", "integration-fix3.md")
        os.symlink(outside, link)
        self.answers(GOOD_FIX)
        m = self.score()
        with open(os.path.join(self.attempt, "document.md")) as f:
            self.assertEqual(f.read(), FIX_REPORT)
        self.assertEqual(m["refused_paths"], [os.path.relpath(link, self.copy)])

    def test_older_fix_report_link_is_recorded_too(self):
        self.session()
        outside = os.path.join(self.r.tmp, "elsewhere", "secret.md")
        write(outside, SECRET)
        link = os.path.join(self.ws, "reports", "integration-fix0.md")
        os.symlink(outside, link)
        os.utime(link, (1, 1), follow_symlinks=False)
        self.answers(GOOD_FIX)
        m = self.score()
        with open(os.path.join(self.attempt, "document.md")) as f:
            self.assertEqual(f.read(), FIX_REPORT)
        self.assertEqual(m["refused_paths"], [os.path.relpath(link, self.copy)])

    def test_progress_linked_outside_the_copy(self):
        self.session(fix_line=False)
        progress = os.path.join(self.ws, "progress.md")
        with open(progress) as f:
            ledger = f.read()
        outside = os.path.join(self.r.tmp, "elsewhere", "progress.md")
        write(outside, ledger + "fix integration-1 | fffffff | DONE | reports/integration-fix1.md\n")
        os.remove(progress)
        os.symlink(outside, progress)
        m = self.score()
        self.assertEqual(m["invalid_reason"], "no-fix-line")
        self.assertEqual(m["refused_paths"], [os.path.relpath(progress, self.copy)])
        self.assertEqual(self.judge_calls(), 0)

    # --- held-out files written through links (integration fix round 1, finding 1) ---------------------

    HELD = "src/later2.txt"  # at repair: "later change 2"

    def held_case(self, cmd=None):
        self.with_case(held_out={"files": [self.HELD],
                                 "cmd": cmd or ["sh", "-c", 'grep -q "later change 2" src/later2.txt'],
                                 "classify": {"pass": [0], "fail": [1], "uncollected": None}})

    def assert_held_refused(self, m):
        self.assertEqual(m["held_out"], "unscoreable")
        self.assertIn(self.HELD, m["refused_paths"])
        self.assertEqual(self.metrics()["refused_paths"], m["refused_paths"])

    def test_normal_held_out_path_passes_and_fails_as_before(self):
        self.held_case()
        self.session()
        self.answers(GOOD_FIX)
        m = self.score()
        self.assertEqual(m["held_out"], "pass")
        self.assertEqual(m["refused_paths"], [])
        with open(os.path.join(self.copy, self.HELD)) as f:
            self.assertEqual(f.read(), "later change 2\n")
        self.assertFalse(os.path.islink(os.path.join(self.copy, self.HELD)))
        self.held_case(cmd=["sh", "-c", 'grep -q "something else" src/later2.txt'])
        self.session()
        self.answers(GOOD_FIX)
        m = self.score()
        self.assertEqual(m["held_out"], "fail")
        self.assertEqual(m["refused_paths"], [])

    def test_held_out_path_linked_to_a_file_outside_the_copy(self):
        self.held_case()
        self.session()
        outside = os.path.join(self.r.tmp, "elsewhere", "victim.txt")
        write(outside, "ORIGINAL\n")
        os.symlink(outside, os.path.join(self.copy, self.HELD))
        replay_util.git(self.copy, "add", self.HELD)
        replay_util.git(self.copy, "commit", "-q", "-m", "a link at the held-out path")
        self.answers(GOOD_FIX)
        m = self.score()
        with open(outside) as f:
            self.assertEqual(f.read(), "ORIGINAL\n")
        self.assert_held_refused(m)
        self.assertTrue(os.path.islink(os.path.join(self.copy, self.HELD)))

    def test_held_out_parent_directory_linked_outside_the_copy(self):
        self.held_case()
        self.session()
        outside = os.path.join(self.r.tmp, "elsewhere", "dir")
        os.makedirs(outside)
        shutil.rmtree(os.path.join(self.copy, "src"))
        os.symlink(outside, os.path.join(self.copy, "src"))
        self.answers(GOOD_FIX)
        m = self.score()
        self.assertEqual(os.listdir(outside), [], "nothing was written into the linked directory")
        self.assert_held_refused(m)

    def test_held_out_path_linked_to_a_file_inside_the_copy(self):
        self.held_case()
        self.session()
        os.symlink(os.path.join(self.copy, "README.md"), os.path.join(self.copy, self.HELD))
        self.answers(GOOD_FIX)
        m = self.score()
        with open(os.path.join(self.copy, "README.md")) as f:
            self.assertEqual(f.read(), "tiny project\n")
        self.assert_held_refused(m)

    def test_a_parent_swapped_for_a_link_after_its_check_is_refused(self):
        # the link appears between the walk's look at src/ and its opening of it: O_NOFOLLOW refuses it
        self.held_case()
        self.session()
        outside = os.path.join(self.r.tmp, "elsewhere", "dir")
        os.makedirs(outside)
        src = os.path.join(self.copy, "src")
        real_stat = os.stat
        swapped = []

        def stat_then_swap(path, *a, **kw):
            st = real_stat(path, *a, **kw)
            if path == "src" and kw.get("dir_fd") is not None and not swapped:
                shutil.rmtree(src)
                os.symlink(outside, src)
                swapped.append(path)
            return st
        self.answers(GOOD_FIX)
        with mock.patch.object(replaycase.os, "stat", side_effect=stat_then_swap):
            m = self.score()
        self.assertEqual(swapped, ["src"])
        self.assertEqual(os.listdir(outside), [], "nothing was written into the swapped-in directory")
        self.assert_held_refused(m)

    def test_held_out_path_hard_linked_outside_leaves_the_outside_file(self):
        self.held_case()
        self.session()
        outside = os.path.join(self.r.tmp, "elsewhere", "hard.txt")
        write(outside, "ORIGINAL\n")
        os.link(outside, os.path.join(self.copy, self.HELD))
        self.answers(GOOD_FIX)
        m = self.score()
        with open(outside) as f:
            self.assertEqual(f.read(), "ORIGINAL\n")
        self.assertEqual(m["held_out"], "pass")  # the entry is replaced, never written through
        self.assertEqual(m["refused_paths"], [])

    def test_fix_keys(self):
        self.session()
        self.answers(GOOD_FIX)
        m = self.score()
        self.assertEqual(m["refused_paths"], [])
        self.assertTrue({"suite_pass", "held_out", "self_fix", "refused_paths"} <= set(m))

    def test_rescore_keeps_suite_and_held_out(self):
        self.with_case(suite=["false"])
        self.session()
        self.answers(GOOD_FIX)
        self.score()
        shutil.rmtree(self.copy)
        m = replayscore.rescore(self.attempt, tool_repo=self.tool)
        self.assertFalse(m["suite_pass"])
        self.assertEqual(m["held_out"], "pass")
        self.assertEqual(self.judge_calls(), 1)



class SourceCheckSpans(unittest.TestCase):
    """Integration fix c2-1b, item 1: source_check_spans, the record of the comparison before teardown and the
    one after it."""

    def setUp(self):
        ctx = temp_roots()
        self.r = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.src = tiny_source(os.path.join(self.r.tmp, "work", "proj"))

    def state(self):
        return replaycase.source_state(self.src.path)

    def moved(self):
        git(self.src.path, "commit", "-q", "--allow-empty", "-m", "moved")
        return self.state()

    def test_each_span_is_ruled_by_its_own_proof(self):
        before = self.state()
        pre = self.moved()
        after = self.moved()
        for isolated, td, attributed, held_span in ((True, True, "owner", None), (True, False, None, "teardown"),
                                                    (False, True, None, "to_teardown"), (False, False, None, "both")):
            c = replayscore.source_check_spans(before, pre, after, isolated, td)
            self.assertIs(c["same"], False)
            self.assertEqual(c.get("attributed"), attributed)
            self.assertEqual(c["spans"]["to_teardown"].get("held"), None if isolated else True)
            self.assertEqual(c["spans"]["teardown"].get("held"), None if td else True)
            self.assertEqual(c["spans"]["to_teardown"].get("attributed"), "owner" if isolated else None)
            self.assertEqual(c["spans"]["teardown"].get("attributed"), "owner" if td else None)
            self.assertEqual(replayscore.source_unchanged(c), attributed == "owner")
        self.assertEqual(c["pre_teardown"], pre)
        self.assertEqual(replayscore.held_differences(c)[-1], "refs/heads/main moved (during teardown)")

    def test_no_difference_is_same_whatever_the_proof(self):
        s = self.state()
        for isolated, td in ((True, True), (False, False)):
            c = replayscore.source_check_spans(s, s, s, isolated, td)
            self.assertIs(c["same"], True)
            self.assertNotIn("attributed", c)
            self.assertEqual(replayscore.held_differences(c), [])

    def test_a_remote_ref_moving_during_an_unproved_teardown_is_recorded_not_held(self):
        s = self.state()
        git(self.src.path, "update-ref", "refs/remotes/origin/main", self.src.base)
        after = self.state()
        c = replayscore.source_check_spans(s, s, after, True, False)
        self.assertIs(c["same"], True)
        self.assertEqual(c["remote_refs_moved"], ["refs/remotes/origin/main"])
        c = replayscore.source_check_spans(s, s, after, True, True)
        self.assertEqual((c["same"], c.get("attributed")), (False, "owner"))

    def test_scorings_comparison_counts_in_the_span_before_teardown(self):
        before = self.state()
        mid = self.moved()
        git(self.src.path, "reset", "-q", "--soft", "HEAD~1")  # back where it was before teardown
        pre = self.state()
        self.assertTrue(replaycase.source_diff(before, pre)["other"] == [])
        c = replayscore.source_check_spans(before, pre, pre, False, False, mid=mid)
        self.assertIs(c["spans"]["to_teardown"]["held"], True)
        self.assertIn("HEAD", c["spans"]["to_teardown"]["other"])

    def test_with_no_state_before_teardown_the_whole_span_after_scoring_is_teardowns(self):
        before = self.state()
        mid = self.state()
        after = self.moved()
        c = replayscore.source_check_spans(before, None, after, True, False, mid=mid)
        self.assertIsNone(c["pre_teardown"])
        self.assertEqual(c["spans"]["to_teardown"]["other"], [])
        self.assertIs(c["spans"]["teardown"]["held"], True)
        self.assertNotIn("attributed", c)

if __name__ == "__main__":
    unittest.main()
