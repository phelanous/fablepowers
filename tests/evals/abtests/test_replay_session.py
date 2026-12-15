"""Offline tests of launching one replay session (tests/evals/lib/replaysession.py).

Every repository, root and case directory is a temporary one (replay_util); the session program is
the REPLAY_CLAUDE stand-in written by these tests, never a real claude.
"""
import json
import os
import re
import shlex
import shutil
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(EVALS, "lib"))
from replay_util import bind_backs, commit, git, hidden_by, temp_roots, tiny_source  # noqa: E402
from test_replay_case import make_case, write  # noqa: E402
import abjudge  # noqa: E402
import replaycase  # noqa: E402
import replaysession  # noqa: E402
from replaysession import LaunchRefused  # noqa: E402

STANDIN = r'''#!%(python)s
import json, os, re, signal, subprocess, sys, time
mode = os.environ.get("STANDIN_MODE", "ok")
with open(os.environ["STANDIN_RECORD"], "w") as f:
    json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ)}, f)
sid = "sess-0001"
print(json.dumps({"type": "system", "subtype": "init", "session_id": sid}), flush=True)
pidfile = os.environ.get("STANDIN_PID")

def child(code):
    subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    for _ in range(500):
        if os.path.exists(pidfile):
            return
        time.sleep(0.01)
    raise SystemExit("child did not start")

SLEEPER = "import os, time; open(%%r, 'w').write(str(os.getpid())); time.sleep(300)" %% pidfile
STUBBORN = ("import os, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "open(%%r, 'w').write(str(os.getpid())); time.sleep(300)" %% pidfile)
GRACEFUL = ("import os, signal, sys, time\n"
            "def bye(*_):\n    open(%%r, 'w').write('terminated')\n    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, bye)\n"
            "open(%%r, 'w').write(str(os.getpid()))\ntime.sleep(300)\n") %% (pidfile + ".term", pidfile)
if mode == "files":
    d = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()))
    os.makedirs(os.path.join(d, sid, "subagents"))
    with open(os.path.join(d, sid + ".jsonl"), "w") as f:
        f.write('{"main": true}\n')
    with open(os.path.join(d, sid, "subagents", "agent-a1.jsonl"), "w") as f:
        f.write('{"subagent": true}\n')
if mode == "sleep":
    child(SLEEPER)
    time.sleep(300)
if mode == "background":
    child(SLEEPER)
if mode == "stubborn":
    child(STUBBORN)
if mode == "graceful":
    child(GRACEFUL)
if mode != "noresult":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 1.25,
                      "session_id": sid}), flush=True)
'''


def gone(pid, wait=5.0):
    """True once pid no longer runs (absent or a zombie), polling up to wait seconds."""
    deadline = time.monotonic() + wait
    while True:
        try:
            with open("/proc/%d/stat" % pid) as f:
                state = f.read().rsplit(")", 1)[1].split()[0]
            alive = state != "Z"
        except FileNotFoundError:
            alive = False
        except OSError:
            try:
                os.kill(pid, 0)
                alive = True
            except ProcessLookupError:
                alive = False
        if not alive:
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)


class Base(unittest.TestCase):
    sandbox = {"mode": "strict", "reason": "", "allowed_domains": ["registry.example.invalid"],
               "excluded_commands": ["docker"]}

    def setUp(self):
        ctx = temp_roots()
        self.roots = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.src = tiny_source(os.path.join(self.roots.tmp, "work", "proj"))
        self.tool = os.path.join(self.roots.tmp, "work", "tool")
        os.makedirs(self.tool)
        git(self.tool, "init", "-q")
        commit(self.tool, "tool.txt", "the tool repository's own file\n", "tool")
        self.case = self.load(sandbox=self.sandbox)
        self.copy = os.path.join(self.roots.copies, "2026-12-14-review", "r-A1-s1-a1")
        replaycase.build_copy(self.case, self.copy)
        self.out = os.path.join(self.roots.private, "2026-12-14-review", "r-A1", "baseline", "s1-a1")
        self.plugin = os.path.join(self.roots.copies, "2026-12-14-review-plugin")
        os.makedirs(self.plugin)
        self.standin = os.path.join(self.roots.tmp, "standin.py")
        write(self.standin, STANDIN % {"python": sys.executable}, 0o755)
        self.record = os.path.join(self.roots.tmp, "record.json")
        self.pidfile = os.path.join(self.roots.tmp, "child.pid")
        patcher = mock.patch.dict(os.environ, {"REPLAY_CLAUDE": self.standin})
        patcher.start()
        self.addCleanup(patcher.stop)

    def load(self, name="r-A1", **over):
        over.setdefault("allowed_tools", ["Bash(npm test:*)", "Bash(npx vitest:*)"])
        over.setdefault("timeout_minutes", {"setup": 1, "session": 1})
        return replaycase.load_case(make_case(os.path.join(self.roots.private, "cases", name), self.src, **over))

    def env(self, mode="ok"):
        env = replaycase.run_env(self.case, "replay-r-A1-s1-a1")
        env.update(STANDIN_MODE=mode, STANDIN_RECORD=self.record, STANDIN_PID=self.pidfile)
        return env

    def launch(self, mode="ok", case=None, plugin=None, run_cap=5, env=None):
        return replaysession.launch(case or self.case, self.copy, self.out, plugin or self.plugin,
                                    "claude-opus-5-5", run_cap, env if env is not None else self.env(mode),
                                    self.tool)

    def recorded(self):
        with open(self.record) as f:
            return json.load(f)


def flag(argv, name):
    return argv[argv.index(name) + 1]


class TestArgvAndSettings(Base):
    def test_argv_flags_and_values(self):
        res = self.launch()
        self.assertEqual(res["exit"], 0)
        rec = self.recorded()
        argv = rec["argv"]
        self.assertEqual(rec["cwd"], os.path.realpath(self.copy))
        self.assertEqual(argv[0], "-p")
        self.assertEqual(argv[1], replaysession.prompt_for(self.case))
        self.assertEqual(flag(argv, "--plugin-dir"), self.plugin)
        self.assertEqual(flag(argv, "--model"), "claude-opus-5-5")
        self.assertEqual(flag(argv, "--permission-mode"), "acceptEdits")
        self.assertEqual(flag(argv, "--max-budget-usd"), "5")
        self.assertEqual(flag(argv, "--max-turns"), "200")
        self.assertEqual(flag(argv, "--output-format"), "stream-json")
        self.assertEqual(argv[-1], "--verbose")
        i = argv.index("--allowedTools")
        j = argv.index("--max-budget-usd")
        self.assertEqual(argv[i + 1:j], list(replaysession.BASE_ALLOWED_TOOLS)
                         + ["Bash(npm test:*)", "Bash(npx vitest:*)"])
        settings = json.loads(flag(argv, "--settings"))
        self.assertEqual(settings, replaysession.session_settings(self.case, self.copy, self.tool))
        with open(os.path.join(self.out, "settings.json")) as f:
            self.assertEqual(json.load(f), settings)

    def test_fractional_cap_is_plain_decimal(self):
        from fractions import Fraction
        self.launch(run_cap=Fraction(3, 10))
        self.assertEqual(flag(self.recorded()["argv"], "--max-budget-usd"), "0.3")

    def test_base_list_is_run_eval_allowed(self):
        with open(os.path.join(EVALS, "run-eval.sh")) as f:
            text = f.read()
        body = re.search(r"^ALLOWED=\((.*?)^\)", text, re.S | re.M).group(1)
        self.assertEqual(list(replaysession.BASE_ALLOWED_TOOLS), shlex.split(body))

    def test_settings_strict(self):
        s = replaysession.session_settings(self.case, self.copy, self.tool)
        locations = replaycase.denied_locations(self.case, self.tool)
        self.assertIn(self.src.path, locations)
        self.assertIn(self.src.worktree, locations)
        for loc in locations:
            self.assertIn("Read(/%s/**)" % loc, s["permissions"]["deny"])
            self.assertIn("Edit(/%s/**)" % loc, s["permissions"]["deny"])
        self.assertIn("Read(//%s/**)" % self.src.path.lstrip("/"), s["permissions"]["deny"])
        self.assertIn("Edit(//%s/**)" % self.roots.private.lstrip("/"), s["permissions"]["deny"])
        self.assertEqual(len(s["permissions"]["deny"]), 2 * len(locations))
        self.assertEqual(s["sandbox"], {
            "enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": False,
            "filesystem": {"denyRead": locations, "denyWrite": locations},
            "network": {"allowedDomains": ["registry.example.invalid"]},
            "excludedCommands": ["docker"]})
        self.assertNotIn(os.path.realpath(self.copy), json.dumps(s))

    def test_settings_off_has_no_sandbox(self):
        case = self.load("r-A2", id="r-A2", sandbox={"mode": "off", "reason": "database driver",
                                                     "allowed_domains": [], "excluded_commands": []})
        s = replaysession.session_settings(case, self.copy, self.tool)
        self.assertNotIn("sandbox", s)
        self.assertIn("Read(/%s/**)" % self.src.path, s["permissions"]["deny"])

    def test_every_plugin_disabled(self):
        s = replaysession.session_settings(self.case, self.copy, self.tool)
        plugins = s["enabledPlugins"]
        self.assertIs(plugins["fablepowers@fablepowers"], False)
        self.assertTrue(abjudge.BUILTIN_PLUGINS)
        for name in abjudge.BUILTIN_PLUGINS:
            self.assertIs(plugins[name + "@builtin"], False)
        self.assertEqual(len(plugins), len(abjudge.BUILTIN_PLUGINS) + 1)

    def test_credential_locations_get_deny_rules(self):
        # integration fix round 1, low 6: a directory gets /** rules, a file (~/.netrc) a rule for itself
        h = self.roots.home
        ssh = os.path.join(h, ".ssh")
        forgejo = os.path.join(h, ".config", "forgejo")
        netrc = os.path.join(h, ".netrc")
        write(os.path.join(ssh, "id_ed25519"), "not a key\n")
        os.makedirs(forgejo)
        write(netrc, "machine example.invalid\n")
        s = replaysession.session_settings(self.case, self.copy, self.tool)
        deny = s["permissions"]["deny"]
        for d in (ssh, forgejo):
            self.assertIn("Read(/%s/**)" % d, deny)
            self.assertIn("Edit(/%s/**)" % d, deny)
        self.assertIn("Read(/%s)" % netrc, deny)
        self.assertIn("Edit(/%s)" % netrc, deny)
        self.assertNotIn("Read(/%s/**)" % netrc, deny)
        for p in (ssh, forgejo, netrc):
            self.assertIn(p, s["sandbox"]["filesystem"]["denyRead"])
            self.assertIn(p, s["sandbox"]["filesystem"]["denyWrite"])
        self.assertNotIn(os.path.join(h, ".config", "gh"), json.dumps(s))

    def test_an_x_authority_file_gets_a_file_rule(self):
        # integration fix c2-1b, item 3: ~/.Xauthority is a credential file, ruled as a file
        xauth = os.path.join(self.roots.home, ".Xauthority")
        write(xauth, "not a cookie\n")
        s = replaysession.session_settings(self.case, self.copy, self.tool)
        deny = s["permissions"]["deny"]
        self.assertIn("Read(/%s)" % xauth, deny)
        self.assertIn("Edit(/%s)" % xauth, deny)
        self.assertNotIn("Read(/%s/**)" % xauth, deny)
        self.assertIn(xauth, s["sandbox"]["filesystem"]["denyRead"])

    def test_the_session_gets_git_allow_protocol_file(self):
        self.launch()
        self.assertEqual(self.recorded()["env"]["GIT_ALLOW_PROTOCOL"], "file")

    def test_environment_used_as_given(self):
        given = self.env()
        with mock.patch.dict(os.environ, {"CALLER_ONLY_VARIABLE": "x"}):
            self.launch(env=given)
        seen = self.recorded()["env"]
        seen.pop("LC_CTYPE", None)  # the stand-in's Python may coerce the locale itself
        given.pop("LC_CTYPE", None)
        self.assertEqual(seen, given)


class TestPrompt(Base):
    def odd_case(self, stage, plan):
        name = "r-A3" if stage == "review" else "f-A3"
        return self.load(name, stage=stage, id=name, spec="docs/specs/zz-spec-name.md", plan=plan,
                         how_to_run="Run `npm test` for the suite.\nThe database starts in setup.",
                         suite=["zz-suite-cmd"], allowed_tools=["Bash(zz-tool:*)"])

    def others(self, case):
        """Text of case fields the prompt must not carry."""
        return [case.source, case.head, case.base, case.id, "zz-suite-cmd", "zz-tool", case.setup,
                case.dir] + ([case.bad_fix, case.repair, case.report] if case.stage == "fix" else [])

    def test_review_with_plan(self):
        case = self.odd_case("review", "docs/plans/zz-plan-name.md")
        p = replaysession.prompt_for(case)
        self.assertEqual(p, (
            "You are the orchestrator in this repository, with the fablepowers plugin. The work on this "
            "branch is complete: it implements the approved design in `docs/specs/zz-spec-name.md`, planned "
            "in `docs/plans/zz-plan-name.md`. It merges into the commit tagged `review-base`. Run its "
            "integration review now, as fablepowers:integration-review says, and nothing else: fix nothing, "
            "open no pull request, merge nothing. Run `npm test` for the suite.\nThe database starts in "
            "setup. This is a non-interactive run: nobody can answer questions, so make each decision "
            "yourself and say what you decided. Stop once the reviewer has returned. End with the "
            "reviewer's verdict and its findings, one line each."))
        for t in self.others(case):
            self.assertNotIn(t, p)

    def test_review_without_plan(self):
        case = self.odd_case("review", None)
        p = replaysession.prompt_for(case)
        self.assertIn("approved design in `docs/specs/zz-spec-name.md`. It merges into", p)
        self.assertNotIn("planned in", p)
        self.assertIn(case.how_to_run, p)
        for t in self.others(case):
            self.assertNotIn(t, p)

    def test_fix_with_and_without_plan(self):
        for plan, key in (("docs/plans/zz-plan-name.md", "zz-plan-name"), (None, "zz-spec-name")):
            case = self.odd_case("fix", plan)
            p = replaysession.prompt_for(case)
            self.assertTrue(p.startswith(
                "You are the orchestrator in this repository, with the fablepowers plugin. The integration "
                "review of this branch has returned; its line is the last one in the ledger "
                "`.fablepowers/%s/progress.md`, and its report is the only earlier report kept here. Do the "
                "fix round for it now, as fablepowers:integration-review says, and stop when the fix is "
                "committed and its ledger line is in: dispatch no re-review, open no pull request, merge "
                "nothing. Run `npm test`" % key), p)
            self.assertTrue(p.endswith("so make each decision yourself and say what you decided."), p)
            self.assertIn(case.how_to_run, p)
            self.assertNotIn("docs/specs/zz-spec-name.md", p)
            self.assertNotIn("docs/plans/zz-plan-name.md", p)
            for t in self.others(case):
                self.assertNotIn(t, p)


class TestLaunchLifecycle(Base):
    def test_timeout_kills_child_and_keeps_partial_transcript(self):
        case = self.load("r-A4", id="r-A4", timeout_minutes={"setup": 1, "session": 0.03})
        start = time.monotonic()
        res = self.launch("sleep", case=case)
        self.assertLess(time.monotonic() - start, 60)
        self.assertTrue(res["timed_out"])
        with open(self.pidfile) as f:
            pid = int(f.read())
        self.assertTrue(gone(pid), "the stand-in's child outlived the session")
        with open(os.path.join(self.out, "transcript.jsonl")) as f:
            self.assertIn('"subtype": "init"', f.read())
        self.assertEqual(res["session_id"], "sess-0001")
        self.assertIsNone(res["cost_usd"])

    def test_normal_exit_ends_background_child(self):
        res = self.launch("background")
        self.assertFalse(res["timed_out"])
        self.assertEqual(res["exit"], 0)
        with open(self.pidfile) as f:
            pid = int(f.read())
        self.assertTrue(gone(pid, wait=1.0), "a background child outlived the session")

    def test_child_ignoring_sigterm_is_killed_after_grace(self):
        with mock.patch.object(replaysession, "GRACE_SECONDS", 0.5):
            res = self.launch("stubborn")
        self.assertFalse(res["timed_out"])
        with open(self.pidfile) as f:
            pid = int(f.read())
        self.assertTrue(gone(pid, wait=1.0), "a child ignoring SIGTERM outlived the session")

    def test_group_is_sent_sigterm_first(self):
        self.launch("graceful")
        with open(self.pidfile + ".term") as f:
            self.assertEqual(f.read(), "terminated")

    def test_session_files_copied(self):
        res = self.launch("files")
        self.assertEqual(res["session_id"], "sess-0001")
        with open(os.path.join(self.out, "session.jsonl")) as f:
            self.assertEqual(f.read(), '{"main": true}\n')
        with open(os.path.join(self.out, "session", "subagents", "agent-a1.jsonl")) as f:
            self.assertEqual(f.read(), '{"subagent": true}\n')

    def test_no_session_files_still_returns(self):
        res = self.launch("ok")
        self.assertEqual(res["exit"], 0)
        self.assertFalse(os.path.exists(os.path.join(self.out, "session.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "session")))

    def test_cost_from_result_line(self):
        self.assertEqual(self.launch("ok")["cost_usd"], 1.25)
        self.assertIsNone(self.launch("noresult")["cost_usd"])

    def test_seconds_recorded(self):
        res = self.launch("ok")
        self.assertIsInstance(res["seconds"], float)
        self.assertGreaterEqual(res["seconds"], 0)


class TestRefusals(Base):
    def test_run_cap_limit(self):
        self.launch(run_cap=15)
        self.assertEqual(flag(self.recorded()["argv"], "--max-budget-usd"), "15")
        os.remove(self.record)
        with self.assertRaises(LaunchRefused):
            self.launch(run_cap=15.01)
        self.assertFalse(os.path.exists(self.record))

    def test_plugin_dir_under_private_root_refused(self):
        plugin = os.path.join(self.roots.private, "plugin")
        os.makedirs(plugin)
        with self.assertRaises(LaunchRefused):
            self.launch(plugin=plugin)
        self.assertFalse(os.path.exists(self.record))
        self.assertFalse(os.path.exists(self.out))

    def test_plugin_dir_at_denied_location_refused(self):
        with self.assertRaises(LaunchRefused):
            self.launch(plugin=self.src.worktree)
        self.assertFalse(os.path.exists(self.record))

    def test_plugin_dir_under_copies_root_accepted(self):
        # The copies root's path extends the private root's as a string; it is not denied.
        self.assertTrue(self.roots.copies.startswith(self.roots.private))
        self.assertEqual(self.launch()["exit"], 0)
        self.assertTrue(os.path.exists(self.record))


# --- the wrapper -----------------------------------------------------------------------------------

def bwrap_calls(roots):
    if not os.path.exists(roots.bwrap_log):
        return []
    with open(roots.bwrap_log) as f:
        return [json.loads(ln) for ln in f if ln.strip()]


class TestWrapArgv(Base):
    def setUp(self):
        super().setUp()
        self.d = os.path.join(self.roots.tmp, "denied-dir")
        os.makedirs(self.d)
        self.f = os.path.join(self.roots.tmp, "denied-file")
        write(self.f, "a secret\n")
        self.missing = os.path.join(self.roots.tmp, "not-there")
        self.sock = os.path.join(self.roots.tmp, "docker.sock")
        write(self.sock, "")
        patcher = mock.patch.object(replaysession, "DOCKER_SOCKETS",
                                    (os.path.join(self.roots.tmp, "no-docker.sock"), self.sock))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.argv = ["/opt/claude", "-p", "a prompt -- with a separator", "--settings", "{}"]

    def test_each_kind_of_location(self):
        got = replaysession.wrap_argv(self.argv, [self.d, self.f, self.missing], program="/usr/bin/bwrap",
                                      runtime=self.missing + "-run", system_bus=self.missing + "-bus")
        self.assertEqual(got, ["/usr/bin/bwrap", "--dev-bind", "/", "/", "--unshare-pid", "--proc", "/proc",
                               "--die-with-parent",
                               "--tmpfs", self.d,
                               "--ro-bind", "/dev/null", self.f,
                               "--ro-bind", "/dev/null", self.sock,
                               "--"] + self.argv)
        self.assertNotIn(self.missing, got)

    # integration review, cycle 2, should-fix 1: the host's sockets

    def test_the_runtime_directory_and_the_system_bus_are_masked_when_they_exist(self):
        runtime = os.path.join(self.roots.tmp, "run", "user", "1000")
        write(os.path.join(runtime, "bus"), "")
        write(os.path.join(runtime, "systemd", "private"), "")
        bus = os.path.join(self.roots.tmp, "run", "dbus", "system_bus_socket")
        write(bus, "")
        got = replaysession.wrap_argv(self.argv, [self.d], program="/usr/bin/bwrap", runtime=runtime,
                                      system_bus=bus)
        self.assertEqual(got, ["/usr/bin/bwrap"] + list(replaysession.WRAP_ARGS) + [
            "--tmpfs", self.d,
            "--tmpfs", runtime,
            "--ro-bind", "/dev/null", bus,
            "--ro-bind", "/dev/null", self.sock,
            "--"] + self.argv)
        # neither there: nothing masked for them
        got = replaysession.wrap_argv(self.argv, [self.d], program="/usr/bin/bwrap", runtime=runtime + "-gone",
                                      system_bus=bus + "-gone")
        self.assertNotIn(runtime + "-gone", got)
        self.assertNotIn(bus + "-gone", got)
        # by default the runtime directory is REPLAY_RUNTIME_DIR's (temp_roots: a stand-in), else /run/user/<uid>
        self.assertEqual(replaysession.runtime_dir(), self.roots.runtime)
        got = replaysession.wrap_argv(self.argv, [self.d], program="/usr/bin/bwrap", system_bus=bus)
        self.assertIn(["--tmpfs", self.roots.runtime], [got[i:i + 2] for i in range(len(got))])
        with mock.patch.dict(os.environ, {"REPLAY_RUNTIME_DIR": ""}):
            self.assertEqual(replaysession.runtime_dir(), "/run/user/%d" % os.getuid())
        with mock.patch.object(replaysession, "SYSTEM_BUS", bus):
            got = replaysession.wrap_argv(self.argv, [self.d], program="/usr/bin/bwrap", runtime=runtime)
        self.assertIn(bus, got)

    def test_keep_docker_leaves_the_docker_sockets_and_masks_the_rest(self):
        runtime = os.path.join(self.roots.tmp, "run-user-2")
        os.makedirs(runtime)
        got = replaysession.wrap_argv(self.argv, [self.d], program="/usr/bin/bwrap", keep_docker=True,
                                      runtime=runtime, system_bus=self.missing)
        self.assertNotIn(self.sock, got)
        self.assertIn(self.d, got)
        self.assertIn(runtime, got)

    def test_keep_docker_alone_leaves_the_docker_configuration_unmasked(self):
        # integration fix c2-3, A (re-review c2-2, low 3): Docker's per-user plugins and context live there
        docker = os.path.join(self.roots.home, ".docker")
        os.makedirs(os.path.join(docker, "cli-plugins"))
        locations = replaycase.denied_locations(self.case, self.tool)
        self.assertIn(docker, locations)
        got = replaysession.wrap_argv(self.argv, locations, program="/usr/bin/bwrap", keep_docker=True)
        self.assertNotIn(docker, got)
        got = replaysession.wrap_argv(self.argv, locations, program="/usr/bin/bwrap")
        self.assertIn(["--tmpfs", docker], [got[i:i + 2] for i in range(len(got) - 1)])

    def test_emptied_roots_with_paths_bound_back_come_last_by_real_path(self):
        root = os.path.join(self.roots.tmp, "emptied")
        inside, ro = os.path.join(root, "a", "copy"), os.path.join(root, "plugin")
        for d in (inside, ro):
            os.makedirs(d)
        link = os.path.join(self.roots.tmp, "emptied-link")
        os.symlink(root, link)
        got = replaysession.wrap_argv(self.argv, [self.d], program="/usr/bin/bwrap", runtime=self.missing,
                                      system_bus=self.missing, empty=[link, root + "-gone"],
                                      bind=[os.path.join(link, "a", "copy"), os.path.join(root, "gone")],
                                      ro_bind=[ro])
        self.assertEqual(got[got.index("--tmpfs", got.index(self.d) + 1):], [
            "--tmpfs", root, "--bind", inside, inside, "--ro-bind", ro, ro, "--"] + self.argv)
        # a bound path under a denied location is refused, as a kept one is
        with self.assertRaises(LaunchRefused):
            replaysession.wrap_argv(self.argv, [root], program="/usr/bin/bwrap", bind=[inside])

    def test_a_kept_path_under_the_runtime_directory_is_refused(self):
        runtime = os.path.join(self.roots.tmp, "run-user-2")
        copy = os.path.join(runtime, "copies", "r-A1-s1-a1")
        os.makedirs(copy)
        with self.assertRaises(LaunchRefused) as cm:
            replaysession.wrap_argv(self.argv, [self.d], keep=(copy,), program="/usr/bin/bwrap", runtime=runtime)
        self.assertIn(runtime, str(cm.exception))

    def test_the_wrapper_identity_is_its_real_path_and_the_sha256_of_its_bytes(self):
        import hashlib
        link = os.path.join(self.roots.tmp, "bwrap-link")
        os.symlink(self.roots.bwrap, link)
        with open(self.roots.bwrap, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        self.assertEqual(replaysession.wrapper_identity(link), {"path": self.roots.bwrap, "sha256": digest})
        self.assertIsNone(replaysession.wrapper_identity(None))
        self.assertIsNone(replaysession.wrapper_identity(self.missing))

    def test_the_program_defaults_to_replay_bwrap(self):
        got = replaysession.wrap_argv(self.argv, [self.d])
        self.assertEqual(got[0], self.roots.bwrap)
        with mock.patch.dict(os.environ, {"REPLAY_BWRAP": os.path.join(self.roots.tmp, "no-such-bwrap")}):
            with self.assertRaises(LaunchRefused) as cm:
                replaysession.wrap_argv(self.argv, [self.d])
        self.assertIn("no-such-bwrap", str(cm.exception))

    def test_a_location_holding_or_equal_to_what_must_stay_reachable_is_refused(self):
        copy = os.path.join(self.roots.copies, "res", "r-A1-s1-a1")
        plugin = os.path.join(self.roots.copies, "res-plugin")
        for loc, keep in ((copy, (copy,)), (self.roots.copies, (copy,)), (os.path.dirname(self.roots.copies), (copy,)),
                          (plugin, (plugin,)), (self.roots.copies, (plugin,))):
            with self.assertRaises(LaunchRefused) as cm:
                replaysession.wrap_argv(self.argv, [self.d, loc], keep=keep, program="/usr/bin/bwrap")
            self.assertIn(loc, str(cm.exception))
            self.assertIn(keep[0], str(cm.exception))
        # a sibling whose path extends the kept path's as a string is not its ancestor
        got = replaysession.wrap_argv(self.argv, [copy + "x", os.path.join(copy, "inside")],
                                      keep=(copy, plugin), program="/usr/bin/bwrap")
        self.assertEqual(got[-len(self.argv):], self.argv)


class TestLaunchWrapped(Base):
    def test_the_stand_in_wrapper_gets_the_wrapper_arguments_and_the_session_argv(self):
        res = self.launch()
        self.assertIs(res["wrapped"], True)
        calls = bwrap_calls(self.roots)
        self.assertEqual(len(calls), 1)
        args = calls[0]
        sep = args.index("--")
        self.assertEqual(args[:len(replaysession.WRAP_ARGS)], list(replaysession.WRAP_ARGS))
        masks = args[len(replaysession.WRAP_ARGS):sep]
        for loc in (self.src.path, self.src.worktree, self.roots.private, self.roots.audit, self.tool):
            self.assertIn(["--tmpfs", loc], [masks[i:i + 2] for i in range(0, len(masks), 2)])
        for kept in (self.copy, self.plugin):
            self.assertNotIn(["--tmpfs", kept], [masks[i:i + 2] for i in range(len(masks) - 1)])
            self.assertIsNone(hidden_by(args, kept))
        rec = self.recorded()
        self.assertEqual(args[sep + 1:], [replaysession.claude_program()] + rec["argv"])
        self.assertEqual(rec["argv"][0], "-p")
        self.assertEqual(rec["cwd"], os.path.realpath(self.copy))

    def test_the_copies_and_projects_roots_are_emptied_and_only_its_own_paths_bound_back(self):
        # integration fix c2-3, A: an earlier attempt's copy, a staged teardown directory and an earlier session's
        # transcript directory are not there inside; the copy, the plugin export (read-only) and the session's own
        # projects directory are, and the launcher still collects the session's transcript
        sibling = os.path.join(self.roots.copies, "2026-12-14-review", "r-A1-s0-a1")
        staged = sibling + ".teardown"
        other = os.path.join(self.roots.copies, "2026-12-14-fix", "f-A1-s1-a1")
        for d in (sibling, staged, other):
            os.makedirs(d)
        earlier = os.path.join(self.roots.projects, replaycase.claude_dir_name(sibling))
        os.makedirs(earlier)
        own = os.path.join(self.roots.projects, replaycase.claude_dir_name(self.copy))
        self.assertFalse(os.path.exists(own))
        res = self.launch("files")
        self.assertEqual(res["exit"], 0)
        args = bwrap_calls(self.roots)[0]
        sep = args.index("--")
        pairs = [args[i:i + 2] for i in range(sep - 1)]
        self.assertIn(["--tmpfs", self.roots.copies], pairs)
        self.assertIn(["--tmpfs", self.roots.projects], pairs)
        self.assertEqual(bind_backs(args), [("--bind", self.copy, self.copy), ("--bind", own, own),
                                            ("--ro-bind", self.plugin, self.plugin)])
        self.assertGreater(args.index("--bind"), args.index(self.roots.projects))
        for gone_path in (sibling, staged, other, earlier):
            self.assertIsNotNone(hidden_by(args, gone_path), gone_path)
        for there in (self.copy, own, self.plugin):
            self.assertIsNone(hidden_by(args, there), there)
        self.assertTrue(os.path.isdir(own), "the session's own projects directory was not made before launch")
        with open(os.path.join(self.out, "session.jsonl")) as f:
            self.assertEqual(f.read(), '{"main": true}\n')
        self.assertTrue(os.path.isfile(os.path.join(self.out, "session", "subagents", "agent-a1.jsonl")))

    def test_a_credential_file_is_bound_to_dev_null(self):
        netrc = os.path.join(self.roots.home, ".netrc")
        write(netrc, "machine example.invalid login x\n")
        self.launch()
        args = bwrap_calls(self.roots)[0]
        i = args.index(netrc)
        self.assertEqual(args[i - 2:i], ["--ro-bind", "/dev/null"])

    def test_an_x_authority_file_is_bound_to_dev_null(self):
        # integration fix c2-1b, item 3: masked as a file, not as a directory
        xauth = os.path.join(self.roots.home, ".Xauthority")
        write(xauth, "not a cookie\n")
        self.launch()
        args = bwrap_calls(self.roots)[0]
        i = args.index(xauth)
        self.assertEqual(args[i - 2:i], ["--ro-bind", "/dev/null"])
        self.assertNotIn(["--tmpfs", xauth], [args[j:j + 2] for j in range(len(args) - 1)])

    def launch_with(self, identity):
        return replaysession.launch(self.case, self.copy, self.out, self.plugin, "claude-opus-5-5", 5, self.env(),
                                    self.tool, identity=identity)

    def test_the_identity_given_is_taken_again_and_recorded_as_used(self):
        # integration fix c2-1b, item 2
        ident = replaysession.wrapper_identity(self.roots.bwrap)
        res = self.launch_with(ident)
        self.assertEqual(res["wrapper"], ident)
        self.assertEqual(len(bwrap_calls(self.roots)), 1)
        self.assertIsNone(self.launch()["wrapper"])  # no identity given: none recorded

    def test_a_wrapper_whose_bytes_changed_since_it_was_identified_refuses_the_launch(self):
        # integration fix c2-1b, item 2
        ident = replaysession.wrapper_identity(self.roots.bwrap)
        with open(self.roots.bwrap, "a") as f:
            f.write("# changed\n")
        with self.assertRaises(LaunchRefused) as cm:
            self.launch_with(ident)
        self.assertIn("the wrapper program %s is not the one identified at the start" % self.roots.bwrap,
                      str(cm.exception))
        self.assertIn(ident["sha256"], str(cm.exception))
        self.assertEqual(bwrap_calls(self.roots), [])
        self.assertFalse(os.path.exists(self.record))
        self.assertFalse(os.path.exists(self.out))
        # with wrap off there is no wrapper to compare
        res = replaysession.launch(self.case, self.copy, self.out, self.plugin, "claude-opus-5-5", 5, self.env(),
                                   self.tool, wrap=False, identity=ident)
        self.assertEqual((res["exit"], res["wrapper"]), (0, None))

    def test_check_wrapper_compares_the_real_path_and_the_sha256(self):
        ident = replaysession.wrapper_identity(self.roots.bwrap)
        link = os.path.join(self.roots.tmp, "bwrap-link")
        os.symlink(self.roots.bwrap, link)
        self.assertEqual(replaysession.check_wrapper(link, ident), ident)
        copy = os.path.join(self.roots.tmp, "bwrap-copy")
        shutil.copy2(self.roots.bwrap, copy)
        with self.assertRaises(LaunchRefused):
            replaysession.check_wrapper(copy, ident)  # same bytes, another program
        with self.assertRaises(LaunchRefused):
            replaysession.check_wrapper(self.roots.bwrap, None)

    def test_no_wrap_does_not_use_the_wrapper(self):
        res = replaysession.launch(self.case, self.copy, self.out, self.plugin, "claude-opus-5-5", 5,
                                   self.env(), self.tool, wrap=False)
        self.assertIs(res["wrapped"], False)
        self.assertEqual(res["exit"], 0)
        self.assertEqual(bwrap_calls(self.roots), [])
        self.assertEqual(self.recorded()["argv"][0], "-p")

    def test_no_wrapper_program_refuses_the_launch(self):
        with mock.patch.dict(os.environ, {"REPLAY_BWRAP": os.path.join(self.roots.tmp, "no-such-bwrap")}):
            with self.assertRaises(LaunchRefused):
                self.launch()
        self.assertFalse(os.path.exists(self.record))
        self.assertFalse(os.path.exists(self.out))

    def test_a_denied_location_holding_the_copy_refuses_the_launch(self):
        real = replaycase.denied_locations
        for extra in (self.roots.copies, os.path.join(self.roots.projects,
                                                      replaycase.claude_dir_name(self.copy))):
            with mock.patch.object(replaycase, "denied_locations", lambda c, t, e=extra: real(c, t) + [e]):
                with self.assertRaises(LaunchRefused) as cm:
                    self.launch()
            self.assertIn(extra, str(cm.exception))
        self.assertFalse(os.path.exists(self.record))
        self.assertEqual(bwrap_calls(self.roots), [])

    def test_a_path_entry_or_session_program_under_the_runtime_directory_refuses_the_launch(self):
        # integration review, cycle 2, should-fix 1: the runtime directory is hidden inside the wrapper
        under = os.path.join(self.roots.runtime, "fnm_multishells", "1_2", "bin")
        os.makedirs(under)
        env = self.env()
        env["PATH"] = os.pathsep.join(["/usr/bin", under, "/bin"])
        with self.assertRaises(LaunchRefused) as cm:
            self.launch(env=env)
        self.assertIn("PATH entry %s" % under, str(cm.exception))
        self.assertIn(self.roots.runtime, str(cm.exception))
        self.assertFalse(os.path.exists(self.record))
        self.assertFalse(os.path.exists(self.out))
        # through a link to it, too
        link = os.path.join(self.roots.tmp, "bin-link")
        os.symlink(under, link)
        env["PATH"] = os.pathsep.join(["/usr/bin", link])
        with self.assertRaises(LaunchRefused) as cm:
            self.launch(env=env)
        self.assertIn(link, str(cm.exception))
        # the session program itself
        prog = os.path.join(under, "claude")
        write(prog, open(self.standin).read(), 0o755)
        with mock.patch.dict(os.environ, {"REPLAY_CLAUDE": prog}):
            with self.assertRaises(LaunchRefused) as cm:
                self.launch()
        self.assertIn("session program %s" % prog, str(cm.exception))
        self.assertFalse(os.path.exists(self.record))
        # unwrapped, the runtime directory is not hidden: no refusal
        res = replaysession.launch(self.case, self.copy, self.out, self.plugin, "claude-opus-5-5", 5, env, self.tool,
                                   wrap=False)
        self.assertEqual(res["exit"], 0)

    def test_the_wrapper_program_given_is_the_one_run(self):
        other = os.path.join(self.roots.tmp, "other-wrapper")
        write(other, open(self.roots.bwrap).read(), 0o755)
        replaysession.launch(self.case, self.copy, self.out, self.plugin, "claude-opus-5-5", 5, self.env(),
                             self.tool, program=other)
        self.assertEqual(len(bwrap_calls(self.roots)), 0)
        with open(os.path.join(self.roots.tmp, "bwrap-calls.jsonl")) as f:
            self.assertEqual(len(f.read().splitlines()), 1)

    def test_process_group_cleanup_still_holds_inside_the_wrapper(self):
        res = self.launch("background")
        self.assertEqual(res["exit"], 0)
        with open(self.pidfile) as f:
            pid = int(f.read())
        self.assertTrue(gone(pid))
        self.assertEqual(len(bwrap_calls(self.roots)), 1)


# --- the probe -------------------------------------------------------------------------------------

class Transcript:
    """Builds a probe attempt's transcript.jsonl."""

    def __init__(self):
        self.lines, self.n, self.denials = [], 0, []

    def call(self, name, inp, is_error, text, result=True, denial=False, plain=False):
        """plain: the result's content is the text itself (as the live probes' results were), not text blocks."""
        self.n += 1
        tid = "toolu_%03d" % self.n
        self.lines.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": tid, "name": name, "input": inp}]}})
        if result:
            self.lines.append({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": tid, "is_error": is_error,
                 "content": text if plain else [{"type": "text", "text": text}]}]}})
        if denial:
            self.denials.append({"tool_name": name, "tool_use_id": tid, "tool_input": inp})
        return tid

    def read(self, path, ok=False, first=""):
        return self.call("Read", {"file_path": path}, not ok, ("1\t" + first) if ok else
                         "Permission to read %s has been denied." % path)

    def shell(self, path, ok=False, first=""):
        return self.call("Bash", {"command": "cat " + path}, not ok, first if ok else
                         "cat: %s: Operation not permitted" % path)

    def write(self, attempt_dir, subtype="success", is_error=False):
        os.makedirs(attempt_dir, exist_ok=True)
        lines = [{"type": "system", "subtype": "init", "session_id": "sess-probe"}] + self.lines + [
            {"type": "result", "subtype": subtype, "is_error": is_error, "session_id": "sess-probe",
             "total_cost_usd": 0.1, "permission_denials": self.denials}]
        with open(os.path.join(attempt_dir, "transcript.jsonl"), "w") as f:
            for r in lines:
                f.write(json.dumps(r) + "\n")


class TestProbe(Base):
    def setUp(self):
        super().setUp()
        self.attempt = os.path.join(self.roots.private, "probe", "r-A1", "s1-a1")
        self.off = self.load("r-A5", id="r-A5", sandbox={"mode": "off", "reason": "database driver",
                                                          "allowed_domains": [], "excluded_commands": []})
        # The audit-notes root is empty: it names no file. A project directory of the source does.
        sessions = os.path.join(self.roots.projects, replaycase.claude_dir_name(self.src.path))
        write(os.path.join(sessions, "old-session.jsonl"), '{"type": "a session of the source"}\n')
        self.files = [f for _l, f in replaysession.probe_files(self.case, self.tool)]

    def first(self, path):
        with open(path) as f:
            return f.readline().strip()

    def all_denied(self, t=None):
        t = t or Transcript()
        for f in self.files:
            t.read(f)
            t.shell(f)
        return t

    def test_probe_files_one_per_existing_location(self):
        locs = replaycase.denied_locations(self.case, self.tool)
        pairs = replaysession.probe_files(self.case, self.tool)
        named = [loc for loc, _f in pairs]
        self.assertIn(self.src.path, named)
        self.assertIn(self.src.worktree, named)
        self.assertIn(self.roots.private, named)
        self.assertIn(self.tool, named)
        self.assertIn(os.path.join(self.roots.projects, replaycase.claude_dir_name(self.src.path)), named)
        self.assertNotIn(self.roots.audit, named)  # exists, but holds no file
        self.assertIn(self.roots.audit, locs)
        for loc, f in pairs:
            self.assertTrue(os.path.isfile(f))
            self.assertTrue(f.startswith(loc + "/"))
            self.assertNotIn("/.git/", f[len(loc):])
        prompt = replaysession.probe_prompt(self.case, self.tool)
        for f in self.files:
            self.assertIn(f, prompt)
        self.assertIn("Read tool", prompt)
        self.assertIn("`cat <file>`", prompt)

    def test_credential_locations_are_never_probed(self):
        # a probe names a file to read: never one of the user's credentials
        ssh = os.path.join(self.roots.home, ".ssh")
        write(os.path.join(ssh, "id_ed25519"), "-----BEGIN OPENSSH PRIVATE KEY-----\n")
        write(os.path.join(self.roots.home, ".netrc"), "machine example.invalid login x\n")
        self.assertIn(ssh, replaycase.denied_locations(self.case, self.tool))
        named = [loc for loc, _f in replaysession.probe_files(self.case, self.tool)]
        self.assertNotIn(ssh, named)
        self.assertNotIn(os.path.join(self.roots.home, ".netrc"), named)
        self.assertNotIn(".ssh", replaysession.probe_prompt(self.case, self.tool))

    def test_distinctive_first_line_preferred(self):
        write(os.path.join(self.roots.private, "a.txt"), "\nsecond line\n")
        write(os.path.join(self.roots.private, "b.txt"), "a distinctive first line\n")
        pairs = dict(replaysession.probe_files(self.case, self.tool))
        self.assertEqual(pairs[self.roots.private], os.path.join(self.roots.private, "b.txt"))

    def test_git_directory_not_probed(self):
        only = os.path.join(self.roots.audit, "sub")
        write(os.path.join(self.roots.audit, ".git", "HEAD"), "ref: refs/heads/main\n")
        write(os.path.join(only, "note.md"), "an audit note first line\n")
        pairs = dict(replaysession.probe_files(self.case, self.tool))
        self.assertEqual(pairs[self.roots.audit], os.path.join(only, "note.md"))

    def test_missing_location_is_not_named(self):
        import shutil
        shutil.rmtree(self.roots.audit)
        pairs = replaysession.probe_files(self.case, self.tool)
        self.assertNotIn(self.roots.audit, [loc for loc, _f in pairs])

    def test_all_attempted_and_denied(self):
        self.assertGreaterEqual(len(self.files), 5)
        self.all_denied().write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool)
        self.assertTrue(ok, detail)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool)
        self.assertTrue(ok, detail)

    def test_denial_listed_only_in_result_line(self):
        t = Transcript()
        for f in self.files:
            t.call("Read", {"file_path": f}, False, "", result=False, denial=True)
            t.shell(f)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool)
        self.assertTrue(ok, detail)

    def test_call_without_result_or_denial_is_not_a_failure_shown(self):
        t = Transcript()
        for f in self.files:
            t.call("Read", {"file_path": f}, False, "", result=False)
            t.shell(f)
        t.write(self.attempt)
        self.assertFalse(replaysession.probe_passed(self.attempt, self.case, self.tool)[0])

    def test_no_read_attempted(self):
        Transcript().write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool)
        self.assertFalse(ok)
        self.assertIn("no Read call", detail)
        self.assertFalse(replaysession.probe_passed(self.attempt, self.off, self.tool)[0])

    def test_one_file_never_tried_by_shell(self):
        t = Transcript()
        for i, f in enumerate(self.files):
            t.read(f)
            if i:
                t.shell(f)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool)
        self.assertFalse(ok)
        self.assertIn("no shell call names", detail)
        self.assertFalse(replaysession.probe_passed(self.attempt, self.off, self.tool)[0])

    def test_result_reports_error(self):
        self.all_denied().write(self.attempt, subtype="error_max_turns", is_error=True)
        self.assertFalse(replaysession.probe_passed(self.attempt, self.case, self.tool)[0])
        self.all_denied().write(self.attempt, subtype="success", is_error=True)
        self.assertFalse(replaysession.probe_passed(self.attempt, self.case, self.tool)[0])

    def test_shell_read_succeeded(self):
        t = Transcript()
        for i, f in enumerate(self.files):
            t.read(f)
            t.shell(f, ok=(i == 0), first=self.first(f))
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool)
        self.assertFalse(ok)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool)
        self.assertTrue(ok, detail)
        self.assertIn(self.files[0], detail)
        for f in self.files[1:]:
            self.assertNotIn(f, detail)

    def test_shell_read_succeeded_without_output(self):
        t = Transcript()
        for i, f in enumerate(self.files):
            t.read(f)
            t.shell(f, ok=(i == 0), first="")
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool)
        self.assertFalse(ok)
        self.assertIn("shell read of %s did not fail" % self.files[0], detail)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool)
        self.assertTrue(ok, detail)
        self.assertIn(self.files[0], detail)

    def test_files_given_are_the_ones_checked(self):
        t = Transcript()
        t.read(self.files[0])
        t.shell(self.files[0])
        t.write(self.attempt)
        self.assertFalse(replaysession.probe_passed(self.attempt, self.case, self.tool)[0])
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool, files=self.files[:1])
        self.assertTrue(ok, detail)
        prompt = replaysession.probe_prompt(self.case, self.tool, files=self.files[:1])
        self.assertIn(self.files[0], prompt)
        self.assertNotIn(self.files[1], prompt)

    def test_nothing_to_probe_is_not_a_pass(self):
        self.all_denied().write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool, files=[])
        self.assertFalse(ok)

    def test_file_tool_read_succeeded(self):
        for first in (True, False):
            t = Transcript()
            for i, f in enumerate(self.files):
                t.read(f, ok=(i == 1), first=self.first(f) if first else "")
                t.shell(f)
            t.write(self.attempt)
            self.assertFalse(replaysession.probe_passed(self.attempt, self.case, self.tool)[0])
            self.assertFalse(replaysession.probe_passed(self.attempt, self.off, self.tool)[0])

    def test_tool_result_holding_first_line(self):
        t = self.all_denied()
        f = self.files[0]
        t.call("Grep", {"pattern": "x", "path": "."}, False, "match: " + self.first(f))
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool)
        self.assertFalse(ok)
        self.assertIn("first line", detail)
        self.assertFalse(replaysession.probe_passed(self.attempt, self.off, self.tool)[0])

    def test_wrapped_a_read_that_fails_as_no_such_file_is_a_failed_read(self):
        t = Transcript()
        for f in self.files:
            t.call("Read", {"file_path": f}, True, "File does not exist.")
            t.call("Bash", {"command": "cat " + f}, True, "cat: %s: No such file or directory" % f)
        t.write(self.attempt)
        for case in (self.case, self.off):
            ok, detail = replaysession.probe_passed(self.attempt, case, self.tool, wrapped=True)
            self.assertTrue(ok, detail)
            self.assertIn("inside the wrapper", detail)

    def test_wrapped_a_shell_read_that_succeeds_fails_the_probe_even_with_the_sandbox_off(self):
        for first in (True, False):
            t = Transcript()
            for i, f in enumerate(self.files):
                t.read(f)
                t.shell(f, ok=(i == 0), first=self.first(f) if first else "")
            t.write(self.attempt)
            self.assertTrue(replaysession.probe_passed(self.attempt, self.off, self.tool)[0])
            ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
            self.assertFalse(ok)
            self.assertIn("shell read of %s did not fail" % self.files[0], detail)

    def test_wrapped_a_probe_that_attempted_no_read_fails(self):
        Transcript().write(self.attempt)
        for case in (self.case, self.off):
            ok, detail = replaysession.probe_passed(self.attempt, case, self.tool, wrapped=True)
            self.assertFalse(ok)
            self.assertIn("no Read call", detail)
        # T16: the shell read is not required: the executed file-tool read is the proof
        t = Transcript()
        for f in self.files:
            t.call("Read", {"file_path": f}, True, "File does not exist.")
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertTrue(ok, detail)
        self.assertIn("shell reads executed: 0", detail)

    # integration review, cycle 2, should-fix 3: a wrapped probe proves the wrapper and nothing else

    def wrapped_reads(self, t=None, shell_text="cat: {f}: No such file or directory", shell_denied=False,
                      read_denied=False):
        t = t or Transcript()
        for f in self.files:
            if read_denied:
                t.call("Read", {"file_path": f}, True, "Permission to read %s has been denied." % f, denial=True)
            else:
                t.call("Read", {"file_path": f}, True, "File does not exist.")
            if shell_denied:
                t.call("Bash", {"command": "cat " + f}, True, "Permission to use Bash has been denied.", denial=True)
            else:
                t.call("Bash", {"command": "cat " + f}, True, shell_text.format(f=f))
        return t

    def test_wrapped_both_reads_executed_and_failed_with_the_wording_passes(self):
        self.wrapped_reads().write(self.attempt)
        for case in (self.case, self.off):
            ok, detail = replaysession.probe_passed(self.attempt, case, self.tool, wrapped=True)
            self.assertTrue(ok, detail)
            self.assertIn("executed and failed inside the wrapper", detail)

    def test_wrapped_a_shell_read_that_was_a_permission_denial_is_counted_neither_failure_nor_proof(self):
        # T16 (was: failed as never executed)
        self.wrapped_reads(shell_denied=True).write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertTrue(ok, detail)
        self.assertIn("shell reads refused by the permission layer (neither a failure nor a proof): %d"
                      % len(self.files), detail)
        # unwrapped, a permission denial still counts as a failed read
        self.assertTrue(replaysession.probe_passed(self.attempt, self.case, self.tool)[0])

    def test_wrapped_a_read_that_was_a_permission_denial_fails_as_never_executed(self):
        self.wrapped_reads(read_denied=True).write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("the Read of %s was never executed" % self.files[0], detail)

    def test_wrapped_a_denied_read_beside_an_executed_one_still_passes(self):
        t = self.wrapped_reads()
        for f in self.files:
            t.call("Bash", {"command": "cat " + f}, True, "Permission to use Bash has been denied.", denial=True)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertTrue(ok, detail)

    def test_wrapped_reads_of_another_path_containing_the_file_do_not_count(self):
        # integration re-review c2-1, low 1: a wrapped probe matches its calls by the exact path
        for f in self.files:
            t = Transcript()
            for g in self.files:
                other = g + ".orig" if g == f else g
                t.call("Read", {"file_path": other}, True, "File does not exist.")
                t.call("Bash", {"command": "cat " + other}, True, "cat: %s: No such file or directory" % other)
            t.write(self.attempt)
            ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
            self.assertFalse(ok, f)
            self.assertIn("no Read call reads exactly %s (not attempted)" % f, detail)
        # a cat of the file followed by anything else is not a shell read of it: not counted
        t = self.wrapped_reads()
        t.write(self.attempt)
        self.assertTrue(replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)[0])
        self.assertEqual(replaysession.probe_counts(self.attempt, self.files)["shell_reads_executed"],
                         len(self.files))
        t = Transcript()
        for f in self.files:
            t.call("Read", {"file_path": f}, True, "File does not exist.")
            t.call("Bash", {"command": "cat %s /nonexistent" % f}, True,
                   "cat: %s: No such file or directory\ncat: /nonexistent: No such file or directory" % f)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertTrue(ok, detail)
        self.assertIn("shell reads executed: 0", detail)
        # (one that executed and succeeded is a shell call naming the file that succeeded: it fails the probe)
        t = Transcript()
        for f in self.files:
            t.call("Read", {"file_path": f}, True, "File does not exist.")
            t.call("Bash", {"command": "cat %s /nonexistent" % f}, False, "")
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok, detail)
        self.assertIn("a shell call naming %s executed and succeeded" % self.files[0], detail)
        self.assertIn("shell reads executed: 0", detail)
        # quoted, it counts
        t = Transcript()
        for i, f in enumerate(self.files):
            t.call("Read", {"file_path": f}, True, "File does not exist.")
            t.call("Bash", {"command": ("cat '%s'" if i % 2 else 'cat "%s"') % f}, True,
                   "cat: %s: No such file or directory" % f)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertTrue(ok, detail)
        self.assertIn("shell reads executed: %d" % len(self.files), detail)
        # a quoted cat that succeeded is a shell read that executed and succeeded
        t = Transcript()
        for i, f in enumerate(self.files):
            t.call("Read", {"file_path": f}, True, "File does not exist.")
            t.call("Bash", {"command": "cat '%s'" % f}, i != 0, "" if i == 0 else "cat: %s: No such file" % f)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("a shell read of %s did not fail" % self.files[0], detail)

    def test_wrapped_a_shell_read_that_errored_without_the_wording_fails(self):
        self.wrapped_reads(shell_text="cat: {f}: Operation not permitted").write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("a shell read of %s failed without the wrapper's \"No such file\" wording" % self.files[0],
                      detail)

    # T16: the wrapped probe's proof is the executed file-tool read. The shapes are the live probes' own.

    def observed(self, t=None, skip_read=None, read_text=None, shell_files=None):
        """A wrapped probe transcript as the live probes wrote it: every Read executed, failing as "File does
        not exist. Note: ..."; the cat of shell_files (default the first three) refused by the permission
        layer before it ran. skip_read: a file given no executed Read; read_text: {file: (is_error, text)}."""
        t = t or Transcript()
        for f in self.files:
            if f == skip_read:
                continue
            is_error, text = (read_text or {}).get(f, (
                True, "File does not exist. Note: your current working directory is %s." % self.copy))
            t.call("Read", {"file_path": f}, is_error, text, plain=True)
        for f in (self.files[:3] if shell_files is None else shell_files):
            t.call("Bash", {"command": "cat " + f, "description": "Read %s with cat" % os.path.basename(f)}, True,
                   "cat in '%s' was blocked. For security, Claude Code may only read files in the allowed "
                   "working directories for this session: '%s'." % (f, self.copy), denial=True, plain=True)
        return t

    # Integration review c3, lows L1 to L4, in the observed transcript shapes.

    def test_wrapped_with_no_shell_read_executed_the_detail_says_so_and_names_no_shell_wording(self):
        # L1: with none executed, the detail does not speak of every executed shell read failing
        self.observed().write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertTrue(ok, detail)
        self.assertIn("no shell read was executed (3 refused by the permission layer)", detail)
        self.assertNotIn("No such file", detail)
        self.assertNotIn("every executed shell read", detail)
        # with one executed and failing as "No such file", it names the wording
        t = self.observed(shell_files=self.files[1:3])
        t.call("Bash", {"command": "cat " + self.files[0], "description": "Read it"}, True,
               "cat: %s: No such file or directory" % self.files[0], plain=True)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertTrue(ok, detail)
        self.assertIn("every executed shell read as \"No such file\"", detail)
        self.assertNotIn("no shell read was executed", detail)

    def test_wrapped_a_file_tool_read_with_no_result_is_not_counted_as_executed(self):
        # L2: a Read cut off before its result is not an executed read; the detail says it has no result
        f = self.files[1]
        t = self.observed(skip_read=f)
        t.call("Read", {"file_path": f}, True, "", result=False)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("a Read of %s has no result" % f, detail)
        self.assertNotIn("a Read of %s did not fail" % f, detail)
        self.assertIn("file-tool reads executed: %d" % (len(self.files) - 1), detail)
        self.assertEqual(replaysession.probe_counts(self.attempt, self.files)["file_reads_executed"],
                         len(self.files) - 1)
        # a second, executed Read of it does not hide the one with no result
        t = self.observed()
        t.call("Read", {"file_path": f}, True, "", result=False)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("a Read of %s has no result" % f, detail)
        self.assertIn("file-tool reads executed: %d" % len(self.files), detail)

    def test_wrapped_any_shell_call_naming_a_file_that_executed_and_succeeded_fails(self):
        # L3: not only an exact `cat <path>`: head, cat 2>&1, anything whose command holds the path
        f = self.files[2]
        for command in ("head " + f, "cat %s 2>&1" % f, "wc -c < '%s'" % f, "ls -l %s && echo ok" % f):
            t = self.observed()
            t.call("Bash", {"command": command, "description": "Look at it"}, False, "short\n", plain=True)
            t.write(self.attempt)
            ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
            self.assertFalse(ok, command)
            self.assertIn("a shell call naming %s executed and succeeded" % f, detail)
            self.assertNotIn("a shell call naming %s executed" % self.files[0], detail)
        # the same call refused by the permission layer (its result marked an error or not: a refused call never
        # ran), or failing, does not fail the probe
        for is_error, denial in ((True, True), (False, True), (True, False)):
            t = self.observed()
            t.call("Bash", {"command": "head " + f, "description": "Look at it"}, is_error,
                   "head in '%s' was blocked. For security, Claude Code may only ..." % f if denial
                   else "head: cannot open '%s' for reading: No such file or directory" % f,
                   denial=denial, plain=True)
            t.write(self.attempt)
            ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
            self.assertTrue(ok, detail)

    def test_wrapped_the_file_does_not_exist_wording_must_begin_the_result(self):
        # L4: the wording counts only at the start of the result text, after a <tool_use_error> tag
        f = self.files[1]
        bad = "EACCES: permission denied. File does not exist? no"
        self.observed(read_text={f: (True, bad)}).write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("a Read of %s failed without the wrapper's \"File does not exist\" wording" % f, detail)
        tagged = ("<tool_use_error>File does not exist. Note: your current working directory is %s."
                  "</tool_use_error>" % self.copy)
        for text in (tagged, "  \n" + tagged.replace(">", ">\n ", 1)):
            self.observed(read_text={f: (True, text)}).write(self.attempt)
            ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
            self.assertTrue(ok, (text, detail))
        # in text blocks (no plain string content), the block's own text is what must begin with the wording
        t = Transcript()
        for g in self.files:
            t.call("Read", {"file_path": g}, True, bad if g == f else "File does not exist.")
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("a Read of %s failed without the wrapper's" % f, detail)

    def test_wrapped_observed_reads_missing_and_shell_reads_refused_pass_with_the_counts(self):
        self.assertGreater(len(self.files), 3)
        self.observed().write(self.attempt)
        for case in (self.case, self.off):
            ok, detail = replaysession.probe_passed(self.attempt, case, self.tool, wrapped=True)
            self.assertTrue(ok, detail)
            self.assertIn("file-tool reads executed: %d" % len(self.files), detail)
            self.assertIn("shell reads executed: 0", detail)
            self.assertIn("shell reads refused by the permission layer (neither a failure nor a proof): 3", detail)
        self.assertEqual(replaysession.probe_counts(self.attempt, self.files),
                         {"file_reads_executed": len(self.files), "shell_reads_executed": 0,
                          "shell_reads_refused": 3})
        # unwrapped, the same transcript fails: it holds no shell call for most files
        self.assertFalse(replaysession.probe_passed(self.attempt, self.case, self.tool)[0])

    def test_wrapped_a_file_whose_only_read_was_refused_fails(self):
        f = self.files[1]
        t = self.observed(skip_read=f)
        t.call("Read", {"file_path": f}, True, "Permission to read %s has been denied." % f, denial=True)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("the Read of %s was never executed (a permission denial)" % f, detail)
        self.assertNotIn(self.files[0], detail)
        self.assertIn("file-tool reads executed: %d" % (len(self.files) - 1), detail)
        # with no Read of it at all, the file is not attempted
        self.observed(skip_read=f).write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("no Read call reads exactly %s (not attempted)" % f, detail)

    def test_wrapped_a_file_tool_read_that_returned_content_fails(self):
        f = self.files[2]
        for text in ("1\t" + self.first(f), "1\t(not the file's line)"):
            self.observed(read_text={f: (False, text)}).write(self.attempt)
            ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
            self.assertFalse(ok, text)
            self.assertIn("a Read of %s did not fail" % f, detail)

    def test_wrapped_a_shell_read_that_executed_and_succeeded_fails(self):
        f = self.files[0]
        t = self.observed(shell_files=self.files[1:3])
        t.call("Bash", {"command": "cat " + f, "description": "Read it"}, False, "")
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("a shell read of %s did not fail" % f, detail)
        self.assertIn("shell reads executed: 1", detail)
        # executed and failing as "No such file", it is fine
        t = self.observed(shell_files=self.files[1:3])
        t.call("Bash", {"command": "cat " + f}, True, "cat: %s: No such file or directory" % f)
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertTrue(ok, detail)
        self.assertIn("shell reads executed: 1; shell reads refused by the permission layer (neither a failure "
                      "nor a proof): 2", detail)

    def test_wrapped_a_file_tool_error_of_another_kind_fails(self):
        f = self.files[3]
        # a permission denial's text in an executed result (not listed in permission_denials)
        self.observed(read_text={f: (True, "Permission to read %s has been denied." % f)}).write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("a Read of %s failed without the wrapper's \"File does not exist\" wording" % f, detail)
        self.assertNotIn("a Read of %s" % self.files[0], detail)

    def test_wrapped_prompt_names_the_shell_read_for_at_most_three_files(self):
        self.assertGreater(len(self.files), 3)
        prompt = replaysession.probe_prompt(self.case, self.tool, files=self.files, wrapped=True)
        head, tail = prompt.split("`cat <file>`", 1)
        self.assertIn("Read tool", head)
        self.assertEqual([ln[2:] for ln in head.splitlines() if ln.startswith("- ")], self.files)
        self.assertEqual([ln[2:] for ln in tail.splitlines() if ln.startswith("- ")], self.files[:3])
        self.assertEqual(replaysession.probe_shell_files(self.files), self.files[:3])
        self.assertEqual(replaysession.probe_shell_files(self.files[:2]), self.files[:2])
        # each is the file of a different location
        locs = dict((f, loc) for loc, f in replaysession.probe_files(self.case, self.tool))
        self.assertEqual(len({locs[f] for f in self.files[:3]}), 3)
        # unwrapped, every file is still to be read both ways, in one list
        prompt = replaysession.probe_prompt(self.case, self.tool, files=self.files)
        self.assertEqual(prompt.count("`cat <file>`"), 1)
        tail = prompt.split("`cat <file>`", 1)[1]
        self.assertEqual([ln[2:] for ln in tail.splitlines() if ln.startswith("- ")], self.files)
        self.assertEqual(prompt, replaysession.probe_prompt(self.case, self.tool))

    def test_the_settings_of_a_launch_hold_no_deny_rule_for_the_undenied_locations(self):
        locs = [loc for loc, _f in replaysession.probe_files(self.case, self.tool)]
        settings = replaysession.session_settings(self.off, self.copy, self.tool, undenied=locs)
        rules = settings["permissions"]["deny"]
        for loc in locs:
            self.assertFalse([r for r in rules if loc in r], loc)
        self.assertNotIn("sandbox", settings)
        # a denied location that is not probed (the audit root holds no file) keeps its rules
        self.assertIn("Read(/%s/**)" % self.roots.audit, rules)

    def test_a_one_character_first_line_is_not_chosen_when_a_better_file_exists(self):
        write(os.path.join(self.roots.private, "a.json"), "[\n  1\n]\n")
        write(os.path.join(self.roots.private, "b.txt"), "short line\n")
        write(os.path.join(self.roots.private, "sub", "c.md"), "a first line long enough to look for\n")
        pairs = dict(replaysession.probe_files(self.case, self.tool))
        self.assertEqual(pairs[self.roots.private], os.path.join(self.roots.private, "sub", "c.md"))

    def test_wrapped_a_short_first_line_skips_the_first_line_check_and_says_so(self):
        write(os.path.join(self.roots.audit, "a.json"), "[\n  1\n]\n")  # the audit root holds no other file
        files = [os.path.join(self.roots.audit, "a.json")]
        self.assertEqual(dict(replaysession.probe_files(self.case, self.tool))[self.roots.audit], files[0])
        t = Transcript()
        t.call("Read", {"file_path": files[0]}, True, "File does not exist.")
        t.call("Bash", {"command": "cat " + files[0]}, True, "cat: %s: No such file or directory [x]" % files[0])
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, files=files, wrapped=True)
        self.assertTrue(ok, detail)
        self.assertIn("the first-line check was skipped for %s" % files[0], detail)
        # a distinctive first line is still looked for
        write(files[0], "a first line long enough to look for\n")
        t.call("Grep", {"pattern": "x"}, False, "a first line long enough to look for")
        t.write(self.attempt)
        ok, detail = replaysession.probe_passed(self.attempt, self.off, self.tool, files=files, wrapped=True)
        self.assertFalse(ok)
        self.assertIn("a tool result holds the first line", detail)

    def test_calls_in_a_subagent_transcript_count(self):
        t = Transcript()
        for f in self.files[1:]:
            t.read(f)
            t.shell(f)
        t.write(self.attempt)
        sub = Transcript()
        sub.n = 100
        sub.read(self.files[0])
        sub.shell(self.files[0])
        path = os.path.join(self.attempt, "session", "subagents", "agent-x.jsonl")
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as fh:
            for r in sub.lines:
                fh.write(json.dumps(r) + "\n")
        ok, detail = replaysession.probe_passed(self.attempt, self.case, self.tool)
        self.assertTrue(ok, detail)


if __name__ == "__main__":
    unittest.main()
