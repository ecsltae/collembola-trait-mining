"""
Measure the D10.3 actions P7, P8 and P24 on the D10.3 benchmarks.

  p7   claim checking (verify_claims.py) on the diet and habitat values of
       results/d103_pipeline_v5/runs.jsonl, per question and per value
  p8   the Plazi treatment miner (mine_plazi_treatments.py) on the gold species, against
       the gold body sizes and habitats, and on the treatments that state no size
  p24  generative reader alone vs the guilds both readers name, on the diet questions
       (results/d103_pipeline_v5_diet_ext/runs.jsonl)

Usage:
  python scripts/evaluate_d103_actions.py --bench ~/kybele-d103-evaluation [--only p7 p8 p24]
"""
import argparse, csv, json, sys, time
from collections import Counter
from pathlib import Path
ap = argparse.ArgumentParser()
ap.add_argument("--bench", required=True)
ap.add_argument("--only", nargs="*", default=["p7", "p8", "p24"])
args = ap.parse_args()
sys.path.insert(0, str(Path(args.bench) / "scripts")); sys.path.insert(0, str(Path(__file__).parent))
import collembola_species_traits as P, trait_extraction_v5 as tx, verify_claims as V
import mine_plazi_treatments as M
import score_traits as st
from score_against_review import habitat_tokens
B = args.bench
R = str(Path(__file__).resolve().parent.parent / "results")
bench = {}
for name in ("traits", "trophic", "negatives"):
    for r in csv.DictReader(open(f"{B}/data/benchmark_{name}.csv", encoding="utf-8")):
        r["bench"] = name; bench[r["qid"]] = r
sg = {}
for q, b in bench.items():
    if b["bench"] == "traits":
        sg.setdefault(b["taxon"], set()).update(set(filter(None, (b.get("gold_guilds") or "").split("|"))) or st.GOLD_GUILDS.get(q, set()))
X = lambda gs: set(gs) | ({"fungivore", "bacterivore"} if "microbivore" in gs else set())

if "p7" in args.only:
    print("== P7: claim checking")
    runs = [json.loads(l) for l in open(f"{R}/d103_pipeline_v5/runs.jsonl")]
    res = Counter(); demoted = Counter(); ex = []
    for r in runs:
        b = bench[r["qid"]]; qt = b["question_type"]
        if r["path"] != "species_phrase_docrefs" or qt == "body_size": continue
        key = {"trophic_guild": "trophic", "habitat": "habitat"}[qt]; sp = b["taxon"]
        best = P.choose_answer(key, r["result"].get("answers_by_collection") or [], sp)
        if not best: vals = []
        elif key == "trophic": vals = tx.extract_trophic(best["answer"], sp)["guilds"]
        else:
            h = tx.extract_habitat(best["answer"], sp); vals = h["eunis"] + h["microhabitat"]
        ver = V.verify(key, vals, best["answer"], sp, best.get("docids") or []) if vals else {}
        kept = [v for v in vals if ver[v][0]]
        if b["gold_answer"] == "NOT_DOCUMENTED":
            gold = None
        elif qt == "habitat":
            own = set(filter(None, (b.get("gold_habitat_classes") or "").split("|")))
            gc = own or st.gold_habitat(b["qid"], b["gold_answer"], sp)
            if not gc: continue
            gold = set().union(*[habitat_tokens(c) for c in gc])
        else:
            gold = sg[sp] if b["bench"] == "traits" else set(filter(None, b["gold_guilds"].split("|")))
            gold = gold | ({"fungivore", "bacterivore"} if "microbivore" in gold else set())
        def oc(vs):
            vs = set(vs) | ({"fungivore", "bacterivore"} if "microbivore" in vs else set())
            if gold is None: return "neg_value" if vs else "neg_none"
            return "none" if not vs else ("correct" if vs & gold else "wrong")
        grp = ("negatives " if gold is None else "") + qt
        a, c = oc(vals), oc(kept); res[(grp, "before", a)] += 1; res[(grp, "after", c)] += 1
        if a != c:
            demoted[(grp, a, c)] += 1
            if len(ex) < 12: ex.append((b["qid"], sp, qt, a, c, [v for v in vals if not ver[v][0]]))
    for grp in sorted({k[0] for k in res}):
        for st_ in ("before", "after"):
            print(f"{grp:26} {st_:6}", {k[2]: v for k, v in res.items() if k[0] == grp and k[1] == st_})
    print("changes:", dict(demoted))
    for e in ex: print("  ", e)

    print("\nper value (label in gold or not), verified vs not:")
    lab = Counter()
    for r in runs:
        b = bench[r["qid"]]; qt = b["question_type"]
        if r["path"] != "species_phrase_docrefs" or qt == "body_size" or b["gold_answer"] == "NOT_DOCUMENTED": continue
        key = {"trophic_guild": "trophic", "habitat": "habitat"}[qt]; sp = b["taxon"]
        best = P.choose_answer(key, r["result"].get("answers_by_collection") or [], sp)
        if not best: continue
        if key == "trophic":
            vals = tx.extract_trophic(best["answer"], sp)["guilds"]
            gold = sg[sp] if b["bench"] == "traits" else set(filter(None, b["gold_guilds"].split("|")))
            gold = gold | ({"fungivore", "bacterivore"} if "microbivore" in gold else set())
        else:
            h = tx.extract_habitat(best["answer"], sp); vals = h["eunis"] + h["microhabitat"]
            own = set(filter(None, (b.get("gold_habitat_classes") or "").split("|")))
            gc = own or st.gold_habitat(b["qid"], b["gold_answer"], sp)
            if not gc: continue
            gold = set().union(*[habitat_tokens(c) for c in gc])
        ver = V.verify(key, vals, best["answer"], sp, best.get("docids") or [])
        for v in vals:
            lab[(qt, "in gold" if v in gold or (v == "microbivore" and gold & {"fungivore", "bacterivore"}) else "not in gold", "verified" if ver[v][0] else "unverified")] += 1
    for k in sorted(lab): print("  ", k, lab[k])

if "p8" in args.only:
    print("\n== P8: Plazi treatment miner")
    rows = [r for r in csv.DictReader(open(f"{B}/data/benchmark_traits.csv")) if r["question_type"] in ("body_size", "habitat") and r["gold_answer"] != "NOT_DOCUMENTED"]
    neg = [r for r in csv.DictReader(open(f"{B}/data/benchmark_negatives.csv")) if r["question_type"] == "body_size"]
    cache = {}
    def get(sp):
        if sp not in cache:
            cache[sp] = M.mine(sp); time.sleep(0.4)
        return cache[sp]
    res = Counter(); gold_doc_found = Counter(); fallback = Counter()
    for r in rows:
        m = get(r["taxon"]); qt = r["question_type"]
        gold_doc_found[qt] += r["docid"] in (m["plazi_treatments"] or "").split("|")
        if qt == "body_size":
            v = m["plazi_body_size_mm"]
            o = "none" if not v else ("correct" if any(abs(x - g) <= 0.02 * g + 1e-9 for x in st._range_values(v) for g in st.gold_values(r["gold_answer"])) else "wrong")
            fallback[o] += m["plazi_body_size_evidence"].startswith("[outside")
        else:
            own = set(filter(None, (r.get("gold_habitat_classes") or "").split("|")))
            gc = own or st.gold_habitat(r["qid"], r["gold_answer"], r["taxon"])
            if not gc: continue
            gt = set().union(*[habitat_tokens(c) for c in gc])
            v = set(filter(None, (m["plazi_habitat_eunis"] + "|" + m["plazi_microhabitat"]).split("|")))
            o = "none" if not v else ("correct" if v & gt else "wrong")
        res[(qt, o)] += 1
    for qt in ("body_size", "habitat"):
        n = sum(v for k, v in res.items() if k[0] == qt)
        print(f"{qt:9} n={n}: correct {res[(qt,'correct')]}, wrong {res[(qt,'wrong')]}, none {res[(qt,'none')]}  | own treatment = gold doc found for {gold_doc_found[qt]}")
    print("body size from outside a description section:", dict(fallback))
    fp = sum(1 for r in neg if get(r["taxon"])["plazi_body_size_mm"])
    print(f"negatives (treatment states no size): a size mined for {fp}/{len(neg)}")
    json.dump(cache, open(Path(R).parent / "private" / "cache" / "plazi_gold_species.json", "w"))

if "p24" in args.only:
    print("\n== P24: both readers")
    gen = {json.loads(l)["qid"]: json.loads(l) for l in open(f"{R}/d103_pipeline_v5/runs.jsonl")}
    ext = {json.loads(l)["qid"]: json.loads(l) for l in open(f"{R}/d103_pipeline_v5_diet_ext/runs.jsonl")}
    X = lambda gs: set(gs) | ({"fungivore", "bacterivore"} if "microbivore" in gs else set())
    res = Counter(); lab = Counter()
    for q, e in ext.items():
        b = bench[q]; sp = b["taxon"]
        if e.get("error") or q not in gen: continue
        best = P.choose_answer("trophic", gen[q]["result"].get("answers_by_collection") or [], sp)
        g = tx.extract_trophic(best["answer"], sp)["guilds"] if best else []
        el = []
        for c in e["result"].get("answers_by_collection") or []:
            if (c.get("score") or 0) >= P.MIN_SIZE_SCORE:
                el += [x for x in tx._guilds_in(c["answer"]) if x not in el]
        agreed = [x for x in g if X([x]) & X(el)]
        neg = b["gold_answer"] == "NOT_DOCUMENTED"
        gold = set() if neg else X(sg[sp] if b["bench"] == "traits" else set(filter(None, b["gold_guilds"].split("|"))))
        grp = "negatives" if neg else "diet questions"
        for name, vals in (("generative", g), ("both agree", agreed), ("extractive", el)):
            o = ("value" if vals else "none") if neg else ("none" if not vals else ("correct" if X(vals) & gold else "wrong"))
            res[(grp, name, o)] += 1
            if not neg:
                for v in vals:
                    lab[(name, "in gold" if X([v]) & gold else "not in gold")] += 1
    for grp in ("diet questions", "negatives"):
        for name in ("generative", "both agree", "extractive"):
            c = {k[2]: v for k, v in res.items() if k[0] == grp and k[1] == name}
            if grp == "negatives":
                print(f"{grp:15} {name:11} value given {c.get('value', 0)} of {sum(c.values())}")
            else:
                n = sum(c.values()); given = c.get("correct", 0) + c.get("wrong", 0)
                print(f"{grp:15} {name:11} correct {c.get('correct',0):3}  wrong {c.get('wrong',0):3}  none {c.get('none',0):3}  "
                      f"| accuracy when given {c.get('correct',0)/max(given,1):.0%}, coverage {given}/{n}")
    for name in ("generative", "both agree", "extractive"):
        i, o = lab[(name, "in gold")], lab[(name, "not in gold")]
        print(f"labels {name:11}: {i} in gold, {o} not ({i/max(i+o,1):.0%})")
