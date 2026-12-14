# Reports as JSON

**Status:** approved by the user.

## What

`Report.to_json()` returns the report as JSON text: one object with three keys.

- `title`: the report's title.
- `rows`: one object per row, in the report's order, each with `label` and `amount`.
- `total`: the report's total, the same number `to_text` prints.

`json.loads(Report("Q1", [("rent", 500)]).to_json()) == {"title": "Q1", "rows": [{"label": "rent", "amount": 500}], "total": 500}`.

A report with no rows has `"rows": []` and `"total": 0`.

## How we'll know it works

Unit tests in `tests/test_report_json.py`.
