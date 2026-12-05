"""
Check each diet and habitat value against the documents the answer cites (D10.3 action P7).

A generated answer can state more than its source: a habitat from the paper's study site, a
diet of the genus, a food the model added. Each value the pipeline reads from an answer is
checked against the text of the documents that answer cites, fetched again from SIBiLS:

  verified    a word of the value's class (the extractor's own keywords: "fung", "leaf litter",
              "cave"...) occurs within WINDOW characters of a mention of the species
              (binomial or "G. epithet") in a cited document, or anywhere in a cited Plazi
              treatment whose title is the species
  unverified  otherwise; rebuild_traits_v5 then moves the value to the indirect column with
              a note, so it is shown but not stored as the species' trait

Documents are cached in private/cache/sibils_docs.json (not in git).
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Iterable

import requests

sys.path.insert(0, str(Path(__file__).parent))
import trait_extraction_v5 as tx  # noqa: E402

SEARCH_URL = "https://biodiversitypmc.sibils.org/api/search"
WINDOW = 1500
CACHE = Path(__file__).resolve().parent.parent / "private" / "cache" / "sibils_docs.json"
_docs: dict | None = None


def _load() -> dict:
    global _docs
    if _docs is None:
        _docs = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    return _docs


def _save() -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(_load()))


def _split(ref: str) -> tuple[str, str]:
    """"PMC123(pmc)" -> ("PMC123", "pmc")."""
    m = re.match(r"^(.*)\((medline|pmc|plazi)\)$", ref)
    return (m.group(1), m.group(2)) if m else (ref, "")


def fetch(refs: Iterable[str]) -> dict[str, dict]:
    """Title and text of each document, from SIBiLS, cached."""
    docs = _load()
    want: dict[str, list[str]] = {}
    for ref in refs:
        docid, col = _split(ref)
        if col and docid not in docs:
            want.setdefault(col, []).append(docid)
    for col, ids in want.items():
        for i in range(0, len(ids), 40):
            chunk = ids[i:i + 40]
            esq = {"query": {"ids": {"values": chunk}}}
            try:
                r = requests.post(SEARCH_URL, params={"col": col, "n": len(chunk)},
                                  data={"jq": json.dumps(esq)}, timeout=120)
                hits = r.json().get("elastic_output", {}).get("hits", {}).get("hits", [])
            except Exception as exc:
                print(f"  [WARN] fetch failed ({col}): {exc}", file=sys.stderr)
                continue
            for h in hits:
                s = h.get("_source", {})
                docs[h["_id"]] = {
                    "collection": col,
                    "title": s.get("treatment_title") or s.get("title") or "",
                    "text": " ".join(x for x in (s.get("abstract"), s.get("full_text"), s.get("text")) if x),
                }
            for d in chunk:          # not found: remember it, do not ask again
                docs.setdefault(d, {"collection": col, "title": "", "text": ""})
            time.sleep(0.3)
    _save()
    return {ref: docs.get(_split(ref)[0], {}) for ref in refs}


def _value_patterns(trait: str, value: str) -> list[re.Pattern]:
    if trait == "trophic":
        pats = list(tx._GUILD_PAT.get(value, []))
        if value == "microbivore":   # "microbivore" also rests on fungal or bacterial food
            pats += tx._GUILD_PAT["fungivore"] + tx._GUILD_PAT["bacterivore"]
        return pats
    return list(tx._MACRO_PAT.get(value, [])) + list(tx._MICRO_PAT.get(value, []))


def _species_spans(text: str, species: str) -> list[tuple[int, int]]:
    g, e = species.split(" ", 1)
    pat = re.compile(rf"\b(?:{re.escape(g)}|{re.escape(g[0])}\.)\s*{re.escape(e)}\b")
    return [m.span() for m in pat.finditer(text)]


def verify_value(trait: str, value: str, answer: str, species: str, docs: list[dict]) -> tuple[bool, str]:
    """Is the value's own wording found near the species in a cited document?"""
    # any word of the value's class: the answer may paraphrase its source ("coastal" for a
    # source saying "littoral"), and the class is what is stored
    terms = _value_patterns(trait, value)
    for d in docs:
        text = d.get("text") or ""
        if not text:
            continue
        own = (d.get("collection") == "plazi"
               and (d.get("title") or "").lower().startswith(species.lower()))
        if own:
            for p in terms:
                m = p.search(text)
                if m:
                    return True, text[max(0, m.start() - 80):m.end() + 80]
            continue
        for s, e in _species_spans(text, species):
            window = text[max(0, s - WINDOW):e + WINDOW]
            for p in terms:
                m = p.search(window)
                if m:
                    return True, window[max(0, m.start() - 80):m.end() + 80]
    return False, ""


def verify(trait: str, values: list[str], answer: str, species: str, refs: list[str]) -> dict:
    """{value: (verified, evidence)} for the values read from one answer."""
    docs = list(fetch(refs).values()) if refs else []
    return {v: verify_value(trait, v, answer, species, docs) for v in values}
