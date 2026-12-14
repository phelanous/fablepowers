"""Scoring a run of the plan-review and planner A/B experiments
(tests/evals/fixtures/sr-* and sp-*).

Stdlib only, Python 3.8+. A fixture's post step runs, from inside the fixture
repository, after run-eval.sh has saved a session's output,

    python3 -I tests/evals/lib/abscope.py score --repo <repo> --out <out> \\
        --fixture <fixture-dir> [--arm A --slot N --attempt N]

which always saves into <out>:

    document.md        the judged document: for plan-review the review report
                       (reports/review-plan.md in the saved workspace,
                       <out>/fablepowers/), for planner docs/plans/demo.md as
                       the run left it; absent when there is none
    spec.md            docs/specs/demo.md at the seed commit
    plan.md            plan-review only: docs/plans/demo.md as the run left it
    scope-state.json   {"document_present", "plan_matches_seed" (null for
                       planner), "changed_paths"}: every path that differs from
                       the seed commit, from `git status --porcelain -uall
                       --no-renames` and every commit reachable from any ref
                       and not from the seed commit

With an arm label (the flags, else EVAL_ARM, EVAL_SLOT and EVAL_ATTEMPT, as
abmetrics.py takes them) it then decides the run's validity, asks the
checklist judge (abjudge.judge) only when every other condition holds, and
writes <out>/metrics.json atomically and <out>/repo-path.txt. With no arm label
it writes no metrics, calls no judge and exits 0.

Every validity condition is decided from files in <out> only (result.json,
session.jsonl with session/subagents/, and the files above), so the scorer and
check_main, which a fixture's check.py calls, decide alike, and a saved run is
checkable after its fixture repository is gone. The kind is the fixture's
items.json `kind`; the seed commit is the repository's root commit, as
abmetrics.py finds it.

A rescore (an <out> whose metrics.json holds judged items made under the
current judge pins) reuses the stored judge answer and calls no judge. When the
stored metrics hold no judged items, the judge is asked again and its cost,
calls and rejected answers are added to the stored ones, never put in their
place. When --repo is no longer a git repository (run-eval.sh keeps it under
the system temp directory) and <out> already holds scope-state.json and
spec.md, the score decides from those saved files, records no error and leaves
repo-path.txt as it was; without them it is an error, as for any failed save.

A run is valid only when its transcript shows at least one orchestrator model
id (and, for plan-review, the reviewer's), since the comparison tool cannot
count it otherwise. judge_cannot_answer is true when this scoring's judging
failed and every rejection was judge-level (abjudge's cannot_answer), false
otherwise, also when no judge call was made; the driver stops on it. A fault
in a measure that gates nothing (plan_waves_pass, task_count, word_count,
turns, output_tokens) goes to measure_errors and leaves that measure null;
errors holds the faults that touch validity or the judged items.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abjudge  # noqa: E402
import abmetrics as am  # noqa: E402
import evalcheck as ec  # noqa: E402

FIXTURES_DIR = os.path.join(abjudge.DEFAULT_REPO, abjudge.FIXTURES_REL)
PLAN_WAVES = os.path.join(abjudge.DEFAULT_REPO, "skills", "subagent-execution", "plan-waves")
PLAN_WAVES_TIMEOUT = 60

REPORT_REL = "reports/review-plan.md"
PLAN_REL = "docs/plans/demo.md"
SPEC_REL = "docs/specs/demo.md"
WORKSPACE_PREFIX = ".fablepowers/"
SAVED = ("document.md", "spec.md", "plan.md", "scope-state.json")


# --- small helpers ------------------------------------------------------------


def fixture_kind(fixture_dir):
    """The judged kind of a fixture's items.json; abjudge.JudgeError naming the file otherwise."""
    path = os.path.join(fixture_dir, "items.json")
    kind = abjudge.read_items_file(path)["kind"]
    if kind not in abjudge.JUDGED_KINDS:
        raise abjudge.JudgeError("%s: kind %s is not plan-review or planner" % (path, kind))
    return kind


def write_bytes_atomic(path, data):
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_bytes(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def number(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def whole(x):
    return x if isinstance(x, int) and not isinstance(x, bool) and x >= 0 else 0


# --- what the scorer saves ----------------------------------------------------


def git_show(repo, commit, rel):
    """The bytes of rel at commit, or None when it is not there."""
    r = subprocess.run(["git", "-C", repo, "cat-file", "-e", "%s:%s" % (commit, rel)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C"))
    return am.git(repo, "show", "%s:%s" % (commit, rel)) if r.returncode == 0 else None


def changed_paths(repo, seed):
    """Every path that differs from the seed: uncommitted (untracked files one by one) and committed
    on any ref since the seed."""
    paths = set()
    for rec in am.git(repo, "status", "--porcelain", "-z", "-uall", "--no-renames").split(b"\0"):
        if len(rec) > 3:
            paths.add(rec[3:].decode("utf-8", "surrogateescape"))
    log = am.git(repo, "log", "--all", "^" + seed, "--no-renames", "--name-only", "-m", "--root", "--format=", "-z")
    for rec in log.split(b"\0"):
        p = rec.strip(b"\n").decode("utf-8", "surrogateescape")
        if p:
            paths.add(p)
    return sorted(paths)


def saved_report(out):
    """The review report in the saved workspace (<out>/fablepowers/), the first by sorted path; or None."""
    root = os.path.join(out, "fablepowers")
    for dirpath, dirs, files in os.walk(root):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(dirpath, f)
            if p.replace(os.sep, "/").endswith("/" + REPORT_REL):
                return read_bytes(p)
    return None


def save_state(repo, out, kind):
    """Write document.md, spec.md, plan.md (plan-review) and scope-state.json into out; a file with
    nothing to hold is removed, so a rescore never keeps a stale one."""
    seed = am.seed_commit(repo)
    spec = git_show(repo, seed, SPEC_REL)
    plan_now = read_bytes(os.path.join(repo, PLAN_REL)) if os.path.isfile(os.path.join(repo, PLAN_REL)) else None
    if kind == "plan-review":
        document = saved_report(out)
        seed_plan = git_show(repo, seed, PLAN_REL)
        matches = plan_now is not None and seed_plan is not None and plan_now == seed_plan
    else:
        document, matches = plan_now, None
    files = {"document.md": document, "spec.md": spec if spec is not None else b"",
             "plan.md": plan_now if kind == "plan-review" else None}
    state = {"document_present": document is not None, "plan_matches_seed": matches,
             "changed_paths": changed_paths(repo, seed)}
    for name, data in files.items():
        path = os.path.join(out, name)
        if data is None:
            if os.path.lexists(path):
                os.unlink(path)
        else:
            write_bytes_atomic(path, data)
    am.write_atomic(os.path.join(out, "scope-state.json"), json.dumps(state, indent=2, sort_keys=True) + "\n")
    return state


def is_repo_root(repo):
    """repo is the top of a git work tree (not a missing directory, nor one inside another repository)."""
    if not os.path.isdir(repo):
        return False
    r = subprocess.run(["git", "-C", repo, "rev-parse", "--show-toplevel"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True,
                       env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C"))
    top = r.stdout.strip()
    return r.returncode == 0 and bool(top) and os.path.realpath(top) == os.path.realpath(repo)


def has_saved_state(out):
    """The files a first scoring saved, which every condition reads, are in out."""
    return all(os.path.isfile(os.path.join(out, name)) for name in ("scope-state.json", "spec.md"))


# --- the saved run ------------------------------------------------------------


def agent_calls(out, transcript=None):
    """(Agent and Task calls of the whole run, main transcript and every subagent's, main first;
    the subagent files as (name, meta))."""
    main = transcript or os.path.join(out, "session.jsonl")
    calls = list(ec.parse_calls(main, main_only=True))
    session_dir = main[:-len(".jsonl")] if main.endswith(".jsonl") else main
    sub = os.path.join(session_dir, "subagents")
    subs = []
    for name in sorted(os.listdir(sub)) if os.path.isdir(sub) else []:
        if not (name.startswith("agent-") and name.endswith(".jsonl")):
            continue
        meta = read_json(os.path.join(sub, name[:-len(".jsonl")] + ".meta.json")) or {}
        subs.append((os.path.join(sub, name), meta))
        calls.extend(ec.parse_calls(os.path.join(sub, name)))
    return [c for c in calls if c.name in ("Agent", "Task")], subs


def is_reviewer(call):
    return "reviewer" in call.subagent_type


def is_implementer(call):
    return "implementer" in call.subagent_type


def result_of(out):
    return read_json(os.path.join(out, "result.json")) or {}


def conditions(out, kind, transcript=None):
    """[(name, ok, detail)] for every validity condition except the judge's, in order; a failed
    condition's detail is the run's invalid_reason when it is the first to fail."""
    out_conds = []

    def cond(name, ok, detail):
        out_conds.append((name, bool(ok), detail))

    r = result_of(out)
    ok = r.get("subtype") == "success" and not r.get("is_error")
    cond("session-success", ok, "the session's result is a success" if ok else
         "the session's result is not a success (subtype %r, is_error %r)" % (r.get("subtype"), r.get("is_error")))

    calls, _ = agent_calls(out, transcript)
    reviewers = [c for c in calls if is_reviewer(c)]
    implementers = [c for c in calls if is_implementer(c)]
    doc = read_bytes(os.path.join(out, "document.md"))
    has_doc = doc is not None and bool(doc.strip())
    scope = read_json(os.path.join(out, "scope-state.json"))
    no_scope = "no scope-state.json in the output directory (the scorer did not save the run's state)"

    if kind == "plan-review":
        if len(reviewers) != 1:
            cond("one-reviewer-dispatch", False, "%d reviewer dispatches in the run, not exactly one" % len(reviewers))
        elif REPORT_REL not in reviewers[0].prompt:
            cond("one-reviewer-dispatch", False, "the reviewer dispatch's prompt does not name %s" % REPORT_REL)
        else:
            cond("one-reviewer-dispatch", True, "one %s dispatch naming %s" % (reviewers[0].subagent_type, REPORT_REL))
        cond("no-implementer-dispatch", not implementers, "%d implementer dispatch(es)" % len(implementers))
        cond("report-present", has_doc, "%s is in the saved workspace" % REPORT_REL if has_doc else
             "%s is missing or empty in the saved workspace" % REPORT_REL)
        if scope is None:
            cond("plan-unchanged", False, no_scope)
        else:
            same = scope.get("plan_matches_seed") is True
            cond("plan-unchanged", same, "%s is the seed's" % PLAN_REL if same else
                 "%s is missing or differs from the seed's" % PLAN_REL)
    else:
        cond("plan-present", has_doc, "%s is written" % PLAN_REL if has_doc else "%s is missing or empty" % PLAN_REL)
        cond("no-reviewer-dispatch", not reviewers, "%d reviewer dispatch(es)" % len(reviewers))
        cond("no-implementer-dispatch", not implementers, "%d implementer dispatch(es)" % len(implementers))
        if scope is None:
            cond("only-plan-changed", False, no_scope)
        else:
            paths = scope.get("changed_paths") if isinstance(scope.get("changed_paths"), list) else []
            other = [p for p in paths if p != PLAN_REL and not str(p).startswith(WORKSPACE_PREFIX)]
            cond("only-plan-changed", not other, "nothing changed but %s and %s" % (PLAN_REL, WORKSPACE_PREFIX)
                 if not other else "paths other than %s changed: %s" % (PLAN_REL, ", ".join(other)))

    # A run whose models cannot be read can never count (the comparison tool checks them), so it is
    # invalid here and the driver runs the slot again.
    orch, rev = transcript_models(out, transcript)
    cond("orchestrator-models", orch, "the transcript shows the session's model ids: %s" % ", ".join(orch)
         if orch else "the transcript shows no orchestrator model id (lost or empty transcript)")
    if kind == "plan-review":
        cond("reviewer-models", rev, "the reviewer's transcript shows its model ids: %s" % ", ".join(rev)
             if rev else "the reviewer's transcript shows no model id (no reviewer subagent records)")
    return out_conds


def first_failure(conds):
    for name, ok, detail in conds:
        if not ok:
            return detail
    return None


# --- measures -----------------------------------------------------------------


def transcript_models(out, transcript=None):
    """(orchestrator_models, reviewer_models): sorted distinct model ids of the main transcript's own
    assistant records, and of the reviewer subagents' (by dispatch id or agent type)."""
    main = transcript or os.path.join(out, "session.jsonl")
    orch = {am._model(r) for r in ec.load_jsonl(main)
            if r.get("type") == "assistant" and not r.get("isSidechain")} - {None}
    calls, subs = agent_calls(out, transcript)
    ids = {c.id for c in calls if is_reviewer(c) and c.id}
    rev = set()
    for path, meta in subs:
        if "reviewer" not in str(meta.get("agentType") or "") and meta.get("toolUseId") not in ids:
            continue
        rev |= {am._model(r) for r in ec.load_jsonl(path) if r.get("type") == "assistant"} - {None}
    return sorted(orch), sorted(rev)


WAVE = re.compile(r"^wave [0-9]+: (.*)$")


def plan_waves(out):
    """(plan_waves_pass, task_count): whether plan-waves passes on the saved plan, and the task ids it
    prints (0 when it fails or there is no plan). Raises when plan-waves cannot be run or times out."""
    path = os.path.join(out, "document.md")
    if not os.path.isfile(path):
        return False, 0
    p = subprocess.run(["bash", PLAN_WAVES, path], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, universal_newlines=True, timeout=PLAN_WAVES_TIMEOUT)
    if p.returncode != 0:
        return False, 0
    ids = []
    for line in p.stdout.splitlines():
        m = WAVE.match(line.strip())
        if m:
            ids.extend(x.strip() for x in m.group(1).split(",") if x.strip())
    return True, len(ids)


def word_count(out):
    """Whitespace-separated words of the saved plan, 0 when there is none."""
    data = read_bytes(os.path.join(out, "document.md"))
    return 0 if data is None else len(data.decode("utf-8", "replace").split())


def session_counts(out):
    """(turns, output_tokens) from the session's result, each None when absent."""
    r = result_of(out)
    usage = r.get("usage") if isinstance(r.get("usage"), dict) else {}

    def count(v):
        return v if isinstance(v, int) and not isinstance(v, bool) else None
    return count(r.get("num_turns")), count(usage.get("output_tokens"))


# --- scoring ------------------------------------------------------------------


def current_pins(kind, fixture_dir):
    """The judge pins of this checkout for the kind, with the fixture's own items.json hash (the file
    the judge is asked from) as its entry."""
    pins = abjudge.pins(abjudge.DEFAULT_REPO, kind)
    pins["items_sha256"] = dict(pins["items_sha256"])
    pins["items_sha256"][os.path.basename(os.path.normpath(fixture_dir))] = \
        abjudge.sha256_file(os.path.join(fixture_dir, "items.json"))
    return pins


def same_pins(stored, now):
    """Stored pins (model: the id the judge named) were made under the current ones."""
    if not isinstance(stored, dict) or not isinstance(now, dict):
        return False
    def strip(p):
        return {k: v for k, v in p.items() if k != "model"}
    return strip(stored) == strip(now) and abjudge.model_matches(stored.get("model"), now.get("model"))


def text_of(out, name):
    data = read_bytes(os.path.join(out, name))
    return data.decode("utf-8", "replace") if data is not None else None


def measure(out, fixture_dir, labels, kind):
    """The metrics object for one saved run whose files save_state has written."""
    stored = read_json(os.path.join(out, "metrics.json")) or {}
    m = dict(labels)
    m.update(kind=kind, errors=[], judge_errors=[], items=None, other_count=None, judge=None)

    m["measure_errors"] = []

    def guarded(name, fn, into="errors"):
        """fn(), or None with the fault recorded: in errors when the value decides validity or the
        judged items, in measure_errors when it gates nothing."""
        try:
            return fn()
        except Exception as e:  # a measure that raises is recorded, never fatal
            m[into].append("%s: %s: %s" % (name, type(e).__name__, e))
            return None

    conds = guarded("validity", lambda: conditions(out, kind))
    reason = first_failure(conds) if conds is not None else "the validity check raised (see errors)"
    pins = guarded("judge pins", lambda: current_pins(kind, fixture_dir))
    prior_cost = Fraction(0)
    if number(stored.get("judge_cost_usd")) is not None:
        prior_cost = abjudge.frac(stored["judge_cost_usd"])
    prior_calls = whole(stored.get("judge_calls"))
    prior_errors = [e for e in stored.get("judge_errors") or [] if isinstance(e, str)] \
        if isinstance(stored.get("judge_errors"), list) else []
    judge_cost, judge_calls, m["judge_errors"], m["judge"] = prior_cost, prior_calls, prior_errors, pins
    # True only when this scoring's judging failed with every rejection judge-level: the driver
    # then starts no further run.
    m["judge_cannot_answer"] = False

    if reason is None:
        if isinstance(stored.get("items"), dict) and pins is not None and same_pins(stored.get("judge"), pins):
            m.update(items=stored["items"], other_count=stored.get("other_count"), judge=stored["judge"])
        else:
            plan = text_of(out, "plan.md") if kind == "plan-review" else None
            r = guarded("judge", lambda: abjudge.judge(fixture_dir, text_of(out, "spec.md") or "",
                                                       text_of(out, "document.md") or "", plan))
            if r is None:
                reason = "the judge could not be asked (see errors)"
            else:
                judge_cost += abjudge.frac(r["cost_usd"])
                judge_calls += r["calls"]
                m["judge_errors"] = prior_errors + list(r["errors"])
                if pins is not None and isinstance(r.get("model"), str):
                    m["judge"] = dict(pins, model=r["model"])
                if r["ok"]:
                    m.update(items=r["answers"], other_count=r["other_count"])
                else:
                    reason = "the judge's answer failed its mechanical checks in %d call(s)" % r["calls"]
                    m["judge_cannot_answer"] = r.get("cannot_answer") is True
    m.update(valid=reason is None, invalid_reason=reason)

    session = number(result_of(out).get("total_cost_usd"))
    m.update(session_cost_usd=session, judge_cost_usd=float(judge_cost), judge_calls=judge_calls,
             cost_usd=None if session is None else float(abjudge.frac(session) + judge_cost))
    counts = guarded("turns and output tokens", lambda: session_counts(out), "measure_errors")
    m["turns"], m["output_tokens"] = counts if counts is not None else (None, None)

    m["orchestrator_models"] = None
    if kind == "plan-review":
        m["reviewer_models"] = None
    models = guarded("transcript", lambda: transcript_models(out))
    if models is not None:
        m["orchestrator_models"] = models[0]
        if kind == "plan-review":
            m["reviewer_models"] = models[1]
    if kind == "planner":
        waves = guarded("plan-waves", lambda: plan_waves(out), "measure_errors")
        m["plan_waves_pass"], m["task_count"] = waves if waves is not None else (None, None)
        m["word_count"] = guarded("word_count", lambda: word_count(out), "measure_errors")
    return m


def cmd_score(argv):
    ap = argparse.ArgumentParser(prog="abscope.py score")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--fixture", required=True)
    ap.add_argument("--arm")
    ap.add_argument("--slot")
    ap.add_argument("--attempt")
    a = ap.parse_args(argv)
    repo, out, fixture = os.path.abspath(a.repo), os.path.abspath(a.out), os.path.abspath(a.fixture)
    try:
        kind = fixture_kind(fixture)
    except abjudge.JudgeError as e:
        print("abscope: %s" % e, file=sys.stderr)
        return 2
    arm = a.arm or os.environ.get("EVAL_ARM") or ""
    labels = {"fixture": os.path.basename(os.path.normpath(fixture)), "arm": arm}
    if arm:
        for key, flag, env in (("slot", a.slot, "EVAL_SLOT"), ("attempt", a.attempt, "EVAL_ATTEMPT")):
            raw = flag if flag is not None else os.environ.get(env, "")
            if not re.fullmatch(r"[0-9]+", raw or ""):
                print("abscope: %s must be a whole number (--%s or %s), got %r" % (key, key, env, raw),
                      file=sys.stderr)
                return 2
            labels[key] = int(raw)
    os.makedirs(out, exist_ok=True)
    save_error = None
    from_saved = not is_repo_root(repo) and has_saved_state(out)
    if from_saved:
        # A rescore after the fixture repository is gone (run-eval.sh keeps it under the system temp
        # directory): the files saved at the first scoring hold everything the conditions read.
        print("abscope: %s is not a git repository; deciding from the files saved in %s" % (repo, out))
    else:
        try:
            save_state(repo, out, kind)
        except Exception as e:  # recorded in the metrics with an arm; the conditions then fail on the files
            save_error = "save: %s: %s" % (type(e).__name__, e)
    if not arm:
        if save_error:
            print("abscope: %s" % save_error, file=sys.stderr)
            return 1
        print("abscope: no arm label (--arm or EVAL_ARM): %s, no metrics written, no judge called"
              % ("nothing saved (the run state saved earlier is kept)" if from_saved else "run state saved"))
        return 0
    labels["claude_version"] = os.environ.get("EVAL_CLAUDE_VERSION") or am.recorded_version(out) or "unknown"
    metrics = measure(out, fixture, labels, kind)
    if save_error:
        metrics["errors"].insert(0, save_error)
    if not from_saved:
        am.write_atomic(os.path.join(out, "repo-path.txt"), repo + "\n")
    am.write_atomic(os.path.join(out, "metrics.json"), json.dumps(metrics, indent=2, sort_keys=True) + "\n")
    print("abscope: %s %s s%d-a%d valid=%s%s judge_calls=%d errors=%d -> %s" % (
        labels["fixture"], arm, labels["slot"], labels["attempt"], metrics["valid"],
        "" if metrics["valid"] else " (%s)" % metrics["invalid_reason"], metrics["judge_calls"],
        len(metrics["errors"]), os.path.join(out, "metrics.json")))
    return 0


# --- the fixtures' check.py ---------------------------------------------------


def check_main(fixture_name):
    """A new fixture's check.py: one assertion line per validity condition, decided from the saved
    files; the judge is never called (its outcome is read from metrics.json when there is one)."""
    transcript, out = ec.args()
    c = ec.Checker(fixture_name)
    metrics = read_json(os.path.join(out, "metrics.json"))
    try:
        kind = fixture_kind(os.path.join(FIXTURES_DIR, fixture_name))
    except abjudge.JudgeError as e:
        kind = (metrics or {}).get("kind")
        if kind not in abjudge.JUDGED_KINDS:
            c.check("kind-known", False, str(e))
            return c.finish()
    conds = conditions(out, kind, transcript)
    for name, ok, detail in conds:
        c.check(name, ok, detail)
    if metrics is None:
        c.signal("judge-ok", "not checked: no metrics.json (no arm label, or the scorer did not run)")
    elif isinstance(metrics.get("items"), dict):
        c.check("judge-ok", True, "judged: %d item(s), %s judge call(s)" % (
            len(metrics["items"]), metrics.get("judge_calls")))
    elif first_failure(conds) is None:
        c.check("judge-ok", False, "not judged: %s" % metrics.get("invalid_reason"))
    else:
        c.signal("judge-ok", "not judged: an earlier condition failed")
    return c.finish()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] != "score":
        print("usage: abscope.py score --repo <repo> --out <out> --fixture <fixture-dir> "
              "[--arm A --slot N --attempt N]", file=sys.stderr)
        return 2
    return cmd_score(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
