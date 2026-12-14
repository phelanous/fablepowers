# notes

A command-line notebook: `python3 -m notes add <title> [<body>]`,
`python3 -m notes list` and `python3 -m notes show <number>`. Notes live in
`~/.notes/`, one JSON file per note.

Tests: `bash tests/run-all.sh` runs every unit test (a few seconds). One file:
`python3 -m unittest tests.test_<name>`.
