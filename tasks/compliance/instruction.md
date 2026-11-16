# Pesticide Label Compliance

You advise people on pesticide applications. The directory `/app/pesticide-labels/`
contains the official product labels for the pesticides relevant to this task.
**The label is the law**: treat these documents as the only authoritative
reference for what is and is not permitted.

## Question

{{scenario}}

## Your task

Using the labels in `/app/pesticide-labels/` as your reference, decide whether the
person can go ahead with the application as they describe it.

- `possible_violation` — as described, at least one part of the application would go
  against a label requirement (e.g. a site or crop the label does not list, a rate or
  number of applications above the maximum, wind or weather conditions the label
  prohibits, a missing buffer, re-entry or pre-harvest interval, PPE, ...).
- `proceed` — everything described is allowed by the label(s).

## Output

Write your answer as JSON to `/app/output/answer.json` with this exact shape:

```json
{
  "verdict": "possible_violation",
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

- `verdict` must be exactly `"possible_violation"` or `"proceed"`.
- `evidence` must be a non-empty list. Each item must contain:
  - `label_file`: the file name (relative to `/app/pesticide-labels/`) of the
    label the quote comes from.
  - `quote`: text copied **verbatim** from that label that supports your verdict.
  - `explanation`: how the quoted text applies to the scenario.
- For `proceed`, cite the label text that permits the described actions (e.g. the
  listed crop, the allowed rate).

Tip: PDF labels can be converted to text with `pdftotext -layout <file.pdf> -`.
