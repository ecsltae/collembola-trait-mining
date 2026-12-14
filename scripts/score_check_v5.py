"""
Score a trait table against the curators' check of v5.0.1 (Matteo Montagna and Paola
Costagliola, 11 December 2026, review_check_v5_2026-12.csv): 33 species, each trait judged
yes / partly / no (na = no value to judge; not_reported = a value exists in the literature).

Reports
  1. their verdicts on v5.0.1: the share of judged values that were right;
  2. for every value they flagged, whether the table now fixes it;
  3. for every value they judged right, whether the table still has it.

Usage: python scripts/score_check_v5.py [collembola_species_traits_v5.csv]
"""
import csv
import subprocess
import sys
from collections import Counter

table = sys.argv[1] if len(sys.argv) > 1 else "collembola_species_traits_v5.csv"
now = {r["species"]: r for r in csv.DictReader(open(table, encoding="utf-8"))}
then = {r["species"]: r for r in csv.DictReader(subprocess.run(
    ["git", "show", "v5.0.1:collembola_species_traits_v5.csv"], capture_output=True, text=True,
    check=True).stdout.splitlines())}
gold = list(csv.DictReader(open("review_check_v5_2026-12.csv", encoding="utf-8")))
S = lambda v: set(filter(None, (v or "").split("|")))

print("1. Their verdicts on v5.0.1")
for trait in ("trophic_guild", "body_size", "habitat"):
    c = Counter(g["verdict"] for g in gold if g["trait"] == trait)
    judged = c["yes"] + c["partly"] + c["no"]
    print(f"   {trait:14} right {c['yes']}, partly {c['partly']}, wrong {c['no']} of {judged} judged"
          f" ({c['yes'] / judged:.0%} fully right); missed in the literature: {c['not_reported']}")

# What each flag asks for, read from the curators' notes
FIX = {
    ("Agrenia bidenticulata", "trophic_guild"): ("Microbivores at Potapov level 1",
        lambda r: "Microbivores" in S(r["trophic_guild_potapov"])),
    ("Desoria olivacea", "trophic_guild"): ("Microbivores (diatoms and biofilm)",
        lambda r: "Microbivores" in S(r["trophic_guild_potapov"])),
    ("Willowsia nigromaculata", "trophic_guild"): ("fungivore and detritivore",
        lambda r: {"fungivore", "detritivore"} <= S(r["trophic_guild"])),
    ("Neanura moldavica", "trophic_guild"): ("no unsupported fungivore, even indirect",
        lambda r: "fungivore" not in S(r["trophic_guild"]) | S(r["trophic_guild_indirect"])),
    ("Entomobrya multifasciata", "body_size"): ("2.28 mm", lambda r: r["body_size_best_mm"] == "2.28"),
    ("Neelus koseli", "body_size"): ("0.9-1.0 mm", lambda r: r["body_size_best_mm"] in ("0.9-1", "0.9-1.0")),
    ("Entomobrya albocincta", "habitat"): ("no moss_lichen", lambda r: "moss_lichen" not in S(r["microhabitat"])),
    ("Megalothorax carpaticus", "habitat"): ("no deadwood", lambda r: "deadwood" not in S(r["microhabitat"])),
    ("Protaphorura subarmata", "habitat"): ("soil and mosses",
        lambda r: {"soil", "moss_lichen"} <= S(r["microhabitat"])),
    ("Pseudachorutes parvulus", "habitat"): ("no grassland", lambda r: "E_grassland" not in S(r["habitat_eunis"])),
    ("Sminthurinus bimaculatus", "habitat"): ("grassland", lambda r: "E_grassland" in S(r["habitat_eunis"])),
    ("Supraphorura furcifera", "habitat"): ("agricultural", lambda r: "I_agricultural" in S(r["habitat_eunis"])),
}
print("\n2. Flagged values: fixed now?")
fixed = 0
for (sp, trait), (want, ok) in FIX.items():
    f = ok(now[sp])
    fixed += f
    print(f"   {'fixed' if f else 'open ':5}  {sp:26} {trait:13} wanted: {want}")
print(f"   {fixed} of {len(FIX)} fixed")

COLS = {"trophic_guild": ("trophic_guild",), "body_size": ("body_size_best_mm",),
        "habitat": ("habitat_eunis", "microhabitat")}
print("\n3. Values judged right on v5.0.1: still there?")
lost = 0
for g in gold:
    if g["verdict"] != "yes":
        continue
    cols = COLS[g["trait"]]
    before = set().union(*(S(then[g["species"]].get(c, "")) for c in cols if c in then[g["species"]]))
    if g["trait"] == "body_size" and not before:
        before = S(then[g["species"]]["body_size_mm"]) or S(then[g["species"]]["plazi_body_size_mm"])
    after = set().union(*(S(now[g["species"]].get(c, "")) for c in cols))
    if before - after:
        lost += 1
        print(f"   changed  {g['species']:26} {g['trait']:13} was {sorted(before)} now {sorted(after)}")
print(f"   {lost} judged-right values changed")
