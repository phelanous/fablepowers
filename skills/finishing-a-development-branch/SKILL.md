---
name: finishing-a-development-branch
description: Use when implementation is complete, all tests pass, and you need to decide how to integrate the work - guides completion of development work by presenting structured options for merge, PR, or cleanup
---

> Vendored from [superpowers](https://github.com/obra/superpowers) v7.0.0 by Jesse Vincent, MIT licensed; see NOTICE. Cross-references retargeted to fablepowers skills. Adapted: forge CLIs named (gh/fj/glab); provenance anchored at the project root; Step 2 prints the paths later steps use; the merge runs where the base branch is checked out; Step 1 cites a run record for the exact tree.

# Finishing a Development Branch

## Overview

**Core principle:** Verify tests → Detect environment → Present options → Execute choice → Clean up.

**Announce at start:** "I'm using the finishing-a-development-branch skill to complete this work."

**First:** commits past the reviewed head go to `fablepowers:integration-review` (Later changes).

## Step 1: Verify Tests

Run the project's full test suite (`npm test` / `cargo test` / `pytest` / `go test ./...`)
with `fablepowers:verify-done` semantics: a fresh run on this tree, output read
before you say anything about it.

**A run record for this tree counts as that run.** When this session is
finishing a plan whose workspace has a `baseline` record, ask `find` first,
in the plan worktree, exactly as `fablepowers:verify-done` says (Run records;
the helper is `../subagent-execution/suite-check` from this skill's
directory):

```bash
bash "<subagent-execution base dir>/suite-check" find "<workspace>" --command-file "<workspace>/suite-command"
```

It prints `hit <run name>` and then the record's lines, or `miss`: read
that word, not the exit status. Call it as written: literal paths, one
script call per command, no shell variables and no `$?`
(`fablepowers:subagent-execution`, Workspace and ledger: Calling the
bundled scripts).
On a hit, do not rerun: read the log and the `.done` it names now, cite
them (run name, count from the log, tree hash), and append the `check final`
line with `cited <run name>`. On a miss, run a check with id `final` through
`suite-check`, as `fablepowers:verify-done` says. With no
plan in hand, or a workspace with no `baseline` record, there is no reuse:
run the suite.

**If tests fail**, report the failures and stop — the menu comes after a green suite:

```
Tests failing (<N> failures). Must fix before completing:

[Show failures]
```

**If tests pass:** continue to Step 2.

## Step 2: Detect Environment

Run this from inside the workspace, before any `cd`:

```bash
GIT_DIR=$(cd "$(git rev-parse --git-dir)" 2>/dev/null && pwd -P)
GIT_COMMON=$(cd "$(git rev-parse --git-common-dir)" 2>/dev/null && pwd -P)
WORKTREE_PATH=$(cd "$(git rev-parse --show-toplevel)" 2>/dev/null && pwd -P)
# Project root = main checkout = first entry of the worktree list (same
# computation as fablepowers:using-git-worktrees)
MAIN_ROOT=$(git worktree list --porcelain | sed -n '1s/^worktree //p')
# Submodule: git lists the module's git dir there; its checkout is core.worktree
if [ "$MAIN_ROOT" = "$GIT_COMMON" ] && WT=$(git config --get core.worktree); then MAIN_ROOT=$(cd "$GIT_COMMON" && cd "$WT" && pwd -P); fi
# Not a checkout root (bare repo, separate git dir) -> empty
[ -n "$MAIN_ROOT" ] && [ "$(git -C "$MAIN_ROOT" rev-parse --show-toplevel 2>/dev/null)" = "$MAIN_ROOT" ] || MAIN_ROOT=""
printf 'GIT_DIR=%s\nGIT_COMMON=%s\nWORKTREE_PATH=%s\nMAIN_ROOT=%s\nBRANCH=%s\n' \
  "$GIT_DIR" "$GIT_COMMON" "$WORKTREE_PATH" "$MAIN_ROOT" "$(git branch --show-current)"
if [ -z "$MAIN_ROOT" ]; then
  echo "MAIN_ROOT is empty - Option 1 and discard need a BASE_WORKTREE (Step 3)"
  [ "$GIT_DIR" = "$GIT_COMMON" ] || echo "This worktree is host-owned - Step 6 leaves it in place"
fi
```

**Shell variables do not survive between your shell calls; the working
directory does.** Note the printed values. Every later step uses those
printed literal paths — write them into the command in place of
`<WORKTREE_PATH>`, `<MAIN_ROOT>`, etc. Never re-derive them after a `cd`:
from the main checkout, `git rev-parse` describes the main checkout, not the
worktree you are finishing. If `MAIN_ROOT` printed empty (bare repo,
separate git dir), only the `<MAIN_ROOT>` fallback is blocked: Option 1 and
discard stop and report only when Step 3 also prints an empty
`BASE_WORKTREE` (the base branch would have to be checked out in
`<MAIN_ROOT>`). With a `BASE_WORKTREE` path they proceed there, and Step 6
treats a linked worktree as host-owned. Options 2 and 3 never use
`MAIN_ROOT` and proceed normally. Never `cd ""`.

The printed values determine which menu to show and how cleanup works:

| State | Menu | Cleanup |
|-------|------|---------|
| `GIT_DIR == GIT_COMMON` (normal repo) | Standard 3 options | No worktree to clean up |
| `GIT_DIR != GIT_COMMON`, named branch | Standard 3 options | Provenance-based (see Step 6) |
| `GIT_DIR != GIT_COMMON`, detached HEAD (empty `BRANCH`) | Reduced 2 options (no merge) | Provenance-based (see Step 6) — reached only on a confirmed discard |

(The `GIT_DIR`/`GIT_COMMON` comparison is also correct inside a submodule:
its checkout reports the same directory for both; a linked worktree of it
does not.)

`MAIN_ROOT` is the project root that cleanup ownership (Step 6) is anchored
to, and where the merge falls back to when the base branch is not checked
out anywhere.

## Step 3: Determine Base Branch

The base branch is whatever this work forked from — usually named in the
plan, the conversation, or the branch's upstream. If it is not already
known, ask: "This branch split from <your best guess> - is that correct?"
Confirm before merging: merging into the wrong base is expensive to undo.

Once the base is confirmed, find where it is checked out (any directory of
the repo works; still no `cd` needed):

```bash
BASE=<base-branch>
BASE_WORKTREE=$(git worktree list --porcelain | awk -v ref="branch refs/heads/$BASE" '/^worktree /{p=substr($0,10)} $0==ref{print p}')
printf 'BASE_WORKTREE=%s\n' "$BASE_WORKTREE"
```

Empty means `<base-branch>` is not checked out in any worktree. Use the
printed value as `<BASE_WORKTREE>` below.

## Step 4: Present Options

**Normal repo and named-branch worktree — present exactly these 3 options:**

```
Implementation complete. What would you like to do?

1. Merge back to <base-branch> locally
2. Push and create a Pull Request
3. Keep the branch as-is (I'll handle it later)

Which option?
```

**Detached HEAD — present exactly these 2 options:**

```
Implementation complete. You're on a detached HEAD.

1. Push as new branch and create a Pull Request
2. Keep as-is (I'll handle it later)

Which option?
```

Present the menu exactly as written — concise, with every option coming
from the list above. Discarding the work happens only in response to your
human partner explicitly asking for it (see "If your human partner asks to
discard the work" below). Wait for their answer; the integration decision
is theirs.

## Step 5: Execute Choice

### Option 1: Merge Locally

If `<BASE_WORKTREE>` and `MAIN_ROOT` both printed empty, stop and report:
there is nowhere to check `<base-branch>` out. An empty `MAIN_ROOT` blocks
nothing else — with a `<BASE_WORKTREE>` path, merge there, and Step 6 treats
the worktree as host-owned.

The merge runs in the worktree where `<base-branch>` is checked out — never
`git checkout <base-branch>` from inside the feature worktree (git refuses
while the base is checked out elsewhere, and it would strand the feature
worktree on the wrong branch).

- **`<BASE_WORKTREE>` printed a path:** merge there. If `git status
  --porcelain` there shows uncommitted changes, ask before merging into them.
- **`<BASE_WORKTREE>` printed empty:** check `<base-branch>` out in
  `<MAIN_ROOT>` only if `git -C "<MAIN_ROOT>" status --porcelain` prints
  nothing and `<MAIN_ROOT>` is not on some other in-progress branch (in a
  normal repo it is on the feature branch itself, which is fine). Otherwise
  ask your human partner where to merge.

```bash
cd "<BASE_WORKTREE>"   # or "<MAIN_ROOT>" when BASE_WORKTREE was empty
# git checkout <base-branch>   # only when BASE_WORKTREE was empty
git pull                       # skip if <base-branch> has no upstream
git merge <feature-branch>

# Verify tests on merged result
<test command>
```

If tests fail on the merged result: stop, leave the worktree and branch in
place, and investigate — nothing has been pushed, so the merge is local
and recoverable.

Once the merged result is green: clean up the worktree (Step 6), then,
if Step 6 removed it or there was none (normal repo), delete the branch:

```bash
git branch -d <feature-branch>
```

If Step 6 left a host-owned worktree in place, the branch is still checked
out there and `git branch -d` would fail. Skip it and report: "Branch
<feature-branch> stays checked out in the host-owned worktree <WORKTREE_PATH>."

### Option 2: Push and Create PR

```bash
git push -u origin <feature-branch>
# From a detached HEAD, name the new branch on the remote:
# git push origin HEAD:refs/heads/<new-branch>
git remote get-url origin
```

Then create the pull/merge request against `<base-branch>` with the CLI for
the remote's forge. User instructions naming a forge or CLI win; otherwise
pick by the remote's host:

| Forge | Auth check | Create |
|-------|-----------|--------|
| GitHub | `gh auth status` | `gh pr create --base <base-branch> --head <branch> --title "<title>" --body-file <body.md>` |
| Forgejo / Gitea family (incl. Codeberg) | `fj auth list \| grep -qxF '<host>'`, then `fj -H <host> repo view <owner>/<repo>` | `fj -H <host> pr create "<title>" --repo <owner>/<repo> --base <base-branch> --head <branch> --body-file <body.md>` |
| GitLab | `glab auth status` | `glab mr create --target-branch <base-branch> --source-branch <branch> --title "<title>" --description-file <body.md> --yes` |

- Run the auth check first; the CLI must be installed and authenticated for
  the remote's host. For `fj`, `<host>` is the remote URL's hostname with no
  port and `<owner>/<repo>` its path without `.git`. `fj auth list` prints
  one logged-in host per line; the `repo view` probe confirms the host and
  repo resolve. Do not gate on `fj whoami`: it needs the `read:user` scope,
  which a least-privilege repo/PR token lacks. Passing `-H <host>` is why an
  SSH remote carrying a port (`ssh://git@host:2222/...`) no longer matters;
  with `-H` set, also pass `--repo`.
- Read-only probes cannot prove write scope (a public repo answers
  anonymously). If the create command itself fails, fall back to the
  creation URL the forge printed on push and report the CLI's error.
- Write the body to a file first (outside the repo). Follow the repo's
  PR/MR template and conventions if present. Each command above is fully
  non-interactive: title and body file given, plus `--yes` for glab — do not
  drop those flags, or the CLI opens an editor or prompt.
- For a host the table does not name (self-hosted Forgejo, Gitea or
  GitLab), probe with the auth checks — `fj auth list | grep -qxF '<host>'`
  followed by `fj -H <host> repo view <owner>/<repo>`, and
  `glab auth status --hostname <host>` — and treat whichever succeeds for
  that host as the forge.
- If no matching CLI is installed and authenticated, use the creation URL
  the forge printed on push.
- Report the PR/MR URL to your human partner.

Keep the worktree — your human partner iterates on PR feedback there.

### Option 3: Keep As-Is

Report: "Keeping branch <name>. Worktree preserved at <path>."

### If your human partner asks to discard the work

This path exists only as a response to an explicit request to throw the
work away. If `<BASE_WORKTREE>` and `MAIN_ROOT` both printed empty, stop
and report — there is nowhere to step out of the worktree to.

First work out what will actually be deleted, from the printed Step 2
values and the Step 6 ownership check (run it now; it needs no `cd`):

- **Normal repo** (`GIT_DIR == GIT_COMMON`): the branch and its commits.
  There is no worktree to delete.
- **Owned worktree** (check prints `owned`): the worktree, then the branch
  and its commits.
- **Host-owned worktree** (check prints `host-owned` — every linked
  worktree when `MAIN_ROOT` printed empty, and Claude Code's
  `.claude/worktrees/…`): Step 6 never removes it, so its branch stays
  checked out there and cannot be deleted. Nothing is deleted — unless the
  harness's workspace-exit tool created this worktree in this session and
  its **remove** action is usable; then that action deletes the worktree
  and its branch.

**When nothing will be deleted** (host-owned, no usable exit tool), do not
ask for confirmation — delete nothing and report:

```
<WORKTREE_PATH> is host-owned, so I will not remove it. Branch <name>
stays checked out there with all its commits (on a detached HEAD: the
commits stay reachable from that worktree's HEAD). Nothing was deleted.
To finish the discard, remove the worktree with the tool that created it,
then run `git branch -D <name>`.
```

**Otherwise** confirm first, listing only what will be deleted (list the
branch only when `BRANCH` printed one; a detached HEAD has none):

```
This will permanently delete:
- Worktree at <path>     (omit in a normal repo)
- Branch <name>          (omit on a detached HEAD)
- All commits: <commit-list>

Type 'discard' to confirm.
```

Wait for that exact confirmation. When it arrives:

```bash
cd "<MAIN_ROOT>"   # or "<BASE_WORKTREE>" when MAIN_ROOT printed empty
```

Then:

- **Normal repo:** check out `<base-branch>` in `<MAIN_ROOT>`, then
  force-delete the branch (below).
- **Owned worktree:** clean it up (Step 6); once it is removed,
  force-delete the branch (below). If removal stays refused, stop: the
  branch is still checked out there.
- **Host-owned with the exit tool:** use its **remove** action (Step 6); it
  deletes the branch too, so skip `git branch -D`.

On a detached HEAD there is no branch: skip the branch deletion.

```bash
git branch -D <feature-branch>
```

## Step 6: Cleanup Workspace

**Runs for Option 1 and confirmed discards.** Options 2 and 3 always
preserve the worktree. Both callers have already changed directory out of
the worktree — removal must run from outside it — and use the printed Step 2
values, from before that directory change.

**If `GIT_DIR == GIT_COMMON`:** Normal repo, no worktree to clean up. Done.

**If `MAIN_ROOT` printed empty:** host-owned — leave it in place and skip
the branch deletion (see below).

**Ownership is anchored at the project root.** This skill removes a worktree
only when its path is under `<MAIN_ROOT>/.worktrees/` or
`<MAIN_ROOT>/worktrees/` (where `fablepowers:using-git-worktrees` creates
them). Every other worktree — Claude Code's `<MAIN_ROOT>/.claude/worktrees/…`,
any native tool's worktree, and a user-declared location outside those two
directories — is host-owned and never auto-cleaned. Check with the printed
values:

```bash
WORKTREE_PATH='<WORKTREE_PATH>'; MAIN_ROOT='<MAIN_ROOT>'
case "$WORKTREE_PATH" in
  "$MAIN_ROOT"/.worktrees/?*|"$MAIN_ROOT"/worktrees/?*) [ -n "$MAIN_ROOT" ] && echo owned || echo host-owned ;;
  *) echo host-owned ;;
esac
```

**Owned:** we own cleanup. First check for **nested task worktrees**:
`fablepowers:subagent-execution` puts a parallel plan's task worktrees inside
the plan worktree, at `<WORKTREE_PATH>/.worktrees/`. Removing the plan
worktree deletes that ignored directory even when a task worktree in it holds
uncommitted edits — git does not refuse — so check each one first. List each
with its branch, from git's registrations rather than from the directory:

```bash
git worktree list --porcelain | awk -v p="<WORKTREE_PATH>/.worktrees/" '
  index($0, "worktree " p) == 1 { w = substr($0, 10); b = "" }
  w != "" && /^branch refs\/heads\// { b = substr($0, 19) }
  w != "" && $0 == "" { print w "\t" b; w = "" }
  END { if (w != "") print w "\t" b }'
```

Each line is `<nested>`, a tab, and its branch (empty when detached).

- A `<nested>` whose directory no longer exists is a stale registration: it
  holds no files, so it counts as clean.
- For every other one, run `git -C "<nested>" status --porcelain -uall`. If
  any prints anything, **stop: remove nothing**, and show your human partner
  each dirty nested worktree with its file list, as for a refused removal
  below.
- Once every one is clean, run `git worktree prune` (it drops the stale
  registrations), remove each one whose directory exists with
  `git worktree remove "<nested>"` (never `--force`), then delete each listed
  branch that is an `fp/` branch, as subagent-execution's cleanup does:
  `git branch -d <branch>`. If `-d` refuses, the branch isn't merged: stop
  and report, never `-D`.

Then remove the plan worktree:

```bash
git worktree remove "<WORKTREE_PATH>"
git worktree prune  # Self-healing: clean up any stale registrations
```

**If removal is refused** (`contains modified or untracked files`): the
worktree holds files that exist nowhere else — uncommitted plans, notes,
or scratch work. Never `--force` on your own initiative. Show your human
partner what is at stake and ask:

```bash
git -C "<WORKTREE_PATH>" status --porcelain -uall
```

```
Worktree removal refused — these files were never committed:

<file list>

1. Commit them to <branch> before cleanup
2. Move them into <main repo root>
3. Delete them (unrecoverable)

Which?
```

Carry out the choice, then remove the worktree.

**Host-owned:** never `git worktree remove` it — leave it in place. The
branch stays checked out there, so skip the branch deletion and report
"Branch <name> stays checked out in the host-owned worktree <WORKTREE_PATH>."
If the harness's workspace-exit tool created this worktree in this session
(Claude Code `ExitWorktree`), you may offer it: action **keep** by default;
**remove** (deletes the worktree *and* its branch) only when your human
partner explicitly asks — a confirmed discard counts — and never after
Option 2 or 3, since the PR or kept work needs the branch. Before a
**remove**, run the nested task worktree check from **Owned** above on this
worktree: a dirty one stops the removal, and clean ones are removed, with
their `fp/` branches, first. If the tool is not
usable for this worktree, leave everything and say so.

## Quick Reference

| Option | Merge | Push | Keep Worktree | Cleanup Branch |
|--------|-------|------|---------------|----------------|
| 1. Merge locally | yes | - | owned: no; host-owned: yes | owned: yes; host-owned: no (reported) |
| 2. Create PR | - | yes | yes | - |
| 3. Keep as-is | - | - | yes | - |
| Discard (explicit request only) | - | - | owned: no; host-owned: yes | owned: yes (force); host-owned: no (reported) |

## Common Rationalizations

| Excuse | Reality |
|--------|---------|
| "Tests passed earlier this session" | Run the suite on the tree you are about to integrate, or cite a run record for that exact tree that `find` returns now, its log and its `.done`'s `exit` line read now. A green run only proves the tree it ran on, and memory of a run is not a record. |
| "They obviously want it merged" | Integration is your human partner's decision. Present the menu and wait. |
| "They seem done with this feature — I'll offer to discard it" | The menu is complete as written. Discard happens only when your human partner asks for it in so many words. |
| "'Yeah, get rid of it' counts as confirmation" | Only the typed word `discard` authorizes deletion. |
| "The PR is up, so the worktree is clutter now" | PR feedback gets fixed in that worktree. It stays until the work lands. |
| "This other worktree looks stale — I'll clean it too" | Clean up only worktrees under `<MAIN_ROOT>/.worktrees/` or `<MAIN_ROOT>/worktrees/`. Everything else — `.claude/worktrees/`, custom locations — belongs to the host. |
| "It's under some `worktrees/` directory, so it's ours" | Only the project root's `.worktrees/` and `worktrees/` count. `.claude/worktrees/` is Claude Code's. |
| "I'll just `git checkout main` here and merge" | Merge where the base is checked out (`BASE_WORKTREE`), never from inside the feature worktree. |
| "Removal refused — `--force` is just finishing the cleanup" | The refusal means files exist only in that worktree. `--force` destroys them permanently. Show your human partner and ask. |
| "The merged-result failure is probably flaky" | A failing merged result stops everything. Branch and worktree stay put while you investigate. |
| "The base branch is obviously main" | Confirm the fork point or ask. Merging into the wrong base is expensive to undo. |
| "The push was rejected — force-push will fix it" | A rejected push means the remote moved. Investigate; force-push only on your human partner's explicit request. |

## Integration

**Called by:**
- Called after `fablepowers:integration-review` passes, no commit is past the reviewed head unreviewed, and `fablepowers:verify-done` has run

**Pairs with:**
- **fablepowers:using-git-worktrees** - Cleans up worktrees that skill created under the project root's `.worktrees/` or `worktrees/`
