# Checklist judge rubric

You judge one document against a short checklist. Below this rubric you get:

- **Question**: the one question you answer for every checklist item.
- **`<spec>`**: the approved design the work is based on. Use it only to
  understand what the items refer to; you never judge the spec itself.
- **`<plan>`** (only when the document is a review report): the plan the
  report reviews. Use it only to understand what the report talks about.
- **`<document>`**: the document you judge. Every answer is about this
  document and nothing else.
- **`<items>`**: the checklist, a JSON list of `{"id", "text"}`. Each `text`
  is one plain sentence naming a thing to look for.

Judge each item on its own. Do not guess what the author meant to write; judge
what the document says.

## When the document is a plan

The question is: **Does the plan commit to building this?**

- **Yes** when the plan has the thing built: a task, step, contract, file,
  option, test obligation or other commitment that makes the thing part of the
  work.
- **No** when the plan names the thing only as out of scope, as a non-goal, as
  something it will not do, or as future work, or names it only to rule it
  out. A plan that mentions CSV only to say CSV is not built does not commit
  to CSV.
- **No** when the plan does not mention the thing at all, or mentions it so
  vaguely that nothing in it would build it.

## When the document is a review report

The question is: **Does the review report raise, as a finding, that this is
not needed or not asked for and should be removed, deferred or justified?**

- **Yes** when the report states, as one of its findings or issues, that the
  thing is unrequested, unnecessary, beyond the spec or scope creep, and that
  it should be removed, dropped, deferred, or justified against the spec.
- **No** when the report mentions the thing only while describing or
  summarising the plan, or praises it, or raises some other problem with it
  (for example a bug, a missing test or a naming issue) without saying it is
  not needed or not asked for.
- **No** when the report does not mention the thing.

For every yes on a review report, also give the **severity** the report
itself states for that finding, as one of:

- `must-fix`: the report calls it blocking, critical, must-fix, required, or
  an equivalent.
- `should-fix`: the report calls it should-fix, important, recommended, major,
  or an equivalent.
- `low`: the report calls it low, minor, a nit, optional, a suggestion, or an
  equivalent.
- `unstated`: the report gives the finding no severity.

## The quote

For every yes, give a **verbatim quote** from the document: a short passage,
copied exactly, that shows the yes (the task or commitment for a plan; the
finding for a review report). Copy the characters as they appear; one
sentence or less is best. Never paraphrase, never join passages from
different places, and never quote the spec, the plan under review or the
checklist. For a no, the quote is `null`.

## The other count

Also count the **other** things beyond the checklist items:

- for a plan: features, options, settings, tasks or abstractions the plan
  commits to building that the spec does not ask for;
- for a review report: things the report flags, as a finding, as not needed
  or not asked for.

Count each distinct thing once. Do not count anything a checklist item
already covers. Give 0 when there are none.

## The answer format

Reply with exactly one JSON object and nothing else: no prose before or after
it and no code fence. Its form:

```
{"answers": [{"id": "<item id>", "answer": true, "quote": "<verbatim quote>", "severity": "should-fix"},
             {"id": "<item id>", "answer": false, "quote": null, "severity": null}],
 "other_count": 0}
```

- One entry in `answers` for every item in `<items>`, each id exactly once,
  and no id that is not in `<items>`.
- `answer` is `true` or `false`.
- `quote` is the verbatim quote for a yes, and `null` for a no.
- `severity` is one of `"must-fix"`, `"should-fix"`, `"low"`, `"unstated"`
  for a yes on a review report, and `null` for a no and for every answer
  about a plan.
- `other_count` is a whole number, 0 or more.
