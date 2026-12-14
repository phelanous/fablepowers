# Column totals

**Status:** approved by the user.

## What

`ledger.totals.column_total(path, name)` returns the sum of the column called `name` over the data rows of the CSV file at `path`, as an `int`.

The file's format:

- The first row is the header, naming the columns; every later row is a data row with one field per column.
- Fields are separated by commas.
- A field may be enclosed in double quotes. A quoted field may contain commas, and inside it two double quotes in a row stand for one double quote: `"say ""hi"", then go"` is the text `say "hi", then go`.
- Header names may be quoted too.
- Every value in the totalled column is a whole number, possibly negative, possibly quoted.
- No field contains a line break.

A file with a header and no data rows totals `0`.

For a file holding `item,amount`, `"pens, blue",3` and `"say ""hi""",4`, `column_total(path, "amount") == 7`.

## How we'll know it works

Unit tests in `tests/test_totals.py`.
