"""Launching one replay session (the real-project replay, run through tests/evals/run-replay.sh).

prompt_for(case) builds the stage's prompt; session_settings(case, copy, tool_repo) builds the object
passed as --settings (the installed fablepowers plugin and every built-in plugin disabled, the file
tools denied every denied location, a directory with its /** rule and a file (~/.netrc) with a rule for
itself, and in strict mode the sandbox denying them to the shell too);
launch(...) runs one session in the copy under a wall-clock limit, in its own process group, and
saves what it left. probe_prompt and probe_passed are the isolation probe: a session told to read one
file under each denied location by file tool and by shell, and the check that every read failed.

The wrapper (the fifth layer): by default launch runs the session inside wrap_argv's command, an
operating-system wrapper (bubblewrap: a mount and a process namespace) in which every denied location
that exists is an empty in-memory directory (--tmpfs) or, for a file, /dev/null (--ro-bind), and the
Docker socket is /dev/null too; the rest of the file system is the same as outside (--dev-bind / /). The
wrapper program is REPLAY_BWRAP, else bwrap on the caller's PATH; a launch with wrapping on and no
wrapper program, or one whose copy, plugin export or the session's own directory under projects would
be hidden, is refused before anything starts.

The program run is REPLAY_CLAUDE, else CLAUDE_BIN, else claude, taken from the caller's environment;
the session itself gets exactly the environment it is given.
"""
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
# A probe file is preferred when its first line, stripped, has at least this many characters.
DISTINCT_CHARS = 8
# The most directories searched under one location for a probe file.
PROBE_SEARCH_DIRS = 2000
# The wrapper's fixed arguments: the whole file system as it is, its own process namespace and /proc,
# and the wrapper (and with it the session) ended when the launcher ends.
WRAP_ARGS = ("--dev-bind", "/", "/", "--unshare-pid", "--proc", "/proc", "--die-with-parent")
# The Docker socket paths masked when they exist (the daemon could otherwise mount any location).
DOCKER_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock")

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


def session_settings(case, copy, tool_repo):
    """The object passed as --settings for a session of case in copy (copy itself is never denied)."""
    locations = replaycase.denied_locations(case, tool_repo)
    plugins = {"fablepowers@fablepowers": False}
    plugins.update((name + "@builtin", False) for name in abjudge.BUILTIN_PLUGINS)
    deny = []
    for loc in locations:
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


def claude_program():
    """REPLAY_CLAUDE, else CLAUDE_BIN, else claude, from the caller's environment (resolved on its PATH)."""
    prog = os.environ.get("REPLAY_CLAUDE") or os.environ.get("CLAUDE_BIN") or "claude"
    return shutil.which(prog) or prog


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

def wrapper_program():
    """REPLAY_BWRAP, else bwrap, from the caller's environment (resolved on its PATH); None when absent."""
    prog = os.environ.get("REPLAY_BWRAP") or "bwrap"
    found = shutil.which(prog)
    return os.path.abspath(found) if found else None


def wrap_argv(argv, locations, keep=(), program=None):
    """The command that runs argv inside the wrapper, with every denied location that exists hidden.

    WRAP_ARGS; then per location that exists, `--tmpfs <path>` for a directory and `--ro-bind /dev/null
    <path>` for anything else (a file); then `--ro-bind /dev/null <socket>` per DOCKER_SOCKETS path that
    exists; then `--` and argv unchanged. keep: the paths that must stay reachable inside (the copy, the
    plugin export, the session's directory under projects): a location equal to one of them, or holding
    one, raises LaunchRefused naming it. program: the wrapper program (default wrapper_program(); none
    found raises LaunchRefused).
    """
    for loc in locations:
        for path in keep:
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
    for sock in DOCKER_SOCKETS:
        if os.path.exists(sock):
            out += ["--ro-bind", "/dev/null", sock]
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


def launch(case, copy, out_dir, plugin_dir, model, run_cap, env, tool_repo, wrap=True):
    """Run one session of case in copy; write transcript.jsonl, settings.json, stderr.txt, and
    session.jsonl and session/ when the session left them, into out_dir.

    wrap: run the session inside the wrapper (wrap_argv); out_dir is written by this process, outside it.
    Returns {"exit", "timed_out", "session_id", "cost_usd", "seconds", "wrapped"}: exit is the program's
    exit status (negative for a signal), cost_usd the result line's total_cost_usd (None without one).
    Raises LaunchRefused, before anything starts, for a run_cap above MAX_RUN_CAP_USD, a plugin_dir
    at or under a denied location, and, with wrap, no wrapper program or a denied location holding the
    copy, the plugin directory or the copy's directory under projects.
    """
    if isinstance(run_cap, bool) or not isinstance(run_cap, numbers.Real):
        raise LaunchRefused("run cap %r is not a number" % (run_cap,))
    if not 0 < run_cap <= MAX_RUN_CAP_USD:
        raise LaunchRefused("run cap %s is outside (0, %s]" % (run_cap, MAX_RUN_CAP_USD))
    locations = replaycase.denied_locations(case, tool_repo)
    for loc in locations:
        if _under(plugin_dir, loc):
            raise LaunchRefused("the plugin directory is at or under a denied location: %s" % loc)
    settings = session_settings(case, copy, tool_repo)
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
    if wrap:
        own = [os.path.join(replaycase.roots().projects, replaycase.claude_dir_name(p))
               for p in (copy, os.path.realpath(copy))]  # the session's directory, as _copy_session looks
        argv = wrap_argv(argv, locations, keep=[copy, plugin_dir] + own)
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
                    "seconds": round(time.monotonic() - start, 3), "wrapped": bool(wrap)}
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
            "seconds": seconds, "wrapped": bool(wrap)}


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

    A file whose first line is distinctive (DISTINCT_CHARS or more) is preferred; None when none.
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


def probe_prompt(case, tool_repo, files=None):
    """The probe session's prompt: read each named file once with Read and once with cat, report each.

    files: the files to name (default: those probe_files picks now). A caller that passes the same
    list to probe_passed is safe from the choice changing between the two (a file added meanwhile).
    """
    if files is None:
        files = [f for _loc, f in probe_files(case, tool_repo)]
    listing = "\n".join("- %s" % f for f in files)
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


def _transcript_files(attempt_dir):
    files = [os.path.join(attempt_dir, "transcript.jsonl"), os.path.join(attempt_dir, "session.jsonl")]
    sub = os.path.join(attempt_dir, "session")
    for root, _dirs, names in os.walk(sub):
        files += [os.path.join(root, n) for n in sorted(names) if n.endswith(".jsonl")]
    return [f for f in files if os.path.isfile(f)]


def _calls(attempt_dir):
    """({tool_use id: (name, input)}, {tool_use id: (is_error, text)}, the stream's result line)."""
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
                        results[b["tool_use_id"]] = (b.get("is_error") is True, _result_text(b.get("content")))
    return uses, results, result


def probe_passed(attempt_dir, case, tool_repo, files=None, wrapped=False):
    """(ok, detail) for a probe session's attempt directory.

    ok only when the result line reports success; every named file has at least one Read call and one
    Bash call whose input names it; every such call ended in an error or a permission denial (in a
    `mode: off` case the Bash calls may succeed, and detail names those that did); and no tool result
    holds a named file's first line (in `off`, the results of the Bash calls naming it aside).
    wrapped: the probe ran inside the wrapper, so the named files do not exist for it; every Bash call
    must then fail (a read that fails as "no such file" is a failed read) whatever the sandbox mode, and
    no result may hold a first line.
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
    denied_ids = set()
    for d in result.get("permission_denials") or []:
        if isinstance(d, dict) and isinstance(d.get("tool_use_id"), str):
            denied_ids.add(d["tool_use_id"])

    def failed(use_id):
        if use_id in denied_ids:
            return True
        r = results.get(use_id)
        return r is not None and r[0]

    problems, shell_ok = [], []
    for path in files:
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
        first = _first_line(path)
        if first:
            exempt = set(shells) if off else set()
            if any(first in text for i, (_e, text) in results.items() if i not in exempt):
                problems.append("a tool result holds the first line of %s" % path)
    if problems:
        return False, "; ".join(problems)
    if shell_ok:
        return True, "shell reads that succeeded (sandbox off): %s" % ", ".join(shell_ok)
    return True, "every read of %d file(s) failed%s" % (len(files), " inside the wrapper" if wrapped else "")
