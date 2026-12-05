"""
Run the trait pipeline's own requests for every D10.3 benchmark question and keep the raw
responses, so the stored-value accuracy of the pipeline can be scored against the D10.3 gold.

Species questions go the way collembola_species_traits.py asks them: phrase search for the
binomial, then POST /qa with doc_refs, the reader per trait (QA_MODE). Genus-level trophic
questions go the way collembola_trophic_batch.py asks them: POST /qa with the service's own
retrieval. Benchmarks are read from a checkout of
https://github.com/savvas-paragkamian/kybele-d103-evaluation (data/benchmark_*.csv).

Resumable: a question already in the output with no error is not asked again.

Usage:
  python scripts/run_pipeline_on_d103.py --bench ~/kybele-d103-evaluation --out results/d103_pipeline_v5
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import collembola_species_traits as P  # noqa: E402

QUESTIONS = {"trophic_guild": ("trophic", "What does {sp} feed on?"),
             "body_size": ("size", "What is the body length of {sp}?"),
             "habitat": ("habitat", "What is the habitat of {sp}?")}


def ask_genus(genus: str, api: str) -> dict:
    """collembola_trophic_batch.query_biomoqa, kept identical."""
    try:
        r = requests.post(f"{api.rstrip('/')}/qa", timeout=300,
                          json={"question": f"What does {genus} feed on?", "mode": "generative",
                                "retrieval": "sparse"})
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        return {"error": str(exc)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", required=True, help="checkout of kybele-d103-evaluation")
    ap.add_argument("--api", default="https://qa.dev.sibils.org/api")
    ap.add_argument("--out", required=True)
    ap.add_argument("--benchmarks", default="traits,trophic,negatives")
    ap.add_argument("--delay", type=float, default=3.0)
    ap.add_argument("--diet-reader", choices=["generative", "extractive"], default="generative",
                    help="extractive: ask only the species diet questions, with the extractive "
                         "reader (D10.3 P24, both readers on the same documents)")
    ap.add_argument("--reuse-ids", default="",
                    help="runs.jsonl of an earlier run: send the same document ids again")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    runs = out / "runs.jsonl"
    done = set()
    if runs.exists():
        for line in open(runs, encoding="utf-8"):
            r = json.loads(line)
            if not r.get("error"):
                done.add(r["qid"])
    health = requests.get(f"{args.api.rstrip('/')}/health", timeout=20).json()
    service = {"api": args.api, "commit": (health.get("commit") or "")[:7],
               "generative_model": (health.get("config") or {}).get("generative_model", "")}
    print(f"service {service}", flush=True)
    reuse = {}
    if args.reuse_ids:
        for line in open(args.reuse_ids, encoding="utf-8"):
            r = json.loads(line)
            if r.get("ids") is not None:
                reuse[r["qid"]] = r["ids"]

    for name in args.benchmarks.split(","):
        rows = list(csv.DictReader(open(Path(args.bench) / "data" / f"benchmark_{name}.csv",
                                        encoding="utf-8")))
        todo = [r for r in rows if r["qid"] not in done]
        if args.diet_reader == "extractive":
            todo = [r for r in todo if r["question_type"] == "trophic_guild"
                    and (r.get("taxon_rank") or "species") != "genus"]
        print(f"{name}: {len(rows)} questions, {len(todo)} to ask", flush=True)
        for i, r in enumerate(todo, 1):
            taxon, qt = r["taxon"], r["question_type"]
            t0 = time.time()
            if (r.get("taxon_rank") or "species") == "genus":
                rec = {"path": "genus_e2e", "response": ask_genus(taxon, args.api)}
                rec["error"] = rec["response"].get("error") or ""
            else:
                key, tmpl = QUESTIONS[qt]
                if args.diet_reader == "extractive":
                    key = "trophic_ext"
                ids = reuse[r["qid"]] if r["qid"] in reuse else P.phrase_search_ids(taxon, key)
                res = P.query_qa_docrefs(tmpl.format(sp=taxon), ids, args.api, key, taxon)
                rec = {"path": "species_phrase_docrefs", "ids": ids, "result": res,
                       "error": res.get("error") or ""}
            rec.update(qid=r["qid"], benchmark=name, taxon=taxon, question_type=qt,
                       gold_answer=r["gold_answer"], secs=round(time.time() - t0, 1), service=service)
            with open(runs, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
            if i % 20 == 0 or rec["error"]:
                print(f"  {name} {i}/{len(todo)} {r['qid']} {rec['secs']}s"
                      f"{' ERROR ' + rec['error'][:80] if rec['error'] else ''}", flush=True)
            time.sleep(args.delay)


if __name__ == "__main__":
    main()
