#!/usr/bin/env python3
"""
Collembola trophic guild extraction via BioMoQA-RAG + MetaP classifier.

For each of the 102 Collembola genera in the BOLD CSV:
  1. Query BioMoQA-RAG: "What does {genus} feed on?" (generative, all collections)
  2. Send cited passages through MetaP biotic interaction classifier
  3. Map free-text answers + feeding sentences to standard trophic guilds
  4. Optionally query BiotXplorer community check for literature interaction scores
  5. Write genus-level and species-level output CSVs

Usage:
  python scripts/collembola_trophic_batch.py [options]

  --csv PATH           BOLD CSV path (default: "collembola_Bold_180226.xlsx - collemboli2.csv")
  --api URL            BioMoQA-RAG base URL (default: https://qa.dev.sibils.org/api)
  --classifier URL     MetaP classifier URL (default: http://localhost:8001)
  --output PATH        Genus-level output CSV (default: results/collembola_trophic_guilds.csv)
  --species-output P   Species-level output CSV (default: results/collembola_species_guilds.csv)
  --checkpoint-dir D   Per-genus JSON checkpoint dir (default: results/checkpoints/)
  --skip-classifier    Skip MetaP classification (if port 8001 not running)
  --biotxplorer        Enable BiotXplorer community check (port 8010, slow ~10 min)
  --delay SECS         Delay between QA calls (default: 0.3)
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


# ---------------------------------------------------------------------------
# Trophic guild keyword mapping
# Based on Potapov et al. 2022 (Soil Biol. Biochem.) guild scheme for Collembola:
#   fungivore, bacterivore, herbivore/algivore, predator, detritivore, omnivore
# ---------------------------------------------------------------------------

GUILD_KEYWORDS: dict[str, list[str]] = {
    "fungivore": [
        "fung", "hyphae", "hypha", "mycelium", "mycorrhiz", "spore", "yeast",
        "mold", "mould", "mushroom", "oomycete", "ergosterol",
    ],
    "bacterivore": [
        "bacteri", "microorganism", "microbe", "microbial community",
        "prokaryote", "archaea",
    ],
    "algivore": [
        "alga", "algae", "diatom", "cyanobacteri", "microalga", "biofilm",
        "green alga", "lichen photobiont",
    ],
    "herbivore": [
        "plant root", "root hair", "pollen", "seed", "leaf litter fungi",
        "moss", "lichen", "liverwort", "bryophyte", "epiphyte",
        "plant tissue", "vascular plant",
    ],
    # "collembola", "mite" and "arthropod" removed (D10.3 action P16): an answer about a
    # springtail genus names springtails and mites constantly without any of them being food,
    # and that alone added an unstated predator guild to 5 of 21 genus answers.
    "predator": [
        "prey", "predat", "hunt", "capture", "nematode", "protozoa", "tardigrade",
        "enchytraeid", "parasite",
    ],
    "detritivore": [
        "detritus", "decompos", "organic matter", "litter", "humus",
        "soil organic", "carrion", "dead plant", "dead wood",
    ],
    "omnivore": [
        "omnivore", "generalist", "opportunistic", "various food",
        "mixed diet", "multiple food source",
    ],
}

# Confidence: how many keyword hits before assigning a guild (≥1 hit assigns it)
_COMPILED: dict[str, list[re.Pattern]] = {
    guild: [re.compile(kw, re.IGNORECASE) for kw in kws]
    for guild, kws in GUILD_KEYWORDS.items()
}

def infer_guilds(texts: list[str], genus: str = "") -> list[str]:
    """
    Score each guild against a list of text fragments, sentence by sentence.

    Sentences saying the diet is not stated are skipped, and a sentence in which the taxon is
    the prey ("preyed upon by", "a food source for spiders") cannot contribute the predator
    guild (D10.3 action P16, as the species extractor already does). Only a sentence about
    feeding counts (feeds, grazes, ingests, preys, gut content, ...): "collected from
    decomposing organic matter" or "wet moss along mountain streams" describe where the
    animals live, and gave 6 of 12 sampled genera an unstated guild (dev run, 3 Dec 2026).
    Returns guilds with ≥1 keyword hit, sorted by hit count descending.
    If nothing matches, returns ["unknown"].
    """
    from trait_extraction_v5 import GENERIC_SUBJECT, PREY_OF, _DIET_VERB, is_denial, sentences
    names_genus = (re.compile(rf"\b{re.escape(genus)}\b|\b{re.escape(genus[0])}\.\s*[a-z]{{3,}}")
                   if genus else None)
    family = re.compile(r"\b[A-Z][a-z]+(?:idae|inae|ini)\b|\b(?:family|subfamily|tribe|order|class) [A-Z][a-z]+")
    # An answer that opens by saying the genus' diet is unknown: a later sentence counts
    # only when it names one of the genus' species and says what it eats ("However, the
    # species Agrenia bidenticulata grazed on terrestrial biofilm"). Otherwise the rest of
    # such an answer is habitat ("collected among dead needles") or about other organisms.
    species_of_genus = (re.compile(rf"\b(?:{re.escape(genus)}|{re.escape(genus[0])}\.)\s*[a-z]{{3,}}\b")
                        if genus else None)
    all_sents = sentences(" ".join(t for t in texts if t))
    opens_denied = bool(all_sents) and is_denial(all_sents[0], scope_aware=True)
    scores: dict[str, int] = {g: 0 for g in GUILD_KEYWORDS}
    for sent in all_sents:
        if is_denial(sent, scope_aware=True) or not _DIET_VERB.search(sent):
            continue
        if opens_denied and species_of_genus and not species_of_genus.search(sent):
            continue
        # "most Collembola feed on fungi", "members of the family Hydrophilidae": not this genus
        if names_genus and not names_genus.search(sent) and (
                GENERIC_SUBJECT.search(sent) or family.search(sent)):
            continue
        # named only in a classification aside: "(the order to which Sminthurinus belongs)",
        # "family Hydrophilidae (which includes the subfamily Sphaeridiinae, to which
        # Sphaeridia belongs)" (a beetle genus of the same name)
        if (GENERIC_SUBJECT.search(sent) or family.search(sent)) and re.search(
                r"\bto which\b[^.]{0,60}\bbelongs?\b|\bwhich includes\b", sent):
            continue
        low = sent.lower()
        for guild, patterns in _COMPILED.items():
            if guild == "predator" and PREY_OF.search(sent):
                continue
            if any(pat.search(low) for pat in patterns):
                scores[guild] += 1
    matched = [g for g, s in scores.items() if s > 0]
    matched.sort(key=lambda g: -scores[g])
    if not matched:
        return ["unknown"]
    # Collapse omnivore: if ≥3 guilds, call it omnivore
    if len(matched) >= 3 and "omnivore" not in matched:
        matched = ["omnivore"] + matched
    return matched


# ---------------------------------------------------------------------------
# CSV loading
# ---------------------------------------------------------------------------

def load_bold_csv(csv_path: str) -> tuple[list[dict], list[dict]]:
    """
    Returns:
      genera: list of {genus, family}, deduplicated
      species: full list of rows with at least {processid, species, genus, family, ...}
    """
    seen_genera: set[str] = set()
    genera: list[dict] = []
    species_rows: list[dict] = []

    with open(csv_path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            genus = (row.get("genus") or row.get("Genus") or "").strip()
            family = (row.get("family") or row.get("Family") or "").strip()
            sp = (row.get("species") or row.get("Species") or "").strip()
            pid = (row.get("processid") or "").strip()
            if genus and genus not in seen_genera:
                seen_genera.add(genus)
                genera.append({"genus": genus, "family": family})
            if genus:
                species_rows.append({
                    "processid": pid,
                    "species": sp,
                    "genus": genus,
                    "family": family,
                })

    genera.sort(key=lambda x: x["genus"])
    return genera, species_rows


# ---------------------------------------------------------------------------
# BioMoQA-RAG query
# ---------------------------------------------------------------------------

def query_biomoqa(genus: str, api_url: str, timeout: int = 300) -> Optional[dict]:
    url = f"{api_url.rstrip('/')}/qa"
    payload = {
        "question": f"What does {genus} feed on?",
        "mode": "generative",
        "retrieval": "sparse",
    }
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            raise RuntimeError(data["error"])
        return data
    except Exception as exc:
        print(f"  [ERROR] BioMoQA-RAG query failed for {genus}: {exc}", file=sys.stderr)
        return None


def parse_biomoqa_response(data: dict, genus: str = "") -> dict:
    """The answer the genus is read from: the first collection answer, in the service's
    ranking, that gives the genus a guild; else the first that does not say the diet is not
    stated (D10.3 P18); every collection's answer is kept. A genus answer usually opens with
    "no information on the genus in general" and then states a species' diet ("A.
    bidenticulata grazed on terrestrial biofilm"), so "not denying" alone kept none."""
    from trait_extraction_v5 import answer_denies
    best_answer = ""
    best_score = -1.0
    best_collection = ""
    all_docids: list[str] = []
    all_passages: list[str] = []
    by_collection = [{"collection": c.get("collection", ""),
                      "answer": ((c.get("answers") or [{}])[0].get("answer") or "")}
                     for c in data.get("collection_results") or []]
    plain = [c for c in by_collection if c["answer"] and infer_guilds([c["answer"]], genus) != ["unknown"]]
    plain = plain or [c for c in by_collection
                      if c["answer"] and not answer_denies(c["answer"], scope_aware=True)]
    if plain:
        best_answer, best_collection, best_score = plain[0]["answer"], plain[0]["collection"], 0.0

    for col_result in data.get("collection_results") or []:
        collection = col_result.get("collection", "")
        answers = col_result.get("answers") or []
        if not answers:
            continue
        top = answers[0]
        score = top.get("answer_score") or 0.0
        answer_text = top.get("answer") or ""
        if score > best_score and answer_text:
            best_score = score
            best_answer = answer_text
            best_collection = collection
        for ans in answers:
            for doc in ans.get("docs") or []:
                docid = doc.get("docid") or ""
                if docid:
                    all_docids.append(f"{docid}({doc.get('doc_source','')})")
                text = doc.get("doc_text") or ""
                if text and text not in all_passages:
                    all_passages.append(text)

    return {
        "qa_has_answer": bool(best_answer),
        "qa_answer": best_answer,
        "qa_best_collection": best_collection,
        "qa_source_docids": "|".join(dict.fromkeys(all_docids)),
        "n_docs_retrieved": len(all_passages),
        "passages": all_passages,
        "answers_by_collection": by_collection,
    }


# ---------------------------------------------------------------------------
# Sentence splitting
# ---------------------------------------------------------------------------

_SENTENCE_SEP = re.compile(r"(?<=[.!?])\s+")

def split_sentences(text: str, min_len: int = 20) -> list[str]:
    parts = _SENTENCE_SEP.split(text.strip())
    return [p.strip() for p in parts if len(p.strip()) >= min_len]


# ---------------------------------------------------------------------------
# MetaP biotic interaction classifier
# ---------------------------------------------------------------------------

def classify_sentences(sentences: list[str], classifier_url: str, timeout: int = 30) -> list[str]:
    """Return sentences labeled biotic_interaction by MetaP."""
    if not sentences:
        return []
    url = f"{classifier_url.rstrip('/')}/predict/batch"
    payload = {"sentences": sentences}
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        return [
            sent for pred, sent in zip(data.get("predictions") or [], sentences)
            if pred.get("label") == "biotic_interaction"
        ]
    except Exception as exc:
        print(f"  [WARN] MetaP classifier error: {exc}", file=sys.stderr)
        return []


# ---------------------------------------------------------------------------
# BiotXplorer community check
# ---------------------------------------------------------------------------

def biotxplorer_check(genus_names: list[str], port: int = 8010, timeout: int = 600) -> dict[str, dict]:
    """
    POST /check to community check API. Returns {genus: {partners, max_score}}.
    Slow: BiotXplorer is rate-limited ~25 req/min.
    """
    url = f"http://localhost:{port}/check"
    payload = {"sample_id": "collembola_bold", "species": genus_names, "use_biotxplorer": True}
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        print(f"  [ERROR] BiotXplorer /check failed: {exc}", file=sys.stderr)
        return {}

    results: dict[str, dict] = {}
    for sp in data.get("species") or []:
        name = sp.get("canonical") or ""
        genus = name.split()[0] if name else ""
        if not genus:
            continue
        partners = list(sp.get("interacts_with") or [])
        scores = sp.get("biotxplorer_scores") or {}
        max_score = max(scores.values(), default=0.0) if scores else 0.0
        results[genus] = {"partners": partners, "max_score": max_score}
    return results


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Collembola trophic guild batch extraction")
    parser.add_argument("--csv", default="data/bold_collembola_180226.csv")
    parser.add_argument("--api", default="https://qa.dev.sibils.org/api")
    parser.add_argument("--classifier", default="http://localhost:8001")
    parser.add_argument("--output", default="results/collembola_trophic_guilds.csv")
    parser.add_argument("--species-output", default="results/collembola_species_guilds.csv")
    parser.add_argument("--checkpoint-dir", default="results/checkpoints_genus")
    parser.add_argument("--skip-classifier", action="store_true")
    parser.add_argument("--biotxplorer", action="store_true")
    parser.add_argument("--delay", type=float, default=0.3)
    args = parser.parse_args()

    checkpoint_dir = Path(args.checkpoint_dir)
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)

    print(f"Loading from {args.csv} ...")
    genera, species_rows = load_bold_csv(args.csv)
    print(f"  {len(genera)} unique genera, {len(species_rows)} species records.")

    # --- Phase 1: BioMoQA-RAG QA (resumable via checkpoints) ---
    print(f"\nPhase 1: BioMoQA-RAG QA ({args.api})")
    qa_results: dict[str, dict] = {}

    for i, entry in enumerate(genera, 1):
        genus = entry["genus"]
        ckpt = checkpoint_dir / f"{genus}.json"
        if ckpt.exists():
            with open(ckpt) as fh:
                qa_results[genus] = json.load(fh)
            stored = qa_results[genus].get("answers_by_collection")
            if stored:   # choose again with the current rule, without asking again
                again = parse_biomoqa_response(
                    {"collection_results": [{"collection": c["collection"], "answers": [{"answer": c["answer"]}]}
                                            for c in stored]}, genus)
                for k in ("qa_has_answer", "qa_answer", "qa_best_collection"):
                    qa_results[genus][k] = again[k]
            print(f"  [{i:3d}/{len(genera)}] {genus} — checkpoint")
            continue

        print(f"  [{i:3d}/{len(genera)}] {genus} ...", end="", flush=True)
        raw = query_biomoqa(genus, args.api)
        parsed = parse_biomoqa_response(raw, genus) if raw else {
            "qa_has_answer": False, "qa_answer": "", "qa_best_collection": "",
            "qa_source_docids": "", "n_docs_retrieved": 0, "passages": [],
        }
        qa_results[genus] = parsed
        if raw:   # a failed call is asked again on the next run, not stored as "no answer"
            with open(ckpt, "w") as fh:
                json.dump(parsed, fh)
        status = "OK" if parsed["qa_has_answer"] else "no answer"
        print(f" {status} ({parsed['n_docs_retrieved']} docs)")
        time.sleep(args.delay)

    answered = sum(1 for v in qa_results.values() if v["qa_has_answer"])
    print(f"  {answered}/{len(genera)} genera with QA answers.")

    # --- Phase 2: MetaP classifier ---
    interaction_sentences: dict[str, list[str]] = {}

    if not args.skip_classifier:
        print(f"\nPhase 2: MetaP biotic interaction classifier ({args.classifier})")
        for i, entry in enumerate(genera, 1):
            genus = entry["genus"]
            passages = qa_results[genus].get("passages") or []
            sentences = []
            for p in passages:
                sentences.extend(split_sentences(p))
            hits = classify_sentences(sentences, args.classifier) if sentences else []
            interaction_sentences[genus] = hits
            print(f"  [{i:3d}/{len(genera)}] {genus}: {len(sentences)} sent → {len(hits)} interactions")
    else:
        print("\nPhase 2: skipped (--skip-classifier)")
        for entry in genera:
            interaction_sentences[entry["genus"]] = []

    # --- Phase 3: Trophic guild inference ---
    print("\nPhase 3: Trophic guild inference")
    guild_map: dict[str, list[str]] = {}
    for entry in genera:
        genus = entry["genus"]
        qa = qa_results[genus]
        texts = [qa.get("qa_answer") or ""] + (interaction_sentences.get(genus) or [])
        guilds = infer_guilds(texts, genus)
        guild_map[genus] = guilds
        print(f"  {genus:20s} → {', '.join(guilds)}")

    # --- Phase 4: BiotXplorer (optional) ---
    biotx_data: dict[str, dict] = {}
    if args.biotxplorer:
        print(f"\nPhase 4: BiotXplorer community check (port 8010) — may take ~10 min ...")
        genus_names = [e["genus"] for e in genera]
        biotx_data = biotxplorer_check(genus_names)
        print(f"  Resolved {len(biotx_data)} genera.")

    # --- Write genus-level CSV ---
    genus_fields = [
        "genus", "family",
        "trophic_guilds", "trophic_guild_primary",
        "qa_has_answer", "qa_answer", "qa_best_collection",
        "qa_source_docids", "n_docs_retrieved",
        "interaction_sentences", "n_interaction_sentences",
    ]
    if args.biotxplorer:
        genus_fields += ["biotxplorer_partners", "biotxplorer_max_score"]

    print(f"\nWriting genus-level output to {args.output} ...")
    with open(args.output, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=genus_fields)
        writer.writeheader()
        for entry in genera:
            genus = entry["genus"]
            qa = qa_results[genus]
            sents = interaction_sentences.get(genus) or []
            guilds = guild_map[genus]
            row = {
                "genus": genus,
                "family": entry["family"],
                "trophic_guilds": "|".join(guilds),
                "trophic_guild_primary": guilds[0],
                "qa_has_answer": qa["qa_has_answer"],
                "qa_answer": qa["qa_answer"],
                "qa_best_collection": qa["qa_best_collection"],
                "qa_source_docids": qa["qa_source_docids"],
                "n_docs_retrieved": qa["n_docs_retrieved"],
                "interaction_sentences": "||".join(sents),
                "n_interaction_sentences": len(sents),
            }
            if args.biotxplorer:
                bx = biotx_data.get(genus) or {}
                row["biotxplorer_partners"] = "|".join(bx.get("partners") or [])
                row["biotxplorer_max_score"] = bx.get("max_score", "")
            writer.writerow(row)

    # --- Write species-level CSV ---
    # Build genus → guild lookup
    genus_to_guilds = {e["genus"]: guild_map[e["genus"]] for e in genera}

    species_fields = [
        "processid", "species", "genus", "family",
        "trophic_guilds", "trophic_guild_primary",
    ]
    print(f"Writing species-level output to {args.species_output} ...")
    with open(args.species_output, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=species_fields)
        writer.writeheader()
        for row in species_rows:
            genus = row["genus"]
            guilds = genus_to_guilds.get(genus, ["unknown"])
            writer.writerow({
                "processid": row["processid"],
                "species": row["species"],
                "genus": genus,
                "family": row["family"],
                "trophic_guilds": "|".join(guilds),
                "trophic_guild_primary": guilds[0],
            })

    print(f"Done.")
    print(f"\nSummary:")
    print(f"  Genera with QA answer:        {answered}/{len(genera)}")
    with_int = sum(1 for g in genera if interaction_sentences.get(g["genus"]))
    print(f"  Genera with feeding sentences: {with_int}/{len(genera)}")
    guild_counts: dict[str, int] = {}
    for guilds in guild_map.values():
        guild_counts[guilds[0]] = guild_counts.get(guilds[0], 0) + 1
    print(f"  Primary guild distribution:")
    for g, c in sorted(guild_counts.items(), key=lambda x: -x[1]):
        print(f"    {g:15s} {c}")
    print(f"\n  Genus CSV:   {args.output}")
    print(f"  Species CSV: {args.species_output}")


if __name__ == "__main__":
    main()
