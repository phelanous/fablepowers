"""The implementer A/B experiment driver (run through tests/evals/run-ab.sh).

    python3 -I tests/evals/lib/abdriver.py <results-dir> [--dry-run] [--max-runs N] [--base <ref>]

Builds two arms beside the results directory (<results>-arms/baseline and
<results>-arms/candidate): plain exports of the base commit with no git
metadata and without its top-level tests/ and docs/ (a session loads neither,
and both hold the answers), the candidate with this checkout's
agents/implementer.md. The first start keeps a copy of that seat text in the
results directory (candidate-seat.md) and pins its sha256 and the baseline
tree's digest in experiment.json; an arm that exists must match them, and a
missing arm is rebuilt, the candidate from the stored copy whatever this
checkout's seat now says. It then runs every owed cell through
tests/evals/run-eval.sh in the fixed run order, one at a time, from the
neutral working directory /, while the recorded cost leaves room for one more
capped run. Earlier attempts are read from the results directory, so the same
command resumes an interrupted experiment. The driver never launches the
comparison, and the only arms it removes are ones it built in the same call
when that call is refused. It prints the comparison command at the end, and
the clean-up command for the arms once no run is owed or none can fit the
budget any more.

Env: CLAUDE_BIN (default claude); AB_RUNNER (the runner script, default this
checkout's tests/evals/run-eval.sh; the tests stub it). --repo points the driver
at another checkout (the tests use temporary repositories).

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
SLOTS = (1, 2, 3)
MAX_ATTEMPTS = 2
CAP_USD = Fraction(45)
RESERVE_USD = Fraction(3)
RUN_CAP_USD = Fraction(2)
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


def git(args, cwd, env=None):
    p = subprocess.run(["git"] + list(args), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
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
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_CEILING_DIRECTORIES")}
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


def run_order():
    """(fixture, arm, slot) in the contract's order."""
    for slot in SLOTS:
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


def owed_runs(results):
    """(fixture, arm, slot, attempt) of every run owed, in the run order."""
    out = []
    for fixture, arm, slot in run_order():
        attempt = owed_attempt(results, fixture, arm, slot)
        if attempt:
            out.append((fixture, arm, slot, attempt))
    return out


def budget_allows(results):
    return spent(results) + RUN_CAP_USD <= CAP_USD - RESERVE_USD


def runs_that_fit(results):
    """How many more runs fit under the limit if each costs its cap."""
    room = CAP_USD - RESERVE_USD - spent(results)
    return max(0, math.floor(room / RUN_CAP_USD))


def say_budget_stop(results):
    print("INCOMPLETE for budget: %s spent; one more run at its %s cap would pass %s"
          % (money(spent(results)), money(RUN_CAP_USD), money(CAP_USD - RESERVE_USD)))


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
    p = subprocess.run(["git", "archive", "--format=tar", base], cwd=repo, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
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


def build_arm(repo, path, base, seat_text=None):
    """Export the base to path (the candidate with seat_text, bytes, as its seat), all or nothing."""
    partial = path + ".partial"
    remove_tree(partial)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        export_base(repo, base, partial)
        if seat_text is not None:
            with open(os.path.join(partial, SEAT), "wb") as f:
                f.write(seat_text)
        os.rename(partial, path)
    finally:
        remove_tree(partial)
    print("built arm %s" % path)


def pin_problems(repo, arms, exp):
    """How the arms differ from the pins recorded in exp; empty when they match."""
    problems = []
    baseline, candidate = os.path.join(arms, "baseline"), os.path.join(arms, "candidate")
    entries = tree_entries(baseline)
    got = entries_digest(entries)
    if got != exp["baseline_tree_sha256"]:
        # Name the paths: compare with a fresh export of the recorded base.
        fresh = os.path.join(arms, ".verify")
        remove_tree(fresh)
        try:
            export_base(repo, exp["base_commit"], fresh)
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
    if got != exp["seat_sha256"]:
        problems.append("the candidate arm's %s has sha256 %s, not the recorded %s"
                        % (SEAT, got, exp["seat_sha256"]))
    return problems


def refuse_on(problems, what):
    if problems:
        raise Refused(what + ": " + "; ".join(problems))


def stored_seat(results, exp):
    """The stored candidate seat's bytes, or None for an experiment recorded before the copy."""
    if "seat_copy" not in exp:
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
    existed rebuilds it from this checkout's seat, which must then still match the pin."""
    missing = [arm for arm in ARMS if not os.path.lexists(os.path.join(arms, arm))]
    seat_text = stored_seat(results, exp)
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
            build_arm(repo, path, exp["base_commit"], seat_text if arm == "candidate" else None)
            built.append(path)
        refuse_on(pin_problems(repo, arms, exp), "the arms do not match the experiment")
    except BaseException:
        for path in built:  # a rebuilt arm that does not match is not left behind
            remove_tree(path)
        raise


def first_arms(repo, arms, base, seat_text):
    """First start: build both arms; on a refusal remove what this call built. Returns the pins."""
    for arm in ARMS:
        if os.path.lexists(os.path.join(arms, arm)):
            raise Refused("%s exists but no experiment.json records it; remove it to start"
                          % os.path.join(arms, arm))
    made_arms = not os.path.lexists(arms)
    baseline, candidate = os.path.join(arms, "baseline"), os.path.join(arms, "candidate")
    try:
        build_arm(repo, baseline, base)
        build_arm(repo, candidate, base, seat_text=seat_text)
        refuse_on(check_arms(baseline, candidate), "the arms are not clean")
        return {"seat_sha256": sha256_file(os.path.join(candidate, SEAT)),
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


def run_cell(repo, runner, results, arms, version, fixture, arm, slot, attempt):
    out = attempt_dir(results, fixture, arm, slot, attempt)
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ)
    env.update({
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
        ref = args.base if args.base is not None else "origin/main"
        base = merge_base(repo, ref)
        print("base commit: %s (merge-base of HEAD and %s)" % (base, ref))
    print("claude version: %s" % version)

    if args.dry_run:
        owed = owed_runs(results)
        listed = owed if args.max_runs is None else owed[:args.max_runs]
        for fixture, arm, slot, attempt in listed:
            print("%s %s s%d-a%d" % (fixture, arm, slot, attempt))
        fit = runs_that_fit(results)
        print("owed: %d run(s); %d of them fit under the cost limit if each costs its %s cap"
              % (len(owed), min(len(owed), fit), money(RUN_CAP_USD)))
        if len(listed) < len(owed):
            print("listed: the first %d (--max-runs)" % len(listed))
        if owed and fit == 0:  # the real run would stop before the next owed run
            say_budget_stop(results)
        print("spent: %s" % money(spent(results)))
        return 0

    if resuming:
        lacking = [k for k in PINS if not isinstance(exp.get(k), str)]
        if lacking:
            raise Refused("%s predates the arm pins (it lacks %s), so this driver cannot check its arms; "
                          "--dry-run and ab-compare.py still read it, but a resume needs a new results "
                          "directory" % (exp_path, ", ".join(lacking)))
        ensure_arms(repo, arms, results, exp)
    else:
        seat_text = read_seat(os.path.join(repo, SEAT))
        pins = first_arms(repo, arms, base, seat_text)
        exp = {"base_commit": base, "claude_version": version, "cap_usd": int(CAP_USD),
               "reserve_usd": int(RESERVE_USD), "run_cap_usd": int(RUN_CAP_USD)}
        exp.update(pins)
        exp["seat_copy"] = SEAT_COPY
        os.makedirs(results, exist_ok=True)
        write_bytes(os.path.join(results, SEAT_COPY), seat_text)  # before experiment.json names it
        write_json(exp_path, exp)

    runner = os.path.abspath(os.environ.get("AB_RUNNER") or os.path.join(repo, "tests", "evals", "run-eval.sh"))
    started = 0
    stopped = False
    for fixture, arm, slot in run_order():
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
            if not budget_allows(results):
                say_budget_stop(results)
                stopped = True
                break
            refuse_on(check_arms(os.path.join(arms, "baseline"), os.path.join(arms, "candidate")),
                      "the arms are not clean")
            refuse_on(pin_problems(repo, arms, exp), "the arms do not match the experiment")
            run_cell(repo, runner, results, arms, version, fixture, arm, slot, attempt)
            started += 1
        if stopped:
            break

    print("spent: %s" % money(spent(results)))
    print("candidate arm: %s" % os.path.join(arms, "candidate"))
    print("compare: python3 -I %s %s" % (os.path.join(repo, "tests", "evals", "ab-compare.py"), results))
    # While a run is owed and could still fit, the arms are kept for the resume.
    if not owed_runs(results) or not budget_allows(results):
        print("clean up: rm -rf -- %s" % shlex.quote(arms))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="run-ab.sh", description="Run the implementer A/B experiment.")
    ap.add_argument("results", help="results directory, outside every git work tree")
    ap.add_argument("--dry-run", action="store_true",
                    help="list the runs owed and how many fit under the cost limit; write and build nothing")
    ap.add_argument("--max-runs", type=int, metavar="N", help="start at most N runs, then stop (with --dry-run: list at most N)")
    ap.add_argument("--base", metavar="REF", help="base ref (default origin/main); merge-base with HEAD")
    ap.add_argument("--repo", default=DEFAULT_REPO, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.max_runs is not None and args.max_runs < 0:
        ap.error("--max-runs must be 0 or more")
    try:
        return drive(args)
    except Refused as e:
        print("run-ab: refused: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
