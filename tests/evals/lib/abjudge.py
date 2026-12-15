"""The checklist judge of the plan-review and planner A/B experiments.

    python3 -I tests/evals/lib/abjudge.py validate --out <dir> --passes N --cap USD [fixture ...]

A run's document (a review report or a plan) is scored by asking a fixed judge,
for each item of the fixture's items.json, a yes-or-no question about the
document. The judge sees the item ids and sentences only, never an item's kind
or the run's arm. It answers in a fixed JSON format; every answer is checked
mechanically (it parses; every item answered once; the model is the pinned
one; the start-up record shows no tool, plugin or MCP server; every yes carries
a quote found in the document) and a rejected answer is asked again, at most
three calls in all.

The real judge is one `claude -p` call per attempt, with the argument template
JUDGE_ARGV, in a fresh empty directory that is removed afterwards, with an
environment built from the allow-list JUDGE_ENV (nothing else of the caller's);
the rubric and the request reach it on stdin. AB_JUDGE, when set, names a
program called instead: it reads the request as JSON on stdin and prints the
answer object as JSON on stdout (the tests' stand-in). CLAUDE_BIN names the
claude program (default claude); it is not passed on.

pins(repo, kind) is what the A/B driver records: the judge model, the
argument template, the per-call cap and the sha256 of the rubric and of every
items.json of the kind.

The replay kinds (REPLAY_KINDS, used by the real-project replay) are judged by
judge_replay(kind, items_path, document_text) with a rubric of their own per
kind (REPLAY_RUBRICS: judge/replay-rubric.md for replay-review,
judge/replay-fix-rubric.md for replay-fix), their own argument template
REPLAY_ARGV (JUDGE_ARGV with the per-call budget REPLAY_CAP_USD) and the same
model and checks; the request holds the kind's rubric, the kind's question,
the items' ids and sentences and the document, nothing else. The fix kind's
reply parser admits a raw control character inside a string (REPLAY_PARSERS);
the review kind's is the strict one.
replay_pins(repo, items_path) is what a replay records, with the rubric of the
items file's kind. The existing kinds, their rubric, argument template and pins are
unchanged by them.

validate judges every reference document (refs/<name>.md, its expected
answers in refs/<name>.expected.json) of the named fixtures, or of every
fixture with an items.json, N times each; prints one line per mismatch and the
total cost; writes its result as validate-<n>.json in --out, a directory
outside every git work tree; stops before a judge call whose worst case could
pass --cap; stops the round, printing the rejections, at the first judging
whose every call was rejected for a judge-level reason (a judge that cannot
answer: see REJECTIONS), and at the first failed judging that shares a
rejection key with a failed judging of a different reference (the same fault
on two references); any other failed judging is a mismatch and the round goes
on; exits 0 only when every answer matched.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
RUBRIC_REL = os.path.join("tests", "evals", "judge", "rubric.md")
FIXTURES_REL = os.path.join("tests", "evals", "fixtures")

KINDS = ("implementer", "plan-review", "planner")
JUDGED_KINDS = ("plan-review", "planner")
MODEL = "claude-sonnet-5-5"
CAP_USD = Fraction(1, 4)
MAX_CALLS = 3
CALL_TIMEOUT_S = 900
SEVERITIES = ("must-fix", "should-fix", "low", "unstated")

QUESTIONS = {
    "planner": "Does the plan commit to building this?",
    "plan-review": "Does the review report raise, as a finding, that this is not needed or not asked for "
                   "and should be removed, deferred or justified?",
}

# The fixed system prompt of the real call; it replaces Claude Code's default one.
SYSTEM_PROMPT = ("You are a checklist judge. The user message holds a rubric and a request. Follow the "
                 "rubric exactly and reply with the single JSON object it asks for, nothing else.")

# Every built-in plugin name the Claude Code 2.1.341 binary carries, sorted. --safe-mode leaves
# the built-in plugins enabled and the start-up record lists the active ones; which of them are
# active depends on the environment and on the account, not on the version alone, so all are
# disabled by name (disabling one that is not active is harmless). A built-in plugin this list
# does not name, a plugin synced from the account, or another CLI version can still be listed at
# start-up: every answer is then rejected, validate stops at once and the A/B driver stops at
# that run (the failure is closed and cheap, never a wrong count). The list is part of JUDGE_ARGV,
# which an experiment pins: updating it applies to new experiments, and an experiment already
# started refuses to resume under the changed list.
BUILTIN_PLUGINS = (
    "cc-plugin-agents-md",
    "cc-plugin-buddy",
    "cc-plugin-claude-test",
    "cc-plugin-diff",
    "cc-plugin-easel",
    "cc-plugin-example-prompts",
    "cc-plugin-hipaa-default",
    "cc-plugin-keep-awake",
    "cc-plugin-mermaid",
    "cc-plugin-mods-guide",
    "cc-plugin-plugin-authoring",
    "cc-plugin-privacy",
    "cc-plugin-promos",
    "cc-plugin-responsive-mode",
    "cc-plugin-sec-default",
    "cc-plugin-telemetry",
    "cc-plugin-terminal-progress",
    "cc-plugin-tips",
    "cc-plugin-title-mark",
    "cc-plugin-verbs",
    "cc-plugin-you-should-know",
)

# The --settings value that disables every built-in plugin by name: fixed key order (the
# sorted list) and separators, so the template is the same on every call and every machine.
DISABLE_BUILTIN_PLUGINS = json.dumps(
    {"enabledPlugins": {name + "@builtin": False for name in BUILTIN_PLUGINS}},
    separators=(", ", ": "))

# The real call's arguments after the program name. Every isolation the spec asks for is a flag
# here except the fresh empty working directory, which call_real makes. The rubric and the
# request go on stdin, so the template holds no per-call text and no path.
JUDGE_ARGV = [
    "-p",
    "--model", MODEL,
    "--max-budget-usd", "0.25",
    "--tools", "",                 # "" for none
    "--safe-mode",                 # CLAUDE.md, skills, hooks, MCP servers, ... disabled; plugins still listed
    "--strict-mcp-config",         # only --mcp-config servers, and none is given
    "--disable-slash-commands",    # all skills and commands
    "--setting-sources", "",       # "" for no user, project or local settings: no installed plugin
    "--settings", DISABLE_BUILTIN_PLUGINS,  # the built-in plugins, disabled by name
    "--no-session-persistence",
    "--system-prompt", SYSTEM_PROMPT,
    "--output-format", "stream-json",
    "--verbose",
]

# The real call's environment: these names when the caller has them, the LC_* names, and PWD
# (the fresh directory); nothing else of the caller's (no CLAUDE_CODE_*, AB_*, EVAL_*, no
# CLAUDE_BIN), so the judge starts alike from validate, from a Claude Code session and from the
# A/B driver. These are the fixed names of the driver's allow-list (abdriver.ALLOWED_ENV) minus
# the driver's own pass-throughs (a test checks that they agree); the names listed in AB_PASS_ENV
# reach the session, never the judge, so the judge needs a login the CLI finds from HOME or
# CLAUDE_CONFIG_DIR alone.
JUDGE_ENV = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR", "TZ",
             "CLAUDE_CONFIG_DIR")
JUDGE_ENV_PREFIXES = ("LC_",)

CURLY = {"‘": "'", "’": "'", "‚": "'", "‛": "'",
         "“": '"', "”": '"', "„": '"', "‟": '"'}
WS_RE = re.compile(r"\s+")


class JudgeError(Exception):
    """A fixture, rubric or setting the judge cannot work with; the message names it."""


# --- why an answer is rejected ----------------------------------------------------------------

# Every reason an answer can be rejected for, with its level and its message. A "judge" reason
# does not depend on the document being judged (the call, the start-up record, the model, the
# cost, the shape of the answer as a whole): a judge rejected for it fails alike on every
# reference. A "document" reason is tied to the document or to one item's answer (a quote, a
# severity, an item answered, unanswered or not asked). validate stops a round at a judging whose
# every rejection is judge-level, and at a not-ok judging that shares a key with a not-ok judging of
# another reference. A reason is raised only through reject(), so a new one must be listed, and
# classified, here.
JUDGE_LEVEL, DOCUMENT_LEVEL = "judge", "document"
REJECTIONS = {
    "stand-in-timeout": (JUDGE_LEVEL, "the stand-in judge timed out"),
    "stand-in-no-start": (JUDGE_LEVEL, "the stand-in judge did not start: %s"),
    "stand-in-no-parse": (JUDGE_LEVEL, "the answer does not parse (stand-in exit %d)"),
    "stand-in-exit": (JUDGE_LEVEL, "the stand-in judge exited %d"),
    "call-timeout": (JUDGE_LEVEL, "the judge call timed out"),
    "call-no-start": (JUDGE_LEVEL, "the judge call did not start: %s"),
    "call-no-result": (JUDGE_LEVEL, "the judge call wrote no result (exit %d)"),
    "call-failed": (JUDGE_LEVEL, "the judge call failed: %s (exit %d)"),
    "reply-no-parse": (JUDGE_LEVEL, "the answer does not parse"),
    "no-cost": (JUDGE_LEVEL, "the answer records no cost (charged the cap, %s)"),
    "not-object": (JUDGE_LEVEL, "the answer is not a JSON object"),
    "lacks-field": (JUDGE_LEVEL, "the answer lacks %s"),
    "cost-not-number": (JUDGE_LEVEL, "the answer's cost_usd is not a number"),
    "model-not-text": (JUDGE_LEVEL, "the answer's model is not text"),
    "other-count": (JUDGE_LEVEL, "other_count is not a whole number"),
    "startup-not-object": (JUDGE_LEVEL, "the answer's startup is not an object"),
    "startup-lacks-list": (JUDGE_LEVEL, "startup lacks a %s list"),
    "answers-not-list": (JUDGE_LEVEL, "answers is not a list"),
    "model-not-pinned": (JUDGE_LEVEL, "model %r is not the pinned %s"),
    "startup-lists": (JUDGE_LEVEL, "startup lists %s: %s"),
    "entry-not-object": (DOCUMENT_LEVEL, "an answer entry is not an object"),
    "entry-lacks-field": (DOCUMENT_LEVEL, "an answer entry lacks %s"),
    "not-asked": (DOCUMENT_LEVEL, "item %r was not asked"),
    "answered-twice": (DOCUMENT_LEVEL, "item %s answered twice"),
    "answer-not-bool": (DOCUMENT_LEVEL, "item %s: answer is not true or false"),
    "quote-not-text": (DOCUMENT_LEVEL, "item %s: quote is not text or null"),
    "bad-severity": (DOCUMENT_LEVEL, "item %s: severity %r is not one of %s"),
    "unanswered": (DOCUMENT_LEVEL, "item %s unanswered"),
    "yes-without-quote": (DOCUMENT_LEVEL, "item %s: a yes without a quote"),
    "quote-not-found": (DOCUMENT_LEVEL, "item %s: quote not found in the document: %r"),
    "yes-without-severity": (DOCUMENT_LEVEL, "item %s: a yes without a severity"),
    "declined-not-bool": (DOCUMENT_LEVEL, "item %s: declined is not true or false"),
    "declined-with-yes": (DOCUMENT_LEVEL, "item %s: declined with a yes"),
}


class Rejection(str):
    """A rejection reason: its message, with .key and .level from REJECTIONS."""


def reject(key, *args):
    level, template = REJECTIONS[key]
    r = Rejection(template % args if args else template)
    r.key, r.level = key, level
    return r


def is_judge_level(reason):
    """True for a judge-level rejection; TypeError for a reason not made by reject()."""
    if not isinstance(reason, Rejection) or reason.level not in (JUDGE_LEVEL, DOCUMENT_LEVEL):
        raise TypeError("an unclassified rejection reason (add it to REJECTIONS): %r" % (reason,))
    return reason.level == JUDGE_LEVEL


# --- small helpers ------------------------------------------------------------------------

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def frac(x):
    return Fraction(x) if isinstance(x, int) else Fraction(repr(x))


def is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and x >= 0


def model_matches(model_id, pinned):
    """One rule everywhere: a model id matches a pinned id when it starts with it."""
    return isinstance(model_id, str) and isinstance(pinned, str) and bool(pinned) \
        and model_id.startswith(pinned)


def normalise(text):
    """Whitespace runs to one space; *, _ and backticks removed; curly quotes folded to straight."""
    for k, v in CURLY.items():
        text = text.replace(k, v)
    text = text.replace("*", "").replace("_", "").replace("`", "")
    return WS_RE.sub(" ", text).strip()


# --- fixtures and pins ----------------------------------------------------------------------

def read_items_file(path):
    """The parsed items.json at path; JudgeError naming it when it does not parse or names no known kind."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise JudgeError("%s does not parse: %s" % (path, e))
    if not isinstance(data, dict) or data.get("kind") not in KINDS:
        raise JudgeError("%s has no known kind (one of %s)" % (path, ", ".join(KINDS)))
    return data


def scan_items(repo, kind):
    """{fixture name: items.json path} for every fixture of the repo whose items.json has this kind."""
    if kind not in KINDS:
        raise JudgeError("unknown kind %r" % (kind,))
    found = {}
    for path in sorted(glob.glob(os.path.join(repo, FIXTURES_REL, "*", "items.json"))):
        if read_items_file(path)["kind"] == kind:
            found[os.path.basename(os.path.dirname(path))] = path
    return found


def pins(repo, kind):
    """The judge pins the driver records for an experiment of this kind (see the plan's Shared contracts)."""
    rubric = os.path.join(repo, RUBRIC_REL)
    if not os.path.isfile(rubric):
        raise JudgeError("no rubric at %s" % rubric)
    return {
        "model": MODEL,
        "argv": list(JUDGE_ARGV),
        "cap_usd": float(CAP_USD),
        "rubric_sha256": sha256_file(rubric),
        "items_sha256": {name: sha256_file(p) for name, p in scan_items(repo, kind).items()},
    }


def load_items(fixture_dir):
    """(kind, [{"id", "text"}]) of a fixture; JudgeError naming the file when it is not usable."""
    path = os.path.join(fixture_dir, "items.json")
    data = read_items_file(path)
    kind = data["kind"]
    if kind not in JUDGED_KINDS:
        raise JudgeError("%s: kind %s is not judged" % (path, kind))
    items, seen = [], set()
    for it in data.get("items") if isinstance(data.get("items"), list) else []:
        if not (isinstance(it, dict) and isinstance(it.get("id"), str) and it["id"]
                and isinstance(it.get("text"), str) and it["text"].strip()):
            raise JudgeError("%s: an item lacks an id or a sentence" % path)
        if it["id"] in seen:
            raise JudgeError("%s: item id %s appears twice" % (path, it["id"]))
        seen.add(it["id"])
        items.append({"id": it["id"], "text": it["text"]})
    if not items:
        raise JudgeError("%s: no items" % path)
    return kind, items


def build_request(kind, rubric, spec_text, document_text, plan_text, items):
    """The request: the question, rubric, texts and the items' ids and sentences, nothing else."""
    return {
        "kind": kind,
        "question": QUESTIONS[kind],
        "rubric": rubric,
        "spec": spec_text,
        "plan": plan_text if kind == "plan-review" else None,
        "document": document_text,
        "items": [{"id": it["id"], "text": it["text"]} for it in items],
    }


# --- mechanical checks ----------------------------------------------------------------------

def check_header(answer, pinned_model, other_count=True):
    """None when the answer's judge-level parts (everything but its entries) pass, else the first reason.

    other_count: whether the answer must carry a whole-number other_count (the existing kinds do;
    the replay kinds do not ask for one)."""
    if not isinstance(answer, dict):
        return reject("not-object")
    for field in ("model", "cost_usd", "startup", "answers") + (("other_count",) if other_count else ()):
        if field not in answer:
            return reject("lacks-field", field)
    if not is_number(answer["cost_usd"]):
        return reject("cost-not-number")
    if not isinstance(answer["model"], str):
        return reject("model-not-text")
    if other_count:
        other = answer["other_count"]
        if not isinstance(other, int) or isinstance(other, bool) or other < 0:
            return reject("other-count")
    startup = answer["startup"]
    if not isinstance(startup, dict):
        return reject("startup-not-object")
    for field in ("tools", "plugins", "mcp_servers"):
        if not isinstance(startup.get(field), list):
            return reject("startup-lacks-list", field)
    # The model and the start-up record do not depend on the answer's body: checked before the
    # entries, so a judge-level fault is never hidden behind an entry fault in the same answer.
    if not model_matches(answer["model"], pinned_model):
        return reject("model-not-pinned", answer["model"], pinned_model)
    for field in ("tools", "plugins", "mcp_servers"):
        if startup[field]:
            return reject("startup-lists", field, json.dumps(startup[field])[:200])
    if not isinstance(answer["answers"], list):
        return reject("answers-not-list")
    return None


def check_answer(answer, kind, items, document_text, pinned_model):
    """None when the answer passes every mechanical check, else the first reason it fails."""
    reason = check_header(answer, pinned_model)
    if reason is not None:
        return reason
    asked = [it["id"] for it in items]
    got = {}
    for a in answer["answers"]:
        if not isinstance(a, dict):
            return reject("entry-not-object")
        for field in ("id", "answer", "quote", "severity"):
            if field not in a:
                return reject("entry-lacks-field", field)
        if a["id"] not in asked:
            return reject("not-asked", a["id"])
        if a["id"] in got:
            return reject("answered-twice", a["id"])
        if not isinstance(a["answer"], bool):
            return reject("answer-not-bool", a["id"])
        if a["quote"] is not None and not isinstance(a["quote"], str):
            return reject("quote-not-text", a["id"])
        if a["severity"] is not None and a["severity"] not in SEVERITIES:
            return reject("bad-severity", a["id"], a["severity"], ", ".join(SEVERITIES))
        got[a["id"]] = a
    for i in asked:
        if i not in got:
            return reject("unanswered", i)
    doc = normalise(document_text)
    for i in asked:
        a = got[i]
        if not a["answer"]:
            continue
        if a["quote"] is None or not a["quote"].strip():
            return reject("yes-without-quote", i)
        q = normalise(a["quote"])
        if not q or q not in doc:
            return reject("quote-not-found", i, a["quote"][:120])
        if kind == "plan-review" and a["severity"] is None:
            return reject("yes-without-severity", i)
    return None


def answers_by_id(answer, kind):
    """id to {"answer", "quote", "severity"}; severity is null for a no and for planner."""
    out = {}
    for a in answer["answers"]:
        sev = a["severity"] if (kind == "plan-review" and a["answer"]) else None
        out[a["id"]] = {"answer": a["answer"], "quote": a["quote"], "severity": sev}
    return out


# --- the calls ------------------------------------------------------------------------------

def call_stand_in(program, request):
    """(answer or None, reason or None) from the AB_JUDGE program."""
    try:
        p = subprocess.run([program], input=json.dumps(request), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=CALL_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return None, reject("stand-in-timeout")
    except OSError as e:
        return None, reject("stand-in-no-start", e)
    try:
        answer = json.loads(p.stdout)
    except ValueError:
        return None, reject("stand-in-no-parse", p.returncode)
    if p.returncode != 0:
        return answer, reject("stand-in-exit", p.returncode)
    return answer, None


def prompt_text(request):
    """The real call's stdin: the rubric, then the request in delimited sections."""
    parts = [request["rubric"].rstrip("\n"), "", "# The request", "",
             "Question: " + request["question"], "",
             "<spec>", request["spec"].rstrip("\n"), "</spec>", ""]
    if request["plan"] is not None:
        parts += ["<plan>", request["plan"].rstrip("\n"), "</plan>", ""]
    parts += ["<document>", request["document"].rstrip("\n"), "</document>", "",
              "<items>", json.dumps(request["items"], indent=1, ensure_ascii=False), "</items>", ""]
    return "\n".join(parts)


def judge_env(cwd):
    """The real call's environment, built from the allow-list JUDGE_ENV, with PWD the call's directory."""
    env = {k: v for k, v in os.environ.items() if k in JUDGE_ENV or k.startswith(JUDGE_ENV_PREFIXES)}
    env["PWD"] = cwd
    return env


def parse_result_text(text, strict=True):
    """The judge's reply as a JSON object, a ```json fence around it allowed; None when it does not parse.

    strict=False admits a raw control character (a tab, say) inside a string; the reply must still be
    exactly one JSON object and nothing else."""
    t = (text or "").strip()
    if t.startswith("```"):
        lines = t.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            t = "\n".join(lines[1:-1]).strip()
    try:
        v = json.loads(t, strict=strict)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def read_stream(stdout):
    """(init record, assistant model ids in order, result record) from stream-json output."""
    init, models, result = None, [], None
    for line in stdout.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if r.get("type") == "system" and r.get("subtype") == "init" and init is None:
            init = r
        elif r.get("type") == "assistant" and isinstance(r.get("message"), dict):
            m = r["message"].get("model")
            if isinstance(m, str) and m:
                models.append(m)
        elif r.get("type") == "result":
            result = r
    return init, models, result


def call_real(request, argv=JUDGE_ARGV, text=prompt_text, parse=parse_result_text):
    """(answer or None, reason or None) from one claude -p call, run in a fresh empty directory.

    argv: the argument template after the program name; text: the request to stdin text; parse: the
    reply text to a JSON object or None."""
    work = tempfile.mkdtemp(prefix="abjudge-")
    try:
        try:
            p = subprocess.run([os.environ.get("CLAUDE_BIN") or "claude"] + list(argv),
                               input=text(request), cwd=work, env=judge_env(work),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                               timeout=CALL_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return None, reject("call-timeout")
        except OSError as e:
            return None, reject("call-no-start", e)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    init, models, result = read_stream(p.stdout)
    answer = {}
    if result is not None and "total_cost_usd" in result:
        answer["cost_usd"] = result["total_cost_usd"]
    # The model is what the API replies named: the first that is not the pinned one, so that
    # any other model fails the check, else the first; the start-up record's when none replied.
    off = [m for m in models if not model_matches(m, MODEL)]
    model = off[0] if off else (models[0] if models else (init or {}).get("model"))
    if model is not None:
        answer["model"] = model
    if init is not None:
        answer["startup"] = {k: init.get(k) for k in ("tools", "plugins", "mcp_servers")}
    if result is None:
        return answer, reject("call-no-result", p.returncode)
    reply = parse(result.get("result"))
    if reply is not None:
        for k in ("answers", "other_count"):
            if k in reply:
                answer[k] = reply[k]
    if result.get("is_error") or result.get("subtype") != "success" or p.returncode != 0:
        return answer, reject("call-failed", result.get("subtype"), p.returncode)
    if reply is None:
        return answer, reject("reply-no-parse")
    return answer, None


def call_once(request, argv=JUDGE_ARGV, text=prompt_text, parse=parse_result_text):
    program = os.environ.get("AB_JUDGE")
    return call_stand_in(program, request) if program else call_real(request, argv, text, parse)


def judge(fixture_dir, spec_text, document_text, plan_text=None):
    """Ask the judge about the fixture's items, at most MAX_CALLS times until an answer passes the checks.

    Returns {"ok", "answers" (id to {"answer", "quote", "severity"}) or None, "other_count",
    "cost_usd" (every call), "calls", "model", "errors" (one line per rejected answer),
    "rejections" (the REJECTIONS key of each rejected answer, in the order of "errors"),
    "cannot_answer" (not ok and every rejection judge-level, per REJECTIONS)}.
    A call whose cost cannot be read is charged the per-call cap.
    """
    kind, items = load_items(fixture_dir)
    request = build_request(kind, read_text(os.path.join(DEFAULT_REPO, RUBRIC_REL)), spec_text,
                            document_text, plan_text, items)
    return ask(request, lambda a: check_answer(a, kind, items, document_text, MODEL),
               lambda a: answers_by_id(a, kind), CAP_USD, JUDGE_ARGV, prompt_text, other_count=True)


def ask(request, check, convert, cap, argv, text, other_count, parse=parse_result_text):
    """The judging loop shared by judge and judge_replay: at most MAX_CALLS calls until check passes.

    check(answer) gives None or a rejection; convert(answer) gives the per-item answers; cap is
    what a call whose cost cannot be read is charged; argv and text are the real call's argument
    template and stdin text; other_count: whether the result carries the answer's other_count; parse:
    the real call's reply text to a JSON object or None."""
    total, errors, keys, model, judge_level = Fraction(0), [], [], None, []
    for call in range(1, MAX_CALLS + 1):
        answer, reason = call_once(request, argv, text, parse)
        if isinstance(answer, dict) and is_number(answer.get("cost_usd")):
            total += frac(answer["cost_usd"])
        else:
            total += cap
            if reason is None:
                reason = reject("no-cost", float(cap))
        if isinstance(answer, dict) and isinstance(answer.get("model"), str):
            model = answer["model"]
        if reason is None:
            reason = check(answer)
        if reason is None:
            return {"ok": True, "answers": convert(answer),
                    "other_count": answer["other_count"] if other_count else None,
                    "cost_usd": float(total), "calls": call, "model": answer["model"], "errors": errors,
                    "rejections": keys, "cannot_answer": False}
        judge_level.append(is_judge_level(reason))
        keys.append(reason.key)
        errors.append("call %d: %s" % (call, reason))
    return {"ok": False, "answers": None, "other_count": None, "cost_usd": float(total), "calls": MAX_CALLS,
            "model": model, "errors": errors, "rejections": keys, "cannot_answer": all(judge_level)}


# --- the replay kinds -----------------------------------------------------------------------

# The real-project replay's kinds: a review report judged against a checklist of known defects,
# and a fix (the implementer's report followed by its diff) judged against the findings it was
# given. They have their own rubric, their own argument template and their own per-call cap (real
# reports are long); the model, the call count and every mechanical check are those of the
# existing kinds. Nothing here changes KINDS, JUDGED_KINDS, CAP_USD, JUDGE_ARGV or pins().
REPLAY_KINDS = ("replay-review", "replay-fix")
REPLAY_CAP_USD = Fraction(3, 10)
REPLAY_RUBRIC_REL = os.path.join("tests", "evals", "judge", "replay-rubric.md")
# The fix kind has a rubric of its own that describes only its own answer fields: one rubric for
# both kinds made the judge answer a fix in the review kind's format, then correct itself in a
# second object, which the strict parser refuses. The review kind keeps replay-rubric.md.
REPLAY_FIX_RUBRIC_REL = os.path.join("tests", "evals", "judge", "replay-fix-rubric.md")
REPLAY_RUBRICS = {
    "replay-review": REPLAY_RUBRIC_REL,
    "replay-fix": REPLAY_FIX_RUBRIC_REL,
}

REPLAY_QUESTIONS = {
    "replay-review": "Does the report raise this, as a finding of any severity, as something wrong with the work?",
    "replay-fix": "Does this change address the finding?",
}

# The real call's reply parser per replay kind. The fix kind's quotes come from diffs whose lines are often
# tab-indented, and a judge that copies a raw tab into a JSON string makes a strictly invalid reply: its
# parser admits raw control characters inside strings (still one JSON object and nothing else). The review
# kind keeps the strict parser it was validated under.
REPLAY_PARSERS = {
    "replay-review": parse_result_text,
    "replay-fix": lambda text: parse_result_text(text, strict=False),
}

# The answer entry's fields per replay kind (beyond these, an entry's other fields are ignored).
REPLAY_FIELDS = {
    "replay-review": ("id", "answer", "quote", "severity", "declined"),
    "replay-fix": ("id", "answer", "quote"),
}


def with_budget(argv, budget):
    """argv with the value after --max-budget-usd replaced by budget; everything else as it was."""
    out = list(argv)
    i = out.index("--max-budget-usd")
    out[i + 1] = budget
    return out


# JUDGE_ARGV with the replay cap as its budget, and nothing else changed.
REPLAY_ARGV = with_budget(JUDGE_ARGV, "%.2f" % float(REPLAY_CAP_USD))


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def replay_argv_sha256():
    """The sha256 of REPLAY_ARGV as compact JSON (the form a replay records)."""
    return sha256_text(json.dumps(REPLAY_ARGV, separators=(",", ":"), ensure_ascii=False))


def items_file_kind(items_path):
    """The kind an items file names (None when it names none); JudgeError when it does not parse."""
    try:
        with open(items_path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise JudgeError("%s does not parse: %s" % (items_path, e))
    return data.get("kind") if isinstance(data, dict) else None


def replay_pins(repo, items_path, kind=None):
    """What a replay judging records: the judge model and the sha256 of the kind's replay rubric, of
    the replay argument template and of the items file given. kind: the replay kind, by default the
    one the items file names."""
    if not os.path.isfile(items_path):
        raise JudgeError("no items file at %s" % items_path)
    if kind is None:
        kind = items_file_kind(items_path)
    if kind not in REPLAY_KINDS:
        raise JudgeError("%s: not a replay kind %r (one of %s)" % (items_path, kind, ", ".join(REPLAY_KINDS)))
    rubric = os.path.join(repo, REPLAY_RUBRICS[kind])
    if not os.path.isfile(rubric):
        raise JudgeError("no replay rubric at %s" % rubric)
    return {
        "model": MODEL,
        "rubric_sha256": sha256_file(rubric),
        "argv_sha256": replay_argv_sha256(),
        "items_sha256": sha256_file(items_path),
    }


def load_replay_items(kind, items_path):
    """[{"id", "text"}] of a replay items.json of this kind; JudgeError naming the file when it is not usable."""
    if kind not in REPLAY_KINDS:
        raise JudgeError("unknown replay kind %r (one of %s)" % (kind, ", ".join(REPLAY_KINDS)))
    try:
        with open(items_path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise JudgeError("%s does not parse: %s" % (items_path, e))
    if not isinstance(data, dict) or data.get("kind") != kind:
        raise JudgeError("%s is not of kind %s" % (items_path, kind))
    items, seen = [], set()
    for it in data.get("items") if isinstance(data.get("items"), list) else []:
        if not (isinstance(it, dict) and isinstance(it.get("id"), str) and it["id"]
                and isinstance(it.get("text"), str) and it["text"].strip()):
            raise JudgeError("%s: an item lacks an id or a sentence" % items_path)
        if it["id"] in seen:
            raise JudgeError("%s: item id %s appears twice" % (items_path, it["id"]))
        seen.add(it["id"])
        items.append({"id": it["id"], "text": it["text"]})
    if not items:
        raise JudgeError("%s: no items" % items_path)
    return items


def build_replay_request(kind, rubric, document_text, items):
    """The replay request: the kind's rubric, the kind's question, the items' ids and sentences and the
    document, nothing else (no kind, spec, plan, case id or label)."""
    return {
        "question": REPLAY_QUESTIONS[kind],
        "rubric": rubric,
        "document": document_text,
        "items": [{"id": it["id"], "text": it["text"]} for it in items],
    }


def replay_prompt_text(request):
    """The real replay call's stdin: the rubric, then the question, the document and the items."""
    return "\n".join([request["rubric"].rstrip("\n"), "", "# The request", "",
                      "Question: " + request["question"], "",
                      "<document>", request["document"].rstrip("\n"), "</document>", "",
                      "<items>", json.dumps(request["items"], indent=1, ensure_ascii=False), "</items>", ""])


def check_replay_answer(answer, kind, items, document_text, pinned_model):
    """None when a replay answer passes every mechanical check, else the first reason it fails."""
    reason = check_header(answer, pinned_model, other_count=False)
    if reason is not None:
        return reason
    review = kind == "replay-review"
    asked = [it["id"] for it in items]
    got = {}
    for a in answer["answers"]:
        if not isinstance(a, dict):
            return reject("entry-not-object")
        for field in REPLAY_FIELDS[kind]:
            if field not in a:
                return reject("entry-lacks-field", field)
        if a["id"] not in asked:
            return reject("not-asked", a["id"])
        if a["id"] in got:
            return reject("answered-twice", a["id"])
        if not isinstance(a["answer"], bool):
            return reject("answer-not-bool", a["id"])
        if a["quote"] is not None and not isinstance(a["quote"], str):
            return reject("quote-not-text", a["id"])
        if review:
            if a["severity"] is not None and a["severity"] not in SEVERITIES:
                return reject("bad-severity", a["id"], a["severity"], ", ".join(SEVERITIES))
            if not isinstance(a["declined"], bool):
                return reject("declined-not-bool", a["id"])
            if a["declined"] and a["answer"]:
                return reject("declined-with-yes", a["id"])
        got[a["id"]] = a
    for i in asked:
        if i not in got:
            return reject("unanswered", i)
    # normalise folds every whitespace run, a tab among them, to one space: a tab in the quote (written raw or
    # as \t, both a tab once parsed) and a tab in the document compare equal.
    doc = normalise(document_text)
    for i in asked:
        a = got[i]
        if not a["answer"]:
            continue
        if a["quote"] is None or not a["quote"].strip():
            return reject("yes-without-quote", i)
        q = normalise(a["quote"])
        if not q or q not in doc:
            return reject("quote-not-found", i, a["quote"][:120])
        if review and a["severity"] is None:
            return reject("yes-without-severity", i)
    return None


def replay_answers_by_id(answer, kind):
    """id to {"answer": "yes"|"no", "quote", "severity", "declined"} (review) or {"answer", "quote"} (fix);
    the quote and severity are null for a no."""
    out = {}
    for a in answer["answers"]:
        yes = a["answer"]
        entry = {"answer": "yes" if yes else "no", "quote": a["quote"] if yes else None}
        if kind == "replay-review":
            entry["severity"] = a["severity"] if yes else None
            entry["declined"] = a["declined"]
        out[a["id"]] = entry
    return out


def judge_replay(kind, items_path, document_text):
    """Ask the judge about a replay items file's items, at most MAX_CALLS times until an answer passes.

    Returns what judge() returns, under the same keys, with each item's "answer" "yes" or "no" and
    "other_count" null. A call whose cost cannot be read is charged REPLAY_CAP_USD.
    """
    items = load_replay_items(kind, items_path)
    request = build_replay_request(kind, read_text(os.path.join(DEFAULT_REPO, REPLAY_RUBRICS[kind])),
                                   document_text, items)
    return ask(request, lambda a: check_replay_answer(a, kind, items, document_text, MODEL),
               lambda a: replay_answers_by_id(a, kind), REPLAY_CAP_USD, REPLAY_ARGV, replay_prompt_text,
               other_count=False, parse=REPLAY_PARSERS[kind])


# --- validate -------------------------------------------------------------------------------

def nearest_existing(path):
    p = path
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p if os.path.isdir(p) else os.path.dirname(p)


def check_outside_work_trees(path):
    """JudgeError unless the nearest existing ancestor of path is outside every git work tree."""
    if os.path.exists(path) and not os.path.isdir(path):
        raise JudgeError("%s exists and is not a directory" % path)
    anc = nearest_existing(path)
    drop = {"GIT_DIR", "GIT_WORK_TREE", "GIT_CEILING_DIRECTORIES", "GIT_NAMESPACE"}
    env = {k: v for k, v in os.environ.items() if k not in drop}
    p = subprocess.run(["git", "rev-parse", "--is-inside-work-tree", "--is-inside-git-dir"], cwd=anc, env=env,
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True)
    if p.returncode != 0:
        if "not a git repository" in p.stderr:
            return
        raise JudgeError("cannot tell whether %s is inside a git work tree: %s" % (path, p.stderr.strip()))
    if "true" in p.stdout.split():
        raise JudgeError("%s is inside a git repository (checked at %s); put the results outside every "
                         "work tree" % (path, anc))


def fixture_seed(fixtures_dir, name):
    fix = os.path.join(fixtures_dir, name)
    seed = os.path.join(fix, "seed")
    if not os.path.isdir(seed) and os.path.isfile(os.path.join(fix, "seed-from")):
        seed = os.path.join(fixtures_dir, read_text(os.path.join(fix, "seed-from")).strip(), "seed")
    return seed


def references(fixture_dir):
    """[(name, document path, expected path)] of the fixture's refs/, sorted by name."""
    out = []
    for doc in sorted(glob.glob(os.path.join(fixture_dir, "refs", "*.md"))):
        name = os.path.basename(doc)[:-len(".md")]
        exp = os.path.join(fixture_dir, "refs", name + ".expected.json")
        if not os.path.isfile(exp):
            raise JudgeError("%s has no expected answers (%s)" % (doc, exp))
        out.append((name, doc, exp))
    if not out:
        raise JudgeError("%s has no reference documents" % fixture_dir)
    return out


def yn(v):
    return {True: "yes", False: "no"}.get(v, "none")


def next_result_path(out_dir):
    n = 1
    while os.path.exists(os.path.join(out_dir, "validate-%d.json" % n)):
        n += 1
    return os.path.join(out_dir, "validate-%d.json" % n)


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def validate(repo, out_dir, passes, cap, fixtures, stdout=sys.stdout):
    """Judge every reference passes times; return the exit status (0 only when every answer matched)."""
    out_dir = os.path.abspath(out_dir)
    check_outside_work_trees(out_dir)
    fixtures_dir = os.path.join(repo, FIXTURES_REL)
    if not fixtures:
        fixtures = sorted(os.path.basename(os.path.dirname(p))
                          for p in glob.glob(os.path.join(fixtures_dir, "*", "items.json")))
        if not fixtures:
            raise JudgeError("no fixture under %s has an items.json" % fixtures_dir)
    plan_jobs = []
    for name in fixtures:
        fdir = os.path.join(fixtures_dir, name)
        kind, items = load_items(fdir)
        seed = fixture_seed(fixtures_dir, name)
        spec = read_text(os.path.join(seed, "docs", "specs", "demo.md"))
        plan = read_text(os.path.join(seed, "docs", "plans", "demo.md")) if kind == "plan-review" else None
        for ref, doc, exp in references(fdir):
            try:
                with open(exp, encoding="utf-8") as f:
                    expected = json.load(f)
            except (OSError, ValueError) as e:
                raise JudgeError("%s does not parse: %s" % (exp, e))
            ids = sorted(it["id"] for it in items)
            if not isinstance(expected, dict) or sorted(expected) != ids \
                    or not all(isinstance(v, bool) for v in expected.values()):
                raise JudgeError("%s must map every item id (%s) to true or false" % (exp, ", ".join(ids)))
            plan_jobs.append((name, fdir, spec, plan, ref, read_text(doc), expected))
    os.makedirs(out_dir, exist_ok=True)
    result_path = next_result_path(out_dir)
    worst = CAP_USD * MAX_CALLS
    spent, calls, mismatches, runs, stopped, unanswered = Fraction(0), 0, [], [], False, False
    # A rejection key -> the (fixture, reference) of the first not-ok judging that had it; the
    # round stops at a not-ok judging of another reference that shares a key (repeated).
    faults, repeated = {}, None
    for name, fdir, spec, plan, ref, doc, expected in plan_jobs:
        for n in range(1, passes + 1):
            if spent + worst > cap:
                print("cap: stopping before %s %s pass %d: spent %s, one judging can cost up to %s, cap %s"
                      % (name, ref, n, money(spent), money(worst), money(cap)), file=stdout)
                stopped = True
                break
            r = judge(fdir, spec, doc, plan)
            spent += frac(r["cost_usd"])
            calls += r["calls"]
            bad = []
            if not r["ok"]:
                bad.append({"item": None, "expected": None, "got": None, "errors": r["errors"]})
                print("MISMATCH %s %s pass %d: judge failed after %d calls: %s"
                      % (name, ref, n, r["calls"], "; ".join(r["errors"])), file=stdout)
            else:
                for item in sorted(expected):
                    got = r["answers"][item]["answer"]
                    if got != expected[item]:
                        bad.append({"item": item, "expected": expected[item], "got": got})
                        print("MISMATCH %s %s pass %d item %s: expected %s, got %s"
                              % (name, ref, n, item, yn(expected[item]), yn(got)), file=stdout)
            for b in bad:
                mismatches.append(dict(fixture=name, reference=ref, pass_=n, **b))
            runs.append({"fixture": name, "reference": ref, "pass": n, "ok": r["ok"], "calls": r["calls"],
                         "cost_usd": r["cost_usd"], "model": r["model"], "answers": r["answers"],
                         "other_count": r["other_count"], "errors": r["errors"]})
            if r["cannot_answer"]:
                # Every call was rejected for a judge-level reason (REJECTIONS): a judge that cannot
                # answer fails the same way on every reference, so the round stops here rather than
                # spend the rest of its cap on it. Any other not-ok judging is a mismatch, and the
                # round goes on unless it repeats a fault of another reference (below).
                print("judge: stopping the round: no answer passed the mechanical checks in %d call(s) on %s "
                      "%s pass %d, and no rejection was tied to the document; rejections:"
                      % (r["calls"], name, ref, n), file=stdout)
                for e in r["errors"]:
                    print("  " + e, file=stdout)
                unanswered = True
                break
            if not r["ok"]:
                repeated = shared_fault(faults, (name, ref), r)
                if repeated is not None:
                    # The same fault on two different references: a fault of the judge or the rubric,
                    # not of one document, which would cost three calls on every reference left.
                    key, (f1, r1), (f2, r2) = repeated
                    print("judge: stopping the round: the same fault (%s) on two references, %s %s and %s %s "
                          "pass %d; rejections:" % (key, f1, r1, f2, r2, n), file=stdout)
                    for e in r["errors"]:
                        print("  " + e, file=stdout)
                    break
        if stopped or unanswered or repeated is not None:
            break
    matched = not mismatches and not stopped and not unanswered and repeated is None
    write_json(result_path, {
        "fixtures": list(fixtures), "passes": passes, "cap_usd": float(cap), "spent_usd": float(spent),
        "calls": calls, "stopped_by_cap": stopped, "stopped_by_judge_failure": unanswered,
        "stopped_by_repeated_fault": None if repeated is None else {
            "reason": repeated[0],
            "references": [{"fixture": f, "reference": x} for f, x in repeated[1:]]},
        "all_matched": matched,
        "judge": {"model": MODEL, "argv": list(JUDGE_ARGV), "cap_usd": float(CAP_USD),
                  "rubric_sha256": sha256_file(os.path.join(DEFAULT_REPO, RUBRIC_REL))},
        "mismatches": [{("pass" if k == "pass_" else k): v for k, v in m.items()} for m in mismatches],
        "runs": runs,
    })
    print("total cost: %s over %d judge call(s); %d mismatch(es)%s%s"
          % (money(spent), calls, len(mismatches), ", stopped by the cap" if stopped else "",
             ", stopped: the judge could not answer" if unanswered else "")
          + (", stopped: the same fault on two references" if repeated is not None else "")
          + "; result: %s" % result_path, file=stdout)
    return 0 if matched else 1


def shared_fault(faults, here, r):
    """(key, first reference, here) when the not-ok judging r of reference here shares a rejection key
    with a not-ok judging of a different reference earlier in the round, else None; records r's keys."""
    for key in r["rejections"]:
        first = faults.setdefault(key, here)
        if first != here:
            return key, first, here
    return None


def money(x):
    return "$%.4f" % float(x)


def usd(text):
    try:
        v = Fraction(text)
    except (ValueError, ZeroDivisionError):
        raise argparse.ArgumentTypeError("not an amount: %r" % text)
    if v <= 0:
        raise argparse.ArgumentTypeError("must be above 0")
    return v


def positive(text):
    try:
        v = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("not a whole number: %r" % text)
    if v < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return v


def main(argv=None):
    ap = argparse.ArgumentParser(prog="abjudge.py", description="The checklist judge of the A/B experiments.")
    sub = ap.add_subparsers(dest="command")
    v = sub.add_parser("validate", help="judge every reference document and compare with its expected answers")
    v.add_argument("--out", required=True, help="results directory, outside every git work tree")
    v.add_argument("--passes", required=True, type=positive, metavar="N", help="judgings per reference")
    v.add_argument("--cap", required=True, type=usd, metavar="USD", help="spending limit for the whole command")
    v.add_argument("--repo", default=DEFAULT_REPO, help=argparse.SUPPRESS)
    v.add_argument("fixtures", nargs="*", help="fixture names (default: every fixture with an items.json)")
    args = ap.parse_args(argv)
    if args.command != "validate":
        ap.error("a command is required: validate")
    try:
        return validate(args.repo, args.out, args.passes, args.cap, args.fixtures)
    except JudgeError as e:
        print("abjudge: refused: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
