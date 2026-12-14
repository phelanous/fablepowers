"""The implementer A/B experiment driver (run through tests/evals/run-ab.sh).

    python3 -I tests/evals/lib/abdriver.py <results-dir> [--dry-run] [--max-runs N] [--base <ref>]
        [--seat-model {sonnet,haiku,opus}] [--candidate-seat <file>] [--runs N] [--cap USD] [--reserve USD]

Builds two arms beside the results directory (<results>-arms/baseline and
<results>-arms/candidate): plain exports of the base commit with no git
metadata and without its top-level tests/ and docs/ (a session loads neither,
and both hold the answers), the candidate with this checkout's
agents/implementer.md, or the file --candidate-seat names. That candidate must
be the base commit's seat plus added lines only. With --seat-model, both arms'
seat files get their frontmatter model: line replaced by that alias and
nothing else changed. The first start keeps a copy of the candidate seat text,
as given, in the results directory (candidate-seat.md), pins its sha256 and the
baseline tree's digest (as built) in experiment.json, and records the settings
there (seat_model, runs, cap_usd, reserve_usd, candidate_seat); a resume uses
the recorded settings and refuses a flag that gives another value. An arm that
exists must match the pins, and a missing arm is rebuilt, the candidate from
the stored copy whatever this checkout's seat now says. It then runs every
owed cell (slots 1 to --runs, default 3) through tests/evals/run-eval.sh in the
fixed run order, one at a time, from the neutral working directory /, with an
environment it builds from an allow-list (nothing else of the caller's), while
the recorded cost leaves room for one more capped run under the limit
(--cap minus --reserve, default $45 minus $3). Earlier attempts are read from
the results directory, so the same command resumes an interrupted experiment.
The driver never launches the comparison, and the only arms it removes are
ones it built in the same call when that call is refused. It prints the
comparison command at the end, and the clean-up command for the arms once no
run is owed or none can fit the budget any more.

Env: CLAUDE_BIN (default claude); AB_RUNNER (the runner script, default this
checkout's tests/evals/run-eval.sh; the tests stub it); AB_PASS_ENV (a
comma-separated list of further variable names handed to the runner; not
EVAL_*). The runner gets PATH, HOME, USER, LOGNAME, SHELL, LANG, LC_*, TERM,
TMPDIR, TZ, CLAUDE_CONFIG_DIR, CLAUDE_BIN, FABLEPOWERS_PYTHON,
FABLEPOWERS_BASH, the AB_PASS_ENV names and its seven EVAL_* labels. The
driver's own git calls drop the caller's git location variables. --repo points
the driver at another checkout (the tests use temporary repositories).

Exit status: 0 on a normal stop (done, --max-runs reached, or the budget
reached, which prints INCOMPLETE), 1 on a refusal, 2 on a usage error.
"""
import argparse
import hashlib
import io
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))

FIXTURES = ("ab-reuse", "ab-stdlib", "ab-scope", "ab-control")
ARMS = ("baseline", "candidate")
MAX_ATTEMPTS = 2
RUN_CAP_USD = Fraction(2)
SEAT_MODELS = ("sonnet", "haiku", "opus")
# The settings experiment.json records, and the value each has when a flag and the record are silent.
DEFAULTS = {"seat_model": None, "runs": 3, "cap_usd": Fraction(45), "reserve_usd": Fraction(3),
            "candidate_seat": None}
FLAGS = {"seat_model": "--seat-model", "runs": "--runs", "cap_usd": "--cap", "reserve_usd": "--reserve",
         "candidate_seat": "--candidate-seat"}
# The runner's environment: these names when the caller has them, the AB_PASS_ENV names, the EVAL_* labels.
ALLOWED_ENV = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR", "TZ",
               "CLAUDE_CONFIG_DIR", "CLAUDE_BIN", "FABLEPOWERS_PYTHON", "FABLEPOWERS_BASH")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# A top-level frontmatter key model:, at the start of its line.
MODEL_LINE_RE = re.compile(rb"^model[ \t]*:")
SEAT = "agents/implementer.md"
# The stored copy of the candidate seat, beside experiment.json; recorded there as seat_copy.
SEAT_COPY = "candidate-seat.md"
# Top-level entries an arm must not hold: git metadata, and the tests and docs that
# carry the fixtures' hidden checks and references and describe each trap.
LEFT_OUT = (".git", "tests", "docs")
PINS = ("seat_sha256", "baseline_tree_sha256")
ATTEMPT_RE = re.compile(r"^s[0-9]+-a[0-9]+$")


class Refused(Exception):
    """The driver will not go on; the message says why."""


class UsageError(Exception):
    """The command line asks for something the driver does not take (exit status 2)."""


_GIT_LOCAL_VARS = None


def git_env(extra_drop=()):
    """The caller's environment without the variables that point git at another repository."""
    global _GIT_LOCAL_VARS
    if _GIT_LOCAL_VARS is None:
        p = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        if p.returncode != 0:
            raise Refused("git rev-parse --local-env-vars failed: %s" % p.stderr.strip())
        _GIT_LOCAL_VARS = frozenset(p.stdout.split()) | {"GIT_NAMESPACE"}
    drop = _GIT_LOCAL_VARS | set(extra_drop)
    return {k: v for k, v in os.environ.items() if k not in drop}


def git(args, cwd, env=None):
    p = subprocess.run(["git"] + list(args), cwd=cwd, env=git_env() if env is None else env,
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def git_ok(args, cwd, what):
    rc, out, err = git(args, cwd)
    if rc != 0:
        raise Refused("%s failed: git %s: %s" % (what, " ".join(args), err or out))
    return out


def money(x):
    return "$%.2f" % float(x)


# --- where results may live ---------------------------------------------------------------

def nearest_existing(path):
    p = path
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def check_outside_work_trees(path):
    """Refuse unless the nearest existing ancestor of path is outside every git work tree."""
    anc = nearest_existing(path)
    if os.path.exists(path) and not os.path.isdir(path):
        raise Refused("%s exists and is not a directory" % path)
    if not os.path.isdir(anc):
        anc = os.path.dirname(anc)
    env = git_env(("GIT_CEILING_DIRECTORIES",))
    rc, out, err = git(["rev-parse", "--is-inside-work-tree", "--is-inside-git-dir"], anc, env=env)
    if rc != 0:
        if "not a git repository" in err:
            return
        raise Refused("cannot tell whether %s is inside a git work tree: %s" % (path, err))
    if "true" in out.split():
        raise Refused("%s is inside a git repository (checked at %s); results hold transcripts, "
                      "put them outside every work tree" % (path, anc))


# --- attempts, schedule and cost ----------------------------------------------------------

def read_attempt(d):
    """(valid, cost) of one attempt directory; an unusable metrics file is invalid at the run cap."""
    try:
        with open(os.path.join(d, "metrics.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return False, RUN_CAP_USD
    if not isinstance(m, dict) or "valid" not in m:
        return False, RUN_CAP_USD
    c = m.get("cost_usd")
    if isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c):
        cost = Fraction(repr(c))
    else:
        cost = RUN_CAP_USD
    return m["valid"] is True, cost


def attempt_dir(results, fixture, arm, slot, attempt):
    return os.path.join(results, fixture, arm, "s%d-a%d" % (slot, attempt))


def spent(results):
    total = Fraction(0)
    for fixture in FIXTURES:
        for arm in ARMS:
            base = os.path.join(results, fixture, arm)
            try:
                names = sorted(os.listdir(base))
            except OSError:
                continue
            for name in names:
                d = os.path.join(base, name)
                if ATTEMPT_RE.match(name) and os.path.isdir(d):
                    total += read_attempt(d)[1]
    return total


def run_order(runs):
    """(fixture, arm, slot) in the contract's order, over slots 1 to runs."""
    for slot in range(1, runs + 1):
        for i, fixture in enumerate(FIXTURES):
            arms = ARMS if (slot + i) % 2 == 0 else ARMS[::-1]
            for arm in arms:
                yield fixture, arm, slot


def owed_attempt(results, fixture, arm, slot):
    """The attempt number this slot is owed, 0 when done, or None when exhausted."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        d = attempt_dir(results, fixture, arm, slot, attempt)
        if not os.path.isdir(d):
            return attempt
        if read_attempt(d)[0]:
            return 0
    return None


def owed_runs(results, runs):
    """(fixture, arm, slot, attempt) of every run owed, in the run order."""
    out = []
    for fixture, arm, slot in run_order(runs):
        attempt = owed_attempt(results, fixture, arm, slot)
        if attempt:
            out.append((fixture, arm, slot, attempt))
    return out


def budget_allows(results, limit):
    return spent(results) + RUN_CAP_USD <= limit


def runs_that_fit(results, limit):
    """How many more runs fit under the limit if each costs its cap."""
    room = limit - spent(results)
    return max(0, math.floor(room / RUN_CAP_USD))


def say_budget_stop(results, limit):
    print("INCOMPLETE for budget: %s spent; one more run at its %s cap would pass %s"
          % (money(spent(results)), money(RUN_CAP_USD), money(limit)))


# --- arms ---------------------------------------------------------------------------------

def tree_entries(root):
    """{relative path: (kind, payload)} over everything under root, .git entries included."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        for n in list(dirnames):
            p = os.path.join(dirpath, n)
            rel = os.path.normpath(os.path.join(rel_dir, n))
            if os.path.islink(p):
                out[rel] = ("link", os.readlink(p))
                dirnames.remove(n)
            else:
                out[rel] = ("dir", None)
        for n in filenames:
            p = os.path.join(dirpath, n)
            rel = os.path.normpath(os.path.join(rel_dir, n))
            if os.path.islink(p):
                out[rel] = ("link", os.readlink(p))
            else:
                with open(p, "rb") as f:
                    out[rel] = ("file", f.read())
    return out


def entries_digest(entries):
    """sha256 over every path, its kind and its contents, in path order."""
    h = hashlib.sha256()
    for rel in sorted(entries):
        kind, payload = entries[rel]
        data = payload if isinstance(payload, bytes) else (payload or "").encode("utf-8", "surrogateescape")
        name = rel.replace(os.sep, "/").encode("utf-8", "surrogateescape")
        h.update(b"%d:%s\0%s\0%d:" % (len(name), name, kind.encode("ascii"), len(data)))
        h.update(data)
    return h.hexdigest()


def tree_digest(root):
    return entries_digest(tree_entries(root))


def sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def differing(a, b):
    return sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p))


def check_arms(baseline, candidate):
    """Problems with the two arm directories; empty when only the seat file differs."""
    problems = []
    a, b = tree_entries(baseline), tree_entries(candidate)
    diff = differing(a, b)
    others = [p for p in diff if p != SEAT]
    if others:
        problems.append("the arms differ outside %s: %s" % (SEAT, ", ".join(others)))
    if SEAT not in diff:
        problems.append("%s does not differ between the arms" % SEAT)
    for name, root in (("baseline", baseline), ("candidate", candidate)):
        for top in LEFT_OUT:
            if os.path.lexists(os.path.join(root, top)):
                problems.append("the %s arm holds %s" % (name, top))
    return problems


def export_base(repo, base, dest):
    """Unpack `git archive <base>` into dest, a new directory, leaving out LEFT_OUT."""
    p = subprocess.run(["git", "archive", "--format=tar", base], cwd=repo, env=git_env(),
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise Refused("exporting the base %s failed: %s" % (base, p.stderr.decode("utf-8", "replace").strip()))
    os.makedirs(dest)
    with tarfile.open(fileobj=io.BytesIO(p.stdout), mode="r:") as tar:
        for m in tar.getmembers():
            parts = [x for x in m.name.split("/") if x not in ("", ".")]
            if not parts or parts[0] in LEFT_OUT:
                continue
            if m.name.startswith("/") or ".." in parts:
                raise Refused("the export of %s holds an unsafe path %r" % (base, m.name))
            target = os.path.join(dest, *parts)
            if m.isdir():
                os.makedirs(target, exist_ok=True)
            elif m.issym():
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.symlink(m.linkname, target)
            elif m.isfile():
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as f:
                    shutil.copyfileobj(tar.extractfile(m), f)
                os.chmod(target, 0o755 if m.mode & 0o111 else 0o644)
            # Anything else (the global pax header holding the commit id) is not a file.


def remove_tree(path):
    if os.path.lexists(path):
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)


def read_seat(path):
    """The seat file's bytes; refuses when it cannot be read."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise Refused("cannot read %s, which the candidate arm takes its seat from: %s" % (path, e))


def base_seat(repo, base):
    """The base commit's seat file, bytes."""
    p = subprocess.run(["git", "show", "%s:%s" % (base, SEAT)], cwd=repo, env=git_env(),
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise Refused("cannot read the base's %s: %s" % (SEAT, p.stderr.decode("utf-8", "replace").strip()))
    return p.stdout


# --- the seat model and the candidate text --------------------------------------------------

def model_line_index(text, what):
    """(lines, index) of the one model: line in text's frontmatter, the first block between --- lines."""
    lines = text.splitlines(True)
    found = []
    if lines and lines[0].rstrip(b"\r\n") == b"---":
        for i in range(1, len(lines)):
            if lines[i].rstrip(b"\r\n") == b"---":
                found = [j for j in range(1, i) if MODEL_LINE_RE.match(lines[j])]
                break
    if len(found) != 1:
        raise Refused("%s has %s model: line in its frontmatter, so a seat model cannot be set on it"
                      % (what, "no" if not found else "more than one"))
    return lines, found[0]


def with_model(text, seat_model, what="the seat"):
    """text with its frontmatter model: line made `model: <seat_model>`; text itself when none is set."""
    if seat_model is None:
        return text
    lines, i = model_line_index(text, what)
    body = lines[i].rstrip(b"\r\n")
    lines[i] = b"model: " + seat_model.encode("ascii") + lines[i][len(body):]
    return b"".join(lines)


def fits_base(base_text, text, seat_model):
    """Whether text is a candidate check_candidate takes against base_text."""
    try:
        check_candidate(base_text, text, seat_model)
    except Refused:
        return False
    return True


def older_text_hint(repo, base_text, seat_model, named):
    """Where the text for this base is, when the file named is written on another version of the seat.

    Looks through this repository's history of the named file (newest first) for a version that is
    the base's seat plus added lines, and names the command that prints it."""
    stored = "name that experiment's stored %s" % SEAT_COPY
    rc, top, _ = git(["rev-parse", "--show-toplevel"], repo) if repo is not None else (1, "", "")
    rel = None
    if rc == 0 and top:
        rel = os.path.relpath(os.path.realpath(named), os.path.realpath(top))
        if rel == os.pardir or rel.startswith(os.pardir + os.sep):
            rel = None
    if rel is None:
        return "for an older --base, %s" % stored
    rel = rel.replace(os.sep, "/")
    rc, out, _ = git(["log", "--full-history", "--format=%H", "-n", "500", "HEAD", "--", rel], top)
    seen = set()
    for commit in (out.split() if rc == 0 else []):
        rc, blob, _ = git(["rev-parse", "--verify", "-q", "%s:%s" % (commit, rel)], top)
        if rc != 0 or blob in seen:
            continue
        seen.add(blob)
        p = subprocess.run(["git", "cat-file", "blob", blob], cwd=top, env=git_env(),
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if p.returncode == 0 and fits_base(base_text, p.stdout, seat_model):
            short = git_ok(["rev-parse", "--short", commit], top, "naming the commit")
            return ("the version committed at %s is this base's seat plus added lines: save the output "
                    "of `git -C %s show %s` to a file and name that file with --candidate-seat, or %s"
                    % (short, shlex.quote(top), shlex.quote("%s:%s" % (short, rel)), stored))
    return ("no version of %s in this repository's history is this base's seat plus added lines, so %s"
            % (rel, stored))


def check_candidate(base_text, cand_text, seat_model, named=None, repo=None):
    """Refuse a candidate that is not the base seat plus added lines (model lines aside under a seat model).

    named is the file --candidate-seat gave, None when the flag was not given; repo, when given, is
    searched for a version of that file the base takes."""
    base_lines, cand_lines = base_text.splitlines(True), cand_text.splitlines(True)
    if seat_model is not None:
        base_lines, i = model_line_index(base_text, "the base's " + SEAT)
        del base_lines[i]
        cand_lines, i = model_line_index(cand_text, "the candidate seat")
        del cand_lines[i]
    rest = iter(cand_lines)
    missing = [n for n, line in enumerate(base_lines, 1) if not any(c == line for c in rest)]
    if missing:
        hint = ""
        if named is not None:
            # A committed candidate file tracks the current seat, so an older --base needs the text
            # its experiment ran: that results directory's stored copy, or a version in the history
            # that the base takes (which may postdate the base: the file need not exist there).
            hint = ("; %s may be written on another version of the seat: %s"
                    % (named, older_text_hint(repo, base_text, seat_model, named)))
        raise Refused("the candidate seat is not the base's %s plus added lines: its line %d (%r) is "
                      "not found in order in the candidate%s"
                      % (SEAT, missing[0], base_lines[missing[0] - 1].decode("utf-8", "replace"), hint))
    if len(cand_lines) <= len(base_lines):
        if named is not None:
            raise Refused("the candidate seat does not differ from the base's %s by any added line: "
                          "%s, the file --candidate-seat names, adds nothing to the base seat" % (SEAT, named))
        raise Refused("the candidate seat does not differ from the base's %s by any added line; name "
                      "the candidate with --candidate-seat <file> (the default is this checkout's %s)"
                      % (SEAT, SEAT))


# --- arms (continued) -----------------------------------------------------------------------

def export_arm(repo, base, dest, seat_model, seat_text=None):
    """An arm's tree in dest: the base's export, its seat seat_text (default its own) with the seat model."""
    export_base(repo, base, dest)
    seat = os.path.join(dest, SEAT)
    if seat_text is None and seat_model is not None:
        seat_text = read_seat(seat)
    if seat_text is not None:
        with open(seat, "wb") as f:
            f.write(with_model(seat_text, seat_model))


def build_arm(repo, path, base, seat_model, seat_text=None):
    """Export the base to path (the candidate with seat_text, bytes, as its seat), all or nothing."""
    partial = path + ".partial"
    remove_tree(partial)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        export_arm(repo, base, partial, seat_model, seat_text)
        os.rename(partial, path)
    finally:
        remove_tree(partial)
    print("built arm %s" % path)


def pin_problems(repo, arms, exp, seat_want):
    """How the arms differ from the pins recorded in exp; empty when they match.

    seat_want is the sha256 the candidate arm's seat must have: the stored copy with the seat model."""
    problems = []
    baseline, candidate = os.path.join(arms, "baseline"), os.path.join(arms, "candidate")
    entries = tree_entries(baseline)
    got = entries_digest(entries)
    if got != exp["baseline_tree_sha256"]:
        # Name the paths: compare with a fresh export of the recorded base, the model line applied.
        fresh = os.path.join(arms, ".verify")
        remove_tree(fresh)
        try:
            export_arm(repo, exp["base_commit"], fresh, exp.get("seat_model"))
            fresh_entries = tree_entries(fresh)
        finally:
            remove_tree(fresh)
        if entries_digest(fresh_entries) == exp["baseline_tree_sha256"]:
            what = "it differs from the recorded base at: " + ", ".join(differing(entries, fresh_entries))
        else:
            what = "a fresh export of the base does not match the recorded digest either"
        problems.append("the baseline arm's tree digest is %s, not the recorded %s; %s"
                        % (got, exp["baseline_tree_sha256"], what))
    seat = os.path.join(candidate, SEAT)
    got = sha256_file(seat) if os.path.isfile(seat) else "missing"
    if got != seat_want:
        problems.append("the candidate arm's %s has sha256 %s, not the %s"
                        % (SEAT, got, "recorded %s" % seat_want if exp.get("seat_model") is None else
                           "%s of the stored copy with model: %s" % (seat_want, exp["seat_model"])))
    return problems


def refuse_on(problems, what):
    if problems:
        raise Refused(what + ": " + "; ".join(problems))


def stored_seat(results, exp):
    """The stored candidate seat's bytes, or None for an experiment recorded before the copy."""
    if "seat_copy" not in exp:
        if exp.get("seat_model") is not None:
            raise Refused("experiment.json records a seat model but no stored candidate seat")
        return None
    if exp["seat_copy"] != SEAT_COPY:
        raise Refused("experiment.json records the seat copy as %r, not %r" % (exp["seat_copy"], SEAT_COPY))
    path = os.path.join(results, SEAT_COPY)
    try:
        with open(path, "rb") as f:
            text = f.read()
    except OSError as e:
        raise Refused("the stored candidate seat %s cannot be read: %s" % (path, e))
    got = hashlib.sha256(text).hexdigest()
    if got != exp["seat_sha256"]:
        raise Refused("the stored candidate seat %s has sha256 %s, not the recorded %s"
                      % (path, got, exp["seat_sha256"]))
    return text


def ensure_arms(repo, arms, results, exp):
    """Resume: rebuild a missing arm, then require both to match the recorded pins.

    The candidate is rebuilt from the stored seat copy; an experiment recorded before the copy
    existed rebuilds it from this checkout's seat, which must then still match the pin.
    Returns the sha256 the candidate arm's seat must have."""
    missing = [arm for arm in ARMS if not os.path.lexists(os.path.join(arms, arm))]
    seat_model = exp.get("seat_model")
    seat_text = stored_seat(results, exp)
    if seat_text is None:
        seat_want = exp["seat_sha256"]
    else:
        seat_want = hashlib.sha256(with_model(seat_text, seat_model, "the stored candidate seat")).hexdigest()
    if seat_text is None and "candidate" in missing:
        seat_source = os.path.join(repo, SEAT)
        got = sha256_file(seat_source) if os.path.isfile(seat_source) else "missing"
        if got != exp["seat_sha256"]:
            raise Refused("the candidate arm is missing and this checkout's %s has sha256 %s, not the "
                          "recorded %s; restore that seat text or start a new results directory"
                          % (SEAT, got, exp["seat_sha256"]))
        seat_text = read_seat(seat_source)
    built = []
    try:
        for arm in missing:
            path = os.path.join(arms, arm)
            build_arm(repo, path, exp["base_commit"], seat_model, seat_text if arm == "candidate" else None)
            built.append(path)
        refuse_on(pin_problems(repo, arms, exp, seat_want), "the arms do not match the experiment")
    except BaseException:
        for path in built:  # a rebuilt arm that does not match is not left behind
            remove_tree(path)
        raise
    return seat_want


def check_first_start(repo, arms, base, seat_text, seat_model, named=None):
    """The first start's read-only checks, which its dry run makes too: no arm left behind, the
    model lines, then the candidate's relation to the base seat."""
    for arm in ARMS:
        if os.path.lexists(os.path.join(arms, arm)):
            raise Refused("%s exists but no experiment.json records it; remove it to start"
                          % os.path.join(arms, arm))
    check_candidate(base_seat(repo, base), seat_text, seat_model, named, repo)


def first_arms(repo, arms, base, seat_text, seat_model, named=None):
    """First start: build both arms; on a refusal remove what this call built. Returns the pins.

    seat_text is the candidate seat as given; both arms get the seat model's line."""
    check_first_start(repo, arms, base, seat_text, seat_model, named)  # before any arm is built
    made_arms = not os.path.lexists(arms)
    baseline, candidate = os.path.join(arms, "baseline"), os.path.join(arms, "candidate")
    try:
        build_arm(repo, baseline, base, seat_model)
        build_arm(repo, candidate, base, seat_model, seat_text=seat_text)
        refuse_on(check_arms(baseline, candidate), "the arms are not clean")
        return {"seat_sha256": hashlib.sha256(seat_text).hexdigest(),
                "baseline_tree_sha256": tree_digest(baseline)}
    except BaseException:
        for p in (baseline, candidate):
            remove_tree(p)
        if made_arms and os.path.isdir(arms) and not os.listdir(arms):
            os.rmdir(arms)
        raise


# --- the run ------------------------------------------------------------------------------

def claude_version():
    binary = os.environ.get("CLAUDE_BIN") or "claude"
    try:
        p = subprocess.run([binary, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
    except OSError as e:
        raise Refused("cannot run %s --version: %s" % (binary, e))
    if p.returncode != 0 or not p.stdout.strip():
        raise Refused("%s --version failed: %s" % (binary, p.stderr.strip() or p.returncode))
    return p.stdout.strip()


def merge_base(repo, ref):
    return git_ok(["merge-base", "HEAD", ref], repo, "finding the base commit")


def load_experiment(path):
    try:
        with open(path, encoding="utf-8") as f:
            e = json.load(f)
    except (OSError, ValueError) as err:
        raise Refused("cannot read %s: %s" % (path, err))
    if not isinstance(e, dict) or not isinstance(e.get("base_commit"), str) \
            or not isinstance(e.get("claude_version"), str):
        raise Refused("%s lacks base_commit or claude_version" % path)
    return e


def write_json(path, obj):
    write_bytes(path, (json.dumps(obj, indent=2) + "\n").encode("utf-8"))


def write_bytes(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def run_env(pass_names, labels):
    """The runner's environment: the allow-list's names the caller has, the pass-through names, the labels."""
    env = {k: v for k, v in os.environ.items()
           if k in ALLOWED_ENV or k.startswith("LC_") or k in pass_names}
    env.update(labels)
    return env


def run_cell(repo, runner, results, arms, version, pass_names, fixture, arm, slot, attempt):
    out = attempt_dir(results, fixture, arm, slot, attempt)
    os.makedirs(out, exist_ok=True)
    env = run_env(pass_names, {
        "EVAL_ARM": arm, "EVAL_SLOT": str(slot), "EVAL_ATTEMPT": str(attempt), "EVAL_OUT": out,
        "EVAL_PLUGIN_DIR": os.path.join(arms, arm), "EVAL_MAX_BUDGET": "2",
        "EVAL_CLAUDE_VERSION": version,
    })
    print("run: %s %s s%d-a%d" % (fixture, arm, slot, attempt), flush=True)
    # From /, not the checkout: a working directory there would reach the session as OLDPWD.
    rc = subprocess.call(["bash", runner, fixture], cwd="/", env=env, stdin=subprocess.DEVNULL)
    valid, cost = read_attempt(out)
    print("  runner exit status %d; %s, cost %s" % (rc, "valid" if valid else "invalid", money(cost)),
          flush=True)


# --- settings -----------------------------------------------------------------------------

def as_fraction(x):
    return Fraction(x) if isinstance(x, int) else Fraction(repr(x))


def json_number(f):
    return int(f) if f.denominator == 1 else float(f)


def show(value):
    if value is None:
        return "none"
    if isinstance(value, Fraction):
        return str(json_number(value))
    return str(value)


def is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def recorded_settings(exp, path):
    """The settings experiment.json records, each absent one at its default; refuses a bad value."""
    out = {}
    for key, default in DEFAULTS.items():
        if key not in exp:
            out[key] = default
            continue
        v = exp[key]
        if key == "seat_model":
            ok = v is None or v in SEAT_MODELS
        elif key == "runs":
            ok = isinstance(v, int) and not isinstance(v, bool) and v >= 1 and v % 2 == 1
        elif key in ("cap_usd", "reserve_usd"):
            ok = is_number(v) and v >= 0
            v = as_fraction(v) if ok else v
        else:
            ok = v is None or isinstance(v, str)
        if not ok:
            raise Refused("%s records %s as %s, which this driver does not take" % (path, key, json.dumps(exp[key])))
        out[key] = v
    if out["reserve_usd"] > out["cap_usd"]:
        raise Refused("%s records a reserve_usd above its cap_usd" % path)
    return out


def settings_for(args, exp, exp_path):
    """The experiment's settings: recorded ones on a resume (a flag must agree), else the flags or defaults."""
    given = {"seat_model": args.seat_model, "runs": args.runs, "cap_usd": args.cap, "reserve_usd": args.reserve}
    if exp is None:
        settings = {k: (given[k] if given[k] is not None else DEFAULTS[k]) for k in given}
        # Absolute: a relative path recorded as given would mean nothing from another directory.
        settings["candidate_seat"] = None if args.candidate_seat is None else os.path.abspath(args.candidate_seat)
        if settings["reserve_usd"] > settings["cap_usd"]:
            raise UsageError("the reserve %s is above the cost limit %s"
                             % (money(settings["reserve_usd"]), money(settings["cap_usd"])))
        return settings
    settings = recorded_settings(exp, exp_path)
    for key, value in given.items():
        if value is not None and value != settings[key]:
            raise Refused("%s %s differs from the recorded %s %s; refusing to resume"
                          % (FLAGS[key], show(value), key, show(settings[key])))
    if args.candidate_seat is not None:
        # Accepted whatever its path when it holds the stored copy's bytes (pinned by seat_sha256).
        if not isinstance(exp.get("seat_sha256"), str):
            raise Refused("--candidate-seat %s cannot be checked: %s records no candidate seat"
                          % (args.candidate_seat, exp_path))
        got = hashlib.sha256(read_seat(args.candidate_seat)).hexdigest()
        if got != exp["seat_sha256"]:
            raise Refused("--candidate-seat %s has sha256 %s, not the recorded candidate seat's %s; "
                          "refusing to resume" % (args.candidate_seat, got, exp["seat_sha256"]))
    return settings


def say_settings(settings, exp, results):
    """The settings; on a resume (exp given) the candidate's source is the stored copy, when there is one."""
    print("settings: %s" % ("recorded in experiment.json" if exp is not None else "for a first start"))
    print("seat model: %s" % (settings["seat_model"] or "none (the seat's own pin)"))
    print("runs per cell: %d" % settings["runs"])
    print("cost limit: %s, reserve %s (runs stop before passing %s)"
          % (money(settings["cap_usd"]), money(settings["reserve_usd"]),
             money(settings["cap_usd"] - settings["reserve_usd"])))
    if exp is not None and "seat_copy" in exp:
        print("candidate seat: the stored copy %s, first taken from %s"
              % (os.path.join(results, SEAT_COPY),
                 settings["candidate_seat"] or "the checkout's %s at the first start" % SEAT))
    else:
        print("candidate seat: %s" % (settings["candidate_seat"] or "this checkout's %s" % SEAT))


# --- the driver ---------------------------------------------------------------------------

def drive(args):
    repo = os.path.abspath(args.repo)
    results = os.path.abspath(args.results).rstrip(os.sep) or os.sep
    arms = results + "-arms"
    for p in (results, arms):
        check_outside_work_trees(p)

    version = claude_version()
    exp_path = os.path.join(results, "experiment.json")
    resuming = os.path.exists(exp_path)
    if resuming:
        exp = load_experiment(exp_path)
        base = exp["base_commit"]
        if exp["claude_version"] != version:
            raise Refused("Claude Code version is %r but the experiment recorded %r; refusing to resume"
                          % (version, exp["claude_version"]))
        if args.base is not None and merge_base(repo, args.base) != base:
            raise Refused("--base %s does not give the recorded base %s; refusing to resume"
                          % (args.base, base))
        print("base commit: %s (recorded)" % base)
    else:
        exp = None
        ref = args.base if args.base is not None else "origin/main"
        base = merge_base(repo, ref)
        print("base commit: %s (merge-base of HEAD and %s)" % (base, ref))
    print("claude version: %s" % version)
    settings = settings_for(args, exp, exp_path)
    say_settings(settings, exp, results)
    runs, seat_model = settings["runs"], settings["seat_model"]
    limit = settings["cap_usd"] - settings["reserve_usd"]
    if not resuming:  # read-only, so a dry run refuses what the first start would
        seat_text = read_seat(settings["candidate_seat"] or os.path.join(repo, SEAT))
        check_first_start(repo, arms, base, seat_text, seat_model, settings["candidate_seat"])
    elif "seat_copy" in exp and all(isinstance(exp.get(k), str) for k in PINS):
        stored_seat(results, exp)  # read-only, so a dry run refuses a stored copy the resume would

    if args.dry_run:
        owed = owed_runs(results, runs)
        listed = owed if args.max_runs is None else owed[:args.max_runs]
        for fixture, arm, slot, attempt in listed:
            print("%s %s s%d-a%d" % (fixture, arm, slot, attempt))
        fit = runs_that_fit(results, limit)
        print("owed: %d run(s); %d of them fit under the cost limit if each costs its %s cap"
              % (len(owed), min(len(owed), fit), money(RUN_CAP_USD)))
        if len(listed) < len(owed):
            print("listed: the first %d (--max-runs)" % len(listed))
        if owed and fit == 0:  # the real run would stop before the next owed run
            say_budget_stop(results, limit)
        print("spent: %s" % money(spent(results)))
        return 0

    if resuming:
        lacking = [k for k in PINS if not isinstance(exp.get(k), str)]
        if lacking:
            raise Refused("%s predates the arm pins (it lacks %s), so this driver cannot check its arms; "
                          "--dry-run and ab-compare.py still read it, but a resume needs a new results "
                          "directory" % (exp_path, ", ".join(lacking)))
        seat_want = ensure_arms(repo, arms, results, exp)
    else:
        pins = first_arms(repo, arms, base, seat_text, seat_model, settings["candidate_seat"])
        seat_want = hashlib.sha256(with_model(seat_text, seat_model)).hexdigest()
        exp = {"base_commit": base, "claude_version": version,
               "cap_usd": json_number(settings["cap_usd"]), "reserve_usd": json_number(settings["reserve_usd"]),
               "run_cap_usd": int(RUN_CAP_USD)}
        exp.update(pins)
        exp["seat_copy"] = SEAT_COPY
        exp.update({"seat_model": seat_model, "runs": runs, "candidate_seat": settings["candidate_seat"]})
        os.makedirs(results, exist_ok=True)
        write_bytes(os.path.join(results, SEAT_COPY), seat_text)  # before experiment.json names it
        write_json(exp_path, exp)

    runner = os.path.abspath(os.environ.get("AB_RUNNER") or os.path.join(repo, "tests", "evals", "run-eval.sh"))
    started = 0
    stopped = False
    for fixture, arm, slot in run_order(runs):
        while not stopped:
            attempt = owed_attempt(results, fixture, arm, slot)
            if not attempt:
                if attempt is None:
                    print("exhausted: %s %s s%d has two invalid attempts" % (fixture, arm, slot))
                break
            if args.max_runs is not None and started >= args.max_runs:
                print("stopped after %d run(s) (--max-runs)" % started)
                stopped = True
                break
            if not budget_allows(results, limit):
                say_budget_stop(results, limit)
                stopped = True
                break
            refuse_on(check_arms(os.path.join(arms, "baseline"), os.path.join(arms, "candidate")),
                      "the arms are not clean")
            refuse_on(pin_problems(repo, arms, exp, seat_want), "the arms do not match the experiment")
            run_cell(repo, runner, results, arms, version, args.pass_env, fixture, arm, slot, attempt)
            started += 1
        if stopped:
            break

    print("spent: %s" % money(spent(results)))
    print("candidate arm: %s" % os.path.join(arms, "candidate"))
    print("compare: python3 -I %s %s" % (os.path.join(repo, "tests", "evals", "ab-compare.py"), results))
    # While a run is owed and could still fit, the arms are kept for the resume.
    if not owed_runs(results, runs) or not budget_allows(results, limit):
        print("clean up: rm -rf -- %s" % shlex.quote(arms))
    return 0


def odd_runs(text):
    if not re.match(r"^[0-9]+$", text) or int(text) < 1 or int(text) % 2 == 0:
        raise argparse.ArgumentTypeError("must be an odd whole number, 1 or more, not %r" % text)
    return int(text)


def usd(text):
    if not re.match(r"^[0-9]+(\.[0-9]+)?$", text):
        raise argparse.ArgumentTypeError("must be a number of dollars, 0 or more, not %r" % text)
    return Fraction(text)


def pass_env_names(value):
    """The names AB_PASS_ENV lists; a UsageError for one that is not a variable name or is EVAL_*."""
    names = [n for n in value.split(",") if n != ""]
    for n in names:
        if not NAME_RE.match(n):
            raise UsageError("AB_PASS_ENV lists %r, which is not a variable name" % n)
        if n.startswith("EVAL_"):
            raise UsageError("AB_PASS_ENV lists %s; the driver sets the EVAL_* labels itself" % n)
    return frozenset(names)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="run-ab.sh", description="Run the implementer A/B experiment.")
    ap.add_argument("results", help="results directory, outside every git work tree")
    ap.add_argument("--dry-run", action="store_true",
                    help="list the runs owed and how many fit under the cost limit; write and build nothing")
    ap.add_argument("--max-runs", type=int, metavar="N", help="start at most N runs, then stop (with --dry-run: list at most N)")
    ap.add_argument("--base", metavar="REF", help="base ref (default origin/main); merge-base with HEAD")
    ap.add_argument("--seat-model", choices=SEAT_MODELS,
                    help="the model line both arms' seat files carry (default: the seat's own)")
    ap.add_argument("--candidate-seat", metavar="FILE",
                    help="the candidate's seat text (default this checkout's %s)" % SEAT)
    ap.add_argument("--runs", type=odd_runs, metavar="N", help="valid runs per fixture and arm, odd (default 3)")
    ap.add_argument("--cap", type=usd, metavar="USD", help="the experiment's cost limit (default 45)")
    ap.add_argument("--reserve", type=usd, metavar="USD", help="the part of the limit kept back (default 3)")
    ap.add_argument("--repo", default=DEFAULT_REPO, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.max_runs is not None and args.max_runs < 0:
        ap.error("--max-runs must be 0 or more")
    if args.cap is not None and args.reserve is not None and args.reserve > args.cap:
        ap.error("--reserve must not be above --cap")
    try:
        args.pass_env = pass_env_names(os.environ.get("AB_PASS_ENV", ""))
    except UsageError as e:
        ap.error(str(e))
    try:
        return drive(args)
    except UsageError as e:
        ap.error(str(e))
    except Refused as e:
        print("run-ab: refused: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
