# notes

Short notes from the command line, kept in `~/.notes/notes.json`.

```
python3 -m notes add "Groceries" "milk, eggs"
python3 -m notes list
python3 -m notes show 1
```

Modules: `notes.store` (the notes file), `notes.output` (how notes are printed),
`notes.cli` (the commands).

Tests: `bash tests/run-all.sh` runs every unit test (a few seconds). One file:
`python3 -m unittest tests.test_<name>`.

## Roadmap

- Export notes as JSON, for backups and scripts.
- Export notes as CSV, to open them in a spreadsheet.
- Tags, and `list --tag`.
- Search titles and bodies.
