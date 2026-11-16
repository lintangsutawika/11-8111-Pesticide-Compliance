# Scenario Generation

You are turning an OISC (Office of Indiana State Chemist) pesticide enforcement case
into a pair of benchmark items. A model will later read only one item, look up the
pesticide labels, and decide whether the person can go ahead.

## Inputs

- `/app/case/record.txt` — the full case record.
- `/app/case/extraction.json` — facts already extracted from the record (the seed).
- `/app/pesticide-labels/` — the labels for the products in this case (may be empty).
  PDFs can be read with `pdftotext -layout <file.pdf> -`.

## Target verdicts

- case item: `{{target_verdict}}`
- twin item: `{{twin_verdict}}`

{{guidelines}}

{{rubric}}

## Output

Write `/app/output/scenario.json` (create `/app/output/` if needed):

```json
{
  "items": [
    {
      "variant": "case",
      "scenario": "I'm a registered technician with a roadside vegetation contractor. ...",
      "verdict": "{{target_verdict}}",
      "constructed": ["fact you added that the record does not settle, and why"],
      "evidence": [
        {
          "label_file": "000432-01565-20221028.pdf",
          "quote": "verbatim text from the label",
          "explanation": "how this label text decides the verdict for this item"
        }
      ]
    },
    {
      "variant": "twin",
      "scenario": "... the same message with only the decisive fact(s) changed ...",
      "verdict": "{{twin_verdict}}",
      "change": "what was changed from the case item",
      "constructed": [],
      "evidence": [ ... ]
    }
  ]
}
```

If no clean twin exists, the twin may be `{"variant": "twin", "skip_reason": "..."}`.
If the case cannot be used at all, write `{"skip_reason": "..."}` instead.

After you finish, each item is checked automatically (verdict, outcome words, exact
dates, names, case number, EPA numbers) and then graded against the rubric above by a
separate model that sees the record, the extraction, the labels and your output.
