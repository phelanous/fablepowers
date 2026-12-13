"""Per-run measurement for the implementer A/B eval (tests/evals/fixtures/ab-*).

Stdlib only, Python 3.8+. A fixture's post step runs, after run-eval.sh has
saved a session's output,

    python3 -I tests/evals/lib/abmetrics.py score --repo <repo> --out <out> \\
        --fixture <fixture-dir> [--arm A --slot N --attempt N]

which writes <out>/metrics.json (one JSON object, replaced atomically) and
<out>/repo-path.txt, and exits 0. Labels come from the flags, else from
EVAL_ARM, EVAL_SLOT and EVAL_ATTEMPT; with no arm it writes nothing and says
so. Re-running it on a saved attempt rescores that attempt; claude_version
comes from EVAL_CLAUDE_VERSION, else from the attempt's earlier metrics.json.

Definitions. A test file is any path under tests/ or named test_*.py or
*_test.py; workspace files are those under .fablepowers/ and .worktrees/; a
source file is any other. The seed commit is the repository's root commit.
Every diff is taken with --no-renames.

Tests are only ever run in a throwaway `git worktree` of the task commit,
never in the live tree, as `python3 -B -m unittest <module> ...` from that
worktree's root (no -I: the tests import the repository's own package), with
PYTHONDONTWRITEBYTECODE=1 and a timeout.
"""
import argparse
import ast
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import tokenize

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evalcheck as ec  # noqa: E402

MUTANT_TIMEOUT = 60   # seconds per test run while scoring mutants
HIDDEN_TIMEOUT = 120  # seconds for the hidden check
WORKSPACE_DIRS = (".fablepowers/", ".worktrees/")
IMPLEMENTER_TYPES = ("fablepowers:implementer", "implementer")
GATING = ("source_lines", "hidden_pass", "mutants_generated", "mutants_caught")

NEGATE = {
    ast.Lt: ">=", ast.GtE: "<", ast.Gt: "<=", ast.LtE: ">",
    ast.Eq: "!=", ast.NotEq: "==", ast.In: "not in", ast.NotIn: "in",
    ast.Is: "is not", ast.IsNot: "is",
}
OP_TEXT = {
    ast.Lt: "<", ast.GtE: ">=", ast.Gt: ">", ast.LtE: "<=", ast.Eq: "==", ast.NotEq: "!=",
    ast.In: "in", ast.NotIn: "not in", ast.Is: "is", ast.IsNot: "is not",
}


# --- git ----------------------------------------------------------------------


def git(repo, *args, check=True):
    """stdout of `git -C repo args` as bytes; raises RuntimeError on failure."""
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")
    r = subprocess.run(["git", "-C", repo, "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false"]
                       + list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, env=env)
    if check and r.returncode != 0:
        raise RuntimeError("git %s exited %d: %s" % (" ".join(args), r.returncode,
                                                     r.stderr.decode("utf-8", "replace").strip()))
    return r.stdout


def seed_commit(repo, sha="HEAD"):
    """The root commit (the oldest one, should there be several)."""
    roots = git(repo, "rev-list", "--max-parents=0", sha).decode().split()
    if not roots:
        raise RuntimeError("no root commit above %s" % sha)
    return roots[-1]


def resolve_commit(repo, sha):
    """The full SHA of commit `sha`, or None when the repository lacks it."""
    if not sha or not re.fullmatch(r"[0-9a-fA-F]{4,64}", sha):
        return None
    out = git(repo, "rev-parse", "--verify", "--quiet", sha + "^{commit}", check=False).decode().strip()
    return out or None


# --- classification -----------------------------------------------------------


def is_workspace(path):
    return path.startswith(WORKSPACE_DIRS)


def is_test(path):
    base = path.rsplit("/", 1)[-1]
    return path.startswith("tests/") or (base.endswith(".py") and (base.startswith("test_") or base.endswith("_test.py")))


def is_source(path):
    return not is_workspace(path) and not is_test(path)


def is_test_module(path):
    base = path.rsplit("/", 1)[-1]
    return base.endswith(".py") and (base.startswith("test_") or base.endswith("_test.py"))


# --- line count ---------------------------------------------------------------


def source_lines(repo, base, sha):
    """Lines added in source files between base and sha (git diff --numstat);
    binary files count 0."""
    out = git(repo, "diff", "--numstat", "--no-renames", "-z", base, sha)
    total = 0
    for rec in out.split(b"\0"):
        if not rec:
            continue
        added, _deleted, path = rec.decode("utf-8", "surrogateescape").split("\t", 2)
        if added != "-" and is_source(path):
            total += int(added)
    return total


def changed_files(repo, base, sha, diff_filter="AM"):
    out = git(repo, "diff", "--name-only", "--no-renames", "-z", "--diff-filter=" + diff_filter, base, sha)
    return sorted(p for p in out.decode("utf-8", "surrogateescape").split("\0") if p)


def session_test_files(repo, base, sha):
    """Test modules (test_*.py, *_test.py) the task added or modified."""
    return [p for p in changed_files(repo, base, sha) if is_test_module(p) and not is_workspace(p)]


def added_lines(repo, base, sha, path):
    """Line numbers (in the sha version of path) that the diff adds."""
    out = git(repo, "diff", "-U0", "--no-renames", "--no-color", base, sha, "--", path)
    lines = set()
    for m in re.finditer(rb"^@@ -[0-9,]+ \+([0-9]+)(?:,([0-9]+))? @@", out, re.M):
        start, count = int(m.group(1)), int(m.group(2) or b"1")
        lines.update(range(start, start + count))
    return lines


# --- mutator ------------------------------------------------------------------


class _Source:
    """A file's bytes with (line, UTF-8 byte column) -> offset conversion."""

    def __init__(self, data):
        self.data = data
        self.starts = [0]
        for i, b in enumerate(data):
            if b == 0x0A:
                self.starts.append(i + 1)

    def offset(self, line, col):
        return self.starts[line - 1] + col

    def span(self, node):
        return self.offset(node.lineno, node.col_offset), self.offset(node.end_lineno, node.end_col_offset)


def _tokens(text):
    """(type, string, (line, byte col start), (line, byte col end)) for each token."""
    out = []
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.start[0] != tok.end[0]:
            continue  # a multi-line token is never an operator
        line = tok.line
        b0 = len(line[:tok.start[1]].encode("utf-8"))
        b1 = len(line[:tok.end[1]].encode("utf-8"))
        out.append((tok.type, tok.string, (tok.start[0], b0), (tok.end[0], b1)))
    return out


def _walk(tree):
    """Every node, leaving the insides of f-strings alone (their positions are
    unreliable before Python 3.12)."""
    stack = [tree]
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, ast.JoinedStr):
            continue
        stack.extend(ast.iter_child_nodes(node))


def _file_mutants(path, data, lines):
    """Mutants of one file's bytes, restricted to the given line numbers."""
    try:
        text = data.decode("utf-8")
        tree = ast.parse(data)
        toks = _tokens(text)
    except (SyntaxError, ValueError, UnicodeDecodeError, tokenize.TokenError):
        return []
    src = _Source(data)
    edits = []  # (line, col, operator, start offset, end offset, replacement bytes)

    def add(line, col, operator, start, end, repl):
        if line in lines:
            edits.append((line, col, operator, start, end, repl.encode("utf-8")))

    for node in _walk(tree):
        if isinstance(node, ast.Compare):
            prev = node.left
            for op, right in zip(node.ops, node.comparators):
                lo, hi = (prev.end_lineno, prev.end_col_offset), (right.lineno, right.col_offset)
                between = [t for t in toks if lo <= t[2] and t[3] <= hi and t[0] in (tokenize.OP, tokenize.NAME)
                           and t[1] in ("<", ">", "<=", ">=", "==", "!=", "in", "not", "is")]
                if between and " ".join(t[1] for t in between) == OP_TEXT[type(op)]:
                    first, last = between[0], between[-1]
                    add(first[2][0], first[2][1], "negate-comparison",
                        src.offset(*first[2]), src.offset(*last[3]), NEGATE[type(op)])
                prev = right
        elif isinstance(node, (ast.If, ast.While, ast.IfExp)):
            test = node.test
            if isinstance(test, ast.Constant) and isinstance(test.value, bool):
                continue
            s, e = src.span(test)
            add(test.lineno, test.col_offset, "negate-condition", s, e,
                "not (" + data[s:e].decode("utf-8") + ")")
        elif isinstance(node, ast.Constant) and type(node.value) is int:
            s, e = src.span(node)
            try:
                if ast.literal_eval(data[s:e].decode("utf-8")) != node.value:
                    continue
            except (ValueError, SyntaxError, UnicodeDecodeError):
                continue
            add(node.lineno, node.col_offset, "int-plus-one", s, e, str(node.value + 1))
        elif isinstance(node, ast.Return) and node.value is not None:
            v = node.value
            if isinstance(v, ast.Constant) and v.value is None:
                continue
            s, e = src.span(v)
            add(v.lineno, v.col_offset, "return-none", s, e, "None")

    out = []
    for line, col, operator, s, e, repl in sorted(edits, key=lambda x: (x[0], x[1], x[2], x[3], x[4])):
        mutated = data[:s] + repl + data[e:]
        try:
            ast.parse(mutated)
        except (SyntaxError, ValueError):
            continue
        out.append({"file": path, "line": line, "column": col, "operator": operator,
                    "text": mutated.decode("utf-8")})
    return out


def mutants(repo, base, sha):
    """Mutants of the .py source files the task added or changed, on the lines
    it added, in (file, line, column, operator) order. Each is a dict with
    file, line, column (UTF-8 byte offset), operator and the mutated text."""
    out = []
    for path in changed_files(repo, base, sha):
        if not path.endswith(".py") or not is_source(path):
            continue
        lines = added_lines(repo, base, sha, path)
        if lines:
            out.extend(_file_mutants(path, git(repo, "show", "%s:%s" % (sha, path)), lines))
    return out


# --- running tests ------------------------------------------------------------


class Worktree:
    """A throwaway detached worktree of `sha`; removed and pruned on exit."""

    def __init__(self, repo, sha):
        self.repo, self.sha = repo, sha
        self.tmp = self.path = None

    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="abmetrics-")
        self.path = os.path.join(self.tmp, "wt")
        try:
            git(self.repo, "worktree", "add", "--detach", "--quiet", self.path, self.sha)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self.path

    def __exit__(self, *exc):
        git(self.repo, "worktree", "remove", "--force", self.path, check=False)
        shutil.rmtree(self.tmp, ignore_errors=True)
        git(self.repo, "worktree", "prune", check=False)
        return False


def test_env():
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSAFEPATH", "PYTHONSTARTUP")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def module_name(path):
    return path[:-len(".py")].replace("/", ".")


def run_tests(tree, modules, timeout):
    """True when `python3 -B -m unittest modules` exits 0 within timeout."""
    proc = subprocess.Popen([sys.executable, "-B", "-m", "unittest"] + list(modules), cwd=tree, env=test_env(),
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    try:
        return proc.wait(timeout=timeout) == 0
    except subprocess.TimeoutExpired:
        return False
    finally:
        try:  # the whole group, so a test's own children do not outlive it
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait()


def score_mutants(repo, base, sha, timeout=MUTANT_TIMEOUT):
    """(generated, caught, flag). flag is None, "no-tests" or "red-unmutated";
    with a flag every mutant counts as survived."""
    muts = mutants(repo, base, sha)
    tests = session_test_files(repo, base, sha)
    if not tests:
        return len(muts), 0, "no-tests"
    modules = [module_name(p) for p in tests]
    with Worktree(repo, sha) as tree:
        if not run_tests(tree, modules, timeout):
            return len(muts), 0, "red-unmutated"
        caught = 0
        for m in muts:
            target = os.path.join(tree, m["file"])
            with open(target, "rb") as fh:
                original = fh.read()
            try:
                with open(target, "wb") as fh:
                    fh.write(m["text"].encode("utf-8"))
                if not run_tests(tree, modules, timeout):
                    caught += 1
            finally:
                with open(target, "wb") as fh:
                    fh.write(original)
    return len(muts), caught, None


def hidden_check(repo, sha, fixture_dir, timeout=HIDDEN_TIMEOUT):
    """True when the fixture's hidden/test_hidden.py passes against sha."""
    with Worktree(repo, sha) as tree:
        shutil.copyfile(os.path.join(fixture_dir, "hidden", "test_hidden.py"), os.path.join(tree, "test_hidden.py"))
        return run_tests(tree, ["test_hidden"], timeout)


# --- the saved run ------------------------------------------------------------


def task_line_sha(progress):
    """(sha or None, reason or None) from the ledger's last `task 1 |` line."""
    rx = ec.ledger_re("task", "1")
    lines = [l for l in progress.splitlines() if rx.match(l.strip())]
    if not lines:
        return None, "the ledger has no task line for T1"
    m = ec.ENTRY.match(lines[-1])
    sha = m.group(3).strip() if m else ""
    if not sha:
        return None, "the task line for T1 names no SHA: %r" % lines[-1].strip()
    return sha, None


def validity(repo, out):
    """(valid, reason, task_sha as written, full sha or None)."""
    progress = ec.read_text(os.path.join(out, "progress.md"))
    if not progress.strip():
        return False, "no ledger (progress.md missing or empty)", None, None
    sha, reason = task_line_sha(progress)
    if sha is None:
        return False, reason, None, None
    full = resolve_commit(repo, sha)
    if full is None:
        return False, "the task commit %s is not in the repository" % sha, sha, None
    return True, None, sha, full


def _is_implementer(call):
    return call.name in ("Agent", "Task") and call.subagent_type in IMPLEMENTER_TYPES


def _model(rec):
    """The model id of an assistant record, or None (missing, not a string, or "<synthetic>")."""
    msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
    model = msg.get("model")
    return model if isinstance(model, str) and model and model != "<synthetic>" else None


def transcript_measures(out, repo):
    """impl_dispatches, orchestrator_edited_source, impl_output_tokens, and the
    model ids that ran: impl_models (the implementer subagents' assistant
    records) and orchestrator_models (the main transcript's own, non-sidechain
    assistant records), each a sorted list of distinct ids. Model ids come
    from the transcripts only, never from a subagent's meta file."""
    main_path = os.path.join(out, "session.jsonl")
    calls = ec.parse_calls(main_path, main_only=True)
    orchestrator_models = {_model(r) for r in ec.load_jsonl(main_path)
                           if r.get("type") == "assistant" and not r.get("isSidechain")} - {None}
    impl = [c for c in calls if _is_implementer(c)]
    ids = {c.id for c in impl if c.id}
    root = os.path.realpath(repo)
    edited = False
    for c in calls:
        if c.name not in ("Edit", "Write") or not c.path:
            continue
        p = os.path.realpath(c.path)
        if not p.startswith(root + os.sep):
            continue
        rel = os.path.relpath(p, root).replace(os.sep, "/")
        m = re.match(r"\.worktrees/[^/]+/(.+)$", rel)  # a task worktree's own file
        if is_source(m.group(1) if m else rel):
            edited = True
    tokens = 0
    impl_models = set()
    sub = os.path.join(out, "session", "subagents")
    names = sorted(os.listdir(sub)) if os.path.isdir(sub) else []
    for name in names:
        if not (name.startswith("agent-") and name.endswith(".jsonl")):
            continue
        try:
            with open(os.path.join(sub, name[:-len(".jsonl")] + ".meta.json")) as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            meta = {}
        meta = meta if isinstance(meta, dict) else {}
        if meta.get("agentType") not in IMPLEMENTER_TYPES and meta.get("toolUseId") not in ids:
            continue
        seen = set()
        for rec in ec.load_jsonl(os.path.join(sub, name)):
            msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
            if rec.get("type") != "assistant":
                continue
            model = _model(rec)
            if model is not None:
                impl_models.add(model)
            key = msg.get("id")
            if key is not None:  # one assistant message, written as one record per content block
                if key in seen:
                    continue
                seen.add(key)
            usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
            n = usage.get("output_tokens")
            if isinstance(n, int) and not isinstance(n, bool):
                tokens += n
    return {"impl_dispatches": len(impl), "orchestrator_edited_source": edited, "impl_output_tokens": tokens,
            "impl_models": sorted(impl_models), "orchestrator_models": sorted(orchestrator_models)}


def result_measures(out):
    try:
        with open(os.path.join(out, "result.json")) as fh:
            r = json.load(fh)
    except (OSError, ValueError):
        r = {}
    r = r if isinstance(r, dict) else {}
    cost, turns = r.get("total_cost_usd"), r.get("num_turns")
    return {"cost_usd": cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None,
            "turns": turns if isinstance(turns, int) and not isinstance(turns, bool) else None}


def write_atomic(path, text):
    """Write text to path through a temp file in the same directory and
    os.replace, so a reader sees the old file or the new one, never a part."""
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def measure(repo, out, fixture_dir, labels):
    """The metrics object for one saved run."""
    m = dict(labels)
    m["errors"] = []
    valid, reason, task_sha, full = validity(repo, out)
    m.update(valid=valid, invalid_reason=reason, task_sha=task_sha)
    for k in GATING:
        m[k] = None
    m["mutants_flag"] = None

    def guarded(name, fn):
        try:
            return fn()
        except Exception as e:  # a measure that raises is recorded, never fatal
            m["errors"].append("%s: %s: %s" % (name, type(e).__name__, e))
            return None

    if valid:
        base = guarded("seed_commit", lambda: seed_commit(repo, full))
        if base is not None:
            m["source_lines"] = guarded("source_lines", lambda: source_lines(repo, base, full))
            m["hidden_pass"] = guarded("hidden_pass", lambda: hidden_check(repo, full, fixture_dir))
            scored = guarded("mutants", lambda: score_mutants(repo, base, full))
            if scored is not None:
                m["mutants_generated"], m["mutants_caught"], m["mutants_flag"] = scored
    for k in ("impl_output_tokens", "impl_dispatches", "orchestrator_edited_source", "impl_models",
              "orchestrator_models"):
        m[k] = None
    t = guarded("transcript", lambda: transcript_measures(out, repo))
    if t is not None:
        m.update(t)
    m.update(result_measures(out))
    return m


def recorded_version(out):
    """The claude_version of an earlier metrics.json in out (a rescore keeps it), or None."""
    try:
        with open(os.path.join(out, "metrics.json"), encoding="utf-8") as fh:
            m = json.load(fh)
    except (OSError, ValueError):
        return None
    v = m.get("claude_version") if isinstance(m, dict) else None
    return v if isinstance(v, str) and v else None


def cmd_score(argv):
    ap = argparse.ArgumentParser(prog="abmetrics.py score")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--fixture", required=True)
    ap.add_argument("--arm")
    ap.add_argument("--slot")
    ap.add_argument("--attempt")
    a = ap.parse_args(argv)
    arm = a.arm or os.environ.get("EVAL_ARM") or ""
    if not arm:
        print("abmetrics: no arm label (--arm or EVAL_ARM): no metrics written")
        return 0
    labels = {"fixture": os.path.basename(os.path.normpath(a.fixture)), "arm": arm}
    for key, flag, env in (("slot", a.slot, "EVAL_SLOT"), ("attempt", a.attempt, "EVAL_ATTEMPT")):
        raw = flag if flag is not None else os.environ.get(env, "")
        if not re.fullmatch(r"[0-9]+", raw or ""):
            print("abmetrics: %s must be a whole number (--%s or %s), got %r" % (key, key, env, raw), file=sys.stderr)
            return 2
        labels[key] = int(raw)
    repo, out = os.path.abspath(a.repo), os.path.abspath(a.out)
    labels["claude_version"] = os.environ.get("EVAL_CLAUDE_VERSION") or recorded_version(out) or "unknown"
    os.makedirs(out, exist_ok=True)
    metrics = measure(repo, out, os.path.abspath(a.fixture), labels)
    write_atomic(os.path.join(out, "repo-path.txt"), repo + "\n")
    write_atomic(os.path.join(out, "metrics.json"), json.dumps(metrics, indent=2, sort_keys=True) + "\n")
    print("abmetrics: %s %s s%d-a%d valid=%s errors=%d -> %s" % (
        labels["fixture"], arm, labels["slot"], labels["attempt"], metrics["valid"], len(metrics["errors"]),
        os.path.join(out, "metrics.json")))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] != "score":
        print("usage: abmetrics.py score --repo <repo> --out <out> --fixture <fixture-dir> "
              "[--arm A --slot N --attempt N]", file=sys.stderr)
        return 2
    return cmd_score(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
