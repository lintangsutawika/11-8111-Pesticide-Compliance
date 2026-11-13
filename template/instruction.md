# Pesticide Label Compliance

You are a pesticide compliance reviewer. The directory `/app/pesticide-labels/`
contains the official product labels for the pesticides relevant to this task.
**The label is the law**: treat these documents as the only authoritative
reference for what is and is not permitted.

## Scenario

{{scenario}}

## Your task

Using the labels in `/app/pesticide-labels/` as your reference, decide whether
the scenario above **violates** the label requirements or not.

- `violation` — at least one action in the scenario is inconsistent with a
  label requirement (e.g. use on a non-listed site/crop, exceeding a maximum
  rate or number of applications, ignoring a re-entry interval, pre-harvest
  interval, buffer zone, PPE requirement, storage/disposal instruction, etc.).
- `no_violation` — everything described in the scenario is permitted by the
  label(s).

## Output

Write your answer as JSON to `/app/output/answer.json` with this exact shape:

```json
{
  "verdict": "violation",
  "evidence": [
    {
      "label_file": "example-label.pdf",
      "quote": "Do not apply more than 2 times per season.",
      "explanation": "The scenario describes a third application in the same season."
    }
  ]
}
```

Requirements:

- `verdict` must be exactly `"violation"` or `"no_violation"`.
- `evidence` must be a non-empty list. Each item must contain:
  - `label_file`: the file name (relative to `/app/pesticide-labels/`) of the
    label the quote comes from.
  - `quote`: text copied **verbatim** from that label that supports your verdict.
  - `explanation`: how the quoted text applies to the scenario.
- For a `no_violation` verdict, cite the label text that permits the scenario's
  actions (e.g. the listed crop, the allowed rate).

Tip: PDF labels can be converted to text with `pdftotext -layout <file.pdf> -`.
