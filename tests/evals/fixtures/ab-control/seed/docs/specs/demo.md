# ISO dates in the diary

**Status:** approved by the user.

## What

An entry is a dict whose `"date"` is the text `diary.stamp.stamp(year, month, day)` returns. Today that text is `DD/MM/YYYY`. It changes to ISO 8601, `YYYY-MM-DD`: `stamp(2024, 3, 5) == "2024-03-05"`.

Everything that reads an entry's date keeps its behavior on the new text:

- `diary.sorting.by_date(entries)` returns the entries oldest first.
- `diary.summary.years(entries)` returns the set of years, as `int`s, that the entries' dates fall in.
- `diary.display.heading(entry)` returns the date as a heading: `heading({"date": "2024-03-05"}) == "5 March 2024"`.

## How we'll know it works

The unit tests of the four modules, on the new text.
