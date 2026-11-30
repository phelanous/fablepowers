"""Tests of .github/workflows/ci.yml and of the session rule in CLAUDE.md.

Run: python3 -m unittest discover -s ci -p 'test_*.py'

The workflow is read as text by a small indentation parser (no YAML library).
It understands only the subset of YAML the workflow uses; anything else is a
parse error, which is reported as a problem, never taken as a pass.
`workflow_problems(text, suites_text)` and `session_rule_problems(text)` are
the checks; each test below changes the real file's text and asserts that the
problem it introduced is reported."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
SUITES = ROOT / "ci" / "suites.txt"
CLAUDE_MD = ROOT / "CLAUDE.md"

# The job ids are the check names the branch protection on main requires.
JOBS = ("offline-gate", "offline-rest", "consistency", "lint")
RUNNER = "ubuntu-24.04"
# ci/citool.py reads what this exact Node version's test runner prints.
NODE_VERSION = "26.13.1"
UNITTEST = "python3 -m unittest discover -s ci -p 'test_*.py'"


# --------------------------------------------------------------------------
# A parser for the YAML subset the workflow uses


class ParseError(Exception):
    pass


class Scalar(str):
    """A string value, with the comment that followed it on its line."""

    def __new__(cls, value, comment=""):
        s = super().__new__(cls, value)
        s.comment = comment
        return s


KEY_RE = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*):(?:[ ]+(.*))?$")


def indent_of(line):
    return len(line) - len(line.lstrip(" "))


class Parser:
    def __init__(self, text):
        if re.search(r"^[ ]*\t", text, re.M):
            raise ParseError("tab in indentation")
        if "\r" in text:
            raise ParseError("carriage return")
        self.lines = text.split("\n")
        self.i = 0

    def where(self):
        return f"line {self.i + 1}"

    def peek(self):
        """(indent, stripped text) of the next line that is not blank or a comment."""
        while self.i < len(self.lines):
            s = self.lines[self.i].strip()
            if s and not s.startswith("#"):
                return indent_of(self.lines[self.i]), s
            self.i += 1
        return None

    def document(self):
        p = self.peek()
        if p is None:
            raise ParseError("empty document")
        if p[0] != 0:
            raise ParseError(f"{self.where()}: document does not start at column 0")
        node = self.mapping(0)
        if self.peek() is not None:
            raise ParseError(f"{self.where()}: unexpected text")
        return node

    def block(self, indent):
        s = self.peek()[1]
        if s == "-" or s.startswith("- "):
            return self.sequence(indent)
        return self.mapping(indent)

    def mapping(self, indent):
        result = {}
        while True:
            p = self.peek()
            if p is None or p[0] < indent:
                return result
            if p[0] > indent:
                raise ParseError(f"{self.where()}: unexpected indent")
            m = KEY_RE.match(p[1])
            if not m:
                raise ParseError(f"{self.where()}: not a `key: value` line: {p[1]!r}")
            key, rest = m.group(1), m.group(2) or ""
            if key in result:
                raise ParseError(f"{self.where()}: duplicate key {key!r}")
            self.i += 1
            result[key] = self.value(rest, indent)

    def sequence(self, indent):
        items = []
        while True:
            p = self.peek()
            if p is None or p[0] < indent:
                return items
            if p[0] > indent:
                raise ParseError(f"{self.where()}: unexpected indent")
            if not (p[1] == "-" or p[1].startswith("- ")):
                raise ParseError(f"{self.where()}: expected a `- ` item")
            body = p[1][1:].lstrip(" ")
            if not body:
                raise ParseError(f"{self.where()}: empty sequence item")
            item_indent = indent + len(p[1]) - len(body)
            if KEY_RE.match(body):
                self.lines[self.i] = " " * item_indent + body
                items.append(self.mapping(item_indent))
            else:
                self.i += 1
                items.append(self.scalar(body))

    def value(self, rest, indent):
        if rest in ("|", "|-"):
            return self.block_scalar(indent, keep_newline=(rest == "|"))
        if rest == "" or rest.startswith("#"):
            p = self.peek()
            if p is None or p[0] <= indent:
                return Scalar("", rest[1:].strip())
            return self.block(p[0])
        return self.scalar(rest)

    def scalar(self, rest):
        if rest[0] in "'\"":
            q = rest[0]
            j = 1
            out = []
            while True:
                k = rest.find(q, j)
                if k < 0:
                    raise ParseError(f"{self.where()}: unterminated quote")
                out.append(rest[j:k])
                if q == "'" and rest[k + 1:k + 2] == "'":
                    out.append("'")
                    j = k + 2
                    continue
                break
            value = "".join(out)
            if q == '"' and "\\" in value:
                raise ParseError(f"{self.where()}: escapes in a double-quoted string")
            after = rest[k + 1:]
            if after.strip() and not re.match(r"^\s+#", after):
                raise ParseError(f"{self.where()}: text after a quoted string")
            return Scalar(value, after.strip()[1:].strip())
        if rest[0] in "[]{}&*!>%@`|,?":
            raise ParseError(f"{self.where()}: unsupported YAML: {rest!r}")
        m = re.search(r"\s#", rest)
        value, comment = (rest[:m.start()], rest[m.end():]) if m else (rest, "")
        value = value.rstrip()
        if ": " in value or value.endswith(":"):
            raise ParseError(f"{self.where()}: unsupported YAML: {rest!r}")
        return Scalar(value, comment.strip())

    def block_scalar(self, indent, keep_newline):
        out = []
        content = None
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if not line.strip():
                out.append("")
                self.i += 1
                continue
            ind = indent_of(line)
            if content is None:
                if ind <= indent:
                    break
                content = ind
            if ind >= content:
                out.append(line[content:])
                self.i += 1
            elif ind <= indent:
                break
            else:
                raise ParseError(f"{self.where()}: block text indented less than its first line")
        while out and out[-1] == "":
            out.pop()
        if not out:
            raise ParseError(f"{self.where()}: empty block scalar")
        return Scalar("\n".join(out) + ("\n" if keep_newline else ""))


def parse(text):
    return Parser(text).document()


# --------------------------------------------------------------------------
# The checks

HASH_USES_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
TAG_RE = re.compile(r"^v[0-9]+(\.[0-9]+)*$")
EXACT_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
ACCIDENT_RE = re.compile(
    r"\|\|\s*(?:true|:|echo|exit\s+0)(?![\w-])"
    r"|\bset\s+\+e\b|\bset\s+\+o\s+(?:errexit|pipefail)\b")
SUITES_CALL_RE = re.compile(r"python3 ci/citool\.py suites (\S+)")
HEADER_SENTENCES = (
    "are the check names that the branch protection on main requires",
    "renaming, adding or removing a job means changing the protection in the same sitting",
)
TOP_KEYS = {"name", "on", "permissions", "defaults", "concurrency", "jobs"}
JOB_KEYS = {"runs-on", "timeout-minutes", "steps", "env"}
STEP_KEYS = {"name", "uses", "with", "run", "env"}


def suites_job_ids(suites_text):
    ids = set()
    for line in suites_text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            ids.add(line.split()[0])
    return ids


def header_text(text):
    words = []
    for line in text.splitlines():
        if line.startswith("#"):
            words.append(line.lstrip("#").strip())
        elif line.strip():
            break
    return re.sub(r"\s+", " ", " ".join(words)).strip()


def workflow_problems(text, suites_text):
    """Every rule the workflow breaks, as a list of messages; empty when none."""
    problems = []
    add = problems.append

    if "secrets." in text:
        add("`secrets.` appears in the workflow")
    if "github.token" in text:
        add("`github.token` appears in the workflow")

    header = header_text(text).lower()
    for sentence in HEADER_SENTENCES:
        if sentence not in header:
            add(f"header comment lacks the job-id sentence: {sentence!r}")

    try:
        doc = parse(text)
    except ParseError as e:
        return problems + [f"cannot parse the workflow: {e}"]

    for key in sorted(set(doc) - TOP_KEYS):
        add(f"top-level key `{key}` is not allowed")
    if doc.get("name") != "ci":
        add("workflow name is not `ci`")

    on = doc.get("on")
    if on != "pull_request" or not isinstance(on, str):
        if isinstance(on, dict):
            for trigger, cfg in on.items():
                if trigger != "pull_request":
                    add(f"trigger `{trigger}` (only pull_request is allowed)")
                elif cfg != "":
                    add("pull_request trigger has filters (paths, branches or types)")
        else:
            add(f"`on` must be exactly pull_request, not {on!r}")

    if doc.get("permissions") != {"contents": "read"}:
        add(f"top-level permissions must be exactly contents: read, not {doc.get('permissions')!r}")
    if doc.get("defaults") != {"run": {"shell": "bash"}}:
        add("defaults.run.shell must be bash (that turns on pipefail)")
    conc = doc.get("concurrency")
    if conc is not None and not (isinstance(conc, dict) and set(conc) <= {"group", "cancel-in-progress"}):
        add("concurrency must be a mapping of group and cancel-in-progress")

    jobs = doc.get("jobs")
    if not isinstance(jobs, dict):
        return problems + ["`jobs` is not a mapping"]
    for job in sorted(set(jobs) - set(JOBS)):
        add(f"job `{job}` is not one of the required checks {list(JOBS)}")
    for job in JOBS:
        if job not in jobs:
            add(f"job `{job}` is missing")

    suites_calls = {}
    for job_id, job in jobs.items():
        where = f"job `{job_id}`"
        if not isinstance(job, dict):
            add(f"{where} is not a mapping")
            continue
        for key in sorted(set(job) - JOB_KEYS):
            add(f"{where}: key `{key}` is not allowed")
        if job.get("runs-on") != RUNNER:
            add(f"{where}: runs-on must be {RUNNER}, not {job.get('runs-on')!r}")
        tm = job.get("timeout-minutes")
        if not (isinstance(tm, str) and tm.isdigit() and int(tm) >= 10):
            add(f"{where}: timeout-minutes must be set, at least 10")
        env = job.get("env", {})
        if not isinstance(env, dict):
            add(f"{where}: env is not a mapping")
            env = {}
        steps = job.get("steps")
        if not (isinstance(steps, list) and steps and all(isinstance(s, dict) for s in steps)):
            add(f"{where}: steps must be a non-empty list of mappings")
            continue

        runs = []  # (index, run text)
        for n, step in enumerate(steps):
            at = f"{where} step {n + 1}"
            for key in sorted(set(step) - STEP_KEYS):
                add(f"{at}: key `{key}` is not allowed")
            if ("uses" in step) == ("run" in step):
                add(f"{at}: needs exactly one of uses and run")
            if "run" in step:
                run = step["run"]
                if not isinstance(run, str):
                    add(f"{at}: run is not text")
                    continue
                runs.append((n, run))
                if "${{" in run:
                    add(f"{at}: `${{{{` in a run block")
                if ACCIDENT_RE.search(run):
                    add(f"{at}: a command that can pass by accident: {ACCIDENT_RE.search(run).group(0)!r}")
                if "$(" in run or "`" in run:
                    add(f"{at}: a command substitution in a run block (its failure would not fail the step)")
                if re.search(r"\bdocker\b", run):
                    add(f"{at}: a docker command")
            if "uses" in step:
                uses = step["uses"]
                if not isinstance(uses, str):
                    add(f"{at}: uses is not text")
                    continue
                if uses.startswith("docker://"):
                    add(f"{at}: a docker action")
                if not HASH_USES_RE.match(uses):
                    add(f"{at}: `uses: {uses}` is not pinned to a full 40-character commit hash")
                if not TAG_RE.match(uses.comment):
                    add(f"{at}: `uses: {uses}` lacks its release tag in a trailing comment")
                with_ = step.get("with", {})
                if not isinstance(with_, dict):
                    add(f"{at}: with is not a mapping")
                    with_ = {}
                action = uses.split("@")[0]
                if action == "actions/checkout":
                    if with_.get("persist-credentials") != "false":
                        add(f"{at}: checkout without persist-credentials: false")
                    depth = with_.get("fetch-depth")
                    if job_id == "offline-rest":
                        if depth != "0":
                            add(f"{at}: offline-rest checkout needs fetch-depth: 0 "
                                "(tests/analysis/test-analyze.sh reads an older commit)")
                    elif depth not in (None, "1"):
                        add(f"{at}: {job_id} checkout must stay shallow, not fetch-depth {depth}")
                elif action == "actions/setup-node":
                    nv = with_.get("node-version")
                    if not (isinstance(nv, str) and EXACT_VERSION_RE.match(nv)):
                        add(f"{at}: node version {nv!r} is not exact")
                    elif nv != NODE_VERSION:
                        add(f"{at}: node version {nv} is not {NODE_VERSION}")
                    if with_.get("check-latest", "false") != "false":
                        add(f"{at}: check-latest must not be set")
        if not isinstance(steps[0].get("uses"), str) or not steps[0]["uses"].startswith("actions/checkout@"):
            add(f"{where}: the first step is not actions/checkout")

        for n, run in runs:
            for m in SUITES_CALL_RE.finditer(run):
                suites_calls.setdefault(m.group(1), []).append(job_id)
                if m.group(1) != job_id:
                    add(f"{where}: runs `suites {m.group(1)}`, not its own suites")

        def step_index(command):
            for n, run in runs:
                if run.strip() == command:
                    return n
            return None

        if job_id in ("offline-gate", "offline-rest"):
            if step_index(f"python3 ci/citool.py suites {job_id}") is None:
                add(f"{where}: no step running exactly `python3 ci/citool.py suites {job_id}`")
        if job_id == "offline-rest":
            node_at = [n for n, s in enumerate(steps)
                       if str(s.get("uses", "")).startswith("actions/setup-node@")]
            suite_at = step_index("python3 ci/citool.py suites offline-rest")
            if not node_at or suite_at is None or node_at[0] > suite_at:
                add(f"{where}: Node {NODE_VERSION} is not installed before the suites run")
        if job_id == "consistency":
            u = step_index(UNITTEST)
            c = step_index("python3 ci/citool.py consistency")
            if u is None:
                add(f"{where}: no step running exactly `{UNITTEST}`")
            if c is None:
                add(f"{where}: no step running exactly `python3 ci/citool.py consistency`")
            if u is not None and c is not None and u > c:
                add(f"{where}: the unit tests must run before the consistency check")
        if job_id == "lint":
            check_lint(where, env, runs, step_index, add)

    listed = suites_job_ids(suites_text)
    called = set(suites_calls)
    if listed != called:
        add(f"the jobs running `citool.py suites` {sorted(called)} differ from "
            f"the job ids in ci/suites.txt {sorted(listed)}")
    return problems


def check_lint(where, env, runs, step_index, add):
    version = env.get("SHELLCHECK_VERSION")
    sha = env.get("SHELLCHECK_SHA256")
    if not (isinstance(version, str) and EXACT_VERSION_RE.match(version)):
        add(f"{where}: env SHELLCHECK_VERSION must be an exact version")
    if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
        add(f"{where}: env SHELLCHECK_SHA256 must be a SHA-256")
    lint_at = step_index("python3 ci/citool.py shellcheck")
    if lint_at is None:
        add(f"{where}: no step running exactly `python3 ci/citool.py shellcheck`")
    downloads = [(n, run) for n, run in runs if "curl" in run]
    if len(downloads) != 1:
        add(f"{where}: expected one shellcheck download step")
        return
    n, run = downloads[0]
    if lint_at is not None and n > lint_at:
        add(f"{where}: shellcheck runs before it is downloaded")
    if "${SHELLCHECK_VERSION}" not in run:
        add(f"{where}: the download does not read its version from SHELLCHECK_VERSION")
    check = re.search(r"\$\{SHELLCHECK_SHA256\}.*\|\s*sha256sum (?:-c|--check)\b", run)
    tar_m = re.search(r"(?m)^\s*tar\s", run)
    tar = tar_m.start() if tar_m else -1
    if not check:
        add(f"{where}: the shellcheck download is not checked against SHELLCHECK_SHA256")
    elif tar < 0 or tar < check.start():
        add(f"{where}: the shellcheck archive is unpacked before its checksum is checked")
    if "$GITHUB_PATH" not in run:
        add(f"{where}: the shellcheck binary is not put on PATH")


SESSION_RULE = (
    ("open a pull request with gh pr create", r"open a pull request with `gh pr create`"),
    ("wait for the ci checks", r"wait for the `ci` checks"),
    ("merge with gh pr merge", r"merge with `gh pr merge"),
    ("never pass --admin", r"never pass `--admin`"),
    ("never edit or delete the protection", r"never edit or delete the branch protection"),
    ("if a merge is refused, stop and report", r"if a merge is refused, stop and report"),
)


def normalized(text):
    return re.sub(r"\s+", " ", text)


def session_rule_problems(text):
    flat = normalized(text)
    return [f"CLAUDE.md lacks: {label}" for label, pattern in SESSION_RULE
            if not re.search(pattern, flat, re.I)]


# --------------------------------------------------------------------------
# Tests


class Workflow(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.suites = SUITES.read_text(encoding="utf-8")

    def sub(self, old, new, count=1):
        self.assertIn(old, self.text)
        return self.text.replace(old, new, count)

    def assertReported(self, text, needle, suites=None):
        found = workflow_problems(text, self.suites if suites is None else suites)
        self.assertTrue(any(needle in p for p in found),
                        f"no problem mentioning {needle!r}; got {found}")

    # The committed file

    def test_committed_workflow_has_no_problem(self):
        self.assertEqual(workflow_problems(self.text, self.suites), [])

    def test_unparseable_text_is_a_problem(self):
        self.assertReported(self.text + "jobs: [oops]\n", "cannot parse")
        self.assertReported(self.sub("    runs-on", "\trunn-on"), "cannot parse")
        self.assertReported(self.text + "  bogus\n", "cannot parse")
        self.assertReported(self.sub("\nconcurrency:", "\n\tconcurrency:"), "cannot parse")
        self.assertReported(self.sub("on: pull_request", "on: [pull_request, push]"), "cannot parse")

    # Triggers and top level

    def test_name_not_ci(self):
        self.assertReported(self.sub("name: ci\n", "name: CI\n"), "workflow name is not `ci`")

    def test_unknown_top_level_key(self):
        self.assertReported(self.sub("defaults:\n", "env:\n  X: y\n\ndefaults:\n"), "top-level key `env`")

    def test_concurrency_shape(self):
        self.assertReported(self.sub("  cancel-in-progress: true\n", "  cancel-in-progress: true\n  x: y\n"),
                            "concurrency must be")

    def test_push_trigger(self):
        self.assertReported(self.sub("on: pull_request", "on:\n  pull_request:\n  push:"), "trigger `push`")

    def test_pull_request_target_trigger(self):
        self.assertReported(self.sub("on: pull_request", "on: pull_request_target"), "`on` must be exactly")
        self.assertReported(self.sub("on: pull_request", "on:\n  pull_request_target:"),
                            "trigger `pull_request_target`")

    def test_paths_filter(self):
        self.assertReported(self.sub("on: pull_request", "on:\n  pull_request:\n    paths:\n      - 'skills/**'"),
                            "has filters")

    def test_permissions_wider_or_missing(self):
        self.assertReported(self.sub("  contents: read", "  contents: write"), "top-level permissions")
        self.assertReported(self.sub("  contents: read", "  contents: read\n  pull-requests: write"),
                            "top-level permissions")
        self.assertReported(self.sub("permissions:\n  contents: read\n", ""), "top-level permissions")

    def test_job_level_permissions(self):
        self.assertReported(self.sub("  lint:\n", "  lint:\n    permissions:\n      contents: read\n"),
                            "key `permissions` is not allowed")

    def test_default_shell_not_bash(self):
        self.assertReported(self.sub("    shell: bash", "    shell: sh"), "defaults.run.shell")

    # Jobs

    def test_fifth_job(self):
        extra = ("\n  extra:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 10\n    steps:\n"
                 "      - run: echo hi\n")
        self.assertReported(self.text + extra, "job `extra` is not one of the required checks")

    def test_missing_job(self):
        self.assertReported(self.text[:self.text.index("\n  lint:\n") + 1], "job `lint` is missing")

    def test_renamed_job(self):
        text = self.sub("\n  lint:\n", "\n  shellcheck:\n")
        self.assertReported(text, "job `shellcheck` is not one of the required checks")
        self.assertReported(text, "job `lint` is missing")

    def test_job_name(self):
        self.assertReported(self.sub("  lint:\n", "  lint:\n    name: Lint\n"), "key `name` is not allowed")

    def test_matrix(self):
        self.assertReported(self.sub("  lint:\n", "  lint:\n    strategy:\n      matrix:\n        x:\n          - 1\n"),
                            "key `strategy` is not allowed")

    def test_continue_on_error(self):
        self.assertReported(self.sub("  lint:\n", "  lint:\n    continue-on-error: true\n"),
                            "key `continue-on-error` is not allowed")
        self.assertReported(self.sub("      - name: Unit tests of ci/\n",
                                     "      - name: Unit tests of ci/\n        continue-on-error: true\n"),
                            "key `continue-on-error` is not allowed")

    def test_if(self):
        self.assertReported(self.sub("  lint:\n", "  lint:\n    if: false\n"), "key `if` is not allowed")
        self.assertReported(self.sub("      - name: Unit tests of ci/\n",
                                     "      - name: Unit tests of ci/\n        if: false\n"),
                            "key `if` is not allowed")

    def test_ubuntu_latest(self):
        self.assertReported(self.sub("runs-on: ubuntu-24.04", "runs-on: ubuntu-latest"), "runs-on must be")

    def test_no_timeout(self):
        self.assertReported(self.sub("    timeout-minutes: 15\n", ""), "timeout-minutes must be set")

    def test_timeout_under_ten(self):
        self.assertReported(self.sub("    timeout-minutes: 15\n", "    timeout-minutes: 5\n"),
                            "timeout-minutes must be set")

    def test_step_without_uses_or_run(self):
        self.assertReported(self.sub("        run: python3 ci/citool.py suites offline-gate\n", ""),
                            "needs exactly one of uses and run")

    def test_first_step_not_checkout(self):
        cut = ("      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n"
               "        with:\n          persist-credentials: false\n")
        self.assertReported(self.sub(cut, ""), "the first step is not actions/checkout")

    # Actions

    def test_docker_action(self):
        self.assertReported(self.sub("uses: actions/setup-node@", "uses: docker://node@"), "a docker action")

    def test_node_check_latest(self):
        self.assertReported(self.sub("node-version: 26.13.1\n", "node-version: 26.13.1\n          check-latest: true\n"),
                            "check-latest")

    def test_uses_at_tag_or_short_hash(self):
        full = "3d3c42e5aac5ba805825da76410c181273ba90b1"
        self.assertReported(self.sub(f"@{full} # v7.0.1", "@v7.0.1"), "full 40-character commit hash")
        self.assertReported(self.sub(f"@{full}", "@3d3c42e"), "full 40-character commit hash")

    def test_uses_without_tag_comment(self):
        self.assertReported(self.sub(" # v7.1.0", ""), "release tag")

    def test_checkout_without_persist_credentials_false(self):
        gate = self.text.index("\n  offline-gate:\n")
        cut = "        with:\n          persist-credentials: false\n"
        at = self.text.index(cut, gate)
        self.assertReported(self.text[:at] + self.text[at + len(cut):], "persist-credentials: false")
        self.assertReported(self.sub("persist-credentials: false", "persist-credentials: true"),
                            "persist-credentials: false")

    def test_offline_rest_without_full_history(self):
        self.assertReported(self.sub("          fetch-depth: 0\n", ""), "fetch-depth: 0")

    def test_other_jobs_stay_shallow(self):
        self.assertReported(self.sub("          persist-credentials: false\n",
                                     "          persist-credentials: false\n          fetch-depth: 0\n"),
                            "must stay shallow")

    def test_node_version_not_exact(self):
        for v in ("26", "26.x", "'lts/*'", "'>=26.13.1'", "26.13"):
            with self.subTest(v=v):
                self.assertReported(self.sub("node-version: 26.13.1", f"node-version: {v}"), "is not exact")
        self.assertReported(self.sub("node-version: 26.13.1", "node-version: 26.13.2"), "is not 26.13.1")

    def test_node_not_installed_before_the_suites(self):
        start = self.text.index("      - uses: actions/setup-node@")
        end = self.text.index("      - name: Tool versions", start)
        self.assertReported(self.text[:start] + self.text[end:], "is not installed before the suites run")

    # Secrets, run blocks

    def test_expression_in_run(self):
        self.assertReported(self.sub('echo "bash $BASH_VERSION"', 'echo "${{ github.event.pull_request.title }}"'),
                            "`${{` in a run block")

    def test_secrets_or_token_anywhere(self):
        self.assertReported(self.sub("    env:\n", "    env:\n      X: ${{ secrets.X }}\n"), "`secrets.`")
        self.assertReported(self.sub("    env:\n", "    env:\n      X: ${{ github.token }}\n"), "`github.token`")

    def test_accident_endings(self):
        cmd = "run: python3 ci/citool.py suites offline-gate"
        for ending in (" || true", " || :", " || echo failed", " || exit 0"):
            with self.subTest(ending=ending):
                block = f"run: |\n          python3 ci/citool.py suites offline-gate{ending}"
                self.assertReported(self.sub(cmd, block), "can pass by accident")
        self.assertReported(self.sub(cmd, "run: |\n          set +e\n          python3 ci/citool.py suites offline-gate"),
                            "can pass by accident")

    def test_command_substitution(self):
        self.assertReported(self.sub("          git --version", '          echo "git $(git --version)"'),
                            "command substitution")
        self.assertReported(self.sub("          git --version", '          echo "git `git --version`"'),
                            "command substitution")

    def test_docker_command(self):
        self.assertReported(self.sub("          git --version", "          docker info"), "docker command")

    # What each job runs

    def test_suites_jobs_run_their_own_suites(self):
        for job, other in (("offline-gate", "offline-rest"), ("offline-rest", "offline-gate")):
            with self.subTest(job=job):
                text = self.sub(f"run: python3 ci/citool.py suites {job}", f"run: python3 ci/citool.py suites {other}")
                self.assertReported(text, f"no step running exactly `python3 ci/citool.py suites {job}`")
                self.assertReported(text, "not its own suites")

    def test_suites_jobs_agree_with_suites_txt(self):
        renamed = self.suites.replace("offline-gate ", "offline-approval ")
        self.assertNotEqual(renamed, self.suites)
        self.assertReported(self.text, "differ from the job ids in ci/suites.txt", suites=renamed)
        self.assertReported(self.text, "differ from the job ids in ci/suites.txt",
                            suites=self.suites + "offline-extra tests/x/test-x.sh\n")

    def test_step_runs_exactly_its_command(self):
        cmd = "run: python3 ci/citool.py suites offline-gate"
        self.assertReported(self.sub(cmd, cmd + " --extra"),
                            "no step running exactly `python3 ci/citool.py suites offline-gate`")

    def test_consistency_job_commands(self):
        self.assertReported(self.sub(f"run: {UNITTEST}", "run: python3 -m unittest discover -s ci"),
                            "no step running exactly `python3 -m unittest")
        self.assertReported(self.sub("run: python3 ci/citool.py consistency", "run: echo skipped"),
                            "no step running exactly `python3 ci/citool.py consistency`")

    def test_consistency_unit_tests_run_first(self):
        unit = f"        run: {UNITTEST}\n"
        cons = "        run: python3 ci/citool.py consistency\n"
        swapped = self.sub(unit, "@@").replace(cons, unit).replace("@@", cons)
        self.assertReported(swapped, "the unit tests must run before the consistency check")

    def test_shellcheck_step_before_download(self):
        dl = self.text.index("      - name: Install shellcheck")
        sc = self.text.index("      - name: shellcheck -S warning")
        moved = self.text[:dl] + self.text[sc:] + self.text[dl:sc]
        self.assertReported(moved, "shellcheck runs before it is downloaded")

    def test_shellcheck_version_and_path(self):
        self.assertReported(self.sub("SHELLCHECK_VERSION: 0.11.0", "SHELLCHECK_VERSION: latest"),
                            "SHELLCHECK_VERSION must be an exact version")
        self.assertReported(self.sub(' >> "$GITHUB_PATH"', ""), "not put on PATH")

    def test_shellcheck_download_without_checksum(self):
        line = '          echo "${SHELLCHECK_SHA256}  $RUNNER_TEMP/$archive" | sha256sum --check --strict -\n'
        self.assertReported(self.sub(line, ""), "not checked against SHELLCHECK_SHA256")
        self.assertReported(self.sub("      SHELLCHECK_SHA256: 8c3be", "      SHELLCHECK_SHA256: zz3be"),
                            "SHELLCHECK_SHA256 must be a SHA-256")
        tar = '          tar -xJf "$RUNNER_TEMP/$archive" -C "$RUNNER_TEMP"\n'
        self.assertReported(self.sub(line, "").replace(tar, tar + line), "unpacked before its checksum")

    def test_shellcheck_version_from_one_place(self):
        self.assertReported(self.sub("${SHELLCHECK_VERSION}", "0.11.0", count=-1),
                            "does not read its version from SHELLCHECK_VERSION")
        self.assertReported(self.sub("run: python3 ci/citool.py shellcheck", "run: shellcheck hooks/session-start"),
                            "no step running exactly `python3 ci/citool.py shellcheck`")

    def test_header_without_job_id_sentence(self):
        start = self.text.index("# The job ids below")
        end = self.text.index("# every pull request waits")
        self.assertReported(self.text[:start] + self.text[end:], "lacks the job-id sentence")


class SessionRule(unittest.TestCase):
    def setUp(self):
        self.text = normalized(CLAUDE_MD.read_text(encoding="utf-8"))

    def test_committed_claude_md_has_every_element(self):
        self.assertEqual(session_rule_problems(self.text), [])

    def test_each_element_removed_is_reported(self):
        elements = (
            ("open a pull request with gh pr create", "open a pull request with `gh pr create`"),
            ("wait for the ci checks", "wait for the `ci` checks"),
            ("merge with gh pr merge", "merge with `gh pr merge"),
            ("never pass --admin", "Never pass `--admin`"),
            ("never edit or delete the protection", "never edit or delete the branch protection"),
            ("if a merge is refused, stop and report", "If a merge is refused, stop and report"),
        )
        for label, phrase in elements:
            with self.subTest(element=label):
                self.assertIn(phrase, self.text)
                cut = self.text.replace(phrase, "")
                self.assertEqual(session_rule_problems(cut), [f"CLAUDE.md lacks: {label}"])


if __name__ == "__main__":
    unittest.main()
