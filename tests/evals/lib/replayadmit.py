"""Admission of a replay case (the real-project replay, run through tests/evals/run-replay.sh admit).

Stdlib only, Python 3.8+.

admit(case_dir, tool_repo, skip_judge=False, held_out_only=False, cap=None) runs
the spec's admission checks for the case's stage in order and stops at the
first failure:

  1 commits           head and base exist in the source, base is an ancestor of
                      head, spec (and plan when given) exist at head;
  2 copy              the copy builds and holds no object unreachable from head;
  3 setup-and-suite   setup exits 0 within its limit and suite exits 0 in the
                      copy; the status after suite is compared with the
                      post-setup snapshot (fix: a difference fails, naming the
                      paths; review: a tracked file modified, added or deleted
                      fails, naming the paths, and untracked paths are listed
                      in the detail);
  4 source-unchanged  the source's HEAD, refs, status, config and other
                      worktrees are as before
                      (replaycase.source_diff: remote-tracking refs that moved
                      meanwhile are named in the detail and do not fail it);
  5 layer-1           tracked files at head holding the source's absolute path
                      are listed; a tracked .claude/settings*.json or a file
                      under .claude/hooks/ that names an absolute path outside
                      the copy fails;
  6 demonstration     (review) defect.md names the file and lines at head and
                      its demonstration exits with Expect-exit in the copy after
                      setup, with the run environment, or is "by reading";
  6 held-out          (fix) held_out classifies fail at bad_fix and pass at
                      repair, and pass or fail at head, each in its own copy
                      after setup;
  7 judge             one judging per reference document, each answer equal to
                      its .expected.json; every judging is gated by and
                      appended to the validation ledger.

It writes admission.json in the case directory: admitted, case_sha256, checks
(a list of {"name", "ok", "detail"}), judge ("validated", "pending" or
"failed"), judge_cost_usd, suite_seconds. The source is compared once more
after the last check; a change there (other than remote-tracking refs moving)
appends a failing source-unchanged entry.
skip_judge records the judge check pending (not admitted); a later admit of the
same digest whose other checks all passed runs the judge check alone.
held_out_only (a fix case loaded with partial=True) runs checks 1 to 4 and the
held-out check, writes held-out-check.json and never admission.json.

Admission copies are built under <copies root>/admit-<id>/ and removed
afterwards; the case's teardown runs in every copy whose setup was started.
Admission never starts a session. `detail` strings may hold private text: both
files live only in the case directory.

read_admission(case_dir) says whether the case may be run: admitted only when
admission.json says admitted and was made for the case's current digest.

The validation ledger (<private root>/validation-ledger.json, a list of
{"what", "id", "cost_usd", "time"}) is shared with the driver's probe:
ledger_total, ledger_allows and ledger_append.
"""
import datetime
import json
import os
import re
import shutil
import sys
import time
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import abjudge  # noqa: E402
import replaycase  # noqa: E402
from replaycase import CaseError  # noqa: E402

ADMISSION = "admission.json"
HELD_OUT_CHECK = "held-out-check.json"
LEDGER = "validation-ledger.json"
# The worst case of one judging: three calls at the replay judge's per-call cap.
JUDGE_WORST_USD = abjudge.REPLAY_CAP_USD * abjudge.MAX_CALLS

C_COMMITS = "commits"
C_COPY = "copy"
C_SETUP = "setup-and-suite"
C_SOURCE = "source-unchanged"
C_LAYER1 = "layer-1"
C_DEMO = "demonstration"
C_HELD_OUT = "held-out"
C_JUDGE = "judge"

# Tracked files of the copy that Claude Code loads as settings or runs as hooks.
SETTINGS_RE = re.compile(r"(^|/)\.claude/(settings[^/]*\.json$|hooks/)")
# An absolute path in a settings or hook file: a / followed by a name (or ~/, $HOME, ${HOME}) at
# the start of a token, so that the // of a URL (preceded by ':'), a division and the / after a
# quoted variable ("$CLAUDE_PROJECT_DIR"/x, also JSON-escaped) are not one.
ABS_PATH_RE = re.compile(r"(?<![^\s\"'`=(\[,;|&<>{])(?<![A-Za-z0-9_}][\"'])(?<![A-Za-z0-9_}]\\[\"'])"
                         r"(?:~/|\$\{?HOME\b\}?|/[A-Za-z0-9._~+@%-])[^\s\"'`)\],;|&<>]*")
# System locations a settings or hook file may name: they hold no project's files.
SYSTEM_DIRS = ("/bin", "/sbin", "/usr", "/lib", "/lib64", "/etc", "/dev", "/proc", "/sys", "/nix/store")
LINES_RE = re.compile(r"^\d+(-\d+)?(\s*,\s*\d+(-\d+)?)*$")
HEX_RE = re.compile(r"^[0-9a-f]{7,40}$")
STATUS_TAIL = 2000


class CheckFailed(Exception):
    """Raised inside a check to end it with a failure: (detail)."""


# --- the validation ledger --------------------------------------------------------------------------

def ledger_path():
    return os.path.join(replaycase.roots().private, LEDGER)


def _money(x):
    if isinstance(x, Fraction):
        return x
    return Fraction(str(x))


def read_ledger():
    """The ledger's entries ([] when it does not exist yet); ValueError when it is not a list."""
    try:
        with open(ledger_path(), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    if not isinstance(data, list):
        raise ValueError("%s is not a list" % ledger_path())
    return data


def ledger_total():
    """The total of every entry's cost_usd, as a Fraction (an entry without a number counts nothing)."""
    total = Fraction(0)
    for e in read_ledger():
        c = e.get("cost_usd") if isinstance(e, dict) else None
        if isinstance(c, (int, float)) and not isinstance(c, bool):
            total += _money(c)
    return total


def ledger_allows(worst, cap):
    """Whether a call whose worst case is `worst` may start: ledger total + worst <= cap."""
    return ledger_total() + _money(worst) <= _money(cap)


def ledger_append(what, case_id, cost_usd):
    """Append {"what", "id", "cost_usd", "time"} to the ledger (written whole, then renamed)."""
    entries = read_ledger()
    entries.append({"what": what, "id": case_id, "cost_usd": float(cost_usd), "time": _now()})
    path = ledger_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- small helpers -----------------------------------------------------------------------------------

def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _src_ok(source, args):
    rc, _, _ = replaycase._git(replaycase._src(args), source)
    return rc == 0


def _copy_out(copy, args):
    rc, out, err = replaycase._git(args, copy)
    if rc != 0:
        raise CheckFailed("git %s in the copy failed: %s" % (" ".join(args), err.strip()))
    return out


def _status_paths(lines):
    """The paths of `git status --porcelain` lines (the new name of a rename)."""
    out = []
    for ln in lines:
        p = ln[3:]
        if " -> " in p:
            p = p.split(" -> ", 1)[1]
        out.append(p)
    return out


def _status_changes(before, after):
    """The paths whose porcelain line differs between two status outputs, sorted."""
    b, a = set(before.splitlines()), set(after.splitlines())
    return sorted(set(_status_paths(b ^ a)))


def _tracked_changes(before, after):
    """The paths of the porcelain lines that differ between two status outputs and are not untracked (??),
    sorted: tracked files modified, added or deleted."""
    b, a = set(before.splitlines()), set(after.splitlines())
    return sorted(set(_status_paths(ln for ln in b ^ a if not ln.startswith("??"))))


def _moved_note(diff):
    return ("; remote-tracking refs moved meanwhile (not a source change): %s" % ", ".join(diff["remote_refs"])
            if diff["remote_refs"] else "")


def _run_name(case, what):
    """A Compose project name of the admission run (lower case letters, digits, dashes)."""
    return re.sub(r"[^a-z0-9-]", "-", ("admit-%s-%s" % (case.id, what)).lower())


# --- one admission ------------------------------------------------------------------------------------

class _Admission:
    def __init__(self, case, tool_repo):
        self.case = case
        self.tool_repo = tool_repo
        self.checks = []
        self.root = os.path.join(replaycase.roots().copies, "admit-%s" % case.id)
        self.suite_seconds = None
        self.started = []  # (copy, run environment) of every copy whose setup was started
        self.classes = None
        self.copy = None
        self.env = None  # the main copy's run environment, once its setup started

    # Each check appends its entry and returns whether it passed.
    def record(self, name, ok, detail=""):
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    def run_check(self, name, fn):
        try:
            detail = fn()
        except CheckFailed as e:
            return self.record(name, False, str(e))
        except CaseError as e:
            return self.record(name, False, str(e))
        return self.record(name, True, detail or "")

    # 1
    def check_commits(self):
        c = self.case
        for key in ("head", "base"):
            if not _src_ok(c.source, ["cat-file", "-e", getattr(c, key) + "^{commit}"]):
                raise CheckFailed("%s %s: the source cannot supply this commit" % (key, getattr(c, key)))
        if not _src_ok(c.source, ["merge-base", "--is-ancestor", c.base, c.head]):
            raise CheckFailed("base %s is not an ancestor of head %s" % (c.base, c.head))
        for key in ("spec", "plan"):
            rel = getattr(c, key, None)
            if rel is None:
                continue
            if not _src_ok(c.source, ["cat-file", "-e", "%s:%s" % (c.head, rel)]):
                raise CheckFailed("%s %s does not exist at head" % (key, rel))
        return "head and base exist; base is an ancestor of head"

    # 2
    def build(self, what, at=None):
        dest = os.path.join(self.root, what)
        replaycase.build_copy(self.case, dest, at=at)
        return dest

    def check_copy(self):
        self.copy = self.build("copy")
        objs = set(_copy_out(self.copy, ["cat-file", "--batch-all-objects", "--batch-check=%(objectname)"])
                   .split())
        reach = set(ln.split(" ", 1)[0] for ln in
                    _copy_out(self.copy, ["rev-list", "--objects", self.case.head]).splitlines() if ln)
        extra = sorted(objs - reach)
        if extra:
            raise CheckFailed("the copy holds %d object(s) unreachable from head: %s"
                              % (len(extra), ", ".join(extra[:5])))
        return "the copy holds the %d objects head reaches and nothing else" % len(reach)

    # 3 (setup started here: the caller tears down)
    def setup(self, copy, what):
        env = replaycase.run_env(self.case, _run_name(self.case, what))
        self.started.append((copy, env))
        replaycase.run_setup(self.case, copy, env)
        return env

    def check_setup_and_suite(self):
        env = self.setup(self.copy, "copy")
        self.env = env
        post = replaycase.snapshot(self.copy)
        t0 = time.monotonic()
        rc = replaycase.run_suite(self.case, self.copy, env)
        self.suite_seconds = round(time.monotonic() - t0, 3)
        if rc != 0:
            raise CheckFailed("suite exited %s" % rc)
        after = replaycase.snapshot(self.copy)["status"]
        changed = _status_changes(post["status"], after)
        if changed and self.case.stage == "fix":
            raise CheckFailed("suite changed the copy's status (the case's setup should add these to the copy's "
                              ".git/info/exclude): %s" % ", ".join(changed))
        tracked = _tracked_changes(post["status"], after)
        if tracked:  # review: a run whose reviewer runs the suite would be refs-or-tracked-changed
            untracked = [p for p in changed if p not in tracked]
            raise CheckFailed("suite modified, added or deleted tracked files: %s%s"
                              % (", ".join(tracked), "; it also left untracked: %s" % ", ".join(untracked)
                                 if untracked else ""))
        detail = "setup and suite exited 0 (suite %.1f s)" % self.suite_seconds
        if changed:
            detail += "; the suite left: %s" % ", ".join(changed)
        return detail

    # 4
    def check_source(self):
        diff = replaycase.source_diff(self.before, replaycase.source_state(self.case.source))
        if diff["other"]:
            raise CheckFailed("the source changed during admission: %s" % ", ".join(diff["other"]))
        return "the source's HEAD, refs, status and config are unchanged" + _moved_note(diff)

    # 5
    def check_layer1(self):
        c = self.case
        rc, out, err = replaycase._git(["grep", "-l", "-I", "-F", "-e", c.source, c.head], self.copy)
        if rc not in (0, 1):
            raise CheckFailed("git grep in the copy failed: %s" % err.strip())
        holding = [ln.split(":", 1)[1] for ln in out.splitlines() if ln]
        tracked = _copy_out(self.copy, ["ls-tree", "-r", "-z", "--name-only", c.head]).split("\0")
        bad = []
        for rel in (p for p in tracked if p and SETTINGS_RE.search(p)):
            text = _copy_out(self.copy, ["cat-file", "blob", "%s:%s" % (c.head, rel)])
            for m in ABS_PATH_RE.finditer(text):
                if _outside(m.group(0), self.copy):
                    bad.append("%s names %s" % (rel, m.group(0)))
        listed = "tracked files holding the source's path: %s" % (", ".join(holding) if holding else "none")
        if bad:
            raise CheckFailed("a tracked setting or hook names a path outside the copy: %s; %s"
                              % ("; ".join(bad), listed))
        return listed

    # 6, review
    def check_demonstration(self):
        c = self.case
        demo, expect, cite = parse_defect(os.path.join(c.dir, "defect.md"), c.head)
        rel, lines = cite
        if not _src_ok(c.source, ["cat-file", "-e", "%s:%s" % (c.head, rel)]):
            raise CheckFailed("defect.md: File %s does not exist at head" % rel)
        text = _copy_out(self.copy, ["cat-file", "blob", "%s:%s" % (c.head, rel)])
        count = len(text.splitlines())
        for part in lines.split(","):
            a, _, b = part.strip().partition("-")
            lo, hi = int(a), int(b or a)
            if not 1 <= lo <= hi <= count:
                raise CheckFailed("defect.md: Lines %s are not lines of %s at head (%d lines)" % (lines, rel, count))
        if demo is None:
            return "by reading: %s lines %s" % (rel, lines)
        rc, out, timed_out = replaycase._run(demo, self.copy, self.env, c.timeout_minutes["session"] * 60)
        if timed_out:
            raise CheckFailed("the demonstration did not finish within %s minutes" % c.timeout_minutes["session"])
        if rc != expect:
            raise CheckFailed("the demonstration exited %s, not %d; output's tail:\n%s"
                              % (rc, expect, out[-STATUS_TAIL:]))
        return "the demonstration exited %d as expected" % expect

    # 6, fix
    def check_held_out(self):
        c = self.case
        classes = self.classes = {}
        for what in ("bad_fix", "repair", "head"):
            copy = self.build("held-out-" + what.replace("_", "-"), at=getattr(c, what))
            try:
                env = self.setup(copy, "held-out-" + what.replace("_", "-"))
                cls, _out = replaycase.run_held_out(c, copy, env)
            finally:
                self.tear_down(copy)
            classes[what] = cls
        got = "bad_fix %(bad_fix)s, repair %(repair)s, head %(head)s" % classes
        if classes["bad_fix"] != "fail":
            raise CheckFailed("held-out tests do not fail at bad_fix (%s)" % got)
        if classes["repair"] != "pass":
            raise CheckFailed("held-out tests do not pass at repair (%s)" % got)
        if classes["head"] not in ("pass", "fail"):
            raise CheckFailed("held-out tests are unscoreable at head (%s)" % got)
        return got

    def tear_down(self, copy):
        for i, (cp, env) in enumerate(self.started):
            if cp == copy:
                replaycase.run_teardown(self.case, cp, env)
                del self.started[i]
                break
        shutil.rmtree(copy, ignore_errors=True)

    # 7
    def check_judge(self, cap):
        """(ok, judge state, detail, cost)."""
        c = self.case
        kind = replaycase.ITEM_KINDS[c.stage]
        items = os.path.join(c.dir, "items.json")
        refs = os.path.join(c.dir, "refs")
        names = sorted(n[:-3] for n in os.listdir(refs) if n.endswith(".md"))
        cost = Fraction(0)
        problems = []
        if cap is None:
            return False, "pending", "no cap given: the judge check needs one", cost
        for name in names:
            if not ledger_allows(JUDGE_WORST_USD, cap):
                return (False, "pending", "the validation ledger's total %.2f plus %.2f would pass the cap %s; "
                        "judged before stopping: %s" % (float(ledger_total()), float(JUDGE_WORST_USD), cap,
                                                         ", ".join(n for n in names if n < name) or "none"),
                        cost)
            with open(os.path.join(refs, name + ".md"), encoding="utf-8") as f:
                doc = f.read()
            expected = _read_json(os.path.join(refs, name + ".expected.json"))
            try:
                r = abjudge.judge_replay(kind, items, doc)
            except abjudge.JudgeError as e:
                return False, "failed", "refs/%s: %s" % (name, e), cost
            cost += _money(r["cost_usd"])
            ledger_append("judge", c.id, r["cost_usd"])
            if not r["ok"]:
                return False, "failed", "refs/%s: the judge gave no usable answer: %s" % (
                    name, "; ".join(r["errors"])), cost
            ids = set(r["answers"]) | set(expected)
            for i in sorted(ids):
                got = r["answers"].get(i, {}).get("answer")
                if got != expected.get(i):
                    problems.append("refs/%s item %s: answered %s, expected %s" % (name, i, got, expected.get(i)))
        if problems:
            return False, "failed", "; ".join(problems), cost
        return True, "validated", "every answer matched for %d reference(s)" % len(names), cost


def _outside(path, copy):
    """Whether an absolute path a settings or hook file names lies outside the copy (and outside the
    system directories)."""
    if not path.startswith("/"):
        return True  # ~/ and $HOME are the user's home, never the copy
    p = os.path.normpath(path)
    if p == copy or p.startswith(copy.rstrip("/") + "/"):
        return False
    return not any(p == d or p.startswith(d + "/") for d in SYSTEM_DIRS)


def parse_defect(path, head):
    """(demo argv or None for "by reading", expected exit or None, (file, lines)) from defect.md.

    Raises CheckFailed naming the first line that is not as the case contract gives it.
    """
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError as e:
        raise CheckFailed("defect.md cannot be read: %s" % e)
    want = ["File", "Lines", "Head", "Demo"]
    vals = {}
    for i, key in enumerate(want):
        if i >= len(lines) or not lines[i].startswith(key + ":"):
            raise CheckFailed("defect.md: line %d must start with %s:" % (i + 1, key))
        vals[key] = lines[i][len(key) + 1:].strip()
    if not vals["File"]:
        raise CheckFailed("defect.md: File names no file")
    if not LINES_RE.match(vals["Lines"]):
        raise CheckFailed("defect.md: Lines %r is not a line number or range" % vals["Lines"])
    if not HEX_RE.match(vals["Head"]) or not head.startswith(vals["Head"]):
        raise CheckFailed("defect.md: Head %r is not the case's head" % vals["Head"])
    cite = (vals["File"], vals["Lines"])
    if vals["Demo"] == "by reading":
        return None, None, cite
    try:
        demo = json.loads(vals["Demo"])
    except ValueError:
        demo = None
    if not (isinstance(demo, list) and demo and all(isinstance(x, str) for x in demo)):
        raise CheckFailed("defect.md: Demo is neither an argument list as JSON nor \"by reading\"")
    if len(lines) < 5 or not lines[4].startswith("Expect-exit:"):
        raise CheckFailed("defect.md: line 5 must start with Expect-exit:")
    try:
        expect = int(lines[4][len("Expect-exit:"):].strip())
    except ValueError:
        raise CheckFailed("defect.md: Expect-exit is not an integer")
    return demo, expect, cite


def admit(case_dir, tool_repo, skip_judge=False, held_out_only=False, cap=None):
    """Admit the case in case_dir (see the module's docstring); returns what it wrote.

    cap: the validation limit in USD the judge check is gated by (no judge call starts without one).
    Raises CaseError when the case does not load.
    """
    case_dir = os.path.abspath(case_dir)
    case = replaycase.load_case(case_dir, partial=held_out_only)
    if held_out_only and case.stage != "fix":
        raise CaseError("stage", "the held-out check is for fix cases")
    digest = replaycase.case_digest(case_dir)
    out_path = os.path.join(case_dir, HELD_OUT_CHECK if held_out_only else ADMISSION)

    if not held_out_only and not skip_judge:
        earlier = _earlier(case_dir, digest)
        if earlier is not None:
            return _complete_judge(case, earlier, out_path, cap)

    a = _Admission(case, tool_repo)
    judge = "pending"
    judge_cost = Fraction(0)
    if os.path.lexists(a.root):
        shutil.rmtree(a.root)
    a.before = replaycase.source_state(case.source)
    try:
        steps = [(C_COMMITS, a.check_commits), (C_COPY, a.check_copy), (C_SETUP, a.check_setup_and_suite),
                 (C_SOURCE, a.check_source)]
        if not held_out_only:
            steps.append((C_LAYER1, a.check_layer1))
        if case.stage == "review":
            steps.append((C_DEMO, a.check_demonstration))
        else:
            steps.append((C_HELD_OUT, a.check_held_out))
        passed = True
        for name, fn in steps:
            if name == C_HELD_OUT and a.copy:
                a.tear_down(a.copy)  # one project's services at a time
            if not a.run_check(name, fn):
                passed = False
                break
    finally:
        for cp, _env in list(a.started):
            a.tear_down(cp)
        shutil.rmtree(a.root, ignore_errors=True)
    diff = replaycase.source_diff(a.before, replaycase.source_state(case.source))["other"]
    if diff and all(ch["ok"] for ch in a.checks):
        a.record(C_SOURCE, False, "the source changed during admission's later checks: %s" % ", ".join(diff))
        passed = False

    if held_out_only:
        result = {"ok": passed, "case_sha256": digest, "checks": a.checks, "classes": a.classes,
                  "suite_seconds": a.suite_seconds}
        _write_json(out_path, result)
        return result

    if passed:
        if skip_judge:
            a.record(C_JUDGE, False, "pending: skipped (--skip-judge)")
        else:
            ok, judge, detail, judge_cost = a.check_judge(cap)
            a.record(C_JUDGE, ok, detail)
    result = {"admitted": passed and judge == "validated", "case_sha256": digest, "checks": a.checks,
              "judge": judge, "judge_cost_usd": float(judge_cost), "suite_seconds": a.suite_seconds}
    _write_json(out_path, result)
    return result


def _earlier(case_dir, digest):
    """The admission.json of this digest whose judge check alone is pending, else None."""
    try:
        rec = _read_json(os.path.join(case_dir, ADMISSION))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or rec.get("case_sha256") != digest or rec.get("judge") != "pending":
        return None
    checks = rec.get("checks")
    if not isinstance(checks, list) or not checks or checks[-1].get("name") != C_JUDGE:
        return None
    if not all(ch.get("ok") for ch in checks[:-1]):
        return None
    return rec


def _complete_judge(case, earlier, out_path, cap):
    a = _Admission(case, None)
    ok, judge, detail, cost = a.check_judge(cap)
    checks = earlier["checks"][:-1] + [{"name": C_JUDGE, "ok": ok, "detail": detail}]
    result = {"admitted": judge == "validated", "case_sha256": earlier["case_sha256"], "checks": checks,
              "judge": judge, "judge_cost_usd": float(cost), "suite_seconds": earlier.get("suite_seconds")}
    _write_json(out_path, result)
    return result


def read_admission(case_dir):
    """{"admitted": bool, "reason": text or None, "record": admission.json's content or None}.

    Admitted only when admission.json says admitted and its case_sha256 is the case's current digest.
    """
    case_dir = os.path.abspath(case_dir)
    path = os.path.join(case_dir, ADMISSION)
    if not os.path.isfile(path):
        return {"admitted": False, "reason": "no admission.json", "record": None}
    try:
        rec = _read_json(path)
    except (OSError, ValueError) as e:
        return {"admitted": False, "reason": "admission.json cannot be read: %s" % e, "record": None}
    if not isinstance(rec, dict):
        return {"admitted": False, "reason": "admission.json is not an object", "record": None}
    try:
        digest = replaycase.case_digest(case_dir)
    except CaseError as e:
        return {"admitted": False, "reason": str(e), "record": rec}
    if rec.get("case_sha256") != digest:
        return {"admitted": False, "reason": "admission.json was made for another case digest", "record": rec}
    if rec.get("admitted") is not True:
        failed = [ch.get("name") for ch in rec.get("checks", []) if isinstance(ch, dict) and not ch.get("ok")]
        return {"admitted": False, "reason": "admission failed at %s" % (failed[0] if failed else "an unknown check"),
                "record": rec}
    return {"admitted": True, "reason": None, "record": rec}
