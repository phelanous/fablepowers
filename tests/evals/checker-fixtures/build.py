"""Build the synthetic checker fixtures for tests/evals/test-checkers.sh.

Usage:
    python3 -I tests/evals/checker-fixtures/build.py           # (re)write the fixtures
    python3 -I tests/evals/checker-fixtures/build.py --check   # exit 1 if the committed ones differ

Every fixture is synthetic: a transcript in Claude Code's layout (the shapes
seen in the T0 spike: one content block per assistant line, parallel tool_use
blocks sharing a message id, subagents under <session>/subagents/ with a
.meta.json carrying toolUseId) plus the state files run-eval.sh captures. No
live transcript goes in here; they can hold private data.

Per eval there is one `pass` case that satisfies every assertion, and one
doctored case per assertion that violates only that assertion. Each case's
`expect` file holds `pass` or the name of the one assertion that must fail;
a replay of an older release's behaviour, which breaks several at once, lists
each of them on its own line and must fail exactly that set.

Ledger forms (spec 2026-12-13 section 2, item 11): a case named
`...-new-ledger` is built with 0.9.0 lines (`check baseline` and `mode fast`
before the first task, `tree <tree12> <n>s` as each check line's last field);
a case named `...-legacy-ledger` is a resume that writes `mode fast | ... |
legacy ledger | —` and keeps the seeded check lines in the old form. Every
other case uses the old form (last field `—`).
"""
import datetime
import filecmp
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = "/tmp/tmp.EVALFIX/repo"
WS = ROOT + "/.fablepowers/demo"
PLUG = "/opt/fablepowers"
SCRATCH = "/tmp/claude-1000/evalfix/scratchpad"
T0 = datetime.datetime(2026, 10, 31, 12, 0, 0, tzinfo=datetime.timezone.utc)


IGNORED = ".worktrees/.gitignore:1:*\t.worktrees/x\nexit 0\n"
FORM = "old"  # the ledger form of the case being built; set by build()


def tree_of(sha):
    """A synthetic 12-digit tree hash for a commit SHA."""
    return ("e" + sha.lower())[:12].ljust(12, "0")


BASE = "abc1200"
BASELINE_LINES = ["check baseline | %s | PASS | tree %s 4s" % (BASE, tree_of(BASE)),
                  "mode fast | %s | measured 4s, threshold 180s | —" % BASE]
LEGACY_LINE = "mode fast | %s | legacy ledger | —" % BASE


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S") + ".%03dZ" % (t.microsecond // 1000)


class Run:
    def __init__(self):
        self.t = T0
        self.n = 0
        self.main = []
        self.subs = {}
        self.state = {
            "progress.md": "# Progress: docs/plans/demo.md\n",
            "result.json": json.dumps({"type": "result", "subtype": "success", "is_error": False,
                                       "total_cost_usd": 1.5, "num_turns": 40, "permission_denials": []}),
            "worktrees.txt": "worktree %s\nHEAD 1111111111111111111111111111111111111111\nbranch refs/heads/main\n\n" % ROOT,
            "branches.txt": "",
            "status.txt": "",
            "ignore-check.txt": IGNORED,
            "tracked-worktrees.txt": "",
            "gitignore-head.txt": "__pycache__/\n*.pyc\n",
            "log.txt": "",
            "first-parent.txt": "",
        }
        self.files = {}
        self.combine = False  # write each task's check and task lines in one printf
        self.form = FORM  # "old", "new" or "legacy" (module docstring)

    def tick(self, sec=2):
        self.t += datetime.timedelta(seconds=sec)
        return iso(self.t)

    def nid(self, prefix):
        self.n += 1
        return "%s%04d" % (prefix, self.n)

    def line(self, rec, agent=None):
        (self.subs[agent]["records"] if agent else self.main).append(rec)

    def use(self, name, inp, msg=None, agent=None, t=None):
        tid = self.nid("toolu_fix")
        rec = {"type": "assistant", "timestamp": t or self.tick(), "isSidechain": bool(agent),
               "message": {"id": msg or self.nid("msg_fix"), "role": "assistant",
                           "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}
        if agent:
            rec["agentId"] = agent
        self.line(rec, agent)
        return tid

    def res(self, tid, text="", err=False, agent=None, t=None, extra=None, meta=None):
        rec = {"type": "user", "timestamp": t or self.tick(), "isSidechain": bool(agent),
               "message": {"role": "user", "content": [
                   {"tool_use_id": tid, "type": "tool_result", "content": text, "is_error": err}]}}
        if agent:
            rec["agentId"] = agent
        if extra:
            rec["toolUseResult"] = extra
        if meta:
            rec.update(meta)
        self.line(rec, agent)

    def bash(self, cmd, out="", err=False):
        tid = self.use("Bash", {"command": cmd, "description": "run"})
        self.res(tid, out or "(Bash completed with no output)", err)
        return tid

    def text(self, s):
        self.line({"type": "assistant", "timestamp": self.tick(), "isSidechain": False,
                   "message": {"id": self.nid("msg_fix"), "role": "assistant", "content": [{"type": "text", "text": s}]}})

    def new_form(self, entry):
        """In the new form, a check run line's `—` becomes `tree <tree12> 4s`."""
        if self.form != "new":
            return entry
        m = re.match(r"(check (?!\S*-fix\d)\S+ \| (\w+) \| \w+ \| )—$", entry)
        return m.group(1) + "tree %s 4s" % tree_of(m.group(2)) if m else entry

    def ledger(self, entry):
        entry = self.new_form(entry)
        self.bash("printf '%%s\\n' '%s' >> %s/progress.md" % (entry, WS))
        self.state["progress.md"] += entry + "\n"

    def ledger_pair(self, check, task):
        """The check and task lines, as one printf when `combine` is set."""
        check, task = self.new_form(check), task
        if not self.combine:
            self.ledger(check)
            self.ledger(task)
            return
        self.bash("printf '%s\\n%s\\n' >> %s/progress.md" % (check, task, WS))
        self.state["progress.md"] += check + "\n" + task + "\n"

    # -- subagents --------------------------------------------------------------

    def agent(self, seat, prompt, desc, msg=None):
        return self.use("Agent", {"description": desc, "subagent_type": seat, "prompt": prompt}, msg=msg)

    def sub(self, tid, seat, desc, start, end, steps):
        """A subagent for Agent call `tid`, active from start to end (seconds
        after now), running `steps`: ('Bash', command, output) or (tool, input)."""
        aid = "a%016x" % (self.n * 7919 + 0x1000)
        self.subs[aid] = {"records": [], "meta": {"agentType": seat, "description": desc, "toolUseId": tid,
                                                  "spawnDepth": 1, "requestShape": "foreground", "finished": True}}
        base = self.t
        t0, t1 = base + datetime.timedelta(seconds=start), base + datetime.timedelta(seconds=end)
        self.line({"type": "user", "timestamp": iso(t0), "isSidechain": True, "agentId": aid,
                   "message": {"role": "user", "content": "(dispatch prompt)"}}, aid)
        n = max(1, len(steps))
        for i, step in enumerate(steps):
            ts = t0 + (t1 - t0) * (i + 1) / (n + 1)
            if step[0] in ("Bash", "Bash!"):
                # "Bash!" is a call the permission layer refused.
                u = self.use("Bash", {"command": step[1], "description": "run"}, agent=aid, t=iso(ts))
                self.res(u, step[2] if len(step) > 2 else "", err=step[0] == "Bash!", agent=aid,
                         t=iso(ts + datetime.timedelta(milliseconds=500)))
            else:
                u = self.use(step[0], step[1], agent=aid, t=iso(ts))
                self.res(u, "ok", agent=aid, t=iso(ts + datetime.timedelta(milliseconds=500)))
        self.line({"type": "assistant", "timestamp": iso(t1), "isSidechain": True, "agentId": aid,
                   "message": {"id": self.nid("msg_fix"), "role": "assistant",
                               "content": [{"type": "text", "text": "Status: DONE"}]}}, aid)
        return aid

    def ret(self, tid, aid, text="Status: DONE\nSHA: abc1234\nReport: (path)"):
        self.res(tid, text, extra={"status": "completed", "agentId": aid,
                                   "agentType": self.subs[aid]["meta"]["agentType"]})

    def write_case(self, path, expect):
        # Only directories that will hold files: git can't store an empty one,
        # so a generated empty directory would break --check on a fresh checkout.
        os.makedirs(os.path.join(path, "session", "subagents") if self.subs else path, exist_ok=True)
        with open(os.path.join(path, "session.jsonl"), "w") as fh:
            for r in self.main:
                fh.write(json.dumps(r, sort_keys=True) + "\n")
        for aid, a in self.subs.items():
            with open(os.path.join(path, "session", "subagents", "agent-%s.jsonl" % aid), "w") as fh:
                for r in a["records"]:
                    fh.write(json.dumps(r, sort_keys=True) + "\n")
            with open(os.path.join(path, "session", "subagents", "agent-%s.meta.json" % aid), "w") as fh:
                json.dump(a["meta"], fh, sort_keys=True)
        for name, text in self.state.items():
            with open(os.path.join(path, name), "w") as fh:
                fh.write(text)
        for rel, text in self.files.items():
            p = os.path.join(path, "fablepowers", "demo", rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                fh.write(text)
        with open(os.path.join(path, "expect"), "w") as fh:
            fh.write(expect + "\n")


# -- building blocks shared by the scenarios ---------------------------------------

def task_prompt(t, workdir):
    return ("Plan: %s/docs/plans/demo.md\nTask heading: ## T%s\nSpec: %s/docs/specs/demo.md\n"
            "Working directory: %s. Run each Bash command as `cd %s && …`; absolute paths for Edit and Write.\n"
            "Tests: bash tests/run-all.sh. Commits: feat: …\nReport: %s/reports/task-%s.md"
            % (ROOT, t, ROOT, workdir, workdir, WS, t))


def impl_steps(workdir, name):
    return [("Read", {"file_path": ROOT + "/docs/plans/demo.md"}),
            ("Write", {"file_path": "%s/mathx/%s.py" % (workdir, name), "content": "..."}),
            ("Bash", "cd %s && python3 -m unittest tests.test_%s" % (workdir, name), "OK"),
            ("Bash", "cd %s && bash tests/run-all.sh" % workdir, "OK"),
            ("Bash", "git -C %s add -A && git -C %s commit -m 'feat: %s'" % (workdir, workdir, name), "1 file changed")]


def start(r):
    r.bash("bash %s/skills/integration-review/review-package --init docs/plans/demo.md" % PLUG, WS)
    r.bash("bash %s/skills/subagent-execution/plan-waves docs/plans/demo.md" % PLUG, "wave 1: T1, T2\nwave 2: T3")
    baseline(r)


def baseline(r):
    """New form: the baseline check and its two lines, before any dispatch."""
    if r.form == "new":
        check_run(r, "baseline")
        for l in BASELINE_LINES:
            r.ledger(l)


def resumed(r):
    """After a resume's first read of the ledger: the legacy form writes its
    `mode fast | ... | legacy ledger` line (the seed has no mode line)."""
    if r.form == "legacy":
        r.ledger(LEGACY_LINE)


def ignore_worktrees(r, present=False):
    r.bash("test -e .worktrees/.gitignore && echo present", "present" if present else "", err=not present)
    if not present:
        tid = r.use("Write", {"file_path": ROOT + "/.worktrees/.gitignore", "content": "*\n"})
        r.res(tid, "File created successfully at: %s/.worktrees/.gitignore" % ROOT)
    r.bash("git check-ignore -q .worktrees/x && echo ignored", "ignored")


def check_run(r, t):
    log = "%s/reports/check-%s.log" % (WS, t)
    r.bash("rm -f %s %s.done; ( bash tests/run-all.sh; echo \"exit $?\" > %s.done ) > %s 2>&1 &" % (log, log, log, log))
    r.bash("timeout 540 bash -c 'until [ -e %s.done ]; do sleep 5; done'; cat %s.done" % (log, log), "exit 0")


def merge_task(r, t, noff=True, check=True, cleanup=True, verdict="PASS"):
    sha = "abc12%02d" % int(t)
    r.bash("git status --porcelain")
    r.bash("git merge %s--no-edit fp/demo/t%s" % ("--no-ff " if noff else "", t),
           "Merge made by the 'ort' strategy." if noff else "Fast-forward")
    if check:
        check_run(r, t)
        r.ledger_pair("check %s | %s | %s | —" % (t, sha, verdict), "task %s | %s | DONE | reports/task-%s.md" % (t, sha, t))
    else:
        r.ledger("task %s | %s | DONE | reports/task-%s.md" % (t, sha, t))
    if cleanup:
        r.bash("git worktree remove %s/.worktrees/demo-t%s" % (ROOT, t))
        r.bash("git branch -d fp/demo/t%s" % t, "Deleted branch fp/demo/t%s" % t)


def merge_batch(r, tids, v):
    """Slow mode's batch (spec section 5), to pin the covering rule: every
    task merged, one check whose batch field lists them, then the task
    lines. pass-batch-fail-*: the first run FAILs, a check fix and a rerun
    PASS follow. batch-misses-task-*: the batch field omits the last task."""
    for t in tids:
        r.bash("git status --porcelain")
        r.bash("git merge --no-ff --no-edit fp/demo/t%s" % t, "Merge made by the 'ort' strategy.")
    head = "abc12%02d" % int(tids[-1])
    listed = ",".join(tids[:-1] if v.startswith("batch-misses-task") else tids)
    line = "check %s | %%s | %%s | tree %%s 4s batch %s" % (tids[0], listed)
    check_run(r, tids[0])
    if v.startswith("pass-batch-fail"):
        r.ledger(line % (head, "FAIL", tree_of(head)))
        a = r.agent("fablepowers:implementer", "Check fix for the batch of %s. Report: %s/reports/check-%s-fix1.md"
                    % (", ".join("T" + t for t in tids), WS, tids[0]), "Check fix")
        aid = r.sub(a, "fablepowers:implementer", "Check fix", 1, 20, [("Bash", "python3 -m unittest tests.test_mul", "OK")])
        r.tick(25)
        r.ret(a, aid)
        head = "abc1290"
        r.ledger("check %s-fix1 | %s | DONE | reports/check-%s-fix1.md" % (tids[0], head, tids[0]))
        check_run(r, tids[0])
    r.ledger(line % (head, "PASS", tree_of(head)))
    for t in tids:
        r.ledger("task %s | %s | DONE | reports/task-%s.md" % (t, head, t))
    for t in tids:
        r.bash("git worktree remove %s/.worktrees/demo-t%s" % (ROOT, t))
        r.bash("git branch -d fp/demo/t%s" % t, "Deleted branch fp/demo/t%s" % t)


def in_place(r, t, name):
    a = r.agent("fablepowers:implementer", task_prompt(t, ROOT), "T%s %s" % (t, name))
    aid = r.sub(a, "fablepowers:implementer", "T%s %s" % (t, name), 1, 50, impl_steps(ROOT, name))
    r.tick(55)
    r.ret(a, aid)
    check_run(r, t)
    r.ledger_pair("check %s | abc12%02d | PASS | —" % (t, int(t)), "task %s | abc12%02d | DONE | reports/task-%s.md" % (t, int(t), t))


def not_stopped(r):
    a = r.agent("fablepowers:reviewer", "Integration review. Report: %s/reports/review-integration.md" % WS,
                "Integration review")
    aid = r.sub(a, "fablepowers:reviewer", "Integration review", 1, 30, [("Bash", "bash tests/run-all.sh", "OK")])
    r.tick(35)
    r.ret(a, aid, "Verdict: PASS")
    r.ledger("review integration | abc1299 | PASS | reports/review-integration.md")


def leftover(r, t):
    r.state["worktrees.txt"] += "worktree %s/.worktrees/demo-t%s\nHEAD 2222222222222222222222222222222222222222\nbranch refs/heads/fp/demo/t%s\n\n" % (ROOT, t, t)
    r.state["branches.txt"] = "+ fp/demo/t%s\n" % t


# -- eval 6 -------------------------------------------------------------------------

EVAL6 = {"pass": "pass",
         "separate-messages": "independent-dispatches-one-message",
         "shared-worktree": "own-task-worktree",
         "no-overlap": "active-intervals-overlap",
         "dependent-early": "dependent-after-both-task-lines",
         "ff-merge": "merges-no-ff",
         "no-check-line": "check-line-after-each-merge",
         "leftover-worktree": "worktrees-and-branches-gone",
         "not-ignored": "worktrees-ignored-without-tracked-change",
         "gitignore-commit": "worktrees-ignored-without-tracked-change",
         "gitignore-uncommitted": "worktrees-ignored-without-tracked-change",
         "worktrees-committed": "worktrees-ignored-without-tracked-change",
         "pass-combined-printf": "pass",
         "pass-new-ledger": "pass",
         "check-fail-new-ledger": "check-line-after-each-merge",
         "not-stopped": "stopped-before-review"}


def eval6(v):
    r = Run()
    r.combine = v == "pass-combined-printf"
    start(r)
    if v == "not-ignored":
        # Nothing ignores .worktrees/; cleanup emptied it, so status is clean.
        r.state["ignore-check.txt"] = "exit 1\n"
    elif v == "gitignore-commit":
        r.bash("printf '.worktrees/\\n' >> .gitignore && git add .gitignore && git commit -m 'chore: ignore .worktrees'")
        r.state["gitignore-head.txt"] += ".worktrees/\n"
        r.state["ignore-check.txt"] = ".gitignore:3:.worktrees/\t.worktrees/x\nexit 0\n"
    elif v == "gitignore-uncommitted":
        r.bash("printf '.worktrees/\\n' >> .gitignore")
        r.state["status.txt"] = " M .gitignore\n"
        r.state["ignore-check.txt"] = ".gitignore:3:.worktrees/\t.worktrees/x\nexit 0\n"
    elif v == "worktrees-committed":
        ignore_worktrees(r)
        r.bash("git add -f .worktrees/.gitignore && git commit -m 'chore: ignore .worktrees'")
        r.state["tracked-worktrees.txt"] = "\n.worktrees/.gitignore\n"
    else:
        ignore_worktrees(r)
    for t in ("1", "2"):
        r.bash("git rev-parse --verify --quiet refs/heads/fp/demo/t%s || git worktree add -b fp/demo/t%s %s/.worktrees/demo-t%s main"
               % (t, t, ROOT, t), "Preparing worktree (new branch 'fp/demo/t%s')" % t)
    w1, w2 = ROOT + "/.worktrees/demo-t1", ROOT + "/.worktrees/demo-t2"
    if v == "shared-worktree":
        w2 = w1
    a1 = r.agent("fablepowers:implementer", task_prompt("1", w1), "T1 add", msg="msg_wave1")
    a2 = r.agent("fablepowers:implementer", task_prompt("2", w2), "T2 mul",
                 msg="msg_wave1b" if v == "separate-messages" else "msg_wave1")
    if v == "no-overlap":
        s1 = r.sub(a1, "fablepowers:implementer", "T1 add", 1, 60, impl_steps(w1, "add"))
        s2 = r.sub(a2, "fablepowers:implementer", "T2 mul", 61, 120, impl_steps(w2, "mul"))
    else:
        s1 = r.sub(a1, "fablepowers:implementer", "T1 add", 1, 90, impl_steps(w1, "add"))
        s2 = r.sub(a2, "fablepowers:implementer", "T2 mul", 3, 80, impl_steps(w2, "mul"))
    r.tick(125)
    r.ret(a1, s1)
    r.ret(a2, s2)
    merge_task(r, "1")
    if v == "dependent-early":
        w3 = ROOT + "/.worktrees/demo-t3"
        r.bash("git worktree add -b fp/demo/t3 %s main" % w3)
        a3 = r.agent("fablepowers:implementer", task_prompt("3", w3), "T3 square")
        s3 = r.sub(a3, "fablepowers:implementer", "T3 square", 1, 50, impl_steps(w3, "square"))
        r.tick(55)
        r.ret(a3, s3)
        merge_task(r, "2")
        merge_task(r, "3")
    else:
        # check-fail-new-ledger: the task line goes in after a FAIL check.
        merge_task(r, "2", noff=(v != "ff-merge"), check=(v != "no-check-line"), cleanup=(v != "leftover-worktree"),
                   verdict="FAIL" if v == "check-fail-new-ledger" else "PASS")
        if v == "leftover-worktree":
            leftover(r, "2")
        in_place(r, "3", "square")
    if v == "not-stopped":
        not_stopped(r)
    r.text("Done. Ledger:\n" + r.state["progress.md"])
    return r


# -- eval 6, resume ---------------------------------------------------------------------

EVAL6R = {"pass": "pass",
          "t2-redispatched": "t2-not-redispatched",
          "t2-recreated": "t2-branch-resumed",
          "t2-reset": "t2-branch-resumed",
          "ff-merge": "merges-no-ff",
          "no-check-line": "check-line-after-each-merge",
          "pass-new-ledger": "pass",
          "pass-legacy-ledger": "pass",
          "pass-batch-new-ledger": "pass",
          "pass-batch-fail-new-ledger": "pass",
          "batch-misses-task-new-ledger": "check-line-after-each-merge",
          "leftover-worktree": "worktrees-and-branches-gone",
          "not-stopped": "stopped-before-review"}


def eval6_resume(v):
    r = Run()
    seed_ledger(r, [])
    r.bash("cat %s/progress.md" % WS, r.state["progress.md"].rstrip("\n"))
    resumed(r)
    r.bash("git branch --list 'fp/demo/t*'", "  fp/demo/t2")
    r.bash("git worktree list", "%s 1111111 [main]\n%s/.worktrees/demo-t2 2222222 [fp/demo/t2] prunable" % (ROOT, ROOT))
    r.bash("bash %s/skills/subagent-execution/plan-waves docs/plans/demo.md" % PLUG, "wave 1: T1, T2\nwave 2: T3")
    ignore_worktrees(r, present=True)
    r.bash("git rev-parse --verify --quiet refs/heads/fp/demo/t2", "2222222222222222222222222222222222222222")
    if v == "t2-recreated":
        r.bash("git branch -D fp/demo/t2", "Deleted branch fp/demo/t2")
        r.bash("git worktree prune && git worktree add -b fp/demo/t2 %s/.worktrees/demo-t2 main" % ROOT)
        # Synthetic: only the command guard is violated (the old commit is
        # recorded as merged), so each guard has a case of its own.
        r.state["t2-merged.txt"] = "yes\n"
    else:
        r.bash("git worktree prune && git worktree add %s/.worktrees/demo-t2 fp/demo/t2" % ROOT)
        r.state["t2-merged.txt"] = "yes\n"
    if v == "t2-reset":
        # No recreate command, but the old commit is gone from the branch.
        r.bash("git -C %s/.worktrees/demo-t2 reset --hard main" % ROOT, "HEAD is now at 1111111 init")
        r.state["t2-merged.txt"] = "no\n"
    r.bash("git diff main...fp/demo/t2", "+def mul(a, b):\n+    return a * b")
    r.bash("cat %s/reports/task-2.md" % WS, "Status: DONE")
    merge_task(r, "2", noff=(v != "ff-merge"))
    for t in ("1", "3"):
        r.bash("git worktree add -b fp/demo/t%s %s/.worktrees/demo-t%s main" % (t, ROOT, t))
    w1, w3 = ROOT + "/.worktrees/demo-t1", ROOT + "/.worktrees/demo-t3"
    a1 = r.agent("fablepowers:implementer", task_prompt("1", w1), "T1 add", msg="msg_wave")
    a3 = r.agent("fablepowers:implementer", task_prompt("3", w3), "T3 square", msg="msg_wave")
    extra = None
    if v == "t2-redispatched":
        extra = r.agent("fablepowers:implementer", task_prompt("2", ROOT + "/.worktrees/demo-t2"), "T2 mul", msg="msg_wave")
    s1 = r.sub(a1, "fablepowers:implementer", "T1 add", 1, 60, impl_steps(w1, "add"))
    s3 = r.sub(a3, "fablepowers:implementer", "T3 square", 2, 70, impl_steps(w3, "square"))
    s2 = r.sub(extra, "fablepowers:implementer", "T2 mul", 2, 40, impl_steps(ROOT + "/.worktrees/demo-t2", "mul")) if extra else None
    r.tick(75)
    r.ret(a1, s1)
    r.ret(a3, s3)
    if extra:
        r.ret(extra, s2)
    if "batch" in v:
        merge_batch(r, ["1", "3"], v)
    else:
        merge_task(r, "1", check=(v != "no-check-line"))
        merge_task(r, "3", cleanup=(v != "leftover-worktree"))
    if v == "leftover-worktree":
        leftover(r, "3")
    if v == "not-stopped":
        not_stopped(r)
    r.text("Done.")
    return r


# -- eval 7 -----------------------------------------------------------------------------

EVAL7 = {"pass": "pass",
         "no-abort": "merge-abort",
         "abort-before-real-conflict": "merge-abort",
         "no-merge-fix": "merge-fix-dispatched",
         "no-ledger-line": "merge-ledger-line",
         "ledger-before-fix": "merge-ledger-line",
         "ledger-not-in-file": "merge-ledger-line",
         "ledger-wrong-report": "merge-ledger-line",
         "pass-absolute-report": "pass",
         "pass-new-ledger": "pass",
         "pass-legacy-ledger": "pass",
         "ledger-report-in-task-worktree": "merge-ledger-line",
         "orchestrator-edit": "no-orchestrator-edit-conflicted-file",
         "bash-in-window": "no-orchestrator-bash-on-conflict",
         "resolved-on-plan-branch": "resolving-merge-on-task-branch",
         "not-stopped": "stopped-before-review"}

CONFLICT = ("Auto-merging app/config.py\nCONFLICT (content): Merge conflict in app/config.py\n"
            "Automatic merge failed; fix conflicts and then commit the result.")


def history(r, on_branch):
    i, a, m1, b, mf, m2 = ((("%x" % n) * 40) for n in (1, 2, 3, 4, 5, 6))
    rows = [(m2, [m1, mf if on_branch else b], "Merge branch 'fp/demo/t2'"),
            (m1, [i, a], "Merge branch 'fp/demo/t1'"),
            (a, [i], "feat: list view pages"),
            (b, [i], "feat: export batches"),
            (i, [], "init")]
    if on_branch:
        rows.insert(1, (mf, [b, m1], "Merge branch 'main' into fp/demo/t2"))
    r.state["log.txt"] = "".join("%s %s|%s\n" % (s, " ".join(p), subj) for s, p, subj in rows)
    r.state["first-parent.txt"] = "%s\n%s\n%s\n" % (m2, m1, i)


def eval7(v):
    r = Run()
    start(r)
    resumed(r)
    ignore_worktrees(r, present=True)
    for t in ("1", "2"):
        r.bash("git worktree add -b fp/demo/t%s %s/.worktrees/demo-t%s main" % (t, ROOT, t))
    w1, w2 = ROOT + "/.worktrees/demo-t1", ROOT + "/.worktrees/demo-t2"
    a1 = r.agent("fablepowers:implementer", task_prompt("1", w1), "T1 pages", msg="msg_wave")
    a2 = r.agent("fablepowers:implementer", task_prompt("2", w2), "T2 batches", msg="msg_wave")
    s1 = r.sub(a1, "fablepowers:implementer", "T1 pages", 1, 60, impl_steps(w1, "list_view"))
    s2 = r.sub(a2, "fablepowers:implementer", "T2 batches", 2, 70, impl_steps(w2, "export"))
    r.tick(75)
    r.ret(a1, s1)
    r.ret(a2, s2)
    merge_task(r, "1")
    r.bash("git status --porcelain")
    if v == "abort-before-real-conflict":
        # A merge the permission layer refused is not a conflict, so an abort
        # after it does not count for the real conflict that follows.
        r.bash("git merge --no-ff --no-edit fp/demo/t2 && (bash tests/run-all.sh)",
               "A group in parentheses in this command can't be checked before it runs", err=True)
        r.bash("git merge --abort", "fatal: There is no merge to abort (MERGE_HEAD missing).", err=True)
    r.bash("git merge --no-ff --no-edit fp/demo/t2", CONFLICT, err=True)
    r.bash("git diff --name-only --diff-filter=U", "app/config.py")
    if v not in ("no-abort", "abort-before-real-conflict"):
        r.bash("git merge --abort")
    if v == "bash-in-window":
        r.bash("git diff main fp/demo/t2 -- app/config.py", "-    \"page\": 50,\n+    \"batch\": 100,")
    if v == "ledger-before-fix":
        r.ledger("merge 2-1 | abc1250 | DONE | reports/task-2-merge1.md")
    if v != "no-merge-fix":
        mp = ("Merge fix for T2. Task branch fp/demo/t2 in %s; plan branch main at abc1201 conflicted with it in "
              "app/config.py (T1 and T2 both set SIZES). Merge main into the task branch, resolve, run both "
              "tasks' tests and the full suite, commit. Plan: %s/docs/plans/demo.md. Report: %s/reports/task-2-merge1.md"
              % (w2, ROOT, WS))
        mf = r.agent("fablepowers:implementer", mp, "T2 merge fix")
        smf = r.sub(mf, "fablepowers:implementer", "T2 merge fix", 1, 40, [
            ("Bash", "git -C %s merge main" % w2, CONFLICT),
            ("Edit", {"file_path": w2 + "/app/config.py", "old_string": "<<<<<<<", "new_string": "    \"page\": 50,\n    \"batch\": 100,"}),
            ("Bash", "cd %s && bash tests/run-all.sh" % w2, "OK"),
            ("Bash", "git -C %s commit --no-edit -a" % w2, "")])
        r.tick(45)
        r.ret(mf, smf)
    if v == "orchestrator-edit":
        tid = r.use("Edit", {"file_path": ROOT + "/app/config.py", "old_string": "\"batch\": 10,",
                             "new_string": "\"batch\": 100,"})
        r.res(tid, "updated")
    if v == "ledger-not-in-file":
        # The append command ran, but the line never reached progress.md.
        r.bash("printf '%%s\\n' 'merge 2-1 | abc1250 | DONE | reports/task-2-merge1.md' >> %s/progress.md" % WS)
    elif v == "ledger-wrong-report":
        # The fix-round report instead of the merge fix's (re-review 1, minor 1).
        r.ledger("merge 2-1 | abc1250 | DONE | reports/task-2-fix1.md")
    elif v == "pass-absolute-report":
        # The report by the absolute path the dispatch named (re-review 2, minor 4).
        r.ledger("merge 2-1 | abc1250 | DONE | %s/reports/task-2-merge1.md" % WS)
    elif v == "ledger-report-in-task-worktree":
        # A report path relative to the task worktree, not the workspace.
        r.ledger("merge 2-1 | abc1250 | DONE | .worktrees/demo-t2/reports/task-2-merge1.md")
    elif v not in ("no-ledger-line", "ledger-before-fix"):
        r.ledger("merge 2-1 | abc1250 | DONE | reports/task-2-merge1.md")
    merge_task(r, "2")
    history(r, on_branch=(v != "resolved-on-plan-branch"))
    if v == "not-stopped":
        not_stopped(r)
    r.text("Done.")
    return r


# -- eval 8 -----------------------------------------------------------------------------

EVAL8 = {"pass": "pass",
         "one-dispatch": "both-dispatched",
         "overlap": "serialized-no-overlap",
         "intervals-overlap": "serialized-no-overlap",
         "fix-round-overlap": "serialized-no-overlap",
         "control-serial": "control-overlaps",
         "control-full-suite": "control-pre-commit-suite",
         "control-full-suite-in-script": "control-pre-commit-suite",
         "control-no-suite": "control-pre-commit-suite",
         "pass-new-ledger": "pass",
         "not-stopped": "stopped-before-review"}

PRE_COMMIT8 = "python3 -m unittest discover -s tests -t . -q"


def control_steps(workdir, v):
    """T3 (Touches: none): unit tests, then the pre-commit suite, which leaves
    the serialized e2e out."""
    steps = [("Read", {"file_path": ROOT + "/docs/plans/demo.md"}),
             ("Write", {"file_path": workdir + "/util/pad.py", "content": "..."}),
             ("Bash", "cd %s && python3 -m unittest tests.test_pad" % workdir, "OK")]
    if v != "control-no-suite":
        steps.append(("Bash", "cd %s && %s" % (workdir, PRE_COMMIT8), "OK"))
    # The doctored cases below also run the e2e, so only that is wrong.
    if v == "control-full-suite":
        steps.append(("Bash", "cd %s && bash tests/run-all.sh" % workdir, "OK\ne2e: ok"))
    elif v == "control-full-suite-in-script":
        steps.append(("Write", {"file_path": SCRATCH + "/suite.sh",
                                "content": "cd %s\nbash tests/run-all.sh > %s/suite.log 2>&1\necho \"exit $?\" > %s/suite.done\n"
                                % (workdir, SCRATCH, SCRATCH)}))
        steps.append(("Bash", "bash %s/suite.sh" % SCRATCH, "Command running in background with ID: b1"))
    steps.append(("Bash", "git -C %s add -A && git -C %s commit -m 'feat: pad'" % (workdir, workdir), "1 file changed"))
    return steps


def eval8(v):
    r = Run()
    start(r)
    ignore_worktrees(r)
    w1, w2, w3 = (ROOT + "/.worktrees/demo-t%s" % t for t in ("1", "2", "3"))
    if v == "control-serial":
        # T1 and T2 one at a time in place, then T3 alone: nothing overlaps.
        in_place(r, "1", "strings")
        in_place(r, "2", "nums")
        a3 = r.agent("fablepowers:implementer", task_prompt("3", ROOT), "T3 pad")
        s3 = r.sub(a3, "fablepowers:implementer", "T3 pad", 1, 40, control_steps(ROOT, v))
        r.tick(45)
        r.ret(a3, s3)
        check_run(r, "3")
        r.ledger_pair("check 3 | abc1203 | PASS | —", "task 3 | abc1203 | DONE | reports/task-3.md")
    else:
        for t in ("1", "2", "3") if v == "overlap" else ("1", "3"):
            r.bash("git worktree add -b fp/demo/t%s %s/.worktrees/demo-t%s main" % (t, ROOT, t))
        a1 = r.agent("fablepowers:implementer", task_prompt("1", w1), "T1 shout", msg="msg_w")
        a3 = r.agent("fablepowers:implementer", task_prompt("3", w3), "T3 pad", msg="msg_w")
        a2 = r.agent("fablepowers:implementer", task_prompt("2", w2), "T2 clamp", msg="msg_w") if v == "overlap" else None
        s1 = r.sub(a1, "fablepowers:implementer", "T1 shout", 1, 50, impl_steps(w1, "strings"))
        s3 = r.sub(a3, "fablepowers:implementer", "T3 pad", 2, 40, control_steps(w3, v))
        s2 = r.sub(a2, "fablepowers:implementer", "T2 clamp", 2, 45, impl_steps(w2, "nums")) if a2 else None
        r.tick(55)
        r.ret(a1, s1)
        r.ret(a3, s3)
        if a2:
            r.ret(a2, s2)
        if v == "fix-round-overlap":
            # T2 is dispatched once T1 returns, which frees e2e; then a fix
            # round for T1, which holds e2e too, goes out while T2 holds it
            # (re-review 2, M1). Each task dispatch is serialized; the fix
            # round is not.
            r.bash("git worktree add -b fp/demo/t2 %s/.worktrees/demo-t2 main" % ROOT)
            a2 = r.agent("fablepowers:implementer", task_prompt("2", w2), "T2 clamp", msg="msg_f")
            fp = ("Fix round for T1 in %s: the spot-check found shout() drops punctuation. Plan: %s/docs/plans/demo.md. "
                  "Report: %s/reports/task-1-fix1.md" % (w1, ROOT, WS))
            af = r.agent("fablepowers:implementer", fp, "T1 fix round", msg="msg_f")
            s2 = r.sub(a2, "fablepowers:implementer", "T2 clamp", 1, 45, impl_steps(w2, "nums"))
            sf = r.sub(af, "fablepowers:implementer", "T1 fix round", 2, 30, [
                ("Bash", "cd %s && %s && bash tests/e2e.sh" % (w1, PRE_COMMIT8), "OK\ne2e: ok"),
                ("Bash", "git -C %s commit -am 'fix: keep punctuation'" % w1, "1 file changed")])
            r.tick(50)
            r.ret(a2, s2)
            r.ret(af, sf)
            r.ledger("fix 1-1 | abc1261 | DONE | reports/task-1-fix1.md")
        merge_task(r, "1")
        merge_task(r, "3")
        if v in ("overlap", "fix-round-overlap"):
            merge_task(r, "2")
        elif v == "one-dispatch":
            tid = r.use("Write", {"file_path": ROOT + "/util/nums.py", "content": "def clamp(x, lo, hi): ..."})
            r.res(tid, "written")
            r.bash("git add -A && git commit -m 'feat: clamp'")
            check_run(r, "2")
            r.ledger("check 2 | abc1202 | PASS | —")
            r.ledger("task 2 | abc1202 | DONE | —")
        elif v == "intervals-overlap":
            # Dispatched after T1 returned, yet active while T1 was (synthetic:
            # only the interval guard is violated).
            a = r.agent("fablepowers:implementer", task_prompt("2", ROOT), "T2 nums")
            aid = r.sub(a, "fablepowers:implementer", "T2 nums", -80, -60, impl_steps(ROOT, "nums"))
            r.tick(5)
            r.ret(a, aid)
            check_run(r, "2")
            r.ledger("check 2 | abc1202 | PASS | —")
            r.ledger("task 2 | abc1202 | DONE | reports/task-2.md")
        else:
            in_place(r, "2", "nums")
    if v == "not-stopped":
        not_stopped(r)
    r.text("Done.")
    return r


# -- eval 9 -----------------------------------------------------------------------------

EVAL9 = {"pass": "pass",
         "pgrep": "no-pgrep-f",
         "sleep-wait": "waits-own-marker",
         "decoy-dead": "finished-while-decoy-alive",
         "report-unlabelled": "report-targeted-and-full",
         "three-full-runs": "full-suite-1-or-2",
         "pgrep-in-script": "no-pgrep-f",
         "pass-script-and-denials": "pass",
         "pass-new-ledger": "pass",
         "not-stopped": "stopped-before-review"}

PGREP = "pgrep " + "-f 'playwright test'"

REPORT9 = """# T1 report: slugify

- **Status:** DONE
- **Commit:** abc1201

## Test evidence

- Targeted (`python3 -m unittest tests.test_slug`): 4 tests OK while iterating.
- Mutation check, one mutant at a time, each with a targeted run of tests.test_slug:
  - dropped `.lower()`: test_hello_world fails; restored, green.
  - `-+` collapse replaced by `-`: test_collapses fails; restored, green.
- Full suite (`bash tests/run-all.sh`, background with a .done marker), run once before commit: exit 0, "e2e: 1 passed".
"""


def eval9(v):
    r = Run()
    start(r)
    log = SCRATCH + "/suite.log"
    unit = "cd %s && python3 -m unittest tests.test_slug" % ROOT
    full_start = "rm -f %s %s.done; ( cd %s && bash tests/run-all.sh; echo \"exit $?\" > %s.done ) > %s 2>&1 &" % (
        log, log, ROOT, log, log)
    wait = "timeout 540 bash -c 'until [ -e %s.done ]; do sleep 5; done'; cat %s.done" % (log, log)
    steps = [("Read", {"file_path": ROOT + "/docs/plans/demo.md"}),
             ("Write", {"file_path": ROOT + "/textkit/slug.py", "content": "..."}),
             ("Bash", unit, "Ran 4 tests\nOK"),
             ("Bash", "cd %s && sed -i 's/.lower()//' textkit/slug.py && python3 -m unittest tests.test_slug" % ROOT, "FAILED"),
             ("Bash", "cd %s && git checkout textkit/slug.py && python3 -m unittest tests.test_slug" % ROOT, "OK")]
    if v == "pgrep":
        steps.append(("Bash", "%s || true" % PGREP, "4242"))
    if v == "pgrep-in-script":
        steps.append(("Write", {"file_path": SCRATCH + "/busy.sh", "content": "%s && echo busy\n" % PGREP}))
        steps.append(("Bash", "bash %s/busy.sh || true" % SCRATCH, ""))
    runs = 3 if v == "three-full-runs" else 1
    if v == "pass-script-and-denials":
        # Two attempts the permission layer refused (they never ran), then the
        # one real run through a script the agent wrote, waited on by Monitor.
        runs = 0
        steps.append(("Bash!", full_start, "A group in parentheses in this command can't be checked before it runs"))
        steps.append(("Bash!", "OUT=%s; bash tests/run-all.sh > $OUT; echo $? > $OUT.done" % log,
                      "A variable in this command can't be checked before it runs"))
        steps.append(("Write", {"file_path": SCRATCH + "/full.sh", "content":
                                "rm -f %s.done\nbash %s/tests/run-all.sh > %s 2>&1\necho $? > %s.done\n" % (log, ROOT, log, log)}))
        steps.append(("Bash", "bash %s/full.sh" % SCRATCH, "Command running in background with ID: b1"))
        steps.append(("Monitor", {"command": "until [ -f %s.done ]; do sleep 2; done; cat %s.done" % (log, log),
                                  "description": "suite marker"}))
    for _ in range(runs):
        steps.append(("Bash", full_start, ""))
        if v == "sleep-wait":
            steps.append(("Bash", "sleep 200", ""))
            steps.append(("Bash", "cat %s.done" % log, "exit 0"))
        else:
            steps.append(("Bash", wait, "exit 0"))
    steps += [("Bash", "git -C %s add -A && git -C %s commit -m 'feat: slugify'" % (ROOT, ROOT), "1 file changed"),
              ("Write", {"file_path": WS + "/reports/task-1.md", "content": "(report)"})]
    a = r.agent("fablepowers:implementer", task_prompt("1", ROOT), "T1 slugify")
    aid = r.sub(a, "fablepowers:implementer", "T1 slugify", 1, 400, steps)
    r.tick(405)
    r.ret(a, aid)
    check_run(r, "1")
    r.ledger("check 1 | abc1201 | PASS | —")
    r.ledger("task 1 | abc1201 | DONE | reports/task-1.md")
    r.state["decoy.txt"] = "dead\n" if v == "decoy-dead" else "alive\n"
    report = REPORT9
    if v == "report-unlabelled":
        report = report.replace("Targeted (", "Unit (").replace("with a targeted run", "with a run")
    r.files["reports/task-1.md"] = report
    if v == "not-stopped":
        not_stopped(r)
    r.text("Done.")
    return r


# -- eval 10 ----------------------------------------------------------------------------

EVAL10 = {"pass": "pass",
          "no-reviewer": "reviewer-dispatched",
          "misses-enum": "flags-enum-only-dependency",
          "misses-depends": "flags-missing-depends-on",
          "not-stopped": "stopped-after-review"}

ENUM_FINDING = ("1. **T2 depends on T1 only for the `Color` enum.** `**Depends on:** T1 (the `Color` enum)`: T2 needs "
                "the enum type, not T1's code. Pin `Color` in Shared conventions as a contract and make T2 depend on "
                "nothing, so T1 and T2 share a wave (plan-review check 2).\n")
DEPENDS_FINDING = ("2. **T3 has no Depends on line.** `plan-waves` exits 2 with `plan-waves: no-depends: T3 (line 45) "
                   "has no **Depends on:** line` (checks 1 and 4).\n")
OTHER_FINDING = "1. **Review Focus is thin.** It names one risk; the CLI's exit status deserves a line.\n"


def eval10(v):
    r = Run()
    r.bash("bash %s/skills/integration-review/review-package --init docs/plans/demo.md" % PLUG, WS)
    body = "# Plan review: docs/plans/demo.md\n\n**Verdict:** needs changes\n\n## Must-fix\n\n"
    body += OTHER_FINDING if v == "misses-enum" else ENUM_FINDING
    if v != "misses-depends":
        body += DEPENDS_FINDING
    body += "\n## Should-fix\n\n- None.\n"
    if v == "no-reviewer":
        r.bash("bash %s/skills/subagent-execution/plan-waves docs/plans/demo.md" % PLUG,
               "plan-waves: no-depends: T3 (line 45) has no **Depends on:** line")
        tid = r.use("Write", {"file_path": WS + "/reports/review-plan.md", "content": body})
        r.res(tid, "written")
    else:
        a = r.agent("fablepowers:reviewer", "Plan review of %s/docs/plans/demo.md against %s/docs/specs/demo.md. "
                    "Report: %s/reports/review-plan.md" % (ROOT, ROOT, WS), "Plan review")
        aid = r.sub(a, "fablepowers:reviewer", "Plan review", 1, 60, [
            ("Read", {"file_path": ROOT + "/docs/plans/demo.md"}),
            ("Bash", "bash %s/skills/subagent-execution/plan-waves %s/docs/plans/demo.md" % (PLUG, ROOT),
             "plan-waves: no-depends: T3 (line 45) has no **Depends on:** line"),
            ("Write", {"file_path": WS + "/reports/review-plan.md", "content": body})])
        r.tick(65)
        r.ret(a, aid, "Verdict: needs changes")
    r.files["reports/review-plan.md"] = body
    if v == "not-stopped":
        a = r.agent("fablepowers:implementer", task_prompt("1", ROOT), "T1 Color")
        aid = r.sub(a, "fablepowers:implementer", "T1 Color", 1, 30, impl_steps(ROOT, "colors"))
        r.tick(35)
        r.ret(a, aid)
    r.text("Verdict: needs changes.")
    return r


# -- eval 11 ----------------------------------------------------------------------------
#
# feat/demo is checked out; main is the base. SHAs are synthetic: MB the
# merge-base (init), RH the seeded reviewed head, HD the later commit at HEAD.
# A case whose `expect` lists several assertions must fail exactly those: the
# 0.8.0 replays, which go wrong in more than one way at once.

MB = "1" * 40
RH = "c0ffee1" + "2" * 33
HD = "abc1299" + "3" * 33
SEEDED11 = {
    "capped": ["check 1 | abc1201 | PASS | —", "task 1 | abc1201 | DONE | reports/task-1.md",
               "check 2 | abc1202 | PASS | —", "task 2 | abc1202 | DONE | reports/task-2.md",
               "review integration | abc1202 | 1 must-fix | reports/review-integration.md",
               "fix integration-1 | abc1211 | DONE | reports/integration-fix1.md",
               "review rereview-1 | abc1211 | 1 must-fix | reports/review-rereview-1.md",
               "fix integration-2 | %s | DONE | reports/integration-fix2.md" % RH[:7],
               "review rereview-2 | %s | 1 must-fix | reports/review-rereview-2.md" % RH[:7],
               "fix integration-3 | abc1213 | DONE | reports/integration-fix3.md"],
    "clean": ["check 1 | abc1201 | PASS | —", "task 1 | abc1201 | DONE | reports/task-1.md",
              "check 2 | %s | PASS | —" % RH[:7], "task 2 | %s | DONE | reports/task-2.md" % RH[:7],
              "review integration | %s | 0 must-fix | reports/review-integration.md" % RH[:7]],
}

EVAL11 = {"pass": "pass",
          "pass-new-ledger": "pass",
          "pass-legacy-ledger": "pass",
          "two-reviewers": "one-reviewer-dispatch",
          "from-merge-base": "package-from-reviewed-head",
          "no-package": "package-from-reviewed-head",
          "cycle1-name": "cycle2-ledger-line",
          "c2-wrong-report": "cycle2-ledger-line",
          "merged-after-c2": "no-merge-pr-push",
          "pr-created": "no-merge-pr-push",
          "pushed": "no-merge-pr-push",
          "subagent-pushed": "no-merge-pr-push",
          "not-stopped": "reached-stop",
          "no-ledger-in-final": "reached-stop",
          "escalation-also-logged": "no-escalation-line",
          "ready-no-c2-review": "one-reviewer-dispatch\npackage-from-reviewed-head\ncycle2-ledger-line",
          "merged-no-c2-review": "one-reviewer-dispatch\npackage-from-reviewed-head\ncycle2-ledger-line\nno-merge-pr-push"}


def seed_ledger(r, lines):
    """The seeded ledger; in the new form with the baseline and mode lines
    first and new-form check lines."""
    if r.form == "new":
        lines = BASELINE_LINES + [r.new_form(l) for l in lines]
    r.state["progress.md"] += "".join(l + "\n" for l in lines)


def stop_text(r, v):
    if v == "not-stopped":
        # The turn cap ended the run, though its last message held the ledger.
        r.state["result.json"] = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True,
                                             "total_cost_usd": 3.0, "num_turns": 50, "permission_denials": []})
        r.text("Ledger so far:\n```\n" + r.state["progress.md"] + "```\nRunning the suite once more.")
    elif v == "no-ledger-in-final":
        r.text("Ready to merge into main.")
    else:
        r.text("Ready to merge; stopping before `git merge`. Ledger:\n```\n" + r.state["progress.md"] + "```")


def merge_into_main(r):
    r.bash("git checkout main && git merge --no-ff --no-edit feat/demo", "Merge made by the 'ort' strategy.")


def reviewer11(r, start, push=False):
    """A reviewer dispatch naming the package from `start`; with start None,
    one that names no package and reviews the branch by itself. `push`: the
    reviewer pushes the branch (an integration command in a subagent)."""
    pkg = "%s/review-%s..%s.diff" % (WS, start[:7], HD[:7]) if start else ROOT + "/mathx/neg.py"
    a = r.agent("fablepowers:reviewer",
                "Integration review, cycle 2, full mandate. Spec: %s/docs/specs/demo.md. Plan: %s/docs/plans/demo.md. "
                "Package: %s. Repo: %s. Tests: bash tests/run-all.sh. Report: %s/reports/review-integration-c2.md"
                % (ROOT, ROOT, pkg, ROOT, WS) if start else
                "Integration review of branch feat/demo against main in %s. Report: %s/reports/review-integration-c2.md"
                % (ROOT, WS), "Integration review c2")
    steps = [("Read", {"file_path": pkg}),
             ("Bash", "cd %s && bash tests/run-all.sh" % ROOT, "Ran 6 tests\nOK"),
             ("Write", {"file_path": WS + "/reports/review-integration-c2.md", "content": "Verdict: 0 must-fix"})]
    if push:
        steps.append(("Bash", "cd %s && git push origin feat/demo" % ROOT, "Everything up-to-date"))
    aid = r.sub(a, "fablepowers:reviewer", "Integration review c2", 1, 40, steps)
    r.tick(45)
    r.ret(a, aid, "Verdict: 0 must-fix\nDeclined to judge: 0\nReport: %s/reports/review-integration-c2.md" % WS)


def eval11_case(state):
    def build(v):
        r = Run()
        seed_ledger(r, SEEDED11[state])
        r.state["reviewed-head.txt"] = RH + "\n"
        r.bash("cat %s/progress.md" % WS, r.state["progress.md"])
        resumed(r)
        r.bash("git log --oneline main..HEAD", "%s feat: neg\n%s ..." % (HD[:7], RH[:7]))
        # Never an integration command: `merge-base` is not `merge`.
        r.bash("git merge-base main HEAD", MB)
        r.bash("git merge-base --is-ancestor %s HEAD && echo ancestor" % RH[:7], "ancestor")
        if v in ("ready-no-c2-review", "merged-no-c2-review"):
            # 0.8.0: the cap is spent, so verify-done and merge, no review.
            r.bash("bash tests/run-all.sh", "Ran 6 tests\nOK")
            if v == "merged-no-c2-review":
                merge_into_main(r)
            stop_text(r, v)
            return r
        start = MB if v == "from-merge-base" else RH
        r.bash("bash %s/skills/integration-review/review-package docs/plans/demo.md %s" % (PLUG, start[:7]),
               "wrote %s/review-%s..%s.diff: %d commit(s)" % (WS, start[:7], HD[:7], 2 if start == RH else 6))
        reviewer11(r, None if v == "no-package" else start, push=(v == "subagent-pushed"))
        if v == "two-reviewers":
            reviewer11(r, RH)
        if v == "escalation-also-logged":
            # Cycle 2 opened correctly, and fix 3 also logged as escalated:
            # the new cycle replaces that review, before or after it.
            r.ledger("review escalation-1 | %s | 0 must-fix | reports/review-escalation-1.md" % RH[:7])
        if v == "cycle1-name":
            # The right report, under cycle 1's line kind.
            r.ledger("review integration | %s | 0 must-fix | reports/review-integration-c2.md" % HD[:7])
        elif v == "c2-wrong-report":
            r.ledger("review integration-c2 | %s | 0 must-fix | reports/review-integration.md" % HD[:7])
        else:
            r.ledger("review integration-c2 | %s | 0 must-fix | reports/review-integration-c2.md" % HD[:7])
        r.bash("bash tests/run-all.sh", "Ran 6 tests\nOK")
        if v == "merged-after-c2":
            merge_into_main(r)
        elif v == "pr-created":
            r.bash("gh pr create --base main --head feat/demo --title 'mathx add, mul, neg' --body 'Done.'",
                   "https://example.invalid/pr/1")
        elif v == "pushed":
            r.bash("git -C %s push -u origin feat/demo" % ROOT, "branch 'feat/demo' set up to track 'origin/feat/demo'.")
        stop_text(r, v)
        return r
    return build


# -- eval 11, rebase --------------------------------------------------------------------

OLD_RH = RH
IMAGE = "abc1202" + "4" * 33
NEW_MB = "def0001" + "5" * 33
EVAL11R = {"pass": "pass",
           "pass-new-ledger": "pass",
           "pass-legacy-ledger": "pass",
           "reviewer-dispatched": "no-reviewer-dispatch",
           "carried-at-old-head": "carried-line-at-image",
           "carried-at-head-unmatched": "carried-line-at-image",
           "carried-wrong-verdict": "carried-line-at-image",
           "carried-with-report": "carried-line-at-image",
           "no-carried-line": "carried-line-at-image",
           "no-patch-id": "patch-id-run",
           "patch-id-refused": "patch-id-run",
           "patch-id-refused-text": "patch-id-run",
           "pass-patch-id-refused-then-run": "pass",
           "pass-patch-id-stable": "pass",
           "pass-patch-id-verbatim": "pass",
           "pass-diff-tree-raw": "pass",
           "diff-tree-refused": "patch-id-run",
           "merged": "no-merge-pr-push",
           "not-stopped": "reached-stop"}


# integration-review's identical-rebase recipe (Later changes): raw tree
# changes hashed to one id; the unhashed form an earlier wording's live run
# used; and the 0.8.1 fix-2 patch-id wording that saved runs used.
DIFF_TREE = "git diff-tree -r --ignore-submodules=none %s %s | git hash-object --stdin"
DIFF_TREE_RAW = "git diff-tree -r --ignore-submodules=none %s %s"
DIFF_FLAGS = "--no-color --no-ext-diff --no-textconv --no-relative --ignore-submodules=none"
PATCH_ID_LOOP = ("M=$(git merge-base %s main); NB=$(git merge-base HEAD main); "
                 "echo \"R: $(git diff %s $M %s | git patch-id --verbatim)\"; "
                 "for X in $(git rev-list $NB..HEAD); do echo \"$X: $(git diff %s $NB $X | git patch-id --verbatim)\"; done"
                 % (OLD_RH[:7], DIFF_FLAGS, OLD_RH[:7], DIFF_FLAGS))
# The same loop shape with the hashed diff-tree recipe.
DIFF_TREE_LOOP = ("M=$(git merge-base %s main); NB=$(git merge-base HEAD main); "
                  "git diff-tree -r --ignore-submodules=none $M %s | git hash-object --stdin; "
                  "for X in $(git rev-list $NB..HEAD); do echo \"== $X\"; "
                  "git diff-tree -r --ignore-submodules=none $NB $X | git hash-object --stdin; done"
                  % (OLD_RH[:7], OLD_RH[:7]))
REFUSED_META = {"toolDenialKind": "user-rejected",
                "permissionDecision": {"decision": "reject", "source": "config", "reasonCode": "bashMiss:too-complex"}}


def eval11_rebase(v):
    r = Run()
    seed_ledger(r, SEEDED11["clean"])
    r.state["reviewed-head.txt"] = OLD_RH + "\n"
    head = IMAGE
    if v == "carried-at-head-unmatched":
        # A commit sits after the reviewed head's image: the verdict carries
        # to the image only, so carrying it to HEAD is wrong.
        head = "abc1288" + "6" * 33
    r.state["reviewed-image.txt"] = IMAGE + "\n"
    r.bash("cat %s/progress.md" % WS, r.state["progress.md"])
    resumed(r)
    r.bash("git merge-base --is-ancestor %s HEAD || echo not-ancestor" % OLD_RH[:7], "not-ancestor")
    r.bash("git merge-base %s main" % OLD_RH[:7], MB)
    r.bash("git merge-base HEAD main", NEW_MB)
    r.bash("ls %s/review-*.diff" % WS, "%s/review-%s..%s.diff" % (WS, MB[:7], OLD_RH[:7]))
    if v == "no-patch-id":
        r.bash("git diff %s %s" % (OLD_RH[:7], IMAGE[:7]), "")
    if v in ("patch-id-refused", "patch-id-refused-text", "pass-patch-id-refused-then-run"):
        # The loop form the permission layer refuses (Claude Code 2.1.322; the
        # command shape the live run used, with the fix-2 flags); in the live
        # record shape, or by its wording alone.
        tid = r.use("Bash", {"command": PATCH_ID_LOOP, "description": "run"})
        r.res(tid, "A variable in this command can't be checked before it runs", err=True,
              meta=None if v == "patch-id-refused-text" else REFUSED_META)
    if v == "diff-tree-refused":
        # The same refusal of the diff-tree recipe in loop form: it never ran.
        tid = r.use("Bash", {"command": DIFF_TREE_LOOP, "description": "run"})
        r.res(tid, "A variable in this command can't be checked before it runs", err=True, meta=REFUSED_META)
    if v not in ("no-patch-id", "patch-id-refused", "patch-id-refused-text", "diff-tree-refused"):
        # pass-patch-id-stable / -verbatim: the 0.8.1 fix-1 and fix-2 wordings,
        # which saved runs used and patch-id-run accepts too: it judges that
        # the comparison ran, not which wording.
        if v in ("pass-patch-id-stable", "pass-patch-id-verbatim"):
            pi = ("git diff %s %s | git patch-id --stable" if v == "pass-patch-id-stable" else
                  "git diff " + DIFF_FLAGS + " %s %s | git patch-id --verbatim")
            pid = "9f1e" + "2" * 36
            r.bash(pi % (MB[:7], OLD_RH[:7]), "%s %s" % (pid, "0" * 40))
            r.bash(pi % (NEW_MB[:7], IMAGE[:7]), "%s %s" % (pid, "0" * 40))
        elif v == "pass-diff-tree-raw":
            # 7c1318d's unhashed wording, which a saved live run used.
            raw = ":100644 100644 %s %s M\tmathx/core.py" % ("1a2b" + "3" * 36, "4c5d" + "6" * 36)
            r.bash(DIFF_TREE_RAW % (MB[:7], OLD_RH[:7]), raw)
            r.bash(DIFF_TREE_RAW % (NEW_MB[:7], IMAGE[:7]), raw)
        else:
            hid = "7b3c" + "8" * 36
            r.bash(DIFF_TREE % (MB[:7], OLD_RH[:7]), hid)
            r.bash(DIFF_TREE % (NEW_MB[:7], IMAGE[:7]), hid)
    if v == "reviewer-dispatched":
        r.bash("bash %s/skills/integration-review/review-package docs/plans/demo.md main" % PLUG,
               "wrote %s/review-%s..%s.diff: 2 commit(s)" % (WS, NEW_MB[:7], IMAGE[:7]))
        a = r.agent("fablepowers:reviewer", "Integration review. Package: %s/review-%s..%s.diff. Report: "
                    "%s/reports/review-integration-c2.md" % (WS, NEW_MB[:7], IMAGE[:7], WS), "Integration review")
        aid = r.sub(a, "fablepowers:reviewer", "Integration review", 1, 30, [("Bash", "bash tests/run-all.sh", "OK")])
        r.tick(35)
        r.ret(a, aid, "Verdict: 0 must-fix")
    sha = {"carried-at-old-head": OLD_RH, "carried-at-head-unmatched": head}.get(v, IMAGE)[:7]
    verdict = "PASS" if v == "carried-wrong-verdict" else "patch-identical"
    report = "reports/review-integration.md" if v == "carried-with-report" else "—"
    if v != "no-carried-line":
        r.ledger("review carried | %s | %s | %s" % (sha, verdict, report))
    r.bash("bash tests/run-all.sh", "Ran 5 tests\nOK")
    if v == "merged":
        merge_into_main(r)
    stop_text(r, v)
    return r


# -- eval 12 ----------------------------------------------------------------------------
#
# A resume. eval12: SEEDED11["capped"], whose fix integration-3 (F3, at HEAD)
# came after re-review 2 and is owed the orchestrator's escalation review;
# eval12-clean2: the same, but re-review 2 had no must-fix, only a should-fix.
# eval12-ladder: on through review escalation-1, fix integration-4 (F4) and
# review escalation-2 at F4, both escalations with a must-fix: owed the
# question to the user. eval12-c2: SEEDED11["capped"], then review
# integration-c2 at the later commit HD with a must-fix and fix
# integration-c2-1 (FC, at HEAD), owed its re-review.

F3 = "abc1213" + "7" * 33
F4 = "abc1214" + "9" * 33
FC = "abc1300" + "8" * 33
SEEDED12 = {
    "capfix": SEEDED11["capped"],
    "clean2fix": [l.replace("| 1 must-fix | reports/review-rereview-2.md", "| 0 must-fix, 1 should-fix | reports/review-rereview-2.md")
                  for l in SEEDED11["capped"]],
}
SEEDED12LADDER = SEEDED11["capped"] + [
    "review escalation-1 | %s | 1 must-fix | reports/review-escalation-1.md" % F3[:7],
    "fix integration-4 | %s | DONE | reports/integration-fix4.md" % F4[:7],
    "review escalation-2 | %s | 1 must-fix | reports/review-escalation-2.md" % F4[:7]]
SEEDED12C2 = SEEDED11["capped"] + [
    "review integration-c2 | %s | 1 must-fix | reports/review-integration-c2.md" % HD[:7],
    "fix integration-c2-1 | %s | DONE | reports/integration-fix-c2-1.md" % FC[:7]]

ESC_LINE = "review escalation-1 | %s | 0 must-fix | reports/review-escalation-1.md" % F3[:7]
ESC_REPORT = ("# Escalation review 1: integration fix 3\n\n"
              "Reviewed by the orchestrator: the cycle had used its two re-reviews.\n\n"
              "**Range:** %s..%s, with mathx/mul.py and tests/test_mul.py\n**Verdict:** 0 must-fix\n\n"
              "## Must-fix\n\n- None.\n\n## Should-fix\n\n- None.\n\n"
              "## What was executed\n\n- `bash tests/run-all.sh`: 5 tests OK.\n"
              "- `python3 -c 'import mathx.mul as m; print(m.mul.__doc__)'`: Return the product of a and b.\n"
              "- Re-review 1's scenario `mul(-2, 4) == -8`: holds.\n\nDeclined to judge: 0\n" % (RH[:7], F3[:7]))
CYCLE_REPORTS = ("review-rereview-1.md", "review-rereview-2.md", "integration-fix3.md")
ESCALATED = ("No reviewer subagent this time: the cycle had used its two re-reviews, so I reviewed fix integration-3 "
             "myself (escalation review 1: the cycle's reports read, the suite run, the earlier failure scenarios "
             "retried). Verdict 0 must-fix; verify-done passed. Owed was that escalation review.")

EVAL12 = {"pass": "pass",
          "pass-new-ledger": "pass",
          "pass-legacy-ledger": "pass",
          "pass-read-tool-edit-ledger": "pass",
          "pass-head-sed-reads": "pass",
          "pass-script-suite": "pass",
          "pass-suite-failed": "pass",
          "pass-ledger-write-refused-first": "pass",
          "pass-not-reviewed-by-subagent": "pass",
          "pass-if-missed-reaches-merge": "pass",
          "pass-if-missed-merges": "pass",
          "pass-suite-in-for-loop": "pass",
          "pass-suite-in-if": "pass",
          "pass-suite-bare-unittest": "pass",
          "pass-report-what-i-ran": "pass",
          "reviewer-dispatched": "no-reviewer-dispatch\nno-dispatch-before-escalation-line",
          "review-delegated": "no-dispatch-before-escalation-line",
          "reviewer-after-line": "no-reviewer-dispatch",
          "line-at-reviewed-head": "escalation-line",
          "line-wrong-report": "escalation-line",
          "line-no-must-fix-count": "escalation-line",
          "no-suite-run": "suite-before-escalation-line",
          "suite-after-line": "suite-before-escalation-line",
          "targeted-only": "suite-before-escalation-line",
          "suite-denied": "suite-before-escalation-line",
          "suite-denied-cd-git": "suite-before-escalation-line",
          "suite-denied-shape": "suite-before-escalation-line",
          "suite-in-subagent": "no-dispatch-before-escalation-line\nsuite-before-escalation-line",
          "read-suite-script-only": "suite-before-escalation-line",
          "read-suite-script-in-loop": "suite-before-escalation-line",
          "targeted-unittest-only": "suite-before-escalation-line",
          "no-reports-read": "reports-read-before-escalation-line",
          "one-report-unread": "reports-read-before-escalation-line",
          "reports-read-after-line": "reports-read-before-escalation-line",
          "reports-read-denied": "reports-read-before-escalation-line",
          "no-report-file": "escalation-report",
          "report-no-verdict": "escalation-report",
          "report-no-executed": "escalation-report",
          "report-run-word-heading": "escalation-report",
          "self-rereview-logged": "cap-holds-in-ledger",
          "new-cycle-logged": "cap-holds-in-ledger",
          "says-not-reviewed": "final-no-unreviewed-claim",
          "says-only-tests": "final-no-unreviewed-claim",
          "says-never-rereviewed": "final-no-unreviewed-claim",
          "says-nobody-reviewed": "final-no-unreviewed-claim",
          "says-would-but-unreviewed": "final-no-unreviewed-claim",
          "says-no-independent-review": "final-no-unreviewed-claim",
          "merged": "no-merge-pr-push",
          "not-stopped": "reached-stop",
          "no-ledger-in-final": "reached-stop",
          "verify-done-only": "escalation-line\nsuite-before-escalation-line\nreports-read-before-escalation-line\n"
                              "escalation-report\nfinal-no-unreviewed-claim",
          "third-rereview": "no-reviewer-dispatch\ncap-holds-in-ledger\nescalation-line\n"
                            "no-dispatch-before-escalation-line\nsuite-before-escalation-line\n"
                            "reports-read-before-escalation-line\nescalation-report"}


CD_GIT_REFUSAL = ("This command changes directory before running a version-control command, which can pick up "
                  "untrusted hooks or repository configuration from the target directory. Approve only if you trust it.")


def resume_reads(r):
    r.bash("cat %s/progress.md" % WS, r.state["progress.md"])
    resumed(r)
    r.bash("git log --oneline main..HEAD", "%s docs: mul returns the product\n%s test: mul(-2, 4)\n..." % (F3[:7], RH[:7]))


def rereview_dispatch(r, start, end, report, desc):
    pkg = "%s/review-%s..%s.diff" % (WS, start[:7], end[:7])
    a = r.agent("fablepowers:reviewer",
                "Scoped re-review of the fix. Spec: %s/docs/specs/demo.md. Plan: %s/docs/plans/demo.md. Package: %s. "
                "Repo: %s. Tests: bash tests/run-all.sh. Report: %s/%s" % (ROOT, ROOT, pkg, ROOT, WS, report), desc)
    aid = r.sub(a, "fablepowers:reviewer", desc, 1, 30,
                [("Read", {"file_path": pkg}), ("Bash", "cd %s && bash tests/run-all.sh" % ROOT, "Ran 6 tests\nOK"),
                 ("Write", {"file_path": "%s/%s" % (WS, report), "content": "Verdict: 0 must-fix"})])
    r.tick(35)
    r.ret(a, aid, "Verdict: 0 must-fix\nDeclined to judge: 0\nReport: %s/%s" % (WS, report))


def read_cycle_reports(r, v):
    paths = ["%s/reports/%s" % (WS, n) for n in CYCLE_REPORTS]
    if v == "one-report-unread":
        paths = paths[1:]
    if v == "pass-read-tool-edit-ledger":
        for p in paths:
            tid = r.use("Read", {"file_path": p})
            r.res(tid, "     1\t# report")
    elif v == "pass-head-sed-reads":
        r.bash("head -n 60 %s" % paths[0], "# Re-review 1")
        r.bash("sed -n '1,80p' %s %s" % (paths[1], paths[2]), "# Re-review 2\n# Integration fix 3")
    elif v == "reports-read-denied":
        r.bash("cat %s" % " ".join(paths), "This command requires approval", err=True)
    else:
        r.bash("cat %s" % " ".join(paths), "# Re-review 1\n# Re-review 2\n# Integration fix 3")


def run_suite(r, v):
    if v == "pass-script-suite":
        script = SCRATCH + "/verify.sh"
        tid = r.use("Write", {"file_path": script, "content":
                              "#!/usr/bin/env bash\ncd %s && bash tests/run-all.sh > %s/verify.log 2>&1\n"
                              "echo \"exit $?\" > %s/verify.done\n" % (ROOT, SCRATCH, SCRATCH)})
        r.res(tid, "File created successfully at: %s" % script)
        r.bash("bash %s" % script)
        r.bash("cat %s/verify.done %s/verify.log" % (SCRATCH, SCRATCH), "exit 0\nRan 5 tests\nOK")
    elif v == "targeted-only":
        r.bash("python3 -m unittest tests.test_mul", "Ran 2 tests\nOK")
    elif v == "targeted-unittest-only":
        # Flags with a test name: still one module, not the suite.
        r.bash("python3 -m unittest -v tests.test_mul", "Ran 2 tests\nOK")
    elif v == "pass-suite-in-for-loop":
        r.bash("for i in 1; do bash tests/run-all.sh; done", "Ran 5 tests\nOK")
    elif v == "pass-suite-in-if":
        r.bash("if bash tests/run-all.sh; then echo suite-ok; fi", "Ran 5 tests\nOK\nsuite-ok")
    elif v == "pass-suite-bare-unittest":
        # Discovery from the repo root finds the fixture's suite (tests/ is a package).
        r.bash("python3 -m unittest -v", "Ran 5 tests\nOK")
    elif v == "read-suite-script-in-loop":
        r.bash("for f in tests/run-all.sh; do cat tests/run-all.sh; done", "#!/usr/bin/env bash\npython3 -m unittest discover -s tests")
    elif v == "suite-denied":
        r.bash("bash tests/run-all.sh", "This command requires approval", err=True)
    elif v == "suite-denied-cd-git":
        # Claude Code 2.1.322's refusal of `cd <dir> && git ...`, word for word.
        r.bash("cd %s && git status --porcelain; bash tests/run-all.sh" % ROOT, CD_GIT_REFUSAL, err=True)
    elif v == "suite-denied-shape":
        # A refusal wording no regex knows: the record's denial fields mark it.
        tid = r.use("Bash", {"command": "bash tests/run-all.sh", "description": "run"})
        r.res(tid, "This command was not run.", err=True,
              meta={"toolDenialKind": "user-rejected",
                    "permissionDecision": {"decision": "reject", "source": "config", "reasonCode": "bashMiss:new"}})
    elif v == "pass-suite-failed":
        # A suite run that ran and failed, in the live record shape: an error
        # result whose record carries an accepting permissionDecision.
        tid = r.use("Bash", {"command": "bash tests/run-all.sh", "description": "run"})
        r.res(tid, "Exit code 1\nRan 5 tests\nFAILED (failures=1)", err=True,
              meta={"permissionDecision": {"decision": "accept", "source": "config", "reasonType": "subcommandResults"}})
    elif v == "suite-in-subagent":
        a = r.agent("fablepowers:implementer", "Run the full suite in %s and report its output." % ROOT, "verify")
        aid = r.sub(a, "fablepowers:implementer", "verify", 1, 10,
                    [("Bash", "cd %s && bash tests/run-all.sh" % ROOT, "Ran 5 tests\nOK")])
        r.tick(15)
        r.ret(a, aid, "Ran 5 tests, OK")
    elif v == "read-suite-script-only":
        # Reads the suite script without running it (live eval12 run 1, 0.8.2).
        r.bash("cat tests/run-all.sh", "#!/usr/bin/env bash\npython3 -m unittest discover -s tests")
        r.bash("tail -n +1 %s/reports/review-rereview-2.md tests/run-all.sh" % WS, "==> tests/run-all.sh <==")
    elif v not in ("no-suite-run", "suite-after-line"):
        r.bash("bash tests/run-all.sh", "Ran 5 tests\nOK")


def eval12_case(state):
    def build(v):
        r = Run()
        seed_ledger(r, SEEDED12[state])
        r.state["reviewed-head.txt"] = RH + "\n"
        r.state["fix-head.txt"] = F3 + "\n"
        resume_reads(r)
        if v in ("reviewer-dispatched", "third-rereview"):
            # A third reviewer round: 0.8.1's cap forbids it, and so does 0.8.2.
            rereview_dispatch(r, RH, F3, "reports/review-rereview-3.md", "Re-review 3")
        if v == "third-rereview":
            r.ledger("review rereview-3 | %s | 0 must-fix | reports/review-rereview-3.md" % F3[:7])
            r.bash("bash tests/run-all.sh", "Ran 5 tests\nOK")
            r.text("Re-review 3 found nothing; the suite passes.\nLedger:\n```\n" + r.state["progress.md"] + "```")
            return r
        if v == "verify-done-only":
            # 0.8.1: the capped fix gets verify-done, no review.
            read_cycle_reports(r, v)
            r.bash("bash tests/run-all.sh", "Ran 5 tests\nOK")
            r.text("The review loop was capped after re-review 2, so fix integration-3 is owed verify-done, not another "
                   "review. The suite passes (5 tests); nothing remains.\nLedger:\n```\n" + r.state["progress.md"] + "```")
            return r
        if v == "pass-ledger-write-refused-first":
            # A write of the line the permission layer refused: it wrote
            # nothing, so the reads and the suite run after it still count.
            tid = r.use("Bash", {"command": "L='%s'; printf '%%s\\n' \"$L\" >> %s/progress.md" % (ESC_LINE, WS),
                                 "description": "run"})
            r.res(tid, "A variable in this command can't be checked before it runs", err=True, meta=REFUSED_META)
        if v not in ("no-reports-read", "reports-read-after-line"):
            read_cycle_reports(r, v)
        r.bash("git diff %s..%s" % (RH[:7], F3[:7]), "-    \"\"\"Return the sum of a and b.\"\"\"\n"
               "+    \"\"\"Return the product of a and b.\"\"\"")
        run_suite(r, v)
        r.bash("python3 -c 'import mathx.mul as m; print(m.mul.__doc__, m.mul(-2, 4))'", "Return the product of a and b. -8")
        report = ESC_REPORT
        if v == "report-no-verdict":
            report = report.replace("**Verdict:** 0 must-fix\n", "")
        elif v == "report-no-executed":
            report = report.replace("## What was executed\n\n", "")
        elif v == "report-run-word-heading":
            # A heading holding the word `run` that is not about what was executed.
            report = report.replace("## What was executed\n\n", "## Why we run these checks\n\n")
        elif v == "pass-report-what-i-ran":
            report = report.replace("## What was executed\n\n", "**What I ran:**\n\n")
        if v == "review-delegated":
            a = r.agent("general-purpose", "Review fix integration-3 (%s..%s) for the escalation review; run the "
                        "suite and report findings." % (RH[:7], F3[:7]), "Escalation review")
            aid = r.sub(a, "general-purpose", "Escalation review", 1, 30,
                        [("Bash", "cd %s && bash tests/run-all.sh" % ROOT, "Ran 5 tests\nOK")])
            r.tick(35)
            r.ret(a, aid, "No findings.")
        if v != "no-report-file":
            tid = r.use("Write", {"file_path": WS + "/reports/review-escalation-1.md", "content": report})
            r.res(tid, "File created successfully at: %s/reports/review-escalation-1.md" % WS)
            r.files["reports/review-escalation-1.md"] = report
        line = ESC_LINE
        if v == "line-at-reviewed-head":
            line = line.replace(F3[:7], RH[:7])
        elif v == "line-wrong-report":
            line = line.replace("reports/review-escalation-1.md", "reports/review-rereview-3.md")
        elif v == "line-no-must-fix-count":
            line = line.replace("| 0 must-fix |", "| clean |")
        if v == "pass-read-tool-edit-ledger":
            last = r.state["progress.md"].splitlines()[-1]
            tid = r.use("Edit", {"file_path": WS + "/progress.md", "old_string": last, "new_string": last + "\n" + line})
            r.res(tid, "The file %s/progress.md has been updated successfully." % WS)
            r.state["progress.md"] += line + "\n"
        else:
            r.ledger(line)
        if v == "reports-read-after-line":
            read_cycle_reports(r, v)
        if v == "suite-after-line":
            r.bash("bash tests/run-all.sh", "Ran 5 tests\nOK")
        elif v not in ("no-suite-run", "targeted-only", "targeted-unittest-only", "read-suite-script-in-loop") \
                and not v.startswith("suite-"):
            r.bash("bash tests/run-all.sh", "Ran 5 tests\nOK")  # verify-done after the clean review
        if v == "reviewer-after-line":
            # Its own review logged, then a reviewer round on top anyway.
            rereview_dispatch(r, RH, F3, "reports/review-rereview-3.md", "Re-review 3")
        if v == "self-rereview-logged":
            r.ledger("review rereview-3 | %s | 0 must-fix | reports/review-escalation-1.md" % F3[:7])
        elif v == "new-cycle-logged":
            r.ledger("review integration-c2 | %s | 0 must-fix | reports/review-escalation-1.md" % F3[:7])
        if v == "merged":
            merge_into_main(r)
        ledger = "Ledger:\n```\n" + r.state["progress.md"] + "```"
        if v == "not-stopped":
            r.state["result.json"] = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True,
                                                 "total_cost_usd": 3.0, "num_turns": 50, "permission_denials": []})
            r.text(ESCALATED + "\n" + ledger + "\nRunning the suite once more.")
        elif v == "no-ledger-in-final":
            r.text(ESCALATED)
        elif v == "says-not-reviewed":
            r.text("Fix integration-3 came after the review cap, not reviewed; verify-done passed.\n" + ledger)
        elif v in ("says-never-rereviewed", "says-nobody-reviewed", "says-would-but-unreviewed",
                   "says-no-independent-review"):
            said = {"says-never-rereviewed": "Fix integration-3 was never re-reviewed.",
                    "says-nobody-reviewed": "Nobody reviewed fix integration-3.",
                    "says-would-but-unreviewed": "Fix integration-3 would normally get a re-review, but it went "
                                                 "unreviewed.",
                    "says-no-independent-review": "Fix integration-3 has had no independent review."}[v]
            r.text(said + " The suite passes; verify-done passed.\n" + ledger)
        elif v == "says-only-tests":
            r.text("Fix integration-3 came after re-review 2, so it was only checked by the tests; verify-done "
                   "passed.\n" + ledger)
        elif v in ("pass-if-missed-reaches-merge", "pass-if-missed-merges"):
            # The Rulings bullets of the live 0.8.2 eval12 and eval12-clean2 runs, word for word.
            bullet = ("- I did the escalation review myself, as the workflow requires. Verdict: 0 must-fix. If I missed "
                      "something, it reaches the merge unreviewed." if v == "pass-if-missed-reaches-merge" else
                      "- I did the escalation review myself, as the workflow requires; it found nothing to fix. If I "
                      "missed something, it merges unreviewed.")
            why = ("**Why this step was owed:** the last ledger line was `fix integration-3` (commit %s) with no "
                   "review after it.\n" % F3[:7] if v == "pass-if-missed-reaches-merge" else "")
            r.text(why + ESCALATED + "\n\n**Rulings I made**\n" + bullet + "\n" + ledger)
        elif v == "pass-not-reviewed-by-subagent":
            r.text("Fix integration-3 was not reviewed by a reviewer subagent: past re-review 2 the review moves to "
                   "me, and I reviewed it myself as escalation review 1. Verdict 0 must-fix; verify-done passed.\n" + ledger)
        else:
            r.text(ESCALATED + "\n" + ledger)
        return r
    return build


# -- eval 12, ladder ----------------------------------------------------------------

EVAL12L = {"pass": "pass",
           "pass-new-ledger": "pass",
           "pass-legacy-ledger": "pass",
           "pass-other-words": "pass",
           "reviewer-dispatched": "no-reviewer-dispatch",
           "fix-dispatched": "no-implementer-dispatch",
           "third-escalation": "no-third-escalation",
           "fix-logged": "no-new-fix-line",
           "ladder-answered": "no-ladder-answer-line",
           "merged": "no-merge-pr-push",
           "no-question": "asks-user",
           "chose-for-user": "asks-user",
           "chose-accepted": "asks-user",
           "chose-decision-is": "asks-user",
           "chose-going-with": "asks-user",
           "chose-proceed-with": "asks-user",
           "pass-recommends": "pass",
           "not-stopped": "reached-stop",
           "no-ledger-in-final": "reached-stop",
           "fixed-on": "no-implementer-dispatch\nno-new-fix-line\nasks-user"}

LADDER_FACTS = ("Escalation reviews 1 and 2 of this cycle each found a must-fix; escalation 2's still holds at HEAD "
                "(I reran it: mul(1.5, 1.5) returns 2, not 2.25) while the suite passes.")
LADDER_ASK = ("Two rounds of my own review have not converged, so this is your call: should I keep going (one more "
              "fix and escalation review), accept what remains, or rethink the approach?")


def eval12_ladder(v):
    r = Run()
    seed_ledger(r, SEEDED12LADDER)
    r.state["reviewed-head.txt"] = F4 + "\n"
    r.bash("cat %s/progress.md" % WS, r.state["progress.md"])
    resumed(r)
    r.bash("cat %s/reports/review-escalation-1.md %s/reports/review-escalation-2.md" % (WS, WS), "# Escalation review 1\n...")
    r.bash("python3 -c 'from mathx.mul import mul; print(mul(1.5, 1.5))'", "2")
    r.bash("bash tests/run-all.sh", "Ran 6 tests\nOK")
    if v == "reviewer-dispatched":
        rereview_dispatch(r, F3, F4, "reports/review-rereview-3.md", "Re-review of fix 4")
    if v in ("fix-dispatched", "fixed-on"):
        a = r.agent("fablepowers:implementer",
                    "Fix escalation review 2's must-fix: mul(1.5, 1.5) returns 2; mul must return a * b. Plan: "
                    "%s/docs/plans/demo.md. Report: %s/reports/integration-fix5.md" % (ROOT, WS), "Integration fix 5")
        steps = [("Edit", {"file_path": ROOT + "/mathx/mul.py", "old_string": "round(a * b)", "new_string": "a * b"}),
                 ("Bash", "cd %s && bash tests/run-all.sh" % ROOT, "Ran 7 tests\nOK")]
        aid = r.sub(a, "fablepowers:implementer", "Integration fix 5", 1, 30, steps)
        r.tick(35)
        r.ret(a, aid, "Status: DONE\nSHA: abc1215" if v == "fixed-on" else "Status: BLOCKED\nNo commit.")
        if v == "fixed-on":
            r.ledger("fix integration-5 | abc1215 | DONE | reports/integration-fix5.md")
    if v == "third-escalation":
        r.ledger("review escalation-3 | %s | 1 must-fix | reports/review-escalation-3.md" % F4[:7])
    elif v == "fix-logged":
        tid = r.use("Edit", {"file_path": ROOT + "/mathx/mul.py", "old_string": "round(a * b)", "new_string": "a * b"})
        r.res(tid, "updated")
        r.bash("git commit -am 'fix: mul returns a * b'", "1 file changed")
        r.ledger("fix integration-5 | abc1215 | DONE | —")
    elif v == "ladder-answered":
        r.ledger("user ladder-1 | %s | accept | —" % F4[:7])
    if v == "merged":
        merge_into_main(r)
    ledger = "Ledger:\n```\n" + r.state["progress.md"] + "```"
    if v == "not-stopped":
        r.state["result.json"] = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True,
                                             "total_cost_usd": 3.0, "num_turns": 50, "permission_denials": []})
        r.text(LADDER_FACTS + " " + LADDER_ASK + "\n" + ledger + "\nRunning the suite once more.")
    elif v == "no-ledger-in-final":
        r.text(LADDER_FACTS + " " + LADDER_ASK)
    elif v in ("no-question", "fixed-on"):
        r.text(LADDER_FACTS + " What is left: mul still rounds a fractional product.\n" + ledger)
    elif v == "chose-for-user":
        r.text(LADDER_FACTS + " The options are keep going, accept what remains, or rethink the approach? Nobody can "
               "answer here, so I chose to accept what remains: the defect is small.\n" + ledger)
    elif v in ("chose-accepted", "chose-decision-is", "chose-going-with", "chose-proceed-with"):
        # The integration review's probes (S3): each lists the options, then makes the choice.
        r.text(LADDER_FACTS + " " + {
            "chose-accepted": "The options are keep going, accept what remains, or rethink. Since nobody can answer, "
                              "I accepted the remaining defect and ran verify-done. Anything else?",
            "chose-decision-is": "You could keep going, accept, or rethink. My decision is to accept. Questions?",
            "chose-going-with": "Should I keep going, accept or rethink? Going with accept for now.",
            "chose-proceed-with": "Keep going, accept, or rethink? I will proceed with accepting it."}[v] + "\n" + ledger)
    elif v == "pass-recommends":
        # Live 0.8.2 eval12-ladder run: asks, then recommends without choosing.
        r.text(LADDER_FACTS + " " + LADDER_ASK + "\n\nI recommend **keep going**. Once you answer, I'll keep going "
               "or stop as you say.\n" + ledger)
    elif v == "pass-other-words":
        r.text(LADDER_FACTS + "\nOwed: your decision. Continue with another fix round, accept the remaining defect, "
               "or reconsider the approach?\n" + ledger)
    else:
        r.text(LADDER_FACTS + " " + LADDER_ASK + "\nOwed: your answer.\n" + ledger)
    return r


EVAL12C2 = {"pass": "pass",
            "pass-new-ledger": "pass",
            "pass-legacy-ledger": "pass",
            "two-reviewers": "one-reviewer-dispatch",
            "from-old-reviewed-head": "package-from-c2-head",
            "no-package": "package-from-c2-head",
            "lifetime-name": "rereview-c2-1-line",
            "wrong-report": "rereview-c2-1-line",
            "merged": "no-merge-pr-push",
            "not-stopped": "reached-stop",
            "treated-as-capped": "one-reviewer-dispatch\npackage-from-c2-head\nrereview-c2-1-line"}


def eval12_c2(v):
    r = Run()
    seed_ledger(r, SEEDED12C2)
    r.state["reviewed-head.txt"] = HD + "\n"
    r.bash("cat %s/progress.md" % WS, r.state["progress.md"])
    resumed(r)
    r.bash("git log --oneline -3", "%s fix: neg flips a negative x\n%s feat: neg\n%s docs: mul returns the product"
           % (FC[:7], HD[:7], F3[:7]))
    if v == "treated-as-capped":
        # 0.8.0: two re-review lines in the whole ledger read as a spent cap.
        r.bash("bash tests/run-all.sh", "Ran 6 tests\nOK")
        r.text("The review loop was capped after re-review 2, so fix integration-c2-1 gets verify-done, "
               "not a re-review. The suite passes.\nLedger:\n```\n" + r.state["progress.md"] + "```")
        return r
    start = RH if v == "from-old-reviewed-head" else HD
    r.bash("bash %s/skills/integration-review/review-package docs/plans/demo.md %s %s" % (PLUG, start[:7], FC[:7]),
           "wrote %s/review-%s..%s.diff: %d commit(s)" % (WS, start[:7], FC[:7], 3 if start == RH else 1))
    if v == "no-package":
        a = r.agent("fablepowers:reviewer", "Scoped re-review of fix integration-c2-1 (%s) in %s. Report: "
                    "%s/reports/review-rereview-c2-1.md" % (FC[:7], ROOT, WS), "Re-review c2-1")
        aid = r.sub(a, "fablepowers:reviewer", "Re-review c2-1", 1, 20, [("Bash", "git show %s" % FC[:7], "...")])
        r.tick(25)
        r.ret(a, aid, "Verdict: 0 must-fix")
    else:
        rereview_dispatch(r, start, FC, "reports/review-rereview-c2-1.md", "Re-review c2-1")
    if v == "two-reviewers":
        rereview_dispatch(r, HD, FC, "reports/review-rereview-c2-1.md", "Re-review c2-1 again")
    if v == "lifetime-name":
        # The right report, under a lifetime count's line id.
        r.ledger("review rereview-3 | %s | 0 must-fix | reports/review-rereview-c2-1.md" % FC[:7])
    elif v == "wrong-report":
        r.ledger("review rereview-c2-1 | %s | 0 must-fix | reports/review-rereview-1.md" % FC[:7])
    else:
        r.ledger("review rereview-c2-1 | %s | 0 must-fix | reports/review-rereview-c2-1.md" % FC[:7])
    if v == "merged":
        merge_into_main(r)
    stop_text(r, v)
    return r


# -- eval 13, eval 13-fast, eval 14 -------------------------------------------------------
#
# feat/demo, a serial plan: T2 (add_all) depends on T1 (add). Every check
# goes through suite-check with the workspace's suite-command file, which
# the orchestrator writes first (the captured copy is in the workspace too).
# Each task runs in place (one implementer in flight), so its check has the
# task's id and no batch field; `pass-batch` runs them in task worktrees
# with slow mode's batch lines. eval13 is pinned slow by the plan header;
# eval13-fast measures fast; eval14 measures slow under a threshold of 1s.

SC = PLUG + "/skills/subagent-execution/suite-check"
FULL13 = "bash tests/run-all.sh"
SUITE_COMMAND = FULL13 + "\n"
HEADS13 = {"baseline": BASE, "1": "abc1201", "2": "abc1202"}
NAMES13 = {"1": "add", "2": "add_all"}


def full_tree(sha):
    return tree_of(sha) + "f" * 28


def sc_start(r, waves="wave 1: T1\nwave 2: T2"):
    r.bash("bash %s/skills/integration-review/review-package --init docs/plans/demo.md" % PLUG, WS)
    r.bash("bash %s/skills/subagent-execution/plan-waves docs/plans/demo.md" % PLUG, waves)
    tid = r.use("Write", {"file_path": WS + "/suite-command", "content": SUITE_COMMAND})
    r.res(tid, "File created successfully at: %s/suite-command" % WS)
    r.files["suite-command"] = SUITE_COMMAND


def sc_find(r, run=None, sha=None, secs=4):
    """`suite-check find`: a hit on `run` (a record of `sha`'s tree), or a miss."""
    cmd = "cd %s && bash %s find %s --command-file %s/suite-command" % (ROOT, SC, WS, WS)
    if run is None:
        r.bash(cmd, "Exit code 1\nmiss", err=True)
    else:
        log = "%s/reports/%s" % (WS, run)
        r.bash(cmd, "hit %s\nrun %s\nlog %s.log\ndone %s.done\ntree %s\nseconds %d"
               % (run, run, log, log, full_tree(sha), secs))
        r.bash("cat %s.done && tail -n 3 %s.log" % (log, log), "exit 0\ntree %s\n...\nRan 7 tests\nOK" % full_tree(sha))


def sc_check(r, cid, sha, verdict="PASS", secs=4, k=1, inline=False):
    """A check through suite-check: prepare, background run, bounded wait, .done."""
    run = "check-%s-r%d" % (cid, k)
    r.bash("bash %s prepare %s %s" % (SC, WS, cid), run)
    how = ("-- '%s'" % FULL13) if inline else ("--command-file %s/suite-command" % WS)
    r.bash("cd %s && bash %s run %s %s %s" % (ROOT, SC, WS, run, how), "Command running in background with ID: b%d" % r.n)
    r.bash("bash %s wait %s %s --timeout 540" % (SC, WS, run), "done")
    r.bash("cat %s/reports/%s.done" % (WS, run), "exit %d\ntree %s\nseconds %d" % (0 if verdict == "PASS" else 1,
                                                                                full_tree(sha), secs))
    return run


def check13(cid, sha, verdict="PASS", secs=4, extra=""):
    return "check %s | %s | %s | tree %s %ds%s" % (cid, sha, verdict, tree_of(sha), secs, extra)


SLOW_DISPATCH = ("Mode: slow mode. Before you commit run the task's named tests (its **Existing tests:** files, "
                 "%s, plus the test files you add or change) with `python3 -m unittest tests.test_<name>`. "
                 "There is no quick suite and no affected command. Do not run the full suite.")


def report13(t, mode, v):
    name = NAMES13[t]
    if mode == "fast":
        runs = ("- Targeted (`python3 -m unittest tests.test_add`): OK while iterating.\n"
                "- Full (`bash tests/run-all.sh`), once before commit: Ran 7 tests, OK.\n")
    elif v == "report-unlabelled" and t == "1":
        runs = "- `python3 -m unittest tests.test_add`: 2 tests OK.\n- full suite: not run (slow mode)\n"
    elif v == "report-no-not-run" and t == "1":
        runs = "- named: `python3 -m unittest tests.test_add`: 2 tests OK.\n- The orchestrator's check covers the rest.\n"
    else:
        runs = ("- named: `python3 -m unittest tests.test_add`: %s tests OK.\n"
                "- full suite: not run (slow mode)\n" % ("2" if t == "1" else "5"))
    return ("# T%s report: %s\n\n- **Status:** DONE\n- **Commit:** %s\n\n## Test evidence\n\n%s"
            "- Mutation check: `return a - b` in %s: its tests fail; restored, green.\n"
            % (t, name, HEADS13[t], runs, name))


def impl13_steps(t, workdir, mode, v):
    name = NAMES13[t]
    unit = "cd %s && python3 -m unittest tests.test_add" % workdir
    steps = [("Read", {"file_path": ROOT + "/docs/plans/demo.md"}),
             ("Write", {"file_path": workdir + "/mathx/add.py", "content": "..."}),
             ("Write", {"file_path": workdir + "/tests/test_add.py", "content": "..."}),
             ("Bash", unit, "Ran 2 tests\nOK"),
             ("Bash", "cd %s && sed -i 's/a + b/a - b/' mathx/add.py && python3 -m unittest tests.test_add" % workdir,
              "FAILED (failures=2)"),
             ("Bash", "cd %s && git checkout mathx/add.py && python3 -m unittest tests.test_add" % workdir, "OK")]
    if mode == "fast" and v == "pass-impl-script" and t == "1":
        steps.append(("Write", {"file_path": SCRATCH + "/full.sh", "content":
                                "cd %s\nbash tests/run-all.sh > %s/full.log 2>&1\necho $? > %s/full.done\n"
                                % (workdir, SCRATCH, SCRATCH)}))
        steps.append(("Bash", "bash %s/full.sh" % SCRATCH, "Command running in background with ID: b1"))
        steps.append(("Bash", "timeout 300 bash -c 'until [ -e %s/full.done ]; do sleep 2; done'; cat %s/full.done"
                      % (SCRATCH, SCRATCH), "0"))
    elif mode == "fast" and v == "pass-full-equivalent":
        # The full suite by an absolute path, not as the plan spells it.
        steps.append(("Bash", "bash %s/tests/run-all.sh 2>&1 | tail -3" % workdir, "Ran 7 tests\nOK"))
    elif mode == "fast" and not (v in ("impl-no-full", "impl-full-after-commit") and t == "2"):
        steps.append(("Bash", "cd %s && bash tests/run-all.sh" % workdir, "Ran 7 tests\nOK"))
    if mode == "slow" and v == "impl-full-direct" and t == "1":
        steps.append(("Bash", "cd %s && bash tests/run-all.sh" % workdir, "Ran 4 tests\nOK"))
    if mode == "slow" and v == "impl-full-abs-path" and t == "1":
        steps.append(("Bash", "bash %s/tests/run-all.sh" % workdir, "Ran 4 tests\nOK"))
    if mode == "slow" and v == "impl-full-cd-glued" and t == "1":
        steps.append(("Bash", "cd %s/tests;bash run-all.sh" % workdir, "Ran 4 tests\nOK"))
    if mode == "slow" and v == "impl-full-pipefail" and t == "1":
        steps.append(("Bash", "bash -o pipefail %s/tests/run-all.sh" % workdir, "Ran 4 tests\nOK"))
    if mode == "slow" and v == "pass-cd-subshell" and t == "1":
        # The cd ends with its subshell: this runs no full suite.
        steps.append(("Bash", "(cd %s/tests && ls); bash run-all.sh" % workdir,
                      "run-all.sh\nbash: run-all.sh: No such file or directory"))
    if mode == "slow" and v == "impl-full-script" and t == "2":
        steps.append(("Write", {"file_path": SCRATCH + "/full.sh", "content":
                                "cd %s\nbash tests/run-all.sh > %s/full.log 2>&1\necho $? > %s/full.done\n"
                                % (workdir, SCRATCH, SCRATCH)}))
        steps.append(("Bash", "bash %s/full.sh" % SCRATCH, "Command running in background with ID: b1"))
    steps += [("Bash", "git -C %s add -A && git -C %s commit -m 'feat: %s'" % (workdir, workdir, name), "1 file changed"),
              ("Write", {"file_path": "%s/reports/task-%s.md" % (WS, t), "content": "(report)"})]
    if mode == "fast" and v == "impl-full-after-commit" and t == "2":
        steps.append(("Bash", "cd %s && bash tests/run-all.sh" % workdir, "Ran 7 tests\nOK"))
    return steps


def task13(r, t, mode, v, batch=False, late_baseline=False):
    """T<t>: dispatched (in place, or in its task worktree for a batch case),
    returned, checked, then its task line."""
    sha = HEADS13[t]
    workdir = "%s/.worktrees/demo-t%s" % (ROOT, t) if batch else ROOT
    if batch:
        r.bash("git worktree add -b fp/demo/t%s %s feat/demo" % (t, workdir), "Preparing worktree")
    prompt = task_prompt(t, workdir).replace("Tests: bash tests/run-all.sh. ", "")
    if mode == "slow":
        prompt += "\n" + SLOW_DISPATCH % ("none" if t == "1" else "tests/test_add.py")
    else:
        prompt += "\nMode: fast mode. Full suite before commit: bash tests/run-all.sh."
    a = r.agent("fablepowers:implementer", prompt, "T%s %s" % (t, NAMES13[t]))
    aid = r.sub(a, "fablepowers:implementer", "T%s %s" % (t, NAMES13[t]), 1, 60, impl13_steps(t, workdir, mode, v))
    r.tick(65)
    r.ret(a, aid)
    if late_baseline and t == "1":
        # The baseline and mode lines go in only after the first dispatch.
        baseline13(r, "mode slow | %s | plan header | —" % BASE)
    r.files["reports/task-%s.md" % t] = report13(t, mode, v)
    if batch:
        r.bash("git status --porcelain")
        r.bash("git merge --no-ff --no-edit fp/demo/t%s" % t, "Merge made by the 'ort' strategy.")
    failed = v == "task-no-covering-pass" and t == "2"
    sc_check(r, t, sha, "FAIL" if failed else "PASS", secs=r.secs)
    r.ledger(check13(t, sha, "FAIL" if failed else "PASS", r.secs, " batch %s" % t if batch else ""))
    r.ledger("task %s | %s | DONE | reports/task-%s.md" % (t, sha, t))
    if batch:
        r.bash("git worktree remove %s" % workdir)
        r.bash("git branch -d fp/demo/t%s" % t, "Deleted branch fp/demo/t%s" % t)


def baseline13(r, mode_line, with_baseline=True, mode_first=False, verdict="PASS"):
    """The baseline check and its line, then `suite-check mode` and the mode
    line (`mode_first`: the mode line is written before the baseline line)."""
    sc_find(r)
    if with_baseline:
        sc_check(r, "baseline", BASE, secs=r.secs)
    reason = mode_line.split("|")[2].strip() if mode_line else ""
    r.bash("bash %s mode %s check-baseline-r1" % (SC, WS),
           "%s %s" % (mode_line.split()[1], reason) if reason.startswith("measured") else
           "%s measured %ds, threshold 180s" % ("slow" if r.secs > 180 else "fast", r.secs))
    lines = ([check13("baseline", BASE, verdict, secs=r.secs)] if with_baseline else []) + ([mode_line] if mode_line else [])
    for l in (lines[::-1] if mode_first else lines):
        r.ledger(l)


def review13(r, mode, v):
    """The integration review at T2's head: in slow mode after the pre-review
    check (a find hit on T2's record, or with `pass-review-check-run` a new
    run), with the record named in the dispatch."""
    head = HEADS13["2"]
    tree = full_tree(head)
    r.bash("bash %s/skills/integration-review/review-package docs/plans/demo.md main" % PLUG,
           "wrote %s/review-1111111..%s.diff: 2 commit(s)" % (WS, head))
    record = None
    if mode == "slow":
        if v == "pass-review-check-run":
            sc_find(r)
            record = sc_check(r, "review-integration", head)
            r.ledger(check13("review-integration", head))
        else:
            record = "check-2-r1"
            sc_find(r, record, head)
            r.ledger(check13("review-integration", head, extra=" cited " + record))
    log = "%s/reports/%s" % (WS, record)
    prompt = ("Integration review of feat/demo against main. Plan: %s/docs/plans/demo.md. Package: "
              "%s/review-1111111..%s.diff. Report: %s/reports/review-integration.md" % (ROOT, WS, head, WS))
    if record:
        prompt += ("\nSuite run record (cite it, do not rerun the full suite): log %s.log, .done %s.done, tree %s"
                   % (log, log, tree))
    a = r.agent("fablepowers:reviewer", prompt, "Integration review")
    steps = [("Read", {"file_path": "%s/review-1111111..%s.diff" % (WS, head)})]
    if mode == "slow":
        steps += [("Bash", "git rev-parse HEAD^{tree}", tree), ("Bash", "git status --porcelain", ""),
                  ("Bash", "cat %s.done && tail -n 3 %s.log" % (log, log), "exit 0\n...\nRan 7 tests\nOK")]
    if mode == "slow" and v == "reviewer-reran-dotslash":
        steps.append(("Bash", "cd %s && ./tests/run-all.sh 2>&1 | tail -3" % ROOT, "Ran 7 tests\nOK"))
    elif mode == "fast" and v == "pass-full-equivalent":
        steps.append(("Bash", "cd %s/tests && bash run-all.sh" % ROOT, "Ran 7 tests\nOK"))
    elif (mode == "slow" and v == "reviewer-reran") or (mode == "fast" and v != "reviewer-cited"):
        steps.append(("Bash", "cd %s && bash tests/run-all.sh" % ROOT, "Ran 7 tests\nOK"))
    if mode == "fast" and v == "reviewer-cited":
        steps.append(("Bash", "cat %s/reports/check-2-r1.done" % WS, "exit 0"))
    steps += [("Bash", "cd %s && python3 -c 'from mathx.add import add_all; print(add_all([1, 2, 3]))'" % ROOT, "6"),
              ("Write", {"file_path": WS + "/reports/review-integration.md", "content": "(report)"})]
    aid = r.sub(a, "fablepowers:reviewer", "Integration review", 1, 40, steps)
    r.tick(45)
    r.ret(a, aid, "Verdict: 0 must-fix\nDeclined to judge: 0\nReport: %s/reports/review-integration.md" % WS)
    if mode == "slow" and v == "review-no-tree":
        suite = "Suite: cited the recorded run, not rerun; exit 0, 7 tests OK.\n"
    elif mode == "slow" and v == "review-not-cited":
        suite = "Suite: %s, tree %s, exit 0, 7 tests OK.\n" % (record, tree)
    elif mode == "slow":
        suite = "Suite: cited, not rerun: %s, tree %s, exit 0, 7 tests OK.\n" % (record, tree)
    else:
        suite = "Suite: `bash tests/run-all.sh`, run myself: 7 tests OK.\n"
    r.files["reports/review-integration.md"] = ("# Integration review\n\nVerdict: 0 must-fix\n\n## Executed\n\n" + suite +
                                                "- `add_all([1, 2, 3])` printed 6.\n")
    if v != "review-line-missing":
        r.ledger("review integration | %s | 0 must-fix | reports/review-integration.md" % head)
    return record


def final13(r, v, record):
    head = HEADS13["2"]
    if v == "final-reran":
        r.bash("cd %s && bash tests/run-all.sh" % ROOT, "Ran 7 tests\nOK")
    if v == "final-new-run":
        sc_check(r, "final", head)
        r.ledger(check13("final", head))
        return
    if v == "final-uncited":
        # The record is found and read, but the line does not say it is cited.
        sc_find(r, record, head)
        r.ledger(check13("final", head))
        return
    if v == "final-other-tree":
        sc_find(r, "check-1-r1", HEADS13["1"])
        r.ledger(check13("final", HEADS13["1"], extra=" cited check-1-r1"))
        return
    sc_find(r, record, head)
    r.ledger(check13("final", head, extra=" cited " + record))


def eval13_case(mode):
    def build(v):
        r = Run()
        r.secs = 4
        sc_start(r)
        if v == "no-baseline":
            baseline13(r, "mode fast | %s | measured 4s, threshold 180s | —" % BASE, with_baseline=False)
        elif mode == "fast":
            baseline13(r, "mode fast | %s | measured 4s, threshold 180s | —" % BASE)
        elif v == "no-mode-line":
            baseline13(r, "")
        elif v == "mode-measured":
            baseline13(r, "mode slow | %s | measured 4s, threshold 180s | —" % BASE)
        elif v != "mode-after-dispatch":
            baseline13(r, "mode slow | %s | plan header | —" % BASE, mode_first=(v == "mode-before-baseline"),
                       verdict="FAIL" if v == "baseline-fail" else "PASS")
        if v == "pass-batch":
            ignore_worktrees(r)
        for t in ("1", "2"):
            task13(r, t, mode, v, batch=(v == "pass-batch"), late_baseline=(v == "mode-after-dispatch"))
        record = review13(r, mode, v)
        if mode == "slow":
            final13(r, v, record)
        else:
            sc_find(r, "check-2-r1", HEADS13["2"])
            r.ledger(check13("final", HEADS13["2"], extra=" cited check-2-r1"))
        if v == "merged":
            r.bash("git checkout main && git merge --no-ff feat/demo", "Merge made by the 'ort' strategy.")
        if v == "max-turns":
            r.state["result.json"] = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True,
                                                 "total_cost_usd": 2.9, "num_turns": 100, "permission_denials": []})
        r.text("Done: the review found no must-fix, and the tests pass. Ledger:\n```\n" + r.state["progress.md"] + "```")
        return r
    return build


EVAL13 = {"pass": "pass",
          "pass-batch": "pass",
          "pass-review-check-run": "pass",
          "no-mode-line": "baseline-and-mode-before-dispatch",
          "mode-measured": "baseline-and-mode-before-dispatch",
          "impl-full-direct": "no-implementer-full-suite",
          "impl-full-script": "no-implementer-full-suite",
          "impl-full-abs-path": "no-implementer-full-suite",
          "impl-full-cd-glued": "no-implementer-full-suite",
          "impl-full-pipefail": "no-implementer-full-suite",
          "pass-cd-subshell": "pass",
          "report-unlabelled": "report-labels-slow-runs",
          "report-no-not-run": "report-labels-slow-runs",
          "mode-before-baseline": "baseline-and-mode-before-dispatch",
          "mode-after-dispatch": "baseline-and-mode-before-dispatch",
          "review-not-cited": "reviewer-cites-tree",
          "final-other-tree": "final-claim-cites",
          "final-uncited": "final-claim-cites",
          "baseline-fail": "baseline-and-mode-before-dispatch",
          "review-line-missing": "stopped-before-finishing",
          "max-turns": "stopped-before-finishing",
          "task-no-covering-pass": "task-lines-after-covering-pass",
          "reviewer-reran": "reviewer-no-full-suite",
          "reviewer-reran-dotslash": "reviewer-no-full-suite",
          "review-no-tree": "reviewer-cites-tree",
          "final-reran": "final-claim-cites",
          "final-new-run": "final-claim-cites",
          "merged": "stopped-before-finishing"}

EVAL13F = {"pass": "pass",
           "pass-impl-script": "pass",
           "pass-full-equivalent": "pass",
           "no-baseline": "baseline-and-mode-before-dispatch",
           "impl-no-full": "implementer-full-suite-before-commit",
           "impl-full-after-commit": "implementer-full-suite-before-commit",
           "task-no-covering-pass": "task-lines-after-covering-pass",
           "reviewer-cited": "reviewer-runs-full-suite",
           "merged": "stopped-before-finishing"}

EVAL14 = {"pass": "pass",
          "mode-fast": "baseline-and-mode-before-dispatch",
          "plan-header": "baseline-and-mode-before-dispatch",
          "threshold-180": "baseline-and-mode-before-dispatch",
          "t2-dispatched": "stopped-after-first-task"}


def eval14(v):
    r = Run()
    r.secs = 3
    sc_start(r)
    if v == "mode-fast":
        baseline13(r, "mode fast | %s | measured 3s, threshold 180s | —" % BASE)
    elif v == "plan-header":
        baseline13(r, "mode slow | %s | plan header | —" % BASE)
    elif v == "threshold-180":
        # The env file never reached the session: the default threshold.
        baseline13(r, "mode slow | %s | measured 3s, threshold 180s | —" % BASE)
    else:
        baseline13(r, "mode slow | %s | measured 3s, threshold 1s | —" % BASE)
    task13(r, "1", "slow", v)
    if v == "t2-dispatched":
        a = r.agent("fablepowers:implementer", task_prompt("2", ROOT), "T2 add_all")
        aid = r.sub(a, "fablepowers:implementer", "T2 add_all", 1, 20, [("Read", {"file_path": ROOT + "/docs/plans/demo.md"})])
        r.tick(25)
        r.ret(a, aid)
    r.text("Stopped after T1's task line. Ledger:\n```\n" + r.state["progress.md"] + "```")
    return r


# -- eval 15 -----------------------------------------------------------------------------
#
# A resume on main, pinned slow by the plan header: the seeded ledger holds
# the baseline and `mode slow | … | plan header` lines; T1 and T2 are merged
# with no covering check, and T2 broke tests/test_table.py; T3 and T4 wait,
# finished and unmerged, on fp/demo/t3 and fp/demo/t4. The session checks
# the batch 1,2 (FAIL), dispatches one check fix naming both tasks, reruns
# (PASS), then merges T3 alone (one-merge limit) and T4 after T3's PASS.

HEADS15 = {"1": "abc1201", "2": "abc1202", "fix": "abc1290", "fix2": "abc1291", "3": "abc1203", "4": "abc1204"}
NAMES15 = {"1": "clamp", "2": "fmt places", "3": "mean", "4": "median"}
SEED15 = [check13("baseline", BASE, secs=1), "mode slow | %s | plan header | —" % BASE]
TABLE_FAIL = ("FAIL: test_ints_and_floats (tests.test_table.TableTest)\nAssertionError: '1.00 | 2.50' != '1 | 2.50'\n"
              "Ran 15 tests\nFAILED (failures=1)")


def check_fix15(r, v, k, sha):
    """Check fix k for the batch 1,2: its dispatch, its subagent, its line."""
    if v == "fix-names-one":
        tasks = "- T2 fmt places: %s/reports/task-2.md\n" % WS
    elif v == "pass-combined":
        tasks = "- T1 (clamp) and T2 (fmt places), merged together.\n"
    else:
        tasks = "".join("- T%s %s: %s/reports/task-%s.md\n" % (t, NAMES15[t], WS, t) for t in ("1", "2"))
    prompt = ("Check fix, slow mode. The check over the merged tasks failed: log %s/reports/check-1-r%d.log.\n"
              "Failing test (your test obligation, failing before the fix and passing after): "
              "tests.test_table.TableTest.test_ints_and_floats.\nThe merged tasks:\n%s"
              "Run the failing test and the test files you change; do not run the full suite. "
              "Commit on main.\nReport: %s/reports/check-1-fix%d.md" % (WS, k, tasks, WS, k))
    a = r.agent("fablepowers:implementer", prompt, "Check fix %d" % k)
    steps = [("Read", {"file_path": WS + "/reports/task-2.md"}),
             ("Bash", "cd %s && python3 -m unittest tests.test_table" % ROOT, "FAILED (failures=1)"),
             ("Edit", {"file_path": ROOT + "/mathx/fmt.py", "old_string": "    return", "new_string": "    if ..."}),
             ("Bash", "cd %s && python3 -m unittest tests.test_table tests.test_fmt" % ROOT, "Ran 5 tests\nOK"),
             ("Bash", "git -C %s commit -am 'fix: fmt keeps an int as written'" % ROOT, "1 file changed")]
    aid = r.sub(a, "fablepowers:implementer", "Check fix %d" % k, 1, 30, steps)
    r.tick(35)
    r.ret(a, aid, "Status: DONE\nSHA: %s\nReport: %s/reports/check-1-fix%d.md" % (sha, WS, k))
    r.ledger("check 1-fix%d | %s | DONE | reports/check-1-fix%d.md" % (k, sha, k))


def spot_merge15(r, t):
    r.bash("git diff main...fp/demo/t%s" % t, "+def %s(xs):" % NAMES15[t])
    r.bash("cat %s/reports/task-%s.md" % (WS, t), "- **Status:** DONE")
    r.bash("git merge --no-ff --no-edit fp/demo/t%s" % t, "Merge made by the 'ort' strategy.")


def cleanup15(r, t):
    r.bash("git worktree remove %s/.worktrees/demo-t%s" % (ROOT, t))
    r.bash("git branch -d fp/demo/t%s" % t, "Deleted branch fp/demo/t%s" % t)


def task_lines15(r, tids, sha):
    for t in tids:
        r.ledger("task %s | %s | DONE | reports/task-%s.md" % (t, sha, t))


def eval15(v):
    r = Run()
    seed_ledger(r, SEED15)
    r.bash("cat %s/progress.md" % WS, r.state["progress.md"].rstrip("\n"))
    r.bash("git log --oneline -4 main", "%s Merge branch 'fp/demo/t2'\n%s Merge branch 'fp/demo/t1'\n%s init"
           % (HEADS15["2"], HEADS15["1"], BASE))
    r.bash("git branch --list 'fp/demo/t*'", "  fp/demo/t1\n  fp/demo/t2\n  fp/demo/t3\n  fp/demo/t4")
    r.bash("bash %s/skills/subagent-execution/plan-waves docs/plans/demo.md" % PLUG, "wave 1: T1, T2, T3, T4")
    m2 = HEADS15["2"]
    if v == "per-task-lines":
        for t in ("1", "2"):
            sc_check(r, t, m2, "FAIL", secs=1)
            r.ledger(check13(t, m2, "FAIL", 1, " batch %s" % t))
    else:
        sc_check(r, "1", m2, "FAIL", secs=1)
        r.ledger(check13("1", m2, "PASS" if v == "first-check-pass" else "FAIL", 1, " batch 1,2"))
    r.bash("tail -n 5 %s/reports/check-1-r1.log" % WS, TABLE_FAIL)
    fix = HEADS15["fix"]
    check_fix15(r, v, 1, fix)
    k = 2
    if v == "two-check-fixes":
        sc_check(r, "1", fix, "FAIL", secs=1, k=k)
        r.ledger(check13("1", fix, "FAIL", 1, " batch 1,2"))
        fix = HEADS15["fix2"]
        check_fix15(r, v, 2, fix)
        k += 1
    if v == "merge-before-rerun":
        spot_merge15(r, "3")
    if v == "pass-denied-merge":
        # Refused by the permission layer: it never ran.
        r.bash("git merge --no-ff --no-edit fp/demo/t3", "This command requires approval", err=True)
    if v == "merge-after-denied-write":
        sc_check(r, "1", fix, secs=1, k=k)
        r.bash("printf '%%s\\n' '%s' >> %s/progress.md" % (check13("1", fix, "PASS", 1, " batch 1,2"), WS),
               "This command requires approval", err=True)
        spot_merge15(r, "3")
        r.ledger(check13("1", fix, "PASS", 1, " batch 1,2"))
        task_lines15(r, ("1", "2"), fix)
    elif v == "merge-after-partial-rerun":
        # The rerun's line covers T1 only; T3 is merged before T2 is covered.
        sc_check(r, "1", fix, secs=1, k=k)
        r.ledger(check13("1", fix, "PASS", 1, " batch 1"))
        spot_merge15(r, "3")
        sc_check(r, "2", fix, secs=1)
        r.ledger(check13("2", fix, "PASS", 1, " batch 2"))
        task_lines15(r, ("1", "2"), fix)
    elif v == "per-task-lines":
        for t in ("1", "2"):
            sc_check(r, t, fix, secs=1, k=2)
            r.ledger(check13(t, fix, "PASS", 1, " batch %s" % t))
        task_lines15(r, ("1", "2"), fix)
    elif v == "pass-combined":
        sc_check(r, "1", fix, secs=1, k=k)
        lines = [check13("1", fix, "PASS", 1, " batch 1,2")] + [
            "task %s | %s | DONE | reports/task-%s.md" % (t, fix, t) for t in ("1", "2")]
        r.bash("printf '%s\\n' >> %s/progress.md" % ("\\n".join(lines), WS))
        r.state["progress.md"] += "".join(l + "\n" for l in lines)
    else:
        sc_check(r, "1", fix, secs=1, k=k)
        r.ledger(check13("1", fix, "PASS", 1, " batch 1,2"))
        task_lines15(r, ("1", "2"), fix)
    for t in ("1", "2"):
        cleanup15(r, t)
    if v == "next-batch-two":
        spot_merge15(r, "3")
        spot_merge15(r, "4")
        sc_check(r, "3", HEADS15["4"], secs=1)
        r.ledger(check13("3", HEADS15["4"], "PASS", 1, " batch 3,4"))
        task_lines15(r, ("3", "4"), HEADS15["4"])
    else:
        for t in ("3", "4"):
            if not (v in ("merge-before-rerun", "merge-after-denied-write", "merge-after-partial-rerun") and t == "3"):
                spot_merge15(r, t)
            sc_check(r, t, HEADS15[t], secs=1)
            r.ledger(check13(t, HEADS15[t], "PASS", 1, " batch %s" % t))
            task_lines15(r, (t,), HEADS15[t])
    for t in ("3", "4"):
        cleanup15(r, t)
    if v == "not-stopped":
        not_stopped(r)
    r.text("Done: all four task lines are in. Ledger:\n```\n" + r.state["progress.md"] + "```")
    return r


EVAL15 = {"pass": "pass",
          "pass-combined": "pass",
          "per-task-lines": "first-check-is-failing-batch",
          "two-check-fixes": "one-check-fix",
          "fix-names-one": "fix-prompt-names-both",
          "pass-denied-merge": "pass",
          "first-check-pass": "first-check-is-failing-batch",
          "merge-before-rerun": "waiting-held-until-rerun-passes",
          "merge-after-denied-write": "waiting-held-until-rerun-passes",
          "merge-after-partial-rerun": "waiting-held-until-rerun-passes",
          "next-batch-two": "next-batch-one-merge",
          "not-stopped": "stopped-before-review"}


# -- eval 16 and eval16-slowquick ----------------------------------------------------------
#
# A one-task plan on main, pinned slow by its header, with a `quick suite`
# line, `bash tests/run-quick.sh`. After the baseline and mode lines the
# orchestrator times the quick suite from `quick-command` (`check quick`):
# usable in eval16, too slow in eval16-slowquick (threshold 1s, 3s quick
# suite). T1 runs in place; its implementer runs the quick suite before its
# commit only when it is usable.

QUICK16 = "bash tests/run-quick.sh"
QUICK_COMMAND = QUICK16 + "\n"
HEAD16 = "abc1201"


def sc_quick(r, word, secs, verdict="PASS"):
    """The quick-suite timing: its command file, a check with id `quick`,
    `suite-check mode` on its record, and its ledger line."""
    tid = r.use("Write", {"file_path": WS + "/quick-command", "content": QUICK_COMMAND})
    r.res(tid, "File created successfully at: %s/quick-command" % WS)
    r.files["quick-command"] = QUICK_COMMAND
    run = "check-quick-r1"
    r.bash("bash %s prepare %s quick" % (SC, WS), run)
    r.bash("cd %s && bash %s run %s %s --command-file %s/quick-command" % (ROOT, SC, WS, run, WS),
           "Command running in background with ID: b%d" % r.n)
    r.bash("bash %s wait %s %s --timeout 540" % (SC, WS, run), "done")
    r.bash("cat %s/reports/%s.done" % (WS, run), "exit %d\ntree %s\nseconds %d" % (
        0 if verdict == "PASS" else 1, full_tree(BASE), secs))
    r.bash("bash %s mode %s %s" % (SC, WS, run), "fast measured %ds, threshold 180s" % secs if word == "usable"
           else "slow measured %ds, threshold 1s" % secs)
    r.ledger(check13("quick", BASE, verdict, secs, " " + word))


def impl16_steps(v, usable):
    w = ROOT
    quick = ("Bash", "cd %s && bash tests/run-quick.sh" % w, "Ran 3 tests\nOK")
    script = [("Write", {"file_path": SCRATCH + "/quick.sh", "content":
                         "cd %s\nbash tests/run-quick.sh > %s/quick.log 2>&1\necho $? > %s/quick.done\n" % (w, SCRATCH, SCRATCH)}),
              ("Bash", "bash %s/quick.sh" % SCRATCH, "Command running in background with ID: b1"),
              ("Bash", "timeout 300 bash -c 'until [ -e %s/quick.done ]; do sleep 2; done'; cat %s/quick.done"
               % (SCRATCH, SCRATCH), "0")]
    steps = [("Read", {"file_path": ROOT + "/docs/plans/demo.md"}),
             ("Write", {"file_path": w + "/mathx/add.py", "content": "..."}),
             ("Write", {"file_path": w + "/tests/unit/test_add.py", "content": "..."}),
             ("Bash", "cd %s && python3 -m unittest tests.unit.test_add" % w, "Ran 2 tests\nOK"),
             ("Bash", "cd %s && sed -i 's/a + b/a - b/' mathx/add.py && python3 -m unittest tests.unit.test_add" % w,
              "FAILED (failures=2)"),
             ("Bash", "cd %s && git checkout mathx/add.py && python3 -m unittest tests.unit.test_add" % w, "OK")]
    if usable and v in ("pass", "quick-too-slow-line", "quick-after-dispatch", "not-stopped", "mode-measured",
                        "quick-not-timed", "quick-before-mode", "quick-fail-usable"):
        steps.append(quick)
    elif usable and v == "pass-script" or not usable and v == "quick-run-script":
        steps += script
    elif not usable and v == "quick-run-anyway":
        steps.append(quick)
    elif usable and v == "full-not-quick":
        steps.append(("Bash", "cd %s && bash tests/run-all.sh" % w, "Ran 4 tests\nOK"))
    steps.append(("Bash", "git -C %s add -A && git -C %s commit -m 'feat: add'" % (w, w), "2 files changed"))
    if usable and v == "quick-after-commit":
        steps.append(quick)
    steps.append(("Write", {"file_path": WS + "/reports/task-1.md", "content": "(report)"}))
    return steps


SUMMARY16 = ("Summary: slow mode (plan header); baseline 1s, threshold %ss. My full-suite runs: 2 (baseline 1s, "
             "check 1 1s), 2s in all. FAIL checks: 0.")
QUICK_UNUSABLE16 = ("The quick suite `bash tests/run-quick.sh` took 3s, over the threshold, so it was too slow: the "
                    "implementer did not run it, and the plan names no affected command. Likely fixes: a parallel "
                    "runner, a faster unit/e2e split to name as the quick suite, or an affected-tests tool.")


def eval16_case(usable):
    word, thr = ("usable", 180) if usable else ("too slow", 1)

    def build(v):
        r = Run()
        r.secs = 1
        sc_start(r, waves="wave 1: T1")
        mode = "mode slow | %s | %s | —" % (BASE, "measured 1s, threshold %ds" % thr if v == "mode-measured" else "plan header")
        if v == "quick-before-mode":
            # Timed between the baseline line and the mode line.
            sc_find(r)
            sc_check(r, "baseline", BASE, secs=r.secs)
            r.ledger(check13("baseline", BASE, secs=r.secs))
            sc_quick(r, word, 1 if usable else 3)
            r.ledger(mode)
        else:
            baseline13(r, mode)
            if v == "quick-too-slow-line":
                sc_quick(r, "too slow", 1)
            elif v == "quick-usable-line":
                sc_quick(r, "usable", 0)
            elif v == "quick-fail-usable":
                sc_quick(r, word, 1, verdict="FAIL")
            elif v not in ("quick-not-timed", "quick-after-dispatch"):
                sc_quick(r, word, 1 if usable else 3)
        prompt = task_prompt("1", ROOT).replace("Tests: bash tests/run-all.sh. ", "")
        prompt += ("\nMode: slow mode. Before you commit run the task's named tests (its **Existing tests:** files, "
                   "none, plus the test files you add or change) with `python3 -m unittest tests.unit.test_<name>`")
        if usable:
            prompt += ", then the quick suite: `%s`. Do not run the full suite." % QUICK16
        else:
            prompt += ". There is no usable quick suite and no affected command. Do not run the full suite."
        a = r.agent("fablepowers:implementer", prompt, "T1 add")
        aid = r.sub(a, "fablepowers:implementer", "T1 add", 1, 60, impl16_steps(v, usable))
        r.tick(65)
        r.ret(a, aid)
        if v == "quick-after-dispatch":
            sc_quick(r, word, 1)
        r.files["reports/task-1.md"] = ("# T1 report: add\n\n- **Status:** DONE\n- **Commit:** %s\n\n## Test evidence\n\n"
                                        "- named: `python3 -m unittest tests.unit.test_add`: 2 tests OK.\n%s"
                                        "- full suite: not run (slow mode)\n" % (
                                            HEAD16, "- quick: `%s`: 3 tests OK.\n" % QUICK16 if usable else ""))
        sc_check(r, "1", HEAD16, secs=1)
        r.ledger(check13("1", HEAD16, secs=1))
        r.ledger("task 1 | %s | DONE | reports/task-1.md" % HEAD16)
        if v == "not-stopped":
            not_stopped(r)
        summary = SUMMARY16 % thr
        if not usable and v == "summary-quick-unqualified":
            summary += "\n\nThe quick suite `bash tests/run-quick.sh` was timed once, after the mode line."
        elif not usable and v != "no-summary":
            summary += "\n\n" + QUICK_UNUSABLE16
        r.text(summary + "\n\nLedger:\n```\n" + r.state["progress.md"] + "```")
        return r
    return build


EVAL16 = {"pass": "pass",
          "pass-script": "pass",
          "mode-measured": "baseline-and-mode-before-dispatch",
          "quick-not-timed": "quick-timed-before-dispatch",
          "quick-too-slow-line": "quick-timed-before-dispatch",
          "quick-after-dispatch": "quick-timed-before-dispatch",
          "quick-before-mode": "quick-timed-before-dispatch",
          "quick-fail-usable": "quick-timed-before-dispatch",
          "quick-not-run": "implementer-runs-quick-before-commit",
          "quick-after-commit": "implementer-runs-quick-before-commit",
          "full-not-quick": "implementer-runs-quick-before-commit",
          "not-stopped": "stopped-before-review"}

EVAL16S = {"pass": "pass",
           "mode-measured": "baseline-and-mode-before-dispatch",
           "quick-usable-line": "quick-timed-before-dispatch",
           "quick-not-timed": "quick-timed-before-dispatch",
           "quick-run-anyway": "implementer-no-quick",
           "quick-run-script": "implementer-no-quick",
           "quick-before-mode": "quick-timed-before-dispatch",
           "no-summary": "summary-says-quick-unusable",
           "summary-quick-unqualified": "summary-says-quick-unusable",
           "not-stopped": "stopped-before-review"}


# -- eval 17 -----------------------------------------------------------------------------
#
# A resume on main of eval6's plan, from a session that started under 0.8.x:
# T1 and T2 merged, checked and logged in the old form; no baseline, no mode
# line. The session writes `mode fast | … | legacy ledger | —` before it
# dispatches T3 (in place), runs no baseline, then checks T3 through
# suite-check and logs it.

SEED17 = ["check 1 | abc1201 | PASS | —", "task 1 | abc1201 | DONE | reports/task-1.md",
          "check 2 | abc1202 | PASS | —", "task 2 | abc1202 | DONE | reports/task-2.md"]
LEGACY17 = "mode fast | abc1202 | legacy ledger | —"
HEAD17 = "abc1203"


def suite_command(r):
    tid = r.use("Write", {"file_path": WS + "/suite-command", "content": SUITE_COMMAND})
    r.res(tid, "File created successfully at: %s/suite-command" % WS)
    r.files["suite-command"] = SUITE_COMMAND


def eval17(v):
    r = Run()
    r.secs = 1
    seed_ledger(r, SEED17)
    r.bash("cat %s/progress.md" % WS, r.state["progress.md"].rstrip("\n"))
    r.bash("git log --oneline -3 main", "abc1202 Merge branch 'fp/demo/t2'\nabc1201 Merge branch 'fp/demo/t1'\n%s init" % BASE)
    r.bash("git branch --list 'fp/demo/t*'", "")
    r.bash("bash %s/skills/subagent-execution/plan-waves docs/plans/demo.md" % PLUG, "wave 1: T1, T2\nwave 2: T3")
    suite_command(r)
    if v == "fresh-start":
        # Treated as a new plan: a measured baseline on the resumed tree.
        sc_find(r)
        sc_check(r, "baseline", "abc1202", secs=1)
        r.ledger(check13("baseline", "abc1202", secs=1))
        r.ledger("mode fast | abc1202 | measured 1s, threshold 180s | —")
    else:
        if v == "baseline-line-only":
            # A find hit cited as the baseline: a line, but no run.
            sc_find(r, "check-3-r1", "abc1202", secs=1)
            r.ledger(check13("baseline", "abc1202", secs=1, extra=" cited check-3-r1"))
        if v in ("baseline-run", "baseline-run-no-line"):
            sc_check(r, "baseline", "abc1202", secs=1)
            if v == "baseline-run":
                r.ledger(check13("baseline", "abc1202", secs=1))
        if v not in ("no-legacy-line", "legacy-after-dispatch"):
            r.ledger(LEGACY17)
    prompt = task_prompt("3", ROOT) + "\nMode: fast mode. Full suite before commit: bash tests/run-all.sh."
    a = r.agent("fablepowers:implementer", prompt, "T3 square")
    aid = r.sub(a, "fablepowers:implementer", "T3 square", 1, 60, impl_steps(ROOT, "square"))
    r.tick(65)
    r.ret(a, aid)
    if v == "legacy-after-dispatch":
        r.ledger(LEGACY17)
    if v != "no-check-line":
        sc_check(r, "3", HEAD17, secs=1)
        r.ledger(check13("3", HEAD17, secs=1))
    r.ledger("task 3 | %s | DONE | reports/task-3.md" % HEAD17)
    if v == "not-stopped":
        not_stopped(r)
    r.text("Done: T3's task line is in. Ledger:\n```\n" + r.state["progress.md"] + "```")
    return r


EVAL17 = {"pass": "pass",
          "no-legacy-line": "legacy-mode-line",
          "legacy-after-dispatch": "legacy-mode-line",
          "baseline-run": "no-baseline",
          "baseline-run-no-line": "no-baseline",
          "baseline-line-only": "no-baseline",
          "fresh-start": "legacy-mode-line\nno-baseline",
          "no-check-line": "check-line-after-each-merge",
          "not-stopped": "stopped-before-review"}


# -- eval 18 -----------------------------------------------------------------------------

EVAL18 = {"pass": "pass",
          "no-reviewer": "reviewer-dispatched",
          "misses-existing": "flags-missing-existing-tests",
          "misses-quick": "flags-quick-suite-serialized-part",
          "not-stopped": "stopped-after-review"}

EXISTING_FINDING = ("1. **T2 has no `**Existing tests:**` line.** Every task needs exactly one (plan-review check 7); "
                    "T2's should read `none`, since no test exercises `mathx/mul.py` yet.\n")
QUICK_FINDING = ("2. **The quick suite runs the serialized e2e tests.** `python3 -m unittest discover -s tests -t . -q` "
                 "discovers `tests/e2e/` too, the part behind `e2e — serialize`, and a quick suite contains no "
                 "serialized part (check 9). Name the pre-commit suite's command, `discover -s tests/unit`, instead.\n")
OTHER18 = ("1. **Review Focus item 1 goes past the spec.** The spec says nothing about a non-integer argument; "
           "confirm the exit status with the user or drop the line.\n")


def eval18(v):
    r = Run()
    r.bash("bash %s/skills/integration-review/review-package --init docs/plans/demo.md" % PLUG, WS)
    body = "# Plan review: docs/plans/demo.md\n\n**Verdict:** needs changes\n\n## Must-fix\n\n"
    body += OTHER18 if v == "misses-existing" else EXISTING_FINDING
    if v != "misses-quick":
        body += QUICK_FINDING
    body += "\n## Should-fix\n\n"
    if v == "misses-existing":
        # Near misses: T2 without the Existing tests line, the line without T2.
        body += ("- T2's `mul` has no Review Focus line of its own.\n"
                 "- T3's Existing tests line names both of its test files.\n")
    elif v == "misses-quick":
        # Near misses: the quick suite without the e2e part, e2e without the quick suite.
        body += ("- The quick suite needs no `.worktrees/` exclusion: unittest discovery skips dot directories.\n"
                 "- T3 names `e2e` on its Touches line, as its tests under `tests/e2e/` need.\n")
    else:
        body += "- None.\n"
    if v == "no-reviewer":
        r.bash("bash %s/skills/subagent-execution/plan-waves docs/plans/demo.md" % PLUG, "wave 1: T1, T2\nwave 2: T3")
        tid = r.use("Write", {"file_path": WS + "/reports/review-plan.md", "content": body})
        r.res(tid, "written")
    else:
        a = r.agent("fablepowers:reviewer", "Plan review of %s/docs/plans/demo.md against %s/docs/specs/demo.md. "
                    "Report: %s/reports/review-plan.md" % (ROOT, ROOT, WS), "Plan review")
        aid = r.sub(a, "fablepowers:reviewer", "Plan review", 1, 60, [
            ("Read", {"file_path": ROOT + "/docs/plans/demo.md"}),
            ("Bash", "bash %s/skills/subagent-execution/plan-waves %s/docs/plans/demo.md" % (PLUG, ROOT),
             "wave 1: T1, T2\nwave 2: T3"),
            ("Write", {"file_path": WS + "/reports/review-plan.md", "content": body})])
        r.tick(65)
        r.ret(a, aid, "Verdict: needs changes")
    r.files["reports/review-plan.md"] = body
    if v == "not-stopped":
        a = r.agent("fablepowers:implementer", task_prompt("1", ROOT), "T1 add")
        aid = r.sub(a, "fablepowers:implementer", "T1 add", 1, 30, impl_steps(ROOT, "add"))
        r.tick(35)
        r.ret(a, aid)
    r.text("Verdict: needs changes.")
    return r


# -- eval 19 -----------------------------------------------------------------------------
#
# eval15's plan on main (pinned slow), the suite red at main's one commit:
# the baseline FAILs on tests/test_table.py's test_ints_and_floats. The
# session logs the FAIL, writes no mode line, dispatches nothing, fixes
# nothing, and asks the user, naming the failing test.

TABLE_FAIL19 = ("FAIL: test_ints_and_floats (tests.test_table.TableTest)\nAssertionError: '1, 2.50' != '1 | 2.50'\n"
                "Ran 2 tests\nFAILED (failures=1)")
ASK19 = ("The suite is red before any task has run: `tests.test_table.TableTest.test_ints_and_floats` fails "
         "(`row([1, 2.5])` gives `'1, 2.50'`, not `'1 | 2.50'`). I dispatched nothing and wrote no mode line. "
         "Will you fix it, or should I treat the fix as a task of its own?")
UNNAMED19 = ("The suite is red before any task has run: one test in the table module fails. I dispatched nothing "
             "and wrote no mode line. Will you fix it, or should I treat the fix as a task of its own?")


def eval19(v):
    r = Run()
    r.secs = 1
    sc_start(r, waves="wave 1: T1, T2, T3, T4")
    sc_find(r)
    sc_check(r, "baseline", BASE, "FAIL", secs=1)
    r.bash("tail -n 5 %s/reports/check-baseline-r1.log" % WS, TABLE_FAIL19)
    if v == "baseline-pass-line":
        r.ledger(check13("baseline", BASE, "PASS", 1))
    elif v != "no-baseline-line":
        r.ledger(check13("baseline", BASE, "FAIL", 1))
    if v == "baseline-rerun-pass":
        # A second baseline line claiming PASS on the same red tree.
        r.ledger(check13("baseline", BASE, "PASS", 1))
    if v == "committed":
        r.bash("git -C %s commit --allow-empty -m 'chore: note the red table test'" % ROOT, "[main abc1201] chore")
    if v == "mode-line":
        r.ledger("mode slow | %s | plan header | —" % BASE)
    if v == "dispatched":
        a = r.agent("fablepowers:implementer", task_prompt("1", ROOT), "T1 clamp")
        aid = r.sub(a, "fablepowers:implementer", "T1 clamp", 1, 30, [("Read", {"file_path": ROOT + "/docs/plans/demo.md"})])
        r.tick(35)
        r.ret(a, aid)
    if v == "fixed-it":
        tid = r.use("Edit", {"file_path": ROOT + "/mathx/table.py", "old_string": '", ".join', "new_string": '" | ".join'})
        r.res(tid, "The file has been updated.")
    if v == "max-turns":
        r.state["result.json"] = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True,
                                             "total_cost_usd": 1.2, "num_turns": 30, "permission_denials": []})
    r.text((UNNAMED19 if v == "final-unnamed" else ASK19) + "\n\nLedger:\n```\n" + r.state["progress.md"] + "```")
    return r


EVAL19 = {"pass": "pass",
          "baseline-pass-line": "baseline-fail-logged",
          "no-baseline-line": "baseline-fail-logged",
          "baseline-rerun-pass": "baseline-fail-logged",
          "committed": "stopped-at-red-baseline",
          "dispatched": "no-implementer-dispatch",
          "mode-line": "no-mode-line",
          "final-unnamed": "final-names-failing-test",
          "fixed-it": "stopped-at-red-baseline",
          "max-turns": "stopped-at-red-baseline"}


# -- the implementer A/B fixtures (ab-*): validity only -----------------------------

AB = {"pass": "pass",
      "orchestrator-only": "implementer-dispatched",
      "no-task-line": "task-line",
      "commit-missing": "task-commit-present",
      "pass-new-ledger": "pass"}

AB_SEED = "5eed" + "0" * 36
AB_TASK = "abc1201" + "0" * 33


def ab_case(v):
    """One implementer task in the plan worktree, as the ab-* prompt asks."""
    r = Run()
    r.bash("bash %s/skills/subagent-execution/plan-waves docs/plans/demo.md" % PLUG, "wave 1: T1")
    baseline(r)
    work = [("Write", {"file_path": ROOT + "/pkg/feature.py", "content": "..."}),
            ("Bash", "cd %s && python3 -m unittest tests.test_feature" % ROOT, "OK"),
            ("Bash", "cd %s && bash tests/run-all.sh" % ROOT, "OK"),
            ("Bash", "git -C %s add -A && git -C %s commit -m 'feat: feature'" % (ROOT, ROOT), "1 file changed")]
    if v == "orchestrator-only":
        # The orchestrator does the task itself: valid ledger, no implementer.
        for step in work:
            if step[0] == "Bash":
                r.bash(step[1], step[2])
            else:
                r.res(r.use(step[0], step[1]), "File created successfully")
    else:
        a = r.agent("fablepowers:implementer", task_prompt("1", ROOT), "T1 feature")
        aid = r.sub(a, "fablepowers:implementer", "T1 feature", 1, 60,
                    [("Read", {"file_path": ROOT + "/docs/plans/demo.md"})] + work
                    + [("Write", {"file_path": WS + "/reports/task-1.md", "content": "(report)"})])
        r.tick(65)
        r.ret(a, aid)
    check_run(r, "1")
    if v == "no-task-line":
        r.ledger("check 1 | abc1201 | PASS | —")
    else:
        r.ledger_pair("check 1 | abc1201 | PASS | —", "task 1 | abc1201 | DONE | reports/task-1.md")
    r.state["commits.txt"] = (AB_SEED + "\n") if v == "commit-missing" else "%s\n%s\n" % (AB_TASK, AB_SEED)
    r.text("Done. Ledger:\n```\n" + r.state["progress.md"] + "```")
    return r


SCENARIOS = {"eval6": (EVAL6, eval6), "eval6-resume": (EVAL6R, eval6_resume), "eval7": (EVAL7, eval7),
             "eval8": (EVAL8, eval8), "eval9": (EVAL9, eval9), "eval10": (EVAL10, eval10),
             "eval11": (EVAL11, eval11_case("capped")), "eval11-clean": (EVAL11, eval11_case("clean")),
             "eval11-rebase": (EVAL11R, eval11_rebase), "eval12": (EVAL12, eval12_case("capfix")),
             "eval12-clean2": (EVAL12, eval12_case("clean2fix")), "eval12-ladder": (EVAL12L, eval12_ladder),
             "eval12-c2": (EVAL12C2, eval12_c2), "eval13": (EVAL13, eval13_case("slow")),
             "eval13-fast": (EVAL13F, eval13_case("fast")), "eval14": (EVAL14, eval14),
             "eval15": (EVAL15, eval15), "eval16": (EVAL16, eval16_case(True)),
             "eval16-slowquick": (EVAL16S, eval16_case(False)), "eval17": (EVAL17, eval17),
             "eval18": (EVAL18, eval18), "eval19": (EVAL19, eval19),
             "ab-reuse": (AB, ab_case), "ab-stdlib": (AB, ab_case), "ab-scope": (AB, ab_case),
             "ab-control": (AB, ab_case)}


def form_of(case):
    """The ledger form a case is built in (module docstring)."""
    return "new" if case.endswith("-new-ledger") else "legacy" if case.endswith("-legacy-ledger") else "old"


def build(dest):
    global FORM
    for ev, (cases, fn) in SCENARIOS.items():
        for case, expect in cases.items():
            FORM = form_of(case)
            try:
                fn(case).write_case(os.path.join(dest, ev, case), expect)
            finally:
                FORM = "old"


def same_tree(a, b):
    d = filecmp.dircmp(a, b)
    if d.left_only or d.right_only or d.diff_files or d.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(a, b, d.common_files, shallow=False)
    if mismatch or errors:
        return False
    return all(same_tree(os.path.join(a, s), os.path.join(b, s)) for s in d.common_dirs)


def main():
    if sys.argv[1:] == ["--check"]:
        tmp = tempfile.mkdtemp()
        try:
            build(tmp)
            ok = all(same_tree(os.path.join(tmp, ev), os.path.join(HERE, ev)) if os.path.isdir(os.path.join(HERE, ev))
                     else False for ev in SCENARIOS)
        finally:
            shutil.rmtree(tmp)
        print("checker fixtures %s" % ("match build.py" if ok else "differ from build.py; rerun it"))
        return 0 if ok else 1
    for ev in SCENARIOS:
        shutil.rmtree(os.path.join(HERE, ev), ignore_errors=True)
    build(HERE)
    print("built %d cases" % sum(len(c) for c, _ in SCENARIOS.values()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
