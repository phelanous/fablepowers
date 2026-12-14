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

Experiment kinds (--kind, recorded; default and absent from experiment.json:
implementer, everything above). The two others score a plan review
(plan-review: fixtures sr-knob, sr-task, sr-layer, sr-control) or a planning
session (planner: sp-knob, sp-task, sp-layer, sp-control):

    abdriver.py <results-dir> --kind {plan-review,planner} --candidate-dir <dir>
        --session-model <model id> [--run-cap USD] [--runs N] [--cap USD] [--reserve USD]
        [--accept-incomplete] ...

The candidate is a directory mirroring plugin paths (KIND_FILES lists the
files each kind may change); each file must be the base commit's file plus
added lines only, and the directory may hold no link and no other file. The
first start copies it to <results>/candidate/ and pins each file's sha256
(candidate_files); the candidate arm is the baseline export with those files
replaced, and before every run each must still have its pinned hash. The
session model reaches the runner as EVAL_MODEL, the run cap (default 2, at
most 3) as EVAL_MAX_BUDGET. The judge's pins (abjudge.pins, beside this file)
are recorded at the first start and must be unchanged on a resume and before
every run. A run starts only while spent + the worst case (run cap + 3 judge
calls at the judge's cap) fits under --cap minus --reserve; an attempt whose
metrics cannot be read, or whose cost_usd is null, is charged the worst case.
After a run whose metrics have judge_cannot_answer true (every judge call
rejected for a judge-level reason) the driver starts no further run: it says
so and names the run. That attempt is awaiting its judge: neither valid nor a
used-up invalid attempt. Before any run, a start judges every such attempt
again, in run order, with no session (abscope.py score on its output
directory, the fixture repository from its repo-path.txt or, when that is
gone, the files the scorer saved), each only while spent + three judge calls
at the judge's cap fits under the limit; the scorer adds the judge's cost and
calls to the stored ones. A judged attempt then counts as any other (an
invalid one owes its slot's next attempt); one whose judge still could not
answer stops the driver again, using nothing up. The cause must lie outside
the pins (the login, a passing fault, the environment apart from the CLI
version): a fix that changes a judge pin or the CLI version is refused on
resume, so that experiment cannot be continued. A slot that has used both
attempts (two invalid runs) leaves its cell short of its valid runs, so
ab-compare.py can only print INCOMPLETE: the driver then starts no further
run (nor judging) and says so, unless --accept-incomplete (this invocation
only, not recorded) is given, which says once that there is no verdict to
reach and goes on. A dry run says both before its list, lists an attempt
awaiting its judge as "judge again" and counts its worst case first.
--candidate-seat and --seat-model are not taken by these kinds; the
implementer kind takes none of --candidate-dir, --session-model, --run-cap,
--accept-incomplete.

    abdriver.py --size-from <pilot results dir> --kind K --cap USD [--run-cap USD]

prints the runs per cell an experiment of that cap can afford (5, 3 or none)
from the mean cost of the pilot's readable attempts; it starts and writes
nothing.

Env: CLAUDE_BIN (default claude); AB_RUNNER (the runner script, default this
checkout's tests/evals/run-eval.sh; the tests stub it); AB_PASS_ENV (a
comma-separated list of further variable names handed to the runner; not
EVAL_*). The runner gets PATH, HOME, USER, LOGNAME, SHELL, LANG, LC_*, TERM,
TMPDIR, TZ, CLAUDE_CONFIG_DIR, CLAUDE_BIN, FABLEPOWERS_PYTHON,
FABLEPOWERS_BASH, AB_JUDGE, the AB_PASS_ENV names and its seven EVAL_* labels
(eight with EVAL_MODEL, which only a session model sets). The driver's own git
calls drop the caller's git location variables. --repo points the driver at
another checkout (the tests use temporary repositories).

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
         "candidate_seat": "--candidate-seat", "kind": "--kind", "session_model": "--session-model",
         "run_cap_usd": "--run-cap", "candidate_dir": "--candidate-dir"}
# A model id as --session-model takes it (claude-opus-5-5, with or without a date suffix).
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@\[\]-]*$")
# The runner's environment: these names when the caller has them, the AB_PASS_ENV names, the EVAL_* labels.
ALLOWED_ENV = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR", "TZ",
               "CLAUDE_CONFIG_DIR", "CLAUDE_BIN", "FABLEPOWERS_PYTHON", "FABLEPOWERS_BASH", "AB_JUDGE")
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

# The experiment kinds: each one's fixtures, in run order (the control last), and the plugin files a
# candidate may change. ab-compare.py holds the same fixture lists.
IMPLEMENTER = "implementer"
KIND_FIXTURES = {IMPLEMENTER: FIXTURES,
                 "plan-review": ("sr-knob", "sr-task", "sr-layer", "sr-control"),
                 "planner": ("sp-knob", "sp-task", "sp-layer", "sp-control")}
KIND_FILES = {IMPLEMENTER: (SEAT,),
              "plan-review": ("agents/reviewer.md", "skills/implementation-plan/SKILL.md"),
              "planner": ("skills/implementation-plan/SKILL.md",)}
KINDS = tuple(KIND_FIXTURES)
MAX_RUN_CAP_USD = Fraction(3)  # run-eval.sh never lets a session spend more
JUDGE_CALLS = 3  # the most judge calls one run makes
# The stored copy of a candidate directory, beside experiment.json; recorded there as candidate_copy.
CANDIDATE_COPY = "candidate"
# The sizing rule: an experiment of N runs fits when (N - 1) x 1.15 x mean + worst case <= cap.
SIZING = ((5, 40), (3, 24))
SIZING_MARGIN = Fraction("1.15")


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

class Budget:
    """What one run is charged before its cost is known, and the experiment's fixtures.

    The implementer kind: the run cap ($2). The other kinds: the worst case, the run cap plus three
    judge calls at the judge's cap; judging is the worst case of judging a stopped run again (the
    three judge calls alone), None for the implementer kind, which has no judge."""

    def __init__(self, fixtures=FIXTURES, charge=RUN_CAP_USD, what="cap", judging=None):
        self.fixtures, self.charge, self.what, self.judging = fixtures, charge, what, judging


IMPLEMENTER_BUDGET = Budget()


def worst_case(run_cap, judge_cap):
    return run_cap + JUDGE_CALLS * judge_cap


def read_attempt(d, charge=RUN_CAP_USD):
    """(valid, cost) of one attempt directory; an unusable metrics file is invalid at the charge."""
    try:
        with open(os.path.join(d, "metrics.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return False, charge
    if not isinstance(m, dict) or "valid" not in m:
        return False, charge
    c = m.get("cost_usd")
    if isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c):
        cost = Fraction(repr(c))
    else:
        cost = charge
    return m["valid"] is True, cost


def attempt_dir(results, fixture, arm, slot, attempt):
    return os.path.join(results, fixture, arm, "s%d-a%d" % (slot, attempt))


def attempt_dirs(results, fixtures):
    """Every attempt directory under results for these fixtures."""
    for fixture in fixtures:
        for arm in ARMS:
            base = os.path.join(results, fixture, arm)
            try:
                names = sorted(os.listdir(base))
            except OSError:
                continue
            for name in names:
                d = os.path.join(base, name)
                if ATTEMPT_RE.match(name) and os.path.isdir(d):
                    yield d


def spent(results, budget=IMPLEMENTER_BUDGET):
    total = Fraction(0)
    for d in attempt_dirs(results, budget.fixtures):
        total += read_attempt(d, budget.charge)[1]
    return total


def run_order(runs, fixtures=FIXTURES):
    """(fixture, arm, slot) in the contract's order, over slots 1 to runs."""
    for slot in range(1, runs + 1):
        for i, fixture in enumerate(fixtures):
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


def judge_cannot_answer(d):
    """True when the attempt's metrics say its judge could not answer (judge_cannot_answer true)."""
    try:
        with open(os.path.join(d, "metrics.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(m, dict) and m.get("judge_cannot_answer") is True


def slot_state(results, fixture, arm, slot, judged=False):
    """(state, attempt) of one slot: ("owed", n) when attempt n is the next to run, ("done", None),
    ("exhausted", None) when every attempt was used, or, with judged (the kinds other than
    implementer), ("awaiting", n) when attempt n's judge could not answer: that attempt is awaiting
    its judge, neither valid nor a used-up invalid attempt. Without judged, owed_attempt's rule."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        d = attempt_dir(results, fixture, arm, slot, attempt)
        if not os.path.isdir(d):
            return "owed", attempt
        if read_attempt(d)[0]:
            return "done", None
        if judged and judge_cannot_answer(d):
            return "awaiting", attempt
    return "exhausted", None


def owed_runs(results, runs, fixtures=FIXTURES, judged=False):
    """(fixture, arm, slot, attempt) of every run owed, in the run order (with judged, an attempt
    awaiting its judge is not a run owed: see awaiting_attempts)."""
    out = []
    for fixture, arm, slot in run_order(runs, fixtures):
        if judged:
            state, attempt = slot_state(results, fixture, arm, slot, True)
            attempt = attempt if state == "owed" else 0
        else:
            attempt = owed_attempt(results, fixture, arm, slot)
        if attempt:
            out.append((fixture, arm, slot, attempt))
    return out


def awaiting_attempts(results, runs, fixtures):
    """(fixture, arm, slot, attempt) of every attempt awaiting its judge, in the run order."""
    out = []
    for fixture, arm, slot in run_order(runs, fixtures):
        state, attempt = slot_state(results, fixture, arm, slot, True)
        if state == "awaiting":
            out.append((fixture, arm, slot, attempt))
    return out


def exhausted_slots(results, runs, fixtures, judged=False):
    """(fixture, arm, slot) of every slot that has used both attempts, in the run order."""
    return [(fixture, arm, slot) for fixture, arm, slot in run_order(runs, fixtures)
            if slot_state(results, fixture, arm, slot, judged)[0] == "exhausted"]


def budget_allows(results, limit, budget=IMPLEMENTER_BUDGET, charge=None):
    return spent(results, budget) + (budget.charge if charge is None else charge) <= limit


def runs_that_fit(results, limit, budget=IMPLEMENTER_BUDGET, room=None):
    """How many more runs fit under the limit (or in room) if each costs its charge."""
    if room is None:
        room = limit - spent(results, budget)
    return max(0, math.floor(room / budget.charge))


def say_budget_stop(results, limit, budget=IMPLEMENTER_BUDGET, judging=False):
    if judging:
        print("INCOMPLETE for budget: %s spent; judging a stopped run again at its %s worst case (%d judge "
              "calls) would pass %s" % (money(spent(results, budget)), money(budget.judging), JUDGE_CALLS,
                                         money(limit)))
        return
    print("INCOMPLETE for budget: %s spent; one more run at its %s %s would pass %s"
          % (money(spent(results, budget)), money(budget.charge), budget.what, money(limit)))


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


def check_arms(baseline, candidate, paths=(SEAT,)):
    """Problems with the two arm directories; empty when they differ in exactly paths (plugin paths)."""
    problems = []
    a, b = tree_entries(baseline), tree_entries(candidate)
    diff = [p.replace(os.sep, "/") for p in differing(a, b)]
    others = [p for p in diff if p not in paths]
    if others:
        problems.append("the arms differ outside %s: %s" % (", ".join(paths), ", ".join(others)))
    for path in paths:
        if path not in diff:
            problems.append("%s does not differ between the arms" % path)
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


def missing_lines(base_lines, cand_lines):
    """Line numbers (from 1) of base_lines not found, in order, in cand_lines."""
    rest = iter(cand_lines)
    return [n for n, line in enumerate(base_lines, 1) if not any(c == line for c in rest)]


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
    missing = missing_lines(base_lines, cand_lines)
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


# --- a candidate directory (the kinds other than implementer) ------------------------------

def read_candidate_dir(cand_dir, kind):
    """{plugin path: bytes} of the files under cand_dir.

    Refuses, naming the entry: a symbolic link (wherever it points), anything that is not a
    directory or a regular file, a file the kind may not change, and a directory with no file."""
    top = os.path.abspath(cand_dir)
    if not os.path.isdir(top):
        raise Refused("--candidate-dir %s is not a directory" % top)
    real_top = os.path.realpath(top)
    allowed = KIND_FILES[kind]

    def unreadable(err):
        raise Refused("cannot read the candidate directory %s: %s" % (top, err))

    files = {}
    for dirpath, dirnames, filenames in os.walk(top, onerror=unreadable):
        for name in sorted(dirnames + filenames):
            p = os.path.join(dirpath, name)
            rel = os.path.relpath(p, top).replace(os.sep, "/")
            if os.path.islink(p):
                target = os.path.realpath(p)
                inside = os.path.commonpath([real_top, target]) == real_top
                raise Refused("the candidate directory holds a symbolic link, %s (to %s, %s the candidate "
                              "directory); a candidate is plain files only"
                              % (p, os.readlink(p), "inside" if inside else "a path that leaves"))
            if name in dirnames:
                continue
            if not os.path.isfile(p):
                raise Refused("the candidate directory holds %s, which is not a regular file" % p)
            if rel not in allowed:
                raise Refused("candidate file %s is %s, which a %s candidate may not change (allowed: %s)"
                              % (p, rel, kind, ", ".join(allowed)))
            with open(p, "rb") as f:
                files[rel] = f.read()
    if not files:
        raise Refused("the candidate directory %s holds no file" % top)
    return files


def base_file(repo, base, path):
    """The base commit's file at path, bytes, or None when the base has no file there."""
    rc, _, _ = git(["cat-file", "-e", "%s:%s" % (base, path)], repo)
    if rc != 0:
        return None
    p = subprocess.run(["git", "show", "%s:%s" % (base, path)], cwd=repo, env=git_env(),
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise Refused("cannot read the base's %s: %s" % (path, p.stderr.decode("utf-8", "replace").strip()))
    return p.stdout


def check_candidate_dir(repo, base, kind, cand_dir):
    """The candidate directory's files, {plugin path: bytes}, each checked against the base commit.

    Refuses, naming the file, what read_candidate_dir refuses, a file the base does not have, and a
    file that is not the base's file plus added lines (one adding no line included)."""
    files = read_candidate_dir(cand_dir, kind)
    top = os.path.abspath(cand_dir)
    for rel in sorted(files):
        shown = os.path.join(top, *rel.split("/"))
        base_text = base_file(repo, base, rel)
        if base_text is None:
            raise Refused("candidate file %s is %s, which does not exist at the base commit %s"
                          % (shown, rel, base))
        base_lines, cand_lines = base_text.splitlines(True), files[rel].splitlines(True)
        missing = missing_lines(base_lines, cand_lines)
        if missing:
            raise Refused("candidate file %s is not the base's %s plus added lines: its line %d (%r) is not "
                          "found in order in the candidate"
                          % (shown, rel, missing[0], base_lines[missing[0] - 1].decode("utf-8", "replace")))
        if len(cand_lines) <= len(base_lines):
            raise Refused("candidate file %s adds no line to the base's %s" % (shown, rel))
    return files


def candidate_hashes(files):
    return {rel: hashlib.sha256(files[rel]).hexdigest() for rel in sorted(files)}


def stored_candidate(results, exp):
    """The stored candidate directory's files, {plugin path: bytes}; refuses one off its recorded hash."""
    if exp.get("candidate_copy") != CANDIDATE_COPY:
        raise Refused("experiment.json records the candidate copy as %r, not %r"
                      % (exp.get("candidate_copy"), CANDIDATE_COPY))
    files = {}
    for rel, want in sorted(exp["candidate_files"].items()):
        path = os.path.join(results, CANDIDATE_COPY, *rel.split("/"))
        try:
            with open(path, "rb") as f:
                text = f.read()
        except OSError as e:
            raise Refused("the stored candidate file %s cannot be read: %s" % (path, e))
        got = hashlib.sha256(text).hexdigest()
        if got != want:
            raise Refused("the stored candidate file %s has sha256 %s, not the recorded %s" % (path, got, want))
        files[rel] = text
    return files


def write_candidate_copy(results, files):
    for rel, text in files.items():
        path = os.path.join(results, CANDIDATE_COPY, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_bytes(path, text)


# --- the judge's pins ---------------------------------------------------------------------

def judge_pins(repo, kind):
    """abjudge.pins(repo, kind), the module beside this file, as JSON would record it.

    Refuses when it cannot be computed, and when the fixtures it covers are not the kind's."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    sys.dont_write_bytecode = True  # no __pycache__ beside the module: the driver writes only results and arms
    try:
        import abjudge
    except ImportError as e:
        raise Refused("cannot load the judge module (abjudge.py beside %s): %s" % (__file__, e))
    try:
        pins = abjudge.pins(repo, kind)
    except Exception as e:  # its own error, which names the file it could not use
        raise Refused("the judge's pins cannot be computed: %s" % e)
    try:
        pins = json.loads(json.dumps(pins))
    except (TypeError, ValueError) as e:
        raise Refused("the judge's pins are not JSON: %s" % e)
    if not isinstance(pins, dict) or not is_number(pins.get("cap_usd")) or pins["cap_usd"] < 0 \
            or not isinstance(pins.get("items_sha256"), dict):
        raise Refused("the judge's pins lack a cap_usd or items_sha256: %s" % json.dumps(pins))
    covered = sorted(pins["items_sha256"])
    if covered != sorted(KIND_FIXTURES[kind]):
        raise Refused("the judge's pins cover the fixtures %s, not the %s fixtures %s"
                      % (", ".join(covered) or "none", kind, ", ".join(KIND_FIXTURES[kind])))
    return pins


def pin_differences(got, recorded):
    """The judge pin keys (items_sha256 per fixture) whose values differ between got and recorded."""
    out = []
    for key in sorted(set(got) | set(recorded)):
        a, b = got.get(key), recorded.get(key)
        if key == "items_sha256" and isinstance(a, dict) and isinstance(b, dict):
            out += ["items_sha256 of %s" % fx for fx in sorted(set(a) | set(b)) if a.get(fx) != b.get(fx)]
        elif a != b:
            out.append(key)
    return out


def check_judge_pins(repo, exp, kind):
    """Refuse when the checkout's judge pins differ from those recorded in exp."""
    diff = pin_differences(judge_pins(repo, kind), exp["judge"])
    if diff:
        raise Refused("the judge's pins in this checkout differ from the recorded ones (%s); refusing to "
                      "resume or run" % ", ".join(diff))


# --- arms (continued) -----------------------------------------------------------------------

def export_arm(repo, base, dest, seat_model, seat_text=None, files=None):
    """An arm's tree in dest: the base's export, its seat seat_text (default its own) with the seat
    model, and each of files ({plugin path: bytes}) in place of the base's."""
    export_base(repo, base, dest)
    seat = os.path.join(dest, SEAT)
    if seat_text is None and seat_model is not None:
        seat_text = read_seat(seat)
    if seat_text is not None:
        with open(seat, "wb") as f:
            f.write(with_model(seat_text, seat_model))
    for rel, text in sorted((files or {}).items()):
        with open(os.path.join(dest, *rel.split("/")), "wb") as f:
            f.write(text)


def build_arm(repo, path, base, seat_model, seat_text=None, files=None):
    """Export the base to path (the candidate with seat_text, bytes, as its seat, or with files),
    all or nothing."""
    partial = path + ".partial"
    remove_tree(partial)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        export_arm(repo, base, partial, seat_model, seat_text, files)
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
    if seat_want is None:  # a candidate directory: each of its files has its recorded hash
        for rel, want in sorted(exp["candidate_files"].items()):
            path = os.path.join(candidate, *rel.split("/"))
            got = sha256_file(path) if os.path.isfile(path) and not os.path.islink(path) else "missing"
            if got != want:
                problems.append("the candidate arm's %s has sha256 %s, not the recorded %s" % (rel, got, want))
        return problems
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


def ensure_arms_files(repo, arms, results, exp):
    """ensure_arms for a candidate directory: a missing candidate arm is rebuilt from the stored copy."""
    missing = [arm for arm in ARMS if not os.path.lexists(os.path.join(arms, arm))]
    files = stored_candidate(results, exp)
    built = []
    try:
        for arm in missing:
            path = os.path.join(arms, arm)
            build_arm(repo, path, exp["base_commit"], None, files=files if arm == "candidate" else None)
            built.append(path)
        refuse_on(pin_problems(repo, arms, exp, None), "the arms do not match the experiment")
    except BaseException:
        for path in built:
            remove_tree(path)
        raise


def check_no_arms(arms):
    for arm in ARMS:
        if os.path.lexists(os.path.join(arms, arm)):
            raise Refused("%s exists but no experiment.json records it; remove it to start"
                          % os.path.join(arms, arm))


def check_first_start(repo, arms, base, seat_text, seat_model, named=None):
    """The first start's read-only checks, which its dry run makes too: no arm left behind, the
    model lines, then the candidate's relation to the base seat."""
    check_no_arms(arms)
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


def first_arms_files(repo, arms, base, files):
    """first_arms for a candidate directory ({plugin path: bytes}). Returns the baseline's digest."""
    check_no_arms(arms)
    made_arms = not os.path.lexists(arms)
    baseline, candidate = os.path.join(arms, "baseline"), os.path.join(arms, "candidate")
    try:
        build_arm(repo, baseline, base, None)
        build_arm(repo, candidate, base, None, files=files)
        refuse_on(check_arms(baseline, candidate, tuple(sorted(files))), "the arms are not clean")
        return tree_digest(baseline)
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


def run_cell(repo, runner, results, arms, version, pass_names, fixture, arm, slot, attempt,
             run_cap=RUN_CAP_USD, session_model=None, budget=IMPLEMENTER_BUDGET):
    out = attempt_dir(results, fixture, arm, slot, attempt)
    os.makedirs(out, exist_ok=True)
    labels = {
        "EVAL_ARM": arm, "EVAL_SLOT": str(slot), "EVAL_ATTEMPT": str(attempt), "EVAL_OUT": out,
        "EVAL_PLUGIN_DIR": os.path.join(arms, arm), "EVAL_MAX_BUDGET": show(run_cap),
        "EVAL_CLAUDE_VERSION": version,
    }
    if session_model is not None:
        labels["EVAL_MODEL"] = session_model
    env = run_env(pass_names, labels)
    print("run: %s %s s%d-a%d" % (fixture, arm, slot, attempt), flush=True)
    # From /, not the checkout: a working directory there would reach the session as OLDPWD.
    rc = subprocess.call(["bash", runner, fixture], cwd="/", env=env, stdin=subprocess.DEVNULL)
    valid, cost = read_attempt(out, budget.charge)
    print("  runner exit status %d; %s, cost %s" % (rc, "valid" if valid else "invalid", money(cost)),
          flush=True)
    return out


def read_metrics(d):
    """The attempt's metrics.json as a dict, {} when it cannot be read."""
    try:
        with open(os.path.join(d, "metrics.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return {}
    return m if isinstance(m, dict) else {}


def judge_spend(m):
    """(judge cost, judge calls) a metrics dict records, zero for what it lacks."""
    c, n = m.get("judge_cost_usd"), m.get("judge_calls")
    return (Fraction(repr(c)) if is_number(c) else Fraction(0),
            n if isinstance(n, int) and not isinstance(n, bool) else 0)


def rejudge(repo, results, version, pass_names, fixture, arm, slot, attempt):
    """Judge a stopped attempt again: the scorer (abscope.py score, beside this file) on its output
    directory, which asks the judge again and adds the cost and calls to the stored ones. No session
    starts. The fixture repository is the one the attempt's repo-path.txt names; when it is gone the
    scorer decides from the files it saved. Returns the attempt's directory."""
    d = attempt_dir(results, fixture, arm, slot, attempt)
    before = judge_spend(read_metrics(d))
    try:
        with open(os.path.join(d, "repo-path.txt"), encoding="utf-8") as f:
            fixture_repo = f.read().strip()
    except OSError:
        fixture_repo = ""
    if not fixture_repo:  # not a repository: the scorer decides from the files it saved
        fixture_repo = os.path.join(d, "no-repo-path")
    # The scorer's environment as run-eval.sh gives its post step: the runner's, git's own
    # configuration left out, no bytecode beside the checkout's modules.
    env = run_env(pass_names, {"EVAL_CLAUDE_VERSION": version, "GIT_CONFIG_GLOBAL": "/dev/null",
                               "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    print("judge again: %s %s s%d-a%d (no session; judge calls only)" % (fixture, arm, slot, attempt), flush=True)
    rc = subprocess.call([sys.executable, "-I", "-B", os.path.join(HERE, "abscope.py"), "score",
                          "--repo", fixture_repo, "--out", d,
                          "--fixture", os.path.join(repo, "tests", "evals", "fixtures", fixture),
                          "--arm", arm, "--slot", str(slot), "--attempt", str(attempt)],
                         cwd="/", env=env, stdin=subprocess.DEVNULL)
    m = read_metrics(d)
    after = judge_spend(m)
    if m.get("judge_cannot_answer") is True:
        what = "the judge still could not answer"
    elif m.get("valid") is True:
        what = "valid"
    else:
        what = "invalid (%s)" % m.get("invalid_reason")
    print("  scorer exit status %d; %s; judge cost %s added (%d call(s))"
          % (rc, what, money(after[0] - before[0]), after[1] - before[1]), flush=True)
    return d


def say_judge_stop(d, dry_run=False):
    print("%s: the judge could not answer in the run %s (every call rejected for a judge-level reason)"
          % ("judge" if dry_run else "stopped", d))
    print("  the judge's rejections are in that run's judge_errors (%s)" % os.path.join(d, "metrics.json"))
    print("  the stopped run is kept and has used none of its slot's attempts: the next start judges it again"
          " before any other run, at the cost of judge calls only (at most %d at the judge's cap), and"
          " starts no session for it" % JUDGE_CALLS)
    print("  that helps only when the cause was outside what the experiment pins: the login, a passing fault,"
          " or the environment apart from the CLI version")
    print("  a fix that changes a pin (the CLI version, whichever binary PATH or CLAUDE_BIN finds; the judge's"
          " argument list, its built-in plugin list included; the rubric; an items file) is refused on resume:"
          " this experiment cannot then be continued, its completed runs stay readable with ab-compare.py,"
          " and a new experiment needs a new results directory and its own budget")
    if dry_run:
        print("  this checkout's pins match the recorded ones, so a start now judges it again as the judge is")
    else:
        print("  a --dry-run of the same command shows which it is before any money is spent")


def say_exhausted(results, slots, runs, budget, dry_run=False, accept=False):
    """An experiment that can no longer give a verdict: which slots, and what going on needs."""
    names = ", ".join("%s %s s%d" % s for s in slots)
    cells = ", ".join(sorted({"%s/%s" % s[:2] for s in slots}))
    print("%s: %s %s used both attempts (two invalid runs), so %s cannot reach its %d valid runs"
          % ("exhausted" if dry_run else "stopped", names, "has" if len(slots) == 1 else "have", cells, runs))
    print("  ab-compare.py will print INCOMPLETE for the whole experiment, whatever the remaining runs do")
    print("  spent so far: %s; the completed runs stay readable with ab-compare.py"
          % money(spent(results, budget)))
    print("  going on needs --accept-incomplete: the same command with it runs the rest, for per-fixture"
          " counts only")
    if dry_run:
        print("  --accept-incomplete: %s" % ("given, so a start now carries on with the runs below" if accept
                                             else "not given, so a start now starts no run"))


def say_accepted(slots):
    print("accept-incomplete: %s used both attempts, so this experiment has no verdict to reach; carrying on"
          " (--accept-incomplete)" % ", ".join("%s %s s%d" % s for s in slots))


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
    out.update(recorded_kind_settings(exp, path))
    return out


def recorded_kind_settings(exp, path):
    """The kind and the settings only the other kinds record; refuses a bad value."""
    def bad(key):
        return Refused("%s records %s as %s, which this driver does not take"
                       % (path, key, json.dumps(exp.get(key))))

    kind = exp.get("kind", IMPLEMENTER)
    if kind not in KINDS:
        raise bad("kind")
    if kind == IMPLEMENTER:  # run_cap_usd is recorded, always the fixed 2, and not read
        return {"kind": kind, "session_model": None, "run_cap_usd": RUN_CAP_USD, "candidate_dir": None}
    for key in ("seat_model", "candidate_seat"):
        if exp.get(key) is not None:
            raise bad(key)
    if not isinstance(exp.get("session_model"), str) or not MODEL_ID_RE.match(exp["session_model"]):
        raise bad("session_model")
    run_cap = exp.get("run_cap_usd")
    if not is_number(run_cap) or not 0 <= run_cap <= MAX_RUN_CAP_USD:
        raise bad("run_cap_usd")
    if not isinstance(exp.get("candidate_dir"), str):
        raise bad("candidate_dir")
    files = exp.get("candidate_files")
    if not isinstance(files, dict) or not files or any(
            k not in KIND_FILES[kind] or not isinstance(v, str) for k, v in files.items()):
        raise bad("candidate_files")
    judge = exp.get("judge")
    if not isinstance(judge, dict) or not is_number(judge.get("cap_usd")) or judge["cap_usd"] < 0:
        raise bad("judge")
    return {"kind": kind, "session_model": exp["session_model"], "run_cap_usd": as_fraction(run_cap),
            "candidate_dir": exp["candidate_dir"]}


def check_kind_flags(kind, args, first_start):
    """A UsageError for a flag the kind does not take, and, at a first start, one it needs and lacks."""
    if kind == IMPLEMENTER:
        for flag, value in (("--candidate-dir", args.candidate_dir), ("--session-model", args.session_model),
                            ("--run-cap", args.run_cap)):
            if value is not None:
                raise UsageError("%s is not taken by the implementer kind (only by %s)"
                                 % (flag, ", ".join(k for k in KINDS if k != IMPLEMENTER)))
        if args.accept_incomplete:
            raise UsageError("--accept-incomplete is not taken by the implementer kind (only by %s)"
                             % ", ".join(k for k in KINDS if k != IMPLEMENTER))
        return
    for flag, value in (("--candidate-seat", args.candidate_seat), ("--seat-model", args.seat_model)):
        if value is not None:
            raise UsageError("%s is not taken by the %s kind; its candidate is a directory (--candidate-dir)"
                             % (flag, kind))
    if first_start:
        for flag, value, what in (("--candidate-dir", args.candidate_dir, "<dir>"),
                                  ("--session-model", args.session_model, "<model id>")):
            if value is None:
                raise UsageError("the %s kind needs %s %s" % (kind, flag, what))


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
        kind = args.kind or IMPLEMENTER
        check_kind_flags(kind, args, True)
        settings.update({"kind": kind, "session_model": args.session_model,
                         "run_cap_usd": RUN_CAP_USD if args.run_cap is None else args.run_cap,
                         "candidate_dir": None if args.candidate_dir is None else os.path.abspath(args.candidate_dir)})
        return settings
    settings = recorded_settings(exp, exp_path)
    if args.kind is not None and args.kind != settings["kind"]:
        raise Refused("--kind %s differs from the recorded kind %s; refusing to resume" % (args.kind, settings["kind"]))
    check_kind_flags(settings["kind"], args, False)
    given.update({"session_model": args.session_model, "run_cap_usd": args.run_cap})
    for key, value in given.items():
        if value is not None and value != settings[key]:
            raise Refused("%s %s differs from the recorded %s %s; refusing to resume"
                          % (FLAGS[key], show(value), key, show(settings[key])))
    if args.candidate_dir is not None:
        # Accepted whatever its path when it holds the recorded files (pinned by candidate_files).
        got = candidate_hashes(read_candidate_dir(args.candidate_dir, settings["kind"]))
        diff = sorted(rel for rel in set(got) | set(exp["candidate_files"])
                      if got.get(rel) != exp["candidate_files"].get(rel))
        if diff:
            raise Refused("--candidate-dir %s is not the recorded candidate: it differs in %s; refusing to resume"
                          % (os.path.abspath(args.candidate_dir), ", ".join(diff)))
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


def say_settings(settings, exp, results, budget=IMPLEMENTER_BUDGET):
    """The settings; on a resume (exp given) the candidate's source is the stored copy, when there is one."""
    print("settings: %s" % ("recorded in experiment.json" if exp is not None else "for a first start"))
    if settings["kind"] != IMPLEMENTER:
        print("kind: %s" % settings["kind"])
        print("session model: %s" % settings["session_model"])
    else:
        print("seat model: %s" % (settings["seat_model"] or "none (the seat's own pin)"))
    print("runs per cell: %d" % settings["runs"])
    print("cost limit: %s, reserve %s (runs stop before passing %s)"
          % (money(settings["cap_usd"]), money(settings["reserve_usd"]),
             money(settings["cap_usd"] - settings["reserve_usd"])))
    if settings["kind"] != IMPLEMENTER:
        print("run cap: %s a session; worst case %s a run (the run cap and %d judge calls)"
              % (money(settings["run_cap_usd"]), money(budget.charge), JUDGE_CALLS))
        if exp is not None:
            print("candidate directory: the stored copy %s, first taken from %s"
                  % (os.path.join(results, CANDIDATE_COPY), settings["candidate_dir"]))
        else:
            print("candidate directory: %s" % settings["candidate_dir"])
    elif exp is not None and "seat_copy" in exp:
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
    kind = settings["kind"]
    budget = IMPLEMENTER_BUDGET
    if kind != IMPLEMENTER:
        if resuming:
            check_judge_pins(repo, exp, kind)
            judge = exp["judge"]
        else:
            judge = judge_pins(repo, kind)  # refuses fixtures that are not the kind's
        budget = Budget(KIND_FIXTURES[kind], worst_case(settings["run_cap_usd"], as_fraction(judge["cap_usd"])),
                        "worst case", worst_case(0, as_fraction(judge["cap_usd"])))
    judged = kind != IMPLEMENTER
    say_settings(settings, exp, results, budget)
    runs, seat_model = settings["runs"], settings["seat_model"]
    limit = settings["cap_usd"] - settings["reserve_usd"]
    if kind != IMPLEMENTER:  # read-only, so a dry run refuses what the start or the resume would
        if not resuming:
            check_no_arms(arms)
            files = check_candidate_dir(repo, base, kind, settings["candidate_dir"])
        else:
            stored_candidate(results, exp)
    elif not resuming:
        seat_text = read_seat(settings["candidate_seat"] or os.path.join(repo, SEAT))
        check_first_start(repo, arms, base, seat_text, seat_model, settings["candidate_seat"])
    elif "seat_copy" in exp and all(isinstance(exp.get(k), str) for k in PINS):
        stored_seat(results, exp)  # read-only, so a dry run refuses a stored copy the resume would

    if args.dry_run:
        awaiting = awaiting_attempts(results, runs, budget.fixtures) if judged else []
        if judged:
            exhausted = exhausted_slots(results, runs, budget.fixtures, True)
            if exhausted:
                say_exhausted(results, exhausted, runs, budget, dry_run=True, accept=args.accept_incomplete)
        if awaiting:
            say_judge_stop(attempt_dir(results, *awaiting[0]), dry_run=True)
        owed = owed_runs(results, runs, budget.fixtures, judged)
        listed = owed if args.max_runs is None else owed[:args.max_runs]
        for fixture, arm, slot, attempt in awaiting:
            print("judge again: %s %s s%d-a%d" % (fixture, arm, slot, attempt))
        for fixture, arm, slot, attempt in listed:
            print("%s %s s%d-a%d" % (fixture, arm, slot, attempt))
        room = limit - spent(results, budget)
        if awaiting:
            judgings_fit = min(len(awaiting), max(0, math.floor(room / budget.judging)))
            print("judge again: %d stopped run(s); %d of them fit under the cost limit if each costs its %s"
                  " worst case (%d judge calls), counted before the runs"
                  % (len(awaiting), judgings_fit, money(budget.judging), JUDGE_CALLS))
            room -= judgings_fit * budget.judging
        fit = runs_that_fit(results, limit, budget, room)
        print("owed: %d run(s); %d of them fit under the cost limit if each costs its %s %s"
              % (len(owed), min(len(owed), fit), money(budget.charge), budget.what))
        if len(listed) < len(owed):
            print("listed: the first %d (--max-runs)" % len(listed))
        if awaiting and judgings_fit == 0:  # the real start would stop before judging again
            say_budget_stop(results, limit, budget, judging=True)
        elif owed and fit == 0:  # the real run would stop before the next owed run
            say_budget_stop(results, limit, budget)
        print("spent: %s" % money(spent(results, budget)))
        return 0

    if kind != IMPLEMENTER:
        if resuming:
            if not isinstance(exp.get("baseline_tree_sha256"), str):
                raise Refused("%s lacks baseline_tree_sha256, so this driver cannot check its arms" % exp_path)
            ensure_arms_files(repo, arms, results, exp)
        else:
            baseline_digest = first_arms_files(repo, arms, base, files)
            exp = {"base_commit": base, "claude_version": version,
                   "cap_usd": json_number(settings["cap_usd"]), "reserve_usd": json_number(settings["reserve_usd"]),
                   "run_cap_usd": json_number(settings["run_cap_usd"]), "baseline_tree_sha256": baseline_digest,
                   "runs": runs, "kind": kind, "session_model": settings["session_model"],
                   "candidate_dir": settings["candidate_dir"], "candidate_copy": CANDIDATE_COPY,
                   "candidate_files": candidate_hashes(files), "judge": judge}
            os.makedirs(results, exist_ok=True)
            write_candidate_copy(results, files)  # before experiment.json names it
            write_json(exp_path, exp)
        seat_want = None
        paths = tuple(sorted(exp["candidate_files"]))
    elif resuming:
        lacking = [k for k in PINS if not isinstance(exp.get(k), str)]
        if lacking:
            raise Refused("%s predates the arm pins (it lacks %s), so this driver cannot check its arms; "
                          "--dry-run and ab-compare.py still read it, but a resume needs a new results "
                          "directory" % (exp_path, ", ".join(lacking)))
        seat_want = ensure_arms(repo, arms, results, exp)
        paths = (SEAT,)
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
        paths = (SEAT,)

    runner = os.path.abspath(os.environ.get("AB_RUNNER") or os.path.join(repo, "tests", "evals", "run-eval.sh"))
    started = 0
    stopped = False
    accepted = []  # the exhausted slots --accept-incomplete has been said to go on past

    def lost_verdict():
        """With judged: True (the stop said) when a slot has used both attempts and the flag is not
        given; with the flag, says once that there is no verdict to reach, and False."""
        slots = exhausted_slots(results, runs, budget.fixtures, True)
        if not slots:
            return False
        if not args.accept_incomplete:
            say_exhausted(results, slots, runs, budget)
            return True
        if not accepted:
            say_accepted(slots)
        accepted[:] = slots
        return False

    if judged:
        # Before any run: a slot that has used both attempts ends the spending; then every attempt
        # awaiting its judge is judged again, in the run order, with no session.
        stopped = lost_verdict()
        for fixture, arm, slot, _ in ([] if stopped else awaiting_attempts(results, runs, budget.fixtures)):
            while not stopped:
                state, attempt = slot_state(results, fixture, arm, slot, True)
                if state != "awaiting":
                    break
                if not budget_allows(results, limit, budget, budget.judging):
                    say_budget_stop(results, limit, budget, judging=True)
                    stopped = True
                    break
                check_judge_pins(repo, exp, kind)
                out = rejudge(repo, results, version, args.pass_env, fixture, arm, slot, attempt)
                if judge_cannot_answer(out):
                    say_judge_stop(out)
                    stopped = True
                    break
                stopped = lost_verdict()
            if stopped:
                break

    for fixture, arm, slot in ([] if stopped else run_order(runs, budget.fixtures)):
        while not stopped:
            if judged:
                state, attempt = slot_state(results, fixture, arm, slot, True)
                if state == "awaiting":  # not left by the judging above; stop rather than run past it
                    say_judge_stop(attempt_dir(results, fixture, arm, slot, attempt))
                    stopped = True
                    break
                if state == "exhausted" and lost_verdict():
                    stopped = True
                    break
                attempt = None if state == "exhausted" else (0 if state == "done" else attempt)
            else:
                attempt = owed_attempt(results, fixture, arm, slot)
            if not attempt:
                if attempt is None:
                    print("exhausted: %s %s s%d has two invalid attempts" % (fixture, arm, slot))
                break
            if args.max_runs is not None and started >= args.max_runs:
                print("stopped after %d run(s) (--max-runs)" % started)
                stopped = True
                break
            if not budget_allows(results, limit, budget):
                say_budget_stop(results, limit, budget)
                stopped = True
                break
            refuse_on(check_arms(os.path.join(arms, "baseline"), os.path.join(arms, "candidate"), paths),
                      "the arms are not clean")
            refuse_on(pin_problems(repo, arms, exp, seat_want), "the arms do not match the experiment")
            if kind != IMPLEMENTER:
                check_judge_pins(repo, exp, kind)
            out = run_cell(repo, runner, results, arms, version, args.pass_env, fixture, arm, slot, attempt,
                           settings["run_cap_usd"], settings["session_model"], budget)
            started += 1
            # A judge that cannot answer would reject every later run alike: stop here. The attempt
            # awaits its judge, using none of the slot's attempts: the next start judges it again.
            if judged and judge_cannot_answer(out):
                say_judge_stop(out)
                stopped = True
                break
        if stopped:
            break

    print("spent: %s" % money(spent(results, budget)))
    print("candidate arm: %s" % os.path.join(arms, "candidate"))
    print("compare: python3 -I %s %s" % (os.path.join(repo, "tests", "evals", "ab-compare.py"), results))
    # While a run is owed (or an attempt awaits its judge, which may leave one owed) and could still
    # fit, the arms are kept for the resume.
    pending = owed_runs(results, runs, budget.fixtures, judged) or (
        judged and awaiting_attempts(results, runs, budget.fixtures))
    if not pending or not budget_allows(results, limit, budget):
        print("clean up: rm -rf -- %s" % shlex.quote(arms))
    return 0


def size_from(args):
    """--size-from: the runs per cell an experiment of this kind and cap can afford, from a pilot."""
    if args.kind in (None, IMPLEMENTER):
        raise UsageError("--size-from needs --kind %s" % " or ".join(k for k in KINDS if k != IMPLEMENTER))
    if args.cap is None:
        raise UsageError("--size-from needs --cap USD, the experiment's cost limit")
    run_cap = RUN_CAP_USD if args.run_cap is None else args.run_cap
    judge = judge_pins(os.path.abspath(args.repo), args.kind)
    w = worst_case(run_cap, as_fraction(judge["cap_usd"]))
    pilot = os.path.abspath(args.size_from)
    costs, skipped = [], 0
    for d in attempt_dirs(pilot, KIND_FIXTURES[args.kind]):
        try:
            with open(os.path.join(d, "metrics.json"), encoding="utf-8") as f:
                m = json.load(f)
        except (OSError, ValueError):
            m = None
        if not isinstance(m, dict):
            skipped += 1
            continue
        c = m.get("cost_usd")  # a readable attempt with no cost is charged the worst case, never nothing
        costs.append(Fraction(repr(c)) if is_number(c) else w)
    if not costs:
        raise Refused("%s holds no readable %s attempt (metrics.json) to size from" % (pilot, args.kind))
    m = sum(costs, Fraction(0)) / len(costs)
    print("pilot: %s, %d readable attempt(s), %d unreadable and left out; mean cost %s"
          % (pilot, len(costs), skipped, money(m)))
    print("worst case for one run: %s (run cap %s and %d judge calls at %s)"
          % (money(w), money(run_cap), JUDGE_CALLS, money(as_fraction(judge["cap_usd"]))))
    for per_cell, n in SIZING:
        need = (n - 1) * SIZING_MARGIN * m + w
        fits = need <= args.cap
        print("%d runs (%d per cell): %s needed against the cap %s; %s"
              % (n, per_cell, money(need), money(args.cap), "fits" if fits else "does not fit"))
        if fits:
            print("runs per cell: %d" % per_cell)
            return 0
    print("runs per cell: none")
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


def session_model_id(text):
    if not MODEL_ID_RE.match(text):
        raise argparse.ArgumentTypeError("must be a model id such as claude-opus-5-5, not %r" % text)
    return text


def main(argv=None):
    ap = argparse.ArgumentParser(prog="run-ab.sh", description="Run an A/B experiment (default: the implementer one).")
    ap.add_argument("results", nargs="?", help="results directory, outside every git work tree")
    ap.add_argument("--dry-run", action="store_true",
                    help="list the runs owed and how many fit under the cost limit; write and build nothing")
    ap.add_argument("--max-runs", type=int, metavar="N", help="start at most N runs, then stop (with --dry-run: list at most N)")
    ap.add_argument("--base", metavar="REF", help="base ref (default origin/main); merge-base with HEAD")
    ap.add_argument("--kind", choices=KINDS, help="the experiment's kind (default %s)" % IMPLEMENTER)
    ap.add_argument("--seat-model", choices=SEAT_MODELS,
                    help="the model line both arms' seat files carry (default: the seat's own)")
    ap.add_argument("--candidate-seat", metavar="FILE",
                    help="the candidate's seat text (default this checkout's %s)" % SEAT)
    ap.add_argument("--candidate-dir", metavar="DIR",
                    help="the candidate's files, at their plugin paths (the kinds other than %s)" % IMPLEMENTER)
    ap.add_argument("--session-model", type=session_model_id, metavar="MODEL",
                    help="the model both arms' sessions run on (the kinds other than %s)" % IMPLEMENTER)
    ap.add_argument("--run-cap", type=usd, metavar="USD",
                    help="one session's spending limit, at most 3 (default 2; the kinds other than %s)" % IMPLEMENTER)
    ap.add_argument("--runs", type=odd_runs, metavar="N", help="valid runs per fixture and arm, odd (default 3)")
    ap.add_argument("--cap", type=usd, metavar="USD", help="the experiment's cost limit (default 45)")
    ap.add_argument("--reserve", type=usd, metavar="USD", help="the part of the limit kept back (default 3)")
    ap.add_argument("--accept-incomplete", action="store_true",
                    help="go on with an experiment a slot of which has used both attempts, so that it has no "
                         "verdict to reach (this invocation only; the kinds other than %s)" % IMPLEMENTER)
    ap.add_argument("--size-from", metavar="PILOT",
                    help="print the runs per cell the --cap affords from this pilot's results; with --kind, "
                         "--cap and --run-cap, and no results directory; runs and writes nothing")
    ap.add_argument("--repo", default=DEFAULT_REPO, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.max_runs is not None and args.max_runs < 0:
        ap.error("--max-runs must be 0 or more")
    if args.cap is not None and args.reserve is not None and args.reserve > args.cap:
        ap.error("--reserve must not be above --cap")
    if args.run_cap is not None and args.run_cap > MAX_RUN_CAP_USD:
        ap.error("--run-cap %s is above %s, the most run-eval.sh lets a session spend"
                 % (show(args.run_cap), money(MAX_RUN_CAP_USD)))
    if args.size_from is not None:
        if args.results is not None:
            ap.error("--size-from takes no results directory: it starts no run")
        try:
            return size_from(args)
        except UsageError as e:
            ap.error(str(e))
        except Refused as e:
            print("run-ab: refused: %s" % e, file=sys.stderr)
            return 1
    if args.results is None:
        ap.error("the results directory is required")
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
