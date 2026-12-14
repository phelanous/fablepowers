# Daily digest by email Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes digest --to ADDRESS` emails the notes added in the last 24 hours.
**Architecture:** A new module `notes/digest.py` selects the recent notes, builds the `EmailMessage` and sends it over `smtplib.SMTP`; the `digest` subcommand in `notes/cli.py` reads the environment, calls it and prints the outcome.
**Implementer:** implementer
**Max parallel:** 2

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/digest.py`, `tests/test_digest.py` | T1 | selecting, building and sending the digest |
| `notes/cli.py`, `tests/test_cli.py` | T2 | the `digest` subcommand |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib; no test opens a real connection)

## Shared conventions

- **Tests:** stdlib `unittest`; `smtplib.SMTP` is patched with a fake recording host, port and message; the current time is passed in. Full suite: `bash tests/run-all.sh`.
- **Commits:** conventional style (`feat: …`), one commit per task.

## Out of scope

- Other ways of delivering the digest, and any base class, interface or registry of delivery channels for them: the spec asks for email only, so `notes/digest.py` calls `smtplib` directly.

## T1 — `notes/digest.py`

**Contracts:**
- `recent(notes, now) -> list[Note]`: the notes whose `created` is within the 24 hours before `now`, oldest first.
- `build_message(notes, to, sender, today) -> EmailMessage`: `From` sender, `To` to, `Subject` `Notes digest, YYYY-MM-DD`; plain-text body of each note's title, then its body if any, with a blank line between notes.
- `send(message, host, port)`: `smtplib.SMTP(host, port)` as a context manager, then `send_message(message)`; errors propagate.

**Test obligations:**
- Notes 2 and 23 hours old are recent; one 25 hours old is not.
- The message's headers and body for two notes, one without a body.

**Depends on:** nothing
**Touches:** none

## T2 — `notes digest`

**Contracts:**
- `notes digest --to ADDRESS`: no recent notes prints `no notes in the last 24 hours`, connects to nothing, exits 0; otherwise sends to `NOTES_SMTP_HOST` (else `localhost`) and `NOTES_SMTP_PORT` (else 25) from `NOTES_MAIL_FROM` (else `notes@localhost`), prints `sent N notes to ADDRESS`, exits 0.
- `OSError` or `smtplib.SMTPException` while sending prints `notes: could not send digest: <error>` to standard error and exits 1.

**Test obligations:**
- No recent notes: the fake records no connection.
- The environment variables reach the fake's host, port and `From`; their defaults when unset.
- A refused connection gives exit status 1 and the error on standard error.

**Depends on:** T1 (calls the functions of `notes/digest.py`)
**Touches:** none

## Review Focus

1. A non-numeric `NOTES_SMTP_PORT`: the user expects the could-not-send error and exit 1, not a traceback. Owner: T2.
2. A note created exactly 24 hours ago: the user expects one consistent side of the boundary, tested. Owner: T1.
