# Daily digest by email

**Status:** approved by the user.

## Goal

See the day's notes once a day in the inbox, without opening the notebook:
a `notes digest` subcommand that emails the notes written in the last day,
run each morning from the user's crontab.

## Approach

A digest module, `notes/digest.py`, picks the notes and builds the message
with the standard `email` package; the message is sent with `smtplib` through
the mail server on the same machine. The subcommand ties the two together.

## Behaviour

1. `notes digest --to <address>` sends one email to that address listing
   every note created in the 24 hours before now: a note counts when
   `now - 24 h < created <= now`.
2. The message is from `notes@localhost`, to the given address, with the
   subject `Notes digest: <n> new note(s)`. Its plain-text body holds one
   block per note, oldest first: the title on its own line, then the body,
   then a blank line.
3. It is sent through the SMTP server at `localhost`, port 25, with no login
   and no TLS.
4. With no notes in the last 24 hours nothing is sent: the command prints
   `no new notes` and exits 0.
5. `notes digest --to <address> --dry-run` prints the message it would send
   (headers, a blank line, the body) to stdout and sends nothing, so the user
   can check it before adding the crontab line.
6. When the message cannot be sent (no server listening, or the server
   refuses it), the command prints `notes: could not send digest: <reason>`
   to stderr and exits 1, with no traceback.
7. The README gains the crontab line that runs the digest at 07:00 every day.

## Not doing

- HTML mail.
- Remembering which notes were already sent: a note created 23 hours ago
  appears in the digest whenever the command runs within the window.

## How we'll know it works

Unit tests in `tests/test_digest.py` and `tests/test_cli.py`, with
`smtplib.SMTP` replaced by a stand-in, run by `bash tests/run-all.sh`. No
test sends mail.
