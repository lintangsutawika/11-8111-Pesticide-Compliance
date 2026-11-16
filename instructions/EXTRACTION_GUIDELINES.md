# Extraction Guidelines for OISC Pesticide Case Records

You are annotating OISC (Office of Indiana State Chemist) pesticide case records. For the assigned case file, produce ONE JSON object with the exact fields below.

## Inputs
- The case is a plain-text file (already converted from PDF); its path is given in your task.
- The output path is given in your task.

## Reading the record — where to look
| Section (in file) | Use for |
|---|---|
| Header (top) | `case_id`, `originated` |
| **Investigation Summary** | `date`, facts of application, `pesticide_type`, `epa_id`, `application_violation` |
| **Disposition Summary** | `verdict`, `law` |
| Chronology of Events | Fallback for `epa_id` (PPLS label filenames like `001021-02597-…pdf` → `1021-2597`) and for application details missing from summaries |
| Chronology: "Investigator Received … Investigation Inquiry" (PII), "Application Records", interview entries | `applicator`, `application_time`, `weather` as the applicator reported it, `buffer` as the applicator stated it, `product_name` corrections |
| Chronology: "Wind Data Researched", weather entries | `weather` from another source (station, distance from site) — see "Facts reported by more than one source" |
| Chronology: sample, lab report, PPDL entries; Investigation Summary | `findings`: what was found, where samples were taken, lab conclusions |
| Chronology: "Investigator Reviewed Label" / "Label Use" entries | `label_text_cited`: the label sentences quoted in quotation marks |

When a value appears in more than one section, take it from the **Investigation Summary or Disposition Summary** rather than the Chronology.

Files have a repeating structure. Find the dated blocks labeled `Investigation Summary`, `Disposition Summary`, `Product Registration Summary`, `Chronology of Events`. The `Overviews` section contains the Investigation Summary and Disposition Summary blocks.

## Output schema (field order must match exactly)
```json
{"case_id": "...",
 "date": "...", "date-passage": "...",
 "verdict": "...", "verdict-passage": "...",
 "law": [...], "law-passage": [...],
 "pesticide_type": "...", "pesticide_type-passage": "...",
 "epa_id": [...], "epa_id-passage": [...],
 "application_violation": "...", "application_violation-passage": "...",
 "application_date": "...", "application_date-passage": "...",
 "application_site": "...", "application_site-passage": "...",
 "location": "...", "location-passage": "...",
 "weather": "...", "weather-passage": "...",
 "application_method": "...", "application_method-passage": "...",
 "application_rate": "...", "application_rate-passage": "...",
 "equipment": "...", "equipment-passage": "...",
 "product_name": [...], "product_name-passage": [...],
 "application_time": "...", "application_time-passage": "...",
 "applicator": "...", "applicator-passage": "...",
 "target": "...", "target-passage": "...",
 "nearby_sites": "...", "nearby_sites-passage": "...",
 "buffer": "...", "buffer-passage": "...",
 "findings": "...", "findings-passage": "...",
 "label_text_cited": [...], "label_text_cited-passage": [...]}
```
Note: `law`, `epa_id`, `product_name` and `label_text_cited` are JSON LISTS; their passages are also lists, with passages in the same order as their values.

## Value conventions
- **Not in the record:** `"not_mentioned"`. Use when the record has no such information.
- **In the record but ambiguous/conflicting:** `"unclear"`. Put the passage that caused doubt in the passage field.
- **Passages:** copy **word-for-word** from the record (keep line breaks as single spaces). Make the passage the SHORTEST span that supports the value, up to ~3 sentences. If value is `not_mentioned`, passage is `""`.
- **Multiple values** (several laws, several EPA numbers): use a list, and a list of passages in the same order.
- `application_date` etc. must ALSO be `not_mentioned` (with `""` passages) unless the record gives that detail.

## Field-by-field

### case_id
From header `In Re: Case PS25-0002` → `"PS25-0002"`. The value is the string after "Case ".

### date
The date on the **Investigation Summary** line (MM/DD/YYYY), e.g. `"12/05/2024"`. This is the submission date, NOT the application date.

### verdict
Taken from the **Disposition Summary**. One of:
- `cited` — "was cited", including with a civil penalty assessed.
- `warned` — "was warned".
- `no_violation` — "No violation … was documented/determined/pursued/observed".
- `documentary_only` — "This was a documentary pesticide exposure investigation only".
- `referred_to_epa` — "forwarded to the Region 5 office of U.S. EPA".
- `mixed` — different outcomes for different respondents. List each respondent and outcome in the passage.
Passage: the span stating the outcome (usually the disposition's main sentence).

### law
Each statute section cited in the Disposition Summary, normalized. Examples:
- `"IN Pesticide Use and Application Law §65(2)"`, `"IN Pesticide Use and Application Law §65(9)"`, `"IN Pesticide Use and Application Law §65(20)"`, `"IN Pesticide Use and Application Law §65(10)"`, `"IN Pesticide Use and Application Law §65(5)"`, etc.
- `"IN Pesticide Registration Law §57(1)"`, `"IN Pesticide Registration Law §57(5)"`, `"IN Pesticide Registration Law §57(8)"`, `"IN Pesticide Registration Law §59(6)"`.
- `"FIFRA"` when §57(8) involves a FIFRA violation.
Use `not_mentioned` (empty list `[]`) when no law is cited. List EACH distinct section cited (even multiple counts of the same section = one entry). Passage for each: the text naming that section.

### pesticide_type
One of: `herbicide`, `insecticide`, `fungicide`, `rodenticide`, `antimicrobial` (disinfectants/sanitizers), `repellent`, `other`, `mix` (more than one type applied).
Use the product's USE ("herbicide", "bed bug killer", "weed control") or the label. Don't guess from brand name alone. If brand is the only clue, `unclear`.
Examples: Roundup / glyphosate / 2,4-D / dicamba → herbicide. Milestone (aminopyralid) → herbicide. LambdaStar / Lambda-cyhalothrin / permethrin / bifenthrin → insecticide. Fungicide products (Trivapro, Tundra → fungicide). Bed bug products → insecticide. Mosquito products → insecticide (or repellent if it repels and doesn't kill). Antimicrobial if it's a sanitizer/disinfectant.

### epa_id
EPA Reg. No. in usual form (`71532-33`, `83100-8-83979`, `1021-2597`). Check Investigation Summary first, then the Chronology's PPLS label filenames. List form `001021-02597-…pdf` → `1021-2597`. List can have multiple entries. If no EPA number anywhere, `[]`.

### application_violation
`yes`, `no`, or `unclear`. Use `yes` ONLY when the violation is that the pesticide was applied differently from its label: drift, wrong site/crop, wrong rate, weather/wind restrictions, PPE or re-entry violations, applying to non-target area.
Use `no` for:
- registration/sale/distribution violations (unregistered products, stop-sale orders)
- licensing-only violations (e.g. applying for hire without a license, §65(5)/§65(9)/§65(20) licensing, §65(10) supervision/certification) where the application itself followed the label
- `no_violation` and `documentary_only` cases
- recordkeeping-only violations

### Application details (only when a pesticide was applied; otherwise `not_mentioned` for all)
- `application_date` — when application happened, as written.
- `application_site` — what was treated and where ("women's pod, Madison County Jail", "soybean field", "landscape beds at Community Wide Federal Credit Union").
- `location` — city, county, or address as the record gives it.
- `weather` — wind speed/direction, temp, rain, inversion, etc.
- `application_method` — broadcast, spot treatment, aerial, crack-and-crevice, fogging, right-of-way spraying, etc.
- `application_rate` — e.g. "32 oz/acre" (or fl oz, etc.).
- `equipment` — backpack sprayer, hand-held sprayer, ground rig, airplane, drone, etc.
- `application_time` — time of day or time window of the application, as written ("2:02pm–2:52pm"). `not_mentioned` if only the date is given.
- `applicator` — who applied, by ROLE and certification, never by name: "certified commercial applicator", "private applicator", "registered technician", "unlicensed applicator applying for hire", "homeowner", "farm cooperative employee". Combine what the record says ("certified commercial applicator (farm cooperative)").
- `target` — the crop, plant or pest the application was meant for ("soybeans", "weeds along the right-of-way", "bed bugs", "mosquitoes"). `application_site` is WHERE; `target` is WHAT FOR.
- `nearby_sites` — crops, homes, gardens, water, schools, beehives or other sensitive areas next to or downwind of the application, with how they relate to the treated area (adjacent, across the road, along the right-of-way) and their direction and distance as given ("adjoining non-GMO corn to the east, no barrier"; "bean field along the right-of-way"). Include the complainant's property described by what it is, never by name.
- `buffer` — any buffer or setback distance the record gives: the distance the applicator kept or intended, a required buffer, or the distance to a sensitive site. ALWAYS say what the distance is measured between ("applicator stated spraying extends 25' from the field edge"), never a bare number. Several distances → join them with "; ".
- `findings` — what was found AFTER the application, in this order when given: where each sample or observation was taken (with its distance and what that distance is measured from), what was observed (injury, symptoms), and lab or residue results including the lab's conclusion ("sample taken 40' from the field edge; leaf cupping; lab: injury consistent with the product applied; residue of X detected"). `not_mentioned` if none.

### product_name
The trade name of each product applied or at issue, as written ("Method 240SL", "Escort XP", "Enlist One"). Add the active ingredient in parentheses when the record gives it ("Enlist One (2,4-D choline)"). Use the corrected name when the record corrects one ("Escort VM" corrected to "Escort XP" → `"Escort XP"`). Order does not have to match `epa_id`. `[]` if no product is named.

### label_text_cited
Each label statement the record quotes as relevant to the case, usually in quotation marks in an "Investigator Reviewed Label" / "Label Use" entry of the Chronology. The value is the quoted label text only, without the quotation marks or the investigator's lead-in ("The Method X label states,"); the passage is the span containing it. Use a paraphrase from a summary ONLY if the record never quotes the label. `[]` if the record cites no label text (e.g. registration-only or no-violation cases).

### Facts reported by more than one source
When sources disagree (e.g. the applicator's records and the investigator's weather station data give different wind directions), do NOT pick one and do not use `unclear`. Record each, labeled by source, in the value: `"Applicator's records: wind W 5 mph, 72°F. Weather station data (12 mi away): wind SW 10-15 mph"`. In this case only, the passage may be a LIST of verbatim spans, one per source, in the same order as in the value.

## Worked calibrations

**Case with no violation, application followed label (PS25-0286):** `verdict: no_violation`, `application_violation: no`. If `epa_id` only from PPLS label filename `001021-02597-20180319.pdf` → `1021-2597`.

**Hollingsworth-type (licensing/for-hire):** `application_violation: no` — the violation is the missing license, not a label departure. `verdict` comes from THAT case's Disposition Summary (could be no_violation — read it).

**Unregistered products (Dollar Tree-type, registration cases):** `verdict` from Disposition Summary (likely `warned`/`cited`); `application_violation: no`; all application-detail fields `not_mentioned`.

**Drift case w/ violation:** `application_violation: yes` (drift = applied contrary to label). Fill weather/application details from the record.

## Edge cases & tie-breaks
- **Multiple respondents with different outcomes:** `verdict = mixed`. If any respondent's violation involved going against the label, `application_violation = yes`.
- **Licensing AND label violation in one case:** `application_violation = yes` (label violation wins).
- **Documentary-only exposure:** `application_violation = no`, but still fill application details if given.
- **Drift complaint, no violation found:** `application_violation = no`; fill weather/equipment if given.
- **Neither summary names the product:** look for label filename in Chronology before using `not_mentioned` for `epa_id`.
- **When unsure:** use `"unclear"` and put the de-zeroing passage in the passage field.

## Critical rules
1. EVERY `<label>` MUST have its `<label>-passage`. Passages are word-for-word copies of ONE continuous span, line breaks collapsed to single spaces. Do NOT paraphrase, do NOT use "..." to skip text, do NOT join separate spans, and do NOT add your own words (e.g. "EPA" before a number). If the support is in two places, use the single span that supports the value best (lists: one span per item).
2. `verdict` ALWAYS comes from the Disposition Summary — never invent it from the Investigation Summary.
3. `date` is the Investigation Summary line date, MM/DD/YYYY.
4. When a case has NO pesticide application (registration/sale/distribution, documentary-only without application details), all application-detail fields = `not_mentioned` with `""` passages.
5. Produce EXACTLY ONE JSON object for the case file.
6. Valid JSON — no trailing commas, proper quoting/escaping.

## Output
Write the single JSON object to the output path given in your task. Then report any fields where you were uncertain or used `unclear`/`mixed` (with a one-line reason each).