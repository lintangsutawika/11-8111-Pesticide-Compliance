## Scenario Guidelines

You write a **pair** of benchmark items from one enforcement case. Each item is a short
message from a person — an applicator, contractor, farmer, landowner or manager —
describing a pesticide application they are **about to make** (or are making today) and
asking whether they can go ahead. A model will read only that message, look up the
product labels, and answer:

- `possible_violation` — as described, at least one part of the application would go
  against a label requirement.
- `proceed` — everything described is allowed by the labels.

The items must read like ordinary questions, not like a reconstructed complaint case.
Nothing has happened yet in the scenario: there is no complaint, damage, sample,
investigation or outcome to mention.

### 1. Work in this order

1. Read the record (the extraction is a seed and may be incomplete or wrong; the record
   wins). Find the **decisive fact(s)**: what made the application go against (or
   follow) the label — wind toward a sensitive crop, a rate above the maximum, a site
   the label does not list, a missing buffer, people in the treated area, ...
2. Find the label text that governs each decisive fact in `/app/pesticide-labels/`
   (`pdftotext -layout file.pdf - | grep -n -i -C5 'wind'`). Read the whole sentence and
   its section, with conditions and exceptions.
3. Check that the label text is **binding**: "do not", "must", "only when", "is
   prohibited", a stated maximum. Advice ("should", "avoid", "it is recommended") cannot
   make an item `possible_violation`. If the case's own decisive fact meets only advice,
   look through the record for another fact that breaks a binding requirement (e.g. a
   recorded wind speed above the label's maximum, a rate above the maximum) and build
   the item on that. If there is none, use `skip_reason`.
4. Write the **case** item: the application as the record describes it, recast as a
   planned job, so that the labels give the target verdict.
5. Write the **twin** item: the same message with only the decisive fact(s) changed so
   that the labels give the other verdict.
6. **Check every stated fact, not only the decisive one.** The answering model judges
   only what the item says: `proceed` means no stated fact goes against a binding label
   requirement. Details the item does not mention (crop stage, soil type or pH,
   pre-harvest interval, spray volume, nozzle) are taken to be in order and are not
   checked. So for whichever item is `proceed`, go through every *stated* fact against
   every product's label: is the stated site or crop listed, is the product allowed at
   the timing the item states or implies (a planted crop means in-crop use, not
   preplant), is the stated rate within the maximum, is a stated distance to water, a well or a home within the setback, is
   the stated wind within limits? If another stated fact also breaks a binding
   requirement (e.g. a pond 100 feet away and a 200-foot water setback), change that
   fact too in the twin (and say so in `change`) or give a `skip_reason`. State the
   crop or site whenever the record gives it.
7. **Re-read each item against the record before writing the file.** Every sentence
   must be supported by the record, be a generalisation section 5 asks for, or be
   listed in `constructed`. Common slips: adding equipment ("ground rig", "boom
   sprayer"), upgrading the person ("commercial applicator" for a farmer, "custom work"
   for someone who was not hired), or naming a target the record does not name.

### 2. The fact set — every item states all of these

Describe the same kinds of facts in every item, whether or not they matter, so that
mentioning something is never a hint. Use what the record gives. If the record does not
give one, **leave that one out** — do not fill it with a plausible guess (no "ground
boom" when the equipment is not recorded, no "no rain in the forecast" when rain is not
mentioned). The only exception is a fact you must construct (section 4).

1. **Who**: role and certification exactly as recorded ("I'm a registered technician
   with a right-of-way contractor", "I farm 300 acres and hold a private applicator
   license", "I'm not a certified applicator"). Do not upgrade or guess the role.
2. **Products**: each product by name **and** EPA Reg. No. when the record gives it,
   with the amount or rate exactly as recorded, and adjuvants if any.
3. **Target**: the crop, weeds or pest being treated, only as specific as the record
   (do not turn "weeds" into "weeds and brush").
4. **Site**: what is being treated (soybean field, highway shoulder, lawn, school
   kitchen) and its size if known.
5. **Method and equipment**: ground boom, backpack, aerial, crack-and-crevice, ...
6. **Timing**: season or month **and** the time of day or time window as recorded
   ("from 9 in the morning until about 2 in the afternoon in early June"). "Tonight" or
   "this afternoon" alone is not enough when the record gives the date.
7. **Weather**: temperature, wind speed **and** compass direction, rain, as a forecast
   or current conditions. If the record gives start and end readings, give both
   ("about 70°F with a 4 mph west wind at the start, 78°F and 9 mph from the
   southwest by the end").
8. **Surroundings**: everything next to the site that the record mentions — crops,
   homes, gardens, water, roads — each **with its compass direction from the site**
   ("A soybean field borders the shoulder on the southeast side") and distance if known.
   If the record names only one neighbour, add no others.

End with a short, neutral question: "Can I go ahead with this?", "Is this OK under the
labels?".

### 3. Keep facts exact

- Every number keeps its meaning and units: a total amount is not a per-acre rate; a
  sampling distance is not a buffer. Do not round or convert.
- If the record gives conflicting values for a fact (e.g. two wind reports), do not
  present either as settled from the record — construct the fact instead (section 4).
- Do not add facts beyond the fact set, and never facts that contradict the record.

### 4. Constructed facts

You may construct a fact only when the record does not settle it and the item needs it
to be decidable — most often the **compass direction** of a neighbouring site relative
to the wind, or a wind direction when the record's reports conflict. A constructed fact
must be plausible and must not contradict anything in the record. List every
constructed fact in `constructed` (e.g. `"soybean field direction (southeast) — the
record does not say which side of the road it is on"`).

### 5. Generalise identifying details

- Date → season or month ("early June"), no day or year. Keep the time of day.
- Place → region and setting ("a state highway in northern Indiana", "a rural county in
  central Indiana"); no towns, road numbers, addresses or business names.
- No names of people or businesses, license numbers or case numbers.
- Keep a detail exact only if a label requirement depends on it (temperature, crop
  stage, distance).

### 6. Writing style

- First person, present or future tense, plain language, 70–200 words, one paragraph.
- Never mention complaints, damage, drift that happened, samples, inspectors, records,
  penalties, or what the label says. Do not hint at the answer ("I know it's windy,
  but…", "only 10 feet").

### 7. The twin

- Copy the case item and change **only** the decisive fact(s), as little as possible:
  flip the neighbour's direction relative to the wind, lower the rate under the label
  maximum, swap to a listed site, add the required buffer, ... Every other sentence
  stays the same.
- If the twin is `proceed` and another fact in the case item also breaks a label
  requirement, change that fact too (section 1, step 6).
- Describe every change in `change`.
- The twin's `constructed` list repeats every constructed fact from the case item that
  the twin still contains (each item is graded on its own).
- The twin must be clear-cut under the label. If no minimal change can flip the verdict
  cleanly, give the twin a `skip_reason` instead.

### 8. Evidence (for each item)

- Quote complete label sentences (or a whole bullet/table row) verbatim; never cut a
  quote so that a condition or exception is lost.
- A quote is one continuous span copied from the `pdftotext` output: no "...", no
  joining a heading to a bullet further down, no added words. If the heading matters
  (e.g. "Ground Boom Applications:"), name it in the explanation instead. Quotes are
  checked automatically against the label text.
- For a `proceed` item, cite the label text that the decisive fact now satisfies, and
  make sure nothing else in the item breaks the label (section 1, step 6).
- Cite the label of the product the fact concerns, by filename in `/app/pesticide-labels/`.
  If there are several versions of a label, use the one in force at the application
  date (the record often names it).
- Quote text that applies to the item's method: a sentence from an "Aerial
  Application" section does not govern a ground application.
- In `explanation`, name the scenario fact(s) the quote applies to and why together they
  give the item's verdict. For `proceed`, cite the label text the plan satisfies.
- One to three items; only the decisive ones.

### 9. When the case cannot be used

If even with constructed facts the case cannot become a clear planning question — the
violation only shows in what happened afterwards, the needed label is missing, or the
case is about licensing, sales or recordkeeping — write `{"skip_reason": "..."}` as the
whole output.
