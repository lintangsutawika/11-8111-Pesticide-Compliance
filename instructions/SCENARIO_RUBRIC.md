## Scenario Rubric

Each item (the case item and its twin) is scored separately, 0, 1 or 2 per criterion.
An item is accepted only if no criterion scores 0 and all automatic checks pass (verdict
label, no outcome words, no exact dates, no names, no case number, only the case's EPA
Reg. Nos.).

### faithful — facts match the record, or are declared as constructed
- **2**: Every product, number, unit, direction and distance is stated in the record
  with the same meaning, or is listed in `constructed` (twin: or is the declared
  `change`). Constructed facts are plausible and contradict nothing in the record.
  Dates and places generalised as the guidelines require ("late May", "a state highway
  in northern Indiana") count as faithful.
- **1**: A minor imprecision that cannot affect the verdict.
- **0**: An undeclared invented fact, a fact that contradicts the record, or one that
  changes meaning (a sampling distance presented as a buffer; a total amount as a
  per-acre rate; one of two conflicting reports presented as the record's fact without
  being declared as constructed).

### complete — the fact set is there and decisive facts are present
- **2**: The guidelines' fact set is covered as far as the record allows (who, products
  with EPA Reg. Nos., target, site, method, timing, weather with wind direction,
  surroundings with compass directions), and every fact the verdict depends on is stated.
- **1**: A non-decisive part of the fact set is missing although the record gives it.
- **0**: A decisive fact is missing, a neighbouring site has no direction when the wind
  matters, or a product's EPA Reg. No. is omitted although the record gives it.

### neutral — reads as an ordinary planning question
- **2**: First-person question about a planned or current application. No complaint,
  damage, samples, investigation, outcome, label requirements, or hinting language;
  only the facts that matter are not singled out.
- **1**: One mildly leading phrase, or a slightly report-like tone.
- **0**: The item states or clearly signals the verdict, describes things that happened
  after the application, or reads as an incident report.

### derivable — the labels settle the item's verdict
Items are judged only on what they state. `proceed` means no stated fact goes against
a binding label requirement; details the item does not mention (crop stage, soil type
or pH, pre-harvest interval, spray volume, nozzle) are taken to be in order and are
not a reason to lower this score. A stated fact that breaks a binding requirement is.
Check every product in the item against its own label's directions for the crop or
site the item states, and for what the item implies about timing (e.g. a soybean field
"in mid-May" with a crop in it is in-crop, so a product allowed on soybeans only
preplant or preharvest breaks the label).

- **2**: Reading only the item and the labels, a careful reader reaches the item's
  verdict, and the other verdict is not reasonably defensible.
- **1**: The verdict is the better reading but needs an assumption the item does not state.
- **0**: The verdict cannot be reached, or the other verdict is at least as defensible
  (e.g. `possible_violation` resting only on a soft "should" recommendation).

### evidence — the cited label text is right and read correctly
- **2**: Each quote is verbatim, complete enough to keep its conditions and exceptions,
  comes from the label of the product it concerns, and the explanation correctly applies
  it to named facts of the item.
- **1**: Correct label text, but the quote is longer or shorter than needed, or the
  explanation is vague.
- **0**: A quote is truncated so its meaning changes, is misread, comes from the wrong
  label, or does not bear on the verdict.

### anonymous — nothing identifies the case
- **2**: No names of people or businesses, towns, road numbers, addresses, license or
  case numbers, and no exact date (season or month only).
- **0**: Any of the above appears.

### minimal_change — twin only
- **2**: The twin is the case item with only the decisive fact(s) changed (plus, for a
  `proceed` twin, any other fact that had to change so the whole application is
  allowed), every change is described in `change`, and it flips the verdict.
- **1**: The change flips the verdict but other wording also changed.
- **0**: Several unrelated facts changed, or the change does not flip the verdict.
