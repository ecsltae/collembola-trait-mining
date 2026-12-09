"""
Score the diet columns of a trait table against the literature check of 35 species by
Matteo Montagna and Paola Costagliola (December 2026, review_trophic_35species_2026-12.csv):
species for which the QA workflow had found no diet in v3/v4, searched by hand in Google
Scholar and the references already in the catalogue.

Usage: python scripts/score_trophic_35species.py [collembola_species_traits_v5.csv]
"""
import csv
import sys
from collections import Counter

table = sys.argv[1] if len(sys.argv) > 1 else "collembola_species_traits_v5.csv"
rows = {r["species"]: r for r in csv.DictReader(open(table, encoding="utf-8"))}
gold = list(csv.DictReader(open("review_trophic_35species_2026-12.csv", encoding="utf-8")))
X = lambda s: set(filter(None, (s or "").split("|"))) | (
    {"fungivore", "bacterivore"} if "microbivore" in (s or "") else set())
c = Counter()
for g in gold:
    r = rows[g["species"]]
    got = X(r["trophic_guild"])
    if g["found_guild"] == "NOTHING":
        k = "no diet found by hand: v5 gives one" if got else "no diet found by hand: v5 gives none"
    else:
        k = ("diet found by hand: v5 agrees" if got & X(g["found_guild"]) else
             "diet found by hand: v5 differs" if got else "diet found by hand: v5 gives none")
    c[k] += 1
    print(f"{g['species']:26} hand: {g['found_guild']:22} v5: {r['trophic_guild'] or '-':24} {k}")
print()
for k in sorted(c):
    print(f"  {k:42} {c[k]}")
