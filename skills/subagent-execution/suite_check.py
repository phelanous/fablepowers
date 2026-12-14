"""Run, record, find and time full-suite checks (run by ./suite-check).

Usage: python3 -I suite_check.py prepare <workspace> <id>
       python3 -I suite_check.py run <workspace> <run name> (-- '<command>' | --command-file <path>)
       python3 -I suite_check.py wait <workspace> <run name> --timeout <seconds>
       python3 -I suite_check.py status <workspace> <run name>
       python3 -I suite_check.py find <workspace> [-- '<command>' | --command-file <path>]
       python3 -I suite_check.py mode <workspace> <run name>
       python3 -I suite_check.py threshold

A run's files are <workspace>/reports/<run name>.log, .done and .pid (and
.refused, below), with run name `check-<id>-r<k>`; k counts from 1 per check
id. `prepare` reserves a run by creating its empty .log (under a lock, so two
callers never get one name) and is the only step that allocates a name.
Nothing is ever overwritten or removed; the helper writes nowhere but
<workspace>/reports/ (the lock file `.suite-check.lock` and temporaries live
there too).

States: starting (reserved, no .pid yet), running, done (.done exists),
refused (.refused exists), dead (no .done, and the runner is gone, or the
run has been starting for more than 60 seconds). `run` claims a reservation
that is starting, or one that went dead without ever being claimed (no .pid,
.done or .refused) while it is still the newest run of its id: a run whose
start was delayed past 60 seconds still runs, unless a newer run of the id
was prepared meanwhile. Two runs of one id never overlap: the claim and
`prepare` both happen under the lock, and `prepare` refuses while a run of
the id is starting or running.

When `run` refuses a run it could have claimed (a bad command, a usage
error, no git work tree, or a newer run prepared meanwhile, kind
`superseded`), nothing runs: it appends its error line to the run's .log
and writes the same line to .refused, so the run reads `refused`, does not
block `prepare`, and the reason stays with the run. A refusal for a run it
could not claim (never prepared, already running, done, refused or dead
after a claim) writes nothing.

A command is one shell string, run with `bash -c` in the current directory:
the single argument after `--`, or the content of --command-file. It is
trimmed of leading and trailing whitespace; two commands are the same when
the trimmed strings are byte-identical. An empty command, one with a newline
(or carriage return or NUL), an unreadable command file, and more than one
argument after `--` are refused (exit 2).

`.done` is `key value` lines, in this order: exit, tree, started (epoch
seconds), seconds (monotonic, rounded down), clean-start, clean-end, command.
It is written atomically, whatever the command's exit status (a command
killed by a signal gets 128 + the signal number). `.pid` holds the runner's
process id and its start time (`-` where the platform offers none; liveness
then rests on the process id alone).

Clean: `git status --porcelain --untracked-files=normal` prints nothing.

`mode` prints one line, `<fast|slow> measured <seconds>s, threshold <t>s`:
the mode, then the ledger's reason field, with the threshold it compared
against. `threshold` prints the threshold in force with no record, `threshold
<t>s`. The threshold is 180 seconds, or FABLEPOWERS_SUITE_THRESHOLD_SECONDS
when that is set: a positive whole number, anything else (the empty string
included) an error.

Every outcome an exit status carries is also printed on stdout, so a caller
reads a word and never needs `$?`: `wait` prints `done`, `dead`, `refused` or
`timeout`; `find` prints `hit <run name>` and then the record's lines, or
`miss`; `status` prints the state.

Exit codes: prepare, run, status, mode, threshold 0 on success; wait 0 done,
3 dead, 4 refused, 124 timeout; find 0 hit, 1 miss; every error 2, with one
stderr line `suite-check: <kind>: ...` and nothing on stdout, kind one of
usage, workspace, run, command, git, busy, state, superseded, record,
threshold (and python, from the launcher).

Stdlib only; Python 3.8+.
"""

import errno
import os
import re
import subprocess
import sys
import time

THRESHOLD_SECONDS = 180
THRESHOLD_ENV = "FABLEPOWERS_SUITE_THRESHOLD_SECONDS"
STARTING_LIMIT_SECONDS = 60
LOCK_NAME = ".suite-check.lock"
ID_RE = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
RUN_RE = re.compile(r"^check-(" + ID_RE + r")-r([1-9][0-9]*)$")
DONE_KEYS = ("exit", "tree", "started", "seconds", "clean-start", "clean-end", "command")


class Problem(Exception):
    def __init__(self, kind, message):
        Exception.__init__(self, message)
        self.kind = kind
        self.message = message


# --- arguments ---------------------------------------------------------------------


def check_command(cmd, source):
    cmd = cmd.strip()
    if not cmd:
        raise Problem("command", "%s is empty" % source)
    for ch, name in (("\n", "a newline"), ("\r", "a carriage return"), ("\0", "a NUL byte")):
        if ch in cmd:
            raise Problem("command", "%s contains %s; give one line" % (source, name))
    return cmd


def parse_command(rest, required):
    """rest: the arguments after the positional ones. Returns the command or None."""
    if not rest:
        if required:
            raise Problem("usage", "give the command as -- '<command>' or --command-file <path>")
        return None
    if rest[0] == "--":
        if len(rest) != 2:
            raise Problem("usage", "give exactly one argument after --, the whole command quoted "
                          "(got %d)" % (len(rest) - 1))
        return check_command(rest[1], "the command")
    if rest[0] == "--command-file":
        if len(rest) != 2:
            raise Problem("usage", "--command-file takes one path (got %d arguments)" % (len(rest) - 1))
        path = rest[1]
        try:
            with open(path, "rb") as f:
                data = f.read()
            text = data.decode("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise Problem("command", "cannot read command file %s: %s" % (path, e))
        return check_command(text, "command file %s" % path)
    raise Problem("usage", "unexpected argument %r; give -- '<command>' or --command-file <path>" % rest[0])


def reports_dir(workspace, create):
    if not os.path.isdir(workspace):
        raise Problem("workspace", "%s is not a directory" % workspace)
    reports = os.path.join(workspace, "reports")
    if create:
        try:
            os.makedirs(reports, exist_ok=True)
        except OSError as e:
            raise Problem("workspace", "cannot create %s: %s" % (reports, e))
    return reports


def check_run_name(name):
    if not RUN_RE.match(name):
        raise Problem("run", "%r is not a run name (check-<id>-r<k>)" % name)
    return name


def run_paths(reports, name):
    base = os.path.join(reports, name)
    return base + ".log", base + ".done", base + ".pid"


def refused_path(reports, name):
    return os.path.join(reports, name) + ".refused"


# --- git ---------------------------------------------------------------------------


def git(*args):
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        p = subprocess.run(("git",) + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=subprocess.DEVNULL, env=env)
    except OSError as e:
        raise Problem("git", "cannot run git: %s" % e)
    if p.returncode != 0:
        msg = p.stderr.decode("utf-8", "replace").strip().splitlines()
        raise Problem("git", "git %s failed in %s: %s" % (" ".join(args), os.getcwd(),
                                                          msg[0] if msg else "exit %d" % p.returncode))
    return p.stdout.decode("utf-8", "replace")


def current_tree():
    try:
        git("rev-parse", "--is-inside-work-tree")
    except Problem:
        raise Problem("git", "%s is not inside a git work tree" % os.getcwd())
    return git("rev-parse", "HEAD^{tree}").strip()


def is_clean():
    return git("status", "--porcelain", "--untracked-files=normal") == ""


# --- processes ---------------------------------------------------------------------


def process_start(pid):
    """The process's start time as a string, None when the process is gone,
    '-' when the platform offers no start time."""
    try:
        with open("/proc/%d/stat" % pid, "rb") as f:
            stat = f.read().decode("ascii", "replace")
        fields = stat[stat.rindex(")") + 2:].split()
        if fields[0] == "Z":
            return None
        return fields[19]  # field 22: starttime, in clock ticks since boot
    except FileNotFoundError:
        if os.path.isdir("/proc/self"):
            return None
    except (OSError, ValueError, IndexError):
        pass
    try:
        p = subprocess.run(["ps", "-o", "stat=,lstart=", "-p", str(pid)], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except OSError:
        return "-"
    out = p.stdout.decode("utf-8", "replace").strip()
    if p.returncode != 0 or not out:
        return None if p.returncode == 1 else "-"
    stat, _, lstart = out.partition(" ")
    if stat.startswith("Z"):
        return None
    return " ".join(lstart.split()) or "-"


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def read_pid_file(path):
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    pid, _, start = text.strip().partition(" ")
    return int(pid), start.strip() or "-"


# --- state -------------------------------------------------------------------------


def state(reports, name):
    log, done, pidf = run_paths(reports, name)
    if os.path.exists(done):
        return "done"
    if os.path.exists(refused_path(reports, name)):
        return "refused"
    if os.path.exists(pidf):
        try:
            pid, recorded = read_pid_file(pidf)
        except (OSError, ValueError):
            return "done" if os.path.exists(done) else "dead"
        alive = pid_alive(pid)
        if alive and recorded != "-":
            alive = process_start(pid) == recorded
        if alive:
            return "running"
        return "done" if os.path.exists(done) else "dead"
    try:
        reserved = os.stat(log).st_mtime
    except FileNotFoundError:
        if os.path.exists(pidf) or os.path.exists(done) or os.path.exists(refused_path(reports, name)):
            return state(reports, name)
        raise Problem("run", "%s was never prepared in %s; run `prepare` first" % (name, reports))
    if time.time() - reserved > STARTING_LIMIT_SECONDS:
        return "dead"
    return "starting"


def runs_of(reports, check_id):
    """Run numbers k for the id, from any of its files."""
    prefix = "check-%s-r" % check_id
    ks = set()
    try:
        names = os.listdir(reports)
    except FileNotFoundError:
        return ks
    for entry in names:
        stem, dot, ext = entry.rpartition(".")
        if not dot or ext not in ("log", "done", "pid", "refused"):
            continue
        if stem.startswith(prefix) and stem[len(prefix):].isdigit() and RUN_RE.match(stem):
            ks.add(int(stem[len(prefix):]))
    return ks


class Lock:
    def __init__(self, reports):
        self.path = os.path.join(reports, LOCK_NAME)
        self.fd = None

    def __enter__(self):
        import fcntl
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        import fcntl
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)


def write_atomic(path, text):
    tmp = "%s.tmp-%d" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# --- records -----------------------------------------------------------------------


def read_done(path):
    """A dict of the .done keys, or None when the file is missing or malformed."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().split("\n")
        mtime = os.stat(path).st_mtime_ns
    except (OSError, UnicodeDecodeError):
        return None
    rec = {}
    for line in lines:
        if not line:
            continue
        key, _, value = line.partition(" ")
        if key in DONE_KEYS and key not in rec:
            rec[key] = value
    if any(k not in rec for k in DONE_KEYS):
        return None
    try:
        rec["exit"] = int(rec["exit"])
        rec["started"] = int(rec["started"])
        rec["seconds"] = int(rec["seconds"])
    except ValueError:
        return None
    rec["mtime"] = mtime
    return rec


def all_records(reports):
    out = []
    try:
        names = sorted(os.listdir(reports))
    except FileNotFoundError:
        return out
    for entry in names:
        if not entry.endswith(".done"):
            continue
        name = entry[:-len(".done")]
        m = RUN_RE.match(name)
        if not m:
            continue
        rec = read_done(os.path.join(reports, entry))
        if rec is None:
            continue
        rec["name"] = name
        rec["id"] = m.group(1)
        out.append(rec)
    return out


def newest(records):
    return max(records, key=lambda r: (r["started"], r["mtime"])) if records else None


# --- subcommands -------------------------------------------------------------------


def cmd_prepare(args):
    if len(args) != 2:
        raise Problem("usage", "prepare <workspace> <id>")
    workspace, check_id = args
    if not re.match("^" + ID_RE + "$", check_id) or re.search(r"-r[0-9]+$", check_id):
        raise Problem("usage", "%r is not a check id (letters, digits, '.', '_', '-')" % check_id)
    reports = reports_dir(workspace, create=True)
    with Lock(reports):
        ks = runs_of(reports, check_id)
        for k in sorted(ks):
            name = "check-%s-r%d" % (check_id, k)
            s = state(reports, name)
            if s in ("starting", "running"):
                raise Problem("busy", "%s is %s; wait for it before preparing another %s run"
                              % (name, s, check_id))
        k = max(ks) + 1 if ks else 1
        name = "check-%s-r%d" % (check_id, k)
        log, _, _ = run_paths(reports, name)
        try:
            os.close(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644))
        except OSError as e:
            raise Problem("workspace", "cannot reserve %s: %s" % (log, e))
    print(name)
    return 0


def claim_problem(reports, name):
    """Under the lock: (problem, recordable). problem is None when `run` may
    claim the run: it is starting, or it went dead unclaimed (no .pid, .done
    or .refused) and is still the newest run of its id. recordable says the
    run was claimable, so a refusal is written to it."""
    s = state(reports, name)
    if s == "starting":
        return None, True
    _, done, pidf = run_paths(reports, name)
    if s == "dead" and not os.path.exists(done) and not os.path.exists(pidf):
        m = RUN_RE.match(name)
        newest_k = max(runs_of(reports, m.group(1)))
        if newest_k == int(m.group(2)):
            return None, True
        return Problem("superseded", "%s was not started within %d seconds of its prepare, and check-%s-r%d "
                       "has been prepared since; nothing ran" % (name, STARTING_LIMIT_SECONDS, m.group(1),
                                                                newest_k)), True
    return Problem("state", "%s is %s; prepare a new run" % (name, s)), False


def record_refusal(reports, name, problem):
    line = "suite-check: %s: %s\n" % (problem.kind, problem.message)
    log, _, _ = run_paths(reports, name)
    with open(log, "a", encoding="utf-8") as f:
        f.write(line)
    write_atomic(refused_path(reports, name), line)


def cmd_run(args):
    if len(args) < 2:
        raise Problem("usage", "run <workspace> <run name> (-- '<command>' | --command-file <path>)")
    workspace, name = args[0], check_run_name(args[1])
    early = None
    try:
        command = parse_command(args[2:], required=True)
    except Problem as p:
        early = p
    try:
        reports = reports_dir(workspace, create=True)
    except Problem:
        if early is not None:
            raise early
        raise
    log, done, pidf = run_paths(reports, name)
    if early is None:
        try:
            tree = current_tree()
            clean_start = is_clean()
        except Problem as p:
            early = p
    with Lock(reports):
        try:
            problem, recordable = claim_problem(reports, name)
        except Problem:
            if early is not None:
                raise early
            raise
        if early is not None or problem is not None:
            if recordable:
                record_refusal(reports, name, early or problem)
            raise early or problem
        write_atomic(pidf, "%d %s\n" % (os.getpid(), process_start(os.getpid()) or "-"))
    started = int(time.time())
    t0 = time.monotonic()
    with open(log, "wb") as out:
        child = subprocess.Popen(["bash", "-c", command], stdout=out, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL)
        while True:
            try:
                status = child.wait()
                break
            except KeyboardInterrupt:
                continue
    seconds = int(time.monotonic() - t0)
    if status < 0:
        status = 128 - status
    try:
        clean_end = is_clean()
    except Problem:
        clean_end = False
    yn = {True: "yes", False: "no"}
    write_atomic(done, "exit %d\ntree %s\nstarted %d\nseconds %d\nclean-start %s\nclean-end %s\ncommand %s\n"
                 % (status, tree, started, seconds, yn[clean_start], yn[clean_end], command))
    return 0


def cmd_status(args):
    if len(args) != 2:
        raise Problem("usage", "status <workspace> <run name>")
    workspace, name = args[0], check_run_name(args[1])
    print(state(reports_dir(workspace, create=False), name))
    return 0


WAIT_EXITS = {"done": 0, "dead": 3, "refused": 4}


def cmd_wait(args):
    if len(args) != 4 or args[2] != "--timeout":
        raise Problem("usage", "wait <workspace> <run name> --timeout <seconds>")
    workspace, name = args[0], check_run_name(args[1])
    try:
        timeout = float(args[3])
        if not timeout >= 0 or timeout == float("inf"):
            raise ValueError
    except ValueError:
        raise Problem("usage", "--timeout takes a number of seconds, not %r" % args[3])
    reports = reports_dir(workspace, create=False)
    deadline = time.monotonic() + timeout
    while True:
        s = state(reports, name)
        if s in WAIT_EXITS:
            print(s)
            return WAIT_EXITS[s]
        left = deadline - time.monotonic()
        if left <= 0:
            print("timeout")
            return 124
        time.sleep(min(0.2, left))


def cmd_find(args):
    if len(args) < 1:
        raise Problem("usage", "find <workspace> [-- '<command>' | --command-file <path>]")
    workspace = args[0]
    command = parse_command(args[1:], required=False)
    reports = reports_dir(workspace, create=False)
    tree = current_tree()
    records = all_records(reports)
    if command is None:
        base = newest([r for r in records if r["id"] == "baseline"])
        if base is None:
            return miss()
        command = base["command"]
    if not is_clean():
        return miss()
    rec = newest([r for r in records if r["command"] == command and r["tree"] == tree])
    if rec is None or rec["exit"] != 0 or rec["clean-start"] != "yes" or rec["clean-end"] != "yes":
        return miss()
    log, done, _ = run_paths(reports, rec["name"])
    print("hit %s\nrun %s\nlog %s\ndone %s\ntree %s\nseconds %d"
          % (rec["name"], rec["name"], log, done, rec["tree"], rec["seconds"]))
    return 0


def miss():
    print("miss")
    return 1


def threshold():
    raw = os.environ.get(THRESHOLD_ENV)
    if raw is None:
        return THRESHOLD_SECONDS
    if not re.match(r"^[0-9]+$", raw) or int(raw) <= 0:
        raise Problem("threshold", "%s=%r is not a positive whole number of seconds" % (THRESHOLD_ENV, raw))
    return int(raw)


def cmd_mode(args):
    if len(args) != 2:
        raise Problem("usage", "mode <workspace> <run name>")
    workspace, name = args[0], check_run_name(args[1])
    limit = threshold()
    _, done, _ = run_paths(reports_dir(workspace, create=False), name)
    rec = read_done(done)
    if rec is None:
        raise Problem("record", "%s has no complete .done record" % name)
    if rec["exit"] != 0:
        raise Problem("record", "%s failed (exit %d); a failed run sets no mode" % (name, rec["exit"]))
    print("%s measured %ds, threshold %ds" % ("slow" if rec["seconds"] > limit else "fast", rec["seconds"], limit))
    return 0


def cmd_threshold(args):
    if args:
        raise Problem("usage", "threshold (takes no arguments)")
    print("threshold %ds" % threshold())
    return 0


COMMANDS = {
    "prepare": cmd_prepare,
    "run": cmd_run,
    "wait": cmd_wait,
    "status": cmd_status,
    "find": cmd_find,
    "mode": cmd_mode,
    "threshold": cmd_threshold,
}


def main(argv):
    try:
        if not argv or argv[0] not in COMMANDS:
            raise Problem("usage", "suite-check <%s> ..." % "|".join(COMMANDS))
        return COMMANDS[argv[0]](argv[1:])
    except Problem as p:
        sys.stdout.flush()
        print("suite-check: %s: %s" % (p.kind, p.message), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
