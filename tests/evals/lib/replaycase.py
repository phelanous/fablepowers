"""Replay cases and their copies (the real-project replay, run through tests/evals/run-replay.sh).

A case is a private directory holding case.json and its supporting files; this
module reads and checks it (load_case), digests it (case_digest), and builds
the copy a replay session works in (build_copy): a fresh repository on branch
`feature` at the case's head holding only the objects reachable from it, with
the lightweight tag `review-base` on the base, no remote and nothing untracked.

The real repository (the case's `source`) is read with git read commands only,
each run with --no-optional-locks, so that not even a refreshed index is
written there; the copy's objects come from `git pack-objects --revs --stdout`
in the source, so no ref is ever created in it. Every git call here runs with
the user's global and system git config disabled.

The roots (where cases, copies and audit notes live, and Claude Code's
projects directory) are read from the environment at call time: roots().
"""
import collections
import errno
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import abdriver  # noqa: E402  (its environment allow-list and git location scrub, unchanged)

Roots = collections.namedtuple("Roots", "private copies audit projects")

STAGES = ("review", "fix")
LABELS = ("A", "B", "C", "D")
ID_RE = re.compile(r"^[rf]-[A-D][0-9]+$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
COMMON_KEYS = ("id", "stage", "label", "priority", "source", "head", "base", "spec", "plan", "setup",
               "teardown", "suite", "suite_narrowed", "how_to_run", "allowed_tools", "timeout_minutes",
               "sandbox")
FIX_KEYS = ("report", "ledger", "bad_fix", "repair", "test_globs", "held_out")
ALL_KEYS = COMMON_KEYS + FIX_KEYS
PARTIAL_KEYS = ("id", "stage", "label", "source", "head", "base", "setup", "teardown", "suite",
                "timeout_minutes", "bad_fix", "repair", "held_out")
# Files of the case directory the case digest leaves out: admission writes them.
UNDIGESTED = ("admission.json", "held-out-check.json")
ITEM_KINDS = {"review": "replay-review", "fix": "replay-fix"}
COPY_BRANCH = "feature"
BASE_TAG = "review-base"
EVAL_NAME = "fablepowers replay"
EVAL_EMAIL = "replay@fablepowers.invalid"
TAIL_CHARS = 4000


class CaseError(Exception):
    """A case that cannot be used; `key` names the first offending key (or supporting file)."""

    def __init__(self, key, message):
        super().__init__("%s: %s" % (key, message))
        self.key = key


class StepError(CaseError):
    """A case script or command that failed or overran its time limit; the message holds the output's tail."""


class HeldOutRefused(CaseError):
    """A held-out file that would be written through a symbolic link (its own entry, or a directory between
    the copy and it): nothing is written; `path` is its repository path."""

    def __init__(self, path, message):
        super().__init__("held_out", "%s: %s" % (path, message))
        self.path = path


# --- roots and names -------------------------------------------------------------------------------

def roots():
    """The four roots, from the environment as it is now."""
    home = os.environ.get("HOME") or os.path.expanduser("~")
    state = os.path.join(home, ".local", "state")

    def pick(var, default):
        v = os.environ.get(var)
        return os.path.abspath(v if v else default)

    config = os.environ.get("CLAUDE_CONFIG_DIR")
    return Roots(private=pick("REPLAY_PRIVATE_ROOT", os.path.join(state, "fablepowers-replay")),
                 copies=pick("REPLAY_COPIES_ROOT", os.path.join(state, "fablepowers-replay-copies")),
                 audit=pick("REPLAY_AUDIT_NOTES",
                            os.path.join(state, "fablepowers-ab", "2026-12-14-records-audit")),
                 projects=os.path.abspath(os.path.join(config if config else os.path.join(home, ".claude"),
                                                       "projects")))


def claude_dir_name(path):
    """Claude Code's name for a directory: every character outside [A-Za-z0-9] of the absolute path becomes -."""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(path))


# --- the driver's own programs ---------------------------------------------------------------------

TOOLS = ("git",)  # what the replay modules themselves run by name outside the wrapper (not a case's scripts)
# For tests only: os.pathsep-separated paths; a program whose path or real path is one of them, or lies under
# one, is exempt from the ownership rule (system_program). Setting it gives up this hardening.
EXEMPT_VAR = "REPLAY_EXEMPT_PROGRAMS"
ROOT_UID = 0
_stat = os.stat  # the ownership rule's view of a path (a seam: tests cannot make root-owned files)
_TOOLS = {}
_ASKED = {}  # {name: what was looked up}, for the programs resolved under a name of their own


class ToolRefused(ValueError):
    """A program the driver runs itself is missing, or is not a system-owned program."""


ACCEPTED = ("a program whose real path, and every directory above it, is owned by root and not writable by "
            "group or others")


def _exempt(*paths):
    for entry in (os.environ.get(EXEMPT_VAR) or "").split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        for root in {os.path.abspath(entry), os.path.realpath(entry)}:
            for p in paths:
                try:
                    if os.path.commonpath([p, root]) == root:
                        return True
                except ValueError:
                    pass
    return False


def not_system_owned(real):
    """None when real (an absolute real path) and every directory above it are owned by root and not writable
    by group or others; else the first that is not, and why, as one phrase."""
    p = real
    while True:
        try:
            st = _stat(p)
        except OSError as e:
            return "%s cannot be read (%s)" % (p, e.strerror or e)
        if st.st_uid != ROOT_UID:
            return "%s is owned by uid %d, not root" % (p, st.st_uid)
        if st.st_mode & 0o022:
            return "%s is writable by %s" % (p, "group and others" if st.st_mode & 0o022 == 0o022
                                             else "group" if st.st_mode & 0o020 else "others")
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent


def system_program(prog, what):
    """The absolute real path of prog (a name looked up on PATH, or a path), accepted only when it is a
    system-owned program (not_system_owned), or exempt (EXEMPT_VAR, for tests). what names it in a refusal:
    ToolRefused names the program, the path found and what would be accepted. Nothing is run."""
    where = shutil.which(prog)
    if where is None:
        raise ToolRefused("%s %s is not found%s" % (what, prog, "" if os.sep in prog else " on PATH"))
    where = os.path.abspath(where)
    real = os.path.realpath(where)
    if _exempt(where, real):
        return real
    why = not_system_owned(real)
    if why:
        raise ToolRefused("%s %s%s is not a system-owned program: %s. The driver runs it outside the wrapper, so "
                          "it accepts only %s (a session can write anywhere else under the home directory); "
                          "install one so, or put one first on PATH"
                          % (what, where if where == prog else "%s, found at %s" % (prog, where),
                             "" if real == where else " (really %s)" % real, why, ACCEPTED))
    return real


def resolve_tools(names=TOOLS):
    """Resolve each program the driver runs itself to its absolute real path, once, and keep it for every later
    call in this process (tool); returns {name: path}. `run`, `probe` and `admit` call it first, before anything
    else runs. A program that is not system-owned raises ToolRefused naming it (system_program)."""
    found = {}
    for name in names:
        found[name] = system_program(name, "the driver's own")
    _TOOLS.update(found)
    return dict(found)


def resolve_program(key, prog, what):
    """system_program(prog, what), kept under key for this process (resolved(key, prog) gives it back)."""
    real = system_program(prog, what)
    _TOOLS[key] = real
    _ASKED[key] = prog
    return real


def resolved(key, prog):
    """The path resolve_program kept under key, when it was resolved for this same prog; else None."""
    return _TOOLS.get(key) if _ASKED.get(key) == prog else None


def tool(name):
    """The absolute path of a program the driver runs itself, as resolve_tools resolved it in this process
    (resolved, and checked, now when it was not)."""
    if name not in _TOOLS:
        resolve_tools((name,))
    return _TOOLS[name]


def resolved_tools():
    """{name: path} of the driver's own tools (TOOLS) resolved so far in this process (what attempt.json and the
    others record)."""
    return {k: v for k, v in _TOOLS.items() if k in TOOLS}


# --- git -------------------------------------------------------------------------------------------

def git_env():
    env = abdriver.git_env()
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git(args, cwd, binary=False, wrap=None):
    """(exit status, stdout, stderr) of git args in cwd; wrap: a function giving the argv to run instead (the
    wrapper's command around it), for a git read in a copy a session has been in."""
    argv = [tool("git")] + list(args)
    if wrap is not None:
        argv = wrap(argv)
    p = subprocess.run(argv, cwd=cwd, env=git_env(), stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=not binary)
    return p.returncode, p.stdout, p.stderr


def _src(args):
    """A read command on a source repository: never takes an optional lock, never runs fsmonitor."""
    return ["--no-optional-locks", "-c", "core.fsmonitor=false"] + list(args)


def _src_git(source, args, key="source", binary=False):
    rc, out, err = _git(_src(args), source, binary=binary)
    if rc != 0:
        if binary:
            err = err.decode("utf-8", "replace")
        raise CaseError(key, "git %s in the source failed: %s" % (" ".join(args), err.strip()))
    return out


def _copy_git(copy, args, what, wrap=None):
    rc, out, err = _git(args, copy, wrap=wrap)
    if rc != 0:
        raise CaseError("copy", "%s failed: git %s: %s" % (what, " ".join(args), err.strip()))
    return out


def worktree_records(repo):
    """Every worktree `git worktree list --porcelain` reports for repo, the main one first (read-only):
    [{"path", "head" (or None), "branch" (or None: detached or bare), "bare": bool}]."""
    out = _src_git(repo, ["worktree", "list", "--porcelain", "-z"])
    recs = []
    for f in out.split("\0"):
        if f.startswith("worktree "):
            recs.append({"path": f[len("worktree "):], "head": None, "branch": None, "bare": False})
        elif recs and f.startswith("HEAD "):
            recs[-1]["head"] = f[len("HEAD "):]
        elif recs and f.startswith("branch "):
            recs[-1]["branch"] = f[len("branch "):]
        elif recs and f == "bare":
            recs[-1]["bare"] = True
    return recs


def worktrees(repo):
    """Every worktree `git worktree list` reports for repo, the main one first (read-only)."""
    return [r["path"] for r in worktree_records(repo)]


def _refs(repo, source, wrap=None):
    args = ["for-each-ref", "--format=%(objectname) %(refname)"]
    out = _src_git(repo, args) if source else _copy_git(repo, args, "listing refs", wrap=wrap)
    refs = {}
    for line in out.splitlines():
        sha, _, name = line.partition(" ")
        refs[name] = sha
    return refs


# --- the case --------------------------------------------------------------------------------------

def _is_str_list(v, nonempty=False):
    return isinstance(v, list) and all(isinstance(x, str) for x in v) and (bool(v) or not nonempty)


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _need_file(case_dir, rel, key):
    if not isinstance(rel, str) or not rel or os.path.isabs(rel):
        raise CaseError(key, "must name a file in the case directory")
    path = os.path.join(case_dir, rel)
    if not os.path.isfile(path):
        raise CaseError(key, "%s is missing from the case directory" % rel)
    return path


def _check_key(c, key, stage, case_dir, partial=False):
    v = c[key]
    if key == "id":
        if not isinstance(v, str) or not ID_RE.match(v):
            raise CaseError(key, "%r does not match %s" % (v, ID_RE.pattern))
    elif key == "stage":
        if v not in STAGES:
            raise CaseError(key, "unknown stage %r" % (v,))
        if v[0] != c["id"][0]:
            raise CaseError(key, "%r disagrees with the id %s" % (v, c["id"]))
    elif key == "label":
        if v not in LABELS or v != c["id"][2]:
            raise CaseError(key, "%r disagrees with the id %s" % (v, c["id"]))
    elif key == "priority":
        if not _is_int(v) or not 1 <= v <= 3:
            raise CaseError(key, "%r is not an integer from 1 to 3" % (v,))
    elif key == "source":
        if not isinstance(v, str) or not os.path.isabs(v):
            raise CaseError(key, "%r is not an absolute path" % (v,))
    elif key in ("head", "base", "bad_fix", "repair"):
        if not isinstance(v, str) or not SHA_RE.match(v):
            raise CaseError(key, "%r is not a full SHA (40 hex characters)" % (v,))
    elif key == "spec":
        if not isinstance(v, str) or not v:
            raise CaseError(key, "must be a repository path")
    elif key == "plan":
        if v is not None and (not isinstance(v, str) or not v):
            raise CaseError(key, "must be a repository path or null")
    elif key in ("setup", "teardown", "report", "ledger"):
        if partial and key in ("report", "ledger"):
            if not isinstance(v, str) or not v or os.path.isabs(v):
                raise CaseError(key, "must name a file in the case directory")
        else:
            _need_file(case_dir, v, key)
    elif key == "suite":
        if not _is_str_list(v, nonempty=True):
            raise CaseError(key, "must be a non-empty list of arguments")
    elif key == "suite_narrowed":
        if not isinstance(v, bool):
            raise CaseError(key, "must be true or false")
    elif key == "how_to_run":
        if not isinstance(v, str):
            raise CaseError(key, "must be text")
    elif key in ("allowed_tools", "test_globs"):
        if not _is_str_list(v):
            raise CaseError(key, "must be a list of strings")
    elif key == "timeout_minutes":
        if not isinstance(v, dict) or set(v) != {"setup", "session"} \
                or not all(_is_number(x) and x > 0 for x in v.values()):
            raise CaseError(key, "must be {\"setup\": minutes, \"session\": minutes}, both above 0")
    elif key == "sandbox":
        if not isinstance(v, dict) or v.get("mode") not in ("strict", "off"):
            raise CaseError(key, "mode must be strict or off")
        if set(v) - {"mode", "reason", "allowed_domains", "excluded_commands"}:
            raise CaseError(key, "unknown keys %s" % sorted(set(v) - {"mode", "reason", "allowed_domains",
                                                                      "excluded_commands"}))
        if v["mode"] == "off" and not (isinstance(v.get("reason"), str) and v["reason"].strip()):
            raise CaseError(key, "mode off needs a reason")
        if "reason" in v and not isinstance(v["reason"], str):
            raise CaseError(key, "reason must be text")
        for k in ("allowed_domains", "excluded_commands"):
            if k in v and not _is_str_list(v[k]):
                raise CaseError(key, "%s must be a list of strings" % k)
    elif key == "held_out":
        if not isinstance(v, dict):
            raise CaseError(key, "must be an object with files, cmd and classify")
        if not _is_str_list(v.get("files", [])):
            raise CaseError(key, "files must be a list of repository paths")
        if not _is_str_list(v.get("cmd"), nonempty=True):
            raise CaseError(key, "needs cmd, a non-empty list of arguments")
        cl = v.get("classify")
        if not isinstance(cl, dict):
            raise CaseError(key, "needs classify")
        for k in ("pass", "fail"):
            if not isinstance(cl.get(k), list) or not all(_is_int(x) for x in cl[k]):
                raise CaseError(key, "classify.%s must be a list of exit statuses" % k)
        unc = cl.get("uncollected")
        if unc is not None:
            if not isinstance(unc, str):
                raise CaseError(key, "classify.uncollected must be a pattern or null")
            try:
                re.compile(unc)
            except re.error as e:
                raise CaseError(key, "classify.uncollected is not a pattern: %s" % e)


def _check_files(case_dir, stage):
    items = _need_file(case_dir, "items.json", "items.json")
    try:
        with open(items, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        raise CaseError("items.json", "cannot be read: %s" % e)
    if not isinstance(doc, dict) or doc.get("kind") != ITEM_KINDS[stage] or not isinstance(doc.get("items"), list) \
            or not doc["items"] or not all(isinstance(i, dict) and isinstance(i.get("id"), str)
                                           and isinstance(i.get("text"), str) for i in doc["items"]):
        raise CaseError("items.json", "must be {\"kind\": %r, \"items\": [{\"id\", \"text\"}, ...]}"
                        % ITEM_KINDS[stage])
    _need_file(case_dir, "notes.md", "notes.md")
    if stage == "review":
        _need_file(case_dir, "defect.md", "defect.md")
    refs = os.path.join(case_dir, "refs")
    docs = sorted(n for n in os.listdir(refs) if n.endswith(".md")
                  and not n.endswith(".expected.json")) if os.path.isdir(refs) else []
    if not docs:
        raise CaseError("refs", "refs/ holds no reference document")
    for n in docs:
        _need_file(case_dir, os.path.join("refs", n[:-3] + ".expected.json"), "refs")


def load_case(case_dir, partial=False):
    """The case in case_dir, checked: an object with the case.json keys as attributes, plus dir.

    partial=True requires only PARTIAL_KEYS and checks no supporting file but setup and teardown.
    """
    case_dir = os.path.abspath(case_dir)
    try:
        with open(os.path.join(case_dir, "case.json"), encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError) as e:
        raise CaseError("case.json", "cannot be read: %s" % e)
    if not isinstance(c, dict):
        raise CaseError("case.json", "is not an object")
    stage = c.get("stage")
    if partial:
        required = PARTIAL_KEYS
        allowed = ALL_KEYS
    else:
        required = COMMON_KEYS + (FIX_KEYS if stage == "fix" else ())
        allowed = required if stage in STAGES else ALL_KEYS
    for key in ALL_KEYS:
        if key not in c:
            if key in required:
                raise CaseError(key, "is missing")
            continue
        _check_key(c, key, stage, case_dir, partial)
    extra = sorted(set(c) - set(allowed))
    if extra:
        raise CaseError(extra[0], "is not a %s case key" % (stage if stage in STAGES else "known"))
    if not partial:
        _check_files(case_dir, stage)
    values = {k: c.get(k) for k in ALL_KEYS}
    values.update(c)
    return types.SimpleNamespace(dir=case_dir, **values)


def case_digest(case_dir):
    """sha256 over the sorted relative paths and bytes of the case directory's regular files.

    admission.json and held-out-check.json at the top are left out; a symlink anywhere is a CaseError.
    """
    case_dir = os.path.abspath(case_dir)
    files = []
    for root, dirs, names in os.walk(case_dir):
        for n in dirs + names:
            p = os.path.join(root, n)
            if os.path.islink(p):
                raise CaseError("case directory", "%s is a symlink" % os.path.relpath(p, case_dir))
        for n in names:
            p = os.path.join(root, n)
            rel = os.path.relpath(p, case_dir).replace(os.sep, "/")
            if rel in UNDIGESTED or not os.path.isfile(p):
                continue
            files.append(rel)
    h = hashlib.sha256()
    for rel in sorted(files):
        with open(os.path.join(case_dir, rel), "rb") as f:
            data = f.read()
        h.update(rel.encode("utf-8") + b"\0" + str(len(data)).encode("ascii") + b"\0")
        h.update(data)
    return h.hexdigest()


def workspace_key(case):
    """The basename of the plan without .md, or of the spec when there is no plan."""
    name = os.path.basename(case.plan if case.plan else case.spec)
    return name[:-3] if name.endswith(".md") else name


# --- where a session must not look ------------------------------------------------------------------

# The user's credentials a session could clone, fetch, push or sign with, reach a registry or a Docker
# daemon with, or authenticate to the X server with (its socket is in the abstract namespace, which the
# wrapper does not hide), under the home directory: denied when they exist (~/.netrc and ~/.Xauthority are
# files, the others directories).
CREDENTIALS = (".ssh", ".config/forgejo", ".config/gh", ".config/fj", ".netrc", ".docker", ".gnupg", ".Xauthority")


def docker_config_location():
    """~/.docker (Docker's per-user CLI plugins, contexts and registry logins): a credential location, left
    reachable for teardown alone, where the Docker sockets are kept too."""
    home = os.environ.get("HOME") or os.path.expanduser("~")
    return os.path.normpath(os.path.join(os.path.abspath(home), ".docker"))


def credential_locations():
    """The credential locations (CREDENTIALS) that exist under the home directory now, sorted."""
    home = os.environ.get("HOME") or os.path.expanduser("~")
    out = []
    for rel in CREDENTIALS:
        p = os.path.normpath(os.path.join(os.path.abspath(home), rel))
        if os.path.lexists(p):
            out.append(p)
    return sorted(out)


def denied_locations(case, tool_repo):
    """The denied locations of a case, sorted: see the plan's Shared contracts, plus credential_locations().
    CR is not among them. A location is a directory, or a file (~/.netrc, ~/.Xauthority)."""
    r = roots()
    src_trees = [case.source] + worktrees(case.source)
    tool_trees = worktrees(tool_repo)
    tool_main = tool_trees[0] if tool_trees else os.path.abspath(tool_repo)
    out = set(os.path.normpath(p) for p in src_trees + tool_trees)
    out.update((r.private, r.audit))
    out.update(credential_locations())
    names = set(claude_dir_name(p) for p in src_trees + tool_trees + [tool_main])
    prefixes = tuple(claude_dir_name(p) + "-" for p in (case.source, tool_main))
    if os.path.isdir(r.projects):
        for n in os.listdir(r.projects):
            p = os.path.join(r.projects, n)
            if os.path.isdir(p) and (n in names or n.startswith(prefixes)):
                out.add(p)
    return sorted(out)


def rewrite_paths(text, case, copy):
    """text with every occurrence of the source's path and its worktrees' paths replaced by copy's path.

    Longest first, in one pass (a worktree path extending the source's is replaced whole).
    Returns (text, count).
    """
    paths = set(p.rstrip("/") for p in [case.source] + worktrees(case.source))
    paths.discard("")
    if not paths:
        return text, 0
    pattern = re.compile("|".join(re.escape(p) for p in sorted(paths, key=lambda p: (-len(p), p))))
    return pattern.subn(lambda _m: copy, text)


# --- the source's state and the copy ---------------------------------------------------------------

def _same_dir(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.realpath(a) == os.path.realpath(b)


def _content(tree):
    """{"diff_sha256", "untracked"} of a worktree: the sha256 of the diff of HEAD against the worktree (binary,
    no external diff and no textconv; None when git cannot give it, as in a repository with no commit) and,
    for each untracked file that is not ignored, {"size", "mtime_ns"} by its path relative to the worktree
    (None when it went between the listing and the look). Read with no optional lock and with `git diff-index
    -p HEAD`, the plumbing form of `git diff HEAD` (which rewrites a stale index even with no optional
    lock), so the index is not written."""
    rc, out, _ = _git(_src(["diff-index", "-p", "--binary", "--no-color", "--no-ext-diff", "--no-textconv",
                            "HEAD"]), tree, binary=True)
    diff = hashlib.sha256(out).hexdigest() if rc == 0 else None
    rc, out, _ = _git(_src(["ls-files", "--others", "--exclude-standard", "-z"]), tree, binary=True)
    untracked = {}
    if rc == 0:
        for name in out.split(b"\0"):
            if not name:
                continue
            rel = name.decode("utf-8", "surrogateescape")
            try:
                st = os.lstat(os.path.join(tree, rel))
                untracked[rel] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
            except OSError:
                untracked[rel] = None
    else:
        untracked = None
    return {"diff_sha256": diff, "untracked": untracked}


def _worktree_states(source):
    """{path: state} of every worktree of source other than source itself: {"state": "ok", "head", "branch",
    "status", "diff_sha256", "untracked" (_content)}, {"state": "missing"} (its directory is gone) or
    {"state": "unreadable"} (git cannot read it). Read with git read commands only, with no optional lock, so
    no worktree's index is written."""
    out = {}
    for rec in worktree_records(source):
        path = rec["path"]
        if _same_dir(path, source):
            continue
        if not os.path.isdir(path):
            out[path] = {"state": "missing"}
            continue
        if rec["bare"]:
            out[path] = {"state": "unreadable"}
            continue
        rc, status, _ = _git(_src(["status", "--porcelain"]), path)
        rc2, head, _ = _git(_src(["rev-parse", "--verify", "-q", "HEAD"]), path)
        if rc != 0:
            out[path] = {"state": "unreadable"}
            continue
        out[path] = dict({"state": "ok", "head": head.strip() if rc2 == 0 else None, "branch": rec["branch"],
                          "status": status}, **_content(path))
    return out


def source_state(source):
    """HEAD (symbolic and resolved), every ref, the porcelain status, the content of the changes (_content: the
    sha256 of the diff of HEAD against the worktree, and each untracked file's size and modification time),
    the sha256 of .git/config, and `worktrees`: the path, HEAD, checked-out branch, porcelain status and
    content of each other worktree of the source (_worktree_states)."""
    rc, sym, _ = _git(_src(["symbolic-ref", "-q", "HEAD"]), source)
    resolved = _src_git(source, ["rev-parse", "--verify", "-q", "HEAD"]).strip()
    common = _src_git(source, ["rev-parse", "--path-format=absolute", "--git-common-dir"]).strip()
    try:
        with open(os.path.join(common, "config"), "rb") as f:
            config = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        config = None
    return dict({"head_symbolic": sym.strip() if rc == 0 else None, "head": resolved,
                 "refs": _refs(source, True),
                 "status": _src_git(source, ["status", "--porcelain"]),
                 "config_sha256": config, "worktrees": _worktree_states(source)}, **_content(source))


REMOTE_REFS = "refs/remotes/"


def source_diff(before, after):
    """What differs between two source_state values: {"remote_refs": [names], "other": [descriptions]}.

    remote_refs: the refs under refs/remotes/ added, removed or moved (a fetch by the owner or an editor;
    not a source change). other: every other difference (HEAD, the checked-out branch, the status, the diff
    against HEAD, the untracked files, the config, any other ref added, removed or moved, and in any other
    worktree of the source: one added or removed, its HEAD, its checked-out branch, its status, its diff, its
    untracked files, its directory gone or unreadable), described in
    words, a worktree's by its path. Both empty: unchanged. A state recorded with no `worktrees` key (before
    they were recorded) compares as having none."""
    other, remote = [], []
    for key, what in (("head", "HEAD"), ("head_symbolic", "the checked-out branch"), ("status", "the status"),
                      ("diff_sha256", "the diff"), ("untracked", "the untracked files"),
                      ("config_sha256", "the config")):
        if before.get(key) != after.get(key):
            other.append(what)
    b, a = before.get("refs") or {}, after.get("refs") or {}
    for ref in sorted(set(b) | set(a)):
        if b.get(ref) == a.get(ref):
            continue
        if ref.startswith(REMOTE_REFS):
            remote.append(ref)
        else:
            other.append("%s %s" % (ref, "added" if ref not in b else "removed" if ref not in a else "moved"))
    bw, aw = before.get("worktrees") or {}, after.get("worktrees") or {}
    for path in sorted(set(bw) | set(aw)):
        if path not in bw:
            other.append("worktree %s added" % path)
        elif path not in aw:
            other.append("worktree %s removed" % path)
        elif bw[path].get("state") != aw[path].get("state"):
            other.append("worktree %s: its directory" % path)  # now missing or unreadable, or back
        elif bw[path] != aw[path]:
            what = [w for k, w in (("head", "HEAD"), ("branch", "the checked-out branch"), ("status", "the status"),
                                   ("diff_sha256", "the diff"), ("untracked", "the untracked files"))
                    if bw[path].get(k) != aw[path].get(k)]
            other.append("worktree %s: %s" % (path, ", ".join(what) or "its state"))
    return {"remote_refs": remote, "other": other}


def snapshot(copy, wrap=None):
    """Every ref of the copy with its SHA, and its `git status --porcelain` output.

    wrap: as _git takes it (the driver's git reads in a copy a session has been in run inside the wrapper:
    the copy's own config, which the session could have changed, can name programs git runs)."""
    return {"refs": _refs(copy, False, wrap=wrap),
            "status": _copy_git(copy, ["status", "--porcelain"], "status", wrap=wrap)}


def _key_for(case, sha):
    for k in ("head", "base", "bad_fix", "repair"):
        if getattr(case, k, None) == sha:
            return k
    return "at"


def _has_commit(repo, sha, source):
    args = ["cat-file", "-e", sha + "^{commit}"]
    rc, _, _ = _git(_src(args) if source else args, repo)
    return rc == 0


def build_copy(case, dest, at=None):
    """Build the copy at dest (absent or empty): branch feature at `at` (default the head), only its objects.

    Raises CaseError naming the key whose commit the source cannot supply.
    """
    at = at or case.head
    key = _key_for(case, at)
    if not _has_commit(case.source, at, True):
        raise CaseError(key, "the source cannot supply commit %s" % at)
    dest = os.path.abspath(dest)
    if os.path.lexists(dest) and (not os.path.isdir(dest) or os.listdir(dest)):
        raise CaseError("copy", "%s exists and is not empty" % dest)
    created = not os.path.lexists(dest)
    os.makedirs(dest, exist_ok=True)
    try:
        _copy_git(dest, ["init", "-q", "-b", COPY_BRANCH], "init")
        env = git_env()
        git = tool("git")
        pack = subprocess.Popen([git] + _src(["pack-objects", "--revs", "--stdout", "-q"]), cwd=case.source,
                                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        index = subprocess.Popen([git, "index-pack", "--stdin"], cwd=dest, env=env, stdin=pack.stdout,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        pack.stdout.close()
        pack.stdin.write((at + "\n").encode("ascii"))
        pack.stdin.close()
        index_err = index.communicate()[1]
        pack_err = pack.stderr.read()
        pack.stderr.close()
        if pack.wait() != 0:
            raise CaseError(key, "packing %s in the source failed: %s"
                            % (at, pack_err.decode("utf-8", "replace").strip()))
        if index.returncode != 0:
            raise CaseError("copy", "unpacking %s failed: %s" % (at, index_err.decode("utf-8", "replace").strip()))
        for k, v in (("user.name", EVAL_NAME), ("user.email", EVAL_EMAIL), ("commit.gpgsign", "false"),
                     ("tag.gpgsign", "false")):
            _copy_git(dest, ["config", k, v], "configuring the copy")
        _copy_git(dest, ["update-ref", "refs/heads/" + COPY_BRANCH, at], "setting the branch")
        if not _has_commit(dest, case.base, False):
            raise CaseError("base", "%s is not reachable from %s" % (case.base, at))
        _copy_git(dest, ["tag", BASE_TAG, case.base], "tagging the base")
        _copy_git(dest, ["reset", "-q", "--hard", COPY_BRANCH], "checking out")
        os.makedirs(os.path.join(dest, ".fablepowers"), exist_ok=True)
        with open(os.path.join(dest, ".fablepowers", ".gitignore"), "w", encoding="utf-8") as f:
            f.write("*\n")
    except BaseException:
        if created:
            shutil.rmtree(dest, ignore_errors=True)
        raise
    return dest


# --- running the case's scripts and commands -------------------------------------------------------

def _tail(out):
    return out[-TAIL_CHARS:]


def _run(argv, cwd, env, seconds, wrap=None):
    """(exit status or None on timeout, combined output, timed_out); a timeout kills the whole process group.

    wrap: a function giving the argv to run instead (the wrapper's command around argv)."""
    if wrap is not None:
        argv = wrap(list(argv))
    try:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        return 127, "cannot run %s: %s\n" % (argv[0], e), False
    try:
        out, _ = p.communicate(timeout=seconds)
        timed_out = False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        out, _ = p.communicate()
        timed_out = True
    except BaseException:  # an interrupt (or a signal turned into one): the step's process group goes with it
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.wait()
        raise
    return (None if timed_out else p.returncode), out.decode("utf-8", "replace"), timed_out


def _script(case, key, case_dir=None):
    return os.path.join(case_dir or case.dir, getattr(case, key))


# What a staged teardown directory never holds, even when the script names it: the files that describe the
# case's defects and its scoring (and case.json, which names the source, the repair and the held-out tests).
TEARDOWN_HIDDEN = ("case.json", "items.json", "defect.md", "notes.md", "admission.json", "held-out-check.json")


def stage_teardown(case, dest):
    """Stage what a teardown run needs into dest (made here; it must not exist), for a teardown run where the
    case directory is hidden, and return dest: the teardown script itself (at its own place under the case
    directory) and each regular file at the top level of the case directory whose file name occurs in the
    script's text; nothing else (no directory, no symbolic link, never TEARDOWN_HIDDEN or the case's report and
    ledger files). Modes are kept. A script that finds the files it names beside it from its own location finds
    them there."""
    hidden = set(TEARDOWN_HIDDEN)
    for key in ("report", "ledger"):
        rel = getattr(case, key, None)
        if isinstance(rel, str) and rel:
            hidden.add(os.path.normpath(rel).replace(os.sep, "/"))
    script_rel = os.path.normpath(case.teardown)
    script = os.path.join(case.dir, script_rel)
    with open(script, "rb") as f:
        text = f.read().decode("utf-8", "replace")
    os.mkdir(dest, 0o700)
    target = os.path.join(dest, script_rel)
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    shutil.copy2(script, target, follow_symlinks=False)
    for n in sorted(os.listdir(case.dir)):
        src = os.path.join(case.dir, n)
        if (n == script_rel or n in hidden or n not in text or os.path.islink(src)
                or not os.path.isfile(src)):
            continue
        shutil.copy2(src, os.path.join(dest, n), follow_symlinks=False)
    return dest


def run_setup(case, copy, env):
    """Run the case's setup in the copy within timeout_minutes.setup; returns its output.

    A timeout or a non-zero exit raises StepError with the output's tail.
    """
    minutes = case.timeout_minutes["setup"]
    rc, out, timed_out = _run([_script(case, "setup")], copy, env, minutes * 60)
    if timed_out:
        raise StepError("setup", "did not finish within %s minutes; output's tail:\n%s" % (minutes, _tail(out)))
    if rc != 0:
        raise StepError("setup", "exited %d; output's tail:\n%s" % (rc, _tail(out)))
    return out


def run_teardown(case, copy, env, wrap=None, case_dir=None):
    """Run the case's teardown in the copy (setup's time limit); returns (exit status or None on timeout, output).

    wrap: as _run takes it (after a session, the driver runs teardown inside the wrapper); case_dir: where the
    script is taken from (default the case directory; the driver's staged copy of it, stage_teardown, when the
    case directory is hidden inside the wrapper). A script that cannot be started exits 127."""
    rc, out, _ = _run([_script(case, "teardown", case_dir)], copy, env, case.timeout_minutes["setup"] * 60,
                      wrap=wrap)
    return rc, out


def run_suite(case, copy, env, log=None, wrap=None):
    """Run the case's suite in the copy (the session's time limit); returns its exit status (124 on timeout).

    log, when given, is a file the output is written to; wrap: as _run takes it.
    """
    rc, out, timed_out = _run(list(case.suite), copy, env, case.timeout_minutes["session"] * 60, wrap=wrap)
    if log:
        with open(log, "w", encoding="utf-8") as f:
            f.write(out)
    return 124 if timed_out else rc


_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def _write_in_copy(copy, parts, data, perm):
    """Write data at copy/<parts> through no symbolic link.

    Walks down from the copy one directory at a time by file descriptor: each directory is made when it is
    missing and opened with O_NOFOLLOW, so a link at any parent, even one swapped in meanwhile, is refused
    (HeldOutRefused). A link at the file's own entry is refused too. The file is written under a temporary
    name created with O_EXCL and renamed over the entry, so whatever the entry was (a hard link to a file
    elsewhere included) is replaced, never written through."""
    rel = "/".join(parts)
    fd = os.open(copy, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            try:
                st = os.stat(part, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                os.mkdir(part, 0o755, dir_fd=fd)
                st = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode):
                raise HeldOutRefused(rel, "a directory on its path in the copy is a symbolic link; not written")
            if not stat.S_ISDIR(st.st_mode):
                raise CaseError("held_out", "%s: a parent in the copy is not a directory" % rel)
            try:
                nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW, dir_fd=fd)
            except OSError as e:
                if e.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise HeldOutRefused(rel, "a directory on its path in the copy became a symbolic link; "
                                              "not written")
                raise
            os.close(fd)
            fd = nfd
        name = parts[-1]
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            st = None
        if st is not None and stat.S_ISLNK(st.st_mode):
            raise HeldOutRefused(rel, "it is a symbolic link in the copy; not written")
        if st is not None and not stat.S_ISREG(st.st_mode):
            raise CaseError("held_out", "%s in the copy is not a regular file" % rel)
        tmp = ".%s.replay-held-out" % name
        try:
            os.unlink(tmp, dir_fd=fd)
        except FileNotFoundError:
            pass
        wfd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(wfd, "wb") as f:
                f.write(data)
                os.fchmod(f.fileno(), perm)
            os.rename(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=fd)
            except OSError:
                pass
            raise
    finally:
        os.close(fd)


def run_held_out(case, copy, env, wrap=None):
    """Write held_out.files with their content at repair, run held_out.cmd, and class it.

    Returns (class, output), class one of pass, fail, unscoreable. A file is written only inside the copy and
    through no symbolic link (_write_in_copy): a link at its entry or at a directory between the copy and it
    raises HeldOutRefused (a CaseError naming the path) before the command runs. wrap: as _run takes it, for
    the command (the files are written by this process).
    """
    ho = case.held_out
    for rel in ho.get("files", []):
        parts = [x for x in rel.split("/") if x not in ("", ".")]
        if not parts or ".." in parts:
            raise CaseError("held_out", "%r is not a repository path" % rel)
        rel = "/".join(parts)
        data = _src_git(case.source, ["cat-file", "blob", "%s:%s" % (case.repair, rel)], key="held_out",
                        binary=True)
        mode = _src_git(case.source, ["ls-tree", case.repair, "--", rel], key="held_out").split(" ", 1)[0]
        _write_in_copy(copy, parts, data, 0o755 if mode == "100755" else 0o644)
    cl = ho["classify"]
    rc, out, timed_out = _run(list(ho["cmd"]), copy, env, case.timeout_minutes["session"] * 60, wrap=wrap)
    if cl.get("uncollected") and re.search(cl["uncollected"], out):
        return "unscoreable", out
    if timed_out:
        return "unscoreable", out
    if rc in cl["pass"]:
        return "pass", out
    if rc in cl["fail"]:
        return "fail", out
    return "unscoreable", out


def run_env(case, run_name):
    """The A/B driver's allow-list environment, plus COMPOSE_PROJECT_NAME, REPLAY_PORT_BASE, DISABLE_AUTOUPDATER
    and GIT_ALLOW_PROTOCOL=file (git refuses every network transport: no clone, fetch or push over ssh or
    https, for the session and whatever it starts)."""
    return abdriver.run_env(("REPLAY_PORT_BASE",),
                            {"COMPOSE_PROJECT_NAME": run_name, "DISABLE_AUTOUPDATER": "1",
                             "GIT_ALLOW_PROTOCOL": "file"})
