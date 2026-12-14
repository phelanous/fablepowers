# notes

Short notes from the command line, kept in `notes.json` in the notes directory.

```
python3 -m notes add "Groceries" "milk, eggs"
python3 -m notes list
python3 -m notes show 1
```

## Settings

Defaults live in `notes/config.py`; each can be overridden from the
environment.

| Variable | Default | What it sets |
|---|---|---|
| `NOTES_DIR` | `~/.notes` | the notes directory |
| `NOTES_MAX_TITLE` | 200 | the longest title `add` accepts |
| `NOTES_MAX_BODY` | 10000 | the longest body `add` accepts |

Modules: `notes.store` (the notes file), `notes.config` (settings),
`notes.cli` (the commands).

Tests: `bash tests/run-all.sh` runs every unit test (a few seconds). One file:
`python3 -m unittest tests.test_<name>`.
