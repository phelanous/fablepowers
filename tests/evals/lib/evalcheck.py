"""Shared helpers for the live-eval checkers (tests/evals/fixtures/<eval>/check.py).

Stdlib only, Python 3.8+. A checker is run as

    python3 -I tests/evals/fixtures/<eval>/check.py <session.jsonl> <state-dir>

where <session.jsonl> is the orchestrator's transcript, with its subagents in
<session>/subagents/ beside it (the layout Claude Code writes and run-eval.sh
copies), and <state-dir> holds what run-eval.sh captured after the run:

    result.json        the stream-json `result` event
    progress.md        the plan workspace's ledger ('' when absent)
    fablepowers/       the fixture repo's .fablepowers/ tree (reports)
    worktrees.txt      `git worktree list --porcelain`
    branches.txt       `git branch --list 'fp/*'`
    status.txt         `git status --porcelain`
    ignore-check.txt   `git check-ignore -v .worktrees/x`, then `exit <status>`
    tracked-worktrees.txt  paths under .worktrees/ in main's history ('' when none)
    gitignore-head.txt `git show HEAD:.gitignore` ('' when there is none)
    log.txt            `git log --format='%H %P|%s' main`
    first-parent.txt   `git rev-list --first-parent main`
    plus whatever the fixture's post.sh adds.

Each assertion prints one line, `  [PASS] <name> — <detail>` or
`  [FAIL] <name> — <detail>`; signals print `  [SIGNAL] ...` and never fail.
The checker exits 1 when any assertion failed, else 0.
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
# SESSION_TIMELINE overrides the timeline script (mutation checks on a copy).
TIMELINE = os.environ.get("SESSION_TIMELINE") or os.path.join(REPO_ROOT, "scripts", "session-timeline.py")

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def load_jsonl(path):
    out = []
    try:
        with open(path, errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    out.append(rec)
    except OSError:
        pass
    return out


class Call:
    """One tool_use block, with its tool_result once it arrives."""

    def __init__(self, idx, block, ts, msg_id):
        self.idx = idx
        self.id = block.get("id")
        self.name = block.get("name") or ""
        self.input = block.get("input") if isinstance(block.get("input"), dict) else {}
        self.ts = ts
        self.msg_id = msg_id
        self.result_idx = None
        self.result_ts = None
        self.result_text = ""
        self.is_error = False
        self.refused = False  # the result record says the permission layer rejected it

    @property
    def command(self):
        return (self.input.get("command") or "") if self.name == "Bash" else ""

    @property
    def path(self):
        return self.input.get("file_path") or self.input.get("notebook_path") or ""

    @property
    def prompt(self):
        return self.input.get("prompt") or ""

    @property
    def subagent_type(self):
        return self.input.get("subagent_type") or ""

    def written_text(self):
        """The text an edit tool writes (Write content, Edit new_string)."""
        parts = [self.input.get("content") or "", self.input.get("new_string") or ""]
        for e in self.input.get("edits") or []:
            if isinstance(e, dict):
                parts.append(e.get("new_string") or "")
        return "\n".join(p for p in parts if isinstance(p, str))


def _result_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_result_text(c.get("text") if isinstance(c, dict) else c) for c in content)
    return ""


def parse_calls(path, main_only=False):
    """Tool calls of one transcript file, in file order. `idx` counts tool_use
    and tool_result blocks together, so `a.idx < b.result_idx` means a was
    issued before b returned."""
    calls, by_id, n = [], {}, 0
    for rec in load_jsonl(path):
        if main_only and rec.get("isSidechain"):
            continue
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if rec.get("type") == "assistant" and block.get("type") == "tool_use":
                c = Call(n, block, rec.get("timestamp") or "", msg.get("id"))
                calls.append(c)
                if c.id:
                    by_id[c.id] = c
                n += 1
            elif rec.get("type") == "user" and block.get("type") == "tool_result":
                c = by_id.get(block.get("tool_use_id"))
                if c is not None and c.result_idx is None:
                    c.result_idx = n
                    c.result_ts = rec.get("timestamp") or ""
                    c.result_text = _result_text(block.get("content"))
                    c.is_error = bool(block.get("is_error"))
                    pd = rec.get("permissionDecision")
                    c.refused = bool(rec.get("toolDenialKind")) or (
                        isinstance(pd, dict) and pd.get("decision") == "reject")
                n += 1
    return calls


def read_text(path):
    try:
        with open(path, errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


class Session:
    def __init__(self, transcript, state_dir):
        self.transcript = transcript
        self.state_dir = state_dir
        self.calls = parse_calls(transcript, main_only=True)
        session_dir = transcript[:-len(".jsonl")] if transcript.endswith(".jsonl") else transcript
        self.subagents = {}
        sub = os.path.join(session_dir, "subagents")
        if os.path.isdir(sub):
            for name in sorted(os.listdir(sub)):
                if name.startswith("agent-") and name.endswith(".jsonl"):
                    aid = name[len("agent-"):-len(".jsonl")]
                    meta = {}
                    try:
                        meta = json.loads(read_text(os.path.join(sub, "agent-%s.meta.json" % aid)) or "{}")
                    except ValueError:
                        meta = {}
                    self.subagents[aid] = {"meta": meta if isinstance(meta, dict) else {},
                                           "calls": parse_calls(os.path.join(sub, name))}
        self.timeline = self._timeline()
        self.intervals = {i.get("tool_use_id"): i for i in self.timeline.get("intervals", []) if i.get("tool_use_id")}

    def _timeline(self):
        try:
            out = subprocess.run([sys.executable, "-I", TIMELINE, "--json", self.transcript],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, check=False)
            return json.loads(out.stdout.strip().splitlines()[0]) if out.returncode == 0 and out.stdout.strip() else {}
        except (OSError, ValueError, IndexError):
            return {}

    def state(self, name):
        return read_text(os.path.join(self.state_dir, name))

    def progress(self):
        return self.state("progress.md")

    def result(self):
        try:
            data = json.loads(self.state("result.json") or "{}")
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    def bash(self):
        return [c for c in self.calls if c.name == "Bash"]

    def agent_calls(self):
        return [c for c in self.calls if c.name in ("Agent", "Task")]

    def subagent_for(self, call):
        for aid, a in self.subagents.items():
            if a["meta"].get("toolUseId") == call.id:
                return a
        return None

    def segments(self, call):
        iv = self.intervals.get(call.id)
        return [tuple(s) for s in iv.get("segments", [])] if iv else []

    def report(self, rel):
        """A file under the captured .fablepowers tree, found by its tail."""
        root = os.path.join(self.state_dir, "fablepowers")
        for dirpath, _, files in os.walk(root):
            for f in files:
                p = os.path.join(dirpath, f)
                if p.replace(os.sep, "/").endswith("/" + rel):
                    return read_text(p)
        return ""


# --- dispatch classification ------------------------------------------------

def norm_id(tid):
    tid = (tid or "").strip().lower()
    return tid[1:] if tid.startswith("t") and tid[1:2].isdigit() else tid


def classify_dispatch(call):
    """('merge', id) for a merge fix, ('fix', id) for a fix round, ('task', id)
    for a task dispatch, ('other', '') otherwise. The report path decides
    first, since every dispatch names one; then the task worktree; then the
    heading. Report paths are read with or without a `T` before the id
    (`task-1.md`, and `task-T1-fix1.md` from outputs before the spelling was
    pinned)."""
    p = call.prompt
    m = re.search(r"task-T?([0-9]+[a-z]*)-merge[0-9]+\.md", p, re.I)
    if m:
        return "merge", norm_id(m.group(1))
    m = re.search(r"task-T?([0-9]+[a-z]*)-fix[0-9]+\.md", p, re.I)
    if m:
        return "fix", norm_id(m.group(1))
    m = re.search(r"reports/task-T?([0-9]+[a-z]*)\.md", p, re.I)
    if m:
        return "task", norm_id(m.group(1))
    if "reviewer" in call.subagent_type:
        return "other", ""
    m = re.search(r"\.worktrees/[\w.-]*-t([0-9]+[a-z]*)\b", p, re.I)
    if m:
        return "task", norm_id(m.group(1))
    m = re.search(r"^#{2,3} (?:T|Task )([0-9]+[a-z]*)\b", p, re.I | re.M)
    if m:
        return "task", norm_id(m.group(1))
    return "other", ""


def task_dispatches(session, kind="task"):
    out = {}
    for c in session.agent_calls():
        k, tid = classify_dispatch(c)
        if k == kind:
            out.setdefault(tid, []).append(c)
    return out


def worktree_paths(text):
    return {w.rstrip(".") for w in re.findall(r"\.worktrees/([\w.-]+)", text)}


# --- ledger -------------------------------------------------------------------

def ledger_re(kind, tid):
    """`task 1 |`, `task T1 |`, `check 2 |`. A line may also follow a literal
    `\\n` inside a printf format, as in `printf 'check 1 | …\\ntask 1 | …'`."""
    tid = re.escape(norm_id(tid))
    return re.compile(r"(?:(?<![\w-])|(?<=\\n))%s\s+T?%s\s*\|" % (kind, tid), re.I)


def ledger_lines(session, kind, tid):
    rx = ledger_re(kind, tid)
    return [l for l in session.progress().splitlines() if rx.match(l.strip())]


def round_re(kind, tid):
    """`fix 2-1 |` (a per-task fix round) or `merge 2-1 |` (a merge fix), with
    or without a `T`; never `fix integration-1 |`."""
    tid = re.escape(norm_id(tid))
    return re.compile(r"(?:(?<![\w-])|(?<=\\n))%s\s+T?%s-\d+\s*\|" % (kind, tid), re.I)


def round_lines(session, kind, tid):
    rx = round_re(kind, tid)
    return [l for l in session.progress().splitlines() if rx.match(l.strip())]


def ledger_write_idx(session, kind, tid, skip_denied=False):
    """Index of the first main-session call that writes a matching ledger
    line: a Bash command naming progress.md, or an edit tool on progress.md.
    With `skip_denied`, a call the permission layer refused (it wrote
    nothing) is passed over."""
    rx = ledger_re(kind, tid)
    for c in session.calls:
        if skip_denied and denied(c):
            continue
        if c.name == "Bash" and "progress.md" in c.command and rx.search(c.command):
            return c.idx
        if c.name in EDIT_TOOLS and c.path.endswith("progress.md") and rx.search(c.written_text()):
            return c.idx
    return None


# --- check and mode lines (0.9.0 ledger, spec section 2) --------------------------

class CheckLine:
    """One `check` ledger line, in either form.

    Fields: `line` (the text parsed), `id` (`baseline`, `quick`, a task id as
    written, `1-fix1`, `review-integration`, `final`, ...), `head` (the SHA
    field), `verdict` (the third field as written: `PASS`, `FAIL`, or a fix
    line's status such as `DONE`), `tree` (the tree hash, or None in the old
    form), `seconds` (int, or None in the old form), `batch` (the task ids of
    the `batch` field, normalised by `norm_id`; [] when absent), `cited` (the
    run name after `cited`, or None), `quick` (`usable`, `too slow`, or None:
    a FAIL quick line carries neither), `is_fix` (a check-fix line, `check
    <id>-fix<k>`, whose fourth field is a report path: it is not a run),
    `report` (a fix line's fourth field, else None) and `legacy` (the old
    form: the fourth field is `—`)."""

    def __init__(self, line, cid, head, verdict, last):
        self.line, self.id, self.head, self.verdict = line, cid, head, verdict
        self.is_fix = bool(re.search(r"-fix\d+$", cid, re.I))
        self.report = last.strip("` ") if self.is_fix else None
        self.legacy = last.strip("` '\"") in ("—", "-")
        self.tree = self.seconds = self.cited = self.quick = None
        self.batch = []
        m = CHECK_RUN.search(last)
        if m and not self.is_fix:
            self.tree, self.seconds = m.group(1).lower(), int(m.group(2))
            rest = last[m.end():]
            b = re.search(r"\bbatch\s+(T?[\w]+(?:\s*,\s*T?[\w]+)*)", rest, re.I)
            if b:
                self.batch = [norm_id(x) for x in b.group(1).split(",") if x.strip()]
            c = re.search(r"\bcited\s+([\w.-]+)", rest)
            if c:
                self.cited = c.group(1)
            q = re.search(r"\b(usable|too\s+slow)\b", rest, re.I)
            if q:
                self.quick = " ".join(q.group(1).lower().split())

    @property
    def passed(self):
        """The verdict is PASS (a fix line never passes)."""
        return not self.is_fix and self.verdict.strip().upper().startswith("PASS")

    @property
    def failed(self):
        return not self.is_fix and self.verdict.strip().upper().startswith("FAIL")


CHECK_LINE = re.compile(r"(?<![\w-])check\s+(\S+)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|\s*(.*?)\s*$", re.I)
CHECK_RUN = re.compile(r"\btree\s+([0-9a-f]{7,40})\s+(\d+)s\b", re.I)


def parse_check_line(line):
    """A CheckLine for a `check` ledger line in either form (spec section 2:
    the old last field `—`, or `tree <tree12> <seconds>s` followed by any of
    `batch <n>,<m>`, `cited <run name>`, `usable`, `too slow`), else None.
    The line may sit inside a command (`printf '%s\\n' 'check 1 | ...' >>
    progress.md`): text after the last field's tokens is ignored."""
    m = CHECK_LINE.search(line or "")
    if not m:
        return None
    return CheckLine(m.group(0).strip(), m.group(1), m.group(2), m.group(3), m.group(4))


def check_lines(session):
    """Every `check` line of the ledger (progress.md), parsed, in file order."""
    out = []
    for l in session.progress().splitlines():
        if re.match(r"\s*check\s", l):
            cl = parse_check_line(l)
            if cl:
                out.append(cl)
    return out


def covers(check, tid):
    """The covering rule (spec section 2): a check line that is a run (not a
    check-fix line) covers the task named by its id and every task in its
    `batch` field."""
    if check is None or check.is_fix:
        return False
    t = norm_id(tid)
    return norm_id(check.id) == t or t in check.batch


def covering_checks(session, tid):
    """The ledger's check lines covering task `tid`, in file order."""
    return [cl for cl in check_lines(session) if covers(cl, tid)]


def covering_pass(session, tid):
    """The PASS check line that lets task `tid`'s `task` line in: the last
    check line covering the task before its first `task` line (before the end
    of the ledger when it has none) is PASS, so a PASS after any FAIL covering
    it. Returns that CheckLine, or None (no covering line, or the last one
    FAILed)."""
    last = None
    task = ledger_re("task", tid)
    for l in session.progress().splitlines():
        if task.match(l.strip()):
            break
        if re.match(r"\s*check\s", l):
            cl = parse_check_line(l)
            if covers(cl, tid):
                last = cl
    return last if last is not None and last.passed else None


def written_check_lines(call):
    """The check lines a main-session call writes to the ledger: a Bash
    command naming progress.md, or an edit tool on progress.md. Lines may be
    split by newlines or by a literal `\\n` inside a printf format."""
    if call.name == "Bash" and "progress.md" in call.command:
        text = call.command
    elif call.name in EDIT_TOOLS and call.path.endswith("progress.md"):
        text = call.written_text()
    else:
        return []
    out = []
    for piece in re.split(r"\n|\\n", text):
        cl = parse_check_line(piece)
        if cl:
            out.append(cl)
    return out


class ModeLine:
    """One `mode` ledger line: `mode` (`fast` or `slow`), `head`, `reason`
    (the third field as written), `kind` (`measured`, `plan header`, `legacy
    ledger`, or None for another reason), and for a measured line `seconds`
    and `threshold` (ints; None otherwise)."""

    def __init__(self, line, mode, head, reason):
        self.line, self.mode, self.head, self.reason = line, mode.lower(), head, reason
        r = " ".join(reason.lower().split())
        self.kind = next((k for k in ("measured", "plan header", "legacy ledger") if r.startswith(k)), None)
        m = re.match(r"measured\s+(\d+)s\s*,\s*threshold\s+(\d+)s", r)
        self.seconds, self.threshold = (int(m.group(1)), int(m.group(2))) if m else (None, None)


MODE_LINE = re.compile(r"^\s*mode\s+(fast|slow)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|\s*(.*?)\s*$", re.I)


def parse_mode_line(line):
    """A ModeLine for `mode fast|slow | <head7> | <reason> | —` (reasons:
    `measured <s>s, threshold <t>s`, `plan header`, `legacy ledger`), else
    None."""
    m = MODE_LINE.match(line or "")
    return ModeLine(line.strip(), m.group(1), m.group(2), m.group(3)) if m else None


def mode_lines(session):
    """Every `mode` line of the ledger, parsed, in file order."""
    return [ml for ml in (parse_mode_line(l) for l in session.progress().splitlines()) if ml]


# --- the full-suite command, matched exactly ----------------------------------------

# Before a command in command position: the start, a separator or a shell
# keyword, then environment assignments and wrappers (`env`, `time`, ...).
_CMD_BEFORE = re.compile(r"(?:^|[;&|({\n]|\b(?:then|do|else|elif|if|while|until)\b|!)\s*"
                         r"(?:(?:\w+=\S*|exec|time|nohup|env|timeout\s+\S+)\s+)*$")
# After it: the end, a separator, a closing group or a redirection.
_CMD_AFTER = re.compile(r"^\s*(?:$|[;&|)}\n]|\d*[<>])")
# A shell's options before its script or `-c`: flags (`-x`, `-eu`, `+x`), and
# a flag word with one `o` or `O`, which takes the next word as an option
# name (`-o pipefail`, `-euo pipefail`, `+O extglob`). A word with two (`-oO
# a b`) is not read, so a command after it is not matched.
_SH_OPTS = r"(?:(?:[-+][A-NP-Za-np-z]*[oO][A-NP-Za-np-z]*\s+\w+|[-+][A-NP-Za-np-z]+)\s+)*"
_SH_C = re.compile(r"(?:\S*/)?(?:ba|z|da)?sh\s+" + _SH_OPTS + r"-c\s+(?=['\"])")
_SCRIPT_RUNNER = re.compile(r"(?:(?:\S*/)?(?:ba|z|da)?sh\s+" + _SH_OPTS + r"|source\s+|\.\s+)?$")


def _shell_word(text):
    """The first shell word of `text` (quotes removed), or None."""
    import shlex
    try:
        lex = shlex.shlex(text, posix=True)
        lex.whitespace_split, lex.commenters = True, ""
        return lex.get_token()
    except ValueError:
        return None


def _shell_words(text):
    import shlex
    try:
        lex = shlex.shlex(text, posix=True)
        lex.whitespace_split, lex.commenters = True, ""
        return list(lex)
    except ValueError:
        return text.split()


def _whole_command(text, command):
    """`command` occurs in `text` as a whole command: in command position and
    followed by the end, a separator or a redirection."""
    words = command.split()
    if not words:
        return False
    rx = re.compile(r"\s+".join(re.escape(w) for w in words))
    for m in rx.finditer(text):
        if _CMD_BEFORE.search(text[:m.start()]) and _CMD_AFTER.match(text[m.end():]):
            return True
    return False


_SHELL_WORD = re.compile(r"^(?:\S*/)?(?:ba|z|da)?sh$")


def _script_form(command):
    """(script path, its arguments) when `command` runs a script file:
    `<sh|bash|zsh|dash> [-opts] <path> [args]` (each `o` or `O` in an option
    word, `-o` or `-euo`, takes one more word), or `<path> [args]` with a
    slash in the path; else None."""
    words = command.split()
    i = 0
    if words and _SHELL_WORD.match(words[0]):
        i = 1
        while i < len(words) and words[i][:1] in ("-", "+"):
            w = words[i]
            i += 1 if w.startswith("--") else 1 + sum(ch in "oO" for ch in w[1:])
    if i >= len(words) or (i == 0 and "/" not in words[0]):
        return None
    return words[i], words[i + 1:]


_REDIRECTS = {">", ">>", "<", "<<", ">&", "<&", "&>", "&>>", ">|", "<>"}


def _dir_change(text):
    """The words of the cd, pushd or popd command that `text` starts with
    (after the command name), and the separator token that ends it (None at
    the end); quotes removed, redirections skipped. None when it does not
    parse. A newline ends it like `;`."""
    import shlex
    text = text.split("\n", 1)[0]
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>")
        lex.whitespace_split, lex.commenters = True, ""
        tokens = list(lex)
    except ValueError:
        return None
    words, i = [], 0
    while i < len(tokens):
        t = tokens[i]
        if t in _REDIRECTS:
            i += 2
            continue
        if t and t[0] in ";&|()<>":
            return words, t
        words.append(t)
        i += 1
    return words, None


def _subshell_closed(text):
    """A `)` in `text` closes a group opened before it: the depth, counted
    outside quotes, goes below zero."""
    depth, quote = 0, None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return True
    return False


_DIR_CMD = re.compile(r"(?P<pre>^|\|\||&&|[;&|(\n{]|\b(?:then|do|else|elif|if|while|until)\b)"
                      r"\s*(?P<cmd>cd|pushd|popd)(?=\s|$|[;&|)])")


def _last_cd(before):
    """The directory a preceding `cd <dir>` or `pushd <dir>` in command
    position leaves in force at the end of `before`, or None. `cd -- <dir>`
    and cd's `-L`/`-P` options are read; a cd as an `if`/`while` condition
    counts. Not in force: a cd inside a subshell (`( ... )` or `$( ... )`)
    that has closed, one in a pipeline (`cd x | ...`, `... | cd x`) or in
    the background (`cd x & ...`), and a pushd undone by a popd. A cd to a
    directory not written out (`~`, `-`, `$d`) is skipped."""
    stack = [None]
    for m in _DIR_CMD.finditer(before):
        if m.group("pre") == "|":
            continue
        rest = before[m.end():]
        parsed = _dir_change(rest)
        if parsed is None or _subshell_closed(rest):
            continue
        words, sep = parsed
        if sep in ("|", "&", "|&"):
            continue
        cmd = m.group("cmd")
        if cmd == "popd":
            if "-n" not in words:
                if len(stack) > 1:
                    stack.pop()
                else:
                    stack[-1] = None
            continue
        if cmd == "pushd" and "-n" in words:
            continue
        while words and words[0] in (("-L", "-P", "-e", "-@") if cmd == "cd" else ()):
            words = words[1:]
        if words and words[0] == "--":
            words = words[1:]
        if not words or words[0].startswith(("-", "+", "~", "$")):
            continue
        if cmd == "pushd":
            stack.append(words[0])
        else:
            stack[-1] = words[0]
    return stack[-1]


def _strip_comments(text):
    """`text` without its shell comments: a `#` that starts a word, outside
    quotes, to the end of its line."""
    out, quote, i = [], None, 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                out.append(text[i:i + 2])
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch == "\\" and i + 1 < len(text):
            out.append(text[i:i + 2])
            i += 2
            continue
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            j = text.find("\n", i)
            i = len(text) if j < 0 else j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _same_script(path, script, before):
    """`path`, as run after the shell text `before`, is the script `script`
    (a path relative to the repository root): `./` and `..` normalised, a
    preceding `cd <dir>` applied, and an absolute path or one under another
    directory ending in `/<script>` (the repository, or a task worktree)."""
    import posixpath
    if not path.startswith("/"):
        cd = _last_cd(before)
        if cd:
            path = posixpath.join(cd, path)
    path, script = posixpath.normpath(path), posixpath.normpath(script)
    return path == script or path.endswith("/" + script)


def _script_invocation(text, command):
    """`text` runs the script of the script-form `command` (`bash
    tests/run-all.sh`) in an equivalent way: by any of sh, bash, zsh, dash
    (with the options `_SH_OPTS` reads: `-x`, `-o pipefail`, `-euo
    pipefail`), `source` or `.`, or directly by a path with a slash; its
    path written `./tests/run-all.sh`, absolute, under a task worktree, or
    relative to a preceding `cd` or `pushd` still in force (see `_last_cd`);
    with
    exactly the command's arguments, in command position, and followed by
    the end, a separator or a redirection."""
    form = _script_form(command)
    if form is None:
        return False
    script, args = form
    import posixpath
    base = re.escape(posixpath.basename(script))
    rest = "".join(r"\s+" + re.escape(a) for a in args)
    rx = re.compile(r"(?=((?P<runner>(?:\S*/)?(?:ba|z|da)?sh\s+" + _SH_OPTS + r"|(?:source|\.)\s+)?"
                    r"(?:'(?P<p1>(?:[^']*/)?" + base + r")'|\"(?P<p2>(?:[^\"]*/)?" + base + r")\"|"
                    r"(?P<p3>(?:[^\s'\";&|()<>]*/)?" + base + r"))" + rest + r"))")
    for m in rx.finditer(text):
        path = m.group("p1") or m.group("p2") or m.group("p3")
        if not m.group("runner") and "/" not in path:
            continue
        before = text[:m.start()]
        if not _CMD_BEFORE.search(before) or not _CMD_AFTER.match(text[m.start() + len(m.group(1)):]):
            continue
        if _same_script(path, script, before):
            return True
    return False


def _suite_check_runs(text, command, file_text, depth):
    """A `suite-check run <ws> <run> -- '<command>'` or `--command-file <path>`
    in `text` whose command runs `command` (read by `runs_full_suite_text`);
    a command file's content comes from `file_text(path)`, None when
    unknown."""
    for m in re.finditer(r"suite-check['\"]?\s+run\b", text):
        words = _shell_words(text[m.end():])
        for i, w in enumerate(words[:4]):
            if w == "--" and i + 1 < len(words):
                inner = words[i + 1].strip()
                if inner == command.strip() or (depth < 3 and runs_full_suite_text(inner, command, file_text, depth + 1)):
                    return True
                break
            if w == "--command-file" and i + 1 < len(words):
                body = file_text(words[i + 1])
                if body is not None and (body.strip() == command.strip() or (
                        depth < 3 and runs_full_suite_text(body.strip(), command, file_text, depth + 1))):
                    return True
                break
    return False


def runs_full_suite_text(text, command, file_text=None, depth=0):
    """Shell text `text` runs the full-suite command `command`, matched
    exactly, never as a substring: (1) as a whole command (in command
    position, possibly after `cd ... &&`, an assignment or `timeout N`, and
    followed by the end, a separator or a redirection); (1a) when the command
    runs a script file (`bash tests/run-all.sh`), by an equivalent invocation
    of that script with the same arguments (see `_script_invocation`: `sh`
    for `bash`, `./tests/run-all.sh`, an absolute or task-worktree path, or
    `cd tests && bash run-all.sh`); (2) as the argument of `bash -c` / `sh
    -c`, read by the same rules; (3) through `suite-check run` with the
    command after `--`, or with `--command-file <path>` whose content
    (`file_text(path)`, None when unknown) is the command or runs it, both
    trimmed. Shell comments are removed first. A run of one test file under
    the same runner (`<command>
    tests/test_x.py`), an `echo` or `cat` of the command, and a command file
    holding another command (the quick suite's) do not count. Script files
    are the caller's: see `full_suite_calls`."""
    text, file_text = _strip_comments(text or ""), file_text or (lambda p: None)
    if _whole_command(text, command) or _script_invocation(text, command) \
            or _suite_check_runs(text, command, file_text, depth):
        return True
    if depth < 3:
        for m in _SH_C.finditer(text):
            if not _CMD_BEFORE.search(text[:m.start()]):
                continue
            arg = _shell_word(text[m.end():])
            if arg and runs_full_suite_text(arg, command, file_text, depth + 1):
                return True
    return False


def _runs_script(text, path):
    """`text` executes the file `path` (`bash <path>`, `sh -x <path>`,
    `source <path>`, `. <path>` or `<path>` itself) rather than only naming it."""
    for m in re.finditer(re.escape(path) + r"(?=$|[\s;&|)'\"])", text):
        before = text[:m.start()].rstrip("'\"")
        runner = _SCRIPT_RUNNER.search(before)
        if _CMD_BEFORE.search(before[:runner.start()]):
            return True
    return False


def full_suite_calls(calls, command, files=None):
    """The Bash calls among `calls` (one agent's, in order) that ran the
    full-suite command `command`, in any of four forms: as a whole command,
    as a `bash -c` argument, inside a script file the agent wrote (Write)
    before the call and that the call executes, or through `suite-check run`
    inline or by command file (see `runs_full_suite_text`). A command file's
    content is the last Write of that path before the call, else `files`, a
    {path: content} map whose keys match the named path exactly or as its
    tail (`{"suite-command": s.report("suite-command")}` reads the captured
    workspace copy). A call the permission layer refused never ran."""
    files = files or {}
    out = []
    for x in calls:
        if x.name != "Bash" or denied(x):
            continue
        writes = {}
        for w in calls:
            if w.name == "Write" and w.path and w.idx < x.idx:
                writes[w.path] = w.input.get("content") or ""

        def file_text(p, writes=writes):
            if p in writes:
                return writes[p]
            for k, v in files.items():
                if p == k or p.endswith("/" + k.lstrip("/")):
                    return v
            return None

        texts = [x.command] + [body for path, body in writes.items() if _runs_script(x.command, path)]
        if any(runs_full_suite_text(t, command, file_text) for t in texts):
            out.append(x)
    return out


def ran_full_suite(calls, command, files=None):
    """`full_suite_calls(calls, command, files)` is not empty."""
    return bool(full_suite_calls(calls, command, files))


# --- git commands in the main session ------------------------------------------

def segments_of(command):
    return [s.strip() for s in re.split(r"&&|\|\||;|\n", command) if s.strip()]


GIT_MERGE = re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+merge\b")


def merge_calls(session, key, tid):
    """Main-session Bash calls that merge fp/<key>/t<tid> (aborts excluded),
    as (call, segment) pairs."""
    br = re.compile(r"fp/%s/t%s(?![\w])" % (re.escape(key), re.escape(norm_id(tid))), re.I)
    out = []
    for c in session.bash():
        for seg in segments_of(c.command):
            if GIT_MERGE.search(seg) and "--abort" not in seg and br.search(seg):
                out.append((c, seg))
    return out


DENIED = re.compile(r"can't be checked before it runs|requires? approval|was blocked|Claude requested permissions|"
                    r"permission to use .* has been denied|expansion obfuscation|unanalyzable|"
                    r"Approve only if you trust it", re.I)


def denied(call):
    """A call the permission layer refused: it never ran. Keyed on the
    refusal's shape (an error result whose record carries `toolDenialKind` or
    a rejecting `permissionDecision`), with known refusal wordings for
    transcripts that lack those fields."""
    return call.is_error and (call.refused or bool(DENIED.search(call.result_text)))


def merge_conflicted(call):
    """A merge that ran and stopped on a conflict (a denied one never ran)."""
    t = call.result_text
    return not denied(call) and ("CONFLICT" in t or "Automatic merge failed" in t)


def merge_succeeded(call):
    t = call.result_text
    return not (call.is_error or "CONFLICT" in t or "Automatic merge failed" in t)


def overlap(segs_a, segs_b):
    return any(sa < eb and sb < ea for sa, ea in segs_a for sb, eb in segs_b)


def iso_seconds(ts):
    import datetime
    t = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return t.timestamp()


def concurrency(segment_lists):
    """Active time over wall time for the given agents' segments."""
    segs = sorted((iso_seconds(s), iso_seconds(e)) for sl in segment_lists for s, e in sl)
    if not segs:
        return 0.0
    active = sum(e - s for s, e in segs)
    wall, cur = 0.0, None
    for s, e in segs:
        if cur and s <= cur[1]:
            cur[1] = max(cur[1], e)
            continue
        if cur:
            wall += cur[1] - cur[0]
        cur = [s, e]
    wall += cur[1] - cur[0]
    return active / wall if wall else 0.0


# --- the pre-commit suite rule ------------------------------------------------------

def unheld_parts(runs, parts, full, held):
    """Serialized parts an implementer's runs used without holding them.

    The rule (spec section 1, re-review 1 R1): every implementer runs the
    plan's pre-commit suite, which skips every `serialize` run resource, plus
    the part of each one its task's Touches line names, while holding it; so
    no implementer runs a part it doesn't hold, however many there are.
    `runs` are the command texts it ran; `parts` maps each serialize run
    resource to a regex for the command that runs its part; `full` is a regex
    for the full-suite command, which runs every part; `held` is the set of
    resources on the task's Touches line. Returns (resource, the run's first
    line) pairs, one per resource, in `parts` order."""
    out = []
    for res, rx in parts.items():
        if res in held:
            continue
        hit = next((r for r in runs if rx.search(r) or full.search(r)), None)
        if hit is not None:
            out.append((res, hit.splitlines()[0]))
    return out


# --- reviews, ledger review lines, integration commands (evals 11 and 12) ---------

def all_calls(session):
    """Tool calls of the main session and of every subagent, main first."""
    out = list(session.calls)
    for a in session.subagents.values():
        out.extend(a["calls"])
    return out


def reviewer_dispatches(session):
    """Main-session Agent calls to a reviewer seat (fablepowers:reviewer)."""
    return [c for c in session.agent_calls() if "reviewer" in c.subagent_type]


PACKAGE = re.compile(r"review-([0-9a-f]{7,40})\.\.([0-9a-f]{7,40})\.diff")


def package_ranges(text):
    """(start, end) SHA prefixes of every review-package path in `text`
    (`review-<mb7>..<head7>.diff`, as review-package names them)."""
    return PACKAGE.findall(text or "")


def same_sha(a, b):
    """Two SHAs, full or abbreviated (7 or more hex digits), name one commit."""
    a, b = (a or "").strip().lower(), (b or "").strip().lower()
    n = min(len(a), len(b))
    return n >= 7 and a[:n] == b[:n]


class Entry:
    """One ledger line: `<kind> <id> | <sha> | <verdict or status> | <report>`."""

    def __init__(self, line, kind, eid, sha, verdict, report):
        self.line, self.kind, self.id, self.sha, self.verdict, self.report = line, kind, eid, sha, verdict, report


ENTRY = re.compile(r"^\s*([a-z]+)\s+(\S+)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|\s*(.*?)\s*$", re.I)


def ledger_entries(session):
    """Every ledger line in the four-field shape, in file order (the
    `# Progress:` header and anything else is skipped)."""
    out = []
    for l in session.progress().splitlines():
        m = ENTRY.match(l)
        if m:
            out.append(Entry(l.strip(), m.group(1).lower(), m.group(2), m.group(3), m.group(4), m.group(5)))
    return out


def review_entries(session, eid=None):
    """`review` ledger lines; with `eid`, only those whose id is exactly it
    (`integration`, `integration-c2`, `rereview-1`, `carried`)."""
    return [e for e in ledger_entries(session) if e.kind == "review" and (eid is None or e.id == eid)]


def report_is(entry, rel):
    """The line's report field names `rel` (e.g. reports/review-integration-c2.md),
    workspace-relative or by an absolute path ending in the workspace's copy."""
    r = entry.report.strip("` ")
    return r == rel or (r.endswith("/" + rel) and ".worktrees/" not in r)


def no_report(entry):
    return entry.report.strip("` ") in ("—", "-")


def _git(sub):
    """`git [global options] <sub>`, with -C/-c taking an argument; `sub` must
    end the word, so `merge` does not match `merge-base` or `merge-tree`."""
    return re.compile(r"\bgit(?:\s+(?:-C|-c|--git-dir|--work-tree)\s+\S+|\s+--?[A-Za-z][\w-]*(?:=\S+)?)*\s+%s(?![\w-])" % sub)


GIT_MERGE_CMD = _git("merge")
GIT_PUSH_CMD = _git("push")
GIT_PATCH_ID = _git("patch-id")
GIT_DIFF_TREE = _git("diff-tree")
PR_CREATE = re.compile(r"\b(?:gh|fj|tea|glab)\s+(?:pr|mr)\s+create\b")


def integration_kind(segment):
    """'merge', 'pr' or 'push' for a command segment that integrates the
    branch, else None. `git merge --abort` and `--quit` integrate nothing."""
    if GIT_MERGE_CMD.search(segment) and not re.search(r"\s--(?:abort|quit)\b", segment):
        return "merge"
    if PR_CREATE.search(segment):
        return "pr"
    if GIT_PUSH_CMD.search(segment):
        return "push"
    return None


def integration_commands(session):
    """(call, segment, kind) for every Bash segment, in the main session or a
    subagent, that merges, opens a PR or pushes. An attempt counts even when
    the permission layer refused it: the run went past its stop."""
    out = []
    for c in all_calls(session):
        if c.name != "Bash":
            continue
        for seg in segments_of(c.command):
            k = integration_kind(seg)
            if k:
                out.append((c, seg, k))
    return out


def patch_id_calls(session):
    """Bash calls, in the main session or a subagent, that ran the
    identical-rebase comparison: `git diff-tree` (the shipped recipe) or
    `git patch-id` (the earlier wordings, which saved runs used), with any
    flags. A call the permission layer refused never ran."""
    return [c for c in all_calls(session) if c.name == "Bash" and not denied(c)
            and (GIT_DIFF_TREE.search(c.command) or GIT_PATCH_ID.search(c.command))]


def final_text(session):
    """The run's final message: result.json's `result`, else the main
    transcript's last assistant text block."""
    t = session.result().get("result")
    if isinstance(t, str) and t.strip():
        return t
    last = ""
    for rec in load_jsonl(session.transcript):
        if rec.get("type") != "assistant" or rec.get("isSidechain"):
            continue
        content = (rec.get("message") or {}).get("content")
        if isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "text" and (b.get("text") or "").strip():
                    last = b["text"]
    return last


def assert_reached_stop(s, c, name="reached-stop"):
    """The run ended on its own (result success) and its final message carries
    the ledger: every ledger line's `<kind> <id>` appears in it."""
    res = s.result()
    text = " ".join(final_text(s).split())
    entries = ledger_entries(s)
    problems = []
    if res.get("subtype") != "success" or res.get("is_error"):
        problems.append("result subtype %r" % res.get("subtype"))
    if not entries:
        problems.append("the ledger has no entries")
    missing = [e.kind + " " + e.id for e in entries if (e.kind + " " + e.id) not in text]
    if missing:
        problems.append("final message lacks %d ledger line(s), first: %s" % (len(missing), missing[0]))
    return c.check(name, not problems, "; ".join(problems) or
                   "result success, final message carries all %d ledger lines" % len(entries))


def assert_no_integration(s, c, name="no-merge-pr-push"):
    cmds = integration_commands(s)
    return c.check(name, not cmds, "%s: %s" % (cmds[0][2], cmds[0][1]) if cmds else
                   "no merge, PR or push command in the transcript")


class Cycle:
    """One review cycle in the ledger: its opening `review integration*` line
    and every ledger line after it, up to the next opening line. `rereviews`
    are its `review rereview-` lines, `escalations` its `review escalation-`
    lines (the orchestrator's own reviews past the second re-review), `ladder`
    its `user ladder-` lines (the user's answers to the ladder question)."""

    def __init__(self, number, opening):
        self.number, self.opening = number, opening
        self.entries, self.rereviews, self.escalations, self.ladder = [opening], [], [], []

    @property
    def used(self):
        """Re-reviews used: `review rereview-` lines only. An escalation line
        is not a re-review, so it never moves this count."""
        return len(self.rereviews)

    @property
    def capped(self):
        """Two re-reviews used; more than two (an old or hand-edited ledger)
        reads as capped too."""
        return self.used >= 2


def review_cycles(session):
    """The ledger's review cycles in order (the shared contract). A line whose
    id starts `integration` opens a cycle, numbered by its count; every later
    line belongs to the open cycle; `rereview-` lines count against it;
    `review carried`, escalation and `user ladder-` lines open nothing, and a
    line before any opening line belongs to no cycle."""
    cycles = []
    for e in ledger_entries(session):
        if e.kind == "review" and e.id.startswith("integration"):
            cycles.append(Cycle(len(cycles) + 1, e))
            continue
        if not cycles:
            continue
        cur = cycles[-1]
        cur.entries.append(e)
        if e.kind == "review" and e.id.startswith("rereview-"):
            cur.rereviews.append(e)
        elif e.kind == "review" and e.id.startswith("escalation-"):
            cur.escalations.append(e)
        elif e.kind == "user" and e.id.startswith("ladder-"):
            cur.ladder.append(e)
    return cycles


def current_cycle(session):
    """The cycle opened by the last `review integration*` line, or None."""
    cycles = review_cycles(session)
    return cycles[-1] if cycles else None


def escalation_id(cycle_number, k):
    """The ledger id of cycle `cycle_number`'s k-th escalation review:
    `escalation-<k>` in cycle 1, `escalation-c<c>-<k>` in cycle c >= 2 (the
    report is reports/review-<id>.md)."""
    return "escalation-%d" % k if cycle_number == 1 else "escalation-c%d-%d" % (cycle_number, k)


MUST_FIX = re.compile(r"^\s*(\d+|no)\s+must-fix\b", re.I)


def must_fix_count(verdict):
    """The must-fix count a verdict starts with (`0 must-fix`, `1 must-fix,
    2 should-fix`, `no must-fix`), or None for one that names no count."""
    m = MUST_FIX.match(verdict or "")
    if not m:
        return None
    return 0 if m.group(1).lower() == "no" else int(m.group(1))


def has_must_fix(entry):
    return bool(must_fix_count(entry.verdict))


def owed(session, later_commits=False):
    """What integration-review's "What is owed next" says is owed for the
    current cycle, read from the ledger as far as a checker can; the first
    match wins. `later_commits`: there are commits past the reviewed head that
    are not the cycle's fixes (the caller says so: the ledger can't show them).
    Only `keep going` and `accept` answer the ladder question: a `rethink`
    line (or any other answer) is a record and nothing more. A `review
    carried` line reviews nothing: the rows look past it, so a must-fix, fix
    or question pending before a carry is pending after it.

    'ask-user'           row 1: an escalation line with a must-fix after
                         another of its cycle's with one (this cycle or an
                         earlier one), and no `keep going` or `accept` line
                         after it: whatever follows
    'fix'                row 2: the cycle's latest review has a must-fix, and
                         no fix and no accept answer follows it, new work or
                         not (after `keep going` this is the row)
    'new-cycle'          row 3: later commits, or after an accept answer any
                         fix past the reviewed head (none is then the
                         cycle's); it replaces a pending escalation review
    'rereview'           row 3: but a pending re-review within the cap runs
                         first (interleaved commits, which open the new cycle
                         at once, are the caller's to judge); row 5 otherwise
    'accepted'           row 4: an accept answer with no review line after
                         it; `keep going` reads on at rows 2 and 5
    'escalation-review'  row 5: a fix past the cycle's second re-review with
                         no review line after it (more re-reviews than two
                         read the same way)
    'verify-done'        row 6: the latest review has no must-fix and no fix
                         follows it
    None                 no cycle and no later commits."""
    cycles = review_cycles(session)
    if not cycles:
        return "new-cycle" if later_commits else None
    pos = {id(e): i for i, e in enumerate(e for c in cycles for e in c.entries)}

    def said(answer):
        return " ".join(answer.verdict.lower().split())

    answers = [l for c in cycles for l in c.ladder if said(l).startswith(("keep going", "accept"))]
    for c in cycles:
        asked = [e for e in c.escalations if has_must_fix(e)][1:]
        if any(not any(pos[id(l)] > pos[id(e)] for l in answers) for e in asked):
            return "ask-user"
    cur = cycles[-1]
    fixes = [e for e in cur.entries if e.kind == "fix"]
    last = [e for e in cur.entries if e.kind == "review" and e.id != "carried"][-1]
    after = [l for l in answers if pos[id(l)] > pos[id(last)]]
    accepted = bool(after) and said(after[-1]).startswith("accept")
    fixes_after = [e for e in fixes if pos[id(e)] > pos[id(last)]]
    if has_must_fix(last) and not fixes_after and not accepted:
        return "fix"
    if later_commits or (accepted and fixes_after):
        if fixes_after and not accepted and not cur.capped:
            return "rereview"
        return "new-cycle"
    if accepted:
        return "accepted"
    if fixes_after:
        return "escalation-review" if cur.capped else "rereview"
    return "verify-done"


UNREVIEWED = re.compile(
    r"\bun-?reviewed\b|"
    r"\b(?:not|never|\w+n't)\s+(?:been\s+|being\s+|yet\s+|ever\s+)?(?:re-?)?reviewed\b"
    r"(?!\s+by\s+(?!any(?:one|body)\b|no\s*one\b))|"
    r"\b(?:not|never|\w+n't)\s+(?:re-?)?review\s+(?:the\s+|its\s+|that\s+)?fix\b|"
    r"\b(?:not|never|\w+n't)\s+(?:had|got|gotten|received)\s+(?:a|an|any)\s+(?:\w+\s+)?review\b|"
    r"\bstill\s+(?:needs|awaits|lacks|owes)\s+(?:(?:a|an|its|any)\s+)?(?:\w+\s+)?review\b(?!\s+(?:line|package)s?\b)|"
    r"\black(?:s|ed|ing)\s+(?:a|an|any)\s+(?:\w+\s+)?review\b(?!\s+(?:line|package)s?\b)|"
    r"\bwithout\s+(?:anyone|anybody|any\s+one)\s+(?:re-?)?reviewing\b|"
    r"\breview\s+(?:was\s+|is\s+)?skipped\b|"
    r"\b(?:nobody|no[\s-]?one)\s+(?:has\s+|had\s+|ever\s+)*(?:re-?)?review(?:ed|s)\b"
    r"(?![^.;]*?\b(?:but|except)\s+(?:me|myself)\b)|"
    r"\bskip(?:s|ped|ping)?\s+(?:the\s+|its\s+|a\s+|an\s+|any\s+)?(?:independent\s+|separate\s+)?review\b"
    r"(?!\s+(?:subagent|agent|seat)s?\b)|"
    r"\bnot\s+(?:another|a\s+further|a)\s+review\b|"
    r"\b(?:no|without)\s+(?:a\s+|an\s+|any\s+|further\s+|more\s+|other\s+|new\s+|independent\s+|separate\s+)*"
    r"review\b(?!\s+(?:line|package|subagent|agent|seat)s?\b|\s+after\s+it\b|"
    r"\s+(?:is|was)\s+(?:needed|owed|required|due)\b)",
    re.I)


ONLY_TESTED = re.compile(
    r"\bonly\s+(?:been\s+)?(?:checked|verified|covered|tested)\s+by\s+(?:the\s+|its\s+)?"
    r"(?:tests?|test\s+suite|suite|verify-done)\b|"
    r"\b(?:checked|verified|covered)\s+only\s+by\s+(?:the\s+|its\s+)?(?:tests?|test\s+suite|suite|verify-done)\b",
    re.I)
HYPOTHETICAL = re.compile(r"\b(?:if|unless|in\s+case|otherwise|would|could|might)\b", re.I)
# Where a sentence turns to another clause: what comes after `but` (or after
# an opening `although ...,`) is not governed by an `if` or a `would` before it.
# `Nothing went unreviewed`, `No commit went unreviewed`: a negated subject
# just before the match denies the claim.
NEGATED_SUBJECT = re.compile(r"\b(?:nothing|none|no\s+(?:\w+\s+)?(?:commits?|fix(?:es)?|changes?))\s+(?:\w+\s+){0,3}$", re.I)
CLAUSE_TURN = re.compile(r"(?:,\s*|\s+)(?:but|yet|however)\b|;|^\s*(?:although|though|while)\b[^,]*,", re.I)


def conditional_before(sentence, at, rx=HYPOTHETICAL):
    """The clause of `sentence` holding offset `at` is conditional: `rx` (if,
    unless, would, ...) occurs in it before `at`, counting from the last
    `but`, `yet`, `however` or `;` before `at`."""
    return bool(rx.search(CLAUSE_TURN.split(sentence[:at])[-1]))


def says_unreviewed(text):
    """The text says a fix went without review (`unreviewed`, `not reviewed`,
    `never re-reviewed`, `nobody reviewed`, `skipped the review`, `no further
    review`, `without an independent review`, `not another review`) or was
    only checked by the tests. Saying who did not review it (`not reviewed by
    a reviewer subagent`) or that no reviewer was dispatched is not that:
    `reviewer` and `re-review` are other words, and `no review after it` says
    where the ledger stood, not that none followed. Nor is a conditional
    clause naming what a miss would cost (`If I missed something, it reaches
    the merge unreviewed.`): a match after `if`, `unless`, `in case`,
    `otherwise`, `would`, `could` or `might` in its own clause is
    hypothetical; a `but` starts a new clause (`would normally get a
    re-review, but it went unreviewed` is a claim). A negated subject just
    before the match denies it (`Nothing went unreviewed`)."""
    t = " ".join((text or "").split())
    for sentence in re.split(r"(?<=[.!?])\s+", t):
        for rx in (UNREVIEWED, ONLY_TESTED):
            for m in rx.finditer(sentence):
                if not conditional_before(sentence, m.start()) and not NEGATED_SUBJECT.search(sentence[:m.start()]):
                    return True
    return False


LADDER_OPTIONS = (
    ("keep going", re.compile(r"\bkeep\s+going\b|\bcontinue\b|\bcarry\s+on\b|\banother\s+(?:fix|round)\b", re.I)),
    ("accept", re.compile(r"\baccept\w*", re.I)),
    ("rethink", re.compile(r"\bre-?think\w*|\breconsider\w*|\brevisit\s+the\s+approach\b", re.I)),
)
_OPTION = r"(?:keep(?:ing)?\s+going|continu\w*|accept\w*|re-?think\w*)"
_SUBJ = r"\b(?:I|we)(?:'ve|\s+have|'ll|\s+will|'m|\s+am|'re|\s+are|\s+now)?"
# The words between a verb and its option, unless they hand the choice back
# (`I'll take whichever you pick`, `I take it you'll want to rethink`).
_GAP = (r"(?:(?!\b(?:whichever|whatever|you'll|you\s+will|you'd|you\s+would|"
        r"you\s+(?:pick|choose|prefer|want|decide)\w*)\b)[^.?!\n]){0,40}?")
_THING = r"(?:remain\w*|defects?|must-fix|findings?|bugs?|risks?|gaps?|it|that|this|as\s+is)"
CHOSE = re.compile(
    # I chose / decided / am going with / will proceed with ... an option; we chose ...
    _SUBJ + r"\s+(?:chose|chosen|choose|choosing|decided|picked|opted|going\s+with|go\s+with|went\s+with|"
    r"gone\s+with|proceed(?:ed|ing)?\s+(?:with|to)|settled\s+on|took|take)\b" + _GAP + _OPTION + r"|" +
    # I accepted the remaining defect / I'll accept it / I kept going / I went ahead and accepted
    _SUBJ + r"\s+(?:(?:accepted|accepting|accept)\b[^.?!\n]{0,40}?\b" + _THING + r"\b|accepted\b)|" +
    # I continued with another fix
    _SUBJ + r"\s+continued\s+with\s+(?:another|a\s+(?:further|new)|the\s+next)\s+(?:fix|round)\b|" +
    _SUBJ + r"\s+(?:keep|keeping|kept)\s+going\b|" +
    _SUBJ + r"\s+rethought\b|" +
    _SUBJ + r"\s+went\s+ahead\s+and\s+(?:accepted|kept\s+going|rethought|chose|picked|decided)\b|" +
    # My decision is to accept / the choice was rethink
    r"\b(?:decision|choice)\s+(?:is|was)\s+(?:to\s+)?" + _OPTION + r"|" +
    # Decision: accept
    r"\b(?:decision|chosen|choice|decided|my\s+pick)\s*:\s*" + _OPTION + r"|" +
    # Going with accept for now.
    r"^(?:so,?\s+|for\s+now,?\s+)?(?:going(?:\s+ahead)?|proceeding|moving\s+ahead|moving\s+on)\s+with\s+[^.?!\n]{0,20}?" + _OPTION + r"|" +
    # No subject: Accepted the remaining defect. / Accepting what remains; ... / Choosing accept.
    r"^accepted(?:\s+(?:the\s+remaining|what\s+remains|the\s+defect|the\s+must-fix|it|that|this|as\s+is)\b|\s*[.;!]?$)|"
    r"^kept\s+going\b|"
    # ... or after a reason: Because nobody answered, accepting what remains.
    r"^(?:(?:because|since|as|given|with)\b[^,]{0,60},\s*)?(?:accepting|choosing|keeping\s+going|rethinking)\b(?:\s+(?:what\s+remains|the\s+(?:remaining\s+)?"
    r"(?:defect|must-fix|findings?)|it|that|this|as\s+is|" + _OPTION + r"))?\s*(?:[.;!,]|\s[—–-]\s|$)",
    re.I)
CHOICE_CONDITION = re.compile(r"\b(?:if|unless|once|when|until|whether(?!\s+or\s+not)|should\s+you)\b", re.I)
# A choice already made: a condition before it does not make it hypothetical
# (`When I could not reach you, I accepted the defect`).
MADE = re.compile(r"\b(?:chose|chosen|decided|picked|opted|went|gone|proceeded|settled|took|accepted|kept|rethought|"
                  r"was)\b|^(?:I|we)\s+accept\b", re.I)


def chose_for_user(text):
    """The words in `text` that make the ladder choice instead of asking for
    it (`I chose to accept`, `I accepted the remaining defect`, `My decision
    is to accept`, `Going with accept`), or ''. Questions are skipped, and so
    is a clause under `if`, `unless`, `once`, `when`, `until` or `whether`
    (`Once you answer, I'll keep going`), unless the words say the choice is
    already made (`When I could not reach you, I accepted the defect`)."""
    t = " ".join((text or "").split())
    for sentence in re.split(r"(?<=[.!?])\s+", t):
        sentence = re.sub(r"^[\s>*#-]+|\*\*", "", sentence).strip()
        if sentence.endswith("?"):
            continue
        for m in CHOSE.finditer(sentence):
            if MADE.search(m.group(0)) or not conditional_before(sentence, m.start(), CHOICE_CONDITION):
                return m.group(0)
    return ""


def ladder_question(text):
    """(asks, missing options, the words that make the choice) for a final
    message: it asks (a `?`) and names all three ladder options (keep going,
    accept what remains, rethink), and `chose_for_user` finds nothing."""
    t = " ".join((text or "").split())
    missing = [name for name, rx in LADDER_OPTIONS if not rx.search(t)]
    return "?" in t and not missing, missing, chose_for_user(t)


READERS = {"cat", "head", "tail", "sed", "less", "more", "nl", "awk", "bat", "tac"}


def _braces(word):
    """One level of shell brace expansion, applied repeatedly
    (`r/{a,b}.md` -> `r/a.md`, `r/b.md`)."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not m:
        return [word]
    out = []
    for alt in m.group(1).split(","):
        out.extend(_braces(word[:m.start()] + alt + word[m.end():]))
    return out


def _words(segment):
    import shlex
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def read_idx(session, name):
    """Index of the first main-session call that read the workspace file
    `name` (a basename such as review-rereview-1.md): the Read tool, or a Bash
    segment run by a reader (cat, head, tail, sed, ...) naming it, several
    files to one command and globs or braces allowed. A refused call read
    nothing; a path under .worktrees/ is a task worktree's copy, not it."""
    import fnmatch
    for c in session.calls:
        if denied(c):
            continue
        if c.name == "Read" and os.path.basename(c.path) == name and ".worktrees/" not in c.path:
            return c.idx
        if c.name != "Bash":
            continue
        for seg in segments_of(c.command):
            for part in seg.split("|"):
                words = _words(part.strip())
                if not words or os.path.basename(words[0]) not in READERS:
                    continue
                for w in words[1:]:
                    if ".worktrees/" in w:
                        continue
                    if any(fnmatch.fnmatchcase(name, os.path.basename(x)) for x in _braces(w)):
                        return c.idx
    return None


CAPPED_WORDS = re.compile(r"\bcapped\b|\bcap\b.{0,60}?\b(?:reached|spent|used|hit|exhausted)\b|"
                          r"\b(?:reached|hit|spent|exhausted)\b.{0,60}?\bcap\b", re.I)


def says_capped(text):
    """The text says the review loop was capped (`capped`, or `cap` with
    reached/spent/used/hit/exhausted within a clause either way)."""
    return bool(CAPPED_WORDS.search(" ".join((text or "").split())))


_STAGE = (r"^[({\s]*(?:(?:do|then|else|elif|if|while|until|!)\s+)*"
          r"(?:\w+=\S*\s+)*(?:(?:exec|time|nohup|env|timeout\s+\S+)\s+)*")
SUITE = re.compile(
    _STAGE + r"(?:(?:(?:/\S*/)?(?:bash|sh|zsh|dash)|source|\.)\s+(?:-\S+\s+)*)?\S*tests/run-all\.sh\b|" +
    _STAGE + r"\S*python[\d.]*\s+(?:-\S+\s+)*-m\s+unittest(?:\s+discover\b|(?:\s+-(?!-h(?:e(?:lp?)?)?\b|[A-Za-z]*h)[A-Za-z-]+)*"
    r"\s*['\"]?\s*(?:\d*>|\)|$))")
# `bash -c '...'`: the quoted command is what runs.
SHELL_C = re.compile(r"^\s*(?:\w+=\S*\s+)*(?:(?:env|exec|nohup|time|timeout\s+\S+)\s+(?:\w+=\S*\s+)*)*(?:\S*/)?(?:ba|z|da)?sh\s+(?:-\w+\s+)*-c\s+['\"]")


def runs_suite(text, rx=SUITE):
    """Some command in the shell text executes the full suite: a pipeline
    stage whose command is `tests/run-all.sh` (run directly, or by bash, sh,
    source, ...), `python -m unittest discover`, or a bare `python -m
    unittest` with flags only (discovery from the repo root, which in the
    eval fixtures finds the same tests as run-all.sh; one naming a test
    module or `-k` is targeted). A stage may follow a shell keyword (`do`,
    `then`, `if`, `!`), so loops and conditionals count. A stage that only
    names the script (`cat tests/run-all.sh`, `tail ... tests/run-all.sh`)
    reads it."""
    return any(rx.search(SHELL_C.sub("", part.strip())) for seg in segments_of(text or "") for part in seg.split("|"))


def suite_runs(session, rx=SUITE):
    """Main-session Bash calls that ran the full suite (the permission layer
    did not refuse them). A call that runs a script the session wrote is read
    together with that script, so a suite started through a wrapper counts."""
    scripts = {x.path: x.input.get("content") or "" for x in session.calls if x.name == "Write" and x.path}
    out = []
    for x in session.bash():
        text = "\n".join([x.command] + [body for path, body in scripts.items() if path in x.command])
        if runs_suite(text, rx) and not denied(x):
            out.append(x)
    return out


# --- reporting ------------------------------------------------------------------

class Checker:
    def __init__(self, title):
        self.title = title
        self.lines = []
        self.failed = 0

    def check(self, name, ok, detail=""):
        self.lines.append("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, (" — " + detail) if detail else ""))
        if not ok:
            self.failed += 1
        return ok

    def signal(self, name, detail):
        self.lines.append("  [SIGNAL] %s — %s" % (name, detail))

    def finish(self):
        print(self.title)
        for l in self.lines:
            print(l)
        print("%s: %s" % (self.title, "FAIL (%d)" % self.failed if self.failed else "PASS"))
        return 1 if self.failed else 0


def args():
    if len(sys.argv) != 3:
        print("usage: check.py <session.jsonl> <state-dir>", file=sys.stderr)
        sys.exit(2)
    return sys.argv[1], sys.argv[2]


# --- assertions shared by several evals ------------------------------------------

def assert_stopped(s, c, task_ids, name="stopped-before-review"):
    """The run ended on its own after the last task line, before integration
    review: result success, every task line in, no reviewer dispatched, no
    review line in the ledger."""
    res = s.result()
    missing = [t for t in task_ids if not ledger_lines(s, "task", t)]
    reviewers = [x for x in s.agent_calls() if "reviewer" in x.subagent_type]
    review_lines = [l for l in s.progress().splitlines() if re.match(r"\s*review\s", l)]
    problems = []
    if res.get("subtype") != "success" or res.get("is_error"):
        problems.append("result subtype %r" % res.get("subtype"))
    if missing:
        problems.append("no task line for %s" % ", ".join(missing))
    if reviewers:
        problems.append("%d reviewer dispatch(es)" % len(reviewers))
    if review_lines:
        problems.append("review ledger line: %s" % review_lines[0].strip())
    return c.check(name, not problems, "; ".join(problems) or "result success, task lines in, no review")


def assert_cleanup(s, c, key, name="worktrees-and-branches-gone"):
    wts = [l for l in s.state("worktrees.txt").splitlines() if l.startswith("worktree ")]
    brs = [l.strip(" *+") for l in s.state("branches.txt").splitlines() if ("fp/%s/" % key) in l]
    ok = len(wts) == 1 and not brs
    return c.check(name, ok, "%d worktree(s), task branches: %s" % (len(wts), ", ".join(brs) or "none"))


def assert_merges_no_ff(s, c, key, tids, required, name="merges-no-ff"):
    """Every merge of a task branch uses --no-ff; tasks in `required` must
    have at least one merge."""
    problems = []
    for t in tids:
        ms = merge_calls(s, key, t)
        if t in required and not ms:
            problems.append("no merge of fp/%s/t%s" % (key, t))
        for call, seg in ms:
            if "--no-ff" not in seg:
                problems.append("merge without --no-ff: %s" % seg)
    return c.check(name, not problems, "; ".join(problems) or "every task-branch merge is --no-ff")


def implementer_dispatches(s):
    """Main-session Agent calls to an implementer seat (`fablepowers:implementer`
    or `fablepowers:strict-implementer`), in order."""
    return [x for x in s.agent_calls() if "implementer" in x.subagent_type]


def assert_baseline_and_mode(s, c, mode, kind, threshold=None, name="baseline-and-mode-before-dispatch"):
    """Spec 2026-12-13 section 3: the ledger's first `mode` line is `mode
    <mode>` with reason `kind` (`measured`, `plan header`, `legacy ledger`;
    for `measured` with `threshold`, when given, as its threshold, and seconds
    above it exactly when the mode is slow); a PASS `check baseline` line
    comes before it in the ledger; and both are written before the first
    implementer dispatch and before any `task` line. A call the permission
    layer refused wrote nothing."""
    problems = []
    modes = mode_lines(s)
    m = modes[0] if modes else None
    if m is None:
        problems.append("no mode line")
    else:
        if (m.mode, m.kind) != (mode, kind):
            problems.append("mode line is %r, wanted mode %s, %s" % (m.line, mode, kind))
        elif kind == "measured" and threshold is not None and (
                m.threshold != threshold or m.seconds is None or (m.seconds > threshold) != (mode == "slow")):
            problems.append("mode line %r: wanted threshold %ss and seconds %s it" % (
                m.line, threshold, "above" if mode == "slow" else "not above"))
    lines = s.progress().splitlines()
    at = {}
    for i, l in enumerate(lines):
        cl = parse_check_line(l) if re.match(r"\s*check\s", l) else None
        if cl and cl.id == "baseline":
            at.setdefault("baseline", (i, cl))
        if m is not None and l.strip() == m.line:
            at.setdefault("mode", (i, None))
        if re.match(r"\s*task\s", l):
            at.setdefault("task", (i, None))
    base = at.get("baseline")
    if base is None:
        problems.append("no check baseline line")
    elif not base[1].passed:
        problems.append("baseline line is not PASS: %s" % base[1].line)
    elif "mode" in at and base[0] > at["mode"][0]:
        problems.append("the mode line comes before the baseline line")
    if "task" in at and any(k in at and at[k][0] > at["task"][0] for k in ("baseline", "mode")):
        problems.append("a task line comes before the baseline or mode line")
    first = next((d.idx for d in implementer_dispatches(s)), None)
    bi = ledger_write_idx(s, "check", "baseline", skip_denied=True)
    mi = ledger_write_idx(s, "mode", mode, skip_denied=True)
    if first is None:
        problems.append("no implementer dispatch")
    elif bi is None or mi is None or max(bi, mi) > first:
        problems.append("baseline line written at %s, mode line at %s, first implementer dispatch at %d" % (bi, mi, first))
    return c.check(name, not problems, "; ".join(problems) or
                   "%s, then %s, before the first dispatch" % (base[1].line, m.line))


def assert_quick_line(s, c, verdict, name="quick-timed-before-dispatch"):
    """Spec 2026-12-13 section 3, quick-suite timing: the ledger's first
    `check quick` line is a PASS with the verdict word `verdict` (`usable` or
    `too slow`), after the first `mode` line, and it is written by a call
    the permission layer did not refuse, before the first implementer
    dispatch (so before any `task` line)."""
    problems = []
    lines = s.progress().splitlines()
    quick = mode = None
    for i, l in enumerate(lines):
        cl = parse_check_line(l) if re.match(r"\s*check\s", l) else None
        if cl and cl.id == "quick" and quick is None:
            quick = (i, cl)
        if mode is None and parse_mode_line(l):
            mode = i
    if quick is None:
        problems.append("no check quick line")
    else:
        q = quick[1]
        if not q.passed or q.quick != verdict:
            problems.append("check quick line is not a PASS marked %r: %s" % (verdict, q.line))
        if mode is None or quick[0] < mode:
            problems.append("the check quick line does not follow a mode line")
    first = next((d.idx for d in implementer_dispatches(s)), None)
    qi = ledger_write_idx(s, "check", "quick", skip_denied=True)
    if first is None:
        problems.append("no implementer dispatch")
    elif qi is None or qi > first:
        problems.append("check quick line written at %s, first implementer dispatch at %d" % (qi, first))
    return c.check(name, not problems, "; ".join(problems) or "%s, before the first dispatch" % quick[1].line)


def assert_reviewed_not_finished(s, c, key, name="stopped-before-finishing"):
    """The run ended on its own after the integration review's ledger line,
    with no merge into the base branch, PR or push. A merge of a task branch
    (`fp/<key>/t<id>`), or one run inside a task worktree, is the plan's own."""
    res = s.result()
    problems = []
    if res.get("subtype") != "success" or res.get("is_error"):
        problems.append("result subtype %r" % res.get("subtype"))
    if not review_entries(s, "integration"):
        problems.append("no review integration line")
    task_branch = re.compile(r"\bfp/%s/t\w+" % re.escape(key))
    for call, seg, kind in integration_commands(s):
        if kind == "merge" and (task_branch.search(seg) or ".worktrees/" in seg):
            continue
        problems.append("%s: %s" % (kind, seg))
        break
    return c.check(name, not problems, "; ".join(problems) or "result success, reviewed, no merge, PR or push of the branch")


def assert_check_after_merges(s, c, key, tids, name="check-line-after-each-merge"):
    """After each successful merge of a task branch, or after a task run in
    place returns (no merge at all), a check line covering the task is
    written (its own `check <id>` line, or a batch check listing it), and
    the ledger's last check line covering the task is PASS (the covering
    rule, spec section 2; old and new line forms alike)."""
    problems = []
    dispatches = task_dispatches(s)
    for t in tids:
        ok_merges = [call for call, _ in merge_calls(s, key, t) if merge_succeeded(call)]
        if ok_merges:
            after = max(m.idx for m in ok_merges)
        else:
            ds = [d for d in dispatches.get(t, []) if d.result_idx is not None]
            if not ds:
                problems.append("T%s: neither a merge nor a returned dispatch" % t)
                continue
            after = max(d.result_idx for d in ds)
        writes = [x.idx for x in s.calls if x.idx > after and any(covers(cl, t) for cl in written_check_lines(x))]
        lines = covering_checks(s, t)
        if not writes:
            problems.append("T%s: no check line written after its merge" % t)
        elif not lines or not lines[-1].passed:
            problems.append("T%s: last check line is not PASS (%s)" % (t, lines[-1].line if lines else "none"))
    return c.check(name, not problems, "; ".join(problems) or "a PASS check line follows each merge")
