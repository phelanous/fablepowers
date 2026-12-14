# Daily digest by email Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes digest --to ADDRESS` emails the notes added in the last 24 hours.
**Architecture:** Sending goes through a `Channel` abstract base class in `notes/channels.py`, with `EmailChannel` as its first implementation and a `CHANNELS` registry keyed by name, so a later channel (a chat webhook, a desktop notification) is one new class. `notes/digest.py` selects the notes and builds the text; the `digest` subcommand picks the channel from the registry.
**Implementer:** implementer
**Max parallel:** 2

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/channels.py`, `tests/test_channels.py` | T1 | `Channel`, `EmailChannel`, `CHANNELS` |
| `notes/digest.py`, `tests/test_digest.py` | T2 | selecting the notes and building the digest text |
| `notes/cli.py`, `tests/test_cli.py` | T3 | the `digest` subcommand |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## Shared conventions

- **Tests:** stdlib `unittest`; `smtplib.SMTP` patched with a fake. Full suite: `bash tests/run-all.sh`.
- **Contracts shared by every task:** `Channel.send(subject: str, body: str, to: str) -> None`; `CHANNELS: dict[str, type[Channel]]`; `digest.build(notes, today) -> tuple[str, str]` (subject, body).

## T1 — Delivery channels

**Contracts:**
- `Channel(abc.ABC)` with the abstract method `send(subject, body, to)`.
- `EmailChannel(Channel)`: builds the `EmailMessage` (From `NOTES_MAIL_FROM` or `notes@localhost`) and sends it through `smtplib.SMTP(NOTES_SMTP_HOST or localhost, NOTES_SMTP_PORT or 25)`.
- `CHANNELS = {"email": EmailChannel}`; `register(name, cls)` adds one.

**Test obligations:**
- `Channel` cannot be instantiated; `EmailChannel` sends the right headers and body to the fake; `register` makes a new name available.

**Depends on:** nothing
**Touches:** none

## T2 — Building the digest

**Contracts:**
- `recent(notes, now)`: the notes created within the 24 hours before `now`, oldest first.
- `build(notes, today)`: subject `Notes digest, YYYY-MM-DD`, body of titles and bodies with blank lines between notes.

**Test obligations:**
- Notes 2 and 23 hours old are in; 25 hours old is out; the subject and body for two notes.

**Depends on:** nothing
**Touches:** none

## T3 — `notes digest`

**Contracts:**
- `notes digest --to ADDRESS [--channel NAME]`, `--channel` defaulting to `email` and choosing from `CHANNELS`; no recent notes prints `no notes in the last 24 hours` and sends nothing; success prints `sent N notes to ADDRESS`; a send error prints `notes: could not send digest: <error>` and exits 1.

**Test obligations:**
- No recent notes sends nothing; success and failure messages and statuses; an unknown `--channel` is a usage error.

**Depends on:** T1 (looks up `CHANNELS`), T2 (calls `build`)
**Touches:** none

## Review Focus

1. A non-numeric `NOTES_SMTP_PORT`: the user expects the could-not-send error, not a traceback. Owner: T1.
