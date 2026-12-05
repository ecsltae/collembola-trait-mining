"""
Score the trait pipeline's stored value on the D10.3 benchmarks: September vs the new run.

baseline  Stelios's stored runs (prod, September, Qwen3-8B), 'pipeline' configuration: the
          value read from the first non-empty answer, as the pipeline then did.
new       the output of run_pipeline_on_d103.py (here: dev 0776068, Qwen3.8-27B, whole
          documents for batch jobs), read the way the pipeline now does (choose_answer;
          extractive size with the subject checks; the genus answer and classifier of
          collembola_trophic_batch).
Both are read with trait_extraction_v5 and scored the same way; gold handling comes from
Stelios's score_traits.py.

Usage:
  python scripts/score_pipeline_on_d103.py --bench ~/kybele-d103-evaluation       --runs results/d103_pipeline_v5/runs.jsonl
"""
import argparse, csv, json, sys
from collections import Counter, defaultdict
from pathlib import Path
ap = argparse.ArgumentParser()
ap.add_argument("--bench", required=True)
ap.add_argument("--runs", default="results/d103_pipeline_v5/runs.jsonl")
args = ap.parse_args()
# Our scripts first: score_traits imports trait_extraction_v3, which is ours (unchanged since
# the commit Stelios pinned, 1d5b5b6).
sys.path.insert(0, str(Path(args.bench) / "scripts"))
sys.path.insert(0, str(Path(__file__).parent))
import collembola_species_traits as P
import trait_extraction_v5 as tx
import collembola_trophic_batch as G
import score_traits as st
from score_against_review import habitat_tokens

B = args.bench
NEW = args.runs
KEY = {"trophic_guild": "trophic", "body_size": "size", "habitat": "habitat"}

bench = {}
for name in ("traits", "trophic", "negatives"):
    for r in csv.DictReader(open(f"{B}/data/benchmark_{name}.csv", encoding="utf-8")):
        r["bench"] = name; bench[r["qid"]] = r
species_guilds = defaultdict(set)
for q, b in bench.items():
    if b["bench"] == "traits":
        species_guilds[b["taxon"]] |= set(filter(None, (b.get("gold_guilds") or "").split("|"))) or st.GOLD_GUILDS.get(q, set())


def gold_of(b):
    qt = b["question_type"]
    if b["gold_answer"] == "NOT_DOCUMENTED":
        return None
    if qt == "habitat":
        own = set(filter(None, (b.get("gold_habitat_classes") or "").split("|")))
        gc = own or st.gold_habitat(b["qid"], b["gold_answer"], b["taxon"])
        return set().union(*[habitat_tokens(c) for c in gc]) if gc else "unscorable"
    if qt == "trophic_guild":
        g = set(filter(None, (b.get("gold_guilds") or "").split("|")))
        if b["bench"] == "traits":
            g = species_guilds[b["taxon"]]
        return g | ({"fungivore", "bacterivore"} if "microbivore" in g else set())
    return b["gold_answer"]


def value(qt, ans, sp, genus=False):
    if not ans:
        return set()
    if qt == "body_size":
        r = tx.extract_body_size(ans, sp)["range_mm"]
        return {r} if r else set()
    if qt == "habitat":
        h = tx.extract_habitat(ans, sp); return set(h["eunis"] + h["microhabitat"])
    g = set(G.infer_guilds([ans], sp)) - {"unknown"} if genus else set(tx.extract_trophic(ans, sp)["guilds"])
    return g | ({"fungivore", "bacterivore"} if "microbivore" in g else set())


def outcome(b, v):
    gold = gold_of(b)
    if gold == "unscorable":
        return None
    if gold is None:
        return "neg_value" if v else "neg_none"
    if not v:
        return "none"
    if b["question_type"] == "body_size":
        vals = st._range_values(next(iter(v)))
        return "correct" if any(abs(x - g) <= 0.02 * g + 1e-9 for x in vals for g in st.gold_values(gold)) else "wrong"
    return "correct" if v & gold else "wrong"


def first_nonempty(resp):
    for c in resp.get("collection_results") or []:
        a = ((c.get("answers") or [{}])[0].get("answer")) or ""
        if a:
            return a
    return ""


def baseline():
    runs = {}
    for name in ("traits_pipeline", "trophic_pipeline"):
        for l in open(f"{B}/results/{name}/runs.jsonl"):
            if l.strip():
                r = json.loads(l)
                if not r.get("error"): runs[r["qid"]] = r
    for l in open(f"{B}/results/negatives/runs.jsonl"):
        if l.strip():
            r = json.loads(l)
            if r["config"] == "pipeline" and not r.get("error"): runs[r["qid"]] = r
    out = {}
    for q, r in runs.items():
        b = bench[q]; genus = (b.get("taxon_rank") or "species") == "genus"
        out[q] = outcome(b, value(b["question_type"], first_nonempty(r["response"]), b["taxon"], genus))
    return out


def new():
    out = {}
    for l in open(NEW):
        if not l.strip(): continue
        r = json.loads(l)
        if r.get("error"): continue
        b = bench[r["qid"]]
        if r["path"] == "genus_e2e":
            ans = G.parse_biomoqa_response(r["response"], b["taxon"])["qa_answer"]
            out[r["qid"]] = outcome(b, value("trophic_guild", ans, b["taxon"], genus=True))
        else:
            best = P.choose_answer(KEY[b["question_type"]], r["result"].get("answers_by_collection") or [], b["taxon"])
            out[r["qid"]] = outcome(b, value(b["question_type"], best["answer"] if best else "", b["taxon"]))
    return out


def group(q):
    b = bench[q]
    if b["bench"] == "negatives": return f"negatives {b['question_type']}"
    if b["bench"] == "trophic": return f"trophic benchmark ({b.get('taxon_rank')})"
    return f"traits {b['question_type']}"


base, nw = baseline(), new()
qs = sorted(set(base) & set(nw))
print(f"questions in both runs: {len(qs)} (baseline {len(base)}, new {len(nw)})\n")
rows = defaultdict(lambda: {"base": Counter(), "new": Counter(), "flip": Counter()})
for q in qs:
    if base[q] is None or nw[q] is None: continue
    g = group(q); rows[g]["base"][base[q]] += 1; rows[g]["new"][nw[q]] += 1
    if base[q] != nw[q]: rows[g]["flip"][(base[q], nw[q])] += 1
for g in sorted(rows):
    bb, nn = rows[g]["base"], rows[g]["new"]; n = sum(bb.values())
    if g.startswith("negatives"):
        print(f"{g:32} n={n:3}  value given where none is documented: Sept {bb['neg_value']:2}  ->  Dec {nn['neg_value']:2}")
    else:
        print(f"{g:32} n={n:3}  correct {bb['correct']:3} -> {nn['correct']:3}   wrong {bb['wrong']:2} -> {nn['wrong']:2}   none {bb['none']:3} -> {nn['none']:3}")
json.dump({q: [base[q], nw[q]] for q in qs}, open(NEW.replace("runs.jsonl", "scored_vs_sept.json"), "w"))
