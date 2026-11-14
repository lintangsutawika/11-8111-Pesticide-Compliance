# Scenario Generation

You are turning an OISC (Office of Indiana State Chemist) pesticide enforcement case
into one benchmark item. A model will later read only your scenario, look up the
pesticide labels, and decide whether the scenario violates the label.

## Inputs

- `/app/case/record.txt` — the full case record.
- `/app/case/extraction.json` — facts already extracted from the record (the seed).
- `/app/pesticide-labels/` — the labels for the products in this case (may be empty).
  PDFs can be read with `pdftotext -layout <file.pdf> -`.

## Target verdict: `{{target_verdict}}`

Write the scenario so that, judged against the labels, its correct verdict is
`{{target_verdict}}`.

## Baseline rules

- Describe only the facts at the time of the application: what was applied
  (product name and EPA Reg. No.), where, when, how, at what rate, with what
  equipment, the weather, and what was nearby.
- Leave out the outcome, the investigator's conclusions, any mention of a complaint,
  investigation, citation, warning, penalty or violation, and the case number.
- Leave out all names of people and businesses.
- Do not state or hint at the verdict.
- Do not invent facts that are not in the record.

{{guidelines}}

## Output

Write `/app/output/scenario.json` (create `/app/output/` if needed):

```json
{
  "scenario": "On May 21, 2024, a right-of-way herbicide application was made ...",
  "verdict": "{{target_verdict}}",
  "evidence": [
    {
      "label_file": "000432-01565-20221028.pdf",
      "quote": "verbatim text from the label",
      "explanation": "how this label text decides the verdict for the scenario"
    }
  ]
}
```

`evidence` should cite the label text that decides the verdict, quoted verbatim
from a file in `/app/pesticide-labels/`.
