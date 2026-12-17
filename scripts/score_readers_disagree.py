"""
Which diet reader to trust when the two disagree (D10.3 action P24).

Matteo Montagna and Paola Costagliola assigned by hand, from the references the v5 catalogue
gives, the diet of the 41 species where the generative and the extractive reader disagreed
(review_readers_disagree_2026-12.csv, December 2026). Two are set aside: one they were not
sure of, one whose diet holds for the genus only. This is a set of disagreements, so it
says which reader to trust, not how often v5 is right overall.

Usage: python scripts/score_readers_disagree.py
"""
import csv
from collections import Counter

LABELS = ["algivore", "detritivore", "fungivore", "bacterivore", "microbivore", "herbivore",
          "predator", "omnivore"]
X = lambda s: set(s) | ({"fungivore", "bacterivore"} if "microbivore" in s else set())
S = lambda v: set(filter(None, (v or "").split("|")))


def manual(v):
    v = v.lower()
    if v.startswith("nothing"):
        return set()
    if "not certain" in v or "not for the species" in v:
        return None
    return {l for l in LABELS if l in v}


rows = []
for r in csv.DictReader(open("review_readers_disagree_2026-12.csv", encoding="utf-8")):
    m = manual(r["manual_assignment"])
    if m is not None:
        rows.append((S(r["generative"]), S(r["extractive"]), m))
print(f"{len(rows)} species scored ({sum(1 for *_, m in rows if not m)} with no diet in the references)\n")
for name, pick in (("generative reader", lambda g, e: g), ("extractive reader", lambda g, e: e),
                   ("both readers agree", lambda g, e: {x for x in g if X({x}) & X(e)})):
    c = Counter()
    for g, e, m in rows:
        p = pick(g, e)
        if not p:
            c["silent"] += 1
        elif not m:
            c["value, none in the references"] += 1
        elif X(p) & X(m):
            c["right"] += 1
        else:
            c["wrong"] += 1
    given = c["right"] + c["wrong"] + c["value, none in the references"]
    print(f"{name:20} values given {given:2}, right {c['right']:2} ({c['right'] / max(given, 1):.0%}), "
          f"wrong {c['wrong']}, a value where the references have none {c['value, none in the references']}, "
          f"silent {c['silent']}")
