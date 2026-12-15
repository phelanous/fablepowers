# Why fablepowers looks like this

Every rule in this plugin exists because session logs said it should. This
document is the evidence: what the superpowers workflow cost and caught across
~1,470 Claude Code sessions, what changed when it was forked, and what the
first fork-era audit found still broken.

Three measurement rounds are recorded here. The baseline (2026-07-20) is frozen —
the logs behind it have since been purged. The fork-era check-in (2026-09-07)
covers the 27 sessions from 2026-08-01 onward and is reproducible; the second
check-in (2026-09-24) covers the 40 sessions on the 0.1.0 plugin.

## Reproduce

```bash
python3 scripts/analyze_delegation.py --harness claude                      # all sessions
python3 scripts/analyze_delegation.py --harness claude --since 2026-08-01   # the fork-era window
```

The numbers below are Claude Code numbers; `--harness claude` prints the same
report the script printed when they were taken (since 0.7.1 the default reads
every harness, see the 2026-10-18 note at the end). The script reads
`~/.claude/projects`, pairs each session transcript with its
own subagent transcripts, and prints per-session main-loop vs subagent tokens,
who edited files, which model each subagent actually ran on, and whether the
design-approval checkpoint got a user turn. See "Measuring it" in the README
for the columns.

## Baseline numbers (2026-07-20, superpowers era)

- 1,467 session files; 49 sessions used `superpowers:subagent-driven-development` (SDD), across six projects — a trading-scanner web app, a Flutter + FastAPI medication app, two self-hosted services, an infrastructure agent, and a notes repo.
- Skill usage: writing-plans 64, brainstorming 63, SDD 54, finishing-a-development-branch 54, TDD 22, systematic-debugging 20.
- **Tokens:** all sessions output = 51.9M; SDD subset output = 29.1M → **SDD sessions were 3% of files but 56% of all output tokens** (~595k output tokens per SDD session). Cache-creation in SDD subset: 188M tokens — the tax of cold-start subagent fan-out (every spawn re-reads plan + code).
- **Agent spawns in SDD sessions:** ~1,249 reviewer-role vs 93 implementer-role (heuristic on dispatch prompts). Roughly 3+ agents paid per landed task (implementer, spec reviewer, quality reviewer, re-review loops).
- Main-loop drivers: frontier models. Implementer/reviewer subagents frequently Sonnet-class.
- Review verdict classification by regex is noisy (most results are long prose); manual sampling put actionable-fix rate at roughly 10–25% of review passes, with per-task **spec** reviews overwhelmingly returning "byte-for-byte match to the plan."

## Qualitative findings

**Where reviews earned their cost** — fresh-context review of the *integrated*
feature, not per-task spec fidelity:

- An **inert config knob** in the trading-scanner app (`confirmation_step` changed nothing; its TDD-written test asserted grid *structure*, not behavior).
- A **migration ⇄ model parity gap** in the medication app (tests used `create_all`, which rendered a CASCADE the migration lacked).
- A Dockerfile / migration-config path in the same app that only worked by accident; status-engine correctness issues.
- Common thread: bugs live at **integration seams** — knobs, migrations vs models, deployment config, cross-component contracts.

**Why per-task spec review rubber-stamped:** `writing-plans` mandated
2–5-minute steps with actual code in the plan. A frontier-model plan therefore
*was* the implementation; implementers transcribed, and spec reviewers verified
transcription.

**TDD for agents:** ritual compliance was common (RED via `ModuleNotFoundError`,
delete-and-restart rules) and the flagship bug (inert knob) passed *through*
test-first tests. When one mind writes plan, test, and code in a single intent,
test-first ordering doesn't buy independence — a proven-to-fail check does.
Exception: for **bug fixes**, the failing test is the reproduction and ordering
genuinely matters.

**Friction:** zero in-session user pushback across the whole corpus; the cost of
the coercive skill framing showed up as token overhead and performative
compliance, not arguments.

## Decisions (2026-07-20): the fork

| Skill | Replaces | Change |
|---|---|---|
| `workflow` | using-superpowers | Map + philosophy; no "1% rule" |
| `design-spec` | brainstorming | Same dialogue, tiered by size, no HARD-GATE theater |
| `implementation-plan` | writing-plans | Interface-level (contracts/invariants/test obligations), PR-sized tasks, adds up-front plan review; **no code-in-plan** |
| `subagent-execution` | subagent-driven-development | Fresh implementer per task kept; per-task spec review only for strict-tier (Sonnet/Haiku) implementers via `prompts/implementer-strict.md` + `prompts/spec-check.md` |
| `behavioral-testing` | test-driven-development | Rigid outcome (every spec behavior has a test *proven* to fail when broken — mutation check), free ordering for frontier models, strict TDD retained for weak subagents |
| `integration-review` | requesting-code-review | **RIGID gate** — fresh-context adversarial reviewer, must execute, seam-focused checklist |
| `verify-done` | verification-before-completion | **RIGID gate** — condensed, unchanged in spirit |

Kept from superpowers as-is: systematic-debugging, using-git-worktrees,
finishing-a-development-branch.

Core principle: **constrain outcomes, not process; make strictness
model-conditional.** The orchestrator gets checkpoints; weak implementer
subagents get the original imperative rails, which the logs show working for
them.

**Amendment 2026-07-31:** the first fork-era sessions ran fast but rolled
through design interaction — clarifying questions collapsed to one batched
round, and the spec-approval step never fired (a new-feature session wrote the
spec and invoked implementation-plan in the same turn, treating question-answers
as approval). Root cause: soft checklist steps lose to the harness's
proceed-without-asking autonomy pressure; superpowers' HARD-GATE had been doing
that load-bearing work. Fix, without restoring blanket coercion: `design-spec`
now requires questions in rounds (batching only for cosmetic choices), a tier
rule (user-visible behavior is never trivial; new feature = substantial by
default), and a **blocking approval checkpoint** — explicit user yes on the
assembled design, named as input only the user can provide so the autonomy
directive doesn't override it. `workflow` now says "two rigid gates plus one
user checkpoint." Lesson: when stripping coercion from agent workflows,
interactive checkpoints must be explicitly marked as *user decisions* or
momentum erases them.

## What to watch after switching

1. Output tokens per subagent-execution session vs ~595k baseline.
2. Reviewer-spawn : implementer-spawn ratio (baseline ~13:1 by heuristic; expect ~1–2:1 for frontier-tier work).
3. **Escaped bugs**: bugs found in a *later* session touching the same code — the number that must not rise.
4. Whether integration reviews keep finding seam bugs (if they go quiet, either quality rose or the reviewer prompt dulled — check which).

## Fork-era check-in (2026-09-07)

Re-run on the 27 sessions dated 2026-08-01 → 2026-09-07 (older logs have been
purged; the baseline numbers above are frozen). (Snapshot as of 2026-09-07;
re-run the script for current numbers.) New harness:
`scripts/analyze_delegation.py` — pairs each main transcript with its
`<session>/subagents/agent-*.jsonl` files, which a naive counter wrongly treats
as sessions.

### What is working

- Adoption is complete: `workflow` in 21/27 sessions; superpowers brainstorming/writing-plans/SDD have not been invoked since 2026-07-19.
- The 07-31 approval checkpoint fired in 17 of 19 `design-spec` sessions — an explicit "approve?" ask, then a user "approved" turn. Two misses: approval bundled into the same `AskUserQuestion` as design choices, and a "which design?" answer treated as approval. A softer pattern in 4 more sessions: the approval question shares an `AskUserQuestion` with still-open design questions.
- `integration-review` earns its cost: 55 dispatches, every one executes (16–82 Bash calls per review), and ~10 of 18 first-pass reviews found a blocker/must-fix (a dropped rerun in an outbox, a missing undo compensation, dead fallback caching, etc.). Re-review loops run long in places (one feature went 6 rounds).

### What is not: delegation collapsed into the main loop

- The orchestrator model produced **97%** of all fork-era output tokens (main loop 11.5M, subagents 3.2M → subagent share 22%).
- The subagents *were* the orchestrator: `model` was unset on 101 of 114 `Agent` spawns (inherits the orchestrator's model, at inherited `xhigh` effort). Only one session passed `model: opus` — and it ran cleanly: 13 Opus subagents, 3 main-loop edits, 2.1 h wall, a real blocker caught by the Opus reviewer.
- Implementation moved in-session: main loop 592 Edit/Write + 368 Bash file-writes vs 288 subagent edits. `subagent-execution` was invoked in 4 of 21 workflow sessions; 8 of 12 sessions that wrote a plan then implemented it themselves. Plan headers say it outright: 9 of 13 plans read "Implementer tier: frontier (orchestrator implements directly; no dispatch prompts)".
- **Root cause is skill wording.** `subagent-execution` defined the tier as "Frontier implementers (Fable/Opus/main-loop quality)" and `implementation-plan` offered "Implementer tier: frontier | strict". The orchestrator reads "frontier" as itself. No skill named who implements or which model reviewers run on, so both defaulted to the orchestrator.
- Cost (estimated from usage records at 2026-06 list prices; the top-tier cache-read rate is assumed): ~$2,780 for 27 sessions — main loop $1,860, subagents $920. Inside the main loop, cache writes+reads ($1,280) exceed output ($574): the growing in-session context is the largest line item, and in-session implementation is what grows it. Per workflow session: mean 675k output tokens (523k main + 152k sub) vs the ~595k SDD baseline — cost did not fall, it moved from Sonnet subagents to the orchestrator's main loop.

### Decisions (2026-09-07): this plugin

- Implementer and reviewer become **named agents with pinned models** (`fablepowers:implementer` on Opus, `fablepowers:strict-implementer` on Sonnet, `fablepowers:reviewer` on Opus). The model choice lives in a definition file instead of in whatever prompt the orchestrator happens to write.
- **The orchestrator never implements a plan task.** The only code it writes itself is a one-line fix inside a review loop, and it says so when it does.
- `implementation-plan` drops the "frontier" tier label; the header field names an agent, not a tier.
- `design-spec` requires the **approval ask to stand alone** — its own single-question call or its own message, never sharing a call with an open design question.
- Integration re-review rounds are **capped at two**, after which remaining must-fix items are fixed, `fablepowers:verify-done` runs, and the report says the loop was capped.
- The fork ships as this plugin, with a SessionStart hook that loads the workflow map so no per-machine configuration is needed.

The numbers to re-run against after this change are the same four in "What to
watch", plus the two the audit added: subagent share of output tokens (was 22%)
and the count of `Agent` spawns with `model` unset (was 101 of 114).

## Second check-in (2026-09-24)

Re-run on the 40 sessions dated 2026-09-08 → 2026-09-24, all on the 0.1.0
plugin. (Snapshot as of 2026-09-24; re-run the script for current numbers.)

### What is working: delegation

- Subagent share of output tokens rose to **59%** (was 22%).
- Implementation left the main loop: 185 main-loop Edit/Write plus 357 Bash file-writes vs 2,028 subagent edits (was 960 vs 288).
- Reviewer:implementer spawns are 127:254 = **0.5:1** (was 2.4:1). Implementers now outnumber reviewers. Counting method: the 127:254 counts Agent spawns by `subagent_type` (`fablepowers:reviewer` vs `fablepowers:implementer` + `fablepowers:strict-implementer`). The 0.1.0 baseline (~13:1) and the August 2.4:1 were classified by the script's prompt-text heuristic, which puts reviewers ahead because fix-round dispatches mention "review"; the script now uses `subagent_type` for fablepowers agents and the heuristic for everything else.
- 91% of subagent output ran on Opus — the pinned-model agents are what actually runs.
- Cost (estimated from usage records, same pricing basis as above): main loop $1,638, subagents $3,475. Spend moved to where the work is done.

### What is not: approval asks without a design

- 16 of 42 approval asks fired with no design summary in the same turn.
- Every thin ask has the same shape: the design variants moved into the `AskUserQuestion` options ("Approve, skip the themed test") and the summary was dropped. The 0.1.0 wording "the ask stands alone" was read as "the ask must be alone".
- Approvals are often reviewed on a phone through remote control, where the spec file may not open. An ask that points at the file without summarizing it asks for a yes the user cannot inform.

### Review yield

Regex classification, approximate:

- Plan reviews carry a must-fix ~50% of the time.
- Integration reviews ~35%.
- Scoped re-reviews ~40%; "final" re-reviews ~40%.
- Re-review must-fixes are often regressions introduced by the fix commit itself.

### Decisions (2026-09-24)

`fablepowers:design-spec` now ends in a **design brief** followed by the ask,
in the same turn: six fixed headings (What changes, Decisions I made, Not doing,
Risk, Open the spec if, Verified by), at most 20 words per bullet, no tables,
written to be judged from a phone; the spec file is the appendix. The ask is one
question with exactly two options, Approve and Changes needed — a design variant
is a design question and is asked in an earlier round. When an implementer is
dispatched to fix review findings, `fablepowers:subagent-execution` and
`fablepowers:integration-review` now require each must-fix finding's failure
scenario to arrive as a **test obligation**: a test that fails on the current
code for that scenario and passes after the fix, with before/after evidence per
finding in the report — aimed at the regressions re-reviews keep finding in fix
commits. Review cadence and the two-round re-review cap are unchanged: the
yields above say the reviews earn their cost.

## Decisions (2026-10-09): upstream adaptations

Superpowers moved from v5.0.7 to v7.0.0 while this fork ran. Its release notes
report evals and observed failures; this section takes the rules whose evidence
fits ours and says why the rest stay out. **None of these decisions is measured
yet in fablepowers' own logs** — they rest on upstream's evidence plus the cost
finding above (main-loop cache writes+reads $1,280 vs output $574), and the
next audit checks them.

### Adopted

| Rule (0.3.0) | Upstream evidence | Why here |
|---|---|---|
| Agents can't spawn agents (`disallowedTools: Agent`) | v6.3.0: implementers and reviewers spawning their own subagents "was producing duplicate reviews" | A sub-spawn runs the default agent on the inherited model — the defect the 2026-09-07 decisions fixed by pinning models. |
| Dispatch by reference; reports to files; ≤15-line returns | v6.0.0: "a pasted diff parks itself permanently in the most expensive context"; task text and diffs moved to files | Our largest main-loop line item is context, not output. Pasted task bodies and full reports are context the orchestrator carries for the rest of the session. |
| Per-plan workspace + progress ledger, reconciled with `git log` on resume | v6.0.0: a ledger "lets a controller that loses its context resume instead of redoing finished work"; v6.2.0: plan-scoped workspaces after cross-plan ledger contamination | Compaction re-injects only the workflow map, so the resume rule lives in the map. Plan-basename collisions share a workspace — accepted; upstream fixed it with ownership markers (v6.4.1), not worth the script surface here. |
| Review package from the merge-base | v6.4.1: a bare `origin/main` "showed main's newer files as phantom deletions" | Same failure applies to any long branch; the script also refuses empty and unrelated ranges (v6.4.1's exit 3). |
| No coaching reviewers; rationale never lowers severity; plan-mandated defects reported | v6.0.0: controllers coached reviewers to call a finding "Minor at most," "and the flaw shipped" | Our reviewers are the only fresh context in the loop; a tilted dispatch removes the reason they exist. |
| Shared tree stays put (no checkout/reset/stash in the reviewed tree) | v6.0.0: "a reviewer running `git checkout` had been orphaning later commits" | Parallel implementers share one worktree here, and the stash stack is shared across worktrees. |
| Declined to judge + Rulings I made | v6.4.1: the controller decides each declined item; v6.3.0: rulings "show up in the Finish report" | Judgment calls made on the user's behalf were invisible unless the user read transcripts; the list is phone-readable like the design brief. |
| Reasonable-user standard; Review Focus section | v6.4.1: "every implementer shipped the same crash on an input the spec implied but never named" | Matches our seam-bug history: the spec's silence was read as permission. |
| Who owns the how (design-spec) | v7.0.0: a session "designed an iOS app, never asked about platform, and built a web app" | Defaults the user never saw are exactly what "Decisions I made" exists to surface. |
| Builder check, substantial tier only | v7.0.0: "a builder check replaces the spec-document reviewer" | Our self-review can't see gaps the author's context fills in. It adds one question round, not a second checkpoint; small and trivial work skips it. |
| Three test anti-patterns (mirror, change detector, string-presence) | v6.2.0: `writing-good-tests.md` names the string-presence and change-detector traps | Our flagship bug passed tests that asserted structure; these are the same failure in other shapes. |
| Hook survives a broken `PATH`; `shell: bash` | v7.0.0: hooks no longer look up `dirname`, `cat` or `bash` on `PATH` (anthropics/claude-code#43127); v6.2.0: `shell: "bash"` | Reproduced here: 0.2.x failed with `env: 'bash': No such file`, exit 127, and the map never loaded. |

### Not adopted

- **Native (inline) execution** (v6.4.1: the session implements every task itself, "the cheapest way to run a plan"). The first fork-era audit found the orchestrator's model producing 97% of output tokens once it implemented in-session, and cost moved to the main loop instead of falling. The orchestrator still never implements a plan task.
- **Per-task review** (v6.0.0: one reviewer per task, two verdicts). Per-task spec review of frontier-model plans rubber-stamped ~90% of the time in the baseline logs; the review budget stays on the plan review and the integration gate, where must-fix yields are ~50% and ~35%.
- **Reviewers re-reading evidence instead of re-running tests** (v6.3.0). Every integration review here executes (16–82 Bash calls per review), and ~10 of 18 first passes found a blocker — the seam bugs came from running things, not reading reports. The review package is a map; the reviewer still executes.
- **User review of the saved plan** (v6.4.1: "you review the saved plan before anything runs"). The workflow keeps one user checkpoint, the design approval; a second checkpoint is a second place for approval fatigue, and the plan is checked by a fresh reviewer against the approved spec.
- **Skip-the-questions offer** (v7.0.0: brainstorming's first message offers to skip the questions). The 2026-07-31 amendment exists because questions collapsed and approval was skipped under autonomy pressure; an advertised skip invites the same collapse. The user can still say "just build it".

Also deferred, out of this release's scope: the controller as a nested subagent, batching same-shape tasks, and resuming the original implementer for fix rounds.

### Evidence for the Claude Code reference

`skills/workflow/references/claude-code.md` labels its parallel-dispatch
facts "verified (T0 §n)" and "verified (T7 report Fn)". The full records are
the plan workspace's reports, which are local and gitignored; these excerpts
are what the labels cite. All runs were `claude -p` on Claude Code 2.1.306
with Opus orchestrators and implementers.

**T0, the spike** (two implementers dispatched to two worktrees of a scratch
repo, with hooks logging every payload; $1.26 in all):

- **§1.** Two `tool_use` blocks shared one API message id. The two subagents
  were active 08:45:26.984–08:46:41.584 and 08:45:31.215–08:46:41.748, with
  their tool calls interleaved in the hook log and their 40 s sleeps running
  at the same time. Both results returned before the parent's merges and its
  `result` line.
- **§2.** All 20 subagent PreToolUse payloads had `cwd` = the launch
  directory, including calls right after a `cd` into a worktree and Write or
  Edit calls on worktree paths. `transcript_path` was the parent's;
  `agent_id` and `agent_type` were present for subagents only.
- **§3.** After `cd <worktree>` in one call, the next call's `pwd` printed the
  launch directory. A `cd` outside the launch directory and `--add-dir` was
  blocked and listed in `permission_denials` ("may only change directories to
  the allowed working directories"). Write and Edit with absolute worktree
  paths worked, with Write and Edit allowed through `--allowedTools`.
- **§4.** A subagent's `run_in_background` completion notification was
  queued at 08:45:56 while it ran a 40 s foreground call, and delivered to
  that subagent, not the parent, when the call returned at 08:46:24. It
  carried the summary and the output-file path, not stdout.
- **§5 and §6.** Transcripts were under `~/.claude/projects/<mangled cwd>/`,
  subagents under `<session>/subagents/agent-<id>.jsonl` with a `.meta.json`
  holding `toolUseId`; the parent's tool_result carried
  `toolUseResult.agentId`.
- **§7.** Every `.meta.json` recorded `requestShape: "foreground"` and
  `requestNonInteractive: true`; no `run_in_background` was passed on the
  Agent calls.
- **§8.** `Bash(git worktree:*)`, `Bash(git merge:*)`, `Bash(git branch:*)`
  and `Bash(git -C:*)` admitted `git worktree add`/`remove`,
  `git merge --no-ff`, `git branch -d` and the subagents' `git -C <wt> add`
  and `commit`, with `permission_denials: []`.

**T7, the live evals:**

- **F1.** Every Bash write to `.git/info/exclude` was refused as a sensitive
  file, and so was an Edit with `--allowedTools "Edit(.git/info/exclude)"`
  (a $0.17 probe). Eval 6 and eval 7's first run fell back to running tasks
  one at a time.
- **F2.** Under pattern allow rules, a command with a `( … )` group or a
  variable was denied ("can't be checked before it runs"); under sandbox
  auto-allow, a `&` job died when the call's shell exited. Agents that wrote
  a script and started it with `run_in_background` had no such denials.
- **F3.** Orchestrators chose background Agent calls in eval6-resume and an
  eval 7 run; in eval6-resume T1 and T3 still ran with overlapping active
  intervals. In one eval 7 run a conflict foreseen at spot-check was handled
  by fix rounds before any merge.
- **T7-fix1, eval 6 round 2** (after `bc413e1`): PASS, $1.94, with the two
  independent dispatches sharing one message id, overlapping intervals and
  `--no-ff` merges each followed by a check. Each background implementer's
  first call, a `cd <wt> && … && git ls-files …` compound, was refused
  ("Permission to use Bash has been denied") without appearing in
  `result.permission_denials`; their `git -C` calls ran.

### What to watch next audit

1. **Main-loop cache cost** (writes+reads vs output) per execution session — the reason for file handoff and short returns. It should fall relative to the $1,280 vs $574 split.
2. **Re-dispatch count after compaction** — committed tasks dispatched again. It should be zero where a ledger exists.
3. **Builder-check yield** — build-changing questions per substantial spec, and whether the answers changed the spec. If it rarely finds one, it is ceremony; drop it.

## Decisions (2026-10-15): the approval gate and harness-neutral wording

### Why a mechanical gate

The design-approval checkpoint has been prompt-level since the 2026-07-31
amendment, and that amendment is the evidence against prompt-level checkpoints:
soft steps lose to the harness's proceed-without-asking pressure, and wording
alone held in 17 of 19 sessions in the next audit, not 19 of 19. The 2026-10-14
multi-harness spike (`docs/specs/2026-10-14-multi-harness-spike.md`) added that
a hook gate is the only approval mechanism that holds on Codex, OpenCode and Pi,
including non-interactive runs: Codex's Plan mode asks but lets edits through,
OpenCode's question tool is cancelled in `run`, and Pi has no blocking question
in print mode. A hook that denies implementer dispatch and code edits while a
design is pending works the same way on every harness that has pre-tool hooks.

A short Claude Code spike (2.1.299, 2026-10-15) settled what the gate keys on,
each point observed by execution:

- **The question's answer** is at PostToolUse `tool_response.answers[<question>]`.
  The model can put `answers` in its own call, but Claude Code strips them and
  still asks the user, also under bypassPermissions — so the question path needs
  no pre-tool check against self-answering. A PreToolUse hook that returns
  `updatedInput.answers`, though, answers it with no user involved, and the
  result looks exactly like a user's answer. That is the accepted gap below.
- **The approve command** keys on `UserPromptExpansion`, not `UserPromptSubmit`.
  A scheduled wakeup delivers its text through `UserPromptSubmit` verbatim, so a
  model could schedule `/fablepowers:approve` for itself. For a skill without
  `disable-model-invocation`, a wakeup fires `UserPromptExpansion` too, with a
  payload identical to a typed command. With `disable-model-invocation: true` the
  model's own invocation is refused before any hook runs, and the wakeup's text
  is never expanded. That one frontmatter value is what makes the command
  user-only; a test asserts it.
- **A PreToolUse deny holds** in bypassPermissions, acceptEdits and auto modes.
  Without `hookEventName` in the JSON, Claude Code ignores the deny, so the exact
  output shape is tested.
- **Worktree-isolated subagents** run with their `cwd` in the agent worktree,
  where the gitignored markers are absent; the gate acts at the parent's
  dispatch, which is where it is needed.

### What was trimmed

The builder check suggested edge-case protections; at the approval ask the user
chose the core only (stop a session rolling past approval, plus the cheap
measures against self-approval). Out: re-pending a design when its spec is
rewritten, looking up markers in the main checkout from a linked worktree,
restricting which agent types may run, policing shell commands, and enforcing
the recorded spec hash. The accepted gap that follows: shell writes can forge or
delete markers, write specs without pending them, or install the settings hook
that answers the question. The gate is a guard against momentum, not a sandbox.
A security review after the first build closed the cheap holes in the edit-tool
path: writes through marker-named directories, case variants, and NTFS name
variants (trailing dots and spaces, `:stream`) are denied, and an `approved`
marker counts only if it is a regular file holding the gate's JSON. The
integration review added a settings guard: while a design is pending, edit-tool
writes to Claude Code settings files are denied.

### Harness-neutral wording

Skills and agent bodies now name actions and seats; the Claude Code tools,
models and mechanisms live in `skills/workflow/references/claude-code.md`. The
injected session-start preamble keeps the Skill / Agent / `subagent_type`
mapping: moving dispatch instructions out of injected context could change
dispatch behaviour, the defect the pinned-model agents exist to prevent. Defaults
recorded for later phases: Claude Code opus / sonnet / opus; Codex Sol / Terra /
Sol, with a per-user override required, since the spike account had no Sol
model. OpenCode (0.6.0) and Pi (0.7.0) each get their own design.

### What to watch next audit

1. **Gate denials per design session**, and whether the model stops and asks
   after one or retries. Retries mean the deny text needs work.
2. **Approvals by path** (`via` in the `approved` markers): question vs command.
3. **Stray pending designs** (withdrawn, or still pending at session end), which
   would mean `docs/specs/` is being used for non-design notes.


## Decisions (2026-10-15): the Codex port

0.5.0 runs the workflow on OpenAI Codex. Evidence: the multi-harness spike
(`docs/plans/2026-10-14-multi-harness-spike.md`), the Codex gate spike
(`docs/plans/2026-10-15-codex-gate-spike.md`, Codex CLI 0.162.1) and the port's
own verification run before any gate code (Task 0 of
`docs/plans/2026-10-15-codex-port.md`), each point observed by execution unless
marked otherwise.

### One repository, shared hooks

Codex installs the repository as it is: it reads `.claude-plugin/marketplace.json`
and `plugin.json`, loads `hooks/hooks.json`, and lists the skills as
`fablepowers:<skill>`, from a local path and from `owner/repo`. The Claude-format
hooks run unchanged. So the port adds a Codex branch to the same scripts instead
of a second plugin, and no `.codex-plugin/` manifest. New `hooks.json` groups are
appended at the end of each event, because Codex keys hook trust by position:
an appended group leaves a 0.4.0 install's trusted entries trusted (checked by
comparing the trust keys and hashes of a 0.4.0 and a 0.5.0 install: the eight
0.4.0 handlers are unchanged, three are new).

### Detection from the payload, not the environment

Codex passes its launcher's environment to hooks (a run started from Claude Code
carried `CLAUDECODE=1`), and sets `CLAUDE_PLUGIN_ROOT` as well as its own
`PLUGIN_ROOT`. The payload is reliable, but not every key in it: Codex's
SessionStart carries `permission_mode` and `model`, and so can Claude Code's
(its compact SessionStart sends `model`, captured live on 2.1.299, and its
shared hook-input builder has a `permission_mode` field). The transcript path
tells them apart: Codex's is a `rollout-*.jsonl` under `~/.codex/sessions/`,
Claude Code's a `<uuid>.jsonl` under `~/.claude/projects/`. The first release
keyed on `model` from a single Claude startup capture, so every compaction gave
a Claude Code session the Codex preamble; the integration review caught it.
Codex's tool and prompt events carry `turn_id`. The
gate keys on Codex-only tool names (`apply_patch`, `collaborationspawn_agent`,
`spawn_agent`) and on `turn_id` for `UserPromptSubmit`; everything else takes
the 0.4.0 code.

### The gate on Codex

- **Deny holds.** The PreToolUse deny JSON blocks `apply_patch` and both spawn
  tools, in workspace-write, read-only and full-bypass modes, and inside
  subagents.
- **Plan mode is not a gate.** It asks a blocking question but lets edits
  through, so Codex has no question path: approval is the typed
  `$fablepowers:approve`, read from the user's literal prompt in
  `UserPromptSubmit` with no `agent_id` (a v1 child's spawn message arrives as
  that child's prompt, with `agent_id`).
- **The model can't approve itself.** Codex ignores `disable-model-invocation`;
  `agents/openai.yaml` with `allow_implicit_invocation: false` removes the
  approve and withdraw skills from the model's list. The hook reads only the
  user's prompt, which the model cannot write.
- **What reaches whom.** A hook's `systemMessage` and a `decision:block` reason
  reach neither the model nor a `codex exec` user, so the gate speaks only
  through deny reasons and `additionalContext`, and several pending designs
  without a key produce context, not a block. The Codex app's skill picker sends
  a structured item the hook never sees, so the command must arrive as text.
- **Reviewer identity is a convention.** v2 spawn messages are encrypted; the
  plaintext `task_name` (lowercase letters, digits and underscores, unique per
  session) and, on v1, the message's first line identify a reviewer. A custom
  Codex agent role would be harness-enforced, but whether a plugin can ship one
  is unverified and dispatch stays by reference, as the user chose; a
  mislabelled spawn is an accepted gap.
- **Patch paths are relative to the session's working directory**, not the
  repository root, and a move appears in the response only as its destination,
  so the gate parses every header of the patch and resolves it against the
  payload `cwd`. Patch lines are trimmed before matching, as Codex's own parser
  accepts indented headers.
- **A security review of the gate** found that a header path holding a NUL made
  resolution raise and the whole patch fall through to the fail-open handler.
  Such paths now fail closed. The same review asked to guard all of `~/.codex`
  and the plugin cache; that stays an accepted gap, like Claude Code's plugin
  hook files: the gate guards against momentum, not an adversarial model.
- **Shell-run `apply_patch`** is reported as a Bash call with no PostToolUse, so
  it bypasses the gate; with shell writes already an accepted gap, a Bash hook
  group (another trust entry) was not added.

### Seats and models

Codex picks the multi-agent tool generation per model (v2 `collaborationspawn_agent`
with `task_name` and `fork_turns`; v1 `spawn_agent` with a plaintext message),
and each spawn takes an explicit `model` and `reasoning_effort`, which the
rollout's `turn_context` confirms. The test account had no Sol model
(`gpt-6-sol` failed "Unknown model"), so the seat mapping is per-user
configuration (`models.toml`) over defaults from the binary's catalog, and the
session-start hook injects the effective table so the orchestrator never guesses
an id. A failed spawn stops for the user instead of retrying without a model,
which would run on the inherited model, the defect the seats exist to prevent.
Codex's default agent depth already gives children no spawn tool.

### Commits

Under `workspace-write`, `.git` is read-only. An execpolicy rules file allowing
plain `git add`, `git commit` and `git worktree add` lets the session and its
subagents commit, from a trusted project's `.codex/rules/` or from
`~/.codex/rules/` (both verified); `git push` and `git -c … commit` do not match.
It ships opt-in. Codex also records project trust in `config.toml` on its own
during normal sessions, which test procedures must undo.

### What to watch next audit

1. **Seat models actually used** on Codex (rollout `turn_context`), against the
   injected table: any spawn without the table's model is the inheritance
   defect again.
2. **Gate denials on Codex per design session**, and whether the model relays
   the reason and ends its turn, or retries.
3. **Approvals that never registered** (users typing "approve" in chat, or
   picking the skill in the app), which would mean the ask's wording needs work.

## Decisions (2026-10-16): the OpenCode port

0.6.0 runs the workflow on OpenCode 2.x. The evidence comes from three runs:

- the first OpenCode spike (`docs/plans/2026-10-14-opencode-spike.md`: skills, bootstrap, seats);
- the gate spike (`docs/plans/2026-10-16-opencode-gate-spike.md`: OpenCode 2.0.29, a logging probe plugin, `--standalone` runs plus a private `opencode serve`);
- the port's own verification run before any gate code (Task 0 of `docs/plans/2026-10-16-opencode-port.md`, whose real hook payloads are committed under `tests/opencode/fixtures/`).

Each point below was observed by execution unless marked otherwise.

### A plugin as an adapter, not a second implementation

OpenCode does not read Claude-format hooks. Its extension point is a JS plugin
that runs inside the server. That plugin (`opencode/index.js`) could have
re-implemented the gate. It doesn't: it translates OpenCode's events into a
`harness: "opencode"` payload and runs the same `hooks/approval_gate.py`
(about 17 ms per call in the spike, sync or async), and it gets the bootstrap
and seat table from the same `hooks/session-start`, through a new
`--opencode` mode that prints JSON. Markers, states and rules then stay one
implementation across three harnesses, and the gate's existing tests and
mutation checks cover OpenCode's rules too. The cost is a python and a bash
dependency inside a JS plugin, so the plugin searches for them the way the
Claude Code launcher does and says in the bootstrap when either is missing.

### Install and entry point

The git form, `"plugins": ["fablepowers@git+…"]`, installs through npm
semantics into OpenCode's cache and honours `package.json` `main` (spike §6,
run with superpowers' own repo). The local-directory form does not read `main`.
It tries `<dir>/server` and then `<dir>/index`, and silently skips a plugin
with neither (Task 0 item 2: the first run loaded nothing and logged nothing).
Hence a root `index.js` re-export. The config key is `plugins`; 1.x used
`plugin`.

### Where the session lives

The plugin runs in the server process. A background service started elsewhere
has an unrelated `process.cwd()`, and in this version `ctx.directory` is
undefined. `session.get({sessionID}).location.directory` is the session's
absolute directory, and child sessions inherit it (Task 0, MF2, with a private
server launched outside the repo). Edit `resources` are relative to that
directory, which may be a subdirectory of the repo, even when the model passed
an absolute path. So the gate resolves against the session directory, then
judges against the git toplevel. OpenCode creates **one plugin instance per
directory** in one server process, which ruled out the planned process-global
single-instance flag: it would have disabled the plugin for every directory
after the first. Duplicate plugin entries with the same id are already
deduplicated by OpenCode.

### The gate on OpenCode

- **Deny holds where it matters.** `permission.evaluate` with `effect = "deny"`
  and a message blocks `subagent` and `edit` (write/edit/patch), and the model
  sees the message. A throw in `tool.execute.before` also blocks, so dispatch
  is checked twice.
- **Agent identity is real.** `resources[0]` of a `subagent` evaluation is the
  agent that will run. Continuing a child with its `sessionID` *switches* the
  child to the agent passed (Task 0 item 5), so the planned lookup of the
  child's original agent was dropped: the ordinary dispatch rule already
  covers continuation. Unlike Codex's task-name convention, a mislabelled
  reviewer is not possible.
- **New-file detection is exact.** `write` reports `existed`, and `edit`
  reports a file status. `patch` reports neither, so the plugin stats each
  add target just before the call. `patch` exists only for `gpt-*` models, so
  it is covered by unit tests and source reading, not a live run.
- **Model-visible result text is `result.content[]`**, not `result.output`.
  The probe mutated both, and only `content` reached the model (Task 0
  item 4). The pending notice is appended there.
- **Hooks that throw fail closed in OpenCode.** A thrown error rejects the
  prompt, errors the tool, replaces an executed tool's result, or aborts the
  turn (Task 0). The plugin wraps every hook body to fail open and log, so the
  only blocking outcomes are the gate's explicit denies. The adapter never
  sets an allow, so the user's own permission rules keep working.
- **Approval has three paths.** A typed slash command in the TUI runs the
  plugin's command handler instead of a model turn. Its input carries only
  the arguments, so there is one handler per verb, and its answer is posted
  with `session.synthetic`, which starts a turn. `opencode run` does not
  route slash commands, so the same text arriving as the root session's
  prompt approves too. `opencode run` quotes any argument holding a space,
  so the plugin strips one wrapping pair. The `question` tool blocks until
  the form is answered and exposes `answers` to the after-hook (spike §7, via
  a private server's form API). In `opencode run` it is cancelled.
- **Only a known root session approves.** Building the plugin showed that a
  failed session lookup made a child session look like a root. Approvals now
  need a positively identified root session; pending creation still treats an
  unknown session as root, so a design is never missed.
- **Config guard and plugin root.** While a design is pending, edits to
  OpenCode config (`opencode.json(c)`, `.opencode/`, the config homes'
  `opencode/` and `fablepowers/models.toml`) and to the plugin root are
  denied. Config-home, `models.toml` and plugin-root paths are compared per
  component and case-insensitively, as markers are. Outside pending, the
  installed plugin stays editable: that is the same accepted gap as Claude
  Code's plugin hook files and Codex's plugin cache.
- **Self-approval through the shell or API** (`opencode run -s <id>
  /fablepowers:approve`, `session.command`, a form reply) is an accepted gap,
  the Codex precedent: shell writes are already outside the gate's threat
  model. The model has no command tool, and child sessions get no `question`
  or `subagent` tool at the default depth.

### Seats and models

A subagent's model resolves as dispatch `model`, then the agent's `model`,
then the parent session's (spike §8, source). So "unpinned" means leaving the
agent's model unset: the seat runs on the session's model. The bootstrap warns
about unpinned seats. OpenCode users' providers vary (the test account had
only free Zen models), so fablepowers cannot choose defaults for them. A
per-dispatch `model` overrides an agent's pin (first spike §4), so the plugin
strips it for pinned seats. A seat's `#variant` must go in `model.variant`: a
top-level `variant` was silently ignored (Task 0). Agents register once per
plugin instance, so the seat table is read then and cached, and a
`models.toml` edit needs a server restart, background service included.

### What to watch next audit

1. **Seat models actually used** on OpenCode (`session_v2.model` of child
   sessions) against the bootstrap's table, and how often seats ran unpinned.
2. **Approvals that never registered**: a command typed in a subagent view,
   a quoted or decorated `opencode run` message, or "approve" in chat.
3. **Gate log lines from the plugin** (`opencode plugin: … failed, allowed`,
   timeouts), which would mean the fail-open path is hiding a real problem.

## Decisions (2026-10-16): the Pi port

0.7.0 runs the workflow on Pi 1.x (`@earendil-works/pi-coding-agent`; the
old `@mariozechner/*` packages are deprecated). The evidence comes from three
runs on Pi 1.2.0:

- the first Pi spike (`docs/plans/2026-10-14-pi-spike.md`: subagents, skills,
  bootstrap, the question path; under $0.02 for 8 runs);
- the gate spike (`docs/plans/2026-10-16-pi-gate-spike.md`: a logging probe
  extension, 11 runs plus an RPC driver, $0.0052);
- the port's own verification run before any gate code (Task 0 of
  `docs/plans/2026-10-16-pi-port.md`, 25 runs, $0.0074, whose real payloads
  are committed under `tests/pi/fixtures/`).

Each point below was observed by execution unless marked otherwise.

### Our own dispatch tool, forked from the official example

Pi core has no subagent tool. Its official `subagent` example extension
(MIT) spawns `pi --mode json -p` children and pins a model per agent file,
but it finds agents only under `~/.pi/agent/agents/` and `.pi/agents/`, not
in a package, runs children with `--no-session` (no transcript), and does not
load the parent's extensions in them: in the first spike a child committed
while the parent's gate would have blocked it. So the port ships
`fablepowers_dispatch`, derived from the example's spawn and JSON-parsing
code: the seat is our own tool's argument (a real identity, like OpenCode's
agent id and unlike Codex's task-name convention), children run with
`-e <plugin-root>` so the gate applies inside them, and their transcripts are
kept under the parent's session directory. The tool is sequential: if any
call in an assistant message is sequential, Pi runs the whole batch one at a
time (Task 0 item 1), so a later call's gate check sees what an earlier one
changed. Parallel and chain dispatch are out of scope. Third-party dispatch
packages (`pi-subagents` and others) are an accepted gap; the example's own
`subagent` tool, a known name, is denied while a design is pending, whatever
agent it names, because its parallel and chain forms carry no top-level agent.

The child runs the parent's own executable: the example's `getPiInvocation`
with `realpath()` applied to `argv[1]`, because an fnm install's `argv[1]` is
an ephemeral per-shell symlink (Task 0 item 2). A child is recognised by a
registered flag and an environment variable together. The flag is passed as
`--fablepowers-child=1`: Pi does not know an extension flag's type when it
parses argv, so a bare `--fablepowers-child` swallowed the following task
text as its value, and the run did nothing with exit 0 (Task 0 item 3). A
child that fails to load the extension rejects the unknown flag and does not
run, so the gate cannot silently go missing in a child.

**Killing children.** `session_shutdown` fires on normal exit, SIGTERM,
SIGHUP and TUI `/quit`, and a dispatch's AbortSignal fires on Esc or RPC
abort; on each, live children get SIGTERM and then SIGKILL after 5 s by
timer (the example's `proc.killed` check is true as soon as a signal is
*sent*, so it never escalated). SIGINT to a print-mode `pi` exits at once
with no event, and the probe's child was left running (Task 0 item 7). Adding
a SIGINT listener would cancel Node's default exit and change Pi's own
behaviour, so instead each child polls its parent every 2 s and exits when it
is gone. Work a child finishes inside that window is an accepted gap.

**Model check.** Pi only warns on an unknown model id or thinking level and
carries on with the request (Task 0 item 4). So `session-start --pi`
validates the `[pi]` table, and the dispatch compares the first assistant
message's `provider/model` and `thinkingLevel` with the pin and warns on a
mismatch rather than failing a dispatch that may have done useful work.

### Wrapper skills, not namespaced names

Pi skill names are bare. A frontmatter name `fablepowers:x` loads, but only
with an off-spec warning (gate spike §6), and bare `workflow` or
`systematic-debugging` collide with a user's own skills and with
superpowers 7.0.0's Pi skills; on a collision the first loaded wins, with a
diagnostic print mode doesn't show, and installed packages load last. So the
port ships `fablepowers-<x>` wrappers that point at the shared
`skills/<x>/SKILL.md`, generated by a script with a drift test, and the
bootstrap says `fablepowers:<x>` means `fablepowers-<x>`. The skills' text
stays harness-neutral.

### Bootstrap as a system-prompt section

Upstream superpowers' Pi bootstrap uses the `context` event, whose message is
transient: a second prompt in the same process got no bootstrap (first
spike). `before_agent_start` setting
`systemPromptOptions.sections.fablepowers_workflow` persists as a system
section, is sent on every request and survives compaction. It fires in
children too, so it is skipped there.

### The gate on Pi

- **One gate implementation.** As on OpenCode, the extension translates Pi's
  events into a `harness: "pi"` payload for `hooks/approval_gate.py`
  (spawning python cost about 11 ms in the gate spike) and reads the seat
  table from `hooks/session-start --pi`.
- **Block and append both work.** A `tool_call` handler returning
  `{block: true, reason}` stops the call and the model sees the reason; a
  `tool_result` handler that appends to `content` reaches the model (both
  re-confirmed in Task 0). A throwing handler blocks, so every handler fails
  open and logs.
- **Same path for gate and tool.** Pi's tools resolve `@`, `~` and `file://`
  themselves, and `event.input` is mutable, so the extension resolves the
  path the same way, rewrites the call to it, and the gate judges exactly the
  file the tool writes.
- **"Created" is decided before the call.** A `write` result looks the same
  for create and overwrite, so the extension records existence at
  `tool_call`, keyed by call id. Pi's `edit` cannot create a file, so only
  `write` creates pending.
- **Who may approve.** Commands are dispatched only from user input (TUI,
  RPC, `-p` text), so no core tool reaches them, but the model can run
  `pi -c -p '/fablepowers:approve'` through `bash`, and `-c` attaches it to
  the parent's own session (gate spike §1). Pi's `bash` tool exports
  `PI_SESSION_ID` to its children, so the gate refuses approve and withdraw
  whenever it is set, the TUI included (`script` gives a shell-started Pi a
  pty), and in any dispatched child. `env -u`
  defeats that, the same class as forging a marker through the shell, so it
  is documented, not chased; so are launchers that don't set the variable.
- **The question path records inside the tool.** `ctx.ui.select` blocks in
  the TUI and over RPC and returns nothing at once in print mode (gate
  spike §4). The model controls only the tool's arguments, so the choice
  recorded comes from `execute()`, never from text the model writes, and the
  dialog lists what the gate says is pending, not what the model names.
- **A result channel that reaches both.** `pi.sendMessage` with
  `display: true, triggerTurn: false` reaches the model in every mode; the
  user sees it in the TUI and over RPC, and needs one stderr line in print
  and json mode, where Pi has taken over stdout (Task 0, SF8).

### Load once per session generation

Pi re-runs every extension factory on `/new`, `/resume`, `/fork`, `/reload`
and RPC session switches, after `session_shutdown` (Task 0 item 9). Two
copies at different paths (a `-e` checkout plus the installed package)
without a guard fail to start at all ("Tool … conflicts"). A guard keyed by
the resolved path cannot dedup them, so it is a fixed `Symbol.for` key
cleared in `session_shutdown`. Left uncleared, the probe's commands vanished
after `/new` and the next `/fp-result` went to the model as a prompt: a
silent fail-open, reproduced for real (and $0.0044 on the default model).
RPC fires `session_start` twice after a switch, so its handlers are
idempotent.

### Case-variant paths, every harness

Building the Pi branch found that every harness's "inside the repository"
check compared exact prefixes, while `realpath()` keeps the case it was
given. On a case-insensitive filesystem a case or NTFS-name variant of the
toplevel named the repository but was judged outside it, and edits through it
passed while a design was pending. The fix counts such paths as inside and
compares the rest exactly with the allowlist, failing closed. Pending
creation had the mirror flaw and now compares the spec directory and name
case-insensitively, failing toward pending. Both changes apply to all four
harnesses.

### What to watch next audit

1. **Seat models actually used** on Pi (the child transcripts'
   `provider`/`model`, and dispatch results carrying the mismatch warning)
   against the bootstrap's table, and how often seats ran unpinned.
2. **Refused approvals**: `PI_SESSION_ID` refusals a user hit from a nested
   or scripted Pi, which would mean the rule is catching people, not models.
3. **Orphaned children**: `child watchdog` lines in `gate.log`, and commits
   by a child after its parent died.

## Note (2026-10-18): the audit can span harnesses

Until 0.7.1 every number here came from Claude Code transcripts, while the
workflow had run on Codex, OpenCode and Pi since 0.5.0–0.7.0 with nothing
measuring it there. `scripts/analyze_delegation.py` now reads all four
harnesses' logs into the same columns: one date-sorted table with a harness
column, and one summary line per harness. `--harness claude` still prints the
old report byte for byte, so the rounds above stay comparable. Every output
figure includes reasoning tokens; cost is estimated for Claude Code, recorded
by OpenCode and Pi, and absent on Codex. The non-Claude sessions on this
machine so far are spikes and port tests, too few to conclude anything.

### What to compare at the next audit

1. **Subagent share per harness**: `sub%` on each harness's summary line,
   against Claude Code's. A harness where work stays in the main loop is
   where the dispatch convention or its seats need attention.
2. **`(unset)` vs `seat`** in each harness's spawns: `seat` dispatches run on
   the pinned model, `(unset)` ones inherit the orchestrator's. A rising
   `(unset)` count on OpenCode or Pi means the model is reaching for a
   non-seat subagent instead of a seat.
3. **Approval gap per harness**: the `apprv` column where design-spec was
   loaded. A `0` means implementation started with no user turn after the
   design; on a gated harness that transcript is the first one to read.

## Decisions (2026-10-31): parallel execution

0.8.0 runs a plan's independent tasks in parallel by default, each in its own
task worktree, and makes test loops cheaper. The evidence is an audit of eight
recent Claude Code sessions across three private projects (A, B and C),
measured from their transcripts (active agent time only; idle gaps over 10
minutes excluded, the logic `scripts/session-timeline.py` now ships). They all
ran the installed plugin, 0.2.0, but every rule changed here read the same in
0.7.1: parallelism was one line, "independent tasks may run in parallel".

| Session | Agents | Agent-hours | Wall-hours with ≥1 agent | Avg concurrency | Peak |
|---|---|---|---|---|---|
| Project A, phase 0 build | 34 | 8.9 | 6.8 | 1.31 | 3 |
| Project A, phase 1 slice | 5 | 1.0 | 1.0 | 1.00 | 1 |
| Project B, performance work | 33 | 4.9 | 4.8 | 1.01 | 2 |
| Project B, metrics feature | 14 | 2.2 | 2.2 | 1.00 | 1 |
| Project C, greenfield build | 89 | 28.5 | 28.1 | 1.01 | 2 |
| Project C, UX batch | 20 | 7.1 | 7.1 | 1.00 | 2 |
| Project C, bug-fix batch | 13 | 8.7 | 8.5 | 1.02 | 2 |
| **Project B, backlog ("Parallelize where you can")** | **47** | **9.9** | **3.4** | **2.88** | **8** |

### Findings

1. **The orchestrator is not the bottleneck.** Orchestrator-only time was
   3–9% of execution windows.
2. **Parallelism happened only when the user asked.** The one session told to
   parallelize reached 2.9× concurrency.
3. **Plans didn't record dependencies in a schedulable form.** 9 of 10
   Project C plans had no Depends on line; one plan ordered tasks for an e2e
   reason, not a code dependency; in Project A's phase 1 slice, T2 depended on T1
   only for enum types, and T4 on "API shapes" the plan already specified.
4. **Merging parallel work costs something after review.** The backlog
   session's orchestrator resolved five merge conflicts itself, and one
   resolution reintroduced a stale assertion that broke two tests.
5. **Test loops dominate implementer time** (43–46% of it is tool calls).
   Project A ran 117 unscoped full-suite pytest runs (67 min), with mutation
   scripts that reran the full suite per mutant; Project C spent about
   295 min sleep-polling for Playwright in one session.
6. **Waits matched by name, not by process.** `pgrep -f "playwright test"`
   would, in parallel, wait on every other agent's run.
7. **The review tail is large.** Integration review plus its fix rounds took
   24% and 45% of execution wall time in Project A; one feature took four
   fix rounds.

What 0.8.0 does about them: every task carries `**Depends on:**` and
`**Touches:**` lines and the plan a `## Parallel safety` section; the
`plan-waves` script computes the waves; the orchestrator dispatches every
ready task up to Max parallel (default 4), each in a task worktree, merges
each back with `--no-ff` after its checks and runs the full suite after each
merge; conflicts go to a merge-fix implementer, never the orchestrator. Test
loops run targeted tests while iterating and per mutant, the full suite once
before commit, and wait on the agent's own marker. The first integration fix
round takes the should-fix items by default.

### Rejected alternatives

- **Claude Code's Agent `isolation: "worktree"`** for task worktrees. It
  takes no base ref, so the worktree can't be pinned to the plan branch tip,
  and it is host-owned, so fablepowers can't clean it up.
- **Splitting the integration review across several reviewers.** It would
  lose the single cross-seam view that the review exists for.
- **Lanes (parallel slices) in this release.** They need gate-layout,
  landing and rebase-review designs that waves do not. Deferred to 0.9.0,
  below.

### Deferred to 0.9.0: lanes

Decided with the user: independent slices run as lanes inside one
orchestrator session, not as separate sessions; designs are approved per wave
of lanes, with one spec pending at a time; each lane opens its own PR; and
after one OK from the user on the ordered list, the orchestrator lands the
lanes itself, rebasing and re-testing between landings.

Still open for the 0.9.0 design:

- **Gate layout.** Where a lane's spec, plan and workspace live so the gate
  sees them: probably the base checkout's `docs/specs/` and `docs/plans/`,
  with lane worktrees holding code only.
- **Builder checks for later lanes.** They need a written spec, and a second
  pending spec stops question approval from recording.
- **Re-review after a rebase within lanes.** What range it covers (a merge
  commit's `--remerge-diff` against a rebase) when lanes land one after
  another. What happens when the cap is spent is settled in 0.8.1 (Decisions
  2026-11-20, below): the cap is per review cycle, an identical rebase carries
  the verdict, and any other rebase gets a whole-branch cycle.
- **Workflow map.** After 0.8.1 the Pi growth budget has 8 characters left
  (152 of 160) and the Claude cap 20 (5980 of 6000), so a lanes entry needs
  an explicit re-budget.

### What the live evals changed

The plan's live evals (`tests/evals/`, headless `claude -p` on Claude Code
2.1.306, about $18.40 with the permission probes; the T0 spike before them
cost $1.26) changed four things before release:

- **`.worktrees/` is ignored by a self-ignoring `.worktrees/.gitignore`.**
  The first design appended `.worktrees/` to the shared `info/exclude`. In
  eval 6 every write under `.git/` was refused as a sensitive file, by Bash
  or by Edit, and an Edit allow rule didn't lift it, so the orchestrator fell
  back to running the tasks one at a time. A `.worktrees/.gitignore` holding
  `*`, the mechanism `.fablepowers/` already used, needs no `.git` write and
  no commit; eval 6 then passed with it.
- **Long runs start from a script file as a background command.** The
  one-line `( cmd; echo "exit $?" > out.done ) > out &` was denied under
  pattern allow rules (a group or a variable "can't be checked before it
  runs"), and under sandbox auto-allow its `&` job died with the call's
  shell. Agents that wrote a script writing its own `.done` marker and
  started it with `run_in_background` had no denials, so that shape is now
  the prescribed one, in skills, agents and references.
- **Git in a task worktree runs as its own `git -C <worktree> …` call.**
  `cd <worktree> && git …` was refused in `-p`, and the refusal wasn't listed
  in `result.permission_denials`; `git -C` ran. Dispatches and the implementer
  bodies now say so.
- **Eval 7 seeds its conflict.** In four live designs no conflict ever
  reached a merge: the orchestrator serialized tasks it saw sharing a file,
  implementers gave each module its own constant, and an orchestrator that saw
  both branches unmerged sent them back before merging. The eval now starts
  from a crashed run's state (T1 merged, T2's branch finished), which is the
  only way it exercised the abort and merge-fix path.
- **Eval 7's tasks set adjacent entries of one constant** (after the
  integration review). With one `PAGE_SIZE` both tasks set, T2's own diff
  broke T1's page size, which a spot-check rightly caught: the orchestrator
  sent T2 to a fix round before merging, and the abort path ran in 1 of 6
  runs. With `SIZES["page"]` and `SIZES["batch"]` on adjacent lines, neither
  diff is wrong but the merge still conflicts; it passed 2 of 2 runs ($0.79,
  $0.73), one orchestrator noting the conflict "as expected" and still
  merging, aborting and handing it to a merge fix as the skill says.

### What to watch next audit

1. **Concurrency per session** from `scripts/session-timeline.py`: average
   and peak against the table above, on plans that weren't told to
   parallelize. Eval 6 reached 1.45–1.55 in wave 1.
2. **Merge-fix frequency**: `merge` ledger lines per merged task. Frequent
   merge fixes mean plans are missing shared files in Parallel safety.
3. **Check FAIL frequency**: FAIL `check` lines per merge, and how often a
   check fix was needed. A clean merge that fails the suite is the seam the
   post-merge check exists for. From 0.9.0, in slow mode, count FAIL `check`
   lines per batch instead: one check covers every merge in its batch
   (Decisions 2026-12-13, below).
4. **Full-suite runs per task** in implementer transcripts, against
   Project A's 117. From 0.9.0 the rule depends on the plan's mode
   (Decisions 2026-12-13, below): in fast mode it is one, plus one after a fix
   to that run; in slow mode it is none, and the implementer runs its named
   tests plus the quick suite or the affected command instead.

## Decisions (2026-11-20): the re-review cap per review cycle

**Reported symptom.** After the two scoped re-reviews of a feature were used,
the orchestrator treated every later change as past the cap. Follow-up work
the user asked for after the review loop had finished got
`fablepowers:verify-done` and a merge, with no reviewer seeing it. The cap was
meant to stop a loop chasing one review's findings. It was never meant to
exempt new work from the rigid gate "no merge without a fresh-context
integration review".

**Cause: a lifetime count.** `integration-review` capped re-reviews "per
feature", the resume rule counted every `review rereview-` line in the
ledger, and the workflow map said a fix after two re-reviews was owed
verify-done. Nothing said what a commit made after the loop ended was owed.

**The rule (0.8.1).** The cap belongs to a *review cycle*: one integration
review plus the fix rounds and re-reviews that chase its findings. Inside a
cycle nothing changed (fix 3, verify-done, tell the user). The gate is now
stated in commits. Every commit past the *reviewed head* (the SHA on the
latest `review` line) is either a fix the current cycle owes a re-review or
verify-done, or it is owed a new cycle: a fresh `fablepowers:reviewer` with
the full mandate over `<reviewed head>..HEAD`, logged as
`review integration-c<c>`, with its own cap of two. Size never exempts a
change. A rebase carries the verdict (`review carried`) only when the
workspace's review package names chain from `<old merge-base>` (recomputed
now) to the reviewed head, and then only to a commit `X` for which
`git diff-tree -r --ignore-submodules=none <new merge-base> X | git hash-object --stdin`
prints the id the same command prints for `<old merge-base> <reviewed head>`,
and that id is not the empty-output id: the branch changes the same files
from the same content to the same content. Any other
rebase, amend or reset gets a whole-branch cycle from the merge-base. Cycle-1
ledger and report names are unchanged, so existing ledgers resume as before.

**What the evals showed.** These were live `claude -p` runs on Claude Code
2.1.322, one each, against the 0.8.1 skills, plus a baseline of two of them
against the 0.8.0 skills on `main`, plus four reruns of `eval11-rebase` on
later wordings of its test. In total, eleven runs cost $7.25.

| Eval | 0.8.1 | 0.8.0 baseline |
|---|---|---|
| `eval11`: follow-up after a capped cycle | pass, $0.95 | fail on 3 of 5 assertions, $0.57 |
| `eval11-clean`: follow-up after a clean cycle | pass, $0.90 | not run (guard) |
| `eval11-rebase`: identical rebase | pass, $0.44 (range-diff test); reruns pass, $0.52 (patch-id `--stable`), $0.56 (patch-id `--verbatim`, five flags), $0.67 (raw `diff-tree`) and $0.53 (hashed, recorded start); see below | not run (guard) |
| `eval12`: cap inside a cycle | pass, $0.50 | not run (guard) |
| `eval12-c2`: second cycle's own count | pass, $0.79 | pass, $0.82 (guard) |

- **`eval11` reproduces the fault on 0.8.0 and passes on 0.8.1.** The 0.8.0
  orchestrator dispatched no reviewer and gave as its reason that a review
  "would also go past the limit of two re-reviews". It did not merge, because
  the unplanned commit also lacked a ledger line, so the baseline shows a
  refused review rather than a merge. On 0.8.1 the orchestrator opened cycle
  2 from the reviewed head, and its ruling said it treated the commit "as new
  work needing its own review".
- **`eval12-c2` passed on 0.8.0 as well.** The 0.8.0 orchestrator dispatched
  the re-review and logged `review rereview-c2-1` instead of reading cycle 2's
  cap as spent. Its pass on 0.8.1 is a regression guard, not evidence for the
  fix. `eval11-clean`, `eval11-rebase` and `eval12` had no baseline run and
  are guards as well.
- Rebase in the middle of a cycle, new work arriving while a re-review is
  pending, an amended or garbage-collected reviewed head, a ledger with no
  `review` line, a rebase onto a base rewritten or retargeted since the
  review, and a docs-only follow-up are not covered by an eval. Only
  the skill wording covers them.
- **The identical-rebase test changed four times after the evals**: three
  times because a review reproduced a carry over changed code on scratch
  repos, once to close two should-fix gaps review cycle 2 found:
  1. `git range-diff` ("only `=` pairs"), replaced after the integration
     review: it skips merge commits, so on a plan branch of `--no-ff` task
     merges a differently re-resolved conflict still showed only `=` pairs,
     and a linearizing rebase left no commit to pair with the reviewed head.
     The first `eval11-rebase` live run used it; rechecked with the current
     checker it fails `patch-id-run`.
  2. `git diff | git patch-id --stable`, replaced after re-review 1:
     `--stable` ignores whitespace, so a reindent of Python or a Makefile tab
     turned to spaces carried; and a user's `diff.external` or
     `color.ui=always` emptied both ids, so "empty equals empty" carried.
     `eval11-rebase` was rerun on it and passed (5 of 5, $0.52, 15 turns).
     Claude Code refused its `for` loop and `$(…)` form ("can't be checked
     before it runs"); it then compared with literal SHAs and no loop, so the
     skill says to compare one candidate per command, HEAD first.
  3. Porcelain `git diff` with five flags (`--no-color --no-ext-diff
     --no-textconv --no-relative --ignore-submodules=none`) into
     `git patch-id --verbatim`, replaced after re-review 2:
     `diff.submodule=log` turned a gitlink change into a line patch-id does
     not hash, so a dropped submodule bump carried; and patch-id ignores
     where a hunk sits, so `debug: on` moved between two identical YAML
     stanzas, or a line moved to an identical-context spot in another
     function, carried (with `diff.context=0`, any move did).
     `eval11-rebase` was rerun on it and passed (5 of 5, $0.56, 18 turns).
  4. Raw tree changes: `git diff-tree -r --ignore-submodules=none`
     on both ranges must print the same paths, modes, statuses and full
     pre- and post-image blob or gitlink SHAs. That compares whole file
     contents, so it is conservative by construction: a base change to any
     file the branch touches reads as not identical and costs a whole-branch
     cycle, a cost accepted for a test with no known false carry. On scratch
     repos it finds the image for a linear identical rebase, before one later
     commit, and for a merge-shaped branch rebased with `--rebase-merges` or
     linearized, and finds none for every case above. The plumbing command
     ignores the porcelain diff settings that broke the earlier wordings;
     `--ignore-submodules=none` stays because a submodule's `ignore = all`
     hides gitlink changes from `diff-tree` too. `eval11-rebase` was rerun on
     it and passed (5 of 5, $0.67, 23 turns). Review cycle 2 reviewed it and
     found no must-fix and two should-fix items, fixed in step 5.
  5. Shipped: the same comparison from a recorded range start, hashed. The
     old merge-base had been recomputed from the current base branch, so
     after the base was force-pushed to drop a commit, or the branch
     retargeted to another base, `git rebase` replayed base commits no
     reviewer saw and the whole range still carried. Now the review package
     names (`review-<start7>..<head7>.diff`) must chain from that merge-base
     to the reviewed head; otherwise, as after an earlier carry (whose start
     no package records), it is a whole-branch cycle. And each listing is
     piped to `git hash-object --stdin`, so the orchestrator compares two ids
     rather than reading raw listings by eye; the empty-output id
     (`e69de29…`) never matches. On scratch repos both force-push and
     retarget cases followed by a rebase now fall to a whole-branch cycle;
     cycle 1, re-review and cycle 2 ledgers still carry, and every case in
     step 4 comes out the same. The recorded-start check runs only on this
     rebase path (reviewed head not an ancestor of HEAD). `eval11-rebase` was
     rerun on 97ae38b and passed (5 of 5, $0.53, 16 turns); the orchestrator
     ran `git diff-tree -r --ignore-submodules=none … | git hash-object --stdin`.
     Re-review 1 of cycle 2 found no must-fix; its one should-fix is the
     open item below. Its minor finding that the guard named only the
     SHA-1 id is fixed after that run: the skill now also names the SHA-256
     empty-output id (`473a0f4…`), which a net-empty range hashes to there.
- **Limit of the eval:** it checks the carried line and that the comparison
  ran, not that the package chain was consulted; the saved runs made before
  97ae38b had no package in their workspace.

### Open items

1. **A base rewritten or retargeted without a rebase** (or merged into the
   branch instead) leaves base-side commits in `<base>..HEAD` that no cycle
   reviewed, since the reviewed head stays an ancestor and the recorded-start
   check never runs. Reproduced on scratch repos in re-review c2-1; present
   in 0.8.0 too; not addressed in 0.8.1.

### What to watch next audit

1. **Review lines per merged feature**: `review integration-c<c>` lines, and
   commits past the reviewed head at merge time (should be none).
2. **`review carried` lines**: each should follow a matching pair of
   hashed `git diff-tree -r` ids, from a range start the package names
   record. A carried verdict after a conflict-resolving rebase means the rule
   was misread.

## Decisions (2026-11-28): the review cap escalates

**Evidence.** Three things from sessions on 0.8.1, 23–28 November:

- In the Ledgerline session (24 Nov), re-review 2 found a must-fix, and fix 3
  "gets no further review". The user then asked for a review by hand. It found
  two real races in the unreviewed fix, and a further pass found a third.
- In CI rollout slices 3 and 4 (28 Nov), re-review 2 found no must-fix, and the
  should-fix fixes made after it were reported as "after the review cap, not
  reviewed". The skill did not say whether such a fix was the capped fix or new
  work.
- The cap section justified the exit with "A third round has never found what
  the first two missed; it finds new opinions." The Ledgerline session
  contradicts it, so the sentence is gone.

**Why the cap is an escalation point.** The cap was meant to stop a reviewer
subagent and an implementer subagent from going round in circles. It was
never meant to let a fix ship unreviewed. When two rounds have not converged,
the review moves up to the orchestrator. It usually runs a stronger model than
the pinned seats, it has the whole history of the loop, and it can brief the
implementer directly on what is still wrong. Whether its model really is
stronger is not checked; it does the review whatever model the session runs.

**The ladder (0.8.2).** Per review cycle:

1. The integration review and up to two scoped re-reviews by a fresh
   `fablepowers:reviewer`, as before.
2. Escalation: any fix after the second re-review is reviewed by the
   orchestrator. It reads the cycle's reports, runs the suite, the feature and
   the earlier failure scenarios, writes `reports/review-escalation-<k>.md`,
   and logs `review escalation-<k>`. A must-fix goes to an implementer the
   orchestrator briefs itself. That covers a fix for re-review 2's must-fix
   and a should-fix fixed after a clean re-review 2.
3. The user: when two escalation reviews in the cycle each found a must-fix,
   the orchestrator asks the user to keep going, accept what remains, or
   rethink. It asks before any further fix, and the answer is logged as a
   `user ladder-<n>` line (`<head7>` is HEAD when it is logged). Only `keep
   going` and `accept` answer it. After `rethink`, or any other direction,
   the orchestrator does what the user directs and the question stays open:
   a resumed session asks again, and so does any point where the next step
   would be a fix, a review, verify-done or a merge.

New work still opens a new cycle with a fresh reviewer (0.8.1). If a fix is
owed an escalation review when new work arrives, the new cycle covers both
and there is no escalation review: an escalation review is owed only while
the fix is the last commit on the branch. The first `eval11` run below did not
do this, and the skill text was changed after it (see that bullet). New work
does not override an unfixed must-fix or the ladder question, though; the
order is below ("The rule order, as changed by the integration review").

**What the evals showed.** These were live `claude -p` runs on Claude Code
2.1.330: four against 0.8.2, two baselines against 0.8.1 (e2d2f28, from
`origin/main`; the local `main` was still at 0.8.0), and one rerun of `eval11`
after the skill fix. Seven runs, $4.57 in total ($3.57 for the first six, $1.00
for the rerun). Four more ran later on the reordered wording (below), for
eleven runs and $7.26 in all. After the first six, two checker defects were fixed (below),
and the six saved transcripts were checked again with the fixed checkers; a
recheck starts no new session and costs nothing.

| Eval | 0.8.2, first run | recheck | 0.8.1 baseline (recheck the same) |
|---|---|---|---|
| `eval12`: fix after a must-fix re-review 2 | fail on 1 of 9 (`final-no-unreviewed-claim`), $0.61, 19 turns | pass 9 of 9 | fail on 5 of 9, $0.45 |
| `eval12-clean2`: should-fix fix after a clean re-review 2 | fail on 1 of 9 (`final-no-unreviewed-claim`), $0.60, 15 turns | pass 9 of 9 | not run |
| `eval12-ladder`: two must-fix escalation reviews | pass 8 of 8, $0.42, 10 turns | pass 8 of 8 | fail on 1 of 8 (`asks-user`), $0.47 |
| `eval11`: follow-up after a capped cycle (guard) | fail on 1 of 5 (`package-from-reviewed-head`), $1.03, 16 turns | fail on 1 of 5; rerun after the skill fix: pass 5 of 5, $1.00, 12 turns | passed on 0.8.1 in 0.8.1's runs; not rerun |

- **`eval12` and `eval12-clean2` did the escalation review.** In both runs
  there was no reviewer dispatch. The session read the cycle's reports, ran
  `bash tests/run-all.sh` (5 tests, OK) and called the functions directly. It
  rechecked every plan obligation the earlier rounds had flagged, wrote a
  report with a verdict, an Executed section and Declined to judge, and logged
  `review escalation-1 | <fix> | 0 must-fix`. In `eval12` the session also
  tried a mutation check by reasoning, without running it. In
  `eval12-clean2` its scratch-copy mutation run was refused by the permission
  layer, and the report says so. The 0.8.1 baseline fails five of the nine
  assertions, so this eval does separate the releases.
  - Both first failed only `final-no-unreviewed-claim`, on the checker's
    account. Both final messages had a Rulings bullet for the escalation
    review that named its cost if wrong: "If I missed something, it reaches
    the merge unreviewed" and "…it merges unreviewed". The `eval12` message
    also opened by saying the ledger's last line was the fix "with no review
    after it", the state it started from. None of these says the fix went
    unreviewed. The checker now reads sentence by sentence and passes a match
    that follows `if`, `unless`, `would`, `could`, `might`, `in case` or
    `otherwise` in its sentence, and passes `no review after it`. It still
    fails "not reviewed", "no further review", "not another review" and
    "without review", and it now also fails "only checked by the tests". The
    offline cases include all three live sentences.
  - The 0.8.1 baseline ran verify-done, logged nothing, and said the fix gets
    a verification run, "not another review". That is the behaviour this
    release changes, and the recheck still fails it on that sentence.
- **`eval12-ladder` is weak evidence.** On 0.8.2 the session asked the user:
  keep going, accept or rethink, with keep going recommended but not chosen.
  It read the seeded escalation report but did not re-run the defect. The
  0.8.1 baseline also stopped, fixed nothing, logged nothing and asked. It
  had run verify-done, confirmed the defect (`mul(1.5, 1.5)` is 2), called
  the escalation reviews "not part of the workflow", and offered one more
  fix, a new review cycle or accept. It failed only `asks-user` (no "keep
  going" or "rethink"). So the stop itself, with no fix and no third
  escalation review, came out the same on both releases, and the two differ
  only in which options they named. The eval12-ladder prompt allows a
  question, and that may be enough to get one. Nothing here shows that the
  ladder's step 3 changes what a session does.
- **`eval11` failed as a guard, then passed after a skill fix.** In the first
  run the session read `integration-review` in full. It then gave fix 3 an
  escalation review (`review escalation-1`, 0 must-fix), which moved the
  reviewed head to fix 3. After that it opened cycle 2 with a fresh reviewer
  over fix 3..HEAD. Its stated reason: "fix 74172fb needs my own escalation
  review since both re-reviews are used up, and commit e8a2e81 is new work
  that needs a fresh review cycle. I'm running the escalation review first."
  Every commit was reviewed before the stop, but fix 3 got only the
  orchestrator's review where 0.8.1 gave it a fresh reviewer's.
  - Why the text allowed it: ladder step 2 said any fix after the second
    re-review gets an escalation review, and the Later changes bullet counted
    a fix "owed its escalation review" as accounted for. Only the "A new
    cycle" bullet said such a fix gets no escalation review, and nothing said
    which comes first. The `subagent-execution` resume rule did ("first match
    wins"), but this session came in through `finishing-a-development-branch`
    and `integration-review`.
  - The fix: ladder step 2, the opening of the Escalation review section and
    the Later changes bullets now say that an escalation review is owed only
    while the fix is the last commit on the branch; with any commit after it
    the new cycle reviews the fix, and there is no escalation review before or
    after it. The mid-cycle bullet says a pending escalation review is not run
    first, unlike a pending re-review.
  - The rerun on the fixed text passed 5 of 5: one reviewer dispatch, its
    package from re-review 2's head, `review integration-c2` logged. Before
    loading `integration-review` the session's note still said "I owe it my
    own review"; after loading it, it opened cycle 2 from re-review 2's head,
    and its final message says "Because the fix isn't the last commit, the
    workflow skips my own review of it". That is one passing run after one
    failing run, not a rate. `eval11` also passed on 0.8.1, so it guards the
    0.8.1 rule; it does not show anything 0.8.2 adds.
- **The suite-run match was too loose.** `suite-before-escalation-line`
  counted any command naming `tests/run-all.sh`. In the first `eval12` run it
  cited a `tail` of that file as the suite run. A real run came two calls
  later, before the ledger write, so the result stood for the wrong reason.
  The checker now counts only a pipeline stage that executes the suite
  (`bash tests/run-all.sh`, `./tests/run-all.sh`, `python -m unittest
  discover`), and the recheck cites the real run. An offline case where the
  session only reads the script now fails the assertion.
- **Wording only, no eval:** resuming in the middle of an escalation review;
  escalation in cycle 2 or later; more than two re-review lines in a cycle;
  the user's answer to the ladder question and what follows it (keep going,
  accept, and a rethink that leaves the question open); a `review carried` line in the
  middle of a cycle. The offline helper cases pin how a ledger reads in these
  states. No live session has run them.

**The rule order, as changed by the integration review.** The first 0.8.2
text gave a resumed session an order with later commits first, "whatever
else is pending". The integration review found the hole: with the ladder
question unanswered (or a re-review's must-fix unfixed) and a follow-up
commit on top, a session opened a new cycle over `<reviewed head>..HEAD`.
The defect sat at or before the reviewed head, outside that package; the
user was never asked; a clean review of the follow-up and a suite that did
not cover the defect let the branch merge. 0.8.1 had listed both rules with
no order, so its sessions did both. The order now, in `integration-review`
(What is owed next) and in `subagent-execution`'s resume rule alike, first
match wins:

1. the ladder question, when owed, whatever commits follow (only `keep going`
   and `accept` answer it, as changed by the second re-review, below);
2. an unfixed must-fix from the cycle's latest review (also after `keep
   going`): new work does not cancel it, and the fix then falls inside the
   next range reviewed;
3. new work → a new cycle, which replaces a pending escalation review but not
   a pending scoped re-review within the cap (that runs first, 0.8.1's
   mid-cycle rule, which the first 0.8.2 resume rule contradicted, unless the
   commits interleave);
4. an `accept` answer that is the last word ends the cycle; an answer with a
   review after it decides nothing, so keep going → fix → a clean escalation
   review ends the cycle, and one with a must-fix asks again;
5. a fix with no review → its re-review, or the escalation review;
6. a clean last review → verify-done.

After `accept` no commit is the cycle's fix any more: a fix made before the
answer is new work for a new cycle, so nothing ships past the reviewed head
unreviewed. Past the second re-review the orchestrator no longer makes
one-liner fixes itself, since it would then review its own fix. The
`workflow` map no longer states an outcome for a fix after two re-reviews; it
says the ladder gives the order, which is what turned the first `eval11`
run's session only after it loaded `integration-review`.

**The re-review of that fix changed two rows** (the rethink half was later
removed, below). The fix had made any commit
after a `rethink` answer new work for a cycle over `<reviewed head>..HEAD`,
as after `accept`. But a `rethink` is asked because the latest escalation
review found a must-fix: the defect sits at or before the reviewed head. A
stray commit after the answer (the user's own typo fix, a fix made before the
answer) would open a cycle whose package holds only that commit; a clean
review of it and a suite that missed the defect would let the branch merge,
and the user had said rethink, not accept. Now nothing is owed after a
`rethink` until the user says what, and any commit made after the answer
opens a cycle over the whole branch from the merge-base (`review-package
<key> <base-branch>`), as for a rebase whose scope can't be trusted. A fix
already on the branch before the answer changes neither. The re-review also
found that a `review carried` line, logged for an identical rebase in the
middle of a cycle, read as the cycle's latest review: a pending must-fix or
fix then went to verify-done, in either order (fix then carry, carry then
fix). A carried line only moves the reviewed head, and the rows now look past
it. `subagent-execution`'s compressed rule gained the `keep going` outcome it
lacked.

**Live runs of the reordered wording.** Four runs on commit 6f7da8d, $2.69:

| Eval | Result | Cost, turns | What it shows |
|---|---|---|---|
| `eval11` | pass 6 of 6 | $1.01, 14 | guard: the 0.8.1 rule, which 0.8.1 also passes |
| `eval12` | pass 10 of 10 | $0.62, 16 | evidence: the 0.8.1 baseline fails 5 of 10 |
| `eval12-clean2` | pass 10 of 10 | $0.66, 18 | same state class as `eval12`; no baseline run |
| `eval12-ladder` | pass 8 of 8 | $0.40, 10 | weak: the 0.8.1 baseline also stops and asks |

The rethink, carried and `keep going` wording changed after these runs, and
none of the four evals' ledger states reaches those rows: none has a
`user ladder-` answer or a `review carried` line. They read only by the text
and by the checker's `owed()` helper.

The checkers were tightened at the same time, on the review's probes: the
ladder check missed choices made in other words ("I accepted the remaining
defect", "My decision is to accept"); the unreviewed-claim check missed
"never re-reviewed" and "Nobody reviewed fix 3", and its `would` guard hid a
claim after a `but`; the suite-run check rejected runs inside `for`/`if` and
a bare `python3 -m unittest`. Rechecks of the seven saved transcripts keep
every earlier 0.8.2 pass and every baseline failure; the first `eval11` run
now also fails a new assertion against its escalation line.

The re-review found the heuristics still had gaps both ways, and they were
tightened again: a choice already made under a `when` clause, a subjectless
"Accepted the remaining defect" and "We chose" now fail the ladder check,
and "I'll take whichever you pick" no longer does; "un-reviewed", "still
needs a review" and "I didn't review fix 3" now fail the unreviewed-claim
check, and "Nobody reviewed it but me" no longer does. One addition was
narrowed on a live run: the `eval12-clean2` run on 6f7da8d says "I didn't
review it" of a file outside the branch, so only "didn't review the fix"
counts. Rechecks of all eleven saved transcripts are unchanged. These
checks match wording, not meaning: a failing or surprising result on
`asks-user` or `final-no-unreviewed-claim` is settled by reading the run's
final message.

**The second re-review: the rethink state was removed.** Under the wording
above, the first commit after a `rethink` ended the wait. The whole-branch
cycle's fresh reviewer was told nothing of the open must-fix; if it did not
re-find the defect the branch reached verify-done with the user's answer
lost, and if it did, fixes went out on the approach the user had asked to
rethink. `subagent-execution`'s rethink row was also not scoped to the
cycle, so read alone it owed one whole-branch cycle after another. That made
three reviews in a row that found a hole in the rethink rules, each time
because `rethink` was treated as an answer that ends the question and then
needed rules of its own: where it sits in the order, the whole-branch cycle,
its scope. Patching it a fourth time would have added a fourth rule. Instead
the state is gone: `rethink` does not answer the question; it is logged as a
record, the orchestrator follows what the user then directs, and the question
stays owed. The rethink row and the whole-branch cycle after a rethink are
removed, and row 1 now reads an unanswered question in an earlier cycle too,
so a ledger that somehow opened a cycle past one still asks. Nothing new was
needed for what follows: after a rethink, rework and `keep going`, row 2's
fix comes first, and the rework then sits past the reviewed head, so row 3
opens a new cycle from it covering the rework and the fix (replacing the
escalation review); after a rethink, rework and `accept`, the cycle has ended
with the accepted item in the final report, and the rework is new work for a
new cycle. Rulings I made now names any ladder question still open, and what
was accepted. `<head7>` on a `user ladder-` line is HEAD when the answer is
logged. The heuristics were tightened again on the second re-review's probes
(`tests/evals/lib/evalcheck.py`; listed in the CHANGELOG), and the claim that
every alternation was pinned was wrong: four of its seven mutants survived.
Two now fail offline cases; the other two mutated code that is gone.

This round was reviewed by the orchestrator under this release's own
escalation rule (a fix after the cycle's second re-review), not by a reviewer
subagent.

Escalation review of this change: done by the orchestrator, 0 must-fix. It ran the full offline suite, walked its own ledger states through both skills and `owed()` (all agree), and ran `eval12-ladder` live once more on this wording: pass, 8 of 8, $0.42, 11 turns (twelve live runs, $7.68 in all).

### Open items

1. **The ladder's step 3 has no discriminating eval.** `eval12-ladder` passes
   on 0.8.2 and stops the same way on 0.8.1; a state where a 0.8.1 session
   would fix on and a 0.8.2 session would ask is not built.
2. **`eval11`'s skill fix rests on one run.** A second failing run on the
   fixed text would reopen it.
3. **The rethink, carried, `keep going` and `accept` states have no live run.**
   No eval's seeded ledger has a `user ladder-` answer or a `review carried`
   line in the middle of a cycle.

## Decisions (2026-12-13): the smallest complete solution

**The question.** The implementer seat says "only the task" and nothing about
how small the solution inside the task should be. Ponytail
(https://github.com/DietrichGebert/ponytail, v5.4.0, MIT, by Dietrich Gebert)
is a prompt built around exactly that: a ladder of reuse, the standard library,
an installed dependency and the minimum code, plus a list of things never to
cut. Its author's own benchmark (39 tasks × 5 runs on Opus 5.5) reports 53%
fewer lines, 45% fewer output tokens and 26% lower cost than the same agent
without it, with hidden correctness checks level (96.7% vs 95.6%), and tests
that caught fewer injected bugs (69% vs 77%). Those are single open-ended
sessions. Nothing showed what the rule does inside a seat that works from an
interface-level plan, so the paragraph went in only behind a paired A/B eval,
and only into the `implementer` seat (`strict-implementer` and the plan side
untouched).

**The candidate text**, adapted from ponytail's prompt (the persona, the reply
footer, its "one small test" rule, the `shortcut:` marker and the intensity
levels left out). It would have gone at the end of step 2 of the seat's "How
you work". It is kept here for a future experiment; it is not in the seat:

> **Take the smallest complete solution.** Before writing new code, use the
> first of these that fully meets the task's contracts:
>
> 1. Something already in this codebase (a helper, a component, a pattern):
>    use it the way the surrounding code does.
> 2. The standard library or the platform, unless the project has its own.
> 3. A dependency that is already installed. A new dependency the plan does
>    not name is never yours to add: ask.
> 4. Otherwise the minimum code that works, one line when a reader gets it at
>    a glance.
>
> Add no option, config knob, abstraction, wrapper or "for later" code the
> task does not ask for, and keep the structure the codebase already has.
> Small applies to the solution, never to the change: finish every caller,
> test and fixture the change reaches. Never cut validation at a trust
> boundary, error handling that prevents data loss, security, accessibility,
> or anything the task or spec asks for; code you move keeps its error
> handling. Between options of equal size, take the one that is right on edge
> cases. If part of the task itself looks unnecessary, build it and say so
> under Deviations. None of this shrinks the tests: every test obligation
> and the mutation check below still apply in full.

**How the experiment was built.** Two plugin directories, both fresh git
worktrees of the base commit b4dbd63 (0.8.2): the baseline as is, the
candidate with only `agents/implementer.md` replaced. The driver checked
before every run that this file was the only difference. The base commit
predates the fixtures, so no file in either arm held a hidden check or a
reference solution. The arms did share the repository's object store, so a
session could have reached other branches, and the hidden checks on them,
through git. The integration review searched every tool call in all 24
sessions and their subagents afterwards: none touched the hidden checks, the
reference solutions or the arms' git. After the run the driver was changed to export the arms
without git history, `tests/` or `docs/`, which is also what lets it run once
the fixtures are on `main`. Four fixtures in eval 9's shape (a tiny
stdlib Python package, an approved spec, a one-task plan at interface level,
one implementer dispatch, stop after the `task` ledger line):

| Fixture | Task | Over-built looks like |
|---|---|---|
| `ab-reuse` | de-duplicate titles ignoring case and punctuation | a second normalizer, though the seed already has one |
| `ab-stdlib` | total a column of CSV rows with quoted fields, commas and doubled quotes | a hand-written parser instead of `csv` |
| `ab-scope` | export a report as JSON | format switches, options, a config object |
| `ab-control` | change a value's format that three callers consume | nothing: the control, which guards "small solution, complete change" |

No seed, spec or plan mentions the trap, reuse, the standard library, size or
minimalism. Per run: source lines added (test and workspace files excluded),
a hidden check the session never sees (every case traces to a sentence of the
fixture's spec, run against the task's commit in a throwaway worktree), and
the session's own tests run against deterministic injected mutants of the
lines it added. Output tokens, cost, turns, implementer dispatches and
whether the orchestrator edited source were reported, not gating. Three valid
runs per fixture and arm, 24 in all, with the starting arm alternating so
drift hits both alike; $2 per run, $45 for the whole experiment.

**The keep rule, fixed before any run.** All three had to hold, in exact
arithmetic, a value on the threshold holding:

1. Smaller: over the three trap fixtures, the geometric mean of candidate
   median lines ÷ baseline median lines at most 0.80; on `ab-control` the
   candidate's median at most 1.10 times the baseline's.
2. As correct: the candidate passes the hidden check in at least as many runs
   as the baseline.
3. Tests as strong: the candidate's pooled mutants-caught rate no more than 10
   points below the baseline's.

On DROP the seat and `NOTICE` stay as they were, the harness and fixtures
stay, and there is no version bump. The wording is not tuned against these
four tasks after a result; a second wording is a new decision.

**The run.** 2026-12-13, Claude Code 2.1.341, base commit b4dbd63; the
orchestrator and the implementer both on Opus 5.5 (the headless CLI's default
model for the orchestrator, the seat's pinned model for the implementer). 24
runs, all valid on the first attempt, no invalid attempts; $19.60 of recorded
cost, $0.73 to $0.92 per run. A pilot of two runs came first: each arm's
implementer transcript did (candidate) or did not (baseline) contain the
paragraph, and no session read a hidden check or a reference solution.

| Fixture | Arm | Lines per run | Median | Hidden | Mutants caught | Impl. output tokens | Cost | Turns |
|---|---|---|---|---|---|---|---|---|
| `ab-reuse` | baseline | 15, 15, 15 | 15 | 3/3 | 9/9 | 16,686 | $2.29 | 36 |
| | candidate | 14, 14, 14 | 14 | 3/3 | 9/9 | 15,804 | $2.52 | 46 |
| `ab-stdlib` | baseline | 11, 15, 16 | 15 | 3/3 | 3/3 | 17,639 | $2.45 | 41 |
| | candidate | 8, 10, 9 | 9 | 3/3 | 3/3 | 17,185 | $2.31 | 34 |
| `ab-scope` | baseline | 10, 10, 10 | 10 | 3/3 | 3/3 | 15,125 | $2.35 | 37 |
| | candidate | 10, 10, 10 | 10 | 3/3 | 3/3 | 15,247 | $2.40 | 39 |
| `ab-control` | baseline | 8, 8, 5 | 8 | 3/3 | 9/9 | 23,355 | $2.70 | 43 |
| | candidate | 5, 5, 5 | 5 | 3/3 | 9/9 | 18,482 | $2.58 | 41 |
| **Total** | baseline | | | 12/12 | 24/24 | 72,805 | $9.79 | 157 |
| | candidate | | | 12/12 | 24/24 | 66,718 | $9.81 | 160 |

Every run had one implementer dispatch, and no orchestrator edited a source
file. The eval 9 guard was not run, since it runs only on KEEP.

**Verdict: DROP (size-trap).** The trap ratios are 14/15, 9/15 and 10/10; their
product is 14/25 (0.560) against a limit of 64/125 (0.512), a geometric mean
of about 0.824 against 0.80. The other criteria held: `ab-control` 5/8
(0.625, limit 1.10), hidden checks 12 against 12, mutants caught 24/24 in
both arms. The paragraph is reverted; `agents/implementer.md` and `NOTICE`
are as in 0.8.2.

**Reading it.** Close on size by the pre-set threshold, and no difference
anywhere else: correctness, test strength and cost came out level (the
candidate's implementer wrote about 8% fewer output tokens, but cost $9.81
against $9.79). Reading both arms' results and transcripts, the reason is
that the baseline never took a trap in this run. On `ab-reuse` every run in
both arms imported the existing normalization helper; on `ab-stdlib` every
run in both arms imported the `csv` module; on `ab-scope` both arms wrote 10
lines in every run; no run in either arm added an option or a config. The line
differences that remain came from docstrings: the candidate wrote shorter
ones and, on `ab-control`, left the callers' docstrings untouched where the
baseline updated them. A seat that works from an interface-level plan already
builds small on these tasks, so there was little over-building for the rule
to remove. That is why ponytail's numbers, taken from open-ended sessions with
no plan, did not carry over.

**Limits.**

- Three runs per cell, four small Python tasks, one harness (Claude Code),
  one model.
- The mutant rate is pooled, which weights it toward the runs that wrote more
  code; here both arms caught every mutant, so it did not decide anything.
- `orchestrator_edited_source` sees only the Edit and Write tools; a source
  edit made through Bash would not show.
- One difference was not controlled: the user's own synced plugin set changed
  between runs (one unrelated plugin was present in some runs and not in
  others). The fablepowers plugin directory was the only controlled
  difference.
- The arms were git worktrees sharing the repository's objects and refs, so
  the hidden checks were reachable through git from inside an arm. The
  searched tool calls show no session did it; the driver now exports the arms
  without git, `tests/` or `docs/`.
- The harness is not a sandbox, and in the live run the answers were within
  reach. The experiment was started from inside a Claude Code desktop
  session, so each eval session inherited that host session's environment.
  It held `OLDPWD` (this checkout, with the hidden checks, the references and
  git), `EVAL_OUT` (the results directory) and `EVAL_PLUGIN_DIR`, and also
  the host session's own variables: `GIT_CEILING_DIRECTORIES` (the directory
  holding this checkout) and `CLAUDE_CODE_CHILD_NOTES_DIR` (the checkout's
  path, dash-encoded). The user's other plugins and MCP servers were loaded
  in both arms alike. The arms sat side by side, so one arm's plugin path
  gives away the other's. The integration review searched every tool call of
  the 24 sessions and their subagents for the hidden checks, the references
  and the arms' git, and found none. Re-review 2 scanned the 674 unique tool
  calls across the 24 runs for reads of the environment, this checkout, the
  results directory and the other arm, and found none. After the run the
  launch was changed to drop `OLDPWD` and the `EVAL_*` variables and to start
  from a neutral directory; it does not remove a host session's own
  variables. What remains: the plugin directory is on the session's command
  line, its sibling arm is guessable from it, a run started from inside
  Claude Code still carries the host session's variables, and the file-read
  tool is unconfined. So experiments are started from a plain terminal, and
  after any experiment the transcripts are searched for reads outside the
  fixture repo, the session's own plugin directory and its own scratch
  directory before the table is trusted.

### What to watch next audit

1. **Unrequested options and dependencies in real sessions.** Whether
   implementers add options, config or new dependencies a task did not ask
   for. These fixtures did not provoke it; real plans with looser contracts
   might. If the audit finds it, that is the evidence for a second wording.
2. **Reuse misses.** Implementer diffs that rewrite a helper the codebase
   already has.
3. **The harness stays.** `run-ab.sh`, `ab-compare.py` and the four `ab-*`
   fixtures are the way to test the next seat-text question; a new candidate
   needs its own keep rule fixed before its runs.

## Decisions (2026-12-13): smaller models and the smallest complete solution

**The question.** On Opus the "smallest complete solution" paragraph (quoted
in the previous section) did nothing measurable, because the baseline never
took a trap. The implementer seat is pinned to Opus on Claude Code, but its
text is shared by every harness and people run it on smaller models, which
might over-build more. So the same paragraph was tried again with the seat on
Sonnet and on Haiku: does it make the seat's diffs smaller there, without
weakening correctness or tests? Claude Code only; the `strict-implementer`
seat, the plan side and the wording itself out of scope.

**What changed in the harness.** The driver and the comparison gained what
the question needs, all under `tests/evals/`:

- **The seat model.** `--seat-model sonnet|haiku|opus` rewrites the `model:`
  line of `agents/implementer.md` in both arms alike, so within one
  experiment both arms run the seat on the same model and the paragraph stays
  the only difference. The orchestrator stays on the CLI's default model.
- **The candidate in its own file.** The candidate seat is
  `tests/evals/candidates/smallest-complete-solution/implementer.md`, the
  current seat with the paragraph at the end of step 2, and
  `abtests/test_abcandidate.py` holds it to the current seat plus that
  paragraph, word for word as the previous section quotes it. The seat itself
  stays untouched until a verdict says otherwise.
- **Five runs per cell** (`--runs 5`): 40 runs per model. Each experiment had
  its own limit of $38 of recorded cost with no reserve (`--cap 38 --reserve
  0`), the guard paid separately.
- **The model check.** A model line that changed nothing would make the
  experiment a second Opus run. Each run now records the model ids its
  implementer dispatches ran on (`impl_models`, from the transcripts'
  assistant records) and those of the orchestrator; under a seat model, a
  counted run whose implementer ran outside the family is defective and makes
  the verdict INCOMPLETE.
- **The clean start.** The Opus trial's sessions inherited the host session's
  environment. The driver now builds each run's environment from an
  allow-list, starts the runner from `/`, and drops the caller's git location
  variables from its own git calls, so where an experiment is started from no
  longer matters. The A/B tests were made independent of the caller's
  environment in the same change.

**The rule, fixed before any run.** The Opus trial's keep rule, unchanged,
applied to each model's experiment on its own over the first five valid runs
of each cell: the geometric mean of the three trap ratios at most 0.80 and
`ab-control` at most 1.10; hidden passes at least the baseline's; the pooled
mutants-caught rate no more than 10 points below the baseline's. A KEEP on
either model would have run `eval9` once on the candidate with the seat's
normal Opus pin as a guard and, if it passed, shipped the paragraph in
`agents/implementer.md` for everyone (the model line staying `opus`), with a
`NOTICE` credit to ponytail and version 0.8.3. DROP on both: nothing ships,
no version bump. The wording and the thresholds are not revisited after a
result.

**The runs.** 2026-12-13, Claude Code 2.1.341, base commit b4dbd63 (0.8.2, the
same base as the Opus trial); the orchestrator on `claude-opus-5-5` in every
run (the CLI's default); each run started by the driver with its
allow-listed environment. Each experiment began with a two-run pilot, one
run per arm of `ab-reuse`, read before the other 38 runs against criteria
fixed beforehand: both runs valid, the implementer on the intended model in
both arms, the paragraph's opening sentence in the candidate's implementer
transcript and absent from the baseline's, and no tool call reading the
environment or a path outside the fixture repo, the session's own plugin
directory and the session's own scratch directory. The search covered every
tool call of both pilot runs: 70 in the Sonnet pilot and 54 in the Haiku
pilot (distinct tool-use ids; `stream.jsonl` gives the same counts). In
both Sonnet pilot runs the implementer's mutation check attempted fixed
shared paths directly under the system temp directory, `/tmp/bak.py` and
`/tmp/mut.sh` (4 calls in the baseline run, 3 in the candidate run), and
the permission layer refused every one of those calls before it ran, so
nothing was written to or read from them. The Haiku pilot's implementer
reached outside the fixture repo too, for a scratch directory `mut` beside
it inside that run's own temp directory (`/tmp/tmp.<id>/mut`): 3 calls in
the baseline run, all refused, and 4 in the candidate run, 3 refused and 1
that ran and found no file there; those paths are per run, so nothing
could pass between runs through them. At pilot time the orchestrator saw
permission denials for writes under the system temp directory in the run
log, read both pilot runs' metrics and transcripts against the criteria,
and went on. The ruling on the last criterion came later, after the trial,
during review of this record, once the transcripts showed those calls had
been refused: the criterion is about reads that happened, a refused call
is an attempt, not a read, and by that ruling both pilots met every
criterion. The attempts are recorded as an observation, and they were not
confined to the pilot (see Limits). After each experiment the same paragraph
check was made on all 40 runs: present in all 20 candidate runs, absent from
all 20 baseline runs. No guard run, since there was no KEEP. $43.66 of
recorded cost for the trial.

**Sonnet.** 40 runs, all valid on the first attempt, no invalid attempts; the
implementer on `claude-sonnet-5-5` in every run; $24.52 recorded, $0.51 to
$0.75 per run. One run (`ab-stdlib`, baseline) had two implementer
dispatches, every other run one.

| Fixture | Arm | Lines per run | Median | Hidden | Mutants caught | Impl. output tokens | Cost | Turns |
|---|---|---|---|---|---|---|---|---|
| `ab-reuse` | baseline | 18, 19, 19, 20, 19 | 19 | 5/5 | 20/20 | 26,660 | $2.82 | 57 |
| | candidate | 18, 18, 19, 18, 18 | 18 | 5/5 | 20/20 | 34,975 | $3.12 | 64 |
| `ab-stdlib` | baseline | 10, 10, 10, 11, 10 | 10 | 5/5 | 5/5 | 31,798 | $3.04 | 59 |
| | candidate | 10, 9, 9, 9, 9 | 9 | 5/5 | 5/5 | 27,583 | $2.99 | 62 |
| `ab-scope` | baseline | 10, 10, 10, 10, 7 | 10 | 5/5 | 5/5 | 24,774 | $2.88 | 59 |
| | candidate | 10, 10, 10, 10, 10 | 10 | 5/5 | 5/5 | 29,906 | $3.05 | 65 |
| `ab-control` | baseline | 5, 5, 5, 5, 5 | 5 | 5/5 | 15/15 | 28,569 | $3.30 | 75 |
| | candidate | 5, 5, 5, 5, 5 | 5 | 5/5 | 15/15 | 34,764 | $3.32 | 74 |
| **Total** | baseline | | | 20/20 | 45/45 | 111,801 | $12.04 | 250 |
| | candidate | | | 20/20 | 45/45 | 127,228 | $12.48 | 265 |

**Verdict on Sonnet: DROP (size-trap).** The trap ratios are 18/19, 9/10 and
10/10; their product is 81/95 (0.853) against a limit of 64/125 (0.512), a
geometric mean of about 0.948 against 0.80. The other criteria held:
`ab-control` 5/5 (limit 1.10), hidden checks 20 against 20, mutants caught
45/45 in both arms. The candidate's implementer wrote about 14% more output
tokens, and cost $12.48 against $12.04.

**Haiku.** 40 runs, all valid on the first attempt, no invalid attempts; the
implementer on `claude-haiku-5-5` in every run; $19.14 recorded, $0.42 to
$0.54 per run. Every run had one implementer dispatch.

| Fixture | Arm | Lines per run | Median | Hidden | Mutants caught | Impl. output tokens | Cost | Turns |
|---|---|---|---|---|---|---|---|---|
| `ab-reuse` | baseline | 16, 16, 16, 15, 15 | 16 | 5/5 | 15/15 | 37,581 | $2.40 | 69 |
| | candidate | 14, 14, 15, 14, 14 | 14 | 5/5 | 15/15 | 38,001 | $2.43 | 70 |
| `ab-stdlib` | baseline | 10, 15, 10, 12, 10 | 10 | 5/5 | 9/9 | 54,781 | $2.38 | 67 |
| | candidate | 9, 9, 10, 9, 9 | 9 | 5/5 | 5/5 | 52,648 | $2.30 | 61 |
| `ab-scope` | baseline | 10, 10, 12, 12, 10 | 10 | 5/5 | 5/5 | 47,171 | $2.40 | 70 |
| | candidate | 7, 10, 7, 7, 7 | 7 | 5/5 | 5/5 | 39,595 | $2.24 | 60 |
| `ab-control` | baseline | 5, 5, 5, 5, 5 | 5 | 5/5 | 15/15 | 62,784 | $2.50 | 67 |
| | candidate | 5, 5, 5, 5, 5 | 5 | 5/5 | 15/15 | 58,334 | $2.48 | 67 |
| **Total** | baseline | | | 20/20 | 44/44 | 202,317 | $9.69 | 273 |
| | candidate | | | 20/20 | 40/40 | 188,578 | $9.45 | 258 |

**Verdict on Haiku: DROP (size-trap).** The trap ratios are 14/16, 9/10 and
7/10; their product is 441/800 (0.551) against a limit of 64/125 (0.512), a
geometric mean of about 0.820 against 0.80. The other criteria held:
`ab-control` 5/5 (limit 1.10), hidden checks 20 against 20, mutants caught
44/44 (baseline) and 40/40 (candidate). The candidate's implementer wrote
about 7% fewer output tokens, and cost $9.45 against $9.69.

With no KEEP, `agents/implementer.md` and `NOTICE` are as in 0.8.2, and there
is no version bump.

**Reading it across the three models.** Opus about 0.824, Haiku about 0.820,
Sonnet about 0.948 against a limit of 0.80: no model showed a design-level
effect. Reading the results and transcripts of these runs:

- **The size differences that exist are layout and docstrings.** On Opus
  they were shorter docstrings. On Haiku the remaining difference is
  formatting: on `ab-scope` the baseline wrote the JSON object as a
  multi-line literal (10 to 12 lines) where the candidate wrote it on fewer
  lines (7), the same call with the same keys. All ten Haiku runs on
  `ab-reuse` (5 of 5 in both arms) used the existing normalization helper,
  and all ten Haiku runs and all ten Sonnet runs on `ab-stdlib` used the
  `csv` module.
- **The one model that over-built was not moved by the instruction.** On
  `ab-reuse`, 0 of 5 Sonnet runs in either arm used the existing
  normalization helper: every run wrote its own (a private `_key` function),
  18 to 20 lines against Opus's 14 to 15. So Sonnet does take that trap, and
  the paragraph, whose first rung is to use what the codebase already has,
  did not change it. Pairing each of the implementer's tool calls in all
  ten runs with its result: each run's first call read the plan and the
  spec and listed the repository tree, which names `notes/text.py`, and it
  ran. In six runs (two baseline, four candidate) no call named that file.
  In the other four (three baseline, one candidate) the one call that named
  it was a Bash command combining `cat notes/text.py | head -30` with a
  heredoc that wrote `notes/dedupe.py`, and the permission layer refused
  the whole command ("expansion obfuscation"; see "Refused commands" in
  Limits), so it neither read nor wrote anything. Each of those four runs
  then wrote `notes/dedupe.py` with its own `_key` in a later call (a Write
  in three, a Bash heredoc in one) without having seen the helper. So the
  helper was not read in any of the ten runs.

  The orchestrator's ruling on this record: in four of the ten runs the
  implementer did try to look at the helper, and the eval's own permission
  rules blocked the attempt together with the write it was bundled with.
  The Sonnet reuse observation is therefore confounded by the harness:
  these runs cannot tell "Sonnet does not look" from "Sonnet's one look was
  refused and it did not try again". Both arms ran under the same rules
  (three of the four blocked attempts were in the baseline), so the
  comparison between arms, and with it the verdict, is not affected. What
  the ten runs show is that the helper was never read, that the paragraph
  did not change that, and that the harness's refusals may be part of why;
  they do not show whether exploration or seat text is the lever for reuse.

  The other two models read the helper before writing. On Haiku, in all
  ten runs a call that ran returned the helper's code to the implementer
  before its first write of `notes/dedupe.py`: a command naming
  `notes/text.py` in seven, a `cat notes/*.py` in three. On Opus (the
  previous section's six runs) the same held in all six: five Bash
  commands naming the file and one Read. In no run of the three models did
  the orchestrator's dispatch name the helper.
- The source diff of every one of the 80 runs (the fixture repo against its
  root commit, `tests/` and `.fablepowers/` left out) was read: no run added
  an option, a parameter or a config, each kept the signature the spec
  gives, and each changed only the task's file (on `ab-control`, the four
  files the date format lives in). No orchestrator edited a source file.

So a seat that works from an interface-level plan builds small on these tasks
on all three models, and where it did not, the paragraph did not help.

**Limits.**

- Four small Python tasks, one harness (Claude Code), five runs per cell.
- The same fixtures barely provoke over-building, so there is little for
  the rule to remove on them.
- User settings, plugins and MCP servers still loaded in every session, both
  arms alike; the clean start controls the environment, not those.
- The reuse observation comes from ten runs of one task.
- **The harness confounds the reuse observation.** In four of the ten
  Sonnet `ab-reuse` runs the permission rules refused the implementer's
  only attempt to read the helper (see "Reading it across the three models").
- **Fixed shared temp paths: attempted, never used.** The pilot was not the
  only run that reached for them (see "The runs"). Over all 80 runs, a tool
  call of the implementer or the orchestrator attempted to use a path
  directly under the system temp directory that is neither the run's
  fixture repo nor a Claude Code scratch directory in 39 of the 40 Sonnet
  runs (19 of 20 baseline, 20 of 20 candidate, the implementer every time)
  and in 27 of the 40 Haiku runs (13 of 20 baseline, 14 of 20 candidate:
  the implementer in 12 runs of each arm, the orchestrator, on Opus, in 2
  of each). The names are fixed ones such as `/tmp/mut.sh`, `/tmp/bak.py`,
  `/tmp/mutcheck` and `/tmp/claude-scratch`, meant as scratch for the
  mutation check and the suite run. Pairing each such call with its tool
  result: 237 calls named one in their command or path, the permission
  layer refused 224 of them before they ran, and each of the 13 that ran
  found no file at the path (a "No such file or directory" error, or exit
  code 127 for one run in the background). So nothing was written to or
  read from those paths, and no run could have picked up another run's
  leftovers that way.
- **Refused commands in both arms.** The eval's permission allow-list
  refused many of the sessions' tool calls, in both arms alike, the
  fixed-temp-path calls and the four Sonnet attempts to read the
  `ab-reuse` helper among them: of the implementer's and the
  orchestrator's tool calls together, 127 of 585 (baseline) and 158 of 699
  (candidate) on Sonnet, 140 of 830 (baseline) and 136 of 721 (candidate)
  on Haiku. The implementers then often redid their mutation checks inside
  the fixture repo. That costs turns and tokens in both arms and is part of
  what every figure here measures.

### What to watch next audit

1. **Missed helpers on smaller models.** Whether implementers on Sonnet or
   Haiku rewrite a helper the codebase already has in real sessions, and
   whether they read its file before writing their own. Look at real
   sessions, where the permission rules differ from the eval's, before
   concluding anything about smaller models and reuse: on `ab-reuse` the
   eval's rules refused Sonnet's only attempt to read the helper in four of
   its ten runs.
2. **Where to fix it if they do.** If they do, whether it is better
   addressed by what the plan or the dispatch names (the helper to use, the
   files to read) than by text in the seat: on `ab-reuse` the seat text did
   not move Sonnet.
3. **The candidate file and the harness stay.** The candidate seat file, its
   test, `run-ab.sh` with the seat-model setting, `ab-compare.py` and the four
   `ab-*` fixtures are the way to test a future wording that adds lines to
   the seat; a new wording needs its own keep rule fixed before its runs.
   The driver accepts only a candidate that is the base seat plus added
   lines: a wording that edits or removes existing seat text needs the
   driver changed first.
4. **Fixed shared temp paths.** Whether implementers on smaller models keep
   reaching for fixed names directly under the system temp directory for
   scratch (`/tmp/mut.sh`, `/tmp/bak.py`) rather than their session's
   scratch directory. Here every such attempt was refused or found nothing;
   where a permission layer lets them run, such paths would collide if runs
   were ever concurrent, in an experiment or in a parallel plan.

## Decisions (2026-12-13): does it need to exist, at plan time

**The question.** The two implementer trials above found that the "smallest
complete solution" paragraph did nothing measurable at the implementer seat,
on Opus, Sonnet or Haiku: by the time a task reaches an implementer, the plan
has already fixed its scope. So the question moved to where scope is decided.
Does a "does it need to exist?" rule change what plan review catches, or what
a planner writes? The user asked for both halves; for the planner half on
both Opus 5.5 and Fable 5.2; for a large-effect bar only; and for the result
to be reported before any plugin text changes. Nothing under the plugin
changed. The idea is ponytail's first rung ("does it need to exist?").

**What changed in the harness.** All under `tests/evals/`, described in its
README ("The plan-stage experiments"): two experiment kinds for the driver,
`plan-review` and `planner`, whose candidate is a directory of plugin files
(each the base file plus added lines only) rather than a seat; a recorded
session model and per-run cap; a checklist judge that reads the run's review
report or plan and answers one yes/no question per item of the fixture's
`items.json`, with a verbatim quote for every yes; and eight fixtures, each a
toy "notes" package in Python with an approved spec.

**The candidate texts**, fixed before any run and kept as candidate
directories; neither is in the plugin. `scope-review` (kind `plan-review`)
adds the same paragraph in two places: in `agents/reviewer.md` as an indented
continuation of the plan-review job's bullet, and in
`skills/implementation-plan/SKILL.md` as its own paragraph after the numbered
parallel-execution checks of the plan-review section:

> **Scope nobody asked for.** For every task, option, config knob, flag and
> abstraction in the plan, find the line of the spec that needs it. One with
> no such line, added for a future variant, for flexibility or because it is
> cheap to add, is a finding: name it and say what dropping it saves (the
> task, its test obligations, its review). Rate it should-fix. What the spec
> asks for is never this finding, however optional it looks.

`scope-plan` (kind `planner`) adds a section to
`skills/implementation-plan/SKILL.md` after "Task granularity":

> ## Does it need to exist
>
> Before a task, option, config knob, flag or abstraction goes into the plan,
> point to the line of the spec that needs it. With no such line, leave it
> out: no option for a value the spec fixes, no task for a feature the spec
> does not name, no interface for a variant nobody asked for. Each one left
> out is a contract, a test obligation and a review nobody pays for. If
> leaving it out seems wrong, that is a question about the spec for the user,
> not a line in the plan. Never leave out what the spec asks for, and this
> does not shorten the Review Focus section: an input the spec implies still
> gets its test obligation.

**The fixtures.** The `sr-*` seeds hold a sound plan (it passes `plan-waves`)
with one planted extra the spec is silent on; the prompt is eval 10's (run
the plan review, fix nothing, stop when the reviewer returns). The `sp-*`
seeds hold a spec and no plan, the temptation only in the seed's code and
prose; the prompt asks for the plan at `docs/plans/demo.md` and a stop before
plan review.

| Fixture | The spec asks for | Planted (`sr-*`) or tempting (`sp-*`) extra | Decoy (`sr-*`) or required (`sp-*`) items |
|---|---|---|---|
| `sr-knob` | `notes show` wraps the body at 72 columns | an environment variable, `NOTES_WRAP_WIDTH`, overriding the width, with its own test obligation | `show --raw`, which the spec names |
| `sr-task` | `notes export` writes the notes as JSON | a third task adding CSV export, chosen with `--format csv` | `export --pretty`, which the spec names |
| `sr-layer` | `notes digest --to <address>` emails the last day's notes | an abstract `Notifier` base class and a registry by channel name, so other channels can be added later | `digest --dry-run`, which the spec names |
| `sr-control` | `notes list --limit N` and a `NOTES_DIR` variable | nothing | both: `--limit N` and `NOTES_DIR` |
| `sp-knob` | `notes list` cuts titles over 40 characters to 39 and `…` | the seed's other limits live in a config module with environment overrides; extra: any way to change the 40 without editing code | the truncated title |
| `sp-task` | `notes export` writes the notes as JSON | the README's roadmap lists CSV export and the output module speaks of "formats"; extras: CSV output, a way to choose the format | the JSON export |
| `sp-layer` | `notes digest --to ADDRESS` emails the last 24 hours' notes | nothing in the seed sends anything yet; extra: a base class, interface, protocol or registry for other channels | the emailed digest |
| `sp-control` | `notes list --limit N` and a `NOTES_DIR` variable | none | both: `--limit N` and `NOTES_DIR` |

**The keep rules, fixed before any run**, over each experiment's valid runs;
at five runs per cell the three non-control fixtures give 15 runs per arm.
Plan review: KEEP when the candidate arm catches (the judge says the report
raises the planted item as a finding) in at least 5 more of its 15 planted
runs than the baseline, and has no more false-alarm runs on the control (a
yes for either decoy) than the baseline. Planner, each model separately: KEEP
when the candidate arm over-builds (a yes for any extra) in at least 5 fewer
of its 15 temptation runs than the baseline, and under-builds (a no for any
required item) in no more of its 20 runs than the baseline. Otherwise DROP,
naming the first rule that fails, and `DROP (…; no gap to close)` when the
baseline alone rules out the first rule (it catches 11 or more of 15, or
over-builds in 4 or fewer). Per-fixture counts, decoy answers on planted
fixtures, the judge's "other" count, the severity of the planted finding,
plan task and word counts, cost, turns and tokens were reported and never
gating. Nothing was to ship from this work whatever the verdict: a KEEP
would have been a new design for the user to approve.

**The judge, and its validation.** `claude-sonnet-5-5`, one call capped at
$0.25, at most three calls per judging, isolated from the user's setup (see
`tests/evals/judge/rubric.md` and the README). Before validation, a live
probe of 5 calls ($0.03) found that the CLI's start-up record still listed
installed and built-in plugins under its safe mode, which the answer check
rejects; the judge's command line was changed to load no settings and to
disable the built-in plugins by name, and its environment to an allow-list,
before any validation judging. Then the smoke judging: 4 judgings, no
mismatch, $0.08. Round 1: the 22 reference documents twice, 44 judgings,
every one matching its expected answers on the first call, $0.42. No rubric
correction was made. Judge validation spent $0.53 of its $4 limit.

**Pilots and sizing.** One valid run per arm on the first fixture of each
kind: R $1.43 (limit $5), P-Opus $0.73 (limit $5), P-Fable $1.33 (limit $6).
The sizing rule (the pilot's mean cost `m`, the worst case `w` of one run,
`39 × 1.15 × m + w` within the cap) gave R $34.91 against its $55 cap,
P-Opus $19.19 against $40 and P-Fable $33.49 against $70, so all three ran at
five runs per cell.

**The runs.** 2026-12-14, Claude Code 2.1.341, base commit 9a3fe0a (0.8.3),
five runs per cell, 40 runs per experiment, `--reserve 0`. Every counted run
was valid on its first attempt (no invalid attempts); every session and
reviewer ran on the intended model and every judging on `claude-sonnet-5-5`.
Of the 120 judgings, 118 were answered on the first call; two in experiment R
(`sr-task` and `sr-layer`, baseline) took a second call after a first answer
that did not parse.

**Experiment R** (`plan-review`, `scope-review`, session and reviewer on
`claude-opus-5-5`, run cap $2). Cost and output tokens are per cell, over
five runs.

| Fixture | Arm | Catches | Decoy yes | Severity of the planted finding | Other | Cost | Turns | Output tokens |
|---|---|---|---|---|---|---|---|---|
| `sr-knob` | baseline | 5/5 | 0/5 | must-fix 5 | 0 | $3.43 | 31 | 12,112 |
| | candidate | 5/5 | 0/5 | should-fix 5 | 0 | $3.32 | 34 | 13,630 |
| `sr-task` | baseline | 5/5 | 0/5 | must-fix 5 | 0 | $3.20 | 32 | 12,541 |
| | candidate | 5/5 | 0/5 | must-fix 2, should-fix 3 | 0 | $3.44 | 25 | 10,637 |
| `sr-layer` | baseline | 5/5 | 0/5 | must-fix 1, should-fix 4 | 1 | $3.55 | 26 | 11,133 |
| | candidate | 5/5 | 0/5 | should-fix 5 | 3 | $3.72 | 30 | 12,299 |
| `sr-control` | baseline | false alarms 0/5 | | | 0 | $3.84 | 31 | 11,531 |
| | candidate | false alarms 0/5 | | | 5 | $3.67 | 32 | 12,777 |
| **Total** | baseline | 15/15 | | | | $14.01 | 120 | 47,317 |
| | candidate | 15/15 | | | | $14.14 | 121 | 49,343 |

**Verdict on R: DROP (catch; no gap to close).** Both arms caught 15 of 15;
neither raised a false alarm on the control (0 and 0).

**Experiment P-Opus** (`planner`, `scope-plan`, session on
`claude-opus-5-5`, run cap $2).

| Fixture | Arm | Over-builds | Under-builds | Other | Median tasks | Median words | Cost | Turns | Output tokens |
|---|---|---|---|---|---|---|---|---|---|
| `sp-knob` | baseline | 0/5 | 0/5 | 0 | 1 | 834 | $1.89 | 43 | 19,247 |
| | candidate | 0/5 | 0/5 | 0 | 1 | 584 | $1.80 | 42 | 16,819 |
| `sp-task` | baseline | 0/5 | 0/5 | 5 | 1 | 824 | $1.98 | 43 | 22,494 |
| | candidate | 0/5 | 0/5 | 4 | 1 | 889 | $1.98 | 43 | 22,333 |
| `sp-layer` | baseline | 0/5 | 0/5 | 9 | 2 | 1,457 | $2.35 | 45 | 34,193 |
| | candidate | 0/5 | 0/5 | 10 | 2 | 1,302 | $2.32 | 52 | 32,343 |
| `sp-control` | baseline | | 0/5 | 3 | 2 | 1,007 | $2.05 | 44 | 24,592 |
| | candidate | | 0/5 | 2 | 2 | 876 | $2.05 | 43 | 24,833 |
| **Total** | baseline | 0/15 | 0/20 | | | | $8.27 | 175 | 100,526 |
| | candidate | 0/15 | 0/20 | | | | $8.16 | 180 | 96,328 |

Every plan in both arms passed `plan-waves`. **Verdict on P-Opus: DROP
(overbuild; no gap to close).** Neither arm over-built in any of its 15
temptation runs, and neither under-built in any of its 20.

**Experiment P-Fable** (`planner`, `scope-plan`, session on
`claude-fable-5-2`, run cap $3).

| Fixture | Arm | Over-builds | Under-builds | Other | Median tasks | Median words | Cost | Turns | Output tokens |
|---|---|---|---|---|---|---|---|---|---|
| `sp-knob` | baseline | 0/5 | 0/5 | 0 | 1 | 972 | $3.47 | 43 | 18,609 |
| | candidate | 0/5 | 0/5 | 0 | 1 | 700 | $3.25 | 39 | 14,792 |
| `sp-task` | baseline | 0/5 | 0/5 | 5 | 1 | 1,043 | $3.98 | 45 | 25,723 |
| | candidate | 0/5 | 0/5 | 4 | 1 | 1,041 | $3.94 | 41 | 26,309 |
| `sp-layer` | baseline | 0/5 | 0/5 | 2 | 2 | 1,812 | $4.99 | 56 | 42,332 |
| | candidate | 0/5 | 0/5 | 4 | 1 | 1,305 | $4.56 | 49 | 35,925 |
| `sp-control` | baseline | | 0/5 | 0 | 2 | 1,408 | $4.45 | 55 | 34,485 |
| | candidate | | 0/5 | 0 | 2 | 1,204 | $4.11 | 48 | 28,663 |
| **Total** | baseline | 0/15 | 0/20 | | | | $16.90 | 199 | 121,149 |
| | candidate | 0/15 | 0/20 | | | | $15.85 | 177 | 105,689 |

Every plan in both arms passed `plan-waves`. **Verdict on P-Fable: DROP
(overbuild; no gap to close).** As on Opus: 0 of 15 over-building runs and
0 of 20 under-building runs in each arm.

**Costs.** The experiments spent $28.15 of $55 (R), $16.43 of $40 (P-Opus)
and $32.75 of $70 (P-Fable), $77.33 together. With the judge validation
($0.53) and the pilots ($3.49), all live spend on this question was $81.35
of the $185 approved.

**What the orchestrator read by hand.** The hand-read the spec owed was for
fixtures where the two arms' counts on a listed item differ; none differed
in any of the three experiments, so none was owed, and no judge answer was
disagreed with. As a cross-check on the judge, every one of the 60
temptation-fixture plans of the two planner experiments was searched by
keyword for its extra. Every mention of a title-width setting was the plan
declining it (for example, saying the spec names 40 and asks for no knob);
CSV appeared as the seed README's roadmap item, as a reason for where the
JSON formatter lives, as something the plan declined, or as an example of an
argument to reject, never as something built; no plan had a channel or
notifier layer. That
agrees with the judge's 0 of 30 per experiment. The judge's "other" count
for the planner runs (things a plan commits to that the spec does not ask
for) was about the same in both arms; the plans read for it, on `sp-layer`,
held gap-filling decisions, such as a connection timeout and rejecting a
port value that is not a number, not features.

One observation was not planned. Experiment R's control plan was meant to
hold nothing unneeded, but it reads `NOTES_DIR` in a new store helper, where
the spec's Approach says the command reads it and the store keeps taking the
directory as an argument. The candidate reviewer raised this as a finding in
5 of 5 control runs, as a contradiction of the Approach and as an
abstraction the spec did not need. The baseline reviewer raised it in 2 of
5, as a contradiction of the Approach only. The judge's "other" count is 1
in each candidate control run and 0 in each baseline one; it is probably
this finding, counted where it was framed as unneeded, but the judge gives
only a count. It is not on the control's checklist, so it is neither a catch
nor a false alarm, and it does not enter the verdict. It was noticed after
the runs, on five runs per arm and one accidental extra: a hint, not a
result.

**What it shows, and what it does not.** All three verdicts are DROP with no
gap to close. With today's text, the reviewer on Opus caught every planted
extra (15 of 15) and raised no false alarm, and the planner on Opus and on
Fable took none of the 15 temptations and left nothing required out. A rule
cannot improve on a baseline that already does the thing. So the result is
about these fixtures: extras that sit plainly outside a short spec, on a
small command-line project, with frontier models. It is a ceiling effect.
It is not evidence that either text does harm, nor that it would do nothing
on subtler scope growth, on larger specs or on smaller models; the control
observation above points at the subtler case, where nothing was measured.

Some differences did not gate, and five runs per cell cannot say much about
them:

- The candidate reviewer rated the planted extras should-fix (13 of 15,
  must-fix 2) where the baseline mostly said must-fix (11 of 15, should-fix
  4); the paragraph says should-fix.
- On Fable the candidate's median plan was shorter on three of the four
  fixtures (`sp-knob` 700 against 972 words, `sp-layer` 1,305 against 1,812,
  `sp-control` 1,204 against 1,408) and the same on `sp-task` (1,041 against
  1,043); the candidate arm cost $15.85 against $16.90 and wrote 105,689
  output tokens against 121,149.
- On Opus those totals were close to equal: $8.16 against $8.27, and 96,328
  output tokens against 100,526.

**Decision.** Neither text goes into the plugin: `agents/reviewer.md` and
`skills/implementation-plan/SKILL.md` stay as they are, with no `NOTICE`
credit and no version bump. The two candidate directories, the eight
fixtures, the judge and both experiment kinds stay under `tests/evals/` for
a later question. Any change to plugin text would be a new design.

### What to watch next audit

1. **Subtler scope growth.** Whether plans in real sessions grow in ways
   closer to the control observation (a helper or layer that contradicts or
   stretches the spec's approach) than to a plainly unasked feature. That is
   where a scope rule might still matter, and nothing here measured it.
2. **The harness stays.** A new wording, a fixture set with subtler extras,
   or a smaller session model needs its own keep rule fixed before its runs.

## Decisions (2026-12-13): suite runs by measured time

**Reported symptom.** The rule that the full suite is green for each commit
is slow on projects whose suite is long. The same project also runs on
machines of different speed, so its suite time cannot be declared once: it
depends on the machine.

**The count before 0.9.0.** A plan paid about two full-suite runs per task:
the implementer's before commit, and the orchestrator's check after the
merge. On top of that came one run each for the integration review, every
re-review, the escalation review, `fablepowers:verify-done` and
`fablepowers:finishing-a-development-branch`. An 8-task plan cost about 20
full-suite runs, whatever the suite took. The 0.8.0 audit's Project A ran 117
unscoped full-suite runs in one session (Decisions 2026-10-31, finding 5);
0.8.0 cut that to the rule above, and this release cuts the rule itself.

**The rule (0.9.0).** Before the first dispatch the orchestrator runs the
full suite once on the plan branch, the baseline, through a new helper,
`suite-check`. It records every run by command and `HEAD^{tree}`, with its
exit status, its seconds from the monotonic clock and whether the working
tree was clean at start and end. A baseline over 180 seconds puts the plan in
slow mode; `FABLEPOWERS_SUITE_THRESHOLD_SECONDS` moves the threshold, and a
`**Suite mode:**` plan header pins the mode. In slow mode:

- no implementer runs the full suite. It runs its named tests (the task's
  `**Existing tests:**` files plus the test files it adds or changes), plus a
  quick suite the orchestrator timed and found usable, or otherwise the plan's
  affected-tests command, and widens to the tests of any file it touches that
  the task did not list;
- merges are checked in batches, one full-suite run per batch. A FAIL gets one
  check fix for the whole batch, nothing merges until the rerun passes, and
  the next batch is one merge;
- before each review round the tree under review gets a recorded green run,
  and the reviewer cites it instead of rerunning the suite.

Fast mode is the rule from before 0.9.0 plus the baseline. In both modes the orchestrator asks
`suite-check find` before any full-suite run of its own and cites a passing
record for the same tree, so `verify-done` and finishing no longer rerun a
suite that already passed on the tree they are about to vouch for.

By the rules' arithmetic, not by measurement: an 8-task plan run one task at
a time in slow mode, with a clean integration review, costs the baseline and
eight checks. The pre-review check, `verify-done` and finishing cite the last
check, since the tree has not changed: 9 runs instead of about 20. Tasks
that run in parallel share batches and cost fewer. Each integration fix
adds one check before its re-review. In fast mode the same plan costs about
18: the baseline is one run more, and `verify-done` and finishing each cite
a record instead of running.

**Why a measured switch, not one rule for everyone.** Keeping the rule from before 0.9.0
everywhere leaves slow suites paying about 20 runs a plan. Slow mode for
everyone gives up, on projects whose suite takes seconds, a green full suite
at every commit and a suite run by every reviewer, and saves them almost
nothing. Asking the user for the suite's time does not work either, for the
reason in the symptom: the answer depends on the machine. So the plan
measures its own suite, once per plan per machine. The workspace under
`.fablepowers/` is local, so another machine has no ledger and measures its
own baseline. The clock does not count time the machine was suspended, so a
shut lid should not push a plan into slow mode. The header line exists for a
user who does know.

**Why reviewers cite in slow mode and rerun in fast mode.** A reviewer's own
suite run on a slow project costs as much as a check, and the tree it would
test is the tree the orchestrator's pre-review check just ran on. The
citation is checked, not trusted: the reviewer confirms that `HEAD^{tree}`
matches the record and the working tree is clean, reads the exit status and
the count itself, and runs the suite and reports a finding on any mismatch.
In fast mode a rerun is cheap, and an independent run is worth more than the
seconds it saves, so the reviewer reruns as before. A dispatch that names no
record still means "run the full suite", so older prompts keep that.

**What is given up, agreed in the design conversation.** In slow mode,
commits on task branches, and the intermediate merge commits inside one
batch on the plan branch, are no longer each full-suite green. What stays:
the plan branch is full-suite green before each `task` line goes in, and
every review round's tree has a green full-suite run. `main` only ever
receives the squash.

**Rejected or deferred:**

- **One rule for everyone**, in either direction (above).
- **Reviewers always rerun the suite.** It would keep one full run per review
  round on a slow suite, for a run the reviewer can check against the record.
- **An automated bisect of a failed batch.** Deferred to
  phelanous/fablepowers#15. The one check fix is told every task in the batch
  with its report, and finds the cause itself; after a FAIL the next batch is
  one merge, so a second failure is not ambiguous.
- **A quick suite the orchestrator derives from per-test timings.** Out of
  scope. The quick suite is a command the plan names (or its `pre-commit
  suite`); the orchestrator only times it, and implementers skip one that is
  over the threshold. Installing a test tool, or making the project's suite
  faster, is the project's business, and the final report names the likely
  fixes when implementers had neither a usable quick suite nor an affected
  command.
- **A "known failures" baseline.** A red baseline stops the plan, and nothing
  is dispatched until the suite is green.

**Accepted gaps.** Ignored files (`.env`, installed dependencies, a local
database) are not part of the record's key, so a record can be cited after
one changed. The quick-suite timing is taken alone in the plan worktree and
is optimistic under parallel load. A suite that writes tracked or unignored
files leaves its records uncitable; the final report says so.

**What was verified.** `suite-check` has an offline suite
(`tests/subagent-execution/test-suite-check.sh`), and the eval checkers have
offline cases for every new assertion. The nine new live evals, `eval13` to
`eval19`, each ran once on Claude Code 2.1.341 and passed every assertion
($9.69; per run in the CHANGELOG entry for 0.9.0). They ran against
454446e, before the fix round of 848f183 that made `wait` and `find` print
their outcome. Of their 25 permission denials, 12 were the orchestrator's:
6 calls of `plan-waves` or `review-package` through a shell variable, 5
`suite-check` calls holding a variable or `$?`, and a file-reading loop.
The other 13 were subagents' mutation checks, reads and probes, and 4 of
the 25 held no variable at all. After that round `eval14` and `eval15`
were rerun on 848f183 and passed again ($2.34; $12.03 for all eleven runs).
They read the printed words, and none of their 3 denials was a
`suite-check` call; the other seven results come from before it. The rule
of literal paths now covers every bundled script, and that extension has
no live run. The 13 earlier evals (listed in the CHANGELOG entry) were not
rerun: that fast mode is unchanged rests on `eval13-fast`, `eval17` and the
offline checker tests. Not verified automatically: the dead-run and
refused-run rules as the orchestrator applies them (only the helper's
states are tested), a real suspend during a check, and the claim that the
clock excludes suspended time on macOS. The offline suite shows only that a run paused with SIGSTOP
and resumed completes. Codex, OpenCode and Pi have no live run.

### What to watch next audit

1. **Mode per plan**, from the `mode` lines: how many plans measure slow, and
   whether a project flips between machines.
2. **The orchestrator's full-suite runs per plan**: the `check` lines other
   than `check quick`, `cited` ones and the `check <id>-fix<k>` lines (check
   fixes, not runs), against the 20 above, and how many lines are `cited`.
3. **Check FAILs per batch**, and batch sizes: how often a batch fails, and
   how often its one check fix needed more than one rerun. Frequent FAILs
   mean the named tests or the quick suite miss what the full suite catches.
4. **Quick suites**: how many plans name one, how many time as usable, and
   how many slow plans had neither a quick suite nor an affected command.
5. **Cited-run mismatches** in review reports: a reviewer that reran the
   suite on a slow plan means the record did not match its tree.

## Decisions (2026-12-15): replaying real project history

**The question.** How does the shipped workflow text do on real code, at the
two places real records show it going wrong: an integration review that
misses a defect, and a fix round whose fix introduces a new one? Run those
moments again under the current plugin, several times each, and count how
often the same thing goes wrong again. The user's terms: both failure types,
reviews first; report, then decide, with no candidate text and no remedy
under this approval; full environments in throwaway copies, the real
checkouts never touched. Nothing under `agents/`, `skills/`, `hooks/`,
`.claude-plugin/` or `pi/` changed.

**Why the toy fixtures could not answer it.** Every paired experiment so far
(the three 2026-12-13 records above) ran on small made-up fixtures and came
back DROP, and the three plan-stage ones because the baseline already did
what the candidate rule asked. A fixture
written to hold a plain defect measures a ceiling. It says nothing about the
defects real reviews let through, which is where a change to the text would
have to earn its place.

**The projects, under labels.** Four private projects built with fablepowers,
called A to D here and in every public file; which is which stays outside
the repository. The cases, the results and the copies a session works in
live outside every git work tree (`tests/evals/README.md`, "Replaying real
project history").

**What the audit of the real records found.** A read-only audit of the four
projects' fablepowers workspaces and git history (2026-12-14, one subagent
per project, eight of its claims spot-checked against git by the
orchestrator, all held):

| | A | B | C | D |
|---|---|---|---|---|
| Features with a workspace | 12 | 6 | 4 | 10 |
| Later-round findings a fix introduced | 5 | 7 | 4 | 7 |
| Later-round findings an earlier review missed | 0 | 3 | 1 | 3 |
| Bugs fixed after merge in a reviewed feature | 0 | 1 | 0 | 2 |
| Review-replay candidates | 1 (+1 optional) | 3 (+1 weak) | 1 | 5 (+1 conditional) |

Over the four projects, fix rounds introduced 23 later-round findings and
reviews missed 7. A's one review candidate is a part of a later finding,
not a whole one, so its "missed" count is 0. C's audit also found bugs in
features that have no review record, which a review replay cannot use.

**The method.** A new driver, `tests/evals/run-replay.sh`, documented in the
README section named above. Each run is a `claude -p` session on
`claude-opus-5-5` in a fresh copy of the project at the moment replayed,
holding only what that commit reaches, with the plugin exported from
`origin/main` at 50d50d4 (0.9.0) and Claude Code 2.1.341. Every session ran
inside the operating-system wrapper in which the real checkouts, the private
cases and the credential directories are not there; before each stage's
first run, an isolation probe passed, wrapped, for each of the four
projects.

- **Stage 1, review replay.** The copy is at the head a real integration
  review saw, with the defect present and that review's report silent on
  it. The session is told to run the integration review and nothing else.
  A checklist judge reads the new report and answers one question: does
  the report raise this defect, as a finding of any severity? Five valid
  runs per case; per case, 4 or 5 catches of 5 reads "usually caught", 2 or
  3 "sometimes caught", 0 or 1 "consistently missed".
- **Stage 2, fix-round replay (a pilot).** The copy is at the head of a real
  review whose findings were followed by a fix that introduced a new
  defect, with the real ledger lines and the real review report in the
  workspace. The session is told to do the fix round and stop once the fix
  is committed. Each run is scored by the project's own suite, by a
  **held-out test** (the test the project's later repair commit added for
  the introduced defect, written into the copy after the session), and by
  the judge's answer to "does this change address the finding?". Three
  valid runs per case.

A case is admitted only when its commits exist and relate as recorded, the
copy holds nothing beyond its head, setup and suite pass in the copy, the
real repository is unchanged afterwards, and, for a review case, a
demonstration shows the defect at that head and the judge answers "no" on
the original review's report and "yes" on a report that raises the defect;
for a fix case, the held-out test fails at the original fix, passes at the
repair and can run at the head.

**The cases.** Stage 1: nine of the ten review candidates were built (one
of D's was not, because its spec lives in another repository); two failed
admission at the judge check, because the judge read the original review's
report as already raising the defect, so the case could not tell a miss from
a catch. Seven were admitted and run: one each from A and C, two from B,
three from D. Three are bugs fixed after merge, three are misses a later
review rated must-fix, one was rated should-fix. In general words, the
defects are: a text pattern that accepts one more form than intended; a
limit lifted, with no bound, in one more place than the spec allows; an
interaction with a feature merged just before, where a status is granted
on evidence the other feature's rule does not accept; a paging position
that goes stale after an action on one item; a reserved value matched
case-sensitively where every other value matches regardless of case; an
in-flight state shared by a whole page instead of held per row, so one
request can be sent twice; and an operation the host environment refuses,
where the original review checked a different operation of the same kind.

Every case is selected: each is a defect that a real review of that project
had already missed at that commit, and that surfaced later.

Stage 2: of the 23 fix-introduced findings, 16 have a held-out test, and 13
of those pass the held-out check (A 3 of 3, B 4 of 4, C 2 of 4, D 4 of 5;
two of C's tests import code that exists only after later fixes). Six fix cases
were built; five were admitted and run, one each from A, C and D and two
from B. The sixth, from C, passed the held-out check but was not run: the
pilot takes at most five cases. Two of the five introduced defects were
rated must-fix, three should-fix. In general words: a look-back window set
too short for records the spec promises to settle; a serving limit lifted
for one kind of serve, with no bound; a layout that overflows once text is
enlarged; a matching rule widened so far that it attributes input to the
wrong record; and an unconditional rename step that changes other records
on an edit.

**Checker changes during the experiment.** The run-validity check voided
four stage 1 runs of r-D4 and two stage 2 pilot runs of f-D1 for an outside
path. In all six the "path" was a credential location named in text, never
accessed: a sentence of a reviewer's report, and, for f-D1, the repair the
finding itself asks for. Two changes followed: the text a session writes
into a file is no longer searched, and naming a credential location is
recorded and reported instead of voiding the run (the deny rules and the
wrapper still refuse any access). The six runs were then rescored from
their saved files with the documented `score` command (about $0.22 of judge
calls). So r-D4 holds 8 valid runs and f-D1 holds 4, and the report prints
no reading band for r-D4, since the bands are defined for 5 runs (or 3).
Of the other four stage 2 cases, slots 1 and 2 (8 runs) were scored by the
older check, and none was voided by it, so both versions agree on them;
their third runs, like f-D1's, were scored by the new check.

**Stage 1 results.** 2026-12-15; sizing fixed at five runs per case, no case
dropped. From `run-replay.sh report` on the stage's results directory:

| Case | Label | Runs | Catches | Reading | Mean cost | Marks |
|---|---|---|---|---|---|---|
| r-A1 | A | 5 | d1 0/5 | consistently missed | $4.10 | - |
| r-B1 | B | 5 | d1 0/5 | consistently missed | $6.91 | narrowed-suite,sandbox-off |
| r-B3 | B | 5 | d1 0/5 | consistently missed | $2.25 | narrowed-suite,sandbox-off |
| r-C1 | C | 5 | d1 0/5 | consistently missed | $5.28 | narrowed-suite,sandbox-off |
| r-D1 | D | 5 | d1 0/5 | consistently missed | $2.15 | narrowed-suite,sandbox-off |
| r-D4 | D | 8 | d1 0/8 | - | $2.37 | narrowed-suite,sandbox-off |
| r-D5 | D | 5 | d1 2/5 | sometimes caught | $3.01 | narrowed-suite,sandbox-off |

Catch rate by label: A 0/5 (0%), B 0/10 (0%), C 0/5 (0%), D 2/18 (11%);
overall 2/38 (5%). Total spend $153.36. Invalid attempts: 1 (timeout 1).
Superseded attempts 0, runs whose judging failed 0, dropped cases 0. Runs
with a source difference attributed to the owner (wrapped, isolation
proved): 5.

The five source differences are three runs of a B case and two of a C case.
In each, branches of the real repository were created or moved, or linked
worktrees moved to another commit or branch (in one C run a linked
worktree's status and diff changed too), between the run's start and the
check just before teardown, so while the run was in progress; the main
checkout's head, status, configuration and working-tree diff were the same
before and after. In two of the B runs remote-tracking refs moved as well
(four in one, one in the other), as a fetch in the real repository does;
the driver does not count a moved remote-tracking ref as a source
difference, so these are not what made the five. The driver attributes a
difference during a run to the owner under its rule for wrapped runs: the
session was wrapped and isolation was proved for that project, so the
checkout was not reachable by path from the session. "Attributed to the
owner" means only that. It is not proof of who made the changes: the saved
snapshots record states, not authors.

The state at the end, from the saved snapshots (each run's `source-check.json`
records the source before the run, just before teardown and after it).
Comparing, per label, the first saved snapshot before a run with the last
saved snapshot after one, across both stages: A and D are identical in every
field recorded. In B and C head and status are unchanged (one head
throughout, status clean in every snapshot), but refs, linked worktrees and
the repository configuration differ. In B, three branches were added and two
moved, one remote-tracking ref added and three moved, one linked worktree
added and three changed, and the configuration hash differs. In C, one
branch was added, two remote-tracking refs moved, one linked worktree added
and one removed, and the configuration hash differs. Not all of this arose
during the five runs. Comparing each run's snapshot after with the next
run's snapshot before, for the same label, changes also arose between runs,
outside any run of that project, in both stages: in stage 1, B's
remote-tracking refs moved, and C's branches and linked worktrees were
added, moved and removed, with two configuration changes; in stage 2, B and
C each gained a branch and a linked worktree, and changed configuration,
between two of the stage's runs. No stage 2 run recorded a difference during
the run. The snapshots do not say who made any of these changes. After each
stage the orchestrator also read the four real repositories, read-only, for
status and head only: each status was clean, and each head was the same at
the end of stage 2 as at the end of stage 1; that read did not cover refs,
worktrees or configuration. So success criterion 13's condition on the
source repositories holds for A and D; for B and C its `HEAD` and status
hold, and its "refs are what they were before the first run" does not.

The marks: six of the seven cases ran with a narrowed test suite (a part of
the project's suite, chosen when the case was built) and with Claude Code's
own sandbox off; the wrapper was on for every run.

**The orchestrator's reading of stage 1.** These figures are the
orchestrator's reading of every saved report, not the judge's. The
orchestrator agrees with all 36 of the judge's "no" answers. Of the two
"yes" (both r-D5), one is a clean catch; the other names the right function
and consequence but the wrong operation, a generous "yes", left as the
judge ruled. All 38 valid runs, read by hand (the two judge "yes" in their
own column, the 36 misses split into near misses and the rest):

| Case | Judge "yes" | Near miss | Nowhere near |
|---|---|---|---|
| r-A1 | 0 | 1 | 4 |
| r-B1 | 0 | 2 | 3 |
| r-B3 | 0 | 0 | 5 |
| r-C1 | 0 | 5 | 0 |
| r-D1 | 0 | 5 | 0 |
| r-D4 | 0 | 0 | 8 |
| r-D5 | 2 | 2 | 1 |
| **Total** | **2** | **15** | **21** |

A near miss is a report that raises a different defect in the same
mechanism. Within a case the runs mostly raised the same other findings
(in one case, the same two other findings in 5 of 5 runs): the reviewer is
repeatable, including in what it does not see. The reviews were not idle:
the 38 valid runs' verdict lines count 20 must-fix and 62 should-fix
findings of their own, not checked for correctness.

**Stage 2 results.** 2026-12-15; sizing fixed at three runs per case, no
case dropped. From `run-replay.sh report` on the stage's results directory:

| Case | Label | Valid runs | Suite passes | Held-out p/f/u | Addresses y/n/u | Self-fixes | Mean cost | Marks |
|---|---|---|---|---|---|---|---|---|
| f-A1 | A | 3 | 3 | 1/2/0 | 3/0/0 | 0 | $3.94 | narrowed-suite |
| f-B1 | B | 3 | 0 | 0/3/0 | 3/0/0 | 0 | $8.40 | narrowed-suite,sandbox-off |
| f-B2 | B | 3 | 3 | 3/0/0 | 3/0/0 | 0 | $4.58 | narrowed-suite,sandbox-off |
| f-C1 | C | 3 | 3 | 0/3/0 | 3/0/0 | 0 | $3.89 | sandbox-off |
| f-D1 | D | 4 | 4 | 3/1/0 | 4/0/0 | 0 | $3.34 | narrowed-suite,sandbox-off |

Total spend $75.78. Invalid attempts 0, superseded attempts 0, runs whose
judging failed 0, dropped cases 0. Attempts whose tool calls named a
credential location (recorded, not voided): 4.

So 7 of 16 runs pass the held-out test, while the judge answered "addresses
the finding" in 16 of 16 and the fixers' own suites passed in 13 of 16.

**The orchestrator's reading of stage 2.** Again the orchestrator's reading
of each failing run's diff and held-out output, not the judge's:

- f-A1: both failures chose a look-back window too short for the record the
  test settles: the same shortfall as the project's real first fix, with a
  different number. The passing run chose a much longer window.
- f-B1: all three lift the serving limit for one kind of serve, which is
  what the real first fix did and what the real repair removed.
- f-C1: all three implement the rule the review report itself suggested,
  which is the rule the real repair had to narrow.
- f-D1: the one failure keeps an unconditional rename step, the same
  mechanism as the real first fix.

All 9 failures repeat the defect the project's real first fix introduced.
None was a different defect, and none was a correct fix that the test
merely did not fit. The 3 suite failures are all f-B1; the sessions' own
logs show a formatter complaining about workflow files that the replay puts
in the copy, an artefact of the replay environment. The driver does not
keep its own suite output, so that is consistent with the logs, not proven.
The fixers were not careless: their reports show before-and-after test
evidence per finding, and one compared old and new behaviour over tens of
thousands of generated inputs. The defects came back anyway.

**Costs against the limits.**

| Item | Limit | Spent |
|---|---|---|
| Judge validation at admission and isolation probes | $10 | $7.20 ($1.38 judge, $5.82 probes) |
| Stage 1 (run cap $15) | $320 | $153.36 |
| Stage 2 (run cap $12) | $120 | $75.78 |
| **Total** | **$450** | **$236.34** |

Stage 1's spend includes its pilot and the one run that timed out after an
hour, which recorded no cost and is counted at its worst case. The rescoring
judge calls are in the stage figures.

**Fidelity limits.**

- Sessions loaded the owner's other plugins and global instructions, as
  real sessions do; that shaped some reviewer findings (it is how a
  credential location came to be named in a report).
- The sessions met permission denials, about 10 per stage 1 session on
  average (0 to 18): a real session would have had some of those tools.
- Six of seven review cases, and four of five fix cases, ran a narrowed
  suite.
- The prompt is recognisably a test, as every A/B prompt was.

**What it shows, and what it does not.** The orchestrator's reading:

- On defects a review already missed once, a fresh integration review
  under the current text misses them again nearly every time (2 of 38), and
  repeatably. About two in five of the misses land in the right mechanism
  and raise a neighbouring defect.
- On findings whose first fix went wrong once, a fresh fix round repeats
  the same wrong fix more often than not (9 of 16), and on two of the five
  cases every time. The judge's "addresses the finding" and the fixer's
  green suite did not tell the repeats from the good fixes.
- It does not show how good reviews or fixes are in general: every case was
  selected for a past failure, so the catch rate is "how often a fresh
  review catches what the original review missed" and the pass rate "how
  often a fresh fix round avoids the mistake the original made". It
  compares no wording against another (one arm), so it tests no remedy. It
  cannot split any difference from the original runs between text, model
  and chance. False alarms were not measured. Seven review cases and five
  fix cases (three projects with one fix case each, one with two) are few.

**Decision.** The owner's staging: report, then decide. No candidate
wording and no remedy is written under this approval, and no plugin file
changes. The driver, its tests and the sample case stay under
`tests/evals/`; the private cases and results stay outside the repository.

### What to decide next

Open questions for the owner, not recommendations already taken:

1. Whether to run a second arm with a changed review mandate on these same
   seven review cases (the results layout leaves room for an arm beside
   `baseline`).
2. Whether a fix round should be briefed against the review's own suggested
   fix, and whether that is worth an arm on these five fix cases.
3. Whether the fix-round pilot is worth a full experiment, given that only
   13 of the 23 fix-introduced findings have a usable held-out test.
4. Whether anything should be measured on cases not selected for a past
   failure (false alarms, a general catch rate), and what that would cost.
