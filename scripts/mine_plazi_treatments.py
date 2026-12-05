"""
Mine body size, type locality and habitat directly from a species' own Plazi treatments
(D10.3 action P8), without a QA model.

A treatment is the species' own when its title starts with the binomial. Its text is split
at the section headings taxonomists use ("Type material.", "Description.", "Ecology." ...):

  body size      the first body (or total) length stated in Description, Redescription or
                 Diagnosis, normalised to mm by trait_extraction_v5.extract_body_size
  type locality  the "Type locality" section, else the locality on the holotype line
  habitat        EUNIS level-1 and microhabitat classes (the v5 vocabulary) from the Ecology,
                 Habitat and Biology sections and the material-examined lines, with place
                 names removed first

Usage:
  python scripts/mine_plazi_treatments.py --species-csv collembola_species_traits_v4.csv \\
      --out results/plazi_treatment_traits.csv
  python scripts/mine_plazi_treatments.py --species "Neanura moldavica" "Arrhopalites caecus"
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import trait_extraction_v5 as tx  # noqa: E402

SEARCH_URL = "https://biodiversitypmc.sibils.org/api/search"

_HEADINGS = (r"Type material|Type locality|Material examined|Other material|Examined material|"
             r"Additional material|Material|Diagnosis|Description|Redescription|Distribution|"
             r"Ecology|Habitat|Biology|Remarks|Etymology|Discussion|Comments|Notes|Affinities")
SECTION = re.compile(rf"(?:^|(?<=\n)|(?<=\.\s))\s*({_HEADINGS})\s*(?:\([^)]{{0,40}}\))?\s*[.:—–-]", re.I)
DESCRIPTIVE = ("description", "redescription", "diagnosis")
HABITAT_SECTIONS = ("ecology", "habitat", "biology")
MATERIAL_SECTIONS = ("type material", "material examined", "other material", "examined material",
                     "additional material", "material")

# "Body length (without antennae) 1.2-1.7 mm", "Total length up to 2.6 mm", "Length of adults"
BODY = re.compile(r"\b(?:body|total|habitus)\b[^.;:\n]{0,40}?\b(?:length|size)\b"
                  r"|\blength\s+(?:of\s+)?(?:the\s+)?(?:body|adults?|specimens?|holotype|males?|females?)\b"
                  r"|\blength from labrum to anus\b|\bsize\s*[.:]", re.I)
TYPE_LOCALITY = re.compile(r"Type locality\s*[.:—–-]\s*(.{5,250}?)(?:\.\s|\n|$)", re.I | re.S)
HOLOTYPE = re.compile(r"\bHolotype\b[^\n]{0,400}", re.I)
_DATE = re.compile(r"\b\d{1,2}\s*[.\-/ ]\s*(?:[ivxIVX]{1,4}|\d{1,2}|[A-Z][a-z]{2,8})\s*[.\-/ ]\s*\d{4}\b"
                   r"|\b(?:19|20)\d{2}\b")
_SPECIMEN = re.compile(r"^\W*(?:Holotype|female|male|juvenile|adult|on slide|in alcohol|♀|♂|[,;:()\s])*", re.I)


def own_treatments(species: str, n: int = 20) -> list[dict]:
    esq = {"query": {"bool": {"must": [{"match_phrase": {"treatment_title": species}}]}}}
    r = requests.post(SEARCH_URL, params={"col": "plazi", "n": n},
                      data={"jq": json.dumps(esq)}, timeout=60)
    out = []
    for h in r.json().get("elastic_output", {}).get("hits", {}).get("hits", []):
        src = h.get("_source", {})
        title = (src.get("treatment_title") or "").strip()
        rest = title[len(species):] if title.lower().startswith(species.lower()) else None
        # the species itself, not a subspecies or another species whose title cites it
        if rest is None or re.match(r"\s*(?:subsp\.|ssp\.|var\.|[a-z]{3,}\b)", rest):
            continue
        out.append({"docid": h.get("_id"), "title": title, "text": src.get("text") or ""})
    return out


def sections(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    marks = list(SECTION.finditer(text))
    out["_head"] = text[:marks[0].start()] if marks else text
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out[m.group(1).lower()] = out.get(m.group(1).lower(), "") + " " + text[m.end():end]
    return out


_MEASURE = re.compile(r"(\d+(?:[.,]\d+)?)(?:\s*(?:[–\-‒]|to)\s*(\d+(?:[.,]\d+)?))?\s*(mm|µm|μm)\b")


def _num(x: str, unit: str) -> float:
    # "1,184 µm" is 1184 µm; "1,2 mm" is 1.2 mm
    if "," in x:
        x = x.replace(",", "") if unit != "mm" and re.fullmatch(r"\d{1,3},\d{3}", x) else x.replace(",", ".")
    v = float(x)
    return v / 1000 if unit != "mm" else v


def first_measure(snippet: str) -> str:
    """The first length after the body-length words: later ones are averages or parts."""
    m = _MEASURE.search(snippet)
    if not m:
        return ""
    lo = _num(m.group(1), m.group(3))
    hi = _num(m.group(2), m.group(3)) if m.group(2) else None
    fmt = lambda v: f"{v:.3f}".rstrip("0").rstrip(".")
    return f"{fmt(lo)}-{fmt(hi)}" if hi else fmt(lo)


def body_size(secs: dict[str, str], species: str) -> tuple[str, str]:
    """From the descriptive sections; else, flagged, from anywhere in the treatment (some
    give "Total length, 0.8-1.0 mm" under no heading this recognises)."""
    whole = " ".join(v for k, v in secs.items())
    for name in DESCRIPTIVE + ("_whole",):
        body = whole if name == "_whole" else secs.get(name, "")
        for m in BODY.finditer(body):
            snippet = body[m.start():m.start() + 180]
            # the measurement must come before the next sentence about something else
            snippet = snippet.split("\n")[0]
            end = re.search(r"(?:mm|µm|μm)\s*[.;]", snippet)
            if end:
                snippet = snippet[:end.end() - 1]
            if re.search(r"\b(?:juvenile|larva|instar|egg)s?\b", snippet, re.I):
                continue
            mm = first_measure(snippet) if tx.extract_body_size(snippet, species)["range_mm"] else ""
            if mm:
                return mm, ("[outside a description section] " if name == "_whole" else "") + snippet.strip()[:160]
    return "", ""


def type_locality(text: str) -> tuple[str, str]:
    m = TYPE_LOCALITY.search(text)
    if m:
        return " ".join(m.group(1).split())[:200], "type locality section"
    m = HOLOTYPE.search(text)
    if m:
        line = _SPECIMEN.sub("", m.group(0)[len("Holotype"):])
        line = re.sub(r"^[^,]{0,60}\b(?:No\.|slide|reg\.?|coll\.)[^,]*,\s*", "", line)  # "(slide No. 14-11),"
        cut = _DATE.search(line)
        loc = line[:cut.start()] if cut else line.split(";")[0]
        loc = loc.strip(" ,;:.-–")
        if len(loc) >= 5:
            return " ".join(loc.split())[:200], "holotype line"
    return "", ""


def habitat(secs: dict[str, str], species: str) -> tuple[list[str], list[str], str]:
    parts = [secs.get(n, "") for n in HABITAT_SECTIONS]
    parts += [secs.get(n, "") for n in MATERIAL_SECTIONS]
    text = " ".join(p for p in parts if p.strip())
    macro, micro, ev = Counter(), Counter(), []
    for seg in re.split(r"[;\n]|(?<=\.)\s", text):
        cleaned = tx.strip_negations(tx.strip_geography(seg, species))
        ma, mi = tx._macro_in(cleaned), tx._micro_in(cleaned)
        if ma or mi:
            macro.update(ma)
            micro.update(mi)
            if len(ev) < 3:
                ev.append(" ".join(seg.split())[:120])
    return ([h for h, _ in macro.most_common()], [h for h, _ in micro.most_common()], " | ".join(ev))


def mine(species: str) -> dict:
    rec = {"species": species, "plazi_treatments": "", "plazi_body_size_mm": "",
           "plazi_body_size_evidence": "", "plazi_type_locality": "", "plazi_type_locality_source": "",
           "plazi_habitat_eunis": "", "plazi_microhabitat": "", "plazi_habitat_evidence": ""}
    try:
        treatments = own_treatments(species)
    except Exception as exc:
        rec["error"] = str(exc)
        return rec
    rec["plazi_treatments"] = "|".join(t["docid"] for t in treatments)
    macro, micro, evs = [], [], []
    for t in treatments:
        secs = sections(t["text"])
        if not rec["plazi_body_size_mm"]:
            rec["plazi_body_size_mm"], rec["plazi_body_size_evidence"] = body_size(secs, species)
        if not rec["plazi_type_locality"]:
            rec["plazi_type_locality"], rec["plazi_type_locality_source"] = type_locality(t["text"])
        ma, mi, ev = habitat(secs, species)
        macro += [h for h in ma if h not in macro]
        micro += [h for h in mi if h not in micro]
        if ev:
            evs.append(ev)
    rec["plazi_habitat_eunis"] = "|".join(macro)
    rec["plazi_microhabitat"] = "|".join(micro)
    rec["plazi_habitat_evidence"] = " || ".join(evs)[:400]
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--species", nargs="*")
    ap.add_argument("--species-csv", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--delay", type=float, default=0.5)
    args = ap.parse_args()
    names = list(args.species or [])
    if args.species_csv:
        names += [r["species"] for r in csv.DictReader(open(args.species_csv, encoding="utf-8"))]
    rows = []
    for i, sp in enumerate(names, 1):
        rows.append(mine(sp))
        if not args.out:
            print(json.dumps(rows[-1], ensure_ascii=False, indent=1))
        elif i % 25 == 0:
            print(f"  {i}/{len(names)}", flush=True)
        time.sleep(args.delay)
    if args.out:
        fields = list(dict.fromkeys(k for r in rows for k in r))
        with open(args.out, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
        n = lambda k: sum(1 for r in rows if r.get(k))
        print(f"{len(rows)} species -> {args.out}: own treatment {n('plazi_treatments')}, body size "
              f"{n('plazi_body_size_mm')}, type locality {n('plazi_type_locality')}, habitat "
              f"{n('plazi_habitat_eunis') or 0} (EUNIS) / {n('plazi_microhabitat')} (micro)")


if __name__ == "__main__":
    main()
