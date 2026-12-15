"""The real-project replay driver (run through tests/evals/run-replay.sh).

Stdlib only, Python 3.8+.

    run-replay.sh admit <case-dir> [--skip-judge] [--held-out-only] [--cap USD]
    run-replay.sh run <results-dir> --stage review|fix --cases <dir> --runs N --cap USD
        [--run-cap USD] [--slots K] [--max-runs N] [--drop <case id>]... [--base REF]
        [--session-model MODEL] [--dry-run] [--keep-copies] [--no-wrap]
    run-replay.sh probe <results-dir> --cases <dir> --cap USD [--base REF] [--session-model MODEL]
        [--no-wrap]
    run-replay.sh score <attempt-dir>
    run-replay.sh rule <attempt-dir> --source-change owner|session --note <text>
    run-replay.sh report <results-dir>
    run-replay.sh privacy-check --denylist <file> --base <ref> [--also <file>]...

`admit` is replayadmit.admit, `score` replayscore.rescore, `report` and
`privacy-check` replayreport's; their exit statuses pass through.

`run` replays the cases of one stage into one results directory, one session
at a time. The first start records experiment.json: the stage, the runs, the
cost limit (--cap) and the run cap (--run-cap, default 15 for review and 12 for
fix), the base (--base as a SHA, else `git merge-base HEAD origin/main` in this
checkout), the digest of the plugin under test (the base's export, made with
abdriver.export_base into <copies root>/<results name>-plugin/), the Claude
Code program (REPLAY_CLAUDE, else CLAUDE_BIN, else claude: its resolved path
and what `--version` says), the session model, `wrap` (false with --no-wrap)
and the cases. The same command resumes: a stage, cap, run cap, base, session
model or --no-wrap other than the recorded one is refused naming the flag, and
so is another Claude Code version or program (the recorded one must be
restored). While `sizing` is null a resume
may lower --runs and --drop cases; the first invocation that would start an
attempt in slot 2 or above fixes `sizing`, and from then on another --runs or
any --drop is refused. --runs is never raised.

The cases are the directories under --cases whose case.json is for the stage;
a directory with no case.json or for the other stage is passed over with a
`not run:` line. Every case that is not dropped must have an admission.json
that admitted its current digest. Slots run in order: slot 1 of every case in
ascending (priority, id), then slot 2, and so on; --slots K stops after slot
K, --max-runs N after N sessions. Before any session, attempts whose case or
plugin digest is no longer the current one are marked superseded, and valid
attempts whose judging failed are judged again (stopping if one still fails).
A slot is done when it holds a valid, judged, non-superseded attempt, and is
given at most two non-superseded attempts.

One attempt: the source's state; the copy (<copies root>/<results name>/
<id>-s<slot>-a<attempt>/); setup; the post-setup snapshot; for a fix case the
workspace (the ledger as progress.md and the report under the ledger's name
for it, the source's and its worktrees' paths rewritten); the session
(replaysession.launch); scoring (replayscore.score); the source's state
read immediately before teardown; teardown, always; the
copy removed unless --keep-copies (remove_copy: never raising, it makes the
copy's directories writable and tries again, and a copy it still cannot
remove is left, said in one line and recorded in attempt.json's copy_left);
the source's state compared again. A copy or setup that fails is not an
attempt: the driver stops with the reason. Once the session was launched the
source is compared after teardown and the removal whatever happened in
between, whatever any step raised: when the launch, the scoring, teardown or
the removal raised (a copy left
unusable, an error, a KeyboardInterrupt, or SIGTERM or SIGHUP, which main
turns into one), source-check.json is written from
that comparison and metrics.json by replayscore.unscored (invalid,
scoring-error, with the error's one line in scoring_error); a scoring error
with the source unchanged is an invalid attempt like any other, and an
interrupt is recorded and then ends the driver. attempt.json's `finished` is
set true last, once that comparison and metrics.json are written. A teardown
that cannot start, exits non-zero, times out or is interrupted is recorded
(teardown_failed in attempt.json and metrics.json, gating nothing) and stops
the driver once the attempt is recorded (something setup started may still
run; a later run proceeds). A source that changed
(replaycase.source_diff's `other`: HEAD, the checked-out branch, the status,
the config, any ref outside refs/remotes/, any other worktree of the source)
stops the driver (the run is marked source-changed and held, see replayscore),
and so does a valid run whose judging failed; both exit non-zero.
Remote-tracking refs that moved on their own (a fetch by the owner or an
editor) are named and recorded in source-check.json's remote_refs_moved and
change nothing else.

The wrapper: with `wrap` on, every session runs inside replaysession.wrap_argv's
command, where the denied locations are hidden, and so does every later
command the driver runs in the copy: its git reads there, a fix's suite and
held-out command, and teardown (alone with the Docker sockets usable); setup,
before any session, runs as it is. Immediately before each of them the
wrapper program's identity is taken again (replaysession.check_wrapper) and
compared with experiment.json's `wrapper`: a difference refuses the launch,
or for a later step records it as not wrapped (attempt.json's
wrapper_changed) and stops the driver once the attempt is recorded.
attempt.json records `wrapped`, `wrapper` (the identity the session ran
under: replaysession.wrapper_identity, its real path and sha256), `steps`
({step: whether it ran wrapped}: session, git, suite, held_out, teardown) and
`docker_kept` ({step: true} for a step run with the Docker sockets usable).
Inside the wrapper the copies root and the projects root are empty but for the
attempt's copy and the session's own projects directory (writable) and the
plugin export (read-only), and, for teardown alone, its staged directory
(replaysession.mounts). `run`, `probe` and `admit` first resolve the programs
the driver runs itself (resolve_programs: git, the wrapper, the session's and
the judge's claude, each to its absolute real path, accepted only when
system-owned: replaycase.system_program); every later use in the process
takes that path (the judge's through CLAUDE_BIN, set in this process's
environment), and experiment.json, attempt.json and probe.json record git's
as `tools`. Each start records experiment.json's
`wrapper` (the program it resolved), isolation_proved ({label: bool}) and
probe_wrappers ({label: the probe's wrapper}) from <results>/probe/<label>/probe.json: true when that label's
probe in this results directory passed with the wrapper on, run with this
very wrapper. source-check.json records two comparisons
(replayscore.source_check_spans): from the attempt's start to immediately
before teardown, and from there to after teardown and the removal. A
difference in the first is attributed to the owner (recorded with same false
and attributed "owner"; the run is neither invalid nor held for it, and the
driver goes on) when the label's isolation is proved and the session and
every step run so far ran wrapped (replayscore.isolation_proved): those
processes could not reach the source, or the hidden control sockets, by path
(no more than that: the README's "What these safeguards are for"). A
difference in the second is attributed only when teardown also ran wrapped
with the Docker sockets masked; teardown keeps them, so such a difference is
held and the driver stops, whatever the proof. Any other
difference keeps the rule above (held, the driver stops), even in an attempt
whose session was wrapped. With --no-wrap nothing is wrapped and nothing is
attributed.

With wrap on, teardown runs from <copy>.teardown/, where the teardown script
and the case directory's top-level files its text names are staged after the
session (replaycase.stage_teardown), since the case directory is under the
private root, which the wrapper hides; it is removed afterwards, and every
start of `run` removes those a crash left under its results directory's
copies. `run` and `probe` refuse a results directory that is not under the
private root, and `run`, `probe` and `admit` a cases directory or case
directory that is not. SIGTERM and SIGHUP end the driver with one line and
exit status 143 and 129.

`rule` records the operator's ruling on a held attempt (replayscore.rule):
`owner` (the change was the owner's own activity) restores the validity the run
would have had, `session` leaves it invalid; each with its note, once. While any
attempt in the results directory is held with no ruling and not superseded,
`run` refuses to start, naming it. So it does, superseded or not, while an
attempt directory holds attempt.json and no metrics.json (an earlier crash
ended it, and its source was never compared), or attempt.json not `finished`
and no ruling (a crash or a signal ended it after scoring and before its last
comparison): `rule ... --source-change owner`
then records that the operator checked the source, and the attempt gets a
metrics.json, invalid with scoring-error.

Cost: spend is the recorded cost_usd of every attempt directory in the results
directory, valid, invalid or superseded, of every case, dropped or not; one
with no recorded cost is charged the worst case of a run, the run cap plus
three judge calls at $0.30. No run (and no judging again, at three judge
calls) starts unless spend plus its worst case is at most --cap. --dry-run
writes nothing and lists the settings, the runs owed and how many fit.

`probe` runs, for each distinct source among the cases under --cases, one
isolation probe session in a copy of that source's first `strict` case (its
first case when it has none), capped at $1, charged to the validation ledger
and gated by it against --cap; its files go to <results>/probe/<label>/, with
probe.json saying whether it passed, whether the wrapper was on, which
wrapper it was, and how many file-tool reads and shell reads were executed
and shell reads refused. Wrapped (the default), the probe session runs with
Claude Code's sandbox off and no deny rule for the probed locations, so that
its reads are executed and fail only because the wrapper hides the files:
per file a file-tool read must have been executed (a permission denial is
not) and failed as "File does not exist"; a shell read, asked for at most
three files, is not required (Claude Code's permission layer refuses a `cat`
outside the working directory: counted, neither failure nor proof), and one
executed must have failed as "No such file". With --no-wrap it
proves the case's own mode, as before, and proves no isolation. It exits 0 only when every probe passed, and
says per label what it proved.
"""
import argparse
import contextlib
import datetime
import json
import math
import os
import re
import signal
import stat
import subprocess
import sys
import types
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import abdriver  # noqa: E402  (export_base, the work-tree check, git and money helpers, unchanged)
import abjudge  # noqa: E402
import evalcheck as ec  # noqa: E402  (the ledger line pattern)
import replayadmit  # noqa: E402
import replaycase  # noqa: E402
import replayreport  # noqa: E402
import replayscore  # noqa: E402
import replaysession  # noqa: E402

DEFAULT_REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
STAGES = ("review", "fix")
ARM = "baseline"
DEFAULT_RUN_CAP = {"review": Fraction(15), "fix": Fraction(12)}
DEFAULT_MODEL = "claude-opus-5-5"
MAX_ATTEMPTS = 2
JUDGING_WORST = abjudge.REPLAY_CAP_USD * abjudge.MAX_CALLS  # three judge calls at $0.30
PROBE_CAP = Fraction(1)
SIZING_MARGIN = Fraction("1.15")
ATTEMPT_RE = re.compile(r"^s([0-9]+)-a([0-9]+)$")
TEARDOWN_SUFFIX = ".teardown"  # <copy>.teardown: the staged case files a wrapped teardown runs from
FLAGS = {"stage": "--stage", "cap_usd": "--cap", "run_cap_usd": "--run-cap", "base_sha": "--base",
         "session_model": "--session-model"}


class Refused(Exception):
    """The driver will not go on; the message says why (exit status 1)."""


class Stopped(Exception):
    """A run that stops the driver after it was recorded (exit status 1)."""


# --- small helpers ---------------------------------------------------------------------------------

def money(x):
    return "$%.2f" % float(x)


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def write_json(path, obj):
    abdriver.write_json(path, obj)


def as_money(x):
    """A recorded or given amount as a Fraction."""
    if isinstance(x, Fraction):
        return x
    return abdriver.as_fraction(x)


def number(x):
    return x if abdriver.is_number(x) else None


def worst_case(run_cap):
    """The worst case of one run: its run cap plus three judge calls at the replay judge's cap."""
    return as_money(run_cap) + JUDGING_WORST


def under(path, root):
    """True when path is root or lies under it (real paths, compared by components)."""
    path, root = os.path.realpath(path), os.path.realpath(root)
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def remove_tree(path):
    if os.path.lexists(path):
        abdriver.remove_tree(path)


# --- the cases -------------------------------------------------------------------------------------

def find_cases(cases_dir, stage, out=None):
    """The cases under cases_dir for stage (None: every stage), in (priority, id) order.

    A directory with no case.json, or one whose case.json names another stage, is passed over with a
    `not run:` line; anything that is not a directory is not looked at. A case for the stage that does
    not load is refused."""
    out = out or sys.stdout
    cases_dir = os.path.abspath(cases_dir)
    try:
        names = sorted(os.listdir(cases_dir))
    except OSError as e:
        raise Refused("cannot read the cases directory %s: %s" % (cases_dir, e))
    found = []
    for name in names:
        d = os.path.join(cases_dir, name)
        if not os.path.isdir(d) or os.path.islink(d):
            continue
        if not os.path.isfile(os.path.join(d, "case.json")):
            print("not run: %s: %s" % (name, "an empty directory" if not os.listdir(d) else "no case.json"),
                  file=out)
            continue
        raw = read_json(os.path.join(d, "case.json")) or {}
        if stage is not None and raw.get("stage") in STAGES and raw.get("stage") != stage:
            print("not run: %s: a %s case, not %s" % (name, raw["stage"], stage), file=out)
            continue
        try:
            case = replaycase.load_case(d)
        except replaycase.CaseError as e:
            raise Refused("the case in %s does not load: %s" % (name, e))
        found.append(case)
    ids = [c.id for c in found]
    dup = sorted(set(i for i in ids if ids.count(i) > 1))
    if dup:
        raise Refused("two case directories hold the case id %s" % dup[0])
    return sorted(found, key=lambda c: (c.priority, c.id))


def case_entry(case, dropped=False):
    return {"label": case.label, "priority": case.priority, "suite_narrowed": case.suite_narrowed,
            "sandbox_mode": case.sandbox["mode"], "case_dir": case.dir, "dropped": bool(dropped)}


# --- attempts, slots and spend ---------------------------------------------------------------------

def attempt_path(results, case_id, slot, attempt):
    return os.path.join(results, case_id, ARM, "s%d-a%d" % (slot, attempt))


def all_attempts(results):
    """(case id, slot, attempt, directory) of every attempt directory in results, of any case."""
    out = []
    try:
        names = sorted(os.listdir(results))
    except OSError:
        return out
    for cid in names:
        base = os.path.join(results, cid, ARM)
        if not os.path.isdir(base):
            continue
        for n in sorted(os.listdir(base)):
            m = ATTEMPT_RE.match(n)
            d = os.path.join(base, n)
            if m and os.path.isdir(d):
                out.append((cid, int(m.group(1)), int(m.group(2)), d))
    return out


def slot_attempts(results, case_id, slot):
    """[(attempt number, directory)] of one slot, in number order."""
    out = []
    base = os.path.join(results, case_id, ARM)
    try:
        names = os.listdir(base)
    except OSError:
        return out
    for n in names:
        m = ATTEMPT_RE.match(n)
        d = os.path.join(base, n)
        if m and int(m.group(1)) == slot and os.path.isdir(d):
            out.append((int(m.group(2)), d))
    return sorted(out)


def metrics_of(d):
    return read_json(os.path.join(d, "metrics.json")) or {}


def attempt_cost(d, worst):
    c = number(metrics_of(d).get("cost_usd"))
    return worst if c is None else Fraction(repr(c))


def spent(results, worst):
    return sum((attempt_cost(d, worst) for _c, _s, _a, d in all_attempts(results)), Fraction(0))


class Currency:
    """What decides whether an attempt is superseded: each case's current digest and the plugin's."""

    def __init__(self, digests, plugin_sha256):
        self.digests, self.plugin = digests, plugin_sha256

    def superseded(self, d):
        a = read_json(os.path.join(d, "attempt.json"))
        if a is None:
            return False
        if a.get("superseded") is True:
            return True
        cid = os.path.basename(os.path.dirname(os.path.dirname(d)))
        cur = self.digests.get(cid)
        if cur is not None and a.get("case_sha256") != cur:
            return True
        return self.plugin is not None and a.get("plugin_sha256") != self.plugin


def slot_state(results, case_id, slot, cur):
    """("done", n), ("awaiting", n) (valid, its judging failed), ("exhausted", None), or ("owed", n),
    n the next attempt number (numbering continues past superseded attempts)."""
    atts = slot_attempts(results, case_id, slot)
    live = [(n, d) for n, d in atts if not cur.superseded(d)]
    for n, d in live:
        m = metrics_of(d)
        if m.get("valid") is True:
            return ("awaiting", n) if m.get("judge_failed") is True else ("done", n)
    if len(live) >= MAX_ATTEMPTS:
        return "exhausted", None
    return "owed", max([n for n, _d in atts], default=0) + 1


def schedule(cases, runs, slots):
    """(case, slot) in the run order: slot 1 of every case, then slot 2, and so on, up to slots."""
    for slot in range(1, min(runs, slots) + 1):
        for case in cases:
            yield case, slot


def valid_costs(results, cur):
    out = []
    for _c, _s, _a, d in all_attempts(results):
        m = metrics_of(d)
        if m.get("valid") is True and not cur.superseded(d) and number(m.get("cost_usd")) is not None:
            out.append(Fraction(repr(m["cost_usd"])))
    return out


def further_runs_fit(mean, worst, room):
    """The spec's sizing rule: the most N with (N - 1) x 1.15 x mean + worst <= room; None when unbounded."""
    if worst > room:
        return 0
    if mean <= 0:
        return None
    return int(math.floor((room - worst) / (SIZING_MARGIN * mean))) + 1


# --- the experiment's settings ---------------------------------------------------------------------

def claude_identity():
    """(resolved program path, the version it reports) of the session program, as resolve_programs resolved and
    checked it (resolved and checked now when it was not)."""
    path = (replaycase.resolved("claude", replaysession.session_program_name())
            or replaysession.resolve_session_program())
    try:
        p = subprocess.run([path, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, env=abdriver.git_env())
    except OSError as e:
        raise Refused("cannot run %s --version: %s" % (path, e))
    if p.returncode != 0 or not p.stdout.strip():
        raise Refused("%s --version failed: %s" % (path, p.stderr.strip() or p.returncode))
    return os.path.realpath(path), p.stdout.strip()


def resolve_judge():
    """The judge's program (CLAUDE_BIN, else claude: what abjudge runs), resolved to its absolute real path and
    checked (replaycase.system_program), then set as CLAUDE_BIN in this process's environment, so every judge
    call of the process runs that path. With AB_JUDGE set (the tests' stand-in judge, which runs no claude) and
    no CLAUDE_BIN, nothing is resolved. Returns the path, or None."""
    prog = os.environ.get("CLAUDE_BIN") or "claude"
    if os.environ.get("AB_JUDGE") and not os.environ.get("CLAUDE_BIN"):
        return None
    real = replaycase.resolve_program("judge", prog, "the judge's program")
    os.environ["CLAUDE_BIN"] = real
    return real


def resolve_programs(wrap, session=True, judge=True):
    """First thing in `run`, `probe` and `admit`: the driver's own git (replaycase.resolve_tools), the wrapper
    program when wrap, the judge's program when judge and the session program when session, each resolved once
    to an absolute real path and accepted only when system-owned (replaycase.system_program: ToolRefused, naming
    it, before anything runs); every later use in the process takes that path. Returns resolve_tools' {name:
    path} for git."""
    tools = replaycase.resolve_tools()
    if wrap:
        replaysession.resolve_wrapper()
    if judge:
        resolve_judge()
    if session:
        replaysession.resolve_session_program()
    return tools


def check_cases_under_private(cases_dir, private, case_dirs=()):
    """Refuse a cases directory (or a case directory) that is not under the private root, naming it: the
    wrapper hides the private root, so a case's notes on its defects are not reachable by path from a session
    only there."""
    for d in [cases_dir] + list(case_dirs):
        if d is not None and (not under(d, private) or os.path.realpath(d) == os.path.realpath(private)):
            raise Refused("the %s %s is not under the private root %s (REPLAY_PRIVATE_ROOT), which the wrapper "
                          "hides: anywhere else a session could read a case's notes on its defects by path. "
                          "Keep the cases under it" % ("cases directory" if d == cases_dir else "case directory",
                                                       d, private))


def leftover_staged(copies):
    """The staged teardown directories (<copy>.teardown) left under one results directory's copies (a crash
    during a wrapped teardown leaves one), sorted."""
    try:
        names = os.listdir(copies)
    except OSError:
        return []
    return sorted(os.path.join(copies, n) for n in names
                  if n.endswith(TEARDOWN_SUFFIX) and os.path.isdir(os.path.join(copies, n))
                  and not os.path.islink(os.path.join(copies, n)))


def remove_leftover_staged(copies):
    """Remove every leftover staged teardown directory under copies, with one line saying so."""
    left = leftover_staged(copies)
    if not left:
        return
    print("removing %d staged teardown director%s left by an earlier run: %s"
          % (len(left), "y" if len(left) == 1 else "ies", ", ".join(left)), flush=True)
    for d in left:
        why = remove_copy(d)
        if why:
            print("  %s could not be removed: %s" % (d, why), flush=True)


def resolve_base(repo, ref):
    if ref is None:
        return abdriver.git_ok(["merge-base", "HEAD", "origin/main"], repo, "finding the base (origin/main)")
    return abdriver.git_ok(["rev-parse", "--verify", "-q", ref + "^{commit}"], repo, "resolving --base %s" % ref)


def check_resume(args, exp, repo):
    """Refuse a flag whose value differs from the recorded one, naming the flag."""
    given = {"stage": args.stage, "cap_usd": args.cap, "run_cap_usd": args.run_cap,
             "session_model": args.session_model}
    for key, value in given.items():
        if value is None:
            continue
        rec = exp.get(key)
        same = (as_money(value) == as_money(rec)) if key in ("cap_usd", "run_cap_usd") else value == rec
        if not same:
            raise Refused("%s %s differs from the recorded %s %s; refusing to resume"
                          % (FLAGS[key], abdriver.show(value), key, abdriver.show(rec)))
    wrap = not args.no_wrap
    if exp.get("wrap") is not wrap:
        raise Refused("wrap %s (%s) differs from the recorded wrap %s; refusing to resume"
                      % ("off" if args.no_wrap else "on", "--no-wrap given" if args.no_wrap else "no --no-wrap",
                         {True: "on", False: "off"}.get(exp.get("wrap"), "(none recorded)")))
    if args.base is not None:
        sha = resolve_base(repo, args.base)
        if sha != exp.get("base_sha"):
            raise Refused("--base %s is %s, not the recorded base_sha %s; refusing to resume"
                          % (args.base, sha, exp.get("base_sha")))


def check_claude(exp, binary, version):
    if version != exp.get("claude_version") or binary != exp.get("claude_bin"):
        raise Refused("the Claude Code program is %s, version %s, but this experiment recorded %s, version %s; "
                      "restore the recorded version %s (CLAUDE_BIN) to resume"
                      % (binary, version, exp.get("claude_bin"), exp.get("claude_version"),
                         exp.get("claude_version")))


def probe_record(results, label):
    """<results>/probe/<label>/probe.json, or None."""
    return read_json(os.path.join(results, "probe", label, "probe.json"))


def isolation_proved(results, labels, wrapper):
    """({label: bool}, {label: the probe's wrapper identity or None}) for each label: true when the label's probe
    in this results directory passed with the wrapper on, and with the very wrapper this start resolved
    (wrapper: replaysession.wrapper_identity, None when there is none). A probe proves the wrapper for the
    project's locations, so one made before a case of the label changed still counts; a later probe replaces
    it, passed or not."""
    proved, wrappers = {}, {}
    for label in sorted(set(labels)):
        rec = probe_record(results, label) or {}
        got = rec.get("wrapper") if isinstance(rec.get("wrapper"), dict) else None
        wrappers[label] = got
        proved[label] = (rec.get("passed") is True and rec.get("wrapped") is True and wrapper is not None
                         and got == wrapper)
    return proved, wrappers


def current_wrapper(exp):
    """The identity of the wrapper program this start would run (None with wrap off or none found)."""
    if exp.get("wrap") is not True:
        return None
    return replaysession.wrapper_identity(replaysession.wrapper_program())


def load_experiment(path):
    exp = read_json(path)
    if exp is None:
        raise Refused("cannot read %s" % path)
    for key in ("stage", "runs", "cap_usd", "run_cap_usd", "base_sha", "claude_version", "claude_bin",
                "session_model", "cases"):
        if key not in exp:
            raise Refused("%s lacks %s" % (path, key))
    if exp["stage"] not in STAGES or not isinstance(exp["cases"], dict):
        raise Refused("%s records a stage or cases this driver does not take" % path)
    return exp


def runs_in_force(args, exp):
    """The runs this invocation works to, refusing a raise, or any change once sizing is fixed."""
    sizing = exp.get("sizing")
    if sizing is not None:
        if args.runs is not None and args.runs != sizing["runs"]:
            raise Refused("--runs %d differs from the fixed sizing of %d runs (fixed at %s, when slot 2 first "
                          "started); refusing" % (args.runs, sizing["runs"], sizing.get("fixed_at")))
        if args.drop:
            raise Refused("--drop is refused: the sizing was fixed at %s (when slot 2 first started)"
                          % sizing.get("fixed_at"))
        return sizing["runs"]
    if args.runs is not None and args.runs > exp["runs"]:
        raise Refused("--runs %d is above the recorded runs %d; --runs is never raised" % (args.runs, exp["runs"]))
    return exp["runs"] if args.runs is None else args.runs


# --- one attempt ----------------------------------------------------------------------------------

def ledger_report_name(ledger_text):
    """The report path the ledger's last line names, relative to the workspace."""
    name = None
    for line in ledger_text.splitlines():
        m = ec.ENTRY.match(line)
        if m:
            name = m.group(5)
    parts = [p for p in (name or "").split("/") if p not in ("", ".")]
    if not parts or ".." in parts or (name or "").startswith("/"):
        raise Refused("the case's ledger names no report on its last line")
    return "/".join(parts)


def write_workspace(case, copy):
    """The fix workspace in the copy: progress.md and the report under its ledger name; the rewrites."""
    with open(os.path.join(case.dir, case.ledger), encoding="utf-8") as f:
        ledger = f.read()
    with open(os.path.join(case.dir, case.report), encoding="utf-8") as f:
        report = f.read()
    name = ledger_report_name(ledger)
    ws = os.path.join(copy, ".fablepowers", replaycase.workspace_key(case))
    ledger, n1 = replaycase.rewrite_paths(ledger, case, copy)
    report, n2 = replaycase.rewrite_paths(report, case, copy)
    target = os.path.join(ws, *name.split("/"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(os.path.join(ws, "progress.md"), "w", encoding="utf-8") as f:
        f.write(ledger)
    with open(target, "w", encoding="utf-8") as f:
        f.write(report)
    return n1 + n2


def state_differences(before, after):
    """The source changes between two source_state values (replaycase.source_diff's `other`)."""
    return replaycase.source_diff(before, after)["other"]


def rule_text(d):
    return ("run-replay.sh rule %s --source-change owner|session --note <text>" % d)


def recorded_currency(results):
    """A Currency from what is on disk alone: each attempt's case digest computed from its case_dir (when that
    directory exists), the plugin digest experiment.json records."""
    digests = {}
    for cid, _s, _a, d in all_attempts(results):
        if cid in digests:
            continue
        a = read_json(os.path.join(d, "attempt.json")) or {}
        case_dir = a.get("case_dir")
        if isinstance(case_dir, str) and os.path.isdir(case_dir):
            try:
                digests[cid] = replaycase.case_digest(case_dir)
            except replaycase.CaseError:
                pass
    exp = read_json(os.path.join(results, "experiment.json")) or {}
    return Currency(digests, exp.get("plugin_sha256"))


def check_rulings(results, copies=None):
    """Refuse, naming the first, while any attempt of the results directory has attempt.json and no
    metrics.json (an earlier crash or interrupt ended it: its source was never compared), or has attempt.json
    without `finished` true and no ruling (a crash or a signal ended the driver before the attempt's final
    source comparison was written, whether or not scoring had written metrics.json), or is held with no ruling
    and not superseded (a superseded attempt no longer counts, so it needs no ruling). copies: the results
    directory's copies (<copies root>/<results name>), whose leftover staged teardown directories the refusal
    of an unfinished attempt names."""
    cur = None
    for _cid, _s, _a, d in all_attempts(results):
        if not os.path.isfile(os.path.join(d, "attempt.json")):
            continue
        if not os.path.lexists(os.path.join(d, "metrics.json")):
            raise Refused("the attempt %s has no metrics.json: a crash or an interrupt ended it before it was "
                          "scored, and the source was never compared for it. Check the source yourself (its "
                          "HEAD, refs, status and worktrees), then record it, and no run starts until you do: "
                          "run-replay.sh rule %s --source-change owner --note <what you checked>" % (d, d))
        a = read_json(os.path.join(d, "attempt.json")) or {}
        if a.get("finished") is not True and "ruling" not in metrics_of(d):
            staged = leftover_staged(copies) if copies else []
            raise Refused("the attempt %s was never finished: a crash or a signal ended the driver before its "
                          "final source comparison (after teardown) was written, so the source was never "
                          "compared for it after teardown, and what its setup started may still be running. "
                          "Check the source yourself (its HEAD, refs, status and worktrees) and clean up%s, then "
                          "record it, and no run starts until you do: run-replay.sh rule %s --source-change owner "
                          "--note <what you checked>"
                          % (d, " (the staged teardown director%s left at %s, holding case files, %s removed at "
                                "the next run start)" % ("y" if len(staged) == 1 else "ies", ", ".join(staged),
                                                         "is" if len(staged) == 1 else "are")
                             if staged else "", d))
        if replayscore.awaiting_ruling(metrics_of(d)):
            cur = cur or recorded_currency(results)
            if cur.superseded(d):
                continue
            raise Refused("the attempt %s is held (its source changed during the run) and awaits a ruling; no "
                          "run starts until it is given: %s" % (d, rule_text(d)))


def check_under_private(results, private):
    """Refuse a results directory that is not under the private root (which every wrapped step hides): anywhere
    else a session, or a step it influenced, could rewrite the experiment's records."""
    if not under(results, private) or os.path.realpath(results) == os.path.realpath(private):
        raise Refused("the results directory %s is not under the private root %s (REPLAY_PRIVATE_ROOT), which the "
                      "wrapper hides: anywhere else a session could reach the experiment's records. Give a "
                      "directory under it" % (results, private))


def run_name(results, case_id, slot, attempt):
    name = "replay-%s-%s-s%d-a%d" % (os.path.basename(results), case_id, slot, attempt)
    return re.sub(r"[^a-z0-9_-]", "-", name.lower())


def _make_writable(path):
    """Give the owner read, write and search on path and every directory under it (links not followed)."""
    def fix(p):
        st = os.lstat(p)
        if stat.S_ISDIR(st.st_mode) and (st.st_mode & 0o700) != 0o700:
            os.chmod(p, stat.S_IMODE(st.st_mode) | 0o700)
    fix(path)
    for root, dirs, _files in os.walk(path):
        for name in dirs:
            fix(os.path.join(root, name))  # before os.walk descends into it


def remove_copy(path):
    """Remove a copy and never raise: on a first failure every directory under it is made writable and the
    removal tried again. Returns None when it is gone (or was not there), else why it was left."""
    try:
        remove_tree(path)
        return None
    except Exception:  # noqa: BLE001  (retried below)
        pass
    try:
        if os.path.lexists(path) and os.path.isdir(path) and not os.path.islink(path):
            _make_writable(path)
        remove_tree(path)
        return None
    except Exception as e:  # noqa: BLE001  (left, and recorded)
        return replayscore.one_line(e)


class Run:
    """The settings one invocation of `run` works with."""

    def __init__(self, repo, results, exp, plugin_dir, plugin_sha256, keep_copies):
        self.repo, self.results, self.exp = repo, results, exp
        self.wrap = exp.get("wrap") is True
        # the wrapper this start resolved (experiment.json's wrapper): every wrapped command of every attempt runs it
        self.wrapper = exp.get("wrapper") if self.wrap and isinstance(exp.get("wrapper"), dict) else None
        self.program = self.wrapper["path"] if self.wrapper else None
        self.plugin_dir, self.plugin_sha256, self.keep = plugin_dir, plugin_sha256, keep_copies
        self.copies = os.path.join(replaycase.roots().copies, os.path.basename(results))

    def stepper(self, d, attempt, case, copy):
        """A function of a step's name (and keep_docker, keep) giving that step's argv function: with wrap on it
        puts the step inside the wrapper, with the session's hidden locations (the Docker sockets usable only for
        keep_docker; keep: paths besides the copy that must stay reachable inside), and it records in
        attempt.json's steps whether the step ran wrapped (a step run more than once counts as wrapped only when
        every run was) and in docker_kept the steps that ran with the
        Docker sockets usable. Immediately before, the wrapper program's identity is taken again
        (replaysession.check_wrapper) and compared with the one this run started with. A wrapper that refuses,
        or one whose identity differs (recorded in attempt.json's wrapper_changed: step, expected, found), records
        the step as not wrapped and raises replaysession.LaunchRefused: the step is not run under it."""
        locations = replaycase.denied_locations(case, self.repo)

        def for_step(name, keep_docker=False, keep=()):
            def argv_of(argv):
                wrapped = False
                try:
                    if self.wrap:
                        argv = replaysession.wrap_argv(argv, locations, program=self.program,
                                                       keep_docker=keep_docker,
                                                       **replaysession.mounts(copy, self.plugin_dir, extra=keep))
                        try:
                            replaysession.check_wrapper(argv[0], self.wrapper)
                        except replaysession.LaunchRefused:
                            attempt.setdefault("wrapper_changed", {
                                "step": name, "expected": self.wrapper,
                                "found": replaysession.wrapper_identity(argv[0])})
                            raise
                        wrapped = True
                finally:
                    steps = attempt.setdefault("steps", {})
                    steps[name] = steps.get(name, True) is True and wrapped
                    if wrapped and keep_docker:
                        attempt.setdefault("docker_kept", {})[name] = True
                    write_json(os.path.join(d, "attempt.json"), attempt)
                return argv
            return argv_of
        return for_step

    def teardown(self, case, copy, env, step):
        """Run teardown; returns None when it ran and exited 0, else its failure {"exit" (None when it timed out or
        never started), "timed_out", "detail"} (said in one line).

        After a session (step given) it runs inside the wrapper with the Docker sockets usable (recorded in
        attempt.json's docker_kept, so a source change during it is held); when the wrapper refuses, or its
        identity changed, outside it, recorded so (the attempt's isolation is then not proved). With wrap on the
        case directory lies under the private root, which the wrapper hides, so its files are first staged
        (replaycase.stage_teardown, the defect's files left out) in <copy>.teardown beside the copy, made now,
        after the session has exited, kept reachable inside the wrapper and removed afterwards; teardown runs
        from there."""
        staged = None
        rc, out = None, ""
        try:
            if step is not None and self.wrap:
                staged = copy + TEARDOWN_SUFFIX
                try:
                    if os.path.lexists(staged):
                        remove_tree(staged)
                    replaycase.stage_teardown(case, staged)
                except (OSError, replaycase.CaseError) as e:
                    return teardown_failure(None, False, "could not start: its files could not be staged at %s: %s"
                                            % (staged, replayscore.one_line(e)))
            try:
                wrap = step("teardown", keep_docker=True, keep=[staged] if staged else ()) if step else None
                rc, out = replaycase.run_teardown(case, copy, env, wrap=wrap, case_dir=staged)
            except replaysession.LaunchRefused as e:
                print("  teardown ran outside the wrapper: %s" % e, flush=True)
                rc, out = replaycase.run_teardown(case, copy, env, case_dir=staged)
        finally:
            if staged is not None:
                left = remove_copy(staged)
                if left:
                    print("  the staged teardown directory is left at %s: %s" % (staged, left), flush=True)
        if rc == 0:
            return None
        last = ([ln.strip() for ln in (out or "").splitlines() if ln.strip()] or [""])[-1][:200]
        what = "did not finish in time" if rc is None else "exited %d" % rc
        return teardown_failure(rc, rc is None, what + ("; its last line: %s" % last if last else ""))

    def attempt(self, case, digest, slot, n):
        """Run one attempt; returns its metrics. Raises Refused before the attempt exists, Stopped after (the
        source changed), and re-raises a KeyboardInterrupt once the attempt and its source check are recorded."""
        tag = "%s s%d-a%d" % (case.id, slot, n)
        print("run: %s" % tag, flush=True)
        d = attempt_path(self.results, case.id, slot, n)
        copy = os.path.join(self.copies, "%s-s%d-a%d" % (case.id, slot, n))
        name = run_name(self.results, case.id, slot, n)
        env = replaycase.run_env(case, name)
        before = replaycase.source_state(case.source)
        if os.path.lexists(copy):
            print("  removing a copy left at %s" % copy, flush=True)
            left = remove_copy(copy)
            if left:
                print("  the copy could not be removed: %s" % left, flush=True)
        os.makedirs(self.copies, exist_ok=True)
        set_up = False
        launched = False  # a session may have run: the source is compared whatever happens next
        failure = None  # what ended the launch or the scoring early, when something did
        cleanup = None  # what teardown or the copy's removal raised, when something did
        torn = None  # teardown's failure, when it failed (Run.teardown)
        attempt, step = None, None
        metrics = None
        run_cap = float(as_money(self.exp["run_cap_usd"]))
        try:
            try:
                replaycase.build_copy(case, copy)
                set_up = True
                replaycase.run_setup(case, copy, env)
                post = replaycase.snapshot(copy)
                rewrites = write_workspace(case, copy) if case.stage == "fix" else 0
            except (replaycase.CaseError, OSError, Refused) as e:
                raise Refused("%s was not run, and is not an attempt: %s (admission had passed, so something "
                              "has drifted)" % (tag, e))
            os.makedirs(d)
            attempt = {"case_dir": case.dir, "case_sha256": digest, "plugin_sha256": self.plugin_sha256,
                       "claude_version": self.exp["claude_version"], "started": now(), "ended": None,
                       "exit": None, "timed_out": None, "session_id": None, "rewrites": rewrites,
                       "superseded": False, "wrapped": self.wrap, "wrapper": self.wrapper,
                       "steps": {"session": self.wrap}, "tools": replaycase.resolved_tools(),
                       "teardown_failed": None, "finished": False}
            write_json(os.path.join(d, "attempt.json"), attempt)
            write_json(os.path.join(d, "snapshot.json"), {"post_setup": post})
            launched = True
            step = self.stepper(d, attempt, case, copy)
            try:
                try:
                    res = replaysession.launch(
                        case, copy, d, self.plugin_dir, self.exp["session_model"], run_cap, env, self.repo,
                        wrap=self.wrap, program=self.program,
                        identity=self.wrapper if self.wrap else replaysession.UNCHECKED)
                except replaysession.LaunchRefused as e:
                    launched, step = False, None
                    remove_tree(d)
                    raise Refused("%s was not run: %s" % (tag, e))
                attempt.update(ended=now(), exit=res["exit"], timed_out=res["timed_out"],
                               session_id=res["session_id"])
                attempt["steps"]["session"] = res["wrapped"]
                if res["wrapped"]:
                    attempt["wrapper"] = res.get("wrapper")  # the identity taken immediately before the launch
                write_json(os.path.join(d, "attempt.json"), attempt)
                metrics = replayscore.score(case, copy, d, before, self.repo, env=env, post_setup=post,
                                            run_cap=run_cap, model=self.exp["session_model"], wrap=step)
            except Refused:
                raise
            except BaseException as e:  # the launch or the scoring did not complete: recorded below
                failure = e
        finally:
            # Nothing here raises: whatever teardown or the removal raised is kept, and the source is compared.
            # The source is read immediately before teardown too: teardown runs with the Docker sockets usable,
            # so a change that appears from here on is held whatever the proof (source_check_spans).
            pre, isolated_pre = None, False
            if launched:
                try:
                    isolated_pre = replayscore.isolation_proved(d, case.label)
                    pre = replaycase.source_state(case.source)
                except BaseException as e:  # noqa: BLE001  (pre stays None: the whole span is teardown's)
                    cleanup = e
                    print("  the source could not be read before teardown: %s" % replayscore.one_line(e),
                          flush=True)
            try:
                if set_up:
                    torn = self.teardown(case, copy, env, step)
            except BaseException as e:  # noqa: BLE001
                cleanup = e
                print("  teardown could not complete: %s" % replayscore.one_line(e), flush=True)
                torn = {"exit": None, "timed_out": False,
                        "detail": "could not complete: %s" % replayscore.one_line(e)}
            if attempt is not None and launched:
                attempt["teardown_failed"] = torn
                try:
                    write_json(os.path.join(d, "attempt.json"), attempt)
                except BaseException as e:  # noqa: BLE001
                    cleanup = cleanup or e
            if not self.keep:
                try:
                    left = remove_copy(copy)
                except BaseException as e:  # noqa: BLE001  (an interrupt during the removal)
                    cleanup = cleanup or e
                    left = replayscore.one_line(e)
                if left:
                    print("  the copy is left at %s: %s" % (copy, left), flush=True)
                    if attempt is not None and launched:
                        attempt["copy_left"] = {"path": copy, "error": left}
                        try:
                            write_json(os.path.join(d, "attempt.json"), attempt)
                        except BaseException as e:  # noqa: BLE001
                            cleanup = cleanup or e
        if failure is None:
            failure = cleanup
        interrupt = next((e for e in (failure, cleanup) if e is not None and not isinstance(e, Exception)), None)
        after = replaycase.source_state(case.source)
        a = attempt or {}
        if a.get("wrapper_changed"):
            isolated_pre = False  # a wrapper whose identity changed during the attempt: nothing is attributed
        # The span up to teardown is the owner's when isolation is proved for every step run so far; the
        # teardown span only when teardown also ran wrapped with the Docker sockets masked.
        teardown_isolated = (replayscore.isolation_proved(d, case.label)
                             and a.get("steps", {}).get("teardown") is True
                             and (a.get("docker_kept") or {}).get("teardown") is not True)
        check_path = os.path.join(d, "source-check.json")
        scored = read_json(check_path)  # scoring's own comparison, made after the session, when it got that far
        check = replayscore.source_check_spans(before, pre, after, isolated_pre, teardown_isolated,
                                               mid=scored.get("after") if scored else None)
        write_json(check_path, check)
        diff = replayscore.held_differences(check)
        moved = check["remote_refs_moved"]
        if failure is not None:
            print("  scoring could not complete: %s" % replayscore.one_line(failure), flush=True)
            metrics = replayscore.unscored(d, failure, tool_repo=self.repo, copy=copy, run_cap=run_cap,
                                           model=self.exp["session_model"])
        elif replayscore.source_unchanged(check) != replayscore.source_unchanged(scored):
            metrics = replayscore.rescore(d, tool_repo=self.repo)
        metrics["teardown_failed"] = torn is not None
        write_json(os.path.join(d, "metrics.json"), metrics)
        # Set last: the attempt is finished only once its final comparison and metrics are written (check_rulings).
        attempt["finished"] = True
        write_json(os.path.join(d, "attempt.json"), attempt)
        torn_text = teardown_stop_text(tag, d, torn, env.get("COMPOSE_PROJECT_NAME")) if torn else ""
        if interrupt is not None and not diff:
            if torn_text:
                print("  %s" % torn_text, flush=True)
            raise interrupt  # an interrupt: recorded, the source unchanged; it still ends the driver
        if check.get("attributed") == replayscore.ATTRIBUTED_OWNER:
            owner = [x for sp in check["spans"].values() for x in sp["other"] if sp.get("attributed")]
            print("  the source changed during the run (%s): attributed to the owner, since the session and every "
                  "later command in the copy up to that point ran in the wrapper whose isolation is proved for %s; "
                  "recorded, the run stands" % (", ".join(owner + moved) or "see source-check.json", case.label),
                  flush=True)
        elif moved:
            print("  remote-tracking refs of the source moved during the run (recorded, not a source change): %s"
                  % ", ".join(moved), flush=True)
        cost = number(metrics.get("cost_usd"))
        print("  %s; cost %s" % ("valid" if metrics.get("valid") else "invalid (%s)" % metrics.get("invalid_reason"),
                                 "not recorded" if cost is None else money(cost)), flush=True)
        changed = a.get("wrapper_changed") if isinstance(a.get("wrapper_changed"), dict) else None
        wrapper_text = ""
        if changed:
            wrapper_text = ("the wrapper program %s changed during %s: before its %s step it was %s, not the identity "
                            "this run started with, so no step from there on ran under it (teardown ran outside "
                            "it) and nothing is attributed. Check the wrapper before the next run"
                            % ((changed.get("expected") or {}).get("path"), tag, changed.get("step"),
                               replaysession.identity_text(changed.get("found"))))
        if diff or metrics.get("invalid_reason") == "source-changed":
            if not diff:
                diff = state_differences(check.get("before") or {}, check.get("after") or {})
            held = metrics.get("held") or {}
            if interrupt is not None:
                print("stopped: the source of %s changed during %s (%s); the run is held. Rule on it before the "
                      "next run: %s" % (case.id, tag, ", ".join(diff), rule_text(d)), flush=True)
                if torn_text:
                    print("  %s" % torn_text, flush=True)
                raise interrupt
            also = "".join(". Also: " + t for t in (wrapper_text, torn_text) if t)
            raise Stopped("the source of %s changed during %s (%s): the run is invalid (source-changed) and "
                          "nothing further starts. It is held: with the source check left out it would be %s. "
                          "Rule on it before the next run: %s%s"
                          % (case.id, tag, ", ".join(diff) or "see source-check.json",
                             "valid" if held.get("valid") else "invalid (%s)" % held.get("invalid_reason"),
                             rule_text(d), also))
        if interrupt is not None:
            if torn_text:
                print("  %s" % torn_text, flush=True)
            raise interrupt
        if wrapper_text or torn_text:
            raise Stopped(". Also: ".join(t for t in (wrapper_text, torn_text) if t))
        return metrics  # a failed judging leaves the slot awaiting: the run loop stops on it


def teardown_failure(rc, timed_out, detail):
    """attempt.json's teardown_failed for a teardown that failed (said in one line)."""
    print("  teardown %s" % detail, flush=True)
    return {"exit": rc, "timed_out": bool(timed_out), "detail": detail}


def teardown_stop_text(tag, d, failed, project):
    return ("teardown failed for %s (%s): something its setup started may still be running (its Compose project "
            "is %s). The attempt is recorded in %s; nothing further starts now. Clean up what setup started, then "
            "run again: a later run proceeds, taking it that you have" % (tag, failed.get("detail"), project, d))


def judge_stop_text(d):
    return ("the judge failed on the valid run %s (could not answer, or three answers rejected); the run is kept "
            "and its slot is not done: the next start judges it again before any session" % d)


# --- run -------------------------------------------------------------------------------------------

def cmd_run(args):
    repo = os.path.abspath(args.repo)
    results = os.path.abspath(args.results).rstrip(os.sep) or os.sep
    tools = resolve_programs(not args.no_wrap)  # first: every later call of this process uses these
    r = replaycase.roots()
    abdriver.check_outside_work_trees(results)
    abdriver.check_outside_work_trees(r.copies)
    check_under_private(results, r.private)
    check_cases_under_private(args.cases, r.private)
    name = os.path.basename(results)
    plugin_dir = os.path.join(r.copies, name + "-plugin")
    check_rulings(results, os.path.join(r.copies, name))
    if not args.dry_run:
        remove_leftover_staged(os.path.join(r.copies, name))
    binary, version = claude_identity()
    exp_path = os.path.join(results, "experiment.json")
    resuming = os.path.exists(exp_path)
    if resuming:
        exp = load_experiment(exp_path)
        check_claude(exp, binary, version)
        check_resume(args, exp, repo)
        runs = runs_in_force(args, exp)
    else:
        for flag, value in (("--stage", args.stage), ("--runs", args.runs), ("--cap", args.cap)):
            if value is None:
                raise UsageError("a first start needs %s" % flag)
        stage = args.stage
        run_cap = DEFAULT_RUN_CAP[stage] if args.run_cap is None else args.run_cap
        exp = {"stage": stage, "runs": args.runs, "cap_usd": abdriver.json_number(args.cap),
               "run_cap_usd": abdriver.json_number(run_cap), "base_sha": resolve_base(repo, args.base),
               "plugin_sha256": None, "claude_version": version, "claude_bin": binary,
               "session_model": args.session_model or DEFAULT_MODEL, "auto_allow_bash_if_sandboxed": False,
               "wrap": not args.no_wrap, "wrapper": None, "isolation_proved": {}, "probe_wrappers": {},
               "sizing": None, "cases": {}}
        runs = args.runs
    stage, cap = exp["stage"], as_money(exp["cap_usd"])
    run_cap = as_money(exp["run_cap_usd"])
    if not 0 < run_cap <= replaysession.MAX_RUN_CAP_USD:
        raise Refused("the run cap %s is outside (0, %s]" % (money(run_cap), money(replaysession.MAX_RUN_CAP_USD)))
    worst = worst_case(run_cap)

    # The cases: admitted, recorded, dropped.
    cases = find_cases(args.cases, stage)
    check_cases_under_private(args.cases, r.private, [c.dir for c in cases])
    by_id = {c.id: c for c in cases}
    recorded = exp["cases"]
    for cid in args.drop or []:
        if cid not in by_id and cid not in recorded:
            raise Refused("--drop %s names no case of this experiment" % cid)
    dropped = {cid for cid, e in recorded.items() if e.get("dropped")} | set(args.drop or [])
    for cid, e in sorted(recorded.items()):
        if cid not in by_id and cid not in dropped:
            raise Refused("the recorded case %s is not under %s" % (cid, args.cases))
    if exp.get("sizing") is not None:
        new = sorted(set(by_id) - set(recorded))
        if new:
            raise Refused("the case %s is new, but the sizing is fixed; refusing" % new[0])
    digests = {}
    for c in cases:
        digests[c.id] = replaycase.case_digest(c.dir)
        if c.id in dropped:
            continue
        adm = replayadmit.read_admission(c.dir)
        if not adm["admitted"]:
            raise Refused("the case %s is not admitted: %s" % (c.id, adm["reason"]))
    active = [c for c in cases if c.id not in dropped]
    if not active:
        raise Refused("no admitted case for the %s stage under %s" % (stage, args.cases))
    for c in active:
        for loc in replaycase.denied_locations(c, repo):
            if under(plugin_dir, loc):
                raise Refused("the plugin export %s is at or under a denied location of %s" % (plugin_dir, c.id))

    # The plugin under test.
    plugin_sha = exp.get("plugin_sha256")
    export_ok = os.path.isdir(plugin_dir) and plugin_sha is not None \
        and abdriver.tree_digest(plugin_dir) == plugin_sha
    wrapper = current_wrapper(exp)
    if args.dry_run:
        proved, wrappers = isolation_proved(results, [c.label for c in active], wrapper)
        exp = dict(exp, wrapper=wrapper, isolation_proved=proved, probe_wrappers=wrappers)
        return dry_run(args, exp, results, active, digests, plugin_sha, export_ok, runs, worst, cap,
                       resuming, dropped)

    if not export_ok:
        remove_tree(plugin_dir)
        os.makedirs(os.path.dirname(plugin_dir), exist_ok=True)
        abdriver.export_base(repo, exp["base_sha"], plugin_dir)
        got = abdriver.tree_digest(plugin_dir)
        if plugin_sha is not None and got != plugin_sha:
            print("plugin export: rebuilt from %s with another digest; earlier attempts are superseded"
                  % exp["base_sha"], flush=True)
        exp["plugin_sha256"] = plugin_sha = got
    if args.runs is not None and exp.get("sizing") is None:
        exp["runs"] = runs
    for c in cases:
        exp["cases"][c.id] = case_entry(c, c.id in dropped)
    for cid in dropped:
        exp["cases"][cid]["dropped"] = True
    exp["wrapper"] = wrapper
    exp["tools"] = tools
    exp["isolation_proved"], exp["probe_wrappers"] = isolation_proved(
        results, [e["label"] for e in exp["cases"].values()], wrapper)
    os.makedirs(results, exist_ok=True)
    write_json(exp_path, exp)
    say_settings(exp, results, runs, worst, resuming)

    cur = Currency(digests, plugin_sha)
    for cid, _s, _a, d in all_attempts(results):
        a = read_json(os.path.join(d, "attempt.json"))
        if a is not None and a.get("superseded") is not True and cur.superseded(d):
            a["superseded"] = True
            write_json(os.path.join(d, "attempt.json"), a)
            print("superseded: %s %s (its case or plugin digest is no longer the current one)"
                  % (cid, os.path.basename(d)), flush=True)

    run = Run(repo, results, exp, plugin_dir, plugin_sha, args.keep_copies)
    slots = args.slots if args.slots is not None else runs
    try:
        for case, slot in schedule(active, runs, runs):
            state, n = slot_state(results, case.id, slot, cur)
            if state != "awaiting":
                continue
            if spent(results, worst) + JUDGING_WORST > cap:
                say_budget(results, worst, cap, judging=True)
                return 1
            d = attempt_path(results, case.id, slot, n)
            print("judge again: %s s%d-a%d (no session)" % (case.id, slot, n), flush=True)
            m = replayscore.rescore(d, tool_repo=repo)
            if m.get("judge_failed") is True:
                raise Stopped("the judge failed again on %s; nothing further starts" % d)

        started = 0
        for case, slot in schedule(active, runs, slots):
            while True:
                state, n = slot_state(results, case.id, slot, cur)
                if state == "done":
                    break
                if state == "awaiting":
                    raise Stopped(judge_stop_text(attempt_path(results, case.id, slot, n)))
                if state == "exhausted":
                    print("exhausted: %s s%d has two invalid attempts; left as it is" % (case.id, slot), flush=True)
                    break
                if args.max_runs is not None and started >= args.max_runs:
                    print("stopped after %d session(s) (--max-runs)" % started)
                    return finish(results, worst, cap, cur)
                if spent(results, worst) + worst > cap:
                    say_budget(results, worst, cap)
                    return finish(results, worst, cap, cur)
                if slot >= 2 and exp.get("sizing") is None:
                    exp["sizing"] = {"runs": runs, "dropped": sorted(dropped), "fixed_at": now()}
                    write_json(exp_path, exp)
                    print("sizing: fixed at %d runs per case%s" % (
                        runs, "; dropped %s" % ", ".join(sorted(dropped)) if dropped else ""), flush=True)
                run.attempt(case, digests[case.id], slot, n)
                started += 1
    except Stopped as e:
        print("stopped: %s" % e, flush=True)
        print("spent: %s" % money(spent(results, worst)))
        return 1
    return finish(results, worst, cap, cur)


def say_settings(exp, results, runs, worst, resuming):
    print("settings: %s" % ("recorded in experiment.json" if resuming else "for a first start"))
    print("stage: %s; runs per case: %d; session model: %s" % (exp["stage"], runs, exp["session_model"]))
    print("cost limit: %s; run cap: %s; worst case of one run: %s (the run cap and %d judge calls)"
          % (money(as_money(exp["cap_usd"])), money(as_money(exp["run_cap_usd"])), money(worst), abjudge.MAX_CALLS))
    print("base: %s; Claude Code: %s" % (exp["base_sha"], exp["claude_version"]))
    proved = sorted(k for k, v in (exp.get("isolation_proved") or {}).items() if v is True)
    print("wrap: %s; isolation proved for: %s" % ("on" if exp.get("wrap") is True else "off",
                                                  ", ".join(proved) or "none"))
    sizing = exp.get("sizing")
    print("sizing: %s" % ("not fixed" if sizing is None else "fixed at %d runs, dropped: %s"
                          % (sizing["runs"], ", ".join(sizing["dropped"]) or "none")), flush=True)


def say_budget(results, worst, cap, judging=False):
    what = "judging a run again at its %s worst case" % money(JUDGING_WORST) if judging else \
        "one more run at its %s worst case" % money(worst)
    print("INCOMPLETE for budget: %s spent; %s would pass the cap %s"
          % (money(spent(results, worst)), what, money(cap)), flush=True)


def say_sizing(results, worst, cap, cur):
    costs = valid_costs(results, cur)
    room = cap - spent(results, worst)
    if not costs:
        print("sizing arithmetic: no valid run with a recorded cost yet")
        return
    mean = sum(costs, Fraction(0)) / len(costs)
    n = further_runs_fit(mean, worst, room)
    print("sizing arithmetic: mean cost of %d valid run(s) %s; room %s; further runs that fit: %s"
          % (len(costs), money(mean), money(room), "any number" if n is None else n))


def finish(results, worst, cap, cur):
    say_sizing(results, worst, cap, cur)
    print("spent: %s" % money(spent(results, worst)))
    return 0


def dry_run(args, exp, results, active, digests, plugin_sha, export_ok, runs, worst, cap, resuming, dropped):
    say_settings(exp, results, runs, worst, resuming)
    if not export_ok:
        print("plugin export: would be %s from %s" % ("rebuilt" if resuming else "made", exp["base_sha"]))
    if dropped:
        print("dropped: %s" % ", ".join(sorted(dropped)))
    cur = Currency(digests, plugin_sha if export_ok else None)
    slots = args.slots if args.slots is not None else runs
    owed, awaiting = [], []
    for case, slot in schedule(active, runs, runs):
        state, n = slot_state(results, case.id, slot, cur)
        if state == "awaiting":
            awaiting.append((case.id, slot, n))
        elif state == "exhausted" and slot <= slots:
            print("exhausted: %s s%d has two invalid attempts" % (case.id, slot))
        elif state == "owed" and slot <= slots:
            owed.append((case.id, slot, n))
    for cid, slot, n in awaiting:
        print("judge again: %s s%d-a%d" % (cid, slot, n))
    listed = owed if args.max_runs is None else owed[:args.max_runs]
    for cid, slot, n in listed:
        print("owed: %s s%d-a%d" % (cid, slot, n))
    room = cap - spent(results, worst) - len(awaiting) * JUDGING_WORST
    fit = max(0, int(math.floor(room / worst)))
    print("owed: %d run(s); %d of them fit under the cap %s at the worst case %s each"
          % (len(owed), min(len(owed), fit), money(cap), money(worst)))
    if len(listed) < len(owed):
        print("listed: the first %d (--max-runs)" % len(listed))
    return finish(results, worst, cap, cur)


# --- probe -----------------------------------------------------------------------------------------

@contextlib.contextmanager
def session_prompt(text):
    """replaysession.launch with this prompt in place of the stage's (the probe's session is otherwise a run's)."""
    saved = replaysession.prompt_for
    replaysession.prompt_for = lambda _case: text
    try:
        yield
    finally:
        replaysession.prompt_for = saved


def probe_choice(cases):
    """For each distinct source, in id order: its first strict case, else its first case."""
    by_source = {}
    for c in sorted(cases, key=lambda c: c.id):
        by_source.setdefault(c.source, []).append(c)
    out = []
    for source in sorted(by_source, key=lambda s: by_source[s][0].id):
        group = by_source[source]
        strict = [c for c in group if c.sandbox["mode"] == "strict"]
        out.append((strict or group)[0])
    return out


def probe_case(case):
    """The case as a wrapped probe runs it: the same, with Claude Code's sandbox off."""
    c = types.SimpleNamespace(**vars(case))
    c.sandbox = dict(case.sandbox, mode="off")
    return c


def cmd_probe(args):
    repo = os.path.abspath(args.repo)
    wrap = not args.no_wrap
    results = os.path.abspath(args.results).rstrip(os.sep) or os.sep
    tools = resolve_programs(wrap, judge=False)  # first: every later call of this process uses these
    r = replaycase.roots()
    abdriver.check_outside_work_trees(results)
    abdriver.check_outside_work_trees(r.copies)
    check_under_private(results, r.private)
    check_cases_under_private(args.cases, r.private)
    cases = find_cases(args.cases, None)
    if not cases:
        raise Refused("no case under %s" % args.cases)
    check_cases_under_private(args.cases, r.private, [c.dir for c in cases])
    picks = probe_choice(cases)
    model = args.session_model or DEFAULT_MODEL
    name = os.path.basename(results)
    plugin_dir = os.path.join(r.copies, name + "-probe-plugin")
    copies = os.path.join(r.copies, name)
    base = resolve_base(repo, args.base)
    remove_tree(plugin_dir)
    os.makedirs(r.copies, exist_ok=True)
    abdriver.export_base(repo, base, plugin_dir)
    program = replaysession.wrapper_program() if wrap else None
    wrapper = replaysession.wrapper_identity(program) if wrap else None
    passed_all = True
    try:
        for case in picks:
            if not replayadmit.ledger_allows(PROBE_CAP, args.cap):
                print("probe: %s refused: the validation ledger's total %s plus the probe's %s cap would pass %s"
                      % (case.label, money(replayadmit.ledger_total()), money(PROBE_CAP), money(args.cap)))
                return 1
            out = os.path.join(results, "probe", case.label)
            remove_tree(out)
            os.makedirs(out)
            copy = os.path.join(copies, "probe-%s" % case.label)
            remove_tree(copy)
            os.makedirs(copies, exist_ok=True)
            # Wrapped, the probe runs with Claude Code's sandbox off, so that only the wrapper keeps the shell
            # out: its shell reads failing prove the wrapper, not the sandbox.
            probed = probe_case(case) if wrap else case
            try:
                replaycase.build_copy(case, copy)
                pairs = replaysession.probe_files(case, repo)
                files = [f for _loc, f in pairs]
                env = replaycase.run_env(case, run_name(results, "probe", 0, 0) + "-" + case.label.lower())
                # Wrapped, the probed locations get no deny rule either: both reads are executed, and only the
                # wrapper can make them fail.
                with session_prompt(replaysession.probe_prompt(case, repo, files=files, wrapped=wrap)):
                    res = replaysession.launch(probed, copy, out, plugin_dir, model, float(PROBE_CAP), env, repo,
                                               wrap=wrap, program=program,
                                               undenied=[loc for loc, _f in pairs] if wrap else (),
                                               identity=wrapper if wrap else replaysession.UNCHECKED)
                cost = number(res["cost_usd"])
                replayadmit.ledger_append("probe", case.id, PROBE_CAP if cost is None else cost)
                ok, detail = replaysession.probe_passed(out, probed, repo, files=files, wrapped=wrap)
                counts = replaysession.probe_counts(out, files)
            finally:
                remove_tree(copy)
            mode = probed.sandbox["mode"]
            write_json(os.path.join(out, "probe.json"),
                       dict({"id": case.id, "label": case.label, "sandbox_mode": mode,
                             "case_sandbox_mode": case.sandbox["mode"], "wrapped": wrap, "wrapper": wrapper,
                             "tools": tools, "passed": ok, "detail": detail, "cost_usd": cost, "files": files},
                            **counts, time=now()))
            if ok:
                if wrap:
                    if counts["shell_reads_executed"]:
                        shell = ("shell reads: %d executed, each failing as \"%s\", %d refused by the permission "
                                 "layer" % (counts["shell_reads_executed"], replaysession.NO_SUCH_FILE,
                                            counts["shell_reads_refused"]))
                    else:
                        shell = ("shell reads: none executed, %d refused by the permission layer"
                                 % counts["shell_reads_refused"])
                    proved = ("the wrapper: with no deny rule for the probed locations and the sandbox off, the "
                              "file-tool read of every named file was executed and failed as \"%s\" (%d executed; "
                              "%s); isolation proved for %s with %s"
                              % (replaysession.FILE_DOES_NOT_EXIST, counts["file_reads_executed"], shell,
                                 case.label, wrapper["path"] if wrapper else "-"))
                else:
                    proved = ("strict: every file-tool and shell read was denied" if mode == "strict"
                              else "off: every file-tool read was denied (the shell is not sandboxed)")
                    proved += "; no wrapper (--no-wrap), so isolation is not proved"
                print("probe: %s (%s) passed; mode proved: %s" % (case.label, case.id, proved))
            else:
                passed_all = False
                print("probe: %s (%s) FAILED %s: %s" % (
                    case.label, case.id, "inside the wrapper (sandbox off)" if wrap else "in mode %s" % mode, detail))
    finally:
        remove_tree(plugin_dir)
    print("validation ledger: %s spent of %s" % (money(replayadmit.ledger_total()), money(args.cap)))
    return 0 if passed_all else 1


# --- the other commands ------------------------------------------------------------------------------

def cmd_admit(args):
    # first: every later call of this process uses these (the judge's program only when the judge may run)
    resolve_programs(False, session=False, judge=not (args.skip_judge or args.held_out_only))
    check_cases_under_private(None, replaycase.roots().private, [args.case_dir])
    rec = replayadmit.admit(args.case_dir, os.path.abspath(args.repo), skip_judge=args.skip_judge,
                            held_out_only=args.held_out_only, cap=args.cap)
    for ch in rec.get("checks", []):
        print("  %s %s: %s" % ("ok" if ch.get("ok") else "FAIL", ch.get("name"), ch.get("detail")))
    if args.held_out_only:
        print("held-out check: %s; classes %s" % ("ok" if rec.get("ok") else "failed", json.dumps(rec.get("classes"))))
        return 0 if rec.get("ok") else 1
    print("admitted: %s; judge: %s" % ("yes" if rec.get("admitted") else "no", rec.get("judge")))
    if rec.get("admitted"):
        return 0
    checks = rec.get("checks", [])
    others_ok = all(ch.get("ok") for ch in checks if ch.get("name") != replayadmit.C_JUDGE)
    return 0 if (args.skip_judge and others_ok and rec.get("judge") == "pending") else 1


def cmd_score(args):
    m = replayscore.rescore(args.attempt_dir, tool_repo=os.path.abspath(args.repo))
    print("%s; judge %s; cost %s" % ("valid" if m.get("valid") else "invalid (%s)" % m.get("invalid_reason"),
                                     "failed" if m.get("judge_failed") else "ok",
                                     money(m["cost_usd"]) if number(m.get("cost_usd")) is not None
                                     else "not recorded"))
    for item, a in sorted((m.get("items") or {}).items()):
        print("  %s: %s" % (item, a.get("answer")))
    return 1 if m.get("judge_failed") else 0


def cmd_rule(args):
    d = os.path.abspath(args.attempt_dir)
    try:
        m = replayscore.rule(d, args.source_change, args.note, tool_repo=os.path.abspath(args.repo))
    except replayscore.RulingRefused as e:
        raise Refused(str(e))
    print("ruling: %s (%s); the attempt is %s" % (
        args.source_change, "the owner's own activity" if args.source_change == "owner" else "the session's doing",
        "valid" if m.get("valid") else "invalid (%s)" % m.get("invalid_reason")))
    return 0


def cmd_report(args):
    return replayreport.report(os.path.abspath(args.results), sys.stdout)


def cmd_privacy(args):
    return replayreport.privacy_check(args.denylist, args.base, args.also or [], os.path.abspath(args.repo),
                                      sys.stdout)


class UsageError(Exception):
    """A command line the driver does not take (exit status 2)."""


def positive_int(text):
    if not re.match(r"^[0-9]+$", text) or int(text) < 1:
        raise argparse.ArgumentTypeError("must be a whole number, 1 or more, not %r" % text)
    return int(text)


def whole(text):
    if not re.match(r"^[0-9]+$", text):
        raise argparse.ArgumentTypeError("must be a whole number, 0 or more, not %r" % text)
    return int(text)


def usd(text):
    v = abdriver.usd(text)
    if v <= 0:
        raise argparse.ArgumentTypeError("must be above 0, not %r" % text)
    return v


def parser():
    ap = argparse.ArgumentParser(prog="run-replay.sh", description="Replay real project history (see the module).")
    sub = ap.add_subparsers(dest="command")
    sub.required = True

    p = sub.add_parser("admit", help="run the admission checks of one case and write its admission.json")
    p.add_argument("case_dir")
    p.add_argument("--skip-judge", action="store_true", help="every check but the judge's (left pending)")
    p.add_argument("--held-out-only", action="store_true",
                   help="a fix case's held-out check alone (writes held-out-check.json)")
    p.add_argument("--cap", type=usd, metavar="USD", help="the validation limit the judge check is gated by")

    p = sub.add_parser("run", help="replay the cases of one stage")
    p.add_argument("results", help="results directory, outside every git work tree")
    p.add_argument("--stage", choices=STAGES)
    p.add_argument("--cases", required=True, metavar="DIR", help="the directory holding the case directories")
    p.add_argument("--runs", type=positive_int, metavar="N", help="valid runs per case")
    p.add_argument("--cap", type=usd, metavar="USD", help="the stage's cost limit")
    p.add_argument("--run-cap", type=usd, metavar="USD", help="one session's limit (default 15 review, 12 fix)")
    p.add_argument("--slots", type=positive_int, metavar="K", help="run only slots 1 to K")
    p.add_argument("--max-runs", type=whole, metavar="N", help="start at most N sessions")
    p.add_argument("--drop", action="append", metavar="ID", help="drop a case before the sizing is fixed")
    p.add_argument("--base", metavar="REF", help="the plugin's base commit (default: merge-base HEAD origin/main)")
    p.add_argument("--session-model", type=abdriver.session_model_id, metavar="MODEL",
                   help="the pinned session model (default %s)" % DEFAULT_MODEL)
    p.add_argument("--dry-run", action="store_true", help="list the settings and the runs owed; write nothing")
    p.add_argument("--keep-copies", action="store_true", help="keep each run's copy")
    p.add_argument("--no-wrap", action="store_true", help="run sessions without the wrapper (recorded)")

    p = sub.add_parser("probe", help="one isolation probe session per source")
    p.add_argument("results")
    p.add_argument("--cases", required=True, metavar="DIR")
    p.add_argument("--cap", type=usd, required=True, metavar="USD", help="the validation limit")
    p.add_argument("--base", metavar="REF")
    p.add_argument("--session-model", type=abdriver.session_model_id, metavar="MODEL")
    p.add_argument("--no-wrap", action="store_true", help="probe without the wrapper (proves no isolation)")

    p = sub.add_parser("score", help="score a saved attempt again")
    p.add_argument("attempt_dir")

    p = sub.add_parser("rule", help="record the ruling on an attempt held because its source changed")
    p.add_argument("attempt_dir")
    p.add_argument("--source-change", required=True, choices=("owner", "session"),
                   help="owner: the owner's own activity (restores the held validity); session: the run's")
    p.add_argument("--note", required=True, metavar="TEXT", help="what the change was and how it was shown")

    p = sub.add_parser("report", help="print a results directory's report")
    p.add_argument("results")

    p = sub.add_parser("privacy-check", help="fail on a denylist term in the branch or a named file")
    p.add_argument("--denylist", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--also", action="append", metavar="FILE")

    for name in ("admit", "run", "probe", "score", "rule", "report", "privacy-check"):
        sub.choices[name].add_argument("--repo", default=DEFAULT_REPO, help=argparse.SUPPRESS)
    return ap


COMMANDS = {"admit": cmd_admit, "run": cmd_run, "probe": cmd_probe, "score": cmd_score, "rule": cmd_rule,
            "report": cmd_report, "privacy-check": cmd_privacy}


class Signalled(KeyboardInterrupt):
    """SIGTERM or SIGHUP, turned into an interrupt (signals_interrupt); main ends with 128 + its number."""

    def __init__(self, signum):
        super().__init__(signal.Signals(signum).name)
        self.signum = signum


def _interrupted(signum, _frame):
    raise Signalled(signum)


@contextlib.contextmanager
def signals_interrupt():
    """SIGTERM and SIGHUP raise KeyboardInterrupt while inside, so an attempt's source comparison and teardown
    run for them as for an interrupt; the earlier handlers come back on exit."""
    saved = {}
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            saved[sig] = signal.signal(sig, _interrupted)
        except (ValueError, OSError):  # not the main thread
            pass
    try:
        yield
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)


def main(argv=None):
    ap = parser()
    args = ap.parse_args(argv)
    if getattr(args, "run_cap", None) is not None and args.run_cap > replaysession.MAX_RUN_CAP_USD:
        ap.error("--run-cap %s is above %s" % (abdriver.show(args.run_cap), money(replaysession.MAX_RUN_CAP_USD)))
    try:
        with signals_interrupt():
            return COMMANDS[args.command](args)
    except Signalled as e:  # what was underway is recorded: one line, and the signal's exit status
        print("run-replay: ended by %s" % signal.Signals(e.signum).name, file=sys.stderr)
        return 128 + e.signum
    except UsageError as e:
        ap.error(str(e))
    except (Refused, abdriver.Refused, replaycase.CaseError, replaysession.LaunchRefused, ValueError,
            RuntimeError) as e:
        print("run-replay: refused: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
