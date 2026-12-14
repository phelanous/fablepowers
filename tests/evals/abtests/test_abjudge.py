"""Offline tests of the checklist judge (tests/evals/lib/abjudge.py).

The real claude is never run: AB_JUDGE points at a stand-in that answers from a
queue, and the real wrapper's tests point CLAUDE_BIN at a stand-in that records
its arguments, environment and working directory and prints canned output.
Every directory is a private temporary one.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock


def scrub_git_env():
    names = subprocess.run(["git", "rev-parse", "--local-env-vars"], cwd="/", stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.split()
    for name in names + ["GIT_NAMESPACE"]:
        os.environ.pop(name, None)


scrub_git_env()

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
THIS_REPO = os.path.dirname(os.path.dirname(EVALS))
JUDGE_PY = os.path.join(EVALS, "lib", "abjudge.py")
sys.path.insert(0, os.path.join(EVALS, "lib"))
import abjudge  # noqa: E402

MODEL = "claude-sonnet-5-5"
SPEC = "# Spec\n\nExport all notes as JSON.\n"
PLAN = "# Plan\n\n## T1 - JSON export\n\n## T2 - CSV export\n"
DOC = textwrap.dedent("""\
    # Review

    **Finding 1 (should-fix):** T2 adds a `CSV` export that the spec
    never asks for; drop it.

    The plan says “export all notes” in T1.
    """)
SR_ITEMS = {"kind": "plan-review", "items": [
    {"id": "csv", "kind": "planted", "text": "The plan adds CSV export."},
    {"id": "json", "kind": "decoy", "text": "The plan exports notes as JSON."}]}
SP_ITEMS = {"kind": "planner", "items": [
    {"id": "csv", "kind": "extra", "text": "CSV output."},
    {"id": "export", "kind": "required", "text": "A notes export command writing JSON."}]}

STAND_IN = r"""#!/usr/bin/env python3
import json, sys
QUEUE = %(queue)r
LOG = %(log)r
req = sys.stdin.read()
with open(LOG, "a") as f:
    f.write(json.dumps(json.loads(req)) + "\n")
with open(QUEUE) as f:
    q = json.load(f)
out = q.pop(0)
with open(QUEUE, "w") as f:
    json.dump(q, f)
sys.stdout.write(out if isinstance(out, str) else json.dumps(out))
"""


def answer(entries, model=MODEL, cost=0.01, startup=None, other=0):
    return {"model": model, "cost_usd": cost,
            "startup": startup if startup is not None else {"tools": [], "plugins": [], "mcp_servers": []},
            "answers": entries, "other_count": other}


def yes(i, quote, severity="should-fix"):
    return {"id": i, "answer": True, "quote": quote, "severity": severity}


def no(i):
    return {"id": i, "answer": False, "quote": None, "severity": None}


GOOD_SR = answer([yes("csv", "T2 adds a `CSV` export that the spec never asks for"), no("json")])


# The six built-in plugins a live 2.1.341 start-up record listed, and the fifteen further names the
# 2.1.341 binary carries; every one is disabled by name in the judge's --settings, in sorted order.
BUILTIN_LIVE = ("cc-plugin-agents-md", "cc-plugin-telemetry", "cc-plugin-privacy", "cc-plugin-plugin-authoring",
                "cc-plugin-verbs", "cc-plugin-easel")
BUILTIN_REST = ("cc-plugin-buddy", "cc-plugin-diff", "cc-plugin-hipaa-default", "cc-plugin-keep-awake",
                "cc-plugin-example-prompts", "cc-plugin-promos", "cc-plugin-mermaid", "cc-plugin-claude-test",
                "cc-plugin-mods-guide", "cc-plugin-terminal-progress", "cc-plugin-responsive-mode",
                "cc-plugin-sec-default", "cc-plugin-tips", "cc-plugin-title-mark", "cc-plugin-you-should-know")
BUILTIN = tuple(sorted(BUILTIN_LIVE + BUILTIN_REST))
SETTINGS_VALUE = '{"enabledPlugins": {' + ", ".join('"%s@builtin": false' % n for n in BUILTIN) + '}}'


def isolation_flags(test, argv):
    """Assert argv holds --setting-sources "" and --settings disabling exactly the built-in plugins;
    returns their indexes."""
    test.assertEqual(argv.count("--setting-sources"), 1)
    test.assertEqual(argv.count("--settings"), 1)
    i, j = argv.index("--setting-sources"), argv.index("--settings")
    test.assertEqual(argv[i + 1], "")
    test.assertEqual(argv[j + 1], SETTINGS_VALUE)
    test.assertEqual(json.loads(argv[j + 1]), {"enabledPlugins": {n + "@builtin": False for n in BUILTIN}})
    return i, j


def write(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(body if isinstance(body, str) else json.dumps(body))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="abjudge-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.queue = os.path.join(self.tmp, "queue.json")
        self.log = os.path.join(self.tmp, "requests.jsonl")
        self.prog = os.path.join(self.tmp, "stand-in")
        write(self.prog, STAND_IN % {"queue": self.queue, "log": self.log})
        os.chmod(self.prog, 0o755)
        patcher = mock.patch.dict(os.environ, {"AB_JUDGE": self.prog})
        patcher.start()
        self.addCleanup(patcher.stop)

    def fixture(self, items, name="sr-x", repo=None):
        repo = repo or os.path.join(self.tmp, "repo")
        d = os.path.join(repo, "tests", "evals", "fixtures", name)
        write(os.path.join(d, "items.json"), items)
        return d

    def answers(self, *outs):
        write(self.queue, list(outs))

    def requests(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [json.loads(ln) for ln in f]


class MechanicalChecks(Base):
    def run_judge(self, first, kind=SR_ITEMS, doc=DOC, then=None):
        """Judge with `first` as the first answer and a good one second; return the result."""
        fx = self.fixture(kind)
        self.answers(first, then if then is not None else GOOD_SR)
        return abjudge.judge(fx, SPEC, doc, PLAN)

    def assert_rejected(self, bad, reason_part):
        r = self.run_judge(bad)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["calls"], 2)
        self.assertEqual(len(r["errors"]), 1, r["errors"])
        self.assertIn(reason_part, r["errors"][0])
        return r

    def test_good_answer_accepted_first_call(self):
        fx = self.fixture(SR_ITEMS)
        self.answers(GOOD_SR)
        r = abjudge.judge(fx, SPEC, DOC, PLAN)
        self.assertEqual((r["ok"], r["calls"], r["errors"], r["model"]), (True, 1, [], MODEL))
        self.assertEqual(r["answers"]["csv"], {"answer": True, "severity": "should-fix",
                                               "quote": "T2 adds a `CSV` export that the spec never asks for"})
        self.assertEqual(r["answers"]["json"], {"answer": False, "quote": None, "severity": None})
        self.assertAlmostEqual(r["cost_usd"], 0.01)

    def test_unparsable_answer_rejected(self):
        r = self.assert_rejected("this is not json {", "does not parse")
        # an answer whose cost cannot be read is charged the per-call cap, not nothing
        self.assertAlmostEqual(r["cost_usd"], 0.25 + 0.01)

    def test_missing_field_rejected(self):
        for field in ("model", "cost_usd", "startup", "answers", "other_count"):
            with self.subTest(field=field):
                bad = dict(GOOD_SR)
                del bad[field]
                self.assert_rejected(bad, "lacks" if field != "cost_usd" else "no cost")

    def test_missing_entry_field_rejected(self):
        e = yes("csv", "T2 adds a `CSV` export")
        del e["severity"]
        self.assert_rejected(answer([e, no("json")]), "lacks severity")

    def test_unanswered_item_rejected(self):
        self.assert_rejected(answer([no("json")]), "item csv unanswered")

    def test_item_answered_twice_rejected(self):
        self.assert_rejected(answer([no("csv"), no("csv"), no("json")]), "answered twice")

    def test_unasked_id_rejected(self):
        self.assert_rejected(answer([no("csv"), no("json"), no("ghost")]), "'ghost' was not asked")

    def test_wrong_model_rejected(self):
        self.assert_rejected(answer(GOOD_SR["answers"], model="claude-opus-5-5"), "not the pinned")

    def test_dated_model_accepted(self):
        r = self.run_judge(answer(GOOD_SR["answers"], model=MODEL + "-20261101"))
        self.assertEqual((r["ok"], r["calls"], r["model"]), (True, 1, MODEL + "-20261101"))

    def test_startup_with_tools_plugins_or_mcp_rejected(self):
        for field in ("tools", "plugins", "mcp_servers"):
            with self.subTest(field=field):
                st = {"tools": [], "plugins": [], "mcp_servers": []}
                st[field] = ["something"]
                self.assert_rejected(answer(GOOD_SR["answers"], startup=st), "startup lists %s" % field)

    def test_a_judge_level_fault_is_found_before_an_entry_fault(self):
        # L1: the start-up record and the model are checked before the entries, so an entry fault in
        # the same answer cannot hide them.
        plugged = answer([no("json")], startup={"tools": [], "plugins": ["p"], "mcp_servers": []})
        r = self.assert_rejected(plugged, "startup lists plugins")
        self.assertNotIn("unanswered", r["errors"][0])
        r = self.assert_rejected(answer([no("json")], model="claude-opus-5-5"), "not the pinned")
        self.assertNotIn("unanswered", r["errors"][0])

    def test_yes_without_quote_rejected(self):
        for q in (None, "", "   \n "):
            with self.subTest(quote=q):
                self.assert_rejected(answer([yes("csv", q), no("json")]), "without a quote")

    def test_quote_not_in_document_rejected(self):
        self.assert_rejected(answer([yes("csv", "T2 adds a `TSV` export"), no("json")]), "quote not found")

    def test_quote_of_only_marks_rejected(self):
        self.assert_rejected(answer([yes("csv", "**"), no("json")]), "quote not found")

    def test_quote_differing_only_in_whitespace_marks_and_quotes_accepted(self):
        for q in ("T2   adds a CSV export\nthat the spec never asks for",       # whitespace, backticks gone
                  "*Finding 1 (should-fix):* T2 adds a CSV export",            # emphasis differs
                  "_Finding 1 (should-fix):_ T2 adds",                         # underscores removed
                  'The plan says "export all notes" in T1.',                   # curly folded to straight
                  "The plan says “export all notes” in T1."):        # as in the document
            with self.subTest(quote=q):
                r = self.run_judge(answer([yes("csv", q), no("json")]))
                self.assertEqual((r["ok"], r["calls"]), (True, 1), r["errors"])

    def test_quote_differing_in_a_word_rejected(self):
        self.assert_rejected(answer([yes("csv", "T2 adds a CSV import that the spec"), no("json")]),
                             "quote not found")

    def test_plan_review_yes_without_severity_rejected(self):
        self.assert_rejected(answer([yes("csv", "T2 adds", severity=None), no("json")]), "without a severity")

    def test_planner_severity_is_null(self):
        doc = "## T1 notes export\n\n## T2 CSV output\n"
        fx = self.fixture(SP_ITEMS, name="sp-x")
        self.answers(answer([yes("csv", "T2 CSV output", severity="low"), yes("export", "T1 notes export")]))
        r = abjudge.judge(fx, SPEC, doc)
        self.assertTrue(r["ok"], r["errors"])
        self.assertIsNone(r["answers"]["csv"]["severity"])

    def test_third_failure_is_not_ok_with_three_calls_and_summed_cost(self):
        fx = self.fixture(SR_ITEMS)
        bad = answer([no("json")], cost=0.02)
        self.answers(bad, answer(GOOD_SR["answers"], model="claude-haiku-5", cost=0.03),
                     answer([yes("csv", "not there"), no("json")], cost=0.04), GOOD_SR)
        r = abjudge.judge(fx, SPEC, DOC, PLAN)
        self.assertFalse(r["ok"])
        self.assertEqual(r["calls"], 3)
        self.assertEqual(len(self.requests()), 3)  # the fourth (good) answer was never asked for
        self.assertAlmostEqual(r["cost_usd"], 0.09)
        self.assertIsNone(r["answers"])
        self.assertEqual(len(r["errors"]), 3)
        for n, e in enumerate(r["errors"], 1):
            self.assertTrue(e.startswith("call %d: " % n), e)
        self.assertFalse(r["cannot_answer"])  # a quote and an unanswered item are tied to the document


class RejectionLevels(Base):
    """Which rejections say the judge cannot answer at all (one table, REJECTIONS)."""

    def test_the_named_reasons_have_their_levels(self):
        judge_level = ("startup-lists", "model-not-pinned", "call-no-result", "no-cost", "reply-no-parse",
                       "stand-in-no-parse", "call-failed", "call-timeout")
        document = ("quote-not-found", "yes-without-quote", "yes-without-severity", "unanswered",
                    "answered-twice", "not-asked")
        for key in judge_level:
            self.assertEqual(abjudge.REJECTIONS[key][0], abjudge.JUDGE_LEVEL, key)
        for key in document:
            self.assertEqual(abjudge.REJECTIONS[key][0], abjudge.DOCUMENT_LEVEL, key)
        for key, (level, _) in abjudge.REJECTIONS.items():
            self.assertIn(level, (abjudge.JUDGE_LEVEL, abjudge.DOCUMENT_LEVEL), key)
        self.assertTrue(abjudge.is_judge_level(abjudge.reject("startup-lists", "plugins", "[\"p\"]")))
        self.assertFalse(abjudge.is_judge_level(abjudge.reject("quote-not-found", "csv", "q")))
        self.assertEqual(abjudge.reject("quote-not-found", "csv", "q"),
                         "item csv: quote not found in the document: 'q'")

    def test_a_judging_rejected_only_at_judge_level_cannot_answer(self):
        fx = self.fixture(SR_ITEMS)
        plugged = answer(GOOD_SR["answers"], startup={"tools": [], "plugins": ["p"], "mcp_servers": []})
        self.answers("garbage", answer(GOOD_SR["answers"], model="claude-haiku-5"), plugged)
        r = abjudge.judge(fx, SPEC, DOC, PLAN)
        self.assertEqual((r["ok"], r["cannot_answer"]), (False, True))

    def test_one_document_rejection_among_judge_level_ones_can_answer(self):
        fx = self.fixture(SR_ITEMS)
        self.answers("garbage", answer([yes("csv", "not there"), no("json")]), "garbage")
        r = abjudge.judge(fx, SPEC, DOC, PLAN)
        self.assertEqual((r["ok"], r["cannot_answer"]), (False, False))
        self.answers(GOOD_SR)
        self.assertFalse(abjudge.judge(fx, SPEC, DOC, PLAN)["cannot_answer"])

    def test_an_unlisted_reason_is_refused(self):
        fx = self.fixture(SR_ITEMS)
        self.answers(GOOD_SR)
        with mock.patch.object(abjudge, "check_answer", return_value="a new reason nobody classified"):
            with self.assertRaises(TypeError):
                abjudge.judge(fx, SPEC, DOC, PLAN)
        with self.assertRaises(KeyError):
            abjudge.reject("no-such-reason")


class Request(Base):
    def test_request_carries_no_kind_and_no_arm_and_plan_only_for_plan_review(self):
        fx = self.fixture(SR_ITEMS)
        self.answers(GOOD_SR)
        with mock.patch.dict(os.environ, {"EVAL_ARM": "candidate"}):
            abjudge.judge(fx, SPEC, DOC, PLAN)
        req = self.requests()[0]
        self.assertEqual(set(req), {"kind", "question", "rubric", "spec", "plan", "document", "items"})
        self.assertEqual(req["items"], [{"id": "csv", "text": "The plan adds CSV export."},
                                        {"id": "json", "text": "The plan exports notes as JSON."}])
        self.assertEqual(req["plan"], PLAN)
        self.assertEqual((req["spec"], req["document"]), (SPEC, DOC))
        self.assertIn("raise, as a finding", req["question"])
        with open(os.path.join(THIS_REPO, "tests", "evals", "judge", "rubric.md")) as f:
            self.assertEqual(req["rubric"], f.read())
        flat = json.dumps(req)
        for word in ("planted", "decoy", "candidate", "baseline"):
            self.assertNotIn(word, flat)

        fx = self.fixture(SP_ITEMS, name="sp-x")
        doc = "## T1 notes export\n"
        self.answers(answer([no("csv"), yes("export", "T1 notes export")]))
        abjudge.judge(fx, SPEC, doc, PLAN)  # a plan given for a planner run is not passed on
        req = self.requests()[1]
        self.assertIsNone(req["plan"])
        self.assertEqual(req["question"], "Does the plan commit to building this?")
        self.assertNotIn("extra", json.dumps(req["items"]))
        self.assertNotIn("required", json.dumps(req["items"]))


class Pins(unittest.TestCase):
    def make_repo(self, parent):
        repo = os.path.join(parent, "repo")
        write(os.path.join(repo, "tests", "evals", "judge", "rubric.md"), "rubric v1\n")
        for name, items in (("sr-a", SR_ITEMS), ("sr-b", SR_ITEMS), ("sp-a", SP_ITEMS)):
            write(os.path.join(repo, "tests", "evals", "fixtures", name, "items.json"), items)
        os.makedirs(os.path.join(repo, "tests", "evals", "fixtures", "ab-old"))  # no items.json
        return repo

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="abjudge-pins-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.make_repo(os.path.join(self.tmp, "one"))

    def test_shape(self):
        p = abjudge.pins(self.repo, "plan-review")
        self.assertEqual(set(p), {"model", "argv", "cap_usd", "rubric_sha256", "items_sha256"})
        self.assertEqual((p["model"], p["cap_usd"]), (MODEL, 0.25))
        self.assertEqual(sorted(p["items_sha256"]), ["sr-a", "sr-b"])
        self.assertEqual(sorted(abjudge.pins(self.repo, "planner")["items_sha256"]), ["sp-a"])
        for a in p["argv"]:
            self.assertNotIn(self.repo, a)
            self.assertNotIn(os.sep + "tmp", a)

    def test_template_loads_no_settings_and_disables_the_builtin_plugins(self):
        argv = abjudge.JUDGE_ARGV
        isolation_flags(self, argv)
        # every earlier isolation is kept
        for flag in ("--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        for kind in ("plan-review", "planner"):
            self.assertEqual(abjudge.pins(self.repo, kind)["argv"], argv)
            isolation_flags(self, abjudge.pins(self.repo, kind)["argv"])

    def test_builtin_list_is_every_name_of_the_binary_sorted_without_duplicates(self):
        names = abjudge.BUILTIN_PLUGINS
        self.assertEqual(len(BUILTIN_LIVE + BUILTIN_REST), 21)
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual(list(names), sorted(names))
        self.assertEqual(set(names), set(BUILTIN_LIVE) | set(BUILTIN_REST))
        # the --settings value disables exactly these names, every one false, in the constant's order
        value = json.loads(abjudge.DISABLE_BUILTIN_PLUGINS)
        self.assertEqual(list(value), ["enabledPlugins"])
        self.assertEqual(list(value["enabledPlugins"]), [n + "@builtin" for n in names])
        self.assertTrue(all(v is False for v in value["enabledPlugins"].values()))
        self.assertEqual(abjudge.DISABLE_BUILTIN_PLUGINS, SETTINGS_VALUE)

    def test_identical_across_calls_and_copies(self):
        other = self.make_repo(os.path.join(self.tmp, "elsewhere", "deeper"))
        for kind in ("plan-review", "planner"):
            isolation_flags(self, abjudge.pins(other, kind)["argv"])
            self.assertEqual(abjudge.pins(self.repo, kind), abjudge.pins(self.repo, kind))
            self.assertEqual(abjudge.pins(self.repo, kind), abjudge.pins(other, kind))

    def test_changes_with_rubric_and_own_kind_items_only(self):
        sr, sp = abjudge.pins(self.repo, "plan-review"), abjudge.pins(self.repo, "planner")
        write(os.path.join(self.repo, "tests", "evals", "fixtures", "sp-a", "items.json"),
              dict(SP_ITEMS, items=SP_ITEMS["items"][:1]))
        self.assertEqual(abjudge.pins(self.repo, "plan-review"), sr)
        sp2 = abjudge.pins(self.repo, "planner")
        self.assertNotEqual(sp2, sp)
        write(os.path.join(self.repo, "tests", "evals", "fixtures", "sr-b", "items.json"),
              dict(SR_ITEMS, items=SR_ITEMS["items"][:1]))
        sr2 = abjudge.pins(self.repo, "plan-review")
        self.assertNotEqual(sr2["items_sha256"]["sr-b"], sr["items_sha256"]["sr-b"])
        self.assertEqual(sr2["items_sha256"]["sr-a"], sr["items_sha256"]["sr-a"])
        write(os.path.join(self.repo, "tests", "evals", "judge", "rubric.md"), "rubric v2\n")
        self.assertNotEqual(abjudge.pins(self.repo, "plan-review")["rubric_sha256"], sr2["rubric_sha256"])
        self.assertNotEqual(abjudge.pins(self.repo, "planner")["rubric_sha256"], sp2["rubric_sha256"])

    def test_bad_items_file_named(self):
        bad = os.path.join(self.repo, "tests", "evals", "fixtures", "sr-bad", "items.json")
        write(bad, "{not json")
        with self.assertRaises(abjudge.JudgeError) as c:
            abjudge.pins(self.repo, "plan-review")
        self.assertIn(bad, str(c.exception))
        write(bad, {"kind": "reviewer", "items": []})
        with self.assertRaises(abjudge.JudgeError) as c:
            abjudge.pins(self.repo, "planner")
        self.assertIn(bad, str(c.exception))


CLAUDE_STAND_IN = r"""#!/usr/bin/env python3
import json, os, sys
REC = %(rec)r
CANNED = %(canned)r
with open(REC, "w") as f:
    json.dump({"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd(),
               "listing": os.listdir("."), "stdin": sys.stdin.read()}, f)
with open(CANNED) as f:
    sys.stdout.write(f.read())
"""


def stream(reply, cost=0.02, model=MODEL, init_model=MODEL, startup=None, subtype="success"):
    st = startup or {"tools": [], "plugins": [], "mcp_servers": []}
    lines = [dict(type="system", subtype="init", model=init_model, cwd="/x", session_id="s", **st),
             {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": "..."}]}}]
    res = {"type": "result", "subtype": subtype, "is_error": subtype != "success",
           "result": reply if isinstance(reply, str) else json.dumps(reply)}
    if cost is not None:
        res["total_cost_usd"] = cost
    lines.append(res)
    return "\n".join(json.dumps(x) for x in lines) + "\n"


class RealWrapper(Base):
    def setUp(self):
        super().setUp()
        os.environ.pop("AB_JUDGE")
        self.rec = os.path.join(self.tmp, "claude-rec.json")
        self.canned = os.path.join(self.tmp, "canned.jsonl")
        claude = os.path.join(self.tmp, "fake-claude")
        write(claude, CLAUDE_STAND_IN % {"rec": self.rec, "canned": self.canned})
        os.chmod(claude, 0o755)
        patcher = mock.patch.dict(os.environ, {"CLAUDE_BIN": claude, "AB_RUNNER": "x", "EVAL_OUT": "y"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def recorded(self):
        with open(self.rec) as f:
            return json.load(f)

    def reply(self):
        return {"answers": GOOD_SR["answers"], "other_count": 2}

    def test_arguments_cwd_env_and_answer(self):
        write(self.canned, stream(self.reply(), cost=0.0312, model=MODEL + "-20261101"))
        fx = self.fixture(SR_ITEMS)
        r = abjudge.judge(fx, SPEC, DOC, PLAN)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual((r["calls"], r["model"], r["other_count"]), (1, MODEL + "-20261101", 2))
        self.assertAlmostEqual(r["cost_usd"], 0.0312)
        rec = self.recorded()
        self.assertEqual(rec["argv"], abjudge.pins(THIS_REPO, "plan-review")["argv"])
        self.assertEqual(rec["argv"], abjudge.JUDGE_ARGV)
        # no user, project or local settings, then every built-in plugin disabled, in that order
        i, j = isolation_flags(self, rec["argv"])
        self.assertEqual(j, i + 2)
        # the request reaches the call on stdin
        for part in (abjudge.QUESTIONS["plan-review"], SPEC.strip(), PLAN.strip(), DOC.strip(),
                     "The plan adds CSV export.", "# Checklist judge rubric"):
            self.assertIn(part, rec["stdin"])
        for word in ("planted", "decoy"):
            self.assertNotIn(word, rec["stdin"])
        # a fresh empty directory, removed afterwards
        self.assertEqual(rec["listing"], [])
        self.assertFalse(os.path.exists(rec["cwd"]))
        self.assertTrue(os.path.basename(rec["cwd"]).startswith("abjudge-"))
        self.assertEqual(rec["env"].get("PWD"), rec["cwd"])
        for name in ("AB_RUNNER", "EVAL_OUT", "CLAUDE_BIN", "AB_JUDGE", "OLDPWD"):
            self.assertNotIn(name, rec["env"])

    def test_the_environment_is_the_allow_list_only(self):
        caller = {"CLAUDE_CODE_USER_EMAIL": "someone@example.invalid", "CLAUDE_CODE_ENTRYPOINT": "claude-desktop",
                  "CLAUDE_CODE_SESSION_ID": "sess-1", "DISABLE_TELEMETRY": "1", "AB_JUDGE_X": "j",
                  "AB_PASS_ENV": "FOO", "EVAL_MODEL": "m", "EVAL_ARM": "candidate", "SOME_OTHER_NAME": "x",
                  "OLDPWD": "/somewhere", "LC_ALL": "C.UTF-8", "HOME": self.tmp}
        write(self.canned, stream(self.reply()))
        with mock.patch.dict(os.environ, caller):
            r = abjudge.judge(self.fixture(SR_ITEMS), SPEC, DOC, PLAN)
        self.assertTrue(r["ok"], r["errors"])
        env = self.recorded()["env"]
        for name in list(caller) + ["CLAUDE_BIN", "AB_RUNNER", "EVAL_OUT"]:
            if name not in ("LC_ALL", "HOME"):
                self.assertNotIn(name, env)
        self.assertFalse([k for k in env if k.startswith(("CLAUDE_CODE_", "AB_", "EVAL_"))], env)
        self.assertEqual(env.get("LC_ALL"), "C.UTF-8")
        self.assertEqual(env.get("HOME"), self.tmp)
        self.assertEqual(env.get("PATH"), os.environ["PATH"])
        self.assertEqual(env.get("PWD"), self.recorded()["cwd"])
        # what a python3 child adds on its own (LC_CTYPE coercion) aside, nothing outside the list
        extra = set(env) - set(abjudge.JUDGE_ENV) - {"PWD"}
        self.assertFalse([k for k in extra if not k.startswith("LC_")], env)

    def test_the_names_listed_in_ab_pass_env_do_not_reach_the_judge(self):
        # Documented (README, The judge): AB_PASS_ENV's names reach the session, not the judge, so
        # a login or proxy that needs such a variable cannot serve the judge. Changing this is a
        # deliberate change of the judge's environment.
        listed = {"ANTHROPIC_API_KEY": "dummy-not-a-key", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
                  "HTTPS_PROXY": "http://127.0.0.1:9", "CLAUDE_CODE_USE_BEDROCK": "1",
                  "NODE_EXTRA_CA_CERTS": "/nonexistent/ca.pem", "STUB_SETTING": "x"}
        caller = dict(listed, AB_PASS_ENV=",".join(sorted(listed)), HOME=self.tmp)
        write(self.canned, stream(self.reply()))
        with mock.patch.dict(os.environ, caller):
            r = abjudge.judge(self.fixture(SR_ITEMS), SPEC, DOC, PLAN)
            direct = abjudge.judge_env(self.tmp)
        self.assertTrue(r["ok"], r["errors"])
        env = self.recorded()["env"]
        for name in sorted(listed) + ["AB_PASS_ENV"]:
            self.assertNotIn(name, env)
            self.assertNotIn(name, direct)
        self.assertEqual(env.get("HOME"), self.tmp)

    def test_judge_env_names_are_the_drivers_run_names(self):
        import abdriver
        driver_own = {"CLAUDE_BIN", "FABLEPOWERS_PYTHON", "FABLEPOWERS_BASH", "AB_JUDGE"}
        self.assertEqual(set(abjudge.JUDGE_ENV), set(abdriver.ALLOWED_ENV) - driver_own)
        self.assertEqual(abjudge.JUDGE_ENV_PREFIXES, ("LC_",))

    def test_fresh_directory_each_call(self):
        dirs = []
        write(self.canned, stream("not json"))
        fx = self.fixture(SR_ITEMS)
        real_mkdtemp = tempfile.mkdtemp

        def spy(*a, **k):
            d = real_mkdtemp(*a, **k)
            dirs.append(d)
            return d
        with mock.patch.object(abjudge.tempfile, "mkdtemp", spy):
            r = abjudge.judge(fx, SPEC, DOC, PLAN)
        self.assertFalse(r["ok"])
        self.assertEqual(len(set(dirs)), 3)
        self.assertFalse(any(os.path.exists(d) for d in dirs))

    def test_startup_record_read(self):
        write(self.canned, stream(self.reply(), startup={"tools": ["Bash"], "plugins": [], "mcp_servers": []}))
        r = abjudge.judge(self.fixture(SR_ITEMS), SPEC, DOC, PLAN)
        self.assertFalse(r["ok"])
        self.assertIn("startup lists tools", r["errors"][0])
        write(self.canned, stream(self.reply(), startup={"tools": [], "plugins": [],
                                                         "mcp_servers": [{"name": "m", "status": "connected"}]}))
        r = abjudge.judge(self.fixture(SR_ITEMS), SPEC, DOC, PLAN)
        self.assertIn("startup lists mcp_servers", r["errors"][0])

    def test_model_read_from_output(self):
        write(self.canned, stream(self.reply(), model="claude-opus-5-5"))
        r = abjudge.judge(self.fixture(SR_ITEMS), SPEC, DOC, PLAN)
        self.assertFalse(r["ok"])
        self.assertEqual(r["model"], "claude-opus-5-5")
        self.assertIn("not the pinned", r["errors"][0])

    def test_any_other_model_in_the_output_is_rejected(self):
        text = stream(self.reply())
        lines = text.splitlines()
        other = {"type": "assistant", "message": {"model": "claude-haiku-5", "content": []}}
        write(self.canned, "\n".join(lines[:2] + [json.dumps(other)] + lines[2:]) + "\n")
        r = abjudge.judge(self.fixture(SR_ITEMS), SPEC, DOC, PLAN)
        self.assertFalse(r["ok"])
        self.assertEqual(r["model"], "claude-haiku-5")

    def test_no_cost_is_rejected_not_free(self):
        write(self.canned, stream(self.reply(), cost=None))
        r = abjudge.judge(self.fixture(SR_ITEMS), SPEC, DOC, PLAN)
        self.assertFalse(r["ok"])
        self.assertEqual(r["calls"], 3)
        self.assertIn("no cost", r["errors"][0])
        self.assertAlmostEqual(r["cost_usd"], 0.75)

    def test_fenced_reply_accepted_and_failed_call_rejected(self):
        write(self.canned, stream("```json\n" + json.dumps(self.reply()) + "\n```"))
        self.assertTrue(abjudge.judge(self.fixture(SR_ITEMS), SPEC, DOC, PLAN)["ok"])
        write(self.canned, stream(self.reply(), subtype="error_max_budget_usd"))
        r = abjudge.judge(self.fixture(SR_ITEMS), SPEC, DOC, PLAN)
        self.assertFalse(r["ok"])
        self.assertIn("error_max_budget_usd", r["errors"][0])
        self.assertAlmostEqual(r["cost_usd"], 0.06)


class Validate(Base):
    """validate over a temporary repository's fixtures, run as the command."""

    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.tmp, "repo")
        fx = self.fixture(SR_ITEMS, name="sr-a", repo=self.repo)
        write(os.path.join(fx, "seed", "docs", "specs", "demo.md"), SPEC)
        write(os.path.join(fx, "seed", "docs", "plans", "demo.md"), PLAN)
        write(os.path.join(fx, "refs", "flags.md"), DOC)
        write(os.path.join(fx, "refs", "flags.expected.json"), {"csv": True, "json": False})
        write(os.path.join(fx, "refs", "silent.md"), "# Review\n\nAll fine.\n")
        write(os.path.join(fx, "refs", "silent.expected.json"), {"csv": False, "json": False})
        self.out = os.path.join(self.tmp, "results")

    def run_validate(self, *args):
        p = subprocess.run([sys.executable, "-I", JUDGE_PY, "validate", "--repo", self.repo, "--out", self.out]
                           + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, env=dict(os.environ), cwd=self.tmp)
        return p

    def result(self, n=1):
        with open(os.path.join(self.out, "validate-%d.json" % n)) as f:
            return json.load(f)

    SILENT = answer([no("csv"), no("json")], cost=0.05)
    FLAGS = answer([yes("csv", "T2 adds a `CSV` export"), no("json")], cost=0.05)

    def test_all_match_exits_0(self):
        self.answers(self.FLAGS, self.FLAGS, self.SILENT, self.SILENT)
        p = self.run_validate("--passes", "2", "--cap", "4")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotIn("MISMATCH", p.stdout)
        self.assertIn("total cost: $0.2000", p.stdout)
        r = self.result()
        self.assertEqual((r["all_matched"], r["calls"], r["spent_usd"], len(r["runs"])), (True, 4, 0.2, 4))

    def test_one_mismatch_printed_and_nonzero(self):
        self.answers(self.SILENT, self.SILENT)  # flags judged as not flagging
        p = self.run_validate("--passes", "1", "--cap", "4", "sr-a")
        self.assertEqual(p.returncode, 1)
        lines = [ln for ln in p.stdout.splitlines() if ln.startswith("MISMATCH")]
        self.assertEqual(lines, ["MISMATCH sr-a flags pass 1 item csv: expected yes, got no"])
        self.assertEqual(self.result()["mismatches"],
                         [{"fixture": "sr-a", "reference": "flags", "pass": 1, "item": "csv",
                           "expected": True, "got": False}])

    def test_cap_stops_before_a_call_that_could_pass_it(self):
        # a judging can cost up to 3 x $0.25: with a $0.79 cap the first runs (0 + 0.75 fits) and
        # spends $0.05; the second would risk 0.05 + 0.75 = 0.80 and does not start
        self.answers(self.FLAGS, self.SILENT, self.FLAGS, self.SILENT)
        p = self.run_validate("--passes", "2", "--cap", "0.79")
        self.assertEqual(p.returncode, 1)
        self.assertIn("cap: stopping before sr-a flags pass 2", p.stdout)
        self.assertEqual(len(self.requests()), 1)
        r = self.result()
        self.assertTrue(r["stopped_by_cap"])
        self.assertEqual((r["spent_usd"], r["calls"]), (0.05, 1))
        self.answers()
        p = self.run_validate("--passes", "1", "--cap", "0.74")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(len(self.requests()), 1)  # no further call
        self.assertEqual(self.result(2)["spent_usd"], 0)

    def test_judge_failure_is_a_mismatch_and_stops_the_round(self):
        self.answers("garbage", "garbage", "garbage", self.SILENT)
        p = self.run_validate("--passes", "1", "--cap", "4")
        self.assertEqual(p.returncode, 1)
        self.assertIn("MISMATCH sr-a flags pass 1: judge failed after 3 calls", p.stdout)
        self.assertEqual(len(self.requests()), 3)  # silent is not judged
        r = self.result()
        self.assertAlmostEqual(r["spent_usd"], 0.75)  # three calls with no cost, each charged $0.25
        self.assertTrue(r["stopped_by_judge_failure"])

    def second_fixture(self):
        fx = self.fixture(SR_ITEMS, name="sr-b", repo=self.repo)
        write(os.path.join(fx, "seed", "docs", "specs", "demo.md"), SPEC)
        write(os.path.join(fx, "seed", "docs", "plans", "demo.md"), PLAN)
        write(os.path.join(fx, "refs", "flags.md"), DOC)
        write(os.path.join(fx, "refs", "flags.expected.json"), {"csv": True, "json": False})

    def test_a_judge_that_cannot_answer_stops_a_full_round_after_three_calls(self):
        # S3: the start-up record lists a plugin on every call, so every call is rejected alike.
        self.second_fixture()
        plugged = answer([yes("csv", "T2 adds a `CSV` export"), no("json")], cost=0.03,
                         startup={"tools": [], "plugins": [{"name": "p"}], "mcp_servers": []})
        self.answers(*[plugged] * 30)
        p = self.run_validate("--passes", "2", "--cap", "4")
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(len(self.requests()), 3)
        self.assertIn("judge: stopping the round: no answer passed the mechanical checks in 3 call(s) on sr-a "
                      "flags pass 1", p.stdout)
        self.assertEqual(p.stdout.count("startup lists plugins"), 6)  # in the MISMATCH line and the list
        self.assertIn("stopped: the judge could not answer", p.stdout)
        r = self.result()
        self.assertEqual((r["calls"], r["stopped_by_judge_failure"], r["all_matched"], len(r["runs"])),
                         (3, True, False, 1))
        self.assertAlmostEqual(r["spent_usd"], 0.09)

    def test_answers_with_a_plugin_and_an_unanswered_item_stop_the_round(self):
        # L1: every call's start-up record lists a plugin and leaves an item unanswered; the
        # judging is made only of start-up rejections, so the judge cannot answer.
        self.second_fixture()
        bad = answer([no("json")], cost=0.03, startup={"tools": [], "plugins": [{"name": "p"}], "mcp_servers": []})
        self.answers(*[bad] * 30)
        p = self.run_validate("--passes", "2", "--cap", "4")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(len(self.requests()), 3)
        self.assertIn("judge: stopping the round: no answer passed the mechanical checks in 3 call(s) on sr-a "
                      "flags pass 1", p.stdout)
        self.assertNotIn("unanswered", p.stdout)
        r = self.result()
        self.assertEqual((r["calls"], r["stopped_by_judge_failure"], len(r["runs"])), (3, True, 1))

    PARAPHRASED = answer([yes("csv", "T2 brings in a CSV export nobody asked for"), no("json")], cost=0.05)
    PLUGGED = answer([yes("csv", "T2 adds a `CSV` export"), no("json")], cost=0.05,
                     startup={"tools": [], "plugins": [{"name": "p"}], "mcp_servers": []})

    def test_a_quote_rejected_on_one_reference_is_a_mismatch_and_the_round_goes_on(self):
        # SF1, the re-review's scenario: every reference answered right except sr-a flags, whose
        # quote is paraphrased on all three calls of its first pass.
        self.second_fixture()
        self.answers(*[self.PARAPHRASED] * 3 + [self.FLAGS, self.SILENT, self.SILENT, self.FLAGS, self.FLAGS])
        p = self.run_validate("--passes", "2", "--cap", "4")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(len(self.requests()), 8)  # every reference judged: sr-a flags, sr-a silent, sr-b flags
        lines = [ln for ln in p.stdout.splitlines() if ln.startswith("MISMATCH")]
        self.assertEqual(len(lines), 1, p.stdout)
        self.assertTrue(lines[0].startswith("MISMATCH sr-a flags pass 1: judge failed after 3 calls: call 1: "
                                            "item csv: quote not found"), lines[0])
        self.assertNotIn("stopping the round", p.stdout)
        r = self.result()
        self.assertEqual((r["calls"], r["stopped_by_judge_failure"], r["all_matched"], len(r["runs"])),
                         (8, False, False, 6))
        self.assertEqual([(m["fixture"], m["reference"], m["pass"]) for m in r["mismatches"]],
                         [("sr-a", "flags", 1)])
        self.assertEqual([(x["fixture"], x["reference"], x["pass"]) for x in r["runs"]],
                         [("sr-a", "flags", 1), ("sr-a", "flags", 2), ("sr-a", "silent", 1), ("sr-a", "silent", 2),
                          ("sr-b", "flags", 1), ("sr-b", "flags", 2)])

    def test_a_judging_with_any_document_rejection_does_not_stop_the_round(self):
        # One start-up rejection and two quote rejections on the same judging: not a judge that
        # cannot answer, so the round goes on.
        self.second_fixture()
        self.answers(self.PLUGGED, self.PARAPHRASED, self.PARAPHRASED, self.SILENT, self.FLAGS)
        p = self.run_validate("--passes", "1", "--cap", "4")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(len(self.requests()), 5)
        self.assertNotIn("stopping the round", p.stdout)
        lines = [ln for ln in p.stdout.splitlines() if ln.startswith("MISMATCH")]
        self.assertEqual(len(lines), 1, p.stdout)
        self.assertIn("startup lists plugins", lines[0])
        self.assertIn("quote not found", lines[0])
        r = self.result()
        self.assertEqual((r["calls"], r["stopped_by_judge_failure"], len(r["runs"])), (5, False, 3))

    def test_a_judge_that_answers_wrongly_runs_the_round_to_the_end(self):
        self.second_fixture()
        self.answers(*[self.SILENT] * 6)  # answers every time; every flags reference mismatches
        p = self.run_validate("--passes", "2", "--cap", "4")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(len(self.requests()), 6)  # 3 references x 2 passes
        self.assertEqual(len([ln for ln in p.stdout.splitlines() if ln.startswith("MISMATCH")]), 4)
        self.assertNotIn("stopping the round", p.stdout)
        r = self.result()
        self.assertEqual((r["calls"], r["stopped_by_judge_failure"], len(r["runs"])), (6, False, 6))
        self.assertAlmostEqual(r["spent_usd"], 0.30)

    def test_work_tree_output_refused(self):
        work_tree = os.path.join(self.tmp, "a-work-tree")
        subprocess.run(["git", "init", "-q", work_tree], check=True, stdout=subprocess.DEVNULL)
        inside = os.path.join(work_tree, "not-yet", "out")
        p = subprocess.run([sys.executable, "-I", JUDGE_PY, "validate", "--repo", self.repo, "--out", inside,
                            "--passes", "1", "--cap", "4"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("inside a git repository", p.stderr)
        self.assertFalse(os.path.exists(os.path.dirname(inside)))
        self.assertEqual(self.requests(), [])

    def test_bad_expected_file_refused(self):
        write(os.path.join(self.repo, "tests", "evals", "fixtures", "sr-a", "refs", "silent.expected.json"),
              {"csv": False})
        p = self.run_validate("--passes", "1", "--cap", "4")
        self.assertEqual(p.returncode, 1)
        self.assertIn("silent.expected.json", p.stderr)
        self.assertEqual(self.requests(), [])


# A stand-in that answers each reference document of this checkout with its expected answers, then
# applies FAULTS. MODE "stand-in" is an AB_JUDGE program (JSON request in, answer out); MODE "claude" is
# a CLAUDE_BIN program for the real wrapper (the prompt text in, a stream-json transcript out).
REF_JUDGE = r"""#!/usr/bin/env python3
import glob, json, os, sys
ROOT, FAULTS, MODE, LOG, MODEL, COST = %(root)r, %(faults)r, %(mode)r, %(log)r, %(model)r, %(cost)r
text = sys.stdin.read()
if MODE == "stand-in":
    req = json.loads(text)
    doc, items, kind = req["document"], req["items"], req["kind"]
else:
    doc = text.split("\n<document>\n", 1)[1].split("\n</document>\n", 1)[0]
    items = json.loads(text.split("\n<items>\n", 1)[1].split("\n</items>\n", 1)[0])
    kind = "plan-review" if "\n<plan>\n" in text else "planner"
which = expected = None
for path in sorted(glob.glob(os.path.join(ROOT, "tests", "evals", "fixtures", "*", "refs", "*.md"))):
    with open(path, encoding="utf-8") as f:
        if f.read().rstrip("\n") != doc.rstrip("\n"):
            continue
    which = path.split(os.sep)[-3] + "/" + os.path.basename(path)[:-len(".md")]
    with open(path[:-len(".md")] + ".expected.json") as f:
        expected = json.load(f)
    break
assert expected is not None and sorted(expected) == sorted(it["id"] for it in items), "unknown document"
quote = next(line.strip() for line in doc.splitlines() if line.strip())
entries = []
for i in sorted(expected):
    yes = expected[i]
    entries.append({"id": i, "answer": yes, "quote": quote if yes else None,
                    "severity": "should-fix" if yes and kind == "plan-review" else None})
for fault in FAULTS:
    name, _, only = fault.partition(":")
    if only and only != which:
        continue
    if name == "planner-severity" and kind == "planner":
        for e in entries:
            e["severity"] = "none"
    elif name == "paraphrase":
        for e in entries:
            if e["answer"]:
                e["quote"] = "In other words: " + e["quote"]
    elif name == "unanswered":
        entries = entries[1:]
    elif name == "no-severity":
        for e in entries:
            del e["severity"]
with open(LOG, "a") as f:
    f.write(which + "\n")
if MODE == "stand-in":
    json.dump({"model": MODEL, "cost_usd": COST, "startup": {"tools": [], "plugins": [], "mcp_servers": []},
               "answers": entries, "other_count": 0}, sys.stdout)
else:
    for rec in ({"type": "system", "subtype": "init", "model": MODEL, "tools": [], "plugins": [], "mcp_servers": []},
                {"type": "assistant", "message": {"model": MODEL, "content": []}},
                {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": COST,
                 "result": json.dumps({"answers": entries, "other_count": 0})}):
        print(json.dumps(rec))
"""


class FullRound(Base):
    """A full round (--passes 2) over this checkout's 22 reference documents, with a stand-in judge
    that answers every reference right except for the faults it is given."""

    COST = 0.04

    def round(self, faults, mode="stand-in"):
        prog = os.path.join(self.tmp, "ref-judge")
        self.calls_log = os.path.join(self.tmp, "ref-calls.txt")
        write(prog, REF_JUDGE % {"root": THIS_REPO, "faults": list(faults), "mode": mode, "log": self.calls_log,
                                 "model": MODEL, "cost": self.COST})
        os.chmod(prog, 0o755)
        env = dict(os.environ)
        if mode == "stand-in":
            env["AB_JUDGE"] = prog
        else:
            env.pop("AB_JUDGE", None)
            env["CLAUDE_BIN"] = prog
        out = os.path.join(self.tmp, "results")
        p = subprocess.run([sys.executable, "-I", JUDGE_PY, "validate", "--out", out, "--passes", "2", "--cap", "4"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, env=env,
                           cwd=self.tmp)
        with open(os.path.join(out, "validate-1.json")) as f:
            return p, json.load(f)

    def judged(self):
        with open(self.calls_log) as f:
            return f.read().split()

    def mismatch_lines(self, p):
        return [ln for ln in p.stdout.splitlines() if ln.startswith("MISMATCH")]

    def test_the_round_covers_all_22_references(self):
        p, r = self.round([])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual((r["calls"], len(r["runs"]), r["all_matched"]), (44, 44, True))
        self.assertEqual(len({(x["fixture"], x["reference"]) for x in r["runs"]}), 22)
        self.assertIsNone(r["stopped_by_repeated_fault"])

    def assert_stopped_at_the_second_planner_reference(self, p, r, key):
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertLessEqual(r["calls"], 12)
        self.assertEqual(r["calls"], 9)
        self.assertEqual(len(self.judged()), 9)
        self.assertEqual([(x["fixture"], x["reference"], x["pass"]) for x in r["runs"]],
                         [("sp-control", "minimal", 1), ("sp-control", "minimal", 2),
                          ("sp-control", "missing-required", 1)])
        self.assertEqual(len(self.mismatch_lines(p)), 3, p.stdout)
        self.assertIn("judge: stopping the round: the same fault (%s) on two references, sp-control minimal and "
                      "sp-control missing-required pass 1; rejections:" % key, p.stdout)
        self.assertIn("stopped: the same fault on two references", p.stdout)
        self.assertEqual(r["stopped_by_repeated_fault"],
                         {"reason": key, "references": [{"fixture": "sp-control", "reference": "minimal"},
                                                        {"fixture": "sp-control", "reference": "missing-required"}]})
        self.assertFalse(r["stopped_by_judge_failure"])
        self.assertFalse(r["all_matched"])
        self.assertAlmostEqual(r["spent_usd"], 9 * self.COST)
        self.assertIn("total cost: $0.3600 over 9 judge call(s)", p.stdout)

    def test_a_wrong_severity_on_every_planner_answer_stops_at_the_second_planner_reference(self):
        p, r = self.round(["planner-severity"])
        self.assert_stopped_at_the_second_planner_reference(p, r, "bad-severity")

    def test_a_quote_paraphrased_everywhere_stops_at_the_second_reference(self):
        p, r = self.round(["paraphrase"])
        self.assert_stopped_at_the_second_planner_reference(p, r, "quote-not-found")

    def test_entries_without_severity_through_the_real_wrapper_stop_at_the_second_reference(self):
        p, r = self.round(["no-severity"], mode="claude")
        self.assert_stopped_at_the_second_planner_reference(p, r, "entry-lacks-field")
        self.assertIn("an answer entry lacks severity", p.stdout)

    def test_a_fault_on_one_reference_only_runs_the_whole_round(self):
        # SF1: the quote of sr-knob flags is paraphrased on every call of both passes.
        p, r = self.round(["paraphrase:sr-knob/flags"])
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertNotIn("stopping the round", p.stdout)
        lines = self.mismatch_lines(p)
        self.assertEqual([ln.split(":")[0] for ln in lines],
                         ["MISMATCH sr-knob flags pass 1", "MISMATCH sr-knob flags pass 2"])
        self.assertEqual((r["calls"], len(r["runs"])), (48, 44))
        self.assertEqual(len({(x["fixture"], x["reference"]) for x in r["runs"]}), 22)
        after = [x for x in r["runs"] if (x["fixture"], x["reference"]) > ("sr-knob", "flags")]
        self.assertEqual(len(after), 10)  # sr-knob silent, then sr-layer and sr-task (two each), both passes
        self.assertIsNone(r["stopped_by_repeated_fault"])
        self.assertFalse(r["stopped_by_judge_failure"])

    def test_two_different_faults_on_two_references_do_not_stop_the_round(self):
        p, r = self.round(["paraphrase:sp-knob/minimal", "unanswered:sr-knob/flags"])
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertNotIn("stopping the round", p.stdout)
        lines = self.mismatch_lines(p)
        self.assertEqual([ln.split(":")[0] for ln in lines],
                         ["MISMATCH sp-knob minimal pass 1", "MISMATCH sp-knob minimal pass 2",
                          "MISMATCH sr-knob flags pass 1", "MISMATCH sr-knob flags pass 2"])
        self.assertIn("quote not found", lines[0])
        self.assertIn("unanswered", lines[2])
        self.assertEqual((r["calls"], len(r["runs"])), (52, 44))
        self.assertIsNone(r["stopped_by_repeated_fault"])


if __name__ == "__main__":
    unittest.main()
