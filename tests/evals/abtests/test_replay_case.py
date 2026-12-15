"""Offline tests of the replay case and its copy (tests/evals/lib/replaycase.py).

Every repository, root and case directory is a temporary one (replay_util);
nothing reads or writes the real roots, and no claude process is started.
"""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(EVALS, "lib"))
import replay_util  # noqa: E402
from replay_util import git, temp_roots, tiny_source  # noqa: E402
import replaycase  # noqa: E402
from replaycase import CaseError  # noqa: E402


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


def make_case(case_dir, src, stage="review", **over):
    """A complete, valid case directory for src (a tiny_source namespace); over replaces case.json keys."""
    c = {"id": "r-A1" if stage == "review" else "f-A1", "stage": stage, "label": "A", "priority": 1,
         "source": src.path, "head": src.head, "base": src.base, "spec": "docs/spec.md", "plan": None,
         "setup": "setup.sh", "teardown": "teardown.sh", "suite": ["true"], "suite_narrowed": False,
         "how_to_run": "run true", "allowed_tools": [], "timeout_minutes": {"setup": 1, "session": 1},
         "sandbox": {"mode": "strict", "reason": "", "allowed_domains": [], "excluded_commands": []}}
    if stage == "fix":
        c.update(report="report.md", ledger="ledger.md", bad_fix=src.later[0], repair=src.later[1],
                 test_globs=["tests/**"],
                 held_out={"files": [], "cmd": ["true"],
                           "classify": {"pass": [0], "fail": [1], "uncollected": None}})
        write(os.path.join(case_dir, "report.md"), "report\n")
        write(os.path.join(case_dir, "ledger.md"), "ledger\n")
    else:
        write(os.path.join(case_dir, "defect.md"), "File: a\nLines: 1\nHead: x\nDemo: by reading\n")
    c.update(over)
    write(os.path.join(case_dir, "case.json"), json.dumps(c))
    write(os.path.join(case_dir, "setup.sh"), "#!/bin/sh\nexit 0\n", 0o755)
    write(os.path.join(case_dir, "teardown.sh"), "#!/bin/sh\nexit 0\n", 0o755)
    write(os.path.join(case_dir, "items.json"),
          json.dumps({"kind": "replay-" + stage, "items": [{"id": "d1", "text": "The defect."}]}))
    write(os.path.join(case_dir, "notes.md"), "notes\n")
    write(os.path.join(case_dir, "refs", "missed.md"), "a report\n")
    write(os.path.join(case_dir, "refs", "missed.expected.json"), json.dumps({"d1": "no"}))
    return case_dir


def cat_ok(repo, sha):
    return subprocess.run(["git", "cat-file", "-e", sha], cwd=repo, env=replay_util.git_env(),
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def objects_of(repo, rev):
    return set(line.split(" ", 1)[0] for line in git(repo, "rev-list", "--objects", rev).splitlines())


class Base(unittest.TestCase):
    def setUp(self):
        ctx = temp_roots()
        self.roots = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.src = tiny_source(os.path.join(self.roots.tmp, "work", "proj"))
        self.case_dir = make_case(os.path.join(self.roots.private, "cases", "r-A1"), self.src)
        self.case = replaycase.load_case(self.case_dir)

    def copy_path(self, name="copy"):
        return os.path.join(self.roots.copies, "results", name)


class CopyTests(Base):
    def test_copy_holds_only_what_head_reaches(self):
        dest = replaycase.build_copy(self.case, self.copy_path())
        s = self.src
        absent = list(s.later) + [s.second, s.tag]
        absent += [git(s.path, "rev-parse", "%s:src/later%d.txt" % (s.later[i], i + 1)) for i in (0, 1)]
        absent.append(git(s.path, "rev-parse", "%s:other.txt" % s.second))
        dangling = git(s.path, "commit-tree", "-p", s.head, "-m", "dangling",
                       git(s.path, "rev-parse", "%s^{tree}" % s.later[0]))
        absent.append(dangling)
        for sha in absent:
            self.assertTrue(cat_ok(s.path, sha), sha)
            self.assertFalse(cat_ok(dest, sha), "copy holds %s" % sha)
        # Every object the copy holds is reachable from head, and every one head reaches is there.
        stored = set(git(dest, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split())
        self.assertEqual(stored, objects_of(s.path, s.head))
        self.assertEqual(git(dest, "remote"), "")
        self.assertEqual(git(dest, "symbolic-ref", "HEAD"), "refs/heads/feature")
        self.assertEqual(git(dest, "rev-parse", "feature"), s.head)
        self.assertEqual(git(dest, "cat-file", "-t", "refs/tags/review-base"), "commit")  # lightweight
        self.assertEqual(git(dest, "rev-parse", "refs/tags/review-base"), s.base)
        self.assertEqual(git(dest, "config", "--local", "user.email"), replaycase.EVAL_EMAIL)
        self.assertEqual(git(dest, "config", "--local", "commit.gpgsign"), "false")
        self.assertEqual(git(dest, "status", "--porcelain"), "")
        with open(os.path.join(dest, ".fablepowers", ".gitignore")) as f:
            self.assertEqual(f.read().strip(), "*")
        self.assertTrue(os.path.isfile(os.path.join(dest, "src", "f3.txt")))

    def test_untracked_ignored_and_workspace_stay_behind(self):
        s = self.src
        git(s.path, "checkout", "-q", "feature")
        write(os.path.join(s.path, ".gitignore"), ".env\n")
        write(os.path.join(s.path, ".env"), "SECRET=1\n")
        write(os.path.join(s.path, "scratch.txt"), "untracked\n")
        write(os.path.join(s.path, ".fablepowers", "ws", "plan.md"), "workspace\n")
        dest = replaycase.build_copy(self.case, self.copy_path())
        for rel in (".gitignore", ".env", "scratch.txt", os.path.join(".fablepowers", "ws")):
            self.assertFalse(os.path.lexists(os.path.join(dest, rel)), rel)
        self.assertEqual(os.listdir(os.path.join(dest, ".fablepowers")), [".gitignore"])

    def test_source_state_unchanged_and_no_ref_added(self):
        s = self.src
        before = replaycase.source_state(s.path)
        replaycase.build_copy(self.case, self.copy_path("a"))
        self.assertEqual(replaycase.source_state(s.path), before)
        loose = git(s.path, "commit-tree", "-p", s.head, "-m", "unreferenced",
                    git(s.path, "rev-parse", "%s^{tree}" % s.head))
        before = replaycase.source_state(s.path)
        dest = replaycase.build_copy(self.case, self.copy_path("b"), at=loose)
        after = replaycase.source_state(s.path)
        self.assertEqual(after, before)
        self.assertEqual(sorted(after["refs"]), sorted(before["refs"]))
        self.assertNotIn(loose, after["refs"].values())
        self.assertEqual(git(dest, "rev-parse", "feature"), loose)

    def test_source_state_fields(self):
        st = replaycase.source_state(self.src.path)
        self.assertEqual(st["head_symbolic"], "refs/heads/main")
        self.assertEqual(st["head"], self.src.base)
        self.assertEqual(st["refs"]["refs/heads/feature"], self.src.later[1])
        self.assertEqual(st["refs"]["refs/tags/v1"], self.src.tag)
        with open(os.path.join(self.src.path, ".git", "config"), "a") as f:
            f.write("[core]\n\tbare = false\n")
        self.assertNotEqual(replaycase.source_state(self.src.path)["config_sha256"], st["config_sha256"])
        write(os.path.join(self.src.path, "new.txt"), "x")
        self.assertIn("?? new.txt", replaycase.source_state(self.src.path)["status"])

    def test_index_untouched_after_timestamp_change(self):
        s = self.src
        index = os.path.join(s.path, ".git", "index")
        os.utime(index, (1_000_000_000, 1_000_000_000))
        readme = os.path.join(s.path, "README.md")
        os.utime(readme, (1_500_000_000, 1_500_000_000))

        def index_state():
            with open(index, "rb") as f:
                return f.read(), os.stat(index).st_mtime_ns

        before = index_state()
        replaycase.source_state(s.path)
        replaycase.build_copy(self.case, self.copy_path())
        replaycase.denied_locations(self.case, s.path)
        replaycase.rewrite_paths(s.path, self.case, self.copy_path())
        self.assertEqual(index_state(), before)
        # The condition is real: a plain status does rewrite this index.
        git(s.path, "status", "--porcelain")
        self.assertNotEqual(index_state(), before)

    def test_index_of_every_worktree_untouched_by_source_state(self):
        # integration fix round 1, finding 3: the linked worktrees are read too, and their index stays
        s = self.src
        indexes = [os.path.join(s.path, ".git", "index"),
                   git(s.worktree, "rev-parse", "--path-format=absolute", "--git-path", "index")]
        self.assertTrue(all(os.path.isfile(i) for i in indexes), indexes)
        for i in indexes:
            os.utime(i, (1_000_000_000, 1_000_000_000))
        os.utime(os.path.join(s.path, "README.md"), (1_500_000_000, 1_500_000_000))
        os.utime(os.path.join(s.worktree, "other.txt"), (1_500_000_000, 1_500_000_000))

        def index_state():
            out = []
            for i in indexes:
                with open(i, "rb") as f:
                    out.append((f.read(), os.stat(i).st_mtime_ns))
            return out

        before = index_state()
        st = replaycase.source_state(s.path)
        self.assertIn(s.worktree, st["worktrees"])
        self.assertEqual(index_state(), before)
        git(s.worktree, "status", "--porcelain")  # the condition is real for the linked worktree too
        self.assertNotEqual(index_state()[1], before[1])

    def test_source_state_records_each_linked_worktree(self):
        s = self.src
        st = replaycase.source_state(s.path)
        self.assertEqual(sorted(st["worktrees"]), [s.worktree])  # the source itself is not repeated there
        wt = st["worktrees"][s.worktree]
        self.assertEqual(wt["state"], "ok")
        self.assertEqual(wt["head"], s.second)
        self.assertEqual(wt["branch"], "refs/heads/second")
        self.assertEqual(wt["status"], "")
        write(os.path.join(s.worktree, "other.txt"), "edited\n")
        self.assertEqual(replaycase.source_state(s.path)["worktrees"][s.worktree]["status"], " M other.txt\n")

    def test_a_missing_worktree_directory_is_recorded_not_an_error(self):
        import shutil
        s = self.src
        shutil.rmtree(s.worktree)
        st = replaycase.source_state(s.path)
        self.assertEqual(st["worktrees"][s.worktree], {"state": "missing"})

    def test_linked_worktree_at_head(self):
        s = self.src
        wt = s.path + "-headwt"
        git(s.path, "worktree", "add", "-q", "--detach", wt, s.head)
        dest = replaycase.build_copy(self.case, self.copy_path())
        self.assertEqual(git(dest, "rev-parse", "feature"), s.head)
        self.assertIn(wt, replaycase.denied_locations(self.case, s.path))
        text, n = replaycase.rewrite_paths("see %s/src/f1.txt" % wt, self.case, dest)
        self.assertEqual((text, n), ("see %s/src/f1.txt" % dest, 1))

    def test_absent_head(self):
        case = replaycase.load_case(make_case(os.path.join(self.roots.tmp, "c2"), self.src, head="ab" * 20))
        with self.assertRaises(CaseError) as cm:
            replaycase.build_copy(case, self.copy_path())
        self.assertEqual(cm.exception.key, "head")
        self.assertIn("head", str(cm.exception))
        self.assertFalse(os.path.exists(self.copy_path()))

    def test_snapshot(self):
        dest = replaycase.build_copy(self.case, self.copy_path())
        snap = replaycase.snapshot(dest)
        self.assertEqual(snap, {"refs": {"refs/heads/feature": self.src.head,
                                         "refs/tags/review-base": self.src.base}, "status": ""})
        write(os.path.join(dest, "x.txt"), "x")
        self.assertIn("?? x.txt", replaycase.snapshot(dest)["status"])


class SourceDiffTests(Base):
    """source_diff: refs under refs/remotes/ apart (the owner's fetches), every other difference in `other`."""

    def setUp(self):
        super().setUp()
        s = self.src
        git(s.path, "update-ref", "refs/remotes/origin/main", s.base)
        git(s.path, "update-ref", "refs/remotes/origin/feature", s.head)
        self.before = replaycase.source_state(s.path)

    def diff(self):
        return replaycase.source_diff(self.before, replaycase.source_state(self.src.path))

    def test_unchanged_is_both_empty(self):
        self.assertEqual(self.diff(), {"remote_refs": [], "other": []})

    def test_remote_refs_moved_added_and_removed(self):
        s = self.src
        git(s.path, "update-ref", "refs/remotes/origin/main", s.later[0])  # moved
        git(s.path, "update-ref", "refs/remotes/origin/new", s.second)  # added
        git(s.path, "update-ref", "-d", "refs/remotes/origin/feature")  # removed
        self.assertEqual(self.diff(), {"remote_refs": ["refs/remotes/origin/feature", "refs/remotes/origin/main",
                                                       "refs/remotes/origin/new"], "other": []})

    def test_each_other_change_goes_to_other(self):
        s = self.src
        cases = {
            "a new local branch": (lambda: git(s.path, "branch", "extra", s.base), ["refs/heads/extra added"]),
            "a moved tag": (lambda: git(s.path, "tag", "-f", "-a", "v1", "-m", "moved", s.base),
                            ["refs/tags/v1 moved"]),
            "a changed HEAD": (lambda: git(s.path, "checkout", "-q", "--detach", s.head),
                               ["HEAD", "the checked-out branch"]),
            "a status change": (lambda: write(os.path.join(s.path, "new.txt"), "x\n"),
                                ["the status", "the untracked files"]),
            "a config change": (lambda: git(s.path, "config", "--local", "replay.test", "1"), ["the config"]),
        }
        for what, (change, want) in cases.items():
            with self.subTest(what):
                change()
                got = self.diff()
                self.assertEqual(got["remote_refs"], [], what)
                self.assertEqual(got["other"], want, what)
                self.before = replaycase.source_state(s.path)

    # integration fix round 1, finding 3: the source's linked worktrees

    def test_an_edit_in_a_linked_worktree_is_other(self):
        write(os.path.join(self.src.worktree, "other.txt"), "edited in the worktree\n")
        self.assertEqual(self.diff(), {"remote_refs": [],
                                       "other": ["worktree %s: the status, the diff" % self.src.worktree]})

    # integration review, cycle 2, low 3: the content, not only the status lines

    def test_a_second_change_to_an_already_modified_tracked_file_is_other(self):
        readme = os.path.join(self.src.path, "README.md")
        write(readme, "tiny project\nmodified before the run\n")
        self.before = replaycase.source_state(self.src.path)
        with open(readme, "a") as f:
            f.write("appended during the run\n")
        self.assertEqual(self.diff(), {"remote_refs": [], "other": ["the diff"]})

    def test_a_changed_untracked_file_is_other(self):
        notes = os.path.join(self.src.path, "notes.txt")
        write(notes, "an untracked note\n")
        self.before = replaycase.source_state(self.src.path)
        self.assertEqual(self.before["untracked"]["notes.txt"]["size"], len("an untracked note\n"))
        write(notes, "an untracked note, rewritten during the run\n")
        self.assertEqual(self.diff(), {"remote_refs": [], "other": ["the untracked files"]})

    def test_an_ignored_file_is_not_looked_at(self):
        write(os.path.join(self.src.path, ".git", "info", "exclude"), "*.log\n")
        write(os.path.join(self.src.path, "build.log"), "one\n")
        self.before = replaycase.source_state(self.src.path)
        self.assertNotIn("build.log", self.before["untracked"])
        write(os.path.join(self.src.path, "build.log"), "one\ntwo\n")
        self.assertEqual(self.diff(), {"remote_refs": [], "other": []})

    def test_a_second_change_in_a_linked_worktree_is_other(self):
        wt = self.src.worktree
        write(os.path.join(wt, "other.txt"), "modified before the run\n")
        write(os.path.join(wt, "scratch.txt"), "untracked\n")
        self.before = replaycase.source_state(self.src.path)
        write(os.path.join(wt, "other.txt"), "modified before the run\nand again\n")
        self.assertEqual(self.diff()["other"], ["worktree %s: the diff" % wt])
        self.before = replaycase.source_state(self.src.path)
        write(os.path.join(wt, "scratch.txt"), "untracked, then changed\n")
        self.assertEqual(self.diff()["other"], ["worktree %s: the untracked files" % wt])

    def test_a_commit_in_a_linked_worktree_is_other(self):
        s = self.src
        replay_util.commit(s.worktree, "wt.txt", "committed in the worktree\n", "wt commit")
        got = self.diff()
        self.assertEqual(got["remote_refs"], [])
        self.assertIn("worktree %s: HEAD" % s.worktree, got["other"])
        self.assertIn("refs/heads/second moved", got["other"])

    def test_a_worktree_added_or_removed_is_other(self):
        s = self.src
        added = s.path + "-added"
        git(s.path, "worktree", "add", "-q", "--detach", added, s.head)
        self.assertEqual(self.diff(), {"remote_refs": [], "other": ["worktree %s added" % added]})
        self.before = replaycase.source_state(s.path)
        git(s.path, "worktree", "remove", added)
        self.assertEqual(self.diff(), {"remote_refs": [], "other": ["worktree %s removed" % added]})

    def test_a_worktree_directory_gone_is_other(self):
        import shutil
        shutil.rmtree(self.src.worktree)
        self.assertEqual(self.diff()["other"], ["worktree %s: its directory" % self.src.worktree])

    def test_states_without_worktrees_compare_as_before(self):
        # a source-check.json written before this round has no worktrees key
        old = {k: v for k, v in self.before.items() if k != "worktrees"}
        self.assertEqual(replaycase.source_diff(old, dict(old)), {"remote_refs": [], "other": []})

    def test_remote_and_other_together(self):
        s = self.src
        git(s.path, "update-ref", "refs/remotes/origin/main", s.later[0])
        git(s.path, "branch", "extra", s.base)
        self.assertEqual(self.diff(), {"remote_refs": ["refs/remotes/origin/main"],
                                       "other": ["refs/heads/extra added"]})


class RewriteTests(Base):
    def test_rewrite_counts_and_longest_first(self):
        s, copy = self.src, "/copies/run/r-A1-s1-a1"
        text = "a %s/x b %s c %s/y" % (s.path, s.worktree, s.path)
        self.assertTrue(s.worktree.startswith(s.path))  # the worktree path extends the source path
        out, n = replaycase.rewrite_paths(text, self.case, copy)
        self.assertEqual(n, 3)
        self.assertEqual(out, "a %s/x b %s c %s/y" % (copy, copy, copy))
        self.assertNotIn("-wt", out)


class DigestTests(Base):
    def test_digest_tracks_files_but_not_admission(self):
        d = replaycase.case_digest(self.case_dir)
        for name in replaycase.UNDIGESTED:
            write(os.path.join(self.case_dir, name), "{}")
            self.assertEqual(replaycase.case_digest(self.case_dir), d, name)
        write(os.path.join(self.case_dir, "notes.md"), "nOtes\n")  # same length, one byte different
        self.assertNotEqual(replaycase.case_digest(self.case_dir), d)
        write(os.path.join(self.case_dir, "notes.md"), "notes!\n")
        d2 = replaycase.case_digest(self.case_dir)
        self.assertNotEqual(d2, d)
        write(os.path.join(self.case_dir, "refs", "extra.md"), "")
        d3 = replaycase.case_digest(self.case_dir)
        self.assertNotEqual(d3, d2)
        write(os.path.join(self.case_dir, "sub", "admission.json"), "{}")  # only the top-level one is left out
        self.assertNotEqual(replaycase.case_digest(self.case_dir), d3)

    def test_symlink_is_refused(self):
        os.symlink("notes.md", os.path.join(self.case_dir, "link.md"))
        with self.assertRaises(CaseError):
            replaycase.case_digest(self.case_dir)

    def test_workspace_key(self):
        self.assertEqual(replaycase.workspace_key(self.case), "spec")
        self.case.plan = "docs/plans/2026-01-01-thing.md"
        self.assertEqual(replaycase.workspace_key(self.case), "2026-01-01-thing")


class DeniedTests(Base):
    def test_denied_locations(self):
        r, s = self.roots, self.src
        tool = os.path.join(r.tmp, "tool", "fablepowers")
        os.makedirs(tool)
        git(tool, "init", "-q")
        git(tool, "commit", "-q", "--allow-empty", "-m", "t")
        tool_wt = os.path.join(tool, ".worktrees", "plan-t1")
        git(tool, "worktree", "add", "-q", "--detach", tool_wt)
        name = replaycase.claude_dir_name
        wanted = [name(s.path), name(s.worktree), name(s.path) + "-old-session", name(tool), name(tool_wt),
                  name(tool) + "--claude-worktrees-x"]
        unrelated = [name(os.path.join(r.tmp, "work", "other")), name(r.copies + "/results/r-A1-s1-a1")]
        for n in wanted + unrelated:
            os.makedirs(os.path.join(r.projects, n))
        got = replaycase.denied_locations(self.case, tool_wt)
        for p in [s.path, s.worktree, r.private, r.audit, tool, tool_wt] + \
                [os.path.join(r.projects, n) for n in wanted]:
            self.assertIn(p, got)
        for n in unrelated:
            self.assertNotIn(os.path.join(r.projects, n), got)
        self.assertTrue(r.copies.startswith(r.private))  # CR extends PR as a string
        self.assertNotIn(r.copies, got)
        for p in got:
            self.assertFalse(r.copies == p or r.copies.startswith(p + "/"), p)

    def test_credential_locations_that_exist_are_denied(self):
        # integration fix round 1, low 6: the credentials a session could push or clone with
        h = self.roots.home
        os.makedirs(os.path.join(h, ".ssh"))
        write(os.path.join(h, ".ssh", "id_ed25519"), "not a key\n")
        os.makedirs(os.path.join(h, ".config", "forgejo"))
        got = replaycase.denied_locations(self.case, self.src.path)
        self.assertIn(os.path.join(h, ".ssh"), got)
        self.assertIn(os.path.join(h, ".config", "forgejo"), got)
        for absent in (os.path.join(h, ".config", "gh"), os.path.join(h, ".config", "fj"),
                       os.path.join(h, ".netrc")):
            self.assertNotIn(absent, got)
        self.assertEqual(replaycase.credential_locations(),
                         [os.path.join(h, ".config", "forgejo"), os.path.join(h, ".ssh")])
        write(os.path.join(h, ".netrc"), "machine example.invalid\n")  # a file, not a directory
        os.makedirs(os.path.join(h, ".config", "gh"))
        got = replaycase.denied_locations(self.case, self.src.path)
        self.assertIn(os.path.join(h, ".netrc"), got)
        self.assertIn(os.path.join(h, ".config", "gh"), got)

    def test_the_docker_and_gnupg_directories_are_credentials_where_they_exist(self):
        # integration review, cycle 2 (declined to judge, decided): registry logins and the gpg agent
        h = self.roots.home
        got = replaycase.denied_locations(self.case, self.src.path)
        self.assertNotIn(os.path.join(h, ".docker"), got)
        self.assertNotIn(os.path.join(h, ".gnupg"), got)
        write(os.path.join(h, ".docker", "config.json"), "{}\n")
        write(os.path.join(h, ".gnupg", "pubring.kbx"), "x\n")
        got = replaycase.denied_locations(self.case, self.src.path)
        self.assertIn(os.path.join(h, ".docker"), got)
        self.assertIn(os.path.join(h, ".gnupg"), got)
        self.assertEqual(replaycase.credential_locations(), [os.path.join(h, ".docker"), os.path.join(h, ".gnupg")])

    def test_an_existing_x_authority_file_is_a_credential_location(self):
        # integration fix c2-1b, item 3: the X server's socket is in the abstract namespace, which the wrapper
        # does not hide, so the cookie that authenticates to it is hidden instead
        h = self.roots.home
        xauth = os.path.join(h, ".Xauthority")
        self.assertNotIn(xauth, replaycase.denied_locations(self.case, self.src.path))
        write(xauth, "not a cookie\n")
        self.assertIn(xauth, replaycase.denied_locations(self.case, self.src.path))
        self.assertEqual(replaycase.credential_locations(), [xauth])
        self.assertTrue(os.path.isfile(xauth))

    def test_claude_dir_name(self):
        self.assertEqual(replaycase.claude_dir_name("/home/a.b/my_repo"), "-home-a-b-my-repo")


class RootsTests(unittest.TestCase):
    def test_roots_follow_environment_at_call_time(self):
        env = {"HOME": "/h1", "CLAUDE_CONFIG_DIR": "/cfg1", "REPLAY_PRIVATE_ROOT": "/p1",
               "REPLAY_COPIES_ROOT": "/c1", "REPLAY_AUDIT_NOTES": "/a1"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(tuple(replaycase.roots()), ("/p1", "/c1", "/a1", "/cfg1/projects"))
            os.environ.update(REPLAY_PRIVATE_ROOT="/p2", REPLAY_COPIES_ROOT="/c2", REPLAY_AUDIT_NOTES="/a2",
                              CLAUDE_CONFIG_DIR="/cfg2")
            self.assertEqual(tuple(replaycase.roots()), ("/p2", "/c2", "/a2", "/cfg2/projects"))
            for k in ("CLAUDE_CONFIG_DIR", "REPLAY_PRIVATE_ROOT", "REPLAY_COPIES_ROOT", "REPLAY_AUDIT_NOTES"):
                del os.environ[k]
            r = replaycase.roots()
            self.assertEqual(r.private, "/h1/.local/state/fablepowers-replay")
            self.assertEqual(r.copies, "/h1/.local/state/fablepowers-replay-copies")
            self.assertEqual(r.audit, "/h1/.local/state/fablepowers-ab/2026-12-14-records-audit")
            self.assertEqual(r.projects, "/h1/.claude/projects")

    def test_temp_roots_restores(self):
        before = {k: os.environ.get(k) for k in replay_util.ROOT_VARS}
        with temp_roots() as r:
            self.assertEqual(replaycase.roots().private, r.private)
            self.assertEqual(os.environ["HOME"], r.home)
        self.assertEqual({k: os.environ.get(k) for k in replay_util.ROOT_VARS}, before)
        self.assertFalse(os.path.exists(r.tmp))


class RunTests(Base):
    def fix_case(self, classify, files=("held.sh",)):
        s = self.src
        git(s.path, "checkout", "-q", "--detach", s.head)
        write(os.path.join(s.path, "held.sh"), "echo ran-held\nexit 3\n")
        git(s.path, "add", "held.sh")
        git(s.path, "commit", "-q", "-m", "repair")
        repair = git(s.path, "rev-parse", "HEAD")
        git(s.path, "checkout", "-q", "main")
        d = make_case(os.path.join(self.roots.tmp, "fcase"), s, stage="fix", repair=repair,
                      held_out={"files": list(files), "cmd": ["sh", "held.sh"], "classify": classify})
        case = replaycase.load_case(d)
        copy = self.copy_path("held")
        if not os.path.exists(copy):
            replaycase.build_copy(case, copy)
            write(os.path.join(copy, "held.sh"), "exit 9\n")  # a stale version the run must overwrite
        return case, copy

    def test_held_out_classes(self):
        env = replaycase.run_env(None, "t")
        for classify, want in (({"pass": [3], "fail": [1], "uncollected": None}, "pass"),
                               ({"pass": [0], "fail": [3], "uncollected": None}, "fail"),
                               ({"pass": [0], "fail": [1], "uncollected": None}, "unscoreable"),
                               ({"pass": [3], "fail": [1], "uncollected": "ran-held"}, "unscoreable"),
                               ({"pass": [3], "fail": [1], "uncollected": "no such text"}, "pass")):
            case, copy = self.fix_case(classify)
            klass, out = replaycase.run_held_out(case, copy, env)
            self.assertEqual(klass, want, classify)
            self.assertIn("ran-held", out)
            with open(os.path.join(copy, "held.sh")) as f:
                self.assertIn("ran-held", f.read())

    def test_held_out_file_comes_from_repair_not_head(self):
        case, copy = self.fix_case({"pass": [3], "fail": [9], "uncollected": None}, files=())
        self.assertEqual(replaycase.run_held_out(case, copy, replaycase.run_env(None, "t"))[0], "fail")

    def test_setup_timeout_and_exit(self):
        env = replaycase.run_env(None, "t")
        copy = replaycase.build_copy(self.case, self.copy_path())
        self.assertEqual(replaycase.run_setup(self.case, copy, env), "")
        write(os.path.join(self.case_dir, "setup.sh"), "#!/bin/sh\necho setting-up\nexit 4\n", 0o755)
        with self.assertRaises(replaycase.StepError) as cm:
            replaycase.run_setup(self.case, copy, env)
        self.assertIn("setting-up", str(cm.exception))
        write(os.path.join(self.case_dir, "setup.sh"), "#!/bin/sh\necho slow\nsleep 30\n", 0o755)
        self.case.timeout_minutes = {"setup": 0.02, "session": 1}
        with self.assertRaises(replaycase.StepError) as cm:
            replaycase.run_setup(self.case, copy, env)
        self.assertIn("within", str(cm.exception))
        self.case.timeout_minutes = {"setup": 1, "session": 1}
        write(os.path.join(self.case_dir, "setup.sh"), "#!/bin/sh\nsleep 2\necho done\n", 0o755)
        self.assertIn("done", replaycase.run_setup(self.case, copy, env))

    def test_suite_and_teardown(self):
        env = replaycase.run_env(None, "t")
        copy = replaycase.build_copy(self.case, self.copy_path())
        self.assertEqual(replaycase.run_suite(self.case, copy, env), 0)
        self.case.suite = ["sh", "-c", "test -f src/f3.txt && exit 5"]
        self.assertEqual(replaycase.run_suite(self.case, copy, env), 5)
        self.assertEqual(replaycase.run_teardown(self.case, copy, env)[0], 0)

    def test_run_env(self):
        with mock.patch.dict(os.environ, {"REPLAY_PORT_BASE": "55510", "SECRET_TOKEN": "x"}):
            env = replaycase.run_env(self.case, "replay-r-A1-s1-a1")
        self.assertEqual(env["COMPOSE_PROJECT_NAME"], "replay-r-A1-s1-a1")
        self.assertEqual(env["REPLAY_PORT_BASE"], "55510")
        self.assertEqual(env["DISABLE_AUTOUPDATER"], "1")
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "file")  # git refuses every network transport
        self.assertNotIn("SECRET_TOKEN", env)
        self.assertEqual(env["HOME"], self.roots.home)
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("REPLAY_PORT_BASE", None)
            self.assertNotIn("REPLAY_PORT_BASE", replaycase.run_env(self.case, "n"))

    def test_run_env_refuses_git_network_transports(self):
        env = replaycase.run_env(self.case, "n")
        for url in ("https://example.invalid/x.git", "ssh://git@example.invalid/x.git"):
            p = subprocess.run(["git", "ls-remote", url], cwd=self.roots.tmp, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
            self.assertNotEqual(p.returncode, 0, url)
            self.assertIn("not allowed", p.stderr, url)
        dest = os.path.join(self.roots.tmp, "local-clone")
        p = subprocess.run(["git", "clone", "-q", self.src.path, dest], cwd=self.roots.tmp, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)  # a local path is still allowed


class LoadTests(Base):
    def broken(self, stage="review", drop=(), remove=(), set_stage=None, **over):
        d = make_case(os.path.join(self.roots.tmp, "bad-%d" % len(os.listdir(self.roots.tmp))), self.src,
                      stage=stage, **over)
        with open(os.path.join(d, "case.json")) as f:
            c = json.load(f)
        for k in drop:
            del c[k]
        if set_stage is not None:
            c["stage"] = set_stage
        write(os.path.join(d, "case.json"), json.dumps(c))
        for rel in remove:
            os.remove(os.path.join(d, rel))
        return d

    def assertKey(self, key, d, partial=False):
        with self.assertRaises(CaseError) as cm:
            replaycase.load_case(d, partial=partial)
        self.assertEqual(cm.exception.key, key, str(cm.exception))
        self.assertIn(key, str(cm.exception))

    def test_valid_cases_load(self):
        self.assertEqual(self.case.id, "r-A1")
        self.assertEqual(self.case.dir, self.case_dir)
        self.assertEqual(self.case.head, self.src.head)
        fix = replaycase.load_case(self.broken(stage="fix"))
        self.assertEqual(fix.held_out["cmd"], ["true"])
        self.assertEqual(replaycase.load_case(self.broken(sandbox={"mode": "off", "reason": "db"})).sandbox["mode"],
                         "off")

    def test_each_case_error(self):
        self.assertKey("stage", self.broken(set_stage="audit"))
        self.assertKey("stage", self.broken(set_stage="fix"))
        self.assertKey("id", self.broken(id="x-A1"))
        self.assertKey("label", self.broken(label="B"))
        self.assertKey("label", self.broken(id="r-B1"))
        self.assertKey("priority", self.broken(priority=0))
        self.assertKey("priority", self.broken(priority=4))
        self.assertKey("priority", self.broken(priority=True))
        self.assertKey("source", self.broken(source="relative/path"))
        self.assertKey("head", self.broken(head="abc123"))
        self.assertKey("base", self.broken(base="Z" * 40))
        self.assertKey("bad_fix", self.broken(stage="fix", bad_fix="1" * 39))
        self.assertKey("repair", self.broken(stage="fix", repair="g" * 40))
        self.assertKey("setup", self.broken(remove=["setup.sh"]))
        self.assertKey("teardown", self.broken(remove=["teardown.sh"]))
        self.assertKey("items.json", self.broken(remove=["items.json"]))
        self.assertKey("notes.md", self.broken(remove=["notes.md"]))
        self.assertKey("defect.md", self.broken(remove=["defect.md"]))
        self.assertKey("refs", self.broken(remove=["refs/missed.expected.json"]))
        self.assertKey("report", self.broken(stage="fix", remove=["report.md"]))
        self.assertKey("ledger", self.broken(stage="fix", remove=["ledger.md"]))
        self.assertKey("sandbox", self.broken(sandbox={"mode": "off", "reason": ""}))
        self.assertKey("sandbox", self.broken(sandbox={"mode": "off"}))
        ho = {"files": [], "classify": {"pass": [0], "fail": [1], "uncollected": None}}
        self.assertKey("held_out", self.broken(stage="fix", held_out=ho))
        self.assertKey("held_out", self.broken(stage="fix", held_out={"files": [], "cmd": ["true"]}))
        self.assertKey("spec", self.broken(drop=["spec"]))
        self.assertKey("held_out", self.broken(stage="fix", drop=["held_out"]))
        self.assertKey("report", self.broken(report="x"))  # a fix key in a review case

    def test_partial(self):
        d = self.broken(stage="fix", remove=["items.json", "notes.md", "report.md", "ledger.md",
                                              "refs/missed.md"], drop=["spec", "plan", "priority", "report"])
        case = replaycase.load_case(d, partial=True)
        self.assertEqual(case.id, "f-A1")
        self.assertIsNone(case.spec)
        self.assertKey("priority", d)  # the same case is not a full one
        self.assertKey("items.json", self.broken(stage="fix", remove=["items.json"]))
        self.assertKey("setup", self.broken(stage="fix", remove=["setup.sh", "items.json"]), partial=True)
        self.assertKey("held_out", self.broken(stage="fix", drop=["held_out"]), partial=True)
        self.assertKey("priority", self.broken(stage="fix", priority=9), partial=True)


if __name__ == "__main__":
    unittest.main()
