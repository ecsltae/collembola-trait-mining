"""
Rebuild the species trait table with v5 extraction (the D10.3 actions), and join the specimen
metadata that does not need to be mined from literature at all.

Checkpoints written by the v5 pipeline (results/checkpoints_species_v3) keep every
collection's answer, so the answer each trait is read from is chosen again here with
collembola_species_traits.choose_answer: a change to the selection rule needs no new QA
calls. Older checkpoints hold only the answer the pipeline kept, which is used as is.

Three D10.3 actions are applied here, each as its own columns so they can be judged apart:
  P7   every diet and habitat value is checked against the documents its answer cites
       (verify_claims.py); a value not found near the species there moves to the indirect
       column with a note.
  P24  the diet read by the extractive reader on the same documents (a second checkpoint
       directory); trophic_guild_agreed keeps the guilds both readers name, and every
       species where they differ is written to a review file.
  P8   body size, type locality and habitat mined from the species' own Plazi treatments
       (mine_plazi_treatments.py), in plazi_* columns.

Re-extraction runs over the cached QA answers in the checkpoint directory, so this does
not call the QA API (P7 fetches the cited documents from SIBiLS, cached). Geography, collection date and life stage come from the BOLD source
file, where they were all along.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from trait_extraction_v5 import extract_body_size, extract_habitat, extract_trophic, to_potapov  # noqa: E402
from collembola_species_traits import MIN_SIZE_SCORE, choose_answer  # noqa: E402
import trait_extraction_v5 as tx5  # noqa: E402
import verify_claims  # noqa: E402

FIELDS = [
    "species", "genus", "family", "ncbi_taxid", "taxid_matched_rank",
    "taxid_status", "ncbi_family", "family_conflict_bold_ncbi",
    # trophic guild
    "trophic_guild", "trophic_guild_indirect",
    "trophic_guild_potapov", "trophic_guild_potapov_indirect",
    "trophic_evidence_type", "trophic_note",
    "trophic_n_docs", "trophic_sources", "trophic_qa_answer", "trophic_answer_collection",
    "trophic_guild_agreed", "trophic_extractive_labels", "trophic_readers",
    # body size
    "body_size_mm", "body_size_indirect_mm", "body_size_note",
    "body_size_n_docs", "body_size_sources", "body_size_qa_answer", "body_size_answer_collection",
    # the size to use: QA or the species' own Plazi treatment (see best_body_size)
    "body_size_best_mm", "body_size_best_source",
    # habitat: EUNIS level-1 macrohabitat and microhabitat are separate axes
    "habitat_eunis", "habitat_eunis_indirect", "microhabitat", "microhabitat_indirect",
    "habitat_evidence_type", "habitat_note",
    "habitat_n_docs", "habitat_sources", "habitat_qa_answer", "habitat_answer_collection",
    # from the species' own Plazi treatments, no QA model (P8)
    "plazi_body_size_mm", "plazi_body_size_evidence", "plazi_type_locality",
    "plazi_type_locality_source", "plazi_habitat_eunis", "plazi_microhabitat",
    "plazi_habitat_evidence", "plazi_treatments",
    # specimen metadata, straight from BOLD
    "bold_n_specimens", "bold_life_stage", "bold_habitat", "bold_sampling_protocol",
    "bold_country", "bold_province", "bold_coord", "bold_elev_m",
    "bold_collection_dates", "bold_biome", "bold_ecoregion",
]


def uniq(values) -> str:
    """Pipe-joined unique non-empty values, order preserved."""
    return "|".join(dict.fromkeys(v.strip() for v in values if v and v.strip()))


def load_bold(path: str) -> dict[str, dict]:
    """Aggregate BOLD specimen records per species."""
    agg: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    counts: dict[str, int] = defaultdict(int)
    cols = {
        "bold_life_stage": "life_stage", "bold_habitat": "habitat",
        "bold_sampling_protocol": "sampling_protocol", "bold_country": "country.ocean",
        "bold_province": "province.state", "bold_coord": "coord", "bold_elev_m": "elev",
        "bold_collection_dates": "collection_date_start", "bold_biome": "biome",
        "bold_ecoregion": "ecoregion",
    }
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        for rec in csv.DictReader(f):
            sp = (rec.get("species") or "").strip()
            if not sp:
                continue
            counts[sp] += 1
            for out, src in cols.items():
                v = (rec.get(src) or "").strip()
                if v:
                    agg[sp][out].append(v)

    result = {}
    for sp, fields in agg.items():
        row = {"bold_n_specimens": counts[sp]}
        for out in cols:
            vals = fields.get(out, [])
            if out == "bold_collection_dates" and vals:
                # BOLD writes dates as DD/M/YYYY; the year is the last component.
                years = sorted({p for v in vals
                                for p in [v.replace("-", "/").split("/")[-1].strip()]
                                if len(p) == 4 and p.isdigit()})
                row[out] = f"{years[0]}-{years[-1]}" if len(years) > 1 else (years[0] if years else "")
            elif out in ("bold_coord", "bold_elev_m"):
                row[out] = uniq(vals[:3])          # a sample is enough; full set is in BOLD
            else:
                row[out] = uniq(vals)
        result[sp] = row
    return result


def best_body_size(row: dict) -> tuple[str, str]:
    """The species' own Plazi treatment wins over a QA value read from PMC or Medline (a
    paper's figure caption gave Neelus koseli 0.6 mm where its treatment says 0.9-1.0 mm,
    curators' v5 check); a QA value read from a Plazi treatment is kept; else whichever
    exists (Entomobrya multifasciata, Ceratophysella stachi have only the Plazi value)."""
    qa, pl = row.get("body_size_mm", ""), row.get("plazi_body_size_mm", "")
    if qa and pl and qa != pl and row.get("body_size_answer_collection") != "plazi":
        return pl, "plazi_treatment"
    if qa:
        return qa, "qa"
    return (pl, "plazi_treatment") if pl else ("", "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--checkpoints", default="results/checkpoints_species_v3")
    ap.add_argument("--bold", default="data/bold_collembola_180226.csv")
    ap.add_argument("--output", default="collembola_species_traits_v5.csv")
    ap.add_argument("--ext-checkpoints", default="results/checkpoints_species_v3_ext",
                    help="diet read by the extractive reader (P24)")
    ap.add_argument("--plazi", default="results/plazi_treatment_traits.csv", help="P8 output")
    ap.add_argument("--review", default="results/trophic_readers_disagree_v5.csv",
                    help="species whose two diet readers disagree (P24)")
    ap.add_argument("--no-verify", action="store_true", help="skip the P7 check")
    ap.add_argument("--taxids", default="taxids_verified.csv",
                    help="verified taxids from resolve_taxids.py; the checkpoints hold the "
                         "old unverified ones")
    args = ap.parse_args()

    bold = load_bold(args.bold)
    verified_tax = ({r["species"]: r for r in csv.DictReader(open(args.taxids))}
                    if Path(args.taxids).exists() else {})
    plazi = ({r["species"]: r for r in csv.DictReader(open(args.plazi, encoding="utf-8"))}
             if Path(args.plazi).exists() else {})
    ext_dir = Path(args.ext_checkpoints)
    rows, review = [], []

    for path in sorted(Path(args.checkpoints).glob("*.json")):
        if path.name.startswith("_"):
            continue
        ck = json.loads(path.read_text())
        sp = ck["species"]
        tx = ck.get("taxid_info") or {}
        tro, siz, hab = (ck.get(k) or {} for k in ("trophic", "size", "habitat"))
        for key, rec in (("trophic", tro), ("size", siz), ("habitat", hab)):
            if rec.get("answers_by_collection"):
                best = choose_answer(key, rec["answers_by_collection"], sp)
                rec["answer"] = best["answer"] if best else ""
                rec["answer_collection"] = best["collection"] if best else ""
                rec["answer_docids"] = best["docids"] if best else []

        t = extract_trophic(tro.get("answer", ""), sp)
        b = extract_body_size(siz.get("answer", ""), sp)
        h = extract_habitat(hab.get("answer", ""), sp)

        # P7: a value not found near the species in the documents its answer cites
        if not args.no_verify:
            for trait, res, prim, ind in (("trophic", t, "guilds", "guilds_indirect"),
                                          ("habitat", h, "eunis", "eunis_indirect"),
                                          ("habitat", h, "microhabitat", "microhabitat_indirect")):
                rec = tro if trait == "trophic" else hab
                if not res[prim] or not rec.get("answer_docids"):
                    continue
                ver = verify_claims.verify(trait, res[prim], rec["answer"], sp, rec["answer_docids"])
                bad = [v for v in res[prim] if not ver[v][0]]
                if bad:
                    res[prim] = [v for v in res[prim] if v not in bad]
                    res[ind] = list(dict.fromkeys(res[ind] + bad))
                    res["note"] = "; ".join(x for x in (res["note"], "not found near the species in "
                                            "the cited documents: " + ", ".join(bad)) if x)

        # P24: the diet the extractive reader finds in the same documents
        ext_labels: list[str] = []
        ext_path = ext_dir / path.name
        if ext_path.exists():
            ext = (json.loads(ext_path.read_text()).get("trophic_ext") or {})
            for c in ext.get("answers_by_collection") or []:
                if (c.get("score") or 0) >= MIN_SIZE_SCORE:
                    ext_labels += [g for g in tx5._guilds_in(c["answer"]) if g not in ext_labels]
        expand = lambda gs: set(gs) | ({"fungivore", "bacterivore"} if "microbivore" in gs else set())
        agreed = [g for g in t["guilds"] if expand([g]) & expand(ext_labels)]
        readers = ("" if not ext_path.exists() else
                   "agree" if agreed and len(agreed) == len(t["guilds"]) else
                   "partly agree" if agreed else
                   "extractive only" if ext_labels and not t["guilds"] else
                   "generative only" if t["guilds"] else "neither")
        if readers in ("partly agree", "generative only", "extractive only"):
            review.append({"species": sp, "readers": readers, "generative": "|".join(t["guilds"]),
                           "extractive": "|".join(ext_labels), "generative_answer": tro.get("answer", "")})

        row = {
            "species": sp, "genus": ck.get("genus", ""), "family": ck.get("family", ""),
            "ncbi_taxid": tx.get("taxid", ""), "taxid_matched_rank": tx.get("matched_rank", ""),

            "trophic_guild": "|".join(t["guilds"]),
            "trophic_guild_indirect": "|".join(t["guilds_indirect"]),
            "trophic_guild_potapov": "|".join(to_potapov(t["guilds"])),
            "trophic_guild_potapov_indirect": "|".join(
                g for g in to_potapov(t["guilds_indirect"]) if g not in to_potapov(t["guilds"])),
            "trophic_evidence_type": t["evidence_type"], "trophic_note": t["note"],
            "trophic_n_docs": tro.get("n_docs", 0), "trophic_sources": tro.get("source_docids", ""),
            "trophic_qa_answer": tro.get("answer", ""),
            "trophic_answer_collection": tro.get("answer_collection", ""),
            "trophic_guild_agreed": "|".join(agreed),
            "trophic_extractive_labels": "|".join(ext_labels),
            "trophic_readers": readers,

            "body_size_mm": b["range_mm"], "body_size_indirect_mm": b["range_indirect_mm"],
            "body_size_note": b["note"],
            "body_size_n_docs": siz.get("n_docs", 0), "body_size_sources": siz.get("source_docids", ""),
            "body_size_qa_answer": siz.get("answer", ""),
            "body_size_answer_collection": siz.get("answer_collection", ""),

            "habitat_eunis": "|".join(h["eunis"]),
            "habitat_eunis_indirect": "|".join(h["eunis_indirect"]),
            "microhabitat": "|".join(h["microhabitat"]),
            "microhabitat_indirect": "|".join(h["microhabitat_indirect"]),
            "habitat_evidence_type": h["evidence_type"], "habitat_note": h["note"],
            "habitat_n_docs": hab.get("n_docs", 0), "habitat_sources": hab.get("source_docids", ""),
            "habitat_qa_answer": hab.get("answer", ""),
            "habitat_answer_collection": hab.get("answer_collection", ""),
        }
        vt = verified_tax.get(sp)
        if vt:
            for k in ("ncbi_taxid", "taxid_matched_rank", "taxid_status",
                      "ncbi_family", "family_conflict_bold_ncbi"):
                row[k] = vt[k]
        row.update({k: (plazi.get(sp) or {}).get(k, "") for k in FIELDS if k.startswith("plazi_")})
        row["body_size_best_mm"], row["body_size_best_source"] = best_body_size(row)
        row.update({k: "" for k in FIELDS if k.startswith("bold_")})
        row.update(bold.get(sp, {}))
        rows.append(row)

    out = Path(args.output)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    if review:
        with open(args.review, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(review[0]))
            w.writeheader()
            w.writerows(review)

    def n(key):
        return sum(1 for r in rows if str(r.get(key) or "").strip())

    print(f"{len(rows)} species -> {out}\n")
    print(f"{'':22}{'primary':>9}{'indirect':>10}")
    for label, prim, ind in [("trophic guild", "trophic_guild", "trophic_guild_indirect"),
                             ("body size", "body_size_mm", "body_size_indirect_mm"),
                             ("habitat (EUNIS)", "habitat_eunis", "habitat_eunis_indirect"),
                             ("microhabitat", "microhabitat", "microhabitat_indirect")]:
        print(f"{label:22}{n(prim):>9}{n(ind):>10}")
    print(f"{'diet, both readers':22}{n('trophic_guild_agreed'):>9}   (P24; {len(review)} to review)")
    print(f"{'Plazi body size':22}{n('plazi_body_size_mm'):>9}   (P8)")
    print(f"{'body size, best':22}{n('body_size_best_mm'):>9}")
    print(f"{'Plazi type locality':22}{n('plazi_type_locality'):>9}")
    print(f"{'Plazi habitat':22}{n('plazi_habitat_eunis'):>9}")
    print(f"\n{'taxid resolved':22}{n('ncbi_taxid'):>9}")
    print(f"{'BOLD life stage':22}{n('bold_life_stage'):>9}")
    print(f"{'BOLD habitat':22}{n('bold_habitat'):>9}")
    print(f"{'BOLD coordinates':22}{n('bold_coord'):>9}")
    print(f"{'BOLD collection date':22}{n('bold_collection_dates'):>9}")


if __name__ == "__main__":
    main()
