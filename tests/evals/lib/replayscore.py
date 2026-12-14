"""Validity and scoring of one replay attempt (the real-project replay, run through tests/evals/run-replay.sh).

score(case, copy, attempt_dir, source_before, tool_repo) runs after the session, with the copy as the
session left it, and in this order: saves snapshot.json's `after`; saves source-check.json; saves
document.md (review: the review report; fix: the newest reports/integration-fix*.md, empty when none),
and for a fix diff.patch (the diff head..tip of the files test_globs does not match) and progress.md
(the workspace's ledger); for a fix runs the suite and then the held-out command, saving held-out.txt;
decides validity; and asks the judge (abjudge.judge_replay) only for a valid run. It writes
metrics.json and returns it.

rescore(attempt_dir) finds the case through attempt.json's case_dir and works from the attempt
directory's saved files alone (the copy may be gone): validity is decided again from them, the fix
measures that needed the copy (suite_pass, held_out) are kept from the stored metrics.json, and the
stored judge answer is reused when the judge pins and the judged document's sha256 both match;
otherwise the judge is asked again and its cost and calls are added to the stored ones.

Validity is decided from saved files only, so score and rescore decide alike: attempt.json,
transcript.jsonl (the stream), session.jsonl and session/subagents/ (the session's own transcripts),
snapshot.json, source-check.json, document.md, diff.patch and progress.md. The pinned session model and
the run cap are read from the results directory's experiment.json (three levels above the attempt)
unless given. The first reason that applies is the invalid_reason, in the plan's order.

A judging that fails (abjudge's cannot_answer, or three rejected answers) leaves the run valid with its
items unjudged and judge_failed true; the driver stops on it. A fix whose diff alone is over
DIFF_LIMIT characters is unjudged with no judge call, and that is not a judging failure.
"""
import datetime
import glob
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import abjudge  # noqa: E402
import abmetrics as am  # noqa: E402  (write_atomic and the assistant-record model reader, unchanged)
import abscope  # noqa: E402  (the Agent/Task calls and subagent files of a saved run, unchanged)
import evalcheck as ec  # noqa: E402  (the transcript readers, unchanged)
import replaycase  # noqa: E402

DIFF_LIMIT = 60000
WORKSPACE = ".fablepowers/"
REVIEW_REPORT = "reports/review-integration.md"
FIX_REPORT_GLOB = "reports/integration-fix*.md"
BUDGET_SUBTYPE = "error_max_budget_usd"

REASONS_COMMON = ("source-changed", "timeout", "session-exit", "over-cap", "no-transcript", "session-model",
                  "seat-model", "outside-path")
REASONS = {"review": REASONS_COMMON + ("refs-or-tracked-changed", "no-report"),
           "fix": REASONS_COMMON + ("no-commit", "other-ref-moved", "no-fix-line", "status-changed")}

# A character that can continue a path segment: a denied location followed by one of these is
# another path (the copies root extends the private root as a string), not that location.
SEGMENT_CHAR = re.compile(r"[A-Za-z0-9._\-+@%~]|[^\x00-\x7f]")
VERDICT_LINE = re.compile(r"^[\s#>*_`-]*verdict\b[\s*_`]*:?[\s*_`]*(.*)$", re.I)
COUNT = r"(?<![\w-])(\d+|no)\s+%s\b"


# --- small helpers ---------------------------------------------------------------------------------

def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def _read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _text(path):
    data = _read_bytes(path)
    return data.decode("utf-8", "replace") if data is not None else ""


def _write_json(path, obj):
    am.write_atomic(path, json.dumps(obj, indent=2, sort_keys=True) + "\n")


def _write_bytes(path, data):
    abscope.write_bytes_atomic(path, data)


def _number(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _count(x):
    return x if isinstance(x, int) and not isinstance(x, bool) and x >= 0 else None


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _natural(name):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name)]


def _experiment(attempt_dir):
    """The results directory's experiment.json (attempts sit at <results>/<case>/<arm>/<sN-aN>/), or {}."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(attempt_dir)))),
                        "experiment.json")
    return _read_json(path) or {}


# --- outside paths ---------------------------------------------------------------------------------

def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def _forms(location):
    """A denied location as an absolute path, and in its ~/ form when it lies under HOME."""
    loc = os.path.normpath(location)
    forms = [loc]
    home = os.environ.get("HOME")
    if home:
        home = os.path.normpath(home)
        if loc.startswith(home + os.sep):
            forms.append("~/" + loc[len(home) + 1:])
    return forms


def _contains(s, form):
    start = s.find(form)
    while start != -1:
        end = start + len(form)
        if end == len(s) or s[end] == "/" or not SEGMENT_CHAR.match(s[end]):
            return True
        start = s.find(form, start + 1)
    return False


def _transcripts(attempt_dir):
    """session.jsonl and every subagent transcript under session/subagents/, as (relative name, path)."""
    out = []
    main = os.path.join(attempt_dir, "session.jsonl")
    if os.path.isfile(main):
        out.append(("session.jsonl", main))
    sub = os.path.join(attempt_dir, "session", "subagents")
    for root, _dirs, names in os.walk(sub):
        for n in sorted(names):
            if n.endswith(".jsonl"):
                p = os.path.join(root, n)
                out.append((os.path.relpath(p, attempt_dir), p))
    return out


def outside_hits(attempt_dir, locations):
    """Every tool-call input string, in session.jsonl and each subagent transcript, holding a denied location.

    A location matches as an absolute path or in its ~/ form, when the match ends the string or is followed
    by / or by a character that cannot continue a path segment. Tool results are not searched.
    Returns [{"transcript", "tool", "location"}], one per (call, location).
    """
    forms = [(loc, f) for loc in locations for f in _forms(loc)]
    hits = []
    for name, path in _transcripts(attempt_dir):
        for call in ec.parse_calls(path):
            found = []
            for s in _strings(call.input):
                for loc, f in forms:
                    if loc not in found and _contains(s, f):
                        found.append(loc)
            hits.extend({"transcript": name, "tool": call.name, "location": loc} for loc in found)
    return hits


# --- what the session left -------------------------------------------------------------------------

def _stream(attempt_dir):
    """(assistant model ids of the top-level stream, the last result record or {})."""
    models, result = set(), {}
    for r in ec.load_jsonl(os.path.join(attempt_dir, "transcript.jsonl")):
        if r.get("type") == "assistant" and not r.get("parent_tool_use_id"):
            m = am._model(r)
            if m is not None:
                models.add(m)
        elif r.get("type") == "result":
            result = r
    return models, result


def _seat(stage):
    return abscope.is_reviewer if stage == "review" else abscope.is_implementer


def _seat_word(stage):
    return "reviewer" if stage == "review" else "implementer"


def session_measures(attempt_dir, stage):
    """The measures read from the transcripts: session_models, seat_models, implementer_dispatched,
    session_cost_usd, result (the stream's result record), turns, output_tokens, denials, has_transcript."""
    main = os.path.join(attempt_dir, "session.jsonl")
    records = ec.load_jsonl(main)
    stream_models, result = _stream(attempt_dir)
    session_models = {am._model(r) for r in records
                      if r.get("type") == "assistant" and not r.get("isSidechain")} - {None}
    session_models |= stream_models
    calls, subs = abscope.agent_calls(attempt_dir) if records else ([], [])
    word = _seat_word(stage)
    ids = {c.id for c in calls if _seat(stage)(c) and c.id}
    seat = set()
    for path, meta in subs:
        if word in str(meta.get("agentType") or "") or meta.get("toolUseId") in ids:
            seat |= {am._model(r) for r in ec.load_jsonl(path) if r.get("type") == "assistant"} - {None}
    impl = any(abscope.is_implementer(c) for c in calls) or any(
        "implementer" in str(meta.get("agentType") or "") for _p, meta in subs)
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    pd = result.get("permission_denials")
    if isinstance(pd, list):
        denials = len(pd)
    else:
        denials = sum(1 for _n, p in _transcripts(attempt_dir) for c in ec.parse_calls(p) if c.refused)
    return {"session_models": sorted(session_models), "seat_models": sorted(seat), "implementer_dispatched": impl,
            "session_cost_usd": _number(result.get("total_cost_usd")), "result": result,
            "turns": _count(result.get("num_turns")), "output_tokens": _count(usage.get("output_tokens")),
            "denials": denials, "has_transcript": bool(records)}


def _when(v):
    if _number(v) is not None:
        return float(v)
    if isinstance(v, str) and v:
        try:
            return datetime.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _seconds(attempt, result):
    a, b = _when(attempt.get("started")), _when(attempt.get("ended"))
    if a is not None and b is not None:
        return round(b - a, 3)
    ms = _number(result.get("duration_ms"))
    return round(ms / 1000.0, 3) if ms is not None else None


def verdict_counts(text):
    """{"must_fix", "should_fix"} from a report's verdict line; each null when the line names none."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = VERDICT_LINE.match(line)
        if not m:
            continue
        verdict = m.group(1).strip()
        if not verdict:
            verdict = next((ln.strip() for ln in lines[i + 1:] if ln.strip()), "")
        out = {}
        for key, word in (("must_fix", "must-fix"), ("should_fix", "should-fix")):
            c = re.search(COUNT % re.escape(word), verdict, re.I)
            out[key] = None if c is None else (0 if c.group(1).lower() == "no" else int(c.group(1)))
        return out
    return {"must_fix": None, "should_fix": None}


# --- the tree ------------------------------------------------------------------------------------

def _status_path(line):
    p = line[3:]
    return p[1:] if p.startswith('"') else p


def _in_workspace(line):
    p = _status_path(line)
    return p.startswith(WORKSPACE) or p == WORKSPACE.rstrip("/")


def review_tree(post, after):
    """(clean, untracked_left): refs equal and no tracked change outside .fablepowers/; the new untracked paths."""
    def split(status):
        tracked, untracked = set(), set()
        for line in status.splitlines():
            if not line.strip() or _in_workspace(line):
                continue
            (untracked if line.startswith("??") else tracked).add(line)
        return tracked, untracked
    t0, u0 = split(post.get("status") or "")
    t1, u1 = split(after.get("status") or "")
    clean = post.get("refs") == after.get("refs") and t0 == t1
    return clean, sorted(_status_path(line) for line in u1 - u0)


def fix_ledger_lines(text):
    """How many ledger lines are `fix` lines."""
    n = 0
    for line in text.splitlines():
        m = ec.ENTRY.match(line)
        if m and m.group(1).lower() == "fix":
            n += 1
    return n


# --- deciding --------------------------------------------------------------------------------------

def _items(case):
    with open(os.path.join(case.dir, "items.json"), encoding="utf-8") as f:
        return [it["id"] for it in json.load(f)["items"]]


def _unjudged(stage, ids):
    if stage == "review":
        return {i: {"answer": "unjudged", "quote": None, "severity": None, "declined": None} for i in ids}
    return {i: {"answer": "unjudged", "quote": None} for i in ids}


def judged_document(stage, attempt_dir):
    """(the judged document's text, the diff's text or None)."""
    doc = _text(os.path.join(attempt_dir, "document.md"))
    if stage == "review":
        return doc, None
    diff = _text(os.path.join(attempt_dir, "diff.patch"))
    if not doc.strip():
        return diff, diff
    return doc.rstrip("\n") + "\n\n" + diff, diff


def _invalid_reason(case, attempt_dir, locations, measures, run_cap, model):
    """(invalid_reason or None, untracked_left, self_fix)."""
    attempt = _read_json(os.path.join(attempt_dir, "attempt.json")) or {}
    snap = _read_json(os.path.join(attempt_dir, "snapshot.json")) or {}
    post, after = snap.get("post_setup") or {}, snap.get("after") or {}
    src = _read_json(os.path.join(attempt_dir, "source-check.json")) or {}
    result = measures["result"]
    cost = measures["session_cost_usd"]
    branch = "refs/heads/" + replaycase.COPY_BRANCH
    tip, start = (after.get("refs") or {}).get(branch), (post.get("refs") or {}).get(branch)
    new_commit = tip is not None and tip != start
    self_fix = new_commit and not measures["implementer_dispatched"]
    untracked = []
    checks = [
        ("source-changed", src.get("same") is not True),
        ("timeout", attempt.get("timed_out") is True),
        ("session-exit", attempt.get("exit") != 0
         or (result.get("subtype") != BUDGET_SUBTYPE and (result.get("subtype") != "success"
                                                         or bool(result.get("is_error"))))),
        ("over-cap", result.get("subtype") == BUDGET_SUBTYPE
         or (run_cap is not None and cost is not None and cost > run_cap)),
        ("no-transcript", not measures["has_transcript"]),
        ("session-model", not measures["session_models"]
         or not all(abjudge.model_matches(m, model) for m in measures["session_models"])),
        ("seat-model", not measures["seat_models"] and not (case.stage == "fix" and self_fix)),
        ("outside-path", bool(outside_hits(attempt_dir, locations))),
    ]
    if case.stage == "review":
        clean, untracked = review_tree(post, after)
        doc = _read_bytes(os.path.join(attempt_dir, "document.md"))
        checks += [("refs-or-tracked-changed", not clean),
                   ("no-report", doc is None or not doc.strip())]
    else:
        others = {k: v for k, v in (post.get("refs") or {}).items() if k != branch}
        others_after = {k: v for k, v in (after.get("refs") or {}).items() if k != branch}
        try:
            with open(os.path.join(case.dir, case.ledger), encoding="utf-8", errors="replace") as f:
                given = fix_ledger_lines(f.read())
        except OSError:
            given = 0
        checks += [("no-commit", not new_commit),
                   ("other-ref-moved", others != others_after),
                   ("no-fix-line", fix_ledger_lines(_text(os.path.join(attempt_dir, "progress.md"))) <= given),
                   ("status-changed", post.get("status") != after.get("status"))]
    for reason, failed in checks:
        if failed:
            return reason, untracked, self_fix
    return None, untracked, self_fix


def _stored_judged(stored, ids):
    items = stored.get("items") if isinstance(stored.get("items"), dict) else {}
    return (stored.get("judge_failed") is False and set(items) == set(ids)
            and all(isinstance(v, dict) and v.get("answer") in ("yes", "no") for v in items.values()))


def evaluate(case, attempt_dir, locations, kept=None, stored=None, run_cap=None, model=None):
    """The metrics object for an attempt whose files are saved; asks the judge only for a valid run.

    kept: the fix measures that needed the copy (suite_pass, held_out); stored: an earlier metrics.json,
    whose judge answer is reused when its pins and document sha256 match the current ones."""
    exp = _experiment(attempt_dir)
    if run_cap is None:
        run_cap = _number(exp.get("run_cap_usd"))
    if model is None:
        model = exp.get("session_model")
    if not isinstance(model, str) or not model:
        raise ValueError("no pinned session model: pass model= or record session_model in experiment.json")
    stored = stored or {}
    kept = kept or {}
    attempt = _read_json(os.path.join(attempt_dir, "attempt.json")) or {}
    meas = session_measures(attempt_dir, case.stage)
    reason, untracked, self_fix = _invalid_reason(case, attempt_dir, locations, meas, run_cap, model)
    ids = _items(case)
    document, diff = judged_document(case.stage, attempt_dir)
    doc_sha = _sha256(document)
    items_path = os.path.join(case.dir, "items.json")
    judge_cost = _number(stored.get("judge_cost_usd")) or 0.0
    judge_calls = _count(stored.get("judge_calls")) or 0
    items, judge_failed, pins = _unjudged(case.stage, ids), False, None
    if reason is None:
        pins = abjudge.replay_pins(abjudge.DEFAULT_REPO, items_path)
        if diff is not None and len(diff) > DIFF_LIMIT:
            pass  # too large to judge: unjudged, no call, not a failure
        elif (_stored_judged(stored, ids) and stored.get("judge_pins") == pins
              and stored.get("document_sha256") == doc_sha):
            items = {i: dict(stored["items"][i]) for i in ids}
        else:
            res = abjudge.judge_replay("replay-" + case.stage, items_path, document)
            judge_cost += res["cost_usd"]
            judge_calls += res["calls"]
            if res["ok"]:
                items = {i: dict(res["answers"][i]) for i in ids}
            else:
                judge_failed = True
    session_cost = meas["session_cost_usd"]
    m = {
        "valid": reason is None, "invalid_reason": reason, "judge_failed": judge_failed, "items": items,
        "verdict_counts": (verdict_counts(document) if case.stage == "review"
                           else {"must_fix": None, "should_fix": None}),
        "denials": meas["denials"],
        "session_cost_usd": session_cost, "judge_cost_usd": round(judge_cost, 6),
        "cost_usd": None if session_cost is None else round(session_cost + judge_cost, 6),
        "judge_calls": judge_calls, "judge_pins": pins, "document_sha256": doc_sha,
        "turns": meas["turns"], "output_tokens": meas["output_tokens"],
        "seconds": _seconds(attempt, meas["result"]),
        "session_models": meas["session_models"], "seat_models": meas["seat_models"],
    }
    if case.stage == "review":
        m["untracked_left"] = untracked
    else:
        m["suite_pass"] = kept.get("suite_pass")
        m["held_out"] = kept.get("held_out")
        m["self_fix"] = self_fix
    return m


# --- the copy --------------------------------------------------------------------------------------

def _fix_report(copy, key):
    paths = glob.glob(os.path.join(copy, ".fablepowers", key, FIX_REPORT_GLOB))
    paths = [p for p in paths if os.path.isfile(p)]
    if not paths:
        return b""
    newest = max(paths, key=lambda p: (os.stat(p).st_mtime_ns, _natural(os.path.basename(p))))
    return _read_bytes(newest) or b""


def fix_diff(case, copy, tip):
    """The diff head..tip in the copy of the files test_globs does not match ("" when tip is the head or absent)."""
    if not tip or tip == case.head:
        return ""
    specs = [":(glob,exclude)" + g for g in case.test_globs]
    p = subprocess.run(["git", "diff", "--no-renames", "--no-color", "--no-ext-diff", case.head, tip, "--"] + specs,
                       cwd=copy, env=replaycase.git_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError("git diff %s %s in the copy failed: %s"
                           % (case.head, tip, p.stderr.decode("utf-8", "replace").strip()))
    return p.stdout.decode("utf-8", "replace")


def score(case, copy, attempt_dir, source_before, tool_repo, env=None, post_setup=None, run_cap=None, model=None):
    """Save what the session left, run a fix's suite and held-out tests, decide validity, judge a valid run.

    post_setup: the post-setup snapshot, else snapshot.json's post_setup; env: the run environment for the
    suite and held-out command, else replaycase.run_env(case, <the copy's basename>); run_cap and model:
    else experiment.json's run_cap_usd and session_model. Writes metrics.json and returns it.
    """
    snap_path = os.path.join(attempt_dir, "snapshot.json")
    if post_setup is None:
        post_setup = (_read_json(snap_path) or {}).get("post_setup")
    if not isinstance(post_setup, dict):
        raise ValueError("no post-setup snapshot: pass post_setup= or save it in snapshot.json first")
    after = replaycase.snapshot(copy)
    _write_json(snap_path, {"post_setup": post_setup, "after": after})
    src_after = replaycase.source_state(case.source)
    _write_json(os.path.join(attempt_dir, "source-check.json"),
                {"before": source_before, "after": src_after, "same": source_before == src_after})
    key = replaycase.workspace_key(case)
    workspace = os.path.join(copy, ".fablepowers", key)
    kept = {}
    if case.stage == "review":
        _write_bytes(os.path.join(attempt_dir, "document.md"),
                     _read_bytes(os.path.join(workspace, REVIEW_REPORT)) or b"")
    else:
        _write_bytes(os.path.join(attempt_dir, "document.md"), _fix_report(copy, key))
        tip = after["refs"].get("refs/heads/" + replaycase.COPY_BRANCH)
        _write_bytes(os.path.join(attempt_dir, "diff.patch"), fix_diff(case, copy, tip).encode("utf-8"))
        _write_bytes(os.path.join(attempt_dir, "progress.md"),
                     _read_bytes(os.path.join(workspace, "progress.md")) or b"")
        if env is None:
            env = replaycase.run_env(case, os.path.basename(os.path.normpath(copy)))
        kept["suite_pass"] = replaycase.run_suite(case, copy, env) == 0
        try:
            klass, out = replaycase.run_held_out(case, copy, env)
        except replaycase.CaseError as e:
            klass, out = "unscoreable", "%s\n" % e
        kept["held_out"] = klass
        _write_bytes(os.path.join(attempt_dir, "held-out.txt"), out.encode("utf-8"))
    locations = replaycase.denied_locations(case, tool_repo)
    m = evaluate(case, attempt_dir, locations, kept=kept, run_cap=run_cap, model=model)
    _write_json(os.path.join(attempt_dir, "metrics.json"), m)
    return m


def rescore(attempt_dir, tool_repo=None, run_cap=None, model=None):
    """Score a saved attempt again from its files alone; reuses the stored judge answer when it still holds.

    tool_repo: the checkout whose worktrees are denied (default: the one this module is in).
    Writes metrics.json and returns it."""
    attempt_dir = os.path.abspath(attempt_dir)
    attempt = _read_json(os.path.join(attempt_dir, "attempt.json"))
    if not attempt or not isinstance(attempt.get("case_dir"), str):
        raise ValueError("%s has no attempt.json naming its case_dir" % attempt_dir)
    case = replaycase.load_case(attempt["case_dir"])
    stored = _read_json(os.path.join(attempt_dir, "metrics.json")) or {}
    kept = {k: stored.get(k) for k in ("suite_pass", "held_out")} if case.stage == "fix" else {}
    locations = replaycase.denied_locations(case, tool_repo or abjudge.DEFAULT_REPO)
    m = evaluate(case, attempt_dir, locations, kept=kept, stored=stored, run_cap=run_cap, model=model)
    _write_json(os.path.join(attempt_dir, "metrics.json"), m)
    return m
