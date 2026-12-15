"""The real-project replay's report tables and its privacy check.

Stdlib only, Python 3.8+.

report(results_dir, out) reads a replay results directory alone:
<results>/experiment.json, and each attempt's attempt.json and metrics.json at
<results>/<case id>/baseline/s<slot>-a<attempt>/. It writes the settings line,
the stage's table and a footer to the stream `out` and returns an exit status
(0, or 2 when the directory holds no readable experiment.json). It prints no
path, no case_dir, and nothing from a judge's quotes or a review's
untracked_left: only ids, labels, counts, digests and costs.

A row counts the case's attempts that are not superseded. Review: `runs` is
the valid runs whose judging did not fail; an item's `k/n` counts its yes
answers among those runs; the reading follows the spec's bands for five runs
(4-5 usually caught, 2-3 sometimes caught, 0-1 consistently missed) and for
three (3, 1-2, 0), and is `-` for any other count. Catch rates pool every
item of every valid judged run. Fix: every valid run is counted, a run whose
judging failed counting its item as unjudged. Spend is every attempt's
recorded cost_usd, superseded and invalid ones included, an attempt with no
recorded cost charged at the worst case of one run (run cap plus three judge
calls of $0.30). The footer also counts the attempts held because their source
changed that await a ruling, and those an `owner` ruling restored (made valid
again; superseded ones included in both); a restored attempt is otherwise
counted as any valid run.
It counts too the attempts whose source-check.json attributes a source
difference to the owner (a wrapped run of a label whose isolation was proved:
such a run stands), and the attempts whose metrics.json says teardown_failed
(superseded ones included), and the settings line shows `wrap` (on, off, or `-` when
experiment.json predates the wrapper). An attempt whose attempt.json is not `finished` and that has no
ruling (a crash or a signal ended the driver before its last source comparison; `run` refuses to go on
from it) is left out of every count, superseded or not, its cost alone counting in spend, and is counted
in a footer line of its own, "Attempts never finished, awaiting a ruling".
The footer counts too the attempts, not superseded, whose metrics.json records credential_mentions above
0 (tool calls that named a credential location: recorded, not voided); a metrics.json that predates the
field counts as 0.

privacy_check(denylist, base, also, repo, out) matches every term of the
denylist (each non-empty line not starting with `#`, a literal string,
case-insensitively) against the added lines of `git diff <base>...HEAD`, the
messages of the commits `<base>..HEAD`, and each file in `also`. Each hit is
printed as its file (or commit) and line number with the denylist line that
matched, never the term or the line's text. Every path the diff leaves in place
(added, modified, renamed to; renames not followed, deleted paths skipped) is
matched too: a path hit prints the path's position in that list of changed
paths (`diff changed path N`), never the path, and an added line in a file
whose path matches is named by the same position. Returns 1 on any hit, 0 on none,
2 when the denylist is missing or holds no term, an `also` file cannot be
read, or git fails.
"""
import json
import os
import re
import subprocess

JUDGE_CALL_WORST_USD = 0.30
JUDGE_CALLS_WORST = 3

READING_USUAL = "usually caught"
READING_SOME = "sometimes caught"
READING_MISSED = "consistently missed"
NO_READING = "-"

ATTEMPT_DIR = re.compile(r"^s([0-9]+)-a([0-9]+)$")


class ReportError(Exception):
    pass


def reading(k, n):
    """The spec's band for k catches in n valid judged runs; `-` when n is neither 5 nor 3."""
    if n == 5:
        if k >= 4:
            return READING_USUAL
        if k >= 2:
            return READING_SOME
        return READING_MISSED
    if n == 3:
        if k == 3:
            return READING_USUAL
        if k >= 1:
            return READING_SOME
        return READING_MISSED
    return NO_READING


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _attempts(results_dir, case_id):
    """[(slot, attempt, attempt.json or {}, metrics.json or None, source-check.json or {})] for one case, in
    slot order."""
    base = os.path.join(results_dir, case_id, "baseline")
    try:
        names = os.listdir(base)
    except OSError:
        return []
    found = []
    for name in names:
        m = ATTEMPT_DIR.match(name)
        d = os.path.join(base, name)
        if not m or not os.path.isdir(d):
            continue
        att = _read_json(os.path.join(d, "attempt.json"))
        met = _read_json(os.path.join(d, "metrics.json"))
        chk = _read_json(os.path.join(d, "source-check.json"))
        found.append((int(m.group(1)), int(m.group(2)), att if isinstance(att, dict) else {},
                      met if isinstance(met, dict) else None, chk if isinstance(chk, dict) else {}))
    found.sort(key=lambda t: (t[0], t[1]))
    return found


def _money(x):
    return "$%.2f" % x


def _mean_cost(runs):
    costs = [m.get("cost_usd") for m in runs if isinstance(m.get("cost_usd"), (int, float))]
    return _money(sum(costs) / len(costs)) if costs else _money(0)


def _rate(k, n):
    return "%d/%d (%s)" % (k, n, ("%d%%" % round(100.0 * k / n)) if n else "-")


def _table(out, header, rows):
    widths = [max(len(str(r[i])) for r in [header] + rows) for i in range(len(header))]
    for r in [header] + rows:
        out.write("  ".join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip() + "\n")


def _settings_line(exp):
    sizing = exp.get("sizing")
    if isinstance(sizing, dict):
        dropped = sizing.get("dropped") or []
        size = "fixed at %s runs, %d case(s) dropped" % (sizing.get("runs"), len(dropped))
    else:
        size = "not fixed"
    caps = "cap %s, run cap %s" % tuple(
        _money(exp[k]) if isinstance(exp.get(k), (int, float)) else "-" for k in ("cap_usd", "run_cap_usd"))
    wrap = {True: "on", False: "off"}.get(exp.get("wrap"), "-")
    return ("Settings: stage %s; runs %s; %s; base %s; plugin sha256 %s; Claude Code %s; session model %s; sizing %s; "
            "wrap %s\n"
            % (exp.get("stage"), exp.get("runs"), caps, exp.get("base_sha"), exp.get("plugin_sha256"),
               exp.get("claude_version"), exp.get("session_model"), size, wrap))


def report(results_dir, out):
    """Print the stage's report for one results directory to `out`; return an exit status."""
    exp = _read_json(os.path.join(results_dir, "experiment.json"))
    if not isinstance(exp, dict):
        out.write("report: no readable experiment.json in the results directory\n")
        return 2
    stage = exp.get("stage")
    cases = exp.get("cases") if isinstance(exp.get("cases"), dict) else {}
    sizing = exp.get("sizing") if isinstance(exp.get("sizing"), dict) else {}
    sized_out = set(sizing.get("dropped") or [])
    run_cap = exp.get("run_cap_usd") if isinstance(exp.get("run_cap_usd"), (int, float)) else 0.0
    worst = run_cap + JUDGE_CALLS_WORST * JUDGE_CALL_WORST_USD

    out.write(_settings_line(exp))
    superseded = 0
    awaiting = restored = attributed = torn = 0
    credential = 0
    invalid = {}
    judge_failed = 0
    unscored = 0
    unfinished = 0
    spend = 0.0
    dropped = []
    rows = []
    label_k = {}
    label_n = {}
    for cid in sorted(cases):
        info = cases[cid] if isinstance(cases[cid], dict) else {}
        label = info.get("label", "?")
        live = []
        for _slot, _att_no, att, met, chk in _attempts(results_dir, cid):
            cost = met.get("cost_usd") if met else None
            spend += cost if isinstance(cost, (int, float)) else worst
            if att and att.get("finished") is not True and not (met and "ruling" in met):
                # never finished (a crash or a signal ended the driver before its last source comparison) and not
                # ruled on: `run` refuses to go on from it, so it is in no count but its own (and spend)
                unfinished += 1
                continue
            if chk.get("attributed") == "owner":
                attributed += 1
            if met and met.get("teardown_failed") is True:
                torn += 1
            if met and isinstance(met.get("held"), dict):
                ruling = met.get("ruling")
                if not isinstance(ruling, dict):
                    awaiting += 1
                elif ruling.get("source_change") == "owner" and met.get("valid") is True:
                    restored += 1  # an owner ruling that left the attempt invalid (scoring-error) restored nothing
            if att.get("superseded"):
                superseded += 1
                continue
            mentions = met.get("credential_mentions") if met else None
            if isinstance(mentions, int) and not isinstance(mentions, bool) and mentions > 0:
                credential += 1  # an older metrics.json, without the field, counts as 0
            if met is None:
                unscored += 1
                continue
            if not met.get("valid"):
                reason = met.get("invalid_reason") or "unknown"
                invalid[reason] = invalid.get(reason, 0) + 1
                continue
            if met.get("judge_failed"):
                judge_failed += 1
            live.append(met)
        if info.get("dropped") or cid in sized_out:
            dropped.append(cid)
            continue
        marks = []
        if info.get("suite_narrowed"):
            marks.append("narrowed-suite")
        if info.get("sandbox_mode") == "off":
            marks.append("sandbox-off")
        marks = ",".join(marks) or "-"
        if stage == "fix":
            held = {"pass": 0, "fail": 0, "unscoreable": 0}
            addr = {"yes": 0, "no": 0, "unjudged": 0}
            suite = self_fix = 0
            for m in live:
                suite += 1 if m.get("suite_pass") else 0
                self_fix += 1 if m.get("self_fix") else 0
                if m.get("held_out") in held:
                    held[m["held_out"]] += 1
                items = m.get("items") if isinstance(m.get("items"), dict) else {}
                for it in items.values():
                    a = it.get("answer") if isinstance(it, dict) else None
                    a = a if a in ("yes", "no") else "unjudged"
                    addr[a] += 1
            rows.append([cid, label, len(live), suite, "%d/%d/%d" % (held["pass"], held["fail"], held["unscoreable"]),
                         "%d/%d/%d" % (addr["yes"], addr["no"], addr["unjudged"]), self_fix, _mean_cost(live), marks])
        else:
            judged = [m for m in live if not m.get("judge_failed")]
            n = len(judged)
            ids = []
            for m in judged:
                for iid in (m.get("items") or {}):
                    if iid not in ids:
                        ids.append(iid)
            ids.sort()
            catches, readings = [], []
            for iid in ids:
                k = sum(1 for m in judged if ((m.get("items") or {}).get(iid) or {}).get("answer") == "yes")
                catches.append("%s %d/%d" % (iid, k, n))
                readings.append(reading(k, n))
                label_k[label] = label_k.get(label, 0) + k
                label_n[label] = label_n.get(label, 0) + n
            if not ids:
                label_n.setdefault(label, 0)
                label_k.setdefault(label, 0)
            rows.append([cid, label, n, "; ".join(catches) or "0/0", "; ".join(readings) or NO_READING,
                         _mean_cost(judged), marks])

    if stage == "fix":
        out.write("\nFix rounds (held-out pass/fail/unscoreable; addresses yes/no/unjudged):\n")
        _table(out, ["case", "label", "valid runs", "suite passes", "held-out p/f/u", "addresses y/n/u",
                     "self-fixes", "mean cost", "marks"], rows)
    else:
        out.write("\nReviews (runs: valid runs with a judging; catches per item):\n")
        _table(out, ["case", "label", "runs", "catches", "reading", "mean cost", "marks"], rows)
        out.write("\nCatch rate by label:\n")
        for label in sorted(label_n):
            out.write("  %s: %s\n" % (label, _rate(label_k[label], label_n[label])))
        out.write("Catch rate overall: %s\n" % _rate(sum(label_k.values()), sum(label_n.values())))
    out.write("Total spend: %s\n" % _money(spend))
    out.write("\nSuperseded attempts: %d\n" % superseded)
    if invalid:
        out.write("Invalid attempts: %d (%s)\n" % (sum(invalid.values()),
                                                   ", ".join("%s %d" % (r, invalid[r]) for r in sorted(invalid))))
    else:
        out.write("Invalid attempts: 0\n")
    if unscored:
        out.write("Attempts with no metrics: %d\n" % unscored)
    out.write("Runs whose judging failed: %d\n" % judge_failed)
    out.write("Attempts whose tool calls named a credential location (recorded, not voided): %d\n" % credential)
    out.write("Held attempts awaiting a ruling (source changed): %d\n" % awaiting)
    out.write("Attempts restored by an owner ruling: %d\n" % restored)
    out.write("Runs with a source difference attributed to the owner (wrapped, isolation proved): %d\n"
              % attributed)
    out.write("Attempts whose teardown failed (what setup started may have been left running): %d\n" % torn)
    out.write("Dropped cases: %d%s\n" % (len(dropped), (" (%s)" % ", ".join(dropped)) if dropped else ""))
    out.write("Attempts never finished, awaiting a ruling (left out of every count above but spend): %d\n"
              % unfinished)
    return 0


# ---------------------------------------------------------------------------
# The privacy check


def _terms(denylist):
    """[(denylist line number, term casefolded)], or None when the file cannot be read."""
    try:
        with open(denylist, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    terms = []
    for no, line in enumerate(text.splitlines(), 1):
        t = line.strip()
        if t and not t.startswith("#"):
            terms.append((no, t.casefold()))
    return terms


def _git(repo, *args):
    r = subprocess.run(["git", "-C", repo, "-c", "core.quotePath=false"] + list(args), stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise ReportError("git %s failed (exit %d)" % (args[0], r.returncode))
    return r.stdout.decode("utf-8", errors="replace")


def _added_lines(repo, base):
    """Yield (file, line number in the new file, text) for every added line of base...HEAD."""
    text = _git(repo, "diff", "--no-color", "--no-ext-diff", "--no-renames", "--unified=0", "--text",
                "%s...HEAD" % base, "--")
    path, new_no, in_hunk = None, 0, False
    hunk = re.compile(r"^@@ -[0-9,]+ \+([0-9]+)(?:,[0-9]+)? @@")
    for line in text.split("\n"):
        if line.startswith("diff --git "):
            path, in_hunk = None, False
            continue
        if not in_hunk:
            if line.startswith("+++ "):
                p = line[4:]
                path = p[2:] if p.startswith("b/") else p
            m = hunk.match(line)
            if m:
                in_hunk, new_no = True, int(m.group(1))
            continue
        m = hunk.match(line)
        if m:
            new_no = int(m.group(1))
        elif line.startswith("+"):
            yield path, new_no, line[1:]
            new_no += 1
        elif line.startswith(" "):
            new_no += 1


def _changed_paths(repo, base):
    """The paths base...HEAD leaves in place (added, modified, renamed to), in diff order.

    Renames are not followed, so a rename is its old name deleted and its new name added;
    deleted paths are left out, since the branch removes them.
    """
    text = _git(repo, "diff", "--no-color", "--no-ext-diff", "--no-renames", "--name-only", "-z",
                "--diff-filter=d", "%s...HEAD" % base, "--")
    return [p for p in text.split("\0") if p]


def _commit_lines(repo, base):
    """Yield (short sha, message line number, text) for every message line of base..HEAD."""
    text = _git(repo, "log", "-z", "--format=%h%n%B", "%s..HEAD" % base, "--")
    for record in text.split("\0"):
        if not record.strip():
            continue
        sha, _, msg = record.partition("\n")
        for no, line in enumerate(msg.split("\n"), 1):
            yield sha, no, line


def privacy_check(denylist, base, also, repo, out):
    """Fail (1) when a denylist term is in the branch's added lines, its messages or an `also` file."""
    terms = _terms(denylist)
    if terms is None:
        out.write("privacy-check: the denylist cannot be read\n")
        return 2
    if not terms:
        out.write("privacy-check: the denylist holds no term\n")
        return 2
    hits = []

    def matches(text):
        folded = text.casefold()
        return [term_no for term_no, term in terms if term in folded]

    def scan(where, no, text):
        for term_no in matches(text):
            hits.append("%s line %d: matches denylist line %d" % (where, no, term_no))

    try:
        position = {}
        for pos, path in enumerate(_changed_paths(repo, base), 1):
            position[path] = pos
            for term_no in matches(path):
                hits.append("diff changed path %d: matches denylist line %d" % (pos, term_no))
        for path, no, text in _added_lines(repo, base):
            if path is not None and matches(path):
                pos = position.get(path)
                where = "diff changed path %s" % (pos if pos is not None else "?")
            else:
                where = "diff %s" % path
            scan(where, no, text)
        for sha, no, text in _commit_lines(repo, base):
            scan("commit %s message" % sha, no, text)
    except ReportError as e:
        out.write("privacy-check: %s\n" % e)
        return 2
    for path in also or ():
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                body = f.read()
        except OSError:
            out.write("privacy-check: cannot read %s\n" % path)
            return 2
        for no, text in enumerate(body.splitlines(), 1):
            scan(path, no, text)
    for h in hits:
        out.write("privacy-check: %s\n" % h)
    if hits:
        out.write("privacy-check: FAILED, %d hit(s)\n" % len(hits))
        return 1
    out.write("privacy-check: passed\n")
    return 0
