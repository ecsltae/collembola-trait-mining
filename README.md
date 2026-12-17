# Collembola functional traits from literature (SIBiLS QA)

Species-level functional-trait annotations for **330 Collembola species** (from a BOLD COI
barcode dataset), mined from the published literature with the [SIBiLS](https://sibils.org)
question-answering service. Three traits are covered, **trophic guild, body size and
habitat**, and every value is traceable to the source documents it came from. NCBI
Taxonomy IDs are included so the taxonomic path of each taxon can be verified.

**Version 5** (December 2026) implements the actions of KYBELE deliverable D10.3 (section 6)
that concern the trait pipeline and the SIBiLS QA service. The answers were all asked again
on the new SIBiLS QA (Qwen3.8-27B reading whole documents), body size is read by an extractive
reader that must show the passage is about the species, every diet and habitat value is
checked against the documents its answer cites, and two new sources of evidence are added
as separate columns: a second reader for diet, and the species' own Plazi treatments mined
without a QA model. On the D10.3 benchmarks the stored value is now right for 55 of 60 body
sizes (September: 23), 51 of 55 habitats (24) and 57 of 81 species diets (40), with no value
given for any of the 60 traits the sources do not document.

**Version 4** (October 2026) follows the same curators' review of v3. Their verdict was
that the assignments were "greatly improved, especially thanks to the separation between
direct and indirect information", with one remaining issue: the habitat vocabulary. v4
replaces the single habitat label with two axes, an EUNIS macrohabitat and a microhabitat,
and fixes the smaller issues they found.

**Version 3** (September 2026) followed a detailed review by Matteo Montagna and Paola
Costagliola (University of Naples Federico II), who checked the v2 values against the cited
sources. Their central finding was that a value can come from the right document and still
be wrong: a measurement belonging to a congeneric species, a diet inferred from the
substrate an animal was collected from, a habitat inferred from a collection locality. v3
addresses this by extracting claims rather than keywords, and by separating what the
literature states from what it merely suggests.

## What changed in v5

Each change carries the number of the D10.3 action it implements.

**New answers.** All 990 species questions were asked again on the SIBiLS QA development
service (BioMoQA-RAG `0776068`, Qwen3.8-27B). Batch requests such as this pipeline's get
whole documents (up to 60,000 characters per request) instead of a 600-character window:
on the D10.3 benchmark species, habitat correct 39 → 51 of 54 and diet 47 → 58 of 81 with
the same documents. The service ranks collections by their answers rather than
alphabetically (P19, P2), and reads Plazi treatments whole in extractive mode (P5).

**Which answer a trait is read from (P18).** v4 kept the first non-empty answer, so a
Medline "not stated" hid a Plazi treatment that gave the value. v5 keeps the first answer
that does not deny the trait; every collection's answer is stored, so the choice can be
changed without asking again.

**PMC full text (P20).** The phrase search covers the full text of PMC articles, about four
times more documents per species.

**Body size from the extractive reader, about the right species (P22, P3).** On the
pipeline's own documents most treatments describe another species and cite ours (in a
comparison or a key), and the reader returns whatever size the treatment describes: in a
random sample of the first December run, 10 of 15 sizes belonged to another species. A size
is now kept only when its passage is about the species: a treatment whose title is the
species, a species described as new (*sp. nov.*), or the species named just before the value
with no other taxon after it. Sizes of a head, furca or claw and of juveniles are skipped.
40 species get a size; 38 of them were checked by hand and are right.

**Claims checked against the source (P7).** Each diet and habitat value is looked up in the
documents its answer cites, fetched again from SIBiLS. A value not found near the species
there moves to the indirect column with a note (7 diets, 40 habitats). It catches, for
example, a habitat the answer took from another species' treatment (*Bilobella braunerae*).

**Two readers for diet (P24).** The diet is also read by the extractive reader on the same
documents. `trophic_guild_agreed` keeps the guilds both readers name, and
[`results/trophic_readers_disagree_v5.csv`](results/trophic_readers_disagree_v5.csv) lists the
41 species where they differ, for review. On the 88 D10.3 diet questions this raises the
share of diet labels in the gold from 53% to 72% but answers 52 questions instead of 74, at
the same per-question accuracy (81%), so it is offered as a column, not as the stored diet.
The curators then assigned by hand, from the references v5 cites, the diet of those 41
species ([`review_readers_disagree_2026-12.csv`](review_readers_disagree_2026-12.csv),
`python scripts/score_readers_disagree.py`). On the 39 they could judge, the generative
reader's value was right 16 times out of 20, the extractive reader's 14 out of 31 (it also gave
a value to 11 of the 13 species whose references hold none), and the guilds both name 5 out
of 7. When the readers disagree, the generative reader is the one to trust, which is how the
stored diet is chosen; `trophic_guild_agreed` adds nothing and is kept for information only.

**Plazi treatments mined directly (P8).** [`scripts/mine_plazi_treatments.py`](scripts/mine_plazi_treatments.py)
reads the species' own Plazi treatments by their section headings, with no QA model: body
size from the description, type locality, and habitat from the ecology and material
sections. On the D10.3 gold species: body size right for 53 of 60 (2 wrong), habitat 52 of
55 (1 wrong), no size from the 30 treatments that state none. On the 330 species: body size
32, type locality 80, habitat 76, in the `plazi_*` columns.

**Extraction (P15, P16, P9, P14).** A closing caveat ("no mention of other food sources") no
longer cancels a stated diet. Habitat words the curators used and v4 missed are added
(decomposing leaves, plant debris, bushes, plantations, anthropized, bat guano, epikarst);
a lake or river shore is inland water, not coast; being "near rivers" is not inland water.
"Feeds on plant litter" is a detritivore diet. The genus table counts only sentences about
the genus feeding, so a habitat list after "no information on its diet" no longer becomes a
guild: [`results/collembola_trophic_guilds_v5.csv`](results/collembola_trophic_guilds_v5.csv)
has 22 genera with a guild (v4: 40), each backed by a stated diet.

## What changed in v4

**Habitat is two axes, not one.** v3's `forest_wood` merged a habitat (forest) with a
substrate (wood), so a species recorded in a forest was labelled wood-associated. The
reviewers asked for a standard vocabulary and suggested EUNIS. But EUNIS classifies
*macrohabitats* (forest, grassland, cave, wetland), while springtails are usually described
by *microhabitat* (leaf litter, dead wood, moss) found inside those. A species in leaf litter
in a beech forest is EUNIS **G** at one level and `leaf_litter` at the other. With two
columns the two cannot collapse into one label.

Smaller fixes, each from a specific reviewed case:

- A habitat named only to say a species is rare or absent there is no longer assigned
  ("very rare in steppes" had produced grassland).
- Riparian and river-bank habitats no longer imply inland water; they are terrestrial.
- Dispersion values are no longer parsed as measurements ("1.5 mm with a standard deviation
  of 0.1 mm" had produced a 0.1–1.5 mm range).
- "No specific measurement is given" is now recognised as a denial.
- Body-size notes name the congener a demoted value belongs to, rather than saying only that
  the target's value is not stated.

## What changed in v3

Extraction now works sentence by sentence and asks three questions of every candidate
value:

1. **Is the target species the subject of this sentence**, or is it another taxon? A
   measurement is attributed to the nearest taxon named before it, so a length belonging to
   a congener is no longer assigned to the target.
2. **Does the sentence assert the value, or hedge or deny it?** Answers often state a value
   and then retract it. *Stenaphorura quadrispina* is a clear case: the source gives 1330
   um, then says the measurement belongs to *S. lubbocki* and that the target's length is
   not stated. A denial anywhere in an answer now blocks promotion of any value from it.
3. **What kind of evidence is it?** Direct observation, a laboratory feeding trial,
   co-occurrence in a substrate, or a predation relationship running the other way.

Occurrence is no longer treated as diet, geography is no longer treated as habitat, and
laboratory evidence is retained but marked.

**Nothing is discarded.** Values that fail these tests move to an `*_indirect` column with
the reason recorded, so the evidence remains available without being presented as an
established trait.

## Data

[`collembola_species_traits_v5.csv`](collembola_species_traits_v5.csv), one row per
species (330 rows). The v2, v3 and v4 files are kept for comparison; each is reproducible
from the extraction module of the same version.

### Identification

| Column | Description |
|---|---|
| `species`, `genus`, `family` | Taxonomy as recorded in BOLD |
| `ncbi_taxid` | NCBI Taxonomy ID |
| `taxid_matched_rank` | Lowest rank at which the taxon is found in NCBI: `species`, `genus`, or `family` |
| `taxid_status` | `species`, `species_via_synonym`, `genus_fallback` or `family_fallback`. Every match is verified: NCBI must return the same name, within Collembola. `N/A` if nothing verifies |
| `ncbi_family`, `family_conflict_bold_ncbi` | Family in NCBI, and `yes` where it differs from the family in BOLD |

### Traits

Each of the three traits carries the same six columns.

| Column | Description |
|---|---|
| `trophic_guild` / `body_size_mm` / `habitat_eunis` and `microhabitat` | **The value.** Explicit, species-specific evidence only. |
| `*_indirect` | Values that did not meet that standard, kept with their reason |
| `*_evidence_type` | `direct` (observation or field study) or `experimental` (laboratory feeding trial) |
| `*_note` | Why a value was demoted, or what qualifies it, e.g. "body size of the target species not available; the value reported in the source is for *Friesea major*" |
| `*_n_docs` | Species-specific documents behind the answer (0 = no species-specific evidence) |
| `*_sources`, `*_qa_answer` | Source document IDs (PMID / PMCID / Plazi) and the grounded QA answer |
| `*_answer_collection` | The collection whose answer the value was read from |

New in v5:

| Column | Description |
|---|---|
| `trophic_guild_agreed` | Guilds named by both the generative and the extractive reader on the same documents (P24) |
| `trophic_extractive_labels`, `trophic_readers` | What the extractive reader found, and `agree`, `partly agree`, `generative only`, `extractive only` or `neither` |
| `body_size_best_mm`, `body_size_best_source` | The size to use: the species' own Plazi treatment where it disagrees with a QA value read from PMC or Medline, else the QA value, else the treatment's (45 species) |
| `plazi_body_size_mm`, `plazi_body_size_evidence` | Body size read from the species' own Plazi treatment, and the sentence it came from (P8) |
| `plazi_type_locality`, `plazi_type_locality_source` | Type locality, from a "Type locality" section or the holotype line |
| `plazi_habitat_eunis`, `plazi_microhabitat`, `plazi_habitat_evidence` | Habitat from the treatment's ecology and material sections |
| `plazi_treatments` | The Plazi treatment IDs read |

Trophic guilds follow Potapov et al. (2016, 2022). `trophic_guild_potapov` gives the level-1
guild used in the project vocabulary: Herbivores, Detritivores, Microbivores, Carnivores.
`trophic_guild` keeps the subcategory: herbivore and algivore (Herbivores), fungivore,
bacterivore and microbivore (Microbivores), detritivore, predator (Carnivores). One indirect
"omnivore" has no Potapov equivalent and appears only in the subcategory column.

**`habitat_eunis`** uses EUNIS level 1, 2012 letter codes: A Marine · B Coastal · C Inland
surface waters · D Mires, bogs and fens · E Grasslands · F Heathland, scrub and tundra ·
G Woodland and forest · H Inland unvegetated (caves, ice, scree) · I Cultivated and
agricultural · J Constructed and artificial.

**`microhabitat`**: soil, leaf_litter, moss_lichen, deadwood, bark, water_surface,
under_stones, dung_compost.

### Specimen metadata

Geography, collection date and life stage are recorded per specimen in the BOLD source and
are aggregated here per species. They are **not** literature-mined, and are reported
separately for that reason. `bold_habitat` is BOLD's own field-recorded habitat, which
gives an independent reference against which the literature-mined `habitat` column can be
compared.

| Column | Description |
|---|---|
| `bold_n_specimens` | Barcode records for the species |
| `bold_life_stage`, `bold_habitat`, `bold_sampling_protocol` | As recorded by the collectors |
| `bold_country`, `bold_province`, `bold_coord`, `bold_elev_m` | Collection geography |
| `bold_collection_dates` | Year range of collection |
| `bold_biome`, `bold_ecoregion` | Biogeographic context |

## Results at a glance

| | v2 | v3 | v4 | **v5** | v5 indirect |
|---|---:|---:|---:|---:|---:|
| Trophic guild | 40 | 15 | 15 | **36** | 82 |
| Trophic guild, both readers agree | | | | **23** | |
| Body size (QA) | 27 | 15 | 14 | **40** | |
| Body size (Plazi treatment) | | | | **32** | |
| Habitat, EUNIS macrohabitat | | | 106 | **174** | 57 |
| Habitat, microhabitat | | | 106 | **182** | 56 |
| Type locality (Plazi treatment) | | | | **80** | |
| NCBI taxid, species level (verified) | | | **234** | |
| NCBI taxid, genus fallback (verified) | | | **88** | |
| NCBI taxid, family fallback (verified) | | | **8** | |

v3 and v4 were lower than v2 because the reviewers rejected 68% of v2 trophic guilds and 56%
of v2 body sizes. v5 recovers values with the same rules, from better answers: whole
documents read, the answer that states the trait kept, and body size read where it is
written. Body size is known for 45 species from either source; where both give one (27
species) they are identical for 24.

Specimen metadata, newly included: life stage for 281 species, field habitat and
coordinates for all 330, collection year range for 320.

## Evaluation

Both reviews are encoded as test sets, and every version is scored against both. v5 is
scored on the table itself (`score_against_review.py --table`), so the claim check counts.

| | Round 1 (v2 review, 56 cases) | Round 2 (v3 review, 14 cases) |
|---|---:|---:|
| Rejected value no longer assigned, v4 | 49 / 56 (88%) | 12 / 14 (86%) |
| Rejected value no longer assigned, **v5** | **54 / 56 (96%)** | **12 / 14 (86%)** |
| Reviewer's expected value reached, v4 | 41 / 56 (73%) | 9 / 14 (64%) |
| Reviewer's expected value reached, **v5** | **43 / 56 (77%)** | 6 / 14 (43%) |

The v5 answers are new, and most round-2 misses are answers that now word a habitat
differently (leaf litter rather than forest). One is a new, correct value the review file
did not expect: *Entomobrya handschini* 3.62 mm, from its own treatment, where the reviewers
had rejected a size belonging to *E. maroccana*. For habitat, the reviewers checked all 128
species with habitat information in the second round.

**The curators' check of v5.0.1** (Matteo Montagna and Paola Costagliola, 11 December 2026,
[`review_check_v5_2026-12.csv`](review_check_v5_2026-12.csv)): 33 species, each trait judged
against the sources. This is the first precision figure on values no earlier review saw.

| | Right | Partly | Wrong | Judged |
|---|---:|---:|---:|---:|
| Trophic guild | 16 (80%) | 3 | 1 | 20 |
| Body size | 20 (95%) | | 1 | 21 |
| Habitat | 27 (82%) | 5 | 1 | 33 |

v5.1.0 fixes 7 of the 12 values they flagged, and changes none of those they judged right
(`python scripts/score_check_v5.py`): diatoms and biofilm count as Microbivores at Potapov
level 1, as they assigned them; the fungus keyword "mold" no longer matches inside a name
(*Neanura moldavica*); "is fungivorous and detritivorous" is read as a diet; a plant named as
where the animal was ("under trees such as *Betula costata*") is not taken for the subject of
the sentence; and `body_size_best_mm` prefers the species' own treatment to a paper's figure
caption (*Neelus koseli*). The five still open are habitats the QA answer itself words
differently from the sources (a grassland it does not name, a "rotten wood" they reject).

**Diet searched by hand for 35 species** (Matteo Montagna and Paola Costagliola, December
2026, [`review_trophic_35species_2026-12.csv`](review_trophic_35species_2026-12.csv)): species
for which v3/v4 found no diet, searched in Google Scholar and the catalogue's references. They
found a diet for 12; 11 of those 12 references are not in PMC or PubMed, so SIBiLS cannot
reach them. v5 agrees with them on 4, differs on 1 (*Desoria olivacea*: algae in the gut
contents in v5, fungi in their reference) and has none for 7; for the 23 where they found
nothing, v5 gives a diet for one (*Proisotoma minima*, "a primary decomposer that feeds on
litter and some fungi"), which they have been asked to check.
`python scripts/score_trophic_35species.py`

**D10.3 benchmarks** ([kybele-d103-evaluation](https://github.com/steninidak/kybele-d103-evaluation)).
All 288 questions were asked the way this pipeline asks them, and the value it stores is
scored, September (v4 pipeline, production QA) against December (v5, development QA):

| | September | **December** |
|---|---:|---:|
| Body size, 60 | 23 correct, 0 wrong | **55 correct, 1 wrong** |
| Habitat, 55 | 24 correct, 1 wrong | **51 correct, 2 wrong** |
| Species diets, 81 | 40 correct, 10 wrong | **57 correct, 14 wrong** |
| Genus diets, 21 | 20 correct, 1 wrong | 15 correct, 2 wrong |
| A value for a trait the source does not document, 60 | 0 | **0** |

Most of the 14 "wrong" species diets are a real diet of the species other than the one in
that question's gold document (*Folsomia candida* eating fungi). Runs and scores:
[`results/d103_pipeline_v5/`](results/d103_pipeline_v5/),
[`scripts/score_pipeline_on_d103.py`](scripts/score_pipeline_on_d103.py),
[`scripts/evaluate_d103_actions.py`](scripts/evaluate_d103_actions.py) (P7, P8, P24).

**BOLD field habitat (P10).** 110 of 265 v5 habitat classes are confirmed by a BOLD record of
the same species (42%), and 89 of 123 species have at least one class confirmed (72%). This
is a lower bound on precision: BOLD records only where the barcoded specimens were caught,
and most unconfirmed classes come from regional checklists listing every land-use type.
[`results/habitat_vs_bold_v5.csv`](results/habitat_vs_bold_v5.csv)

[`review_adjudication_2026-09.csv`](review_adjudication_2026-09.csv) ·
[`review_adjudication_2026-10_v3.csv`](review_adjudication_2026-10_v3.csv)

The gap between the two is informative. Removing a wrong value is something extraction can
do on its own. Recovering the *right* value often cannot be done from a cached answer,
because the answer summarises the document rather than reproducing it, whereas the
reviewers were reading the full sources. Those cases need the question re-asked against the source text, which
is the next step rather than a limitation of the approach.

## Reproducing

```bash
scripts/collembola_species_traits.py                      # diet, size, habitat (SIBiLS QA)
scripts/collembola_species_traits.py --traits trophic_ext \
    --checkpoint-dir results/checkpoints_species_v3_ext    # diet by the extractive reader (P24)
scripts/mine_plazi_treatments.py --species-csv collembola_species_traits_v4.csv \
    --out results/plazi_treatment_traits.csv               # Plazi treatments (P8)
scripts/rebuild_traits_v5.py                              # the table, with the claim check (P7)
scripts/collembola_trophic_batch.py --skip-classifier \
    --checkpoint-dir results/checkpoints_genus_v2 \
    --output results/collembola_trophic_guilds_v5.csv      # genus table
scripts/score_against_review.py --version v5 --table collembola_species_traits_v5.csv
scripts/score_habitat_vs_bold.py --table collembola_species_traits_v5.csv
scripts/run_pipeline_on_d103.py --bench <kybele-d103-evaluation> --out results/d103_pipeline_v5
scripts/score_pipeline_on_d103.py --bench <kybele-d103-evaluation>
scripts/evaluate_d103_actions.py --bench <kybele-d103-evaluation>
```

`rebuild_traits_v5.py` reads the per-species QA answers cached under
`results/checkpoints_species_v3/`, chooses the answer each trait is read from again, and
applies `scripts/trait_extraction_v5.py`, so the rules can be changed and re-scored without
re-querying anything. The QA service is
[BioMoQA-RAG](https://github.com/sibils/BioMoQA-RAG) at `0776068`, as deployed at
https://qa.dev.sibils.org/api. Checkpoints and
the BOLD source file are not in the repository; the BOLD dataset belongs to BOLD, and the
checkpoints regenerate from a full run.

## Method

![Pipeline](pipeline.png)

For each species and trait, retrieval **requires the full binomial as an adjacent phrase**
(genus + specific epithet linked) across Medline, PMC and Plazi, so the specific epithet
alone can never match a different organism sharing it (*polaris* → the stonefly
*Arcynopteryx polaris*; *gibbosa* → the snail *Chilina gibbosa*). Trait-relevant terms are
added as a ranking boost. PMC is searched in full text. A SIBiLS QA answer is produced from
exactly those documents (diet and habitat: Qwen3.8-27B reading whole documents; body size:
the extractive BioBERT reader), and claim-level extraction derives the structured values
described above.
NCBI taxids come from E-utilities, searched on the exact scientific name. A hit is accepted
only if NCBI returns that same name within Collembola; otherwise the species is looked up under
its synonyms, as in the name reconciliation of milestone M10.1: synonyms recorded by NCBI, then
the accepted name and homotypic synonyms in the Catalogue of Life. Heterotypic synonyms are
not used, because the Catalogue of Life files misidentifications among them ("*Orchesella
villosa* Ionesco, 1915" is a misapplication of the name to *O. multifasciata*, not the valid
species NCBI holds); following them would have given eleven species the taxid of another
species. Only *Willowsia buski* (NCBI: *W. buskii*) resolves this way. After that the genus,
then the family recorded in BOLD, is tried under the same check; if nothing verifies the taxid is `N/A`. Until October 2026 the first hit
of a bare search was accepted, and for species absent from NCBI, NCBI matches single words
instead: ten species received the taxid of an unrelated organism sharing the epithet
(*Halisotoma arenicola* → the lugworm *Arenicola*, *Tetracanthella brachyura* → the crabs,
Brachyura). Bachir Balech identified these. The taxid was never used for retrieval, which is
keyed on the binomial, so no trait value was affected.

If no document mentions the full binomial, the trait is left blank. No information from a
different taxon is ever assigned to a species.

## Known limitations

Read the QA answer and follow the source IDs before relying on any value.

- **Sparse where the literature is silent.** Most species have documents that mention them,
  typically Plazi taxonomic treatments, that never state diet or size. Those rows are empty
  rather than borrowing from a congener. This is deliberate.
- **The QA answer can overstate its source.** The claim check (P7) finds the words of each
  value near the species in the cited documents, which catches a habitat or diet taken from
  another organism, but it is lexical: it cannot tell a statement from a passing mention.
- **New values are not yet reviewed.** v5 assigns more values than v4 from new answers; the
  review sets cover the v2 and v3 values. A random-sample review of v5 is the missing
  precision figure on new data.
- **Genus-level remarks.** A diet stated for a genus or subfamily can still be read as the
  species' own when the answer words it as such (*Mesaphorura krausbaueri*). In the genus
  table, *Podura*'s "predator" rests on an answer that inverts who preys on whom.
- **Body size** comes from two sources that mostly agree (24 of 27); a treatment can give a
  redescription's range rather than the original description's.
- **Habitat is multi-label and keyword-derived.** Categories resting only on a general term
  ("coastal", "marine") rather than an ecological descriptor are routed to `habitat_indirect`.
- **NCBI taxid**: `genus_fallback` means the species name is not in NCBI Taxonomy, and
  spelling variants fall back too (*Willowsia buski* vs NCBI *W. buskii*). 25 of the 26
  BOLD/NCBI family conflicts are one systematic disagreement: BOLD follows the newer
  classification that raises Lepidocyrtidae, Orchesellidae and Seiridae to family rank,
  while NCBI keeps them within Entomobryidae.

## Provenance

Every value carries the QA answer it came from, the number of species-specific documents
behind it, and the source document IDs. No manual curation was applied to the values in
this file; the reviewers' corrections informed the extraction rules, not the individual
cells.
