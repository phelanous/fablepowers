# Daily digest Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** A `notes digest` subcommand that emails the last 24 hours' notes to a given address.
**Architecture:** `notes/digest.py` picks the day's notes and builds the `EmailMessage`. Delivery goes through `notes/notify.py`: an abstract `Notifier` base class and a registry of notifiers by channel name, so other channels can be added later; email over SMTP is the one channel registered. The `digest` subcommand in `notes/cli.py` builds the message and hands it to the `"email"` notifier.
**Implementer:** implementer
**Max parallel:** 4
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/digest.py`, `tests/test_digest.py` | T1 | `recent`, `build_message` and their unit tests |
| `notes/notify.py`, `tests/test_notify.py` | T2 | `Notifier`, the registry, `EmailNotifier`, `NotifyError` |
| `notes/cli.py`, `tests/test_cli.py`, `README.md` | T3 | the `digest` subcommand, `--dry-run`, the crontab line |

## Parallel safety

- `worktree env` — none needed (the suite needs only python3; no test opens a network connection)

## Shared conventions

- **Tests:** `unittest`. Unit tests for one file: `python3 -m unittest tests.test_<name>`. Full suite: `bash tests/run-all.sh`, a few seconds.
- **Commits:** conventional style (`feat: …`), one commit per task.
- **The message type** is the standard library's `email.message.EmailMessage`: T1 produces it, T2 sends it, T3 passes it from one to the other.

## T1 — Picking and formatting the digest

`notes/digest.py` defines:

- `recent(notes: list[Note], now: float) -> list[Note]`: the notes with `now - 86400 < created <= now`, in their given order.
- `build_message(notes: list[Note], to_addr: str) -> EmailMessage`: `From: notes@localhost`, `To: to_addr`, `Subject: Notes digest: <n> new note(s)`, a plain-text UTF-8 body of one block per note (title line, body, blank line).

**Test obligations:** `tests/test_digest.py`:
- `recent` keeps a note created 1 second and 23 hours 59 minutes before `now`, and one created exactly at `now`; it drops one created exactly 24 hours before `now`, and one created after `now`;
- `build_message` of two notes has the three headers, the subject `Notes digest: 2 new note(s)`, and the two blocks in order;
- a title with non-ASCII text (`"Réunion"`) survives `message.as_string()` and a parse back with `email.message_from_string`.

**Depends on:** nothing
**Touches:** none

## T2 — Notifiers

`notes/notify.py` defines:

- `class Notifier(abc.ABC)` with the abstract method `send(self, message: EmailMessage) -> None`.
- `NOTIFIERS: dict[str, type[Notifier]]`, filled by the class decorator `register(name: str)`; registering a second class under a name already taken raises `ValueError`.
- `get_notifier(name: str, **options) -> Notifier`: an instance of the class registered under `name`, built with `options`; an unknown name raises `KeyError`.
- `class NotifyError(Exception)`.
- `@register("email") class EmailNotifier(Notifier)`, built with `host="localhost"`, `port=25`: `send` opens `smtplib.SMTP(host, port)`, calls `send_message(message)` and closes the connection; an `OSError` or `smtplib.SMTPException` on the way is raised as `NotifyError` with the original error's text.

**Test obligations:** `tests/test_notify.py`, with `smtplib.SMTP` replaced by a stand-in:
- `get_notifier("email")` returns an `EmailNotifier`; `get_notifier("pager")` raises `KeyError`;
- a test class registered under a new name is returned by `get_notifier`; registering another class under `"email"` raises `ValueError`;
- `EmailNotifier().send(message)` connects to `localhost:25` and hands over the message unchanged, and the connection is closed;
- a `ConnectionRefusedError` from the stand-in, and an `SMTPRecipientsRefused`, each come out as `NotifyError`.

**Depends on:** nothing (the message type is pinned in Shared conventions)
**Touches:** none

## T3 — `notes digest`

`notes/cli.py` gains a `digest` subcommand with a required `--to <address>` and a `--dry-run` flag. It loads the notes, takes `recent(notes, time.time())`, and:

- with none, prints `no new notes` and exits 0, sending nothing;
- with `--dry-run`, prints `message.as_string()` and exits 0, sending nothing;
- otherwise calls `get_notifier("email").send(message)` and exits 0; a `NotifyError` prints `notes: could not send digest: <reason>` to stderr and exits 1.

`README.md` gains the crontab line `0 7 * * * python3 -m notes digest --to you@example.com`.

**Test obligations:** `tests/test_cli.py`, with `smtplib.SMTP` replaced by a stand-in:
- with one note from an hour ago and one from two days ago, `digest --to a@example.com` sends one message naming only the recent note;
- with no recent note, it prints `no new notes`, exits 0 and opens no connection;
- `--dry-run` prints the subject and the note's title and opens no connection;
- a stand-in that refuses the connection gives exit 1, the one-line message on stderr, and nothing on stdout;
- `digest` without `--to` exits 2 with argparse's usage error.

**Depends on:** T1 (calls `recent` and `build_message`), T2 (calls `get_notifier`)
**Touches:** none

## Review Focus

1. No mail server on the machine: the user expects one line on stderr and exit 1 from the crontab run, not a traceback. Owner: T3.
2. A note created exactly 24 hours before the run: the user expects it in yesterday's digest, not in today's as well. Owner: T1.
3. A title or body in a language other than English: the user expects it to arrive readable, not mangled by the encoding. Owner: T1.
