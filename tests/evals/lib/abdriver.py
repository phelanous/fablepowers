"""The implementer A/B experiment driver (run through tests/evals/run-ab.sh).

    python3 -I tests/evals/lib/abdriver.py <results-dir> [--dry-run] [--max-runs N] [--base <ref>]

Builds two clean arm worktrees of the base commit beside the results directory
(<results>-arms/baseline and <results>-arms/candidate, the candidate with this
checkout's agents/implementer.md), then runs every owed cell through
tests/evals/run-eval.sh in the fixed run order, one at a time, while the
recorded cost leaves room for one more capped run. Earlier attempts are read
from the results directory, so the same command resumes an interrupted
experiment. The driver never launches the comparison and never removes the
arms; it prints the commands for both at the end.

Env: CLAUDE_BIN (default claude); AB_RUNNER (the runner script, default this
checkout's tests/evals/run-eval.sh; the tests stub it). --repo points the driver
at another checkout (the tests use temporary repositories).

Exit status: 0 on a normal stop (done, --max-runs reached, or the budget
reached, which prints INCOMPLETE), 1 on a refusal, 2 on a usage error.
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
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


def budget_allows(results):
    return spent(results) + RUN_CAP_USD <= CAP_USD - RESERVE_USD


def say_budget_stop(results):
    print("INCOMPLETE for budget: %s spent; one more run at its %s cap would pass %s"
          % (money(spent(results)), money(RUN_CAP_USD), money(CAP_USD - RESERVE_USD)))


# --- arms ---------------------------------------------------------------------------------

def tree_entries(root):
    """{relative path: (kind, payload)} over everything under root but the top-level .git."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        if rel_dir == ".":
            dirnames[:] = [n for n in dirnames if n != ".git"]
            filenames = [n for n in filenames if n != ".git"]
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


def check_arms(baseline, candidate):
    """Problems with the two arm directories; empty when only the seat file differs."""
    problems = []
    a, b = tree_entries(baseline), tree_entries(candidate)
    differing = sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p))
    others = [p for p in differing if p != SEAT]
    if others:
        problems.append("the arms differ outside %s: %s" % (SEAT, ", ".join(others)))
    if SEAT not in differing:
        problems.append("%s does not differ between the arms" % SEAT)
    for name, entries in (("baseline", a), ("candidate", b)):
        for p, (kind, _) in sorted(entries.items()):
            parts = p.split(os.sep)
            if (kind == "dir" and parts[:3] == ["tests", "evals", "fixtures"] and len(parts) > 3
                    and parts[-1] in ("hidden", "refs")):
                problems.append("the %s arm holds %s" % (name, p))
    return problems


def ensure_arm(repo, path, base, seat_source=None):
    if os.path.lexists(path):
        rc, head, _ = git(["rev-parse", "HEAD"], path)
        if rc != 0 or head != base:
            raise Refused("%s exists but its HEAD is not the recorded base %s; remove it to rebuild it"
                          % (path, base))
        return
    git_ok(["worktree", "prune"], repo, "pruning stale worktrees")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    git_ok(["worktree", "add", "--detach", path, base], repo, "building the arm " + path)
    if seat_source is not None:
        shutil.copyfile(seat_source, os.path.join(path, SEAT))
    print("built arm %s" % path)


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
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)
        f.write("\n")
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
    rc = subprocess.call(["bash", runner, fixture], cwd=repo, env=env, stdin=subprocess.DEVNULL)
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
        if not budget_allows(results):
            say_budget_stop(results)
        else:
            n = 0
            for fixture, arm, slot in run_order():
                attempt = owed_attempt(results, fixture, arm, slot)
                if not attempt:
                    continue
                if args.max_runs is not None and n >= args.max_runs:
                    break
                print("%s %s s%d-a%d" % (fixture, arm, slot, attempt))
                n += 1
        print("spent: %s" % money(spent(results)))
        return 0

    if not resuming:
        os.makedirs(results, exist_ok=True)
        write_json(exp_path, {
            "base_commit": base, "claude_version": version, "cap_usd": int(CAP_USD),
            "reserve_usd": int(RESERVE_USD), "run_cap_usd": int(RUN_CAP_USD),
        })
    ensure_arm(repo, os.path.join(arms, "baseline"), base)
    ensure_arm(repo, os.path.join(arms, "candidate"), base, seat_source=os.path.join(repo, SEAT))

    runner = os.environ.get("AB_RUNNER") or os.path.join(repo, "tests", "evals", "run-eval.sh")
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
            problems = check_arms(os.path.join(arms, "baseline"), os.path.join(arms, "candidate"))
            if problems:
                raise Refused("the arms are not clean: " + "; ".join(problems))
            run_cell(repo, runner, results, arms, version, fixture, arm, slot, attempt)
            started += 1
        if stopped:
            break

    print("spent: %s" % money(spent(results)))
    print("candidate arm: %s" % os.path.join(arms, "candidate"))
    print("compare: python3 -I %s %s" % (os.path.join(repo, "tests", "evals", "ab-compare.py"), results))
    print("clean up: git -C %s worktree remove %s" % (repo, os.path.join(arms, "baseline")))
    print("clean up: git -C %s worktree remove --force %s" % (repo, os.path.join(arms, "candidate")))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="run-ab.sh", description="Run the implementer A/B experiment.")
    ap.add_argument("results", help="results directory, outside every git work tree")
    ap.add_argument("--dry-run", action="store_true", help="list the runs owed; write and build nothing")
    ap.add_argument("--max-runs", type=int, metavar="N", help="start at most N runs, then stop")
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
