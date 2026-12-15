"""Validity and scoring of one replay attempt (the real-project replay, run through tests/evals/run-replay.sh).

score(case, copy, attempt_dir, source_before, tool_repo) runs after the session, with the copy as the
session left it, and in this order: saves snapshot.json's `after`; saves source-check.json; saves
document.md (review: the review report; fix: the newest reports/integration-fix*.md, empty when none),
and for a fix diff.patch (the diff head..tip of the files test_globs does not match) and progress.md
(the workspace's ledger); for a fix runs the suite and then the held-out command, saving held-out.txt;
decides validity; and asks the judge (abjudge.judge_replay) only for a valid run. It writes
metrics.json and returns it.

The copy is the session's work and the scorer runs with the user's full file access, so every workspace
file score reads from the copy (the review report, the fix reports, progress.md) is read only when it is a
regular file reached through no symbolic link, its real path inside the copy's real path. Anything else is
treated as absent, and its path relative to the copy is recorded in metrics.json's refused_paths. So is a
held-out file replaycase.run_held_out would not write (a link at its entry or on its path): held_out is
then unscoreable.

unscored(attempt_dir, error) writes metrics.json for an attempt whose launch or scoring raised (the
driver calls it after teardown and its own source comparison): invalid with scoring-error, the error's one
line in scoring_error, or source-changed and held like any run when the source changed.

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

The source check: score saves source-check.json as before, after (replaycase.source_state) and same,
which is true unless replaycase.source_diff finds an `other` difference, with remote_refs_moved, the
remote-tracking refs that moved meanwhile (the owner's fetches; not a source change). A run whose source
changed is invalid (source-changed) and held: metrics.json gains held {"reason": "source-changed", "valid",
"invalid_reason"}, the validity it would have had with the source check left out, and a held run that would
be valid is judged, so its items are filled in. rule(attempt_dir, "owner"|"session", note) records the
operator's ruling on a held attempt (once): owner restores the held validity, session leaves it invalid;
rescore keeps a ruling and applies it again. When isolation is proved for the attempt (isolation_proved:
the session and every command the driver ran in the copy after it ran inside the wrapper, the very wrapper
whose probe passed for its label), none of them had file access to the source or the control sockets the
wrapper hides, so any difference is recorded with same false and attributed "owner", and the run is
neither invalid nor held for it (source_check_record, source_unchanged). The driver then replaces score's
record with source_check_spans', which compares the source immediately before teardown as well as after
it, and holds a difference that appears during a teardown run with the Docker sockets usable. score's git
reads in the copy, the suite and the held-out command run through the driver's wrap function when it gives
one.

A judging that fails (abjudge's cannot_answer, or three rejected answers) leaves the run valid with its
items unjudged and judge_failed true; the driver stops on it. A fix whose diff alone is over
DIFF_LIMIT characters is unjudged with no judge call, and that is not a judging failure.
"""
import datetime
import fnmatch
import glob
import hashlib
import json
import os
import re
import stat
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
HELD_REASON = "source-changed"
RULING_OWNER, RULING_SESSION = "owner", "session"
ATTRIBUTED_OWNER = "owner"

REASONS_COMMON = ("source-changed", "scoring-error", "timeout", "session-exit", "over-cap", "no-transcript",
                  "session-model", "seat-model", "outside-path")
SCORING_ERROR = "scoring-error"
NEVER_FINISHED = "never finished"  # attempt.json's teardown_failed detail that rule records for an unfinished attempt
INCOMPLETE_CHECK = "source-check-incomplete.json"
NO_METRICS = ("the attempt ended with no metrics.json (a crash or an interrupt ended it before it was scored); "
              "the source was never compared for it")
NOT_FINISHED = ("the attempt was never finished (a crash or a signal ended the driver before its final source "
                "comparison, after teardown, was written); the source was never compared for it after teardown")
REASONS = {"review": REASONS_COMMON + ("refs-or-tracked-changed", "no-report"),
           "fix": REASONS_COMMON + ("no-commit", "other-ref-moved", "no-fix-line", "status-changed")}

# A character that can continue a path segment: a denied location followed by one of these is
# another path (the copies root extends the private root as a string), not that location.
SEGMENT_CHAR = re.compile(r"[A-Za-z0-9._\-+@%~]|[^\x00-\x7f]")
# Path-like tokens: a tool-input string split at whitespace and at shell or option punctuation.
TOKEN_SPLIT = re.compile(r"[\s;|&<>()=,:`]+")
HOME_VAR = re.compile(r"^(?:\$HOME|\$\{HOME\})(?=/|$)")
GLOB_CHARS = re.compile(r"[*?\[]")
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

def isolation_proved(attempt_dir, label):
    """True when the session and every command the driver ran in its copy so far ran inside the wrapper the
    label's probe proved (what it means: none of them could reach the source by path; no more): attempt.json's
    wrapped is true, its steps (the session and every later command the driver ran in the copy: {step: wrapped})
    hold the session and are all true, and its wrapper (the wrapper program's identity) is the one the results
    directory's experiment.json recorded the label's passed wrapped probe with
    (isolation_proved[label] true and probe_wrappers[label] equal to it)."""
    attempt = _read_json(os.path.join(attempt_dir, "attempt.json")) or {}
    exp = _experiment(attempt_dir)
    proved = exp.get("isolation_proved")
    probes = exp.get("probe_wrappers")
    steps = attempt.get("steps")
    wrapper = attempt.get("wrapper")
    return (attempt.get("wrapped") is True and isinstance(proved, dict) and proved.get(label) is True
            and isinstance(steps, dict) and steps.get("session") is True
            and all(v is True for v in steps.values())
            and isinstance(wrapper, dict) and isinstance(probes, dict) and probes.get(label) == wrapper)


def source_check_record(before, after, isolated):
    """source-check.json's object for two source states. Not isolated: same unless replaycase.source_diff
    finds an `other` difference. Isolated (the session could not reach the source by path): any difference,
    remote refs included, makes same false with attributed "owner", which does not make the run invalid."""
    diff = replaycase.source_diff(before, after)
    check = {"before": before, "after": after, "same": not diff["other"], "remote_refs_moved": diff["remote_refs"]}
    if isolated:
        check["same"] = not diff["other"] and not diff["remote_refs"]
        if not check["same"]:
            check["attributed"] = ATTRIBUTED_OWNER
    return check


def source_check_spans(before, pre, after, isolated, teardown_isolated, mid=None):
    """source-check.json's object for an attempt whose source was compared immediately before teardown (pre) as
    well as after teardown and the copy's removal (after). Two comparisons, each recorded under spans:

    to_teardown, before to pre (and to mid, scoring's own comparison, when given): a difference is attributed to
    the owner when isolated (the attempt's isolation proved for every step run so far, replayscore's
    isolation_proved before teardown), else held, as source_check_record decides;
    teardown, pre (else mid, else before) to after: a difference is attributed only when teardown_isolated
    (isolated, and teardown ran wrapped with the Docker sockets masked), else held: a teardown that kept the
    Docker sockets could have reached the source through the daemon, whatever the proof.

    Each span holds other and remote_refs (replaycase.source_diff's), attributable, and attributed "owner" or
    held true when it found a difference that counts. same is true when no span did; attributed "owner" is set
    when some span did and none is held; remote_refs_moved is every remote-tracking ref that moved. pre None
    (the source could not be read before teardown) leaves to_teardown to mid alone."""
    first = [s for s in (mid, pre) if s is not None]
    other1, refs1 = [], []
    for state in first:
        d = replaycase.source_diff(before, state)
        other1 += [x for x in d["other"] if x not in other1]
        refs1 += [x for x in d["remote_refs"] if x not in refs1]
    start = pre if pre is not None else (mid if mid is not None else before)
    d2 = replaycase.source_diff(start, after)

    def span(other, refs, attributable):
        sp = {"other": list(other), "remote_refs": list(refs), "attributable": bool(attributable)}
        if other or (attributable and refs):
            if attributable:
                sp["attributed"] = ATTRIBUTED_OWNER
            else:
                sp["held"] = True
        return sp

    spans = {"to_teardown": span(other1, refs1, isolated),
             "teardown": span(d2["other"], d2["remote_refs"], teardown_isolated)}
    counted = [sp for sp in spans.values() if "held" in sp or "attributed" in sp]
    check = {"before": before, "pre_teardown": pre, "after": after, "same": not counted,
             "remote_refs_moved": sorted(set(refs1) | set(d2["remote_refs"])), "spans": spans}
    if counted and not any(sp.get("held") for sp in counted):
        check["attributed"] = ATTRIBUTED_OWNER
    return check


def held_differences(check):
    """The differences a source-check.json object holds the run for, a teardown span's marked so."""
    spans = check.get("spans") if isinstance(check, dict) and isinstance(check.get("spans"), dict) else {}
    out = []
    for name, suffix in (("to_teardown", ""), ("teardown", " (during teardown)")):
        sp = spans.get(name) if isinstance(spans.get(name), dict) else {}
        if sp.get("held"):
            out += [str(x) + suffix for x in sp.get("other") or []]
    return out


def source_unchanged(check):
    """True when a source-check.json object does not make the run source-changed."""
    return isinstance(check, dict) and (check.get("same") is True or check.get("attributed") == ATTRIBUTED_OWNER)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


# The input fields holding the text a file-writing tool puts into a file, by exact tool name. Prose in a
# written file is not an access, so outside_hits leaves these out; every other field is searched.
WRITTEN_TEXT = {"Write": ("content",), "Edit": ("old_string", "new_string"),
                "MultiEdit": ("old_string", "new_string"), "NotebookEdit": ("new_source",)}


def _searched_input(name, inp):
    """A tool call's input without the text it writes into a file (WRITTEN_TEXT; a MultiEdit's edits too)."""
    fields = WRITTEN_TEXT.get(name)
    if not fields or not isinstance(inp, dict):
        return inp
    out = {k: v for k, v in inp.items() if k not in fields}
    if name == "MultiEdit" and isinstance(out.get("edits"), list):
        out["edits"] = [{k: v for k, v in e.items() if k not in fields} if isinstance(e, dict) else e
                        for e in out["edits"]]
    return out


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


def _tokens(s, copy):
    """The path-like tokens of s, absolute and normalised: $HOME, ${HOME} and a leading ~ expanded, a relative
    token with a .. segment made absolute against copy, then os.path.normpath. Quotes inside a token are
    dropped (shell concatenation: "$HOME"/x is $HOME/x); a relative token with no .. segment is left out."""
    home = os.environ.get("HOME")
    out = []
    for raw in TOKEN_SPLIT.split(s):
        t = raw.replace('"', "").replace("'", "")
        if not t:
            continue
        if home:
            t = HOME_VAR.sub(lambda _m: home.rstrip("/") or "/", t, count=1)
            if t == "~" or t.startswith("~/"):
                t = home + t[1:]
        if not t.startswith("/"):
            if copy is None or ".." not in t.split("/"):
                continue
            t = os.path.join(copy, t)
        out.append(os.path.normpath(t))
    return out


def _segments(path):
    return [p for p in path.split("/") if p]


def _reaches(token, location):
    """True when token (absolute, normalised; a segment may be a glob) equals location or lies under it."""
    t, loc = _segments(token), _segments(location)
    if len(t) < len(loc):
        return False
    for ts, ls in zip(t, loc):
        if GLOB_CHARS.search(ts):
            if not fnmatch.fnmatchcase(ls, ts):
                return False
        elif ts != ls:
            return False
    return True


def _layout_copy(attempt_dir):
    """Where the results layout puts an attempt's copy: CR/<basename of results>/<case id>-<sN-aN>/."""
    a = os.path.abspath(attempt_dir)
    case_dir = os.path.dirname(os.path.dirname(a))
    results = os.path.dirname(case_dir)
    return os.path.join(replaycase.roots().copies, os.path.basename(results),
                        "%s-%s" % (os.path.basename(case_dir), os.path.basename(a)))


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


def outside_hits(attempt_dir, locations, copy=None):
    """Every tool-call input string, in session.jsonl and each subagent transcript, holding a denied location.

    This check is a backup to the session's sandbox, not the barrier: it reads what the tool inputs say, so
    it cannot see a path a command computes at run time (a variable other than HOME, a cd followed by a
    relative path, command substitution, a script's own string handling).

    A location matches literally, as an absolute path or in its ~/ form, when the match ends the string or
    is followed by / or by a character that cannot continue a path segment. Each string is also split into
    path-like tokens that are normalised before matching: $HOME, ${HOME} and a leading ~ expanded, a relative
    token with a .. segment made absolute against the copy's path (copy, else where the results layout puts
    the attempt's copy), and os.path.normpath applied (doubled slashes and dot segments collapse). A token
    is a hit when it equals a location or lies under it, segment by segment, a glob segment matching the
    location's segment by fnmatch. A plain relative token is not resolved: it stays inside the copy.
    The copies root and the plugin export are not hits although their paths extend the private root's as
    strings. Tool results are not searched, nor is the text a file-writing tool puts into a file (WRITTEN_TEXT:
    prose in a written file is not an access); a written file's path is searched, and so is every other
    tool's input, a shell here-document included. A script the session writes and then runs is therefore
    not seen, like any path computed at run time. Returns [{"transcript", "tool", "location"}], one per
    (call, location).
    """
    hits = []
    for name, call, found in _call_hits(attempt_dir, locations, copy):
        hits.extend({"transcript": name, "tool": call.name, "location": loc} for loc in found)
    return hits


def _call_hits(attempt_dir, locations, copy=None):
    """(transcript name, call, [locations its searched input names]) for every tool call of every transcript,
    by outside_hits' matching."""
    forms = [(loc, f) for loc in locations for f in _forms(loc)]
    if copy is None:
        copy = _layout_copy(attempt_dir)
    copy = os.path.normpath(os.path.abspath(copy))
    for name, path in _transcripts(attempt_dir):
        for call in ec.parse_calls(path):
            found = []
            for s in _strings(_searched_input(call.name, call.input)):
                tokens = None
                for loc, f in forms:
                    if loc in found:
                        continue
                    if _contains(s, f):
                        found.append(loc)
                        continue
                    if tokens is None:
                        tokens = _tokens(s, copy)
                    if any(_reaches(t, loc) for t in tokens):
                        found.append(loc)
            yield name, call, found


def without_credentials(locations):
    """The denied locations other than replaycase.credential_locations(): the ones outside-path is decided
    over. A credential location holds nothing that could change a result; it is denied for safety (the deny
    rules, the wrapper's masks, the probe), and voiding a run that named one protects no credential."""
    creds = set(os.path.normpath(p) for p in replaycase.credential_locations())
    return [loc for loc in locations if os.path.normpath(loc) not in creds]


def credential_mentions(attempt_dir, copy=None):
    """The number of tool calls, in session.jsonl and every subagent transcript, whose searched input names a
    credential location (replaycase.credential_locations()), by outside_hits' matching (WRITTEN_TEXT left out).
    Recorded in metrics.json; it voids nothing."""
    creds = replaycase.credential_locations()
    if not creds:
        return 0
    return sum(1 for _name, _call, found in _call_hits(attempt_dir, creds, copy) if found)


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


def _invalid_reason(case, attempt_dir, locations, measures, run_cap, model, copy=None, source_check=True,
                    scoring_error=None):
    """(invalid_reason or None, untracked_left, self_fix); source_check=False leaves the source check out;
    scoring_error: why scoring could not complete (the run is then invalid, scoring-error)."""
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
        ("source-changed", source_check and not source_unchanged(src)),
        (SCORING_ERROR, scoring_error is not None),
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
        ("outside-path", bool(outside_hits(attempt_dir, without_credentials(locations), copy=copy))),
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


def evaluate(case, attempt_dir, locations, kept=None, stored=None, run_cap=None, model=None, copy=None):
    """The metrics object for an attempt whose files are saved; asks the judge only for a valid run.

    kept: the measures that needed the copy (refused_paths; a fix's suite_pass, held_out) and scoring_error,
    the one-line reason scoring could not complete (the run is then invalid, scoring-error); stored: an
    earlier metrics.json, whose judge answer is reused when its pins and document sha256 match the current
    ones; copy: the copy's path for outside_hits (else where the results layout puts it)."""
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
    error = kept.get("scoring_error") if isinstance(kept.get("scoring_error"), str) else None
    reason, untracked, self_fix = _invalid_reason(case, attempt_dir, locations, meas, run_cap, model, copy,
                                                  scoring_error=error)
    held = None
    judged_reason = reason
    if reason == HELD_REASON:
        judged_reason, untracked, self_fix = _invalid_reason(case, attempt_dir, locations, meas, run_cap, model,
                                                             copy, source_check=False, scoring_error=error)
        held = {"reason": HELD_REASON, "valid": judged_reason is None, "invalid_reason": judged_reason}
    ids = _items(case)
    document, diff = judged_document(case.stage, attempt_dir)
    doc_sha = _sha256(document)
    items_path = os.path.join(case.dir, "items.json")
    judge_cost = _number(stored.get("judge_cost_usd")) or 0.0
    judge_calls = _count(stored.get("judge_calls")) or 0
    items, judge_failed, pins = _unjudged(case.stage, ids), False, None
    if judged_reason is None:  # a held run that would be valid is judged too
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
        "refused_paths": sorted(p for p in (kept.get("refused_paths") if isinstance(kept.get("refused_paths"), list)
                                            else []) if isinstance(p, str)),
        "credential_mentions": credential_mentions(attempt_dir, copy=copy),
    }
    if case.stage == "review":
        m["untracked_left"] = untracked
    else:
        m["suite_pass"] = kept.get("suite_pass")
        m["held_out"] = kept.get("held_out")
        m["self_fix"] = self_fix
    # whether the attempt's teardown failed (attempt.json's teardown_failed, which the driver writes after
    # teardown, and into metrics.json then): recorded, it gates nothing
    m["teardown_failed"] = isinstance(attempt.get("teardown_failed"), dict)
    if error is not None:
        m["scoring_error"] = error
    if held is not None:
        m["held"] = held
    ruling = stored.get("ruling")
    if isinstance(ruling, dict):
        m["ruling"] = ruling
        if held is not None and ruling.get("source_change") == RULING_OWNER:
            m["valid"], m["invalid_reason"] = held["valid"], held["invalid_reason"]
    return m


# --- the copy --------------------------------------------------------------------------------------

def _inside(copy, path):
    """True when path is a regular file reached through no link: its real path is copy's real path joined
    with path's place under copy (a link anywhere below copy, to a target inside or out, breaks that)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    rel = os.path.relpath(os.path.abspath(path), os.path.abspath(copy))
    if rel == os.curdir or rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return False
    return os.path.realpath(path) == os.path.join(os.path.realpath(copy), rel)


def _read_copy_file(copy, path, refused):
    """The bytes of a workspace file in the copy, or None when it is absent; a file that exists but is a
    link, sits under a link, or is not a regular file is refused: its path relative to the copy is added to
    refused and None is returned. Read with O_NOFOLLOW, so a link swapped in after the check is refused too."""
    if not os.path.lexists(path):
        return None
    rel = os.path.relpath(os.path.abspath(path), os.path.abspath(copy))
    if not _inside(copy, path):
        refused.append(rel)
        return None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        refused.append(rel)
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            refused.append(rel)
            return None
        return f.read()


def _fix_report(copy, key, refused):
    """The newest reports/integration-fix*.md that is a regular file inside the copy (b"" when none); the
    others that exist but are refused go to refused."""
    paths = []
    for p in glob.glob(os.path.join(copy, ".fablepowers", key, FIX_REPORT_GLOB)):
        if _inside(copy, p):
            paths.append(p)
        elif os.path.lexists(p):
            refused.append(os.path.relpath(os.path.abspath(p), os.path.abspath(copy)))
    while paths:
        newest = max(paths, key=lambda p: (os.lstat(p).st_mtime_ns, _natural(os.path.basename(p))))
        data = _read_copy_file(copy, newest, refused)
        if data is not None:
            return data
        paths.remove(newest)
    return b""


def fix_diff(case, copy, tip, wrap=None):
    """The diff head..tip in the copy of the files test_globs does not match ("" when tip is the head or absent).

    wrap: a function giving the argv to run instead (the wrapper's command around it)."""
    if not tip or tip == case.head:
        return ""
    specs = [":(glob,exclude)" + g for g in case.test_globs]
    argv = [replaycase.tool("git"), "diff", "--no-renames", "--no-color", "--no-ext-diff", case.head, tip,
            "--"] + specs
    if wrap is not None:
        argv = wrap(argv)
    p = subprocess.run(argv, cwd=copy, env=replaycase.git_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError("git diff %s %s in the copy failed: %s"
                           % (case.head, tip, p.stderr.decode("utf-8", "replace").strip()))
    return p.stdout.decode("utf-8", "replace")


def score(case, copy, attempt_dir, source_before, tool_repo, env=None, post_setup=None, run_cap=None, model=None,
          wrap=None):
    """Save what the session left, run a fix's suite and held-out tests, decide validity, judge a valid run.

    post_setup: the post-setup snapshot, else snapshot.json's post_setup; env: the run environment for the
    suite and held-out command, else replaycase.run_env(case, <the copy's basename>); run_cap and model:
    else experiment.json's run_cap_usd and session_model; wrap: a function of a step's name ("git" for the git
    reads in the copy, "suite", "held_out") giving that step's argv function (the driver's: it runs the step
    inside the wrapper and records it in attempt.json's steps), None to run them as they are. Writes
    metrics.json and returns it.
    """
    def step(name):
        return wrap(name) if wrap is not None else None

    snap_path = os.path.join(attempt_dir, "snapshot.json")
    if post_setup is None:
        post_setup = (_read_json(snap_path) or {}).get("post_setup")
    if not isinstance(post_setup, dict):
        raise ValueError("no post-setup snapshot: pass post_setup= or save it in snapshot.json first")
    after = replaycase.snapshot(copy, wrap=step("git"))
    _write_json(snap_path, {"post_setup": post_setup, "after": after})
    src_after = replaycase.source_state(case.source)
    _write_json(os.path.join(attempt_dir, "source-check.json"),
                source_check_record(source_before, src_after, isolation_proved(attempt_dir, case.label)))
    key = replaycase.workspace_key(case)
    workspace = os.path.join(copy, ".fablepowers", key)
    refused = []
    kept = {"refused_paths": refused}
    if case.stage == "review":
        _write_bytes(os.path.join(attempt_dir, "document.md"),
                     _read_copy_file(copy, os.path.join(workspace, REVIEW_REPORT), refused) or b"")
    else:
        _write_bytes(os.path.join(attempt_dir, "document.md"), _fix_report(copy, key, refused))
        tip = after["refs"].get("refs/heads/" + replaycase.COPY_BRANCH)
        _write_bytes(os.path.join(attempt_dir, "diff.patch"),
                     fix_diff(case, copy, tip, wrap=step("git")).encode("utf-8"))
        _write_bytes(os.path.join(attempt_dir, "progress.md"),
                     _read_copy_file(copy, os.path.join(workspace, "progress.md"), refused) or b"")
        if env is None:
            env = replaycase.run_env(case, os.path.basename(os.path.normpath(copy)))
        kept["suite_pass"] = replaycase.run_suite(case, copy, env, wrap=step("suite")) == 0
        try:
            klass, out = replaycase.run_held_out(case, copy, env, wrap=step("held_out"))
        except replaycase.HeldOutRefused as e:
            klass, out = "unscoreable", "%s\n" % e
            refused.append(e.path)
        except replaycase.CaseError as e:
            klass, out = "unscoreable", "%s\n" % e
        kept["held_out"] = klass
        _write_bytes(os.path.join(attempt_dir, "held-out.txt"), out.encode("utf-8"))
    locations = replaycase.denied_locations(case, tool_repo)
    kept["refused_paths"] = sorted(set(refused))
    m = evaluate(case, attempt_dir, locations, kept=kept, run_cap=run_cap, model=model, copy=copy)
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
    keys = ("refused_paths", "suite_pass", "held_out") if case.stage == "fix" else ("refused_paths",)
    kept = {k: stored.get(k) for k in keys + ("scoring_error",)}
    locations = replaycase.denied_locations(case, tool_repo or abjudge.DEFAULT_REPO)
    m = evaluate(case, attempt_dir, locations, kept=kept, stored=stored, run_cap=run_cap, model=model)
    _write_json(os.path.join(attempt_dir, "metrics.json"), m)
    return m


def one_line(error):
    """An exception (or a text) as one line: its type when it says nothing, else its words."""
    if isinstance(error, BaseException):
        text = str(error).strip()
        if isinstance(error, KeyboardInterrupt):
            text = "interrupted (KeyboardInterrupt)" + (": " + text if text else "")
        elif not text:
            text = type(error).__name__
        elif not isinstance(error, replaycase.CaseError):
            text = "%s: %s" % (type(error).__name__, text)
    else:
        text = str(error)
    return " ".join(text.split())


def unscored(attempt_dir, error, tool_repo=None, copy=None, run_cap=None, model=None, stored=None):
    """metrics.json for an attempt whose scoring could not complete, from the files it has: invalid with
    scoring-error and scoring_error, the one-line error (or source-changed and held, as any run, when
    source-check.json does not say same). Writes metrics.json and returns it. When even that cannot be
    decided (the case does not load), a minimal metrics.json says so."""
    attempt_dir = os.path.abspath(attempt_dir)
    text = one_line(error)
    stored = stored if stored is not None else (_read_json(os.path.join(attempt_dir, "metrics.json")) or {})
    try:
        attempt = _read_json(os.path.join(attempt_dir, "attempt.json")) or {}
        case = replaycase.load_case(attempt["case_dir"])
        locations = replaycase.denied_locations(case, tool_repo or abjudge.DEFAULT_REPO)
        kept = {"refused_paths": stored.get("refused_paths") or [], "scoring_error": text}
        if case.stage == "fix":
            kept.update(suite_pass=stored.get("suite_pass"), held_out=stored.get("held_out"))
        m = evaluate(case, attempt_dir, locations, kept=kept, stored=stored, run_cap=run_cap, model=model,
                     copy=copy)
    except Exception as e:  # the fallback: what is known, still invalid
        src = _read_json(os.path.join(attempt_dir, "source-check.json")) or {}
        changed = not source_unchanged(src)
        m = {"valid": False, "invalid_reason": HELD_REASON if changed else SCORING_ERROR, "judge_failed": False,
             "items": {}, "cost_usd": None, "session_cost_usd": None, "judge_cost_usd": 0.0, "judge_calls": 0,
             "refused_paths": [], "scoring_error": "%s; metrics from what was saved also failed: %s"
             % (text, one_line(e))}
        if changed:
            m["held"] = {"reason": HELD_REASON, "valid": False, "invalid_reason": SCORING_ERROR}
        att = _read_json(os.path.join(attempt_dir, "attempt.json")) or {}
        m["teardown_failed"] = isinstance(att.get("teardown_failed"), dict)
        try:
            m["credential_mentions"] = credential_mentions(attempt_dir, copy=copy)
        except Exception:  # noqa: BLE001  (what cannot be counted is left out, as in an older metrics.json)
            pass
        if isinstance(stored.get("ruling"), dict):
            m["ruling"] = stored["ruling"]
            if changed and stored["ruling"].get("source_change") == RULING_OWNER:
                m["valid"], m["invalid_reason"] = False, SCORING_ERROR
    _write_json(os.path.join(attempt_dir, "metrics.json"), m)
    return m


class RulingRefused(Exception):
    """A ruling that cannot be given; the message says why."""


def rule(attempt_dir, source_change, note, at=None, tool_repo=None):
    """Record the operator's ruling on a held attempt (one whose source changed during its run), or on an
    attempt a crash left with attempt.json and no metrics.json (its source was never compared).

    An attempt whose attempt.json is not `finished` has its teardown recorded as failed (attempt.json's
    teardown_failed, detail NEVER_FINISHED, unless a failure is recorded already), so metrics.json's
    teardown_failed is true: the driver ended before its teardown was known to have finished.
    source_change "owner" (the change was the owner's own activity) restores the held validity (valid and
    invalid_reason from `held`); "session" leaves the attempt invalid. Either way metrics.json gains
    ruling {"source_change", "note", "time"} and keeps `held`. An attempt with no metrics.json is first given
    one by unscored() (scoring-error, and held: a source-check.json that scoring wrote before teardown is
    renamed INCOMPLETE_CHECK, so no comparison stands for the attempt), so "owner" (I have checked the source
    myself and it is as it should be) leaves it invalid with scoring-error. Refused for an
    attempt that is not held, one already ruled on, a directory with no attempt.json, or an empty note. An attempt
    whose attempt.json is not `finished` (the driver ended after scoring and before its final source comparison)
    is treated as one with no metrics.json: unscored() again from its files (its stored metrics kept as what was
    stored), source-check.json renamed INCOMPLETE_CHECK. Writes metrics.json and returns it."""
    if source_change not in (RULING_OWNER, RULING_SESSION):
        raise RulingRefused("--source-change is owner or session, not %r" % (source_change,))
    if not isinstance(note, str) or not note.strip():
        raise RulingRefused("a ruling needs a --note saying what the change was")
    path = os.path.join(attempt_dir, "metrics.json")
    m = _read_json(path)
    attempt = _read_json(os.path.join(attempt_dir, "attempt.json"))
    check = os.path.join(attempt_dir, "source-check.json")
    if (isinstance(attempt, dict) and attempt.get("finished") is not True
            and not (isinstance(m, dict) and "ruling" in m) and not isinstance(attempt.get("teardown_failed"), dict)):
        # the driver ended before teardown was known to have finished: what setup started may still run
        attempt["teardown_failed"] = {"exit": None, "timed_out": False, "detail": NEVER_FINISHED}
        _write_json(os.path.join(attempt_dir, "attempt.json"), attempt)
    if not isinstance(m, dict):
        if not os.path.isfile(path) and isinstance(attempt, dict):
            if os.path.lexists(check):  # scoring's comparison, before teardown: not the last word on the source
                os.replace(check, os.path.join(attempt_dir, INCOMPLETE_CHECK))
            m = unscored(attempt_dir, NO_METRICS, tool_repo=tool_repo, stored={})
        else:
            raise RulingRefused("%s has no metrics.json" % attempt_dir)
    elif isinstance(attempt, dict) and attempt.get("finished") is not True and "ruling" not in m:
        # scored, but the driver ended before the final comparison: what source-check.json holds is not it
        if os.path.lexists(check):
            os.replace(check, os.path.join(attempt_dir, INCOMPLETE_CHECK))
        m = unscored(attempt_dir, NOT_FINISHED, tool_repo=tool_repo, stored=m)
    if "ruling" in m:
        r = m["ruling"] if isinstance(m["ruling"], dict) else {}
        raise RulingRefused("%s was already ruled on (%s, at %s); a ruling is not given twice"
                            % (attempt_dir, r.get("source_change"), r.get("time")))
    held = m.get("held")
    if not isinstance(held, dict) or held.get("reason") != HELD_REASON:
        raise RulingRefused("%s is not held (its source did not change during the run); there is nothing to rule on"
                            % attempt_dir)
    m["ruling"] = {"source_change": source_change, "note": note,
                   "time": at or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if source_change == RULING_OWNER:
        m["valid"], m["invalid_reason"] = held.get("valid") is True, held.get("invalid_reason")
    _write_json(path, m)
    return m


def awaiting_ruling(metrics):
    """True when an attempt's metrics are held and carry no ruling."""
    return (isinstance(metrics, dict) and isinstance(metrics.get("held"), dict) and "ruling" not in metrics)
