"""Helpers for the replay tests (not a test file).

temp_roots(): a context manager making a temporary directory and pointing HOME,
CLAUDE_CONFIG_DIR and the three REPLAY_* roots into it (at the paths the
defaults would give under that HOME, so the copies root extends the private
root as a string, as it does for real), and REPLAY_BWRAP at a stand-in wrapper
(BWRAP_STANDIN: it appends its arguments as one JSON line to bwrap-calls.jsonl
beside itself, then runs what follows `--`, so no test ever runs the real
bwrap; temp_roots(hiding=True) gives BWRAP_HIDING_STANDIN instead, which
also refuses, exit 126, to run a program or script that lies under a `--tmpfs` path, as the real wrapper's
hidden locations would not let it), and REPLAY_RUNTIME_DIR at a stand-in runtime directory (so no test
depends on the machine's /run/user, which may hold entries of its PATH); it
restores them and removes the directory on exit. tiny_source(dest):
a small git repository (see its docstring). Every git call runs with the
user's global and system config off.
"""
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import types

ROOT_VARS = ("HOME", "CLAUDE_CONFIG_DIR", "REPLAY_PRIVATE_ROOT", "REPLAY_COPIES_ROOT", "REPLAY_AUDIT_NOTES",
             "REPLAY_BWRAP", "REPLAY_RUNTIME_DIR")
BWRAP_STANDIN = r'''#!%(python)s
import json, os, sys
args = sys.argv[1:]
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bwrap-calls.jsonl"), "a") as f:
    f.write(json.dumps(args) + "\n")
rest = args[args.index("--") + 1:]
os.execvp(rest[0], rest)  # as bwrap does: the command is looked up on PATH
'''
# The hiding stand-in: as BWRAP_STANDIN, but before running what follows `--` it refuses (exit 126, a message on
# stderr) when that command's program, or its first argument that is not an option (a script it runs), lies
# under a `--tmpfs` path it was given: inside the real wrapper such a path does not exist. Relative paths are
# taken from the working directory, a bare program name from PATH. It hides nothing else.
BWRAP_HIDING_STANDIN = r'''#!%(python)s
import json, os, shutil, sys
args = sys.argv[1:]
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bwrap-calls.jsonl"), "a") as f:
    f.write(json.dumps(args) + "\n")
sep = args.index("--")
hidden = [os.path.realpath(args[i + 1]) for i in range(sep - 1) if args[i] == "--tmpfs"]
rest = args[sep + 1:]
prog = rest[0] if "/" in rest[0] else (shutil.which(rest[0]) or rest[0])
script = next((a for a in rest[1:] if not a.startswith("-")), None)
for what in [prog] + ([script] if script else []):
    real = os.path.realpath(os.path.abspath(what))
    for h in hidden:
        if os.path.commonpath([real, h]) == h:
            sys.stderr.write("bwrap-hiding-stand-in: %%s lies under the hidden %%s: it does not exist inside the "
                             "wrapper\n" %% (what, h))
            sys.exit(126)
os.execvp(rest[0], rest)
'''
IDENT = ["-c", "user.name=Replay Test", "-c", "user.email=replay-test@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-c", "init.defaultBranch=main"]


def git_env():
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    env = {k: v for k, v in os.environ.items() if k not in set(names) | {"GIT_NAMESPACE"}}
    env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    return env


def git(cwd, *args):
    """Run git in cwd (with a test identity); returns stdout stripped; raises on failure."""
    p = subprocess.run(["git"] + IDENT + list(args), cwd=cwd, env=git_env(), stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    if p.returncode != 0:
        raise AssertionError("git %s failed: %s" % (" ".join(args), p.stderr))
    return p.stdout.strip()


@contextlib.contextmanager
def temp_roots(hiding=False):
    """Yield a namespace: tmp, home, config, private, copies, audit, projects (all absolute, made), bwrap (the
    stand-in wrapper), bwrap_log (its calls, one JSON list of arguments per line, once it was run) and runtime
    (the stand-in runtime directory, made). hiding: the stand-in wrapper is BWRAP_HIDING_STANDIN, which refuses
    to run a program or script under a location it was told to hide, else BWRAP_STANDIN."""
    saved = {k: os.environ.get(k) for k in ROOT_VARS}
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="replay-test-"))
    home = os.path.join(tmp, "home")
    state = os.path.join(home, ".local", "state")
    r = types.SimpleNamespace(
        tmp=tmp, home=home, config=os.path.join(home, ".claude"),
        private=os.path.join(state, "fablepowers-replay"),
        copies=os.path.join(state, "fablepowers-replay-copies"),
        audit=os.path.join(state, "fablepowers-ab", "2026-12-14-records-audit"))
    r.projects = os.path.join(r.config, "projects")
    r.runtime = os.path.join(tmp, "run-user")
    for d in (r.private, r.copies, r.audit, r.projects, r.runtime):
        os.makedirs(d)
    r.bwrap = os.path.join(tmp, "wrapper", "bwrap-stand-in")
    r.bwrap_log = os.path.join(tmp, "wrapper", "bwrap-calls.jsonl")
    os.makedirs(os.path.dirname(r.bwrap))
    with open(r.bwrap, "w", encoding="utf-8") as f:
        f.write((BWRAP_HIDING_STANDIN if hiding else BWRAP_STANDIN) % {"python": sys.executable})
    os.chmod(r.bwrap, 0o755)
    os.environ.update(HOME=home, CLAUDE_CONFIG_DIR=r.config, REPLAY_PRIVATE_ROOT=r.private,
                      REPLAY_COPIES_ROOT=r.copies, REPLAY_AUDIT_NOTES=r.audit, REPLAY_BWRAP=r.bwrap,
                      REPLAY_RUNTIME_DIR=r.runtime)
    try:
        yield r
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


def commit(repo, path, text, message):
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def tiny_source(dest):
    """A small source repository at dest, with a linked worktree at dest + "-wt".

    main: base. Branch feature from base: three commits (the last is the head),
    then two later commits. Branch second from base: one commit, checked out in
    the linked worktree. An annotated tag v1 on the last later commit. main is
    checked out at dest. Each commit adds a file of its own content.
    Returns a namespace: base, feature (the three SHAs), head, later (two SHAs),
    second, tag (the tag object's SHA), worktree (its path), path (dest).
    """
    dest = os.path.abspath(dest)
    os.makedirs(dest)
    git(dest, "init", "-q")
    base = commit(dest, "README.md", "tiny project\n", "base")
    git(dest, "checkout", "-q", "-b", "feature")
    feature = [commit(dest, "src/f%d.txt" % i, "feature part %d\n" % i, "feature %d" % i) for i in (1, 2, 3)]
    later = [commit(dest, "src/later%d.txt" % i, "later change %d\n" % i, "later %d" % i) for i in (1, 2)]
    git(dest, "tag", "-a", "v1", "-m", "release one", later[1])
    tag = git(dest, "rev-parse", "refs/tags/v1")
    git(dest, "checkout", "-q", "-b", "second", base)
    second = commit(dest, "other.txt", "second branch work\n", "second")
    git(dest, "checkout", "-q", "main")
    wt = dest + "-wt"
    git(dest, "worktree", "add", "-q", wt, "second")
    return types.SimpleNamespace(base=base, feature=feature, head=feature[-1], later=later, second=second,
                                 tag=tag, worktree=wt, path=dest)
