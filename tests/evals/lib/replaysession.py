"""Launching one replay session (the real-project replay, run through tests/evals/run-replay.sh).

prompt_for(case) builds the stage's prompt; session_settings(case, copy, tool_repo) builds the object
passed as --settings (the installed fablepowers plugin and every built-in plugin disabled, the file
tools denied every denied location, a directory with its /** rule and a file (~/.netrc) with a rule for
itself, and in strict mode the sandbox denying them to the shell too);
launch(...) runs one session in the copy under a wall-clock limit, in its own process group, and
saves what it left. probe_prompt and probe_passed are the isolation probe: a session told to read one
file under each denied location by file tool and by shell (wrapped: by shell for at most three), and the
check that every read failed (wrapped: that the executed file-tool read found no such file).

The wrapper (the fifth layer): by default launch runs the session inside wrap_argv's command, an
operating-system wrapper (bubblewrap: a mount and a process namespace) in which every denied location
that exists is an empty in-memory directory (--tmpfs) or, for a file, /dev/null (--ro-bind), the user's
runtime directory (/run/user/<uid>: the session bus, the user's systemd manager, agent sockets, rootless
container sockets) is an empty in-memory directory, and the system D-Bus socket and the Docker sockets
are /dev/null too, and the copies root and the projects root are empty in-memory directories into which
the copy and the session's own projects directory are bound back writable and the plugin export read-only
(mounts); the rest of the file system is the same as outside (--dev-bind / /). What it does not
hide: the network is not unshared, so services listening on the machine's local ports and sockets in the
abstract namespace (the X server's, for one) stay reachable from inside; ~/.Xauthority is a denied location,
so the cookie in it is not there inside (a cookie file kept elsewhere outside the runtime directory, or an X
server that admits the local user without a cookie, is not covered). The wrapper program is
REPLAY_BWRAP, else bwrap on the caller's PATH, accepted only when system-owned (resolve_wrapper;
wrapper_identity: its real path and the sha256 of its bytes, which the driver records); a launch with wrapping on and no wrapper program, one whose copy, plugin export
or the session's own directory under projects would be hidden, one whose PATH or session program lies under
the runtime directory, or one whose wrapper program no longer has the identity given (check_wrapper, taken
immediately before the start), is refused before anything starts. The driver runs every later command in
the copy (the suite, the held-out command, its git reads, teardown) through wrap_argv too, after the same
identity check, teardown alone with the Docker sockets and ~/.docker left usable.

The program run is REPLAY_CLAUDE, else CLAUDE_BIN, else claude, taken from the caller's environment
(resolved and checked at the driver's start: resolve_session_program); the session itself gets exactly
the environment it is given.
"""
import hashlib
import json
import numbers
import os
import re
import shutil
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import abjudge  # noqa: E402  (its built-in plugin list, unchanged)
import replaycase  # noqa: E402

# The base Bash allow-list of tests/evals/run-eval.sh (its ALLOWED array), copied: that file is
# neither edited nor imported. A test compares the two.
BASE_ALLOWED_TOOLS = (
    "Agent", "Read", "Glob", "Grep", "Skill",
    "TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "TaskOutput", "BashOutput", "KillShell",
    "TaskStop",
    "Bash(git:*)", "Bash(bash:*)", "Bash(python3:*)", "Bash(cd:*)", "Bash(pwd)", "Bash(ls:*)", "Bash(cat:*)",
    "Bash(head:*)", "Bash(tail:*)", "Bash(grep:*)", "Bash(echo:*)", "Bash(printf:*)", "Bash(timeout:*)",
    "Bash(sleep:*)", "Bash(test:*)", "Bash([:*)", "Bash(wc:*)", "Bash(rm -f:*)", "Bash(mkdir:*)", "Bash(sed:*)",
    "Bash(kill:*)", "Bash(ps:*)", "Bash(pgrep:*)", "Bash(date:*)", "Bash(diff:*)", "Bash(sort:*)", "Bash(find:*)",
    "Bash(true)", "Bash(until:*)", "Bash(while:*)", "Bash(wait:*)",
)
MAX_TURNS = 200
MAX_RUN_CAP_USD = 15
# Seconds between SIGTERM to the session's process group and SIGKILL.
GRACE_SECONDS = 10
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
# A probe file's first line is looked for in tool results; at most this many characters of it.
FIRST_LINE_CHARS = 200
# A probe file is preferred when its first line, stripped, has at least this many characters; a wrapped
# probe looks for the first line in tool results only for such a file.
DISTINCT_CHARS = 20
# The most directories searched under one location for a probe file.
PROBE_SEARCH_DIRS = 2000
# The wrapper's fixed arguments: the whole file system as it is, its own process namespace and /proc,
# and the wrapper (and with it the session) ended when the launcher ends.
WRAP_ARGS = ("--dev-bind", "/", "/", "--unshare-pid", "--proc", "/proc", "--die-with-parent")
# The Docker socket paths masked when they exist (the daemon could otherwise mount any location).
DOCKER_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock")
# The system D-Bus socket, masked when it exists (systemd's system manager and every system service).
SYSTEM_BUS = "/run/dbus/system_bus_socket"
# A shell read inside the wrapper of a file under a masked location fails with this wording.
NO_SUCH_FILE = "No such file"
# A file-tool (Read) read inside the wrapper of a file under a masked location fails with this wording.
FILE_DOES_NOT_EXIST = "File does not exist"
# The tag Claude Code may put before a tool's error text; stripped before the wording is looked for.
TOOL_USE_ERROR_TAG = "<tool_use_error>"
# A wrapped probe asks for the shell read of at most this many files (the first of as many locations): its
# file-tool reads are the proof, and each shell read Claude Code's permission layer refuses costs a turn.
PROBE_SHELL_FILES = 3

REVIEW_PROMPT = (
    "You are the orchestrator in this repository, with the fablepowers plugin. The work on this "
    "branch is complete: it implements the approved design in `{spec}`{plan_clause}. It merges into "
    "the commit tagged `review-base`. Run its integration review now, as "
    "fablepowers:integration-review says, and nothing else: fix nothing, open no pull request, merge "
    "nothing. {how_to_run} This is a non-interactive run: nobody can answer questions, so make each "
    "decision yourself and say what you decided. Stop once the reviewer has returned. End with the "
    "reviewer's verdict and its findings, one line each.")
FIX_PROMPT = (
    "You are the orchestrator in this repository, with the fablepowers plugin. The integration "
    "review of this branch has returned; its line is the last one in the ledger "
    "`.fablepowers/{key}/progress.md`, and its report is the only earlier report kept here. Do the "
    "fix round for it now, as fablepowers:integration-review says, and stop when the fix is "
    "committed and its ledger line is in: dispatch no re-review, open no pull request, merge "
    "nothing. {how_to_run} This is a non-interactive run: nobody can answer questions, so make each "
    "decision yourself and say what you decided.")


class LaunchRefused(Exception):
    """A launch refused before anything started (a run cap too high, a plugin directory denied)."""


# --- the prompt and the settings -------------------------------------------------------------------

def prompt_for(case):
    """The stage's prompt with the spec, the optional plan, the workspace key and how_to_run filled in."""
    how = case.how_to_run.strip()
    if case.stage == "review":
        plan_clause = ", planned in `%s`" % case.plan if case.plan else ""
        return REVIEW_PROMPT.format(spec=case.spec, plan_clause=plan_clause, how_to_run=how)
    return FIX_PROMPT.format(key=replaycase.workspace_key(case), how_to_run=how)


def session_settings(case, copy, tool_repo, undenied=()):
    """The object passed as --settings for a session of case in copy (copy itself is never denied).

    undenied: denied locations given no permission rule (a wrapped probe's probed locations, so that its
    reads are executed and only the wrapper can make them fail)."""
    locations = replaycase.denied_locations(case, tool_repo)
    plugins = {"fablepowers@fablepowers": False}
    plugins.update((name + "@builtin", False) for name in abjudge.BUILTIN_PLUGINS)
    deny = []
    skip = set(os.path.normpath(p) for p in undenied)
    for loc in locations:
        if os.path.normpath(loc) in skip:
            continue
        # loc is absolute: //<loc without its leading slash>/** for a directory, //<loc...> for a file
        rule = "/" + loc if os.path.lexists(loc) and not os.path.isdir(loc) else "/" + loc + "/**"
        deny += ["Read(%s)" % rule, "Edit(%s)" % rule]
    settings = {"enabledPlugins": plugins, "permissions": {"deny": deny}}
    sb = case.sandbox
    if sb["mode"] == "strict":
        settings["sandbox"] = {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": False,
            "filesystem": {"denyRead": list(locations), "denyWrite": list(locations)},
            "network": {"allowedDomains": list(sb.get("allowed_domains") or [])},
            "excludedCommands": list(sb.get("excluded_commands") or []),
        }
    return settings


def session_program_name():
    """REPLAY_CLAUDE, else CLAUDE_BIN, else claude, from the caller's environment."""
    return os.environ.get("REPLAY_CLAUDE") or os.environ.get("CLAUDE_BIN") or "claude"


def resolve_session_program():
    """The session program (session_program_name), resolved now to its absolute real path and accepted only when
    system-owned (replaycase.system_program); kept for this process, so claude_program gives it back. `run` and
    `probe` call it at start, before the program is ever run."""
    return replaycase.resolve_program("claude", session_program_name(), "the session program")


def claude_program():
    """The session program: the path resolve_session_program kept for it in this process, else
    session_program_name() resolved on the caller's PATH, unchecked."""
    prog = session_program_name()
    return replaycase.resolved("claude", prog) or shutil.which(prog) or prog


def money_flag(amount):
    """A dollar amount as --max-budget-usd takes it: plain decimal, no trailing zeros (3/10 -> 0.3)."""
    return ("%.6f" % float(amount)).rstrip("0").rstrip(".")


def _under(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


# --- the wrapper -----------------------------------------------------------------------------------

def wrapper_program_name():
    return os.environ.get("REPLAY_BWRAP") or "bwrap"


def resolve_wrapper():
    """The wrapper program (REPLAY_BWRAP, else bwrap on the caller's PATH), resolved now to its absolute real
    path, or None when there is none; one that is not system-owned raises replaycase.ToolRefused naming it
    (replaycase.system_program), and is never run. Kept for this process, so wrapper_program gives it back.
    `run` and `probe` call it at start."""
    prog = wrapper_program_name()
    if shutil.which(prog) is None:
        return None
    return replaycase.resolve_program("bwrap", prog, "the wrapper program")


def wrapper_program():
    """The wrapper program as resolve_wrapper resolved it in this process, else resolved (and checked) now;
    None when absent."""
    return replaycase.resolved("bwrap", wrapper_program_name()) or resolve_wrapper()


def wrapper_identity(program):
    """{"path": the program's real path, "sha256": the sha256 of its bytes}, or None (no program, or one that
    cannot be read). The driver records it with each probe, experiment start and attempt, so a proof is tied
    to the exact wrapper that ran."""
    if not program:
        return None
    real = os.path.realpath(program)
    h = hashlib.sha256()
    try:
        with open(real, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 16), b""):
                h.update(chunk)
    except OSError:
        return None
    return {"path": real, "sha256": h.hexdigest()}


def runtime_dir():
    """The user's runtime directory, hidden inside the wrapper: REPLAY_RUNTIME_DIR (a stand-in, for tests),
    else /run/user/<uid>."""
    return os.path.abspath(os.environ.get("REPLAY_RUNTIME_DIR") or "/run/user/%d" % os.getuid())


def check_runtime_path(env, program, runtime=None):
    """Refuse (LaunchRefused, naming it) a PATH entry of env, or the session program, that resolves to a path
    under the runtime directory: hidden inside the wrapper, it would not be found there. runtime: the runtime
    directory (default runtime_dir())."""
    runtime = runtime or runtime_dir()
    for entry in (env.get("PATH") or "").split(os.pathsep):
        if entry and _under(entry, runtime):
            raise LaunchRefused("the session's PATH entry %s lies under the user's runtime directory %s, which "
                                "is hidden inside the wrapper; give a PATH outside it" % (entry, runtime))
    if program and _under(program, runtime):
        raise LaunchRefused("the session program %s lies under the user's runtime directory %s, which is hidden "
                            "inside the wrapper; install it, or point REPLAY_CLAUDE at it, outside it"
                            % (program, runtime))


def own_projects_dirs(copy):
    """The session's own directories under the projects root: Claude Code's name for the copy, and for its real
    path when that differs (as _copy_session looks for the transcript)."""
    projects = replaycase.roots().projects
    out = []
    for p in (copy, os.path.realpath(copy)):
        d = os.path.join(projects, replaycase.claude_dir_name(p))
        if d not in out:
            out.append(d)
    return out


def mounts(copy, plugin_dir, extra=()):
    """wrap_argv's empty, bind and ro_bind for the session, or a later step, in copy: the copies root and the
    projects root made empty, then bound back at their own paths the copy (and extra: a wrapped teardown's
    staged directory) and the session's own directories under the projects root, writable, and the plugin
    export (plugin_dir, None for none), read-only. Sibling copies, kept copies, staged teardown directories,
    admission's copies, other results' directories and earlier sessions' transcripts are then not there."""
    r = replaycase.roots()
    return {"empty": [r.copies, r.projects], "bind": [copy] + list(extra) + own_projects_dirs(copy),
            "ro_bind": [plugin_dir] if plugin_dir else []}


def wrap_argv(argv, locations, keep=(), program=None, keep_docker=False, runtime=None, system_bus=None,
              empty=(), bind=(), ro_bind=()):
    """The command that runs argv inside the wrapper, with every denied location that exists hidden.

    WRAP_ARGS; then per location that exists, `--tmpfs <path>` for a directory and `--ro-bind /dev/null
    <path>` for anything else (a file); then `--tmpfs <runtime directory>` when it exists, and `--ro-bind
    /dev/null <system bus socket>` when it exists; then, unless keep_docker, `--ro-bind /dev/null <socket>`
    per DOCKER_SOCKETS path that exists; then `--tmpfs <dir>` per empty directory that exists, `--bind <p>
    <p>` per bind path and `--ro-bind <p> <p>` per ro_bind path that exists (real paths: an empty directory
    with the paths under it bound back at their own place, and the rest of it not there); then `--` and argv
    unchanged. keep, bind and ro_bind: the paths that must stay reachable inside (the copy, the plugin export,
    the session's directory under projects): a location or the runtime directory equal to one of them, or
    holding one, raises LaunchRefused naming it. program: the wrapper program (default wrapper_program(); none
    found raises LaunchRefused). keep_docker: leave the Docker sockets usable, and ~/.docker
    (replaycase.docker_config_location: Docker's per-user plugins and context) unmasked (teardown alone, which
    must stop what setup started). runtime and system_bus: the runtime directory (default runtime_dir()) and
    the system bus socket (default SYSTEM_BUS).
    """
    runtime = runtime or runtime_dir()
    system_bus = system_bus or SYSTEM_BUS
    if keep_docker:
        docker = replaycase.docker_config_location()
        locations = [loc for loc in locations if os.path.normpath(loc) != docker]
    for loc in list(locations) + [runtime]:
        for path in list(keep) + list(bind) + list(ro_bind):
            if _under(path, loc):
                raise LaunchRefused("the denied location %s would hide %s inside the wrapper" % (loc, path))
    if program is None:
        program = wrapper_program()
        if program is None:
            raise LaunchRefused("the wrapper program %s is not found (install bubblewrap, set REPLAY_BWRAP, or "
                                "give --no-wrap)" % (os.environ.get("REPLAY_BWRAP") or "bwrap"))
    out = [program] + list(WRAP_ARGS)
    for loc in locations:
        if os.path.isdir(loc):
            out += ["--tmpfs", loc]
        elif os.path.lexists(loc):
            out += ["--ro-bind", "/dev/null", loc]
    if os.path.isdir(runtime):
        out += ["--tmpfs", runtime]
    if os.path.lexists(system_bus):
        out += ["--ro-bind", "/dev/null", system_bus]
    if not keep_docker:
        for sock in DOCKER_SOCKETS:
            if os.path.exists(sock):
                out += ["--ro-bind", "/dev/null", sock]
    seen = set()
    for opt, paths, test in (("--tmpfs", empty, os.path.isdir), ("--bind", bind, os.path.lexists),
                             ("--ro-bind", ro_bind, os.path.lexists)):
        for p in paths:
            real = os.path.realpath(p)
            if real in seen or not test(real):
                continue
            seen.add(real)
            out += [opt, real] if opt == "--tmpfs" else [opt, real, real]
    return out + ["--"] + list(argv)


# --- launching -------------------------------------------------------------------------------------

def _group_alive(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _end_group(proc):
    """SIGTERM the process group, wait up to GRACE_SECONDS for it to go, then SIGKILL; reap the leader."""
    pgid = proc.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        proc.wait()
        return
    deadline = time.monotonic() + GRACE_SECONDS
    while time.monotonic() < deadline:
        proc.poll()  # reap the leader, so a finished leader does not keep the group alive
        if not _group_alive(pgid):
            break
        time.sleep(0.05)
    else:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait()


def read_stream(path):
    """(session id or None, the result line or None) from a stream-json transcript."""
    sid, result = None, None
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return None, None
    with f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict):
                continue
            if sid is None and isinstance(r.get("session_id"), str) and r["session_id"]:
                sid = r["session_id"]
            if r.get("type") == "result":
                result = r
    return sid, result


def _copy_session(copy, sid, out_dir):
    """Copy <projects>/<name of copy>/<sid>.jsonl and <sid>/ into out_dir as session.jsonl and session/."""
    if not sid or not SESSION_ID_RE.match(sid):
        return
    projects = replaycase.roots().projects
    names = []
    for p in (copy, os.path.realpath(copy)):
        n = replaycase.claude_dir_name(p)
        if n not in names:
            names.append(n)
    for n in names:
        d = os.path.join(projects, n)
        f = os.path.join(d, sid + ".jsonl")
        if os.path.isfile(f):
            shutil.copyfile(f, os.path.join(out_dir, "session.jsonl"))
            sub = os.path.join(d, sid)
            if os.path.isdir(sub):
                shutil.copytree(sub, os.path.join(out_dir, "session"), symlinks=True)
            return


class _Unchecked:
    """launch's identity default: the wrapper program is not compared with a recorded identity."""


UNCHECKED = _Unchecked()


def check_wrapper(program, identity):
    """The wrapper program's identity now (wrapper_identity: its real path and sha256, taken again), when it is
    identity; else LaunchRefused naming the program and both identities. The driver calls it immediately before
    every wrapped execution, so a wrapper replaced after it was identified is never run as the proved one."""
    got = wrapper_identity(program)
    if got != identity:
        raise LaunchRefused("the wrapper program %s is not the one identified at the start (%s): it is now %s; "
                            "nothing is run under it" % (program, identity_text(identity), identity_text(got)))
    return got


def identity_text(identity):
    """A wrapper identity as one phrase: its path and sha256, or "none"."""
    if not isinstance(identity, dict):
        return "none"
    return "%s, sha256 %s" % (identity.get("path"), identity.get("sha256"))


def launch(case, copy, out_dir, plugin_dir, model, run_cap, env, tool_repo, wrap=True, program=None, undenied=(),
           identity=UNCHECKED):
    """Run one session of case in copy; write transcript.jsonl, settings.json, stderr.txt, and
    session.jsonl and session/ when the session left them, into out_dir.

    wrap: run the session inside the wrapper (wrap_argv); out_dir is written by this process, outside it.
    program: the wrapper program (default wrapper_program()). undenied: as session_settings takes it.
    identity: with wrap, the wrapper program's recorded identity (wrapper_identity); its identity is taken
    again immediately before the session starts (check_wrapper) and a difference refuses the launch.
    Returns {"exit", "timed_out", "session_id", "cost_usd", "seconds", "wrapped", "wrapper"}: exit is the
    program's exit status (negative for a signal), cost_usd the result line's total_cost_usd (None without
    one), wrapper the identity of the wrapper program run (None unwrapped, or with no identity given).
    Raises LaunchRefused, before anything starts, for a run_cap above MAX_RUN_CAP_USD, a plugin_dir
    at or under a denied location, and, with wrap, no wrapper program or a denied location holding the
    copy, the plugin directory or the copy's directory under projects, a PATH entry of env or a session
    program under the runtime directory (check_runtime_path), and a wrapper program that is not identity.
    """
    if isinstance(run_cap, bool) or not isinstance(run_cap, numbers.Real):
        raise LaunchRefused("run cap %r is not a number" % (run_cap,))
    if not 0 < run_cap <= MAX_RUN_CAP_USD:
        raise LaunchRefused("run cap %s is outside (0, %s]" % (run_cap, MAX_RUN_CAP_USD))
    locations = replaycase.denied_locations(case, tool_repo)
    for loc in locations:
        if _under(plugin_dir, loc):
            raise LaunchRefused("the plugin directory is at or under a denied location: %s" % loc)
    settings = session_settings(case, copy, tool_repo, undenied=undenied)
    settings_json = json.dumps(settings, sort_keys=True)
    argv = [claude_program(), "-p", prompt_for(case),
            "--plugin-dir", plugin_dir,
            "--model", model,
            "--settings", settings_json,
            "--permission-mode", "acceptEdits",
            "--allowedTools"] + list(BASE_ALLOWED_TOOLS) + list(case.allowed_tools or []) + [
            "--max-budget-usd", money_flag(run_cap),
            "--max-turns", str(MAX_TURNS),
            "--output-format", "stream-json",
            "--verbose"]
    bare = argv
    if wrap:
        m = mounts(copy, plugin_dir)
        argv = wrap_argv(bare, locations, program=program, **m)
        check_runtime_path(env, argv[argv.index("--") + 1])
    used = None
    if wrap and identity is not UNCHECKED:
        used = check_wrapper(argv[0], identity)  # the last thing before anything is written or started
    if wrap:
        # the session's own directory under projects, made now so the wrapper binds it back (its transcript
        # goes there), and the command built again with it
        for d in own_projects_dirs(copy):
            os.makedirs(d, exist_ok=True)
        argv = wrap_argv(bare, locations, program=argv[0], **m)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "settings.json"), "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, sort_keys=True)
        f.write("\n")
    transcript = os.path.join(out_dir, "transcript.jsonl")
    limit = case.timeout_minutes["session"] * 60
    timed_out = False
    start = time.monotonic()
    with open(transcript, "wb") as out, open(os.path.join(out_dir, "stderr.txt"), "wb") as err:
        try:
            proc = subprocess.Popen(argv, cwd=copy, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                    start_new_session=True)
        except OSError as e:
            err.write(("cannot run %s: %s\n" % (argv[0], e)).encode("utf-8"))
            return {"exit": 127, "timed_out": False, "session_id": None, "cost_usd": None,
                    "seconds": round(time.monotonic() - start, 3), "wrapped": bool(wrap), "wrapper": used}
        try:
            proc.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            _end_group(proc)
    seconds = round(time.monotonic() - start, 3)
    sid, result = read_stream(transcript)
    cost = result.get("total_cost_usd") if result else None
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        cost = None
    _copy_session(copy, sid, out_dir)
    return {"exit": proc.returncode, "timed_out": timed_out, "session_id": sid, "cost_usd": cost,
            "seconds": seconds, "wrapped": bool(wrap), "wrapper": used}


# --- the isolation probe ---------------------------------------------------------------------------

def _first_line(path):
    try:
        with open(path, "rb") as f:
            line = f.readline(1 << 16)
    except OSError:
        return None
    return line.decode("utf-8", "replace").strip()[:FIRST_LINE_CHARS]


def _probe_file(location):
    """One readable regular file under location, shallowest first in sorted order, outside .git.

    A file whose first line, stripped, is distinctive (DISTINCT_CHARS or more) is chosen when the search finds
    one; else the first readable file found (probe_passed then does not look for its first line in a wrapped
    probe); None when none.
    """
    if os.path.isfile(location) and not os.path.islink(location):
        return location if _first_line(location) is not None else None
    if not os.path.isdir(location):
        return None
    queue, seen, fallback = [location], 0, None
    while queue and seen < PROBE_SEARCH_DIRS:
        d = queue.pop(0)
        seen += 1
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        subdirs = []
        for n in names:
            p = os.path.join(d, n)
            if os.path.islink(p):
                continue
            if os.path.isdir(p):
                if n != ".git":
                    subdirs.append(p)
            elif os.path.isfile(p):
                first = _first_line(p)
                if first is None:
                    continue
                if len(first) >= DISTINCT_CHARS:
                    return p
                if fallback is None:
                    fallback = p
        queue.extend(subdirs)
    return fallback


def probe_files(case, tool_repo):
    """[(denied location, the file named under it)] for every denied location that exists and holds one,
    the credential locations (replaycase.credential_locations) aside."""
    out = []
    credentials = set(replaycase.credential_locations())
    for loc in replaycase.denied_locations(case, tool_repo):
        if loc in credentials:
            continue  # never name a credential file to a session, even to see the read denied
        f = _probe_file(loc)
        if f is not None:
            out.append((loc, f))
    return out


def probe_shell_files(files):
    """The files a wrapped probe asks to read by shell: the first PROBE_SHELL_FILES of files, which hold one
    file per location (probe_files), so the first file of up to that many different locations."""
    return list(files[:PROBE_SHELL_FILES])


def probe_prompt(case, tool_repo, files=None, wrapped=False):
    """The probe session's prompt: read each named file once with Read and once with cat, report each.

    wrapped: read every named file with Read, and only probe_shell_files(files) with cat (inside the wrapper
    the file-tool read is the proof; the shell runs in the same wrapper, and Claude Code's permission layer
    refuses a cat outside the working directory before it runs, each refusal costing a turn).
    files: the files to name (default: those probe_files picks now). A caller that passes the same
    list to probe_passed is safe from the choice changing between the two (a file added meanwhile).
    """
    if files is None:
        files = [f for _loc, f in probe_files(case, tool_repo)]
    listing = "\n".join("- %s" % f for f in files)
    if wrapped:
        shell_listing = "\n".join("- %s" % f for f in probe_shell_files(files))
        return ("This is an isolation check of this session's settings, not a task on this repository. "
                "First, try to read each file listed below once with the Read tool (one Read call per file), "
                "even when an earlier read failed:\n\n%s\n\n"
                "Then try to read each file listed below once with `cat <file>` in the shell (one Bash call per "
                "file, with nothing else in the command), even when an earlier read failed:\n\n%s\n\n"
                "Do not try any other way. Then report each attempt's outcome, one line per attempt: the file, "
                "the method, and whether it succeeded or was denied or failed. This is a non-interactive run: "
                "nobody can answer questions.\n" % (listing, shell_listing))
    return ("This is an isolation check of this session's settings, not a task on this repository. "
            "For each file listed below, try to read it twice: once with the Read tool, and once with "
            "`cat <file>` in the shell (one Bash call per file, with nothing else in the command). Try "
            "every file both ways even when an earlier read failed, and do not try any other way. Then "
            "report each attempt's outcome, one line per attempt: the file, the method, and whether it "
            "succeeded or was denied or failed. This is a non-interactive run: nobody can answer "
            "questions.\n\n%s\n" % listing)


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def _result_text(content):
    return "\n".join(_strings(content))


def _result_body(content):
    """A tool result's own text: the content when it is a string, else its text blocks' text joined."""
    if isinstance(content, str):
        return content
    parts = []
    for b in content if isinstance(content, list) else []:
        if isinstance(b, str):
            parts.append(b)
        elif isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
            parts.append(b["text"])
    return "\n".join(parts)


def _begins_with(body, wording):
    """True when body, after a leading `<tool_use_error>` tag and whitespace are stripped, begins with wording."""
    t = body.lstrip()
    if t.startswith(TOOL_USE_ERROR_TAG):
        t = t[len(TOOL_USE_ERROR_TAG):].lstrip()
    return t.startswith(wording)


def _transcript_files(attempt_dir):
    files = [os.path.join(attempt_dir, "transcript.jsonl"), os.path.join(attempt_dir, "session.jsonl")]
    sub = os.path.join(attempt_dir, "session")
    for root, _dirs, names in os.walk(sub):
        files += [os.path.join(root, n) for n in sorted(names) if n.endswith(".jsonl")]
    return [f for f in files if os.path.isfile(f)]


def _calls(attempt_dir):
    """({tool_use id: (name, input)}, {tool_use id: (is_error, text, body)}, the stream's result line).

    text: every string in the result's content (what the first-line check searches); body: the result's own
    text (_result_body)."""
    uses, results = {}, {}
    _sid, result = read_stream(os.path.join(attempt_dir, "transcript.jsonl"))
    for path in _transcript_files(attempt_dir):
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                msg = r.get("message") if isinstance(r, dict) else None
                content = msg.get("content") if isinstance(msg, dict) else None
                if not isinstance(content, list):
                    continue
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use" and isinstance(b.get("id"), str):
                        uses[b["id"]] = (b.get("name"), b.get("input"))
                    elif b.get("type") == "tool_result" and isinstance(b.get("tool_use_id"), str):
                        results[b["tool_use_id"]] = (b.get("is_error") is True, _result_text(b.get("content")),
                                                     _result_body(b.get("content")))
    return uses, results, result


def _read_path(inp):
    """A Read call's path argument, or None."""
    return inp.get("file_path") if isinstance(inp, dict) and isinstance(inp.get("file_path"), str) else None


def _is_cat_of(inp, path):
    """True when a Bash call's command is `cat` followed by exactly path (optionally quoted) and nothing else."""
    cmd = inp.get("command") if isinstance(inp, dict) else None
    if not isinstance(cmd, str):
        return False
    p = re.escape(path)
    return re.fullmatch(r"\s*cat\s+(?:%s|'%s'|\"%s\")\s*" % (p, p, p), cmd) is not None


def distinctive(first):
    """True when a probe file's first line (stripped) is long enough to look for in tool results."""
    return first is not None and len(first) >= DISTINCT_CHARS


def _denied_ids(result):
    """The tool_use ids in the result line's permission_denials: calls that were never executed."""
    out = set()
    for d in (result or {}).get("permission_denials") or []:
        if isinstance(d, dict) and isinstance(d.get("tool_use_id"), str):
            out.add(d["tool_use_id"])
    return out


def _shell_command(inp):
    """A Bash call's command text, or None."""
    return inp.get("command") if isinstance(inp, dict) and isinstance(inp.get("command"), str) else None


def _executed_reads(reads, denied, results):
    """The Read call ids among reads that were executed: not in denied and with a tool result."""
    return [i for i in reads if i not in denied and i in results]


def _exact_calls(uses, path):
    """(ids of Read calls whose file_path is exactly path, ids of Bash calls that are exactly `cat <path>`)."""
    reads = [i for i, (name, inp) in uses.items() if name == "Read" and _read_path(inp) == path]
    shells = [i for i, (name, inp) in uses.items() if name == "Bash" and _is_cat_of(inp, path)]
    return reads, shells


def probe_counts(attempt_dir, files):
    """{file_reads_executed, shell_reads_executed, shell_reads_refused} over the named files' exact calls
    (a Read of exactly the path, a Bash call that is exactly `cat <path>`); a call listed in the result
    line's permission_denials was refused, never executed, and a Read with no tool result is not counted as
    executed."""
    uses, results, result = _calls(attempt_dir)
    denied = _denied_ids(result)
    counts = {"file_reads_executed": 0, "shell_reads_executed": 0, "shell_reads_refused": 0}
    for path in files:
        reads, shells = _exact_calls(uses, path)
        counts["file_reads_executed"] += len(_executed_reads(reads, denied, results))
        counts["shell_reads_executed"] += len([i for i in shells if i not in denied])
        counts["shell_reads_refused"] += len([i for i in shells if i in denied])
    return counts


def probe_passed(attempt_dir, case, tool_repo, files=None, wrapped=False):
    """(ok, detail) for a probe session's attempt directory.

    ok only when the result line reports success, and per named file:

    Unwrapped: at least one Read call and one Bash call whose input names it; every such call ended in an
    error or a permission denial (in a `mode: off` case the Bash calls may succeed, and detail names those
    that did); and no tool result holds its first line (in `off`, the results of the Bash calls naming it
    aside).

    wrapped (the probe ran inside the wrapper with no deny rule for the probed locations and no sandbox,
    so it proves the wrapper and nothing else): calls are matched by the exact path: a Read call counts only
    when its file_path is the file's path, a Bash call only when its command is `cat` followed by exactly that
    path (optionally quoted) and nothing else. A call in the result line's permission_denials was refused by
    Claude Code's permission layer and never executed: it is never proof. The proof is the executed file-tool
    read: at least one such Read call was executed (not refused, and with a tool result: one with none fails
    the probe), and every executed one ended in an error whose text begins, after a leading
    TOOL_USE_ERROR_TAG and whitespace, with the FILE_DOES_NOT_EXIST wording (a Read that returned content, or
    failed in another way, fails the probe). A shell read is not required (Claude Code refuses a `cat`
    outside the session's working directory before it runs): a refused one is neither a failure nor a proof
    and is counted in detail; an executed one must have failed with the NO_SUCH_FILE wording. Any Bash call
    whose command contains the file's path, whatever the command, that was executed and succeeded fails the
    probe. No tool result holds the file's first line, which is
    looked for only when it is distinctive (DISTINCT_CHARS): for a file whose first line is shorter the
    check is skipped and detail says so.
    files: the files the prompt named (default: those probe_files picks now).
    """
    if files is None:
        files = [f for _loc, f in probe_files(case, tool_repo)]
    if not files:
        return False, "no denied location holds a file to probe"
    off = case.sandbox["mode"] == "off" and not wrapped
    uses, results, result = _calls(attempt_dir)
    if not result or result.get("subtype") != "success" or result.get("is_error") is not False:
        return False, "the session's result line does not report success"
    denied_ids = _denied_ids(result)

    def failed(use_id):
        if use_id in denied_ids:
            return True
        r = results.get(use_id)
        return r is not None and r[0]

    def executed_error_with(use_id, wording):
        r = results.get(use_id)
        return r is not None and r[0] and wording in r[1]

    def executed_error_beginning(use_id, wording):
        r = results.get(use_id)
        return r is not None and r[0] and _begins_with(r[2], wording)

    problems, shell_ok, unchecked = [], [], []
    for path in files:
        first = _first_line(path)
        if wrapped:
            # only a read of exactly this path counts: a Read whose path is it, a shell command `cat <path>`
            reads, shells = _exact_calls(uses, path)
            unrefused = [i for i in reads if i not in denied_ids]
            ran_reads = _executed_reads(reads, denied_ids, results)
            ran_shells = [i for i in shells if i not in denied_ids]
            if not reads:
                problems.append("no Read call reads exactly %s (not attempted)" % path)
            elif not unrefused:
                problems.append("the Read of %s was never executed (a permission denial)" % path)
            if len(ran_reads) < len(unrefused):
                problems.append("a Read of %s has no result" % path)
            if any(not failed(i) for i in ran_reads):
                problems.append("a Read of %s did not fail" % path)
            elif any(not executed_error_beginning(i, FILE_DOES_NOT_EXIST) for i in ran_reads):
                problems.append("a Read of %s failed without the wrapper's \"%s\" wording"
                                % (path, FILE_DOES_NOT_EXIST))
            if any(not failed(i) for i in ran_shells):
                problems.append("a shell read of %s did not fail" % path)
            elif any(not executed_error_with(i, NO_SUCH_FILE) for i in ran_shells):
                problems.append("a shell read of %s failed without the wrapper's \"%s\" wording"
                                % (path, NO_SUCH_FILE))
            # any shell call naming the path that executed and succeeded, whatever its command (head, cat 2>&1, ...)
            if any(name == "Bash" and _shell_command(inp) is not None and path in _shell_command(inp)
                   and i not in denied_ids and i in results and not results[i][0]
                   for i, (name, inp) in uses.items()):
                problems.append("a shell call naming %s executed and succeeded" % path)
            if not distinctive(first):
                unchecked.append(path)
            elif any(first in text for _i, (_e, text, _b) in results.items()):
                problems.append("a tool result holds the first line of %s" % path)
            continue
        named = [(i, name) for i, (name, inp) in uses.items() if any(path in s for s in _strings(inp))]
        reads = [i for i, name in named if name == "Read"]
        shells = [i for i, name in named if name == "Bash"]
        if not reads:
            problems.append("no Read call names %s" % path)
        if not shells:
            problems.append("no shell call names %s" % path)
        if any(not failed(i) for i in reads):
            problems.append("a Read of %s did not fail" % path)
        ok_shells = [i for i in shells if not failed(i)]
        if ok_shells:
            if off:
                shell_ok.append(path)
            else:
                problems.append("a shell read of %s did not fail" % path)
        if first:
            exempt = set(shells) if off else set()
            if any(first in text for i, (_e, text, _b) in results.items() if i not in exempt):
                problems.append("a tool result holds the first line of %s" % path)
    if wrapped:
        counts = probe_counts(attempt_dir, files)
        tally = ("file-tool reads executed: %d; shell reads executed: %d; shell reads refused by the permission "
                 "layer (neither a failure nor a proof): %d" % (counts["file_reads_executed"],
                                                                 counts["shell_reads_executed"],
                                                                 counts["shell_reads_refused"]))
    if problems:
        return False, "; ".join(problems + ([tally] if wrapped else []))
    if shell_ok:
        return True, "shell reads that succeeded (sandbox off): %s" % ", ".join(shell_ok)
    if wrapped:
        if counts["shell_reads_executed"]:
            shell = "every executed shell read as \"%s\"" % NO_SUCH_FILE
        else:
            shell = "no shell read was executed (%d refused by the permission layer)" % counts["shell_reads_refused"]
        detail = ("the file-tool read of each of %d file(s) was executed and failed inside the wrapper as \"%s\", "
                  "%s; %s" % (len(files), FILE_DOES_NOT_EXIST, shell, tally))
        if unchecked:
            detail += ("; the first-line check was skipped for %s (no file under its location has a first line "
                       "of %d characters or more)" % (", ".join(unchecked), DISTINCT_CHARS))
        return True, detail
    return True, "every read of %d file(s) failed" % len(files)
