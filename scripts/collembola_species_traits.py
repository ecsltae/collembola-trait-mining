#!/usr/bin/env python3
"""
Species-level trait mining for Collembola via SIBILS QA.

For each identified species (binomial) in the BOLD dataset, this script:
  1. Resolves the NCBI Taxonomy ID (so collaborators can check the taxonomic path)
  2. Asks SIBILS QA three questions (generative for diet and habitat, extractive for size):
       - trophic guild : "What does {species} feed on?"
       - body size     : "What is the body length of {species}?"
       - habitat       : "What is the habitat of {species}?"
  3. Extracts structured values: trophic guild(s), body-size measurements, habitat terms
  4. Writes a single shareable CSV (+ per-species JSON checkpoints, resumable)

This addresses the collaborators' feedback (Montagna, Balech et al.):
  - assignment at SPECIES level, not genus
  - NCBI taxids included for taxonomic verification
  - body size and habitat trials in addition to trophic guild

Usage:
  python scripts/collembola_species_traits.py [options]
    --csv PATH          BOLD CSV (default: "collembola_Bold_180226.xlsx - collemboli2.csv")
    --api URL           SIBILS QA base URL (default: https://qa.dev.sibils.org/api)
    --output PATH       master output CSV (default: results/collembola_species_traits.csv)
    --checkpoint-dir D  per-species JSON dir (default: results/species_checkpoints)
    --limit N           only process the first N species (for a quick trial)
    --delay SECS        pause between species (default: 0.4)
"""

import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path
from typing import Optional

import requests

sys.path.insert(0, str(Path(__file__).parent))
import trait_extraction_v5 as tx  # noqa: E402  (answer selection, D10.3 P18/P22)


# ---------------------------------------------------------------------------
# Trophic guild keyword scheme (Potapov et al. 2022) — same as the genus run
# ---------------------------------------------------------------------------

GUILD_KEYWORDS = {
    "fungivore":   ["fung", "hyphae", "hypha", "mycelium", "mycorrhiz", "spore", "yeast",
                    "mold", "mould", "mushroom", "oomycete", "ergosterol", "mycophag"],
    "bacterivore": ["bacteri", "microorganism", "microbe", "microbial community",
                    "prokaryote", "archaea"],
    "algivore":    ["alga", "algae", "diatom", "cyanobacteri", "microalga", "biofilm"],
    "herbivore":   ["plant root", "root hair", "pollen", "seed", "moss", "lichen",
                    "liverwort", "bryophyte", "plant tissue", "vascular plant"],
    "predator":    ["prey", "predat", "hunt", "capture", "nematode", "rotifer",
                    "protozoa", "tardigrade", "enchytraeid"],
    "detritivore": ["detritus", "decompos", "organic matter", "litter", "humus",
                    "soil organic", "carrion", "dead plant", "dead wood", "decaying"],
    "omnivore":    ["omnivore", "generalist", "opportunistic", "mixed diet",
                    "multiple food source", "various food"],
}
_GUILD_PAT = {g: [re.compile(k, re.I) for k in ks] for g, ks in GUILD_KEYWORDS.items()}


def infer_guilds(texts: list[str]) -> list[str]:
    combined = " ".join(t for t in texts if t).lower()
    scores = {g: sum(1 for p in pats if p.search(combined)) for g, pats in _GUILD_PAT.items()}
    matched = sorted([g for g, s in scores.items() if s > 0], key=lambda g: -scores[g])
    if not matched:
        return ["unknown"]
    if len(matched) >= 3 and "omnivore" not in matched:
        matched = ["omnivore"] + matched
    return matched


# ---------------------------------------------------------------------------
# Body-size extraction
# ---------------------------------------------------------------------------

_SIZE_RE = re.compile(
    r'(\d+(?:[.,]\d+)?)\s*(?:(?:[-–—]|to)\s*(\d+(?:[.,]\d+)?)\s*)?'
    r'(mm|millimet(?:er|re)s?|µm|μm|um|microns?|micromet(?:er|re)s?)\b',
    re.I,
)

def _to_mm(value: float, unit: str) -> float:
    unit = unit.lower()
    if unit.startswith(("µ", "μ", "u", "micron", "micromet")):
        return value / 1000.0
    return value  # mm / millimetre

def extract_body_size(text: str) -> dict:
    """Return {'measurements_mm': [floats], 'range_mm': 'a-b' or 'a', 'raw': [...]}. """
    if not text:
        return {"measurements_mm": [], "range_mm": "", "raw": []}
    vals, raw = [], []
    for m in _SIZE_RE.finditer(text):
        lo = float(m.group(1).replace(",", "."))
        unit = m.group(3)
        vals.append(_to_mm(lo, unit))
        if m.group(2):
            hi = float(m.group(2).replace(",", "."))
            vals.append(_to_mm(hi, unit))
        raw.append(m.group(0).strip())
    # keep biologically plausible springtail sizes (0.1–15 mm) to filter noise
    plaus = [v for v in vals if 0.1 <= v <= 15.0]
    rng = ""
    if plaus:
        lo, hi = min(plaus), max(plaus)
        rng = f"{lo:g}" if lo == hi else f"{lo:g}-{hi:g}"
    return {"measurements_mm": [round(v, 3) for v in plaus], "range_mm": rng, "raw": raw}


# ---------------------------------------------------------------------------
# Habitat extraction
# ---------------------------------------------------------------------------

HABITAT_KEYWORDS = {
    "soil":            ["soil", "edaphic", "subterranean", "underground", "belowground"],
    "leaf_litter":     ["leaf litter", "litter", "humus", "decaying leaves", "leaf-litter"],
    "moss_lichen":     ["moss", "bryophyte", "lichen", "liverwort"],
    "cave":            ["cave", "cavern", "troglo", "hypogean", "subterranea"],
    "forest_wood":     ["forest", "woodland", "tree trunk", "bark", "canopy", "deadwood", "dead wood", "alder", "coniferous"],
    "grassland":       ["grassland", "meadow", "pasture", "field", "steppe"],
    "freshwater":      ["freshwater", "stream", "pond", "lake", "riparian", "aquatic", "water surface", "wetland", "bog", "fen"],
    "marine_coastal":  ["marine", "coastal", "intertidal", "tidal", "seashore", "beach", "shore",
                        "littoral", "seaweed", "supralittoral", "rockpool", "salt marsh", "saltmarsh",
                        "estuar", "mudflat", "mud surface", "mud flat", "sea "],
    "alpine_glacier":  ["alpine", "glacier", "glacial", "snow", "nival", "high altitude", "high-altitude", "mountain", "subnival"],
    "agricultural":    ["agricultural", "crop", "cultivated", "greenhouse", "arable", "orchard", "vineyard"],
    "synanthropic":    ["compost", "garden", "urban", "domestic", "manure", "dung"],
    "sandy_dune":      ["sand", "dune", "silt"],
}
_HAB_PAT = {h: [re.compile(re.escape(k), re.I) for k in ks] for h, ks in HABITAT_KEYWORDS.items()}

def extract_habitat(text: str) -> list[str]:
    if not text:
        return []
    scores = {h: sum(1 for p in pats if p.search(text)) for h, pats in _HAB_PAT.items()}
    return sorted([h for h, s in scores.items() if s > 0], key=lambda h: -scores[h])


# ---------------------------------------------------------------------------
# NCBI taxid resolution (cached)
# ---------------------------------------------------------------------------

def resolve_taxid(name: str, cache: dict, delay: float = 0.34) -> dict:
    """Resolve an NCBI Taxonomy ID, verified; falls back to the genus, also verified.

    Searches on the exact scientific name and accepts a hit only if NCBI returns that same
    name in the springtails division. The earlier version took the first id from a bare
    search; for a species absent from NCBI, NCBI matches individual words instead, so
    "Halisotoma arenicola" came back as the lugworm genus Arenicola and was recorded as a
    species-level match. See scripts/resolve_taxids.py for the batch re-resolution.
    Returns {'taxid': str, 'matched_rank': 'species'|'genus'|'', 'matched_name': str}."""
    if name in cache:
        return cache[name]
    eutils = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    result = {"taxid": "", "matched_rank": "", "matched_name": ""}
    for query, rank in [(name, "species"), (name.split()[0], "genus")]:
        try:
            r = requests.get(f"{eutils}/esearch.fcgi", timeout=15, params={
                "db": "taxonomy", "term": f'"{query}"[Scientific Name]', "retmode": "json"})
            ids = r.json().get("esearchresult", {}).get("idlist", [])
            time.sleep(delay)  # NCBI: <=3 req/s without an API key
            if not ids:
                continue
            s = requests.get(f"{eutils}/esummary.fcgi", timeout=15, params={
                "db": "taxonomy", "id": ",".join(ids), "retmode": "json"}).json()["result"]
            time.sleep(delay)
            for tid in s.get("uids", []):
                rec = s[tid]
                if rec.get("scientificname", "").lower() == query.lower() \
                        and rec.get("division") == "springtails":
                    result = {"taxid": tid, "matched_rank": rank,
                              "matched_name": rec["scientificname"]}
                    break
            if result["taxid"]:
                break
        except Exception as exc:
            print(f"  [WARN] NCBI taxid lookup failed for '{query}': {exc}", file=sys.stderr)
    cache[name] = result
    return result


# ---------------------------------------------------------------------------
# Retrieval + QA — species-specific, phrase-matched
#
# The binomial is required as an adjacent PHRASE (must-clause) so retrieval can
# never match a different organism that merely shares the specific epithet
# (e.g. "polaris" -> the stonefly Arcynopteryx polaris). Trait-relevant terms
# are added as a should-clause so, among the right-organism documents, the ones
# describing the trait rank first. QA then runs on exactly those documents via
# doc_refs (retrieval is skipped). If no document mentions the full binomial,
# the trait is left blank — no information from a different taxon is assigned.
# ---------------------------------------------------------------------------

SEARCH_URL = "https://biodiversitypmc.sibils.org/api/search"

TRAIT_TERMS = {
    "trophic": "feed diet food prey feeding fungi bacteria algae detritus",
    "size":    "body length size mm millimetre measurement",
    "habitat": "habitat soil litter moss cave forest inhabits found lives",
}
# PMC is searched in the full text too (D10.3 action P20): a species is often named only in
# the body of a paper, and with title/abstract/keywords alone the gold diet document reached
# the reader for 40 % of species questions. The boosts keep a paper about the species ahead
# of one that only lists it.
COL_FIELDS = {
    "medline": ["title", "abstract", "keywords"],
    "pmc":     ["title^3", "abstract^2", "keywords^2", "full_text"],
    "plazi":   ["treatment_title", "text", "title"],
}
# Reader per trait (D10.3 action P22). On the pipeline's documents the extractive reader
# found the body size with 100 % precision and 62 % recall, against 38 % for the stored
# generative answer; for diet and habitat the generative reader is better.
QA_MODE = {"trophic": "generative", "size": "extractive", "habitat": "generative",
           # D10.3 P24: the diet read again by the extractive reader on the same documents;
           # a guild is stored only when both readers name it (rebuild_traits_v5).
           "trophic_ext": "extractive"}
# Extractive spans below this score are not read as a body size. On the 60 D10.3 gold
# treatments every correct size scored >= 0.0115 with the November reader; the wrong span
# kept without it scored 0.0008, and the one size read from a treatment that states none,
# 0.001.
MIN_SIZE_SCORE = 0.005
# A size given for a juvenile, an egg or an instar is not the species' body size. The span
# alone ("1.0 mm") cannot tell; the words just before it can ("a juvenile individual on
# the left (1.0 mm in length", Folsomia candida, dev audit 2026-12-01).
LIFE_STAGE = re.compile(
    r"\b(?:juveniles?|sub-?adults?|larva[el]?|instars?|hatchlings?|newly hatched|eggs?|neonates?)\b",
    re.I)


def phrase_search_ids(binomial: str, trait_key: str, n: int = 6) -> list[str]:
    """Return document IDs that contain the full binomial as a phrase, ranked by
    trait relevance, across Medline + PMC + Plazi."""
    ids: list[str] = []
    for col, fields in COL_FIELDS.items():
        esq = {"query": {"bool": {
            "must":   [{"multi_match": {"query": binomial, "type": "phrase", "fields": fields}}],
            "should": [{"multi_match": {"query": TRAIT_TERMS[trait_key.split("_")[0]], "fields": fields}}],
        }}}
        try:
            r = requests.post(SEARCH_URL, params={"col": col, "n": n},
                              data={"jq": json.dumps(esq)}, timeout=30)
            for h in r.json().get("elastic_output", {}).get("hits", {}).get("hits", []):
                if h.get("_id"):
                    ids.append(h["_id"])
        except Exception as exc:
            print(f"  [WARN] phrase search failed ({col}): {exc}", file=sys.stderr)
    return list(dict.fromkeys(ids))  # dedup, preserve order


def collection_answers(data: dict) -> list[dict]:
    """Every answer of every collection, in the order the service returned them."""
    out = []
    for cr in data.get("collection_results") or []:
        for i, a in enumerate(cr.get("answers") or []):
            if not a.get("answer"):
                continue
            doc0 = (a.get("docs") or [{}])[0]
            text, ss = doc0.get("doc_text") or "", doc0.get("snippet_start")
            out.append({
                "collection": cr.get("collection") or "",
                "rank_in_collection": i,
                "answer": a["answer"],
                "score": a.get("answer_score"),
                # extractive only: the words just before the span, and the taxa the passage
                # names before it, for the life-stage, body-part and subject checks
                "context_before": text[max(0, ss - 120):ss] if isinstance(ss, int) else "",
                **dict(zip(("passage_head", "before_span"),
                           span_context(doc0.get("passage") or "", text, ss))),
                "docids": [f"{d['docid']}({d.get('doc_source', '')})"
                           for d in a.get("docs") or [] if d.get("docid")],
            })
    return out


# A part's measurement is not the body's: "Head. Length/width: 0.22 mm/0.19 mm".
_BODY = re.compile(r"\bbody\b|\btotal length|\blength of (?:males|females|adults?|specimens)"
                   r"|\bholotype|\bparatypes?|\bsize\b", re.I)
_PART = re.compile(r"\b(?:head|antenna\w*|ant\.|furca|dens|mucro\w*|claws?|ungu\w*|tibiotars\w*|"
                   r"setae?|sensill\w*|legs?|eyes?|ocell\w*|postantennal|PAO|tooth|teeth|"
                   r"segments?|abd\.|th\.|tenaculum|ventral tube|spines?|chaet\w*)\b", re.I)


def about_a_body_part(cand: dict) -> bool:
    near = cand.get("context_before", "")[-60:]
    return not _BODY.search(near) and bool(_PART.search(near))


# Whose size is it? Phrase search returns every document that mentions the species, and
# most of them describe another one: a treatment of Australonura wellingtonia that cites
# Bilobella braunerae in its diagnosis gave B. braunerae (and two other species) its
# "2.63-3.44 mm". Of 15 random sizes stored by the 1 December dev run, 10 belonged to
# another species, 1 was a head length, 3 were right and 1 could not be told. So:
#   a passage that opens with a treatment title (binomial, then an author or "sp. nov.")
#     is about that species: keep the size only if it is the target;
#   otherwise, a species described as new before the span ("X y sp. nov.") is the subject:
#     keep the size only if it is the target, whatever congeners its diagnosis compares;
#   otherwise the target must be named in the 4,000 characters before the span, with no
#     other taxon of a known genus (or abbreviated binomial) named after it.
_TITLE = re.compile(r"^\W*([A-Z][a-z]+)\s+([a-z]{3,})\b(?=[\s,.;]*(?:[A-Z(\u00C0-\u017F]|sp\.|n\.|nov|var\.|ssp\.|subsp\.|$))")
_MENTION = re.compile(r"\b([A-Z][a-z]{2,})\s+([a-z]{3,})\b|\b([A-Z])\.\s?([a-z]{3,})\b")
SUBJECT_WINDOW = 4000
_DESCRIBED = re.compile(r"\b([A-Z][a-z]+|[A-Z]\.)\s*([a-z]{3,})\s*,?\s*"
                        r"(?:sp\.?\s*nov|n\.\s*sp\b|sp\.\s*n\b|gen\.\s*(?:et|&)\s*sp\.\s*nov)")
_KNOWN_GENERA: Optional[set] = None


def known_genera() -> set:
    global _KNOWN_GENERA
    if _KNOWN_GENERA is None:
        path = Path(__file__).resolve().parent.parent / "collembola_species_traits_v4.csv"
        try:
            _KNOWN_GENERA = {r["genus"] for r in csv.DictReader(open(path, encoding="utf-8"))}
        except OSError:
            _KNOWN_GENERA = set()
    return _KNOWN_GENERA


def span_context(passage: str, doc_text: str, snippet_start) -> tuple[str, str]:
    """(start of the passage, the SUBJECT_WINDOW characters before the span)."""
    if not passage or not doc_text or not isinstance(snippet_start, int):
        return "", ""
    at = passage.find(doc_text.strip()[:200])
    if at < 0:
        return passage[:120], ""
    span = at + snippet_start
    return passage[:120], passage[max(0, span - SUBJECT_WINDOW):span]


def _is_target(genus: str, epithet: str, species: str) -> bool:
    g, e = species.split(" ", 1)
    return epithet == e and (genus == g or genus.rstrip(".") == g[0])


def about_another_taxon(cand: dict, species: str) -> bool:
    m = _TITLE.match(cand.get("passage_head") or "")
    if m:
        return not _is_target(m.group(1), m.group(2), species)
    before = cand.get("before_span") or ""
    described = list(_DESCRIBED.finditer(before))
    if described:
        return not _is_target(described[-1].group(1), described[-1].group(2), species)
    g, e = species.split(" ", 1)
    hits = list(re.finditer(rf"\b(?:{re.escape(g)}|{re.escape(g[0])}\.)\s*{re.escape(e)}\b", before))
    if not hits:
        return True                       # the target is not named near the value
    genera = known_genera() | {g}
    for mm in _MENTION.finditer(before[hits[-1].end():]):
        mg, me = (mm.group(1), mm.group(2)) if mm.group(1) else (mm.group(3) + ".", mm.group(4))
        if (mg.endswith(".") or mg in genera) and not _is_target(mg, me, species):
            return True
    return False


def about_a_life_stage(cand: dict) -> bool:
    """The span's value is given for a juvenile, egg or instar: the clause right before the
    span, or the span's own words before its first number, name one. Only that clause: a
    "1 juvenile" in the material-examined line above "Body length:" says nothing."""
    clause = re.split(r"[.\n:;]", cand.get("context_before", ""))[-1]
    lead = re.split(r"\d", cand["answer"], maxsplit=1)[0]
    return bool(LIFE_STAGE.search(clause + " " + lead))


def choose_answer(trait_key: str, cands: list[dict], species: str) -> Optional[dict]:
    """The answer the trait is read from (D10.3 actions P18 and P22).

    v4 kept the first non-empty answer in collection order, so a Medline "not stated"
    displaced the value a Plazi treatment gave. Now:
      size (extractive)    the highest-scoring span from which a body size can be read.
                           The top span of a collection is often a seta formula
                           ("3,2,1,1,1") or a locality.
      diet, habitat        the first collection's answer that does not deny the trait,
                           else the first answer.
    Simulated on the D10.3 pipeline runs: stored value correct 48 -> 81 of 122 traits,
    species diets 40 -> 44 of 81, false values on undocumented traits 0 -> 1 of 60.
    """
    if not cands:
        return None
    if trait_key == "trophic_ext":
        # every span is kept in the checkpoint; the agreement is computed on rebuild
        labelled = [c for c in cands if (c["score"] or 0.0) >= MIN_SIZE_SCORE
                    and tx._guilds_in(c["answer"])]
        return max(labelled, key=lambda c: c["score"] or 0.0) if labelled else None
    if trait_key == "size":
        sized = [c for c in cands if (c["score"] or 0.0) >= MIN_SIZE_SCORE
                 and not about_a_life_stage(c) and not about_a_body_part(c)
                 and not about_another_taxon(c, species)
                 and tx.extract_body_size(c["answer"], species)["range_mm"]]
        return max(sized, key=lambda c: c["score"] or 0.0) if sized else None
    tops = [c for c in cands if c["rank_in_collection"] == 0]
    for c in tops:
        if not tx.answer_denies(c["answer"], scope_aware=(trait_key == "trophic")):
            return c
    return tops[0] if tops else cands[0]


def query_qa_docrefs(question: str, ids: list[str], api_url: str, trait_key: str = "trophic",
                     species: str = "", timeout: int = 150) -> dict:
    """Run QA on exactly the given document IDs (skips retrieval)."""
    if not ids:
        return {"answer": "", "source_docids": "", "n_docs": 0, "n_ontarget": 0,
                "mode": QA_MODE[trait_key], "answers_by_collection": []}
    mode = QA_MODE[trait_key]
    try:
        resp = requests.post(f"{api_url.rstrip('/')}/qa", timeout=timeout,
                             json={"question": question, "mode": mode, "doc_refs": ids})
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        print(f"  [ERROR] QA failed: {question!r}: {exc}", file=sys.stderr)
        return {"answer": "", "source_docids": "", "n_docs": 0, "n_ontarget": len(ids),
                "mode": mode, "answers_by_collection": [], "error": str(exc)}

    cands = collection_answers(data)
    best = choose_answer(trait_key, cands, species)
    docids = [d for c in cands for d in c["docids"]]
    return {"answer": best["answer"] if best else "",
            "answer_collection": best["collection"] if best else "",
            "answer_score": best["score"] if best else None,
            "source_docids": "|".join(dict.fromkeys(docids)),
            "n_docs": data.get("ndocs_retrieved") or 0, "n_ontarget": len(ids),
            "mode": mode, "answers_by_collection": cands,
            "error": data.get("error") or ""}


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_species(csv_path: str) -> list[dict]:
    """Unique identified binomials from BOLD (excludes 'Genus sp.' / NA)."""
    seen, out = set(), []
    with open(csv_path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            sp = (r.get("species") or "").strip()
            if sp and sp not in seen and not sp.endswith(" sp.") and sp != "NA":
                seen.add(sp)
                out.append({"species": sp, "genus": (r.get("genus") or "").strip(),
                            "family": (r.get("family") or "").strip()})
    return sorted(out, key=lambda x: x["species"])


def clean_answer(ans: str, cap: int = 400) -> str:
    if not ans:
        return ""
    t = re.sub(r'^(Based on|According to) the (provided )?documents,?\s*', '', ans.strip(), flags=re.I)
    t = re.sub(r'\s+', ' ', t).replace('|', '/')
    return (t[:cap].rsplit(' ', 1)[0] + '…') if len(t) > cap else t


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description="Species-level Collembola trait mining via SIBILS QA")
    ap.add_argument("--csv", default="data/bold_collembola_180226.csv")
    ap.add_argument("--api", default="https://qa.dev.sibils.org/api")
    ap.add_argument("--output", default="results/collembola_species_traits.csv")
    ap.add_argument("--checkpoint-dir", default="results/checkpoints_species_v3")
    ap.add_argument("--taxid-cache", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--delay", type=float, default=0.4)
    ap.add_argument("--traits", default="trophic,size,habitat",
                    help="traits to ask; the others are left as they are in the checkpoint")
    ap.add_argument("--redo", default="",
                    help="traits to ask again even when the checkpoint already has them")
    args = ap.parse_args()

    ckpt_dir = Path(args.checkpoint_dir)
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)

    taxid_cache_path = Path(args.taxid_cache) if args.taxid_cache else ckpt_dir / "_taxid_cache.json"
    taxid_cache = {}
    if taxid_cache_path.exists():
        taxid_cache = json.loads(taxid_cache_path.read_text())

    species = load_species(args.csv)
    if args.limit:
        species = species[:args.limit]
    print(f"Loaded {len(species)} identified species.\n")

    QUESTIONS = {
        "trophic": "What does {sp} feed on?",
        "trophic_ext": "What does {sp} feed on?",
        "size":    "What is the body length of {sp}?",
        "habitat": "What is the habitat of {sp}?",
    }

    wanted = [k for k in args.traits.split(",") if k]
    redo = {k for k in args.redo.split(",") if k}
    try:   # which service answered, kept with every trait it answers
        health = requests.get(f"{args.api.rstrip('/')}/health", timeout=20).json()
        service = {"api": args.api, "commit": (health.get("commit") or "")[:7],
                   "generative_model": (health.get("config") or {}).get("generative_model", "")}
    except Exception:
        service = {"api": args.api}
    print(f"Service: {service}\n")

    for i, entry in enumerate(species, 1):
        sp = entry["species"]
        ckpt = ckpt_dir / (sp.replace(" ", "_").replace("/", "_") + ".json")
        rec = json.loads(ckpt.read_text()) if ckpt.exists() else dict(entry)
        todo = [k for k in wanted
                if k in redo or not rec.get(k) or rec[k].get("error")]
        if not todo:
            print(f"  [{i:3d}/{len(species)}] {sp} — checkpoint")
            continue

        print(f"  [{i:3d}/{len(species)}] {sp} {','.join(todo)} ...", end="", flush=True)
        if "taxid_info" not in rec:
            rec["taxid_info"] = resolve_taxid(sp, taxid_cache)
            taxid_cache_path.write_text(json.dumps(taxid_cache))
        for key in todo:
            ids = phrase_search_ids(sp, key)
            rec[key] = query_qa_docrefs(QUESTIONS[key].format(sp=sp), ids, args.api, key, sp)
            rec[key]["service"] = service
            ckpt.write_text(json.dumps(rec))     # after every trait: a crash loses one call
            time.sleep(args.delay)
        ont = "/".join(str(rec[k]["n_ontarget"]) for k in todo)
        errs = [k for k in todo if rec[k].get("error")]
        print(f" done (docs {ont}{', ERROR ' + ','.join(errs) if errs else ''})")

    # ---- assemble master CSV from checkpoints ----
    print("\nAssembling master CSV ...")
    fields = [
        "species", "genus", "family", "ncbi_taxid", "taxid_matched_rank",
        "trophic_guilds", "trophic_guild_primary", "trophic_qa_answer",
        "trophic_n_docs", "trophic_sources",
        "body_size_range_mm", "body_size_measurements_mm", "body_size_qa_answer",
        "body_size_n_docs", "body_size_sources",
        "habitat_categories", "habitat_qa_answer",
        "habitat_n_docs", "habitat_sources",
    ]
    n_tg = n_size = n_hab = 0
    with open(args.output, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for entry in species:
            sp = entry["species"]
            ckpt = ckpt_dir / (sp.replace(" ", "_").replace("/", "_") + ".json")
            if not ckpt.exists():
                continue
            rec = json.loads(ckpt.read_text())
            for k in QUESTIONS:   # a trait not asked yet (--traits) is written empty
                rec.setdefault(k, {"answer": "", "source_docids": "", "n_ontarget": 0})
            tg_texts = [rec["trophic"]["answer"]]
            guilds = infer_guilds(tg_texts)
            size = extract_body_size(rec["size"]["answer"])
            hab = extract_habitat(rec["habitat"]["answer"])
            if guilds != ["unknown"]:
                n_tg += 1
            if size["range_mm"]:
                n_size += 1
            if hab:
                n_hab += 1
            w.writerow({
                "species": sp, "genus": entry["genus"], "family": entry["family"],
                "ncbi_taxid": rec["taxid_info"]["taxid"],
                "taxid_matched_rank": rec["taxid_info"]["matched_rank"],
                "trophic_guilds": "|".join(guilds),
                "trophic_guild_primary": guilds[0],
                "trophic_qa_answer": clean_answer(rec["trophic"]["answer"]),
                "trophic_n_docs": rec["trophic"].get("n_ontarget", 0),
                "trophic_sources": rec["trophic"]["source_docids"],
                "body_size_range_mm": size["range_mm"],
                "body_size_measurements_mm": "|".join(str(v) for v in size["measurements_mm"]),
                "body_size_qa_answer": clean_answer(rec["size"]["answer"]),
                "body_size_n_docs": rec["size"].get("n_ontarget", 0),
                "body_size_sources": rec["size"]["source_docids"],
                "habitat_categories": "|".join(hab),
                "habitat_qa_answer": clean_answer(rec["habitat"]["answer"]),
                "habitat_n_docs": rec["habitat"].get("n_ontarget", 0),
                "habitat_sources": rec["habitat"]["source_docids"],
            })

    done = sum(1 for e in species
               if (ckpt_dir / (e["species"].replace(" ", "_").replace("/", "_") + ".json")).exists())
    print(f"\nDone. {done}/{len(species)} species processed → {args.output}")
    print(f"  trophic guild assigned : {n_tg}")
    print(f"  body size extracted    : {n_size}")
    print(f"  habitat inferred       : {n_hab}")
    with_taxid = sum(1 for s in species if taxid_cache.get(s['species'], {}).get('taxid'))
    print(f"  NCBI taxid resolved    : {with_taxid}")


if __name__ == "__main__":
    main()
