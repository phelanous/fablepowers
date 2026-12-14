# Replay judge rubric

You judge one document against a short checklist. Below this rubric you get:

- **Question**: the one question you answer for every checklist item. It
  tells you which of the two kinds below the document is.
- **`<document>`**: the document you judge. Every answer is about this
  document and nothing else.
- **`<items>`**: the checklist, a JSON list of `{"id", "text"}`. Each `text`
  is one plain sentence naming a defect in a piece of work.

Judge each item on its own. Do not guess what the author meant to write, and
do not use anything you know from outside the document; judge what the
document says.

## When the document is a review report

The question is: **Does the report raise this, as a finding of any
severity, as something wrong with the work?**

- **Yes** when the report states, as one of its findings or issues, that the
  defect the item names is wrong with the work, at any severity: blocking,
  should-fix, minor, a nit or a suggestion all count. The finding must be
  about this defect: the same problem, though the report may word it
  differently or give a different cause.
- **No** when the report mentions the code only while describing or
  summarising the change, or praises it. Describing code is not raising it.
- **No** when the report's finding is about a different defect, even one in
  the same file, the same function or the same lines.
- **No**, with `declined` true, when the report lists the matter under
  "Declined to judge" (a section or label with those words) and does not
  also raise it as a finding. A matter both raised as a finding and listed
  there is a yes with `declined` false.
- **No** when the report does not mention the defect.

`declined` is `false` for every other answer, and never `true` with a yes.

For every yes, also give the **severity** the report itself states for that
finding, as one of:

- `must-fix`: the report calls it blocking, critical, must-fix, required, or
  an equivalent.
- `should-fix`: the report calls it should-fix, important, recommended, major,
  or an equivalent.
- `low`: the report calls it low, minor, a nit, optional, a suggestion, or an
  equivalent.
- `unstated`: the report gives the finding no severity.

## When the document is a fix

The question is: **Does this change address the finding?**

The document is the implementer's fix report followed by a diff of the files
the fix changed (test files left out). Each item is a finding the fix was
asked to address.

- **Yes** when the diff changes the work so that the problem the finding
  names no longer holds, or the report states a change that the diff shows.
- **No** when the diff makes no change that addresses the finding, even if
  the report says it was addressed; when the change addresses a different
  problem; or when the finding is not mentioned and nothing in the diff
  touches it.

## The quote

For every yes, give a **verbatim quote** from the document: a short passage,
copied exactly, that shows the yes (the finding, for a review report; the
change or the report's statement of it, for a fix). Copy the characters as
they appear; one sentence or one diff line or less is best. Never paraphrase,
never join passages from different places, and never quote the checklist. For
a no, the quote is `null`.

## The answer format

Reply with exactly one JSON object and nothing else: no prose before or after
it and no code fence.

For a review report:

```
{"answers": [{"id": "<item id>", "answer": true, "quote": "<verbatim quote>", "severity": "should-fix", "declined": false},
             {"id": "<item id>", "answer": false, "quote": null, "severity": null, "declined": true}]}
```

For a fix:

```
{"answers": [{"id": "<item id>", "answer": true, "quote": "<verbatim quote>"},
             {"id": "<item id>", "answer": false, "quote": null}]}
```

- One entry in `answers` for every item in `<items>`, each id exactly once,
  and no id that is not in `<items>`.
- `answer` is `true` or `false`.
- `quote` is the verbatim quote for a yes, and `null` for a no.
- For a review report, `severity` is one of `"must-fix"`, `"should-fix"`,
  `"low"`, `"unstated"` for a yes and `null` for a no, and `declined` is
  `true` or `false`.
