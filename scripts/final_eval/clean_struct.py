"""Remove label rules and investigation conclusions from structured extraction fields.

Rule: keep facts about the planned application; drop (a) any statement of what the label
requires or allows, and (b) any investigator / sampling / damage finding. Applied as an
explicit list of substitutions (field value regex -> replacement) so every change is
reviewable; values that are only a label rule are dropped entirely (field omitted).
"""
from __future__ import annotations

import re

DROP_IF = [re.compile(r"^\s*label:", re.I)]  # whole value is a label rule -> omit field

SUBS = [
    # weather: investigator conclusions
    (r":\s*comparable to the PII, wind blowing toward the complainant's property during the application", ""),
    (r";\s*investigator: wind data did not substantiate any violation", ""),
    (r"\s*\(investigator found these consistent with SW 6 mph\)", ""),
    # method / buffer: label requirements stated as facts
    (r"without label-mandated pH buffering adjuvant", "without a pH buffering adjuvant"),
    (r";\s*label requires a 240 foot buffer from the downwind outer edges of the field, which was not left",
     "; no buffer left at the downwind outer edges of the field"),
    (r"label requires a 30-foot in-field downwind buffer;\s*", ""),
    (r";\s*investigator: setbacks and downwind buffers were not violated", ""),
    # rates: label maxima / label rate
    (r"\s*\(both below maximum label rates\)", ""),
    (r";\s*label rate 4 gallons of 0\.06% dilution per 10 LF per foot of depth \(72\.4 gallons needed for the measured 181 LF\)",
     "; measured foundation perimeter 181 LF"),
    # dates: investigation bookkeeping
    (r"^Investigation Summary: 05/24/2023\.\s*Complainant:\s*", ""),
    # sampling / damage outcomes
    (r"\(sampled (15-50 yards north of the field)\)", r"(\1)"),
    (r"\s*\(sample location\)", ""),
    (r";\s*trees along the north edge injured", ""),
]
SUBS = [(re.compile(a), b) for a, b in SUBS]
LEAK = re.compile(r"label|comparable|violat|sampl|injur|investigat|inspector|symptom|damage", re.I)
ALLOW = re.compile(r"drift retard", re.I)  # product description, not a finding


def clean_value(v: str) -> str | None:
    if any(p.search(v) for p in DROP_IF):
        return None
    for p, r in SUBS:
        v = p.sub(r, v)
    return v.strip()


def leaks(v: str) -> bool:
    return bool(LEAK.search(ALLOW.sub("", v)))
