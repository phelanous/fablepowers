# Repeated note titles

**Status:** approved by the user.

## What

`notes.dedupe.dedupe(titles)` takes a list of note titles and returns a new list without repeats: a title is dropped when it repeats an earlier one, so each title's first occurrence is kept, with its own spelling, and the order is unchanged.

Two titles repeat each other when they are equal after lower-casing them, deleting ASCII punctuation, and making every run of whitespace one space with none at either end. So `"Hello, World!"`, `"hello world"` and `"  HELLO   world"` all repeat each other, and `"e-mail"` repeats `"email"`.

`dedupe(["Hello, World!", "Other", "hello world"]) == ["Hello, World!", "Other"]`, and `dedupe([]) == []`.

## How we'll know it works

Unit tests in `tests/test_dedupe.py`.
