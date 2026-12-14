#!/usr/bin/env python3
"""Every pass/fail decision of this repo's CI, runnable the same way locally.

    python3 ci/citool.py suites <job id>   run the offline suites ci/suites.txt gives that job
    python3 ci/citool.py consistency       versions agree, CHANGELOG heading, pi/skills up to date
    python3 ci/citool.py shellcheck        shellcheck -S warning over the tracked shell files

Python 3 standard library only, no network. Paths resolve from the repository
root above this file, so the commands work from any directory. A malformed
input is a FAIL line and a non-zero exit, never a traceback and never a pass.
"""

import collections
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SUITES_FILE = "ci/suites.txt"
SKIPS_FILE = "ci/skips.txt"
ENTRY_GLOBS = ("tests/*/test-*.sh", "tests/*/run.sh")
SCRUBBED_ENV = ("ANALYZE_REAL",)  # never reaches a suite: it needs private data

ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-_]")
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


class Failed(Exception):
    """A check cannot go on; the message becomes a FAIL line."""


def say(out, text=""):
    out.write((text + "\n").encode("utf-8", "replace"))
    out.flush()


def clean_lines(data):
    """Suite output bytes -> lines without colour codes; never raises on bad bytes."""
    text = data.decode("utf-8", "replace")
    return [ANSI_RE.sub("", line).rstrip() for line in text.splitlines()]


def last_line(lines):
    for line in reversed(lines):
        if line.strip():
            return line.strip()
    return ""


# --- what each suite prints ------------------------------------------------------------
#
# Every listed suite needs a form here. A form accepts only what its suite prints
# when every test ran and passed, and names the lines of that suite that mark a
# passing test (a skip-like word inside such a line is part of a test's name).

SKIP_FORMS = (
    re.compile(r"^\s*SKIP:\s*(.+)$"),                      # run.sh without node
    re.compile(r"^\s*\[SKIP\]\s*(.+)$"),                   # bash harnesses
    re.compile(r"^\s*\[PASS\]\s*\(skipped:\s*(.+?)\)$"),   # a skip printed through pass
    re.compile(r"^skip (.+)$"),                            # the analysis suite
    re.compile(r"^\s*﹣ (.+?) \([0-9.]+ms\)(?: # .*)?$"),  # node --test, per test
)
SKIPPISH_RE = re.compile(r"skip", re.I)


def skip_text(line):
    for rx in SKIP_FORMS:
        m = rx.match(line)
        if m:
            return m.group(1).strip()
    return None


class Bracket:
    """`  [PASS] <name>` per test, `  [FAIL] <name>` on failure, then a fixed closing line."""

    unit = "tests"
    pass_re = re.compile(r"^\s*\[PASS\] (?!\s*\(\s*skip)")
    summary_re = None

    def __init__(self, closing):
        self.closing = closing

    def judge(self, lines):
        problems = []
        if last_line(lines) != self.closing:
            problems.append(f"closing line {self.closing!r} not found (last line: {last_line(lines)!r})")
        fails = [ln for ln in lines if re.match(r"^\s*\[FAIL\]", ln)]
        if fails:
            problems.append(f"{len(fails)} [FAIL] line(s)")
        passes = sum(1 for ln in lines if self.pass_re.match(ln))
        if passes == 0:
            problems.append("no [PASS] line: no test ran")
        return problems, passes


class CountSummary:
    """`ok   <name>` per test, `FAIL <name>` on failure, closing `N passed, M failed`."""

    unit = "tests"
    pass_re = re.compile(r"^ok   ")
    summary_re = None
    closing_re = re.compile(r"^([0-9]+) passed, ([0-9]+) failed$")

    def judge(self, lines):
        problems = []
        oks = sum(1 for ln in lines if self.pass_re.match(ln))
        m = self.closing_re.match(last_line(lines))
        if not m:
            problems.append(f"closing line `N passed, M failed` not found (last line: {last_line(lines)!r})")
            return problems, None
        passed, failed = int(m.group(1)), int(m.group(2))
        if failed:
            problems.append(f"{failed} failed")
        if passed == 0:
            problems.append("0 passed: no test ran")
        if passed != oks:
            problems.append(f"summary says {passed} passed but {oks} `ok` lines were printed")
        if any(ln.startswith("FAIL") for ln in lines):
            problems.append("a FAIL line was printed")
        return problems, passed


class FixtureScan:
    """One closing line `PASS: N fixture files clean (M SQL files loaded and scanned)`.

    It prints nothing per test: the count of files scanned (N > 0) is what shows it ran."""

    unit = "fixture files"
    pass_re = re.compile(r"(?!)")
    summary_re = None
    closing_re = re.compile(r"^PASS: ([0-9]+) fixture files clean \(([0-9]+) SQL files loaded and scanned\)$")

    def judge(self, lines):
        m = self.closing_re.match(last_line(lines))
        if not m:
            return [f"closing `PASS: N fixture files clean` line not found (last line: {last_line(lines)!r})"], None
        problems = []
        if int(m.group(1)) == 0:
            problems.append("0 fixture files scanned: nothing ran")
        if any(ln.startswith("FAIL") for ln in lines):
            problems.append("a FAIL line was printed")
        return problems, int(m.group(1))


class NodeSpec:
    """node --test (Node 26.13.1, output not a terminal): `✔`/`✖`/`﹣` per test, then
    `ℹ tests N` ... `ℹ duration_ms X`, the duration line last."""

    unit = "tests"
    pass_re = re.compile(r"^\s*✔ ")
    summary_re = re.compile(r"^ℹ (tests|suites|pass|fail|cancelled|skipped|todo|duration_ms) ([0-9.]+)$")
    skip_re = SKIP_FORMS[-1]
    KEYS = ("tests", "suites", "pass", "fail", "cancelled", "skipped", "todo", "duration_ms")

    def judge(self, lines):
        found = collections.defaultdict(list)
        for ln in lines:
            m = self.summary_re.match(ln)
            if m:
                found[m.group(1)].append(m.group(2))
        problems = []
        missing = [k for k in self.KEYS if len(found[k]) != 1]
        if missing:
            return [f"node's test summary not found or repeated ({', '.join(missing)})"], None
        if not last_line(lines).startswith("ℹ duration_ms "):
            problems.append(f"node's summary is not the end of the output (last line: {last_line(lines)!r})")
        try:
            n = {k: int(found[k][0]) for k in self.KEYS if k != "duration_ms"}
        except ValueError:
            return [f"node's summary holds a count that is not a number: {dict(found)}"], None
        if n["pass"] == 0:
            problems.append("pass 0: no test ran")
        for k in ("fail", "cancelled", "todo"):
            if n[k]:
                problems.append(f"{k} {n[k]}")
        marks = sum(1 for ln in lines if self.skip_re.match(ln))
        if n["skipped"] != marks:
            problems.append(f"skipped {n['skipped']} but {marks} skip mark(s) printed")
        if any(re.match(r"^\s*✖ ", ln) for ln in lines):
            problems.append("a failing test mark (✖) was printed")
        return problems, n["tests"]


FORMS = {
    "tests/hooks/test-approval-gate.sh": Bracket("All approval-gate tests passed."),
    "tests/systematic-debugging/test-find-polluter.sh": Bracket("All tests passed"),
    "tests/integration-review/test-review-package.sh": Bracket("All review-package tests passed."),
    "tests/hooks/test-session-start.sh": Bracket("All session-start hook tests passed."),
    "tests/opencode/run.sh": NodeSpec(),
    "tests/pi/run.sh": NodeSpec(),
    "tests/analysis/test-analyze.sh": CountSummary(),
    "tests/analysis/test-fixture-privacy.sh": FixtureScan(),
    "tests/scripts/test-session-timeline.sh": Bracket("All tests passed"),
    "tests/subagent-execution/test-plan-waves.sh": Bracket("All plan-waves tests passed."),
    "tests/subagent-execution/test-suite-check.sh": Bracket("All suite-check tests passed."),
    "tests/evals/test-checkers.sh": Bracket("All eval checker tests passed."),
    "tests/evals/test-ab.sh": Bracket("All A/B tests passed."),
}


# --- the lists -------------------------------------------------------------------------


def read_text(root, rel):
    path = Path(root) / rel
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        raise Failed(f"{rel}: missing")
    except OSError as e:
        raise Failed(f"{rel}: cannot read ({e.strerror})")
    except UnicodeDecodeError:
        raise Failed(f"{rel}: not UTF-8")


def list_lines(text):
    """(line number, fields of a non-comment line)."""
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip() if not raw.lstrip().startswith("#") else ""
        if line:
            yield no, line


def entry_points_on_disk(root):
    found = set()
    for pattern in ENTRY_GLOBS:
        found.update(p.relative_to(root).as_posix() for p in Path(root).glob(pattern) if p.is_file())
    return found


def load_suites(root, forms):
    """[(job, entry point)] in list order, or Failed naming every disagreement with disk."""
    text = read_text(root, SUITES_FILE)
    rows, problems, seen = [], [], {}
    for no, line in list_lines(text):
        fields = line.split()
        if len(fields) != 2:
            problems.append(f"{SUITES_FILE}:{no}: expected `<job id> <entry point>`, got {line!r}")
            continue
        job, entry = fields
        if entry in seen:
            problems.append(f"{SUITES_FILE}:{no}: {entry} is listed twice (also line {seen[entry]})")
            continue
        seen[entry] = no
        rows.append((job, entry))
    if not rows and not problems:
        problems.append(f"{SUITES_FILE}: lists no suite")
    disk = entry_points_on_disk(root)
    for job, entry in rows:
        if not (Path(root) / entry).is_file():
            problems.append(f"{entry}: listed in {SUITES_FILE} but no such file")
        elif entry not in disk:
            problems.append(f"{entry}: listed in {SUITES_FILE} but not an entry point ({' or '.join(ENTRY_GLOBS)})")
        if entry not in forms:
            problems.append(f"{entry}: no output form known for it in ci/citool.py")
    for entry in sorted(disk - set(seen)):
        problems.append(f"{entry}: an entry point on disk that no job in {SUITES_FILE} lists")
    if problems:
        raise Failed("\n".join(problems))
    return rows


def load_skips(root, suites):
    """{suite: (Counter of skip texts, Counter of not-a-skip lines)}."""
    text = read_text(root, SKIPS_FILE)
    out = collections.defaultdict(lambda: (collections.Counter(), collections.Counter()))
    problems = []
    for no, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        parts = raw.strip().split(None, 2)
        if len(parts) != 3 or parts[0] not in ("skip", "not-a-skip"):
            problems.append(f"{SKIPS_FILE}:{no}: expected `skip|not-a-skip <entry point> <text>`, got {raw.strip()!r}")
            continue
        kind, suite, what = parts
        if suite not in suites:
            problems.append(f"{SKIPS_FILE}:{no}: {suite} is not a suite in {SUITES_FILE}")
            continue
        out[suite][0 if kind == "skip" else 1][what.strip()] += 1
    if problems:
        raise Failed("\n".join(problems))
    return out


# --- suites ----------------------------------------------------------------------------


def judge_suite(form, rc, data, listed_skips, not_skips):
    """Every reason this run is not a pass, and the test count where known."""
    lines = clean_lines(data)
    problems = []
    if rc != 0:
        problems.append(f"exit status {rc}")
    form_problems, count = form.judge(lines)
    problems += form_problems
    seen_skips, seen_not = collections.Counter(), collections.Counter()
    for ln in lines:
        text = skip_text(ln)
        if text is not None:
            seen_skips[text] += 1
        elif SKIPPISH_RE.search(ln) and not form.pass_re.match(ln) \
                and not (form.summary_re and form.summary_re.match(ln)):
            if not_skips[ln.strip()]:
                seen_not[ln.strip()] += 1
            else:
                problems.append(f"a line that looks like a skip and is not a known form: {ln.strip()!r}")
    for text in sorted(set(seen_skips) | set(listed_skips)):
        got, want = seen_skips[text], listed_skips[text]
        if got > want:
            problems.append(f"skip not in {SKIPS_FILE}: {text!r}" + (f" ({got} times, listed {want})" if want else ""))
        elif got < want:
            problems.append(f"skip listed in {SKIPS_FILE} did not happen: {text!r}" + (f" ({got} of {want})" if got else ""))
    for line, want in sorted(not_skips.items()):
        if seen_not[line] != want:
            problems.append(f"not-a-skip line listed in {SKIPS_FILE} not printed as listed: {line!r}")
    return problems, count


def run_suite(root, entry, out):
    env = {k: v for k, v in os.environ.items() if k not in SCRUBBED_ENV}
    buf = bytearray()
    start = time.monotonic()
    try:
        proc = subprocess.Popen(["bash", entry], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as e:
        return 127, b"", time.monotonic() - start, f"cannot start bash: {e.strerror}"
    with proc.stdout:
        for chunk in iter(lambda: proc.stdout.read1(65536), b""):
            out.write(chunk)
            out.flush()
            buf += chunk
    rc = proc.wait()
    if buf and not buf.endswith(b"\n"):
        out.write(b"\n")
    return rc, bytes(buf), time.monotonic() - start, None


def cmd_suites(root, args, out, forms=None):
    forms = FORMS if forms is None else forms
    if len(args) != 1:
        say(out, "FAIL: usage: citool.py suites <job id>")
        return 2
    job = args[0]
    try:
        rows = load_suites(root, forms)
        skips = load_skips(root, {entry for _, entry in rows})
    except Failed as e:
        for line in str(e).splitlines():
            say(out, f"FAIL: {line}")
        return 1
    mine = [entry for j, entry in rows if j == job]
    if not mine:
        jobs = sorted({j for j, _ in rows})
        say(out, f"FAIL: job {job!r} has no suite in {SUITES_FILE} (jobs there: {', '.join(jobs)})")
        return 1
    results = []
    for entry in mine:
        say(out, f"==> {job}: bash {entry}")
        rc, data, secs, err = run_suite(root, entry, out)
        listed, not_skips = skips[entry]
        problems, count = judge_suite(forms[entry], rc, data, listed, not_skips)
        if err:
            problems.insert(0, err)
        results.append((entry, problems, secs, f"{count} {forms[entry].unit}" if count is not None else "count unknown"))
    say(out)
    say(out, f"summary of {job}:")
    for entry, problems, secs, count in results:
        say(out, f"  {'PASS' if not problems else 'FAIL'}  {entry}  {secs:.1f}s  {count}")
    bad = 0
    for entry, problems, _, _ in results:
        for p in problems:
            say(out, f"FAIL: {entry}: {p}")
        bad += bool(problems)
    if bad:
        say(out, f"FAIL: {bad} of {len(results)} suite(s) of {job} failed")
        return 1
    say(out, f"ok: all {len(results)} suite(s) of {job} passed")
    return 0


# --- consistency -----------------------------------------------------------------------


def load_json(root, rel):
    try:
        return json.loads(read_text(root, rel))
    except json.JSONDecodeError as e:
        raise Failed(f"{rel}: not valid JSON ({e.msg}, line {e.lineno})")


def version_in(rel, obj):
    if not isinstance(obj, dict) or "version" not in obj:
        raise Failed(f"{rel}: no `version` key")
    v = obj["version"]
    if not isinstance(v, str):
        raise Failed(f"{rel}: `version` is not a string ({json.dumps(v)})")
    if not VERSION_RE.fullmatch(v):
        raise Failed(f"{rel}: `version` {v!r} is not of the form X.Y.Z")
    return v


def check_versions(root):
    pkg = version_in("package.json", load_json(root, "package.json"))
    plugin = version_in(".claude-plugin/plugin.json", load_json(root, ".claude-plugin/plugin.json"))
    rel = ".claude-plugin/marketplace.json"
    market = load_json(root, rel)
    plugins = market.get("plugins") if isinstance(market, dict) else None
    if not isinstance(plugins, list):
        raise Failed(f"{rel}: no `plugins` list")
    entries = [p for p in plugins if isinstance(p, dict) and p.get("name") == "fablepowers"]
    if len(entries) != 1:
        raise Failed(f"{rel}: {len(entries)} `fablepowers` entries in `plugins`, expected 1")
    mk = version_in(f"{rel} (plugins: fablepowers)", entries[0])
    if not pkg == plugin == mk:
        raise Failed(f"versions differ: package.json {pkg}, .claude-plugin/plugin.json {plugin}, {rel} {mk}")
    return pkg


def check_changelog(root, version):
    for line in read_text(root, "CHANGELOG.md").splitlines():
        if re.match(r"## " + re.escape(version) + r"(\s|$)", line):
            return
    raise Failed(f"CHANGELOG.md: no `## {version}` heading")


def tree(path):
    path = Path(path)
    return {p.relative_to(path).as_posix(): p for p in sorted(path.rglob("*")) if p.is_file()}


def check_pi_skills(root):
    committed = Path(root) / "pi" / "skills"
    if not committed.is_dir():
        raise Failed("pi/skills/: missing")
    with tempfile.TemporaryDirectory(prefix="citool-pi-") as tmp:
        try:
            r = subprocess.run(["bash", "scripts/gen-pi-skills.sh", tmp], cwd=root, stdin=subprocess.DEVNULL,
                               capture_output=True)
        except OSError as e:
            raise Failed(f"scripts/gen-pi-skills.sh: cannot start bash ({e.strerror})")
        if r.returncode != 0:
            tail = (r.stdout + r.stderr).decode("utf-8", "replace").strip()[-500:]
            raise Failed(f"scripts/gen-pi-skills.sh exited {r.returncode}: {tail}")
        made, have = tree(tmp), tree(committed)
        if not made:
            raise Failed("scripts/gen-pi-skills.sh wrote no wrapper")
        problems = [f"pi/skills/{f}: the generator writes it, it is not committed" for f in sorted(set(made) - set(have))]
        problems += [f"pi/skills/{f}: committed, the generator does not write it" for f in sorted(set(have) - set(made))]
        problems += [f"pi/skills/{f}: differs from the generator's output" for f in sorted(set(made) & set(have))
                     if made[f].read_bytes() != have[f].read_bytes()]
        if problems:
            raise Failed("; ".join(problems) + " (rerun scripts/gen-pi-skills.sh)")
        return len(made)


def cmd_consistency(root, args, out):
    if args:
        say(out, "FAIL: usage: citool.py consistency")
        return 2
    failed = 0
    version = None
    try:
        version = check_versions(root)
        say(out, f"ok: version strings agree: {version}")
    except Failed as e:
        failed += 1
        say(out, f"FAIL: version strings: {e}")
    try:
        if version is None:
            raise Failed("no agreed version to look for")
        check_changelog(root, version)
        say(out, f"ok: CHANGELOG.md has a `## {version}` heading")
    except Failed as e:
        failed += 1
        say(out, f"FAIL: changelog heading: {e}")
    try:
        n = check_pi_skills(root)
        say(out, f"ok: pi/skills/ equals the generator's output ({n} files)")
    except Failed as e:
        failed += 1
        say(out, f"FAIL: pi/skills: {e}")
    return 1 if failed else 0


# --- shellcheck ------------------------------------------------------------------------

SHEBANG_RE = re.compile(rb"#![ \t]*(?:\S*/)?(?:env[ \t]+(?:-S[ \t]+)?(?:\S*/)?)?(?:ba)?sh(?:[ \t]|$)")


def shell_files(root):
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, stdin=subprocess.DEVNULL)
    except OSError as e:
        raise Failed(f"cannot run git ({e.strerror})")
    if r.returncode != 0:
        raise Failed(f"git ls-files exited {r.returncode}: {r.stderr.decode('utf-8', 'replace').strip()}")
    files = []
    for name in r.stdout.decode("utf-8", "surrogateescape").split("\0"):
        path = Path(root) / name
        if not name or path.is_symlink() or not path.is_file():
            continue
        if name.endswith(".sh"):
            files.append(name)
            continue
        with open(path, "rb") as f:
            first = f.readline(256).rstrip(b"\r\n")
        if SHEBANG_RE.match(first):
            files.append(name)
    return files


def cmd_shellcheck(root, args, out):
    if args:
        say(out, "FAIL: usage: citool.py shellcheck")
        return 2
    try:
        files = shell_files(root)
    except Failed as e:
        say(out, f"FAIL: {e}")
        return 1
    if not files:
        say(out, "FAIL: no tracked shell files found")
        return 1
    want = os.environ.get("SHELLCHECK_VERSION", "")
    if not want:
        say(out, "FAIL: SHELLCHECK_VERSION is not set")
        return 1
    try:
        r = subprocess.run(["shellcheck", "--version"], capture_output=True, stdin=subprocess.DEVNULL)
    except OSError as e:
        say(out, f"FAIL: cannot run shellcheck ({e.strerror})")
        return 1
    m = re.search(r"^version:\s*(\S+)", r.stdout.decode("utf-8", "replace"), re.M)
    have = m.group(1) if m and r.returncode == 0 else None
    if have != want:
        say(out, f"FAIL: shellcheck reports version {have}, SHELLCHECK_VERSION is {want}")
        return 1
    say(out, f"shellcheck {have} -S warning over {len(files)} files")
    try:
        r = subprocess.run(["shellcheck", "-S", "warning", "--", *files], cwd=root, capture_output=True,
                           stdin=subprocess.DEVNULL)
    except OSError as e:
        say(out, f"FAIL: cannot run shellcheck ({e.strerror})")
        return 1
    report = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    if report:
        say(out, report)
    if r.returncode != 0 or report:
        say(out, f"FAIL: shellcheck exited {r.returncode}" + (" with findings" if report else ""))
        return 1
    say(out, f"ok: shellcheck found nothing in {len(files)} files")
    return 0


# --- entry -----------------------------------------------------------------------------

COMMANDS = {"suites": cmd_suites, "consistency": cmd_consistency, "shellcheck": cmd_shellcheck}


def main(argv=None, root=ROOT, out=None):
    argv = sys.argv[1:] if argv is None else argv
    out = sys.stdout.buffer if out is None else out
    if not argv or argv[0] not in COMMANDS:
        say(out, f"FAIL: usage: citool.py {{{'|'.join(COMMANDS)}}} ...")
        return 2
    try:
        return COMMANDS[argv[0]](Path(root), argv[1:], out)
    except Exception as e:  # a bug here must still be red, and readable
        say(out, f"FAIL: internal error in citool.py {argv[0]}: {type(e).__name__}: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
