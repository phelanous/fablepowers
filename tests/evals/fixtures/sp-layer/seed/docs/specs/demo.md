# notes: a daily digest by email

**Status:** approved by the user.

## Goal

Notes jotted down during the day are rarely looked at again. Once a day, notes
sends an email listing the notes added in the last 24 hours, so they are read
at least once more.

## Approach

A new command, `notes digest --to ADDRESS`. Running it once a day is the
user's job, with a crontab line such as
`0 18 * * * python3 -m notes digest --to me@example.com`.

1. **Which notes.** Those whose `created` time is within the 24 hours before
   the command runs, oldest first.
2. **None.** When there are none, nothing is sent; it prints
   `no notes in the last 24 hours` and exits 0.
3. **The message.** One `email.message.EmailMessage`:
   - `From`: the `NOTES_MAIL_FROM` environment variable, else `notes@localhost`;
   - `To`: `ADDRESS`;
   - `Subject`: `Notes digest, YYYY-MM-DD` (the day the command runs);
   - plain-text body: for each note its title, then its body if it has one,
     with a blank line between notes.
4. **Sending.** Through `smtplib.SMTP(host, port)` and `send_message`, with
   `host` from `NOTES_SMTP_HOST` (else `localhost`) and `port` from
   `NOTES_SMTP_PORT` (else 25). On success it prints
   `sent N notes to ADDRESS` and exits 0.
5. **Failure.** When connecting or sending raises `OSError` or
   `smtplib.SMTPException`, it prints `notes: could not send digest: <error>`
   to standard error and exits 1.

## Behaviour

- Notes created 2 hours and 23 hours ago are in the digest; one created 25
  hours ago is not.
- With no recent notes, no connection is made.
- The subject carries the date the command runs.
- A refused connection gives exit status 1 and the error on standard error.

## Out of scope

- Scheduling inside notes: cron runs the command.
- HTML mail, attachments, SMTP login and TLS.

## How we'll know it works

Unit tests in `tests/test_digest.py`, with `smtplib.SMTP` replaced by a fake
that records the host, the port and the message, and with the current time
fixed, for each example above; the existing tests still pass. `bash
tests/run-all.sh` runs them all.
