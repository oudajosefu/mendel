# Mendel architecture

Mendel is a local-first web app. A Python process (standard library only, plus the `bcftools`/`htslib`/
`samtools` command-line tools) imports a person's sequencing files, runs analyses, and serves a single-page UI
on `127.0.0.1`. Genomes never leave the machine; the optional Ask AI sends only what an AI looks up, to a provider
the user chose. No Java, no third-party Python packages: published
algorithms (PharmCAT's named-allele matcher, HaploGrep's Kulczynski classifier, supervised admixture, a
meiosis simulator) are re-implemented natively against their open data.

## Principles

1. **Local-first and private.** No telemetry. No API call carries a genotype, except Ask AI, which the user
   sets up with their own provider and which sends only what its tools return, for the people and sections the
   user allowed. Reference data is downloaded as whole generic files (identical for every user). Literature links
   are plain hyperlinks the user chooses to open.
2. **Sources are read-only.** Imports copy the small VCFs into `data/genomes/<id>/` and never write
   next to the originals (no index files, no temp files). FASTQs are only streamed.
3. **Honest evidence.** Every reported result carries an evidence grade and its limitations.
   "Not found" is only said where the region was actually covered; otherwise "not assessed".
4. **Layered disclosure.** Simple view first, details on demand, an Advanced view for professionals.
   Sensitive categories (APOE, hereditary cancer, adult-onset neurological, polygenic scores,
   unexpected family relationships) are opt-in.
5. **Few dependencies.** Python standard library + bcftools/samtools/htslib (Claude in Ask AI also needs the
   official `anthropic` SDK; other AI providers use the standard library). Third-party engines that would
   need raw reads (T1K for HLA, a CYP2D6 copy-number caller, ExpansionHunter) are documented as optional
   future add-ons; their results are reported as "not assessed" today.

## Layout

```
mendel/
  core.py        paths, run()/lines(), Genome registry, Genome.genotypes() lookup
  ingest.py      import: sniff files, copy, normalise (bcftools norm), csq, ClinVar, sex, QC
  kb.py          setup(): reference FASTA, Ensembl GFF3, ClinVar, kb.sqlite (+ module kb_step()s)
  analyze.py     runs per-genome modules (run(g)) and family modules (run_family(gs))
  variants.py    shared: annotated-variant query, MANE consequence, ClinVar gating, quality flags, CDS coverage
  health.py      ACMG SF v3.3 findings + opt-in risk alleles        (kb: health_sf; data/acmg_sf.json, risk_alleles.json)
  carrier.py     ACMG 2021 Tier-3 + Levantine carrier screen       (kb: carrier_genes, carrier_guardrails)
  pgx.py         native PharmCAT-compatible star-allele caller     (kb: pgx_sites; resources/pgx/*.json)
  traits.py      evidence-graded traits, ABO, RhD                  (kb: traits_catalog, traits_variants)
  haplogroups.py mtDNA (PhyloTree 17) + Y (YFull/YBrowse)          (kb: haplogroups_*)
  ancestry.py    regional-cluster supervised admixture (AADR HO)   (resources/ancestry/)
  prs.py         PGS Catalog scores, gnomAD-calibrated             (kb: prs_scores, prs_sites)
  roh.py         runs of homozygosity, F_ROH (bcftools roh)        (resources/roh/panel.tsv.gz)
  family.py      kinship (KING-robust), trios, Mendel errors, sibling inheritance map (HMM)
  couple.py      exact Mendelian couple risks + meiosis simulator (off by default) + validation against real children
  explorer.py    search + gene/condition/region views              (kb: explorer_*)
  chromosomes.py chromosome view: bands, result marks, windows down to the DNA letters  (data/cytobands.json)
  ai.py          Ask AI: tools, consent enforcement, prompts, budgets, routes (provider-neutral)
  ai_claude.py   Ask AI provider: Claude via the anthropic SDK (web search/fetch, effort, fallbacks)
  ai_openai.py   Ask AI provider: any OpenAI-compatible chat API, standard library only
  stats.py       Ask AI's exploratory mode: exact and large-sample tests and their charts, standard library only
  server.py      ThreadingHTTPServer on 127.0.0.1, JSON API, static files, uploads
  api.py         feature routes (imports modules lazily)
web/             the UI: React and TypeScript in src/ (App.tsx: shell and routes; pages/; access.tsx: opt-ins; ai.tsx:
                 Ask AI's conversations; figures.tsx; chromosomes.tsx, viewer.tsx, viewer-detail.tsx: the chromosome
                 view; places.ts: the genes and variants an answer names; md.ts; glossary.ts: the terms that ui.tsx
                 marks on the page; store.ts: the state outside React),
                 built by Vite into dist/ (committed, so running Mendel needs no Node.js; served by server.py)
data/            personal: genomes/<id>/{meta.json,input.vcf.gz,variants.vcf.gz,sv.vcf.gz,cnv.vcf.gz,results/*.json},
                 settings.json (the app's settings, core.settings(); Ask AI's keys stay in ai/settings.json),
                 ai/conversations/<id>.json (the Ask page's saved conversations)
resources/       downloaded: ref/GRCh38.fa.gz, ensembl/*.gff3.gz, clinvar/, kb.sqlite, tools/
```

## Core contracts

* `core.Genome(gid)`: `.name`, `.sex` (`'male'|'female'|None`), `.gvcf` (original calls incl. reference
  blocks), `.variants` (alt-only, normalised, biallelic, annotated with `INFO/BCSQ` from
  `bcftools csq --local-csq` and ClinVar `INFO/CLNSIG, CLNREVSTAT, CLNDN, CLNSIGCONF, CLNVID, GENEINFO,
  CLNVC`), `.sv`, `.cnv`, `.result(key)`, `.save_result(key, obj)`, `.ploidy(chrom,pos)`.
* `Genome.genotypes(sites, min_dp=0)` — sites are `(chrom, pos, ref, alt)` (GRCh38, Ensembl names,
  normalised). Returns `{site: {'dosage': 0..ploidy|None, 'ploidy', 'state': 'alt'|'ref'|'other'|'nocall',
  'dp', 'gq', 'filter', 'gt'}}`. `ref` comes from a covering gVCF reference block. Male non-PAR X/Y are
  haploid regardless of how the file coded them.
* `kb.connect()` → sqlite3 connection (Row factory) to `resources/kb.sqlite`. Base tables:
  `genes(id, symbol, name, chrom, start, end, strand, biotype, hgnc, mane)` and
  `clinvar(vid, chrom, pos, ref, alt, gene, sig, stars, conditions, type)` (non-benign, non-VUS records).
  Modules add their own tables via `kb_step(db)`.
* `kb.stars(revstat)` → ClinVar review stars (0–4). `kb.fetch(url, dest)` → cached, atomic download.
* `core.difficult(chrom, pos, end=None)` → GIAB v3.6 tags overlapping a position: `'lowmap_segdup'`
  (paralogs / low mappability), `'repeat'` (tandem repeats, homopolymers), `'difficult'` (any difficult
  stratum). Use it to lower confidence of calls and to mark genes as only partially assessable.
* `core.refseq(chrom, start, end)` → reference bases (validate curated definitions: REF must match).
* `core.block_depth(path)` → the bcftools query snippet for gVCF block depth (providers differ:
  `INFO/MinDP` in older Sequencing.com files, `FORMAT/MIN_DP` + `FAIL` filter + `./.` blocks in newer ones).

* `variants.query(g, regions=None, include=None, pad=0)` → list of variant dicts in the shared shape
  below (MANE consequence picked from `INFO/BCSQ`, ClinVar block with stars/plp/conflicting flags,
  quality `flags` + `confidence` high|medium|low incl. GIAB tags). `variants.tier(v)` → `'finding'`
  (ClinVar P/LP, ≥2 stars, no conflict) | `'possible'` (1 star) | `None`.
  `variants.cds_coverage(g, symbols)` → per gene `{cds_bp, certified_fraction, paralog_fraction}`
  (MANE CDS ±2 bp; certified = PASS variant or reference block with depth ≥ 8).
  `variants.gene_rows(symbols)` → kb `genes` rows (protein-coding) by symbol; `variants.LOF` consequence names.

## Result envelope

Every per-genome module returns a JSON-serialisable dict saved to `results/<module>.json`:

```json
{
  "summary": "one or two plain-language sentences",
  "items":   [ ... module-specific findings ... ],
  "limitations": ["what this analysis cannot see", "..."],
  "sources": [{"name": "ClinVar", "version": "2026-11-02", "url": "https://..."}],
  "_meta": {"seconds": 12.3, "at": "..."}            // added by analyze.py
}
```

Every finding that refers to a variant uses the shared variant shape:

```json
{"chrom": "7", "pos": 117559590, "ref": "ATCT", "alt": "A", "rsid": "rs113993960",
 "gene": "CFTR", "hgvs_c": "c.1521_1523del", "hgvs_p": "p.Phe508del", "consequence": "inframe_deletion",
 "zygosity": "het|hom|hemi", "dp": 34, "gq": 99, "filter": "PASS",
 "clinvar": {"vid": 7105, "sig": "Pathogenic", "stars": 3, "conditions": "Cystic fibrosis"},
 "confidence": "high|medium|low", "flags": ["indel in homopolymer", "low depth"]}
```

Module-specific `items` are documented at the top of each module file.

## Couple simulator interfaces

* `traits.SITES` + `traits.predict(dosages, sex)` (pure, fast) and `traits.phase_hint(phases)` (keeps known
  haplotypes such as ABO/TAS2R38 intact for unphased parents).
* `prs.load(id)`, `prs.score_dosages(id, dosages, ploidy)`, `prs.reference(id, sites, ploidy, group)`,
  `prs.zscore(id, dosages, ploidy, group)`.
* `couple.partners(a, b)` → `(father, mother, kinship)` or ValueError; `couple.tendency(father, mother, id, gates)` → one
  trait's spread among possible children (see the module docstring; `{id, trait, locked}` when it needs a locked section),
  `couple.traits_search(q)`. GWAS tendencies reuse `ai.trait_scope()` and `ai._open_sites()`, so the couple planner and
  Ask AI lock the same traits and sites.
* `couple.phase(g, sites)` phases a person by transmission when both parents are imported;
  `couple.trusted(site, call)` is the genotype-trust rule (PASS, depth ≥ 8, no indel in a GIAB repeat).
* The simulator (`couple.simulate`, `couple.examples`) runs only while `couple.simulator()` is true: the user turned it
  on in the planner after a patent notice (`data/settings.json`) or Mendel started with `MENDEL_SIMULATE=1`
  (`docs/RESEARCH.md` §5.8). It only adds simulated example children; `/couple` and Ask AI's couple tools stay exact.

## API (all JSON, under `/api`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/genomes` | list genomes with status, sex, QC |
| GET/DELETE | `/genomes/<id>` | metadata / delete everything for that person |
| GET | `/genomes/<id>/results/<module>` | cached module result |
| POST | `/upload?name=&filename=` | raw-body VCF upload (streamed), then import + analyse in background |
| POST | `/import` `{path, name}` | read-only import from a local folder/file path |
| GET | `/family` | relatedness, trios, sibling inheritance maps |
| GET | `/couple?a=&b=` | exact chances for two genomes' possible children |
| GET | `/couple/tendency?a=&b=&trait=&unlocked=` | one polygenic tendency (curated `PGS…` id or GWAS trait/condition id) among the couple's possible children; `unlocked` = `health,apoe` opened for the couple |
| GET | `/couple/traits?q=` | traits a tendency can be shown for (curated scores, GWAS traits and conditions, a gene's traits), with the opt-in each needs |
| GET/POST | `/couple/simulator` `{on}` | whether the simulator is on (`forced` by `MENDEL_SIMULATE=1`) / turn it on or off |
| GET | `/couple/examples?a=&b=&seed=` | simulated example children (sex, traits, inherited stretches per chromosome); 404 while the simulator is off |
| GET | `/search?q=` | conditions, genes, traits, rsIDs |
| GET | `/gene/<symbol>?genome=` | gene card + the person's variants + known ClinVar variants + coverage |
| GET | `/condition/<id>?genome=` | condition card + linked genes + the person's relevant variants |
| GET | `/region?genome=&chrom=&start=&end=` | variants in a window |
| GET | `/chromosomes` | the ideogram: every chromosome's length, centromere and cytogenetic bands |
| GET | `/chromosomes/marks?genome=&unlocked=` | where a person's results sit, and how many copies of each chromosome they have |
| GET | `/chromosomes/view?genome=&chrom=&start=&end=&unlocked=` | one window: genes, marks, the person's variants, read confidence, known records, DNA letters and codons, as much as its width allows |
| GET | `/chromosomes/locate?q=&genome=` | where a gene, rsID, band, chromosome or position is (several, comma-separated) |
| GET | `/ai/status` | AI providers, readiness, models (never keys), depths |
| POST/DELETE | `/ai/settings` | save a provider's key/address/models (checked with the provider) / forget them |
| POST | `/ai/models` `{provider, base_url}` | model ids an OpenAI-compatible endpoint offers |
| POST | `/ai/ask` | `{question, people: {id: [consents]}, family, couple, couple_gates, provider, model, depth, mode, history, planner, shown}` → NDJSON stream |
| GET | `/ai/conversations` | the saved Ask page conversations, newest first: id, title (the first question), who, needs, questions, updated |
| GET/POST/DELETE | `/ai/conversations/<id>` | one conversation as the page saved it (`{who, needs, turns}`) / save or replace it / delete it |

POST/DELETE require the header `X-Mendel: 1` (CSRF guard); the server rejects foreign `Host` headers
(DNS-rebinding guard) and listens on 127.0.0.1 only. Pages requested as `localhost` or `[::1]` are redirected to
`127.0.0.1` (the API answers on all three): the browser keeps the opt-ins per address, and Ask AI sends them with
each question.

## Chromosome view

`chromosomes.py` serves one person's genome as chromosomes; nothing is saved. In the UI, `chromosomes.tsx` holds the
shared parts (the bands, the drawing of a chromosome and of the karyogram, and `Chip`, the button that names a place),
`viewer.tsx` the viewer and `viewer-detail.tsx` what it says in words and the DNA letters. A viewer's state (the stretch
in view, what is loaded and selected) lives in a controller outside React, as the store does: a drag changes it many
times a second, and only the tracks follow every frame. It is drawn in three places: the Chromosomes page
(`pages/chromosomes.tsx`: `#/chromosomes`, and `#/region`, which it replaced), a quick look that opens over any page
(`QuickLook`, a modal `<dialog>`: any element with `data-cv="<target>"` opens it, and `Chip` makes one), and the map
under an Ask AI answer (`AnswerMap`).

* **Bands.** `data/cytobands.json`: the 862 bands of chromosomes 1-22, X and Y (NCBI's ISCN 850-band ideogram as in
  UCSC's hg38 `cytoBand` table), 1-based inclusive; the last band of a chromosome ends at its length.
* **Marks** (`marks(g, unlocked)`): where the person's results sit, read from the result files: health findings and
  risk alleles, carrier results, traits, medication genes, runs of homozygosity, the two lineages, and as context the
  genes each panel screened. Results keyed by gene are placed with the `genes` table.
* **A window** (`view()`, the explorer's envelope) carries what its width can hold: protein-coding genes at any width;
  every named gene up to `CODING` (5 Mb); exon structures, the variants that change a protein or are classified in
  ClinVar with a density of all of them, ClinVar's pathogenic records, GWAS sites with the person's risk-allele counts
  and SV calls up to `KNOWN` (3 Mb); every variant, the stretches read confidently (`reads()`: PASS variant, reference
  block with depth >= 8, or read without confidence) and GIAB's difficult regions up to `DETAIL` (400 kb); the
  reference letters and the codons of the MANE transcripts (`codons()`, standard and mitochondrial code, either strand,
  split by introns) up to `LETTERS` (12 kb). The page asks for the window it shows plus a margin at the same level.
* **Copies.** `copies(g)` gives 2, 1 (a male's X and Y, mitochondrial DNA) or 0 (a female's Y) per chromosome. With
  both parents in Mendel and `family` unlocked, each heterozygous variant gets `copy` 0 (paternal) or 1 (maternal) when
  that parent was seen to carry it and the other could not have passed it on (`origin()`); otherwise it has none, and
  the page draws it astride the two lanes. Sister chromatids are a drawing only: they are identical.
* **Opt-ins.** The page sends the viewer's unlocks (`unlocked=health,apoe,roh,family`) and the server leaves out the
  rest before answering: variants and ClinVar records in genes flagged sensitive (`health`) or at the APOE locus
  (`apoe`), as on the gene page; GWAS sites and trait names under Ask AI's rules (`ai._open_sites`, `_open_traits`); marks
  by their section; the density of a wide window where a gene is locked; the parents' ids. `locked` names the opt-ins
  that could hide something in the window, from public facts only, and the summary gives no count while anything is
  locked. A modal dialog makes the Access menu unreachable, so the viewer asks for an unlock itself, with the same notice.
* **Finding a place** (`locate()`): a chromosome, a band or arm, a position or region, an rsID (ClinVar, the GWAS
  Catalog, Mendel's trait and medication sites, else the person's own variant file) or a gene symbol or alias, with a
  `frame` that shows it in context (its gene, or itself with a margin).

`python3 -m mendel.chromosomes` re-checks the bands against the reference, the translation of known genes on both
strands, the opt-in rules on every imported genome and, in trios, that each traced variant is carried by the parent it
was traced to. The research behind the design is in `docs/RESEARCH.md` §13.

## Ask AI

`ai.py` is provider-neutral: request validation (`Job`, `Scope`), the system prompt, depth presets (`DEPTHS`: tool and
search budgets, effort, a cost cap, and for Expert a review turn), the tools and the routes. A provider module
(`PROVIDERS`) exposes `ID`, `LABEL`, `status(cfg)`, `configure(cfg, body) -> (cfg, note)`, `reason(error)` and
`run(job, emit)`; `run` owns its agent loop because message formats differ, and calls `job.toolbox.call(name, args)` for
every tool call. Adding a provider means adding one module and one entry in `PROVIDERS`.

Tools (`TOOLS`, JSON-schema specs converted by each provider): `get_results` (a person's module result, compacted, with an
optional `focus`), `search_knowledge`, `gene_details`, `condition_details`, `scan_trait` (all GWAS Catalog sites of a
trait with the person's genotypes), `lookup_genotypes` (rsID or GRCh38 position), `find_variants` (bcftools filters over
the whole genome, genes or a region), `family_relationships`, `couple_report`, `child_genotype_odds` (exact child
genotype distributions by sex, nearby sites as phased haplotypes via `couple.phase`/`_gametes`), `search_literature` and
`read_article` (Europe PMC). `Toolbox` validates arguments (streamed tool inputs are not validated by the APIs), keeps the
budget, reports progress and caps each result (`fit`: shorter lists and strings, notes and caveats (`PROTECT`) cut last
and only at a sentence, then the least important fields left out, the person's own data last; always valid JSON, and a
`shortened` entry names what was cut so the model asks again with `focus`). Results point to Mendel's curated result for
a gene or site (`see_also`), carry the carrier panel's labels for uncertain, milder or low-penetrance alleles, a caveat for
calls in paralogous sequence or indels in repeats, and the study (author, year, PMID) behind each GWAS association.

Consent is enforced server-side on every tool result: the client sends, per person, `ai` plus the sections the viewer
unlocked (`health`, `apoe`, `prs`, `roh`) and the shared `family`/`couple` decisions. The UI keeps these in the browser
(`consent:<id>:<section>`, `consent:all:family|couple`, `consent:<father>+<mother>:<section>` for a couple, Ask AI's
`consent:<id>:ai:<provider>`); the top bar's Access menu (`web/src/access.tsx`) lists and changes all of them.
Every agreement, Ask AI's included, is asked in that menu (`askUnlock`), never with `window.confirm()`, which embedded
browsers dismiss unseen. Sections pass an allowlist (`KEEP`:
no export-only tables, no relatives' ids; parental origin needs `family`). `redact()` drops items flagged `sensitive`
without `health` and anything about APOE/Alzheimer without `apoe`, silently: a count of withheld items would reveal a
finding, so tools add a note that depends only on what is locked. Sections behind their own gate raise
`ToolError('Withheld: …')`, which tells the model not to look for the data another way. Every GWAS site and genotype
look-up passes `_site_lock()` before anything is genotyped: the APOE locus and any site a GWAS study ties to Alzheimer
disease or its markers (`APOE_RX`: amyloid beta, tau, sTREM2, mild cognitive impairment, memory decline) need `apoe`;
genes linked to hereditary cancer or neurodegeneration, ClinVar pathogenic records for such conditions and sites any
study ties to a sensitive or proxy trait (`PROXY_RX`: pre-cancers, screening results, PSA levels, cancer treatment and
its outcomes) need `health`, except the curated trait sites the Traits page shows without an opt-in (there an
association whose own trait needs an unlock is reduced to the genotype and a pointer to the curated result,
`_open_traits`). A study counts by the trait ids it is mapped to and by its own names, reported trait and EFO label
(`_study_needs`; `EXPLICIT_HEALTH`/`EXPLICIT_APOE` list the names no rule recognises, from a sweep of all GWAS Catalog
labels). The APOE unlock covers only its own words: a name such as 'frontotemporal dementia' needs both (`_label_need`).
Nearby GWAS associations in `gene_details` need `health`, as on the gene page. Variant
records (gene details, condition details, variant filters) leave out a variant ClinVar classifies as pathogenic or
conflicting for a condition that needs an unlock and drop such condition names from the rest (`_open_records`), and
every count is taken over what the viewer may see. Structural calls pass `_open_sv()` (loss-of-heterozygosity calls need
`roh`). Without `family`, traits are recomputed without the parents' genomes, family-derived wording is removed
(`PARENT_TEXT`), phase is 'unknown' and the couple report leaves out the kinship coefficient. Without `health`, the
carrier section is screening status only: opt-in genes stay 'withheld', and neither the per-gene result, the finding
counts nor the summary's count of opt-in results is sent, in the section or in the overview. The couple report never includes the check against the couple's children. `python3 -m mendel.ai`
re-checks these rules against the genomes on the machine.

`POST /api/ai/ask` validates everything before streaming (errors are a normal 400), then streams NDJSON: `tool` /
`tool_done` (progress), `note` (progress notes or reasoning summaries), `web` and `sources` (Claude's web search/fetch),
`text` and `cite`, `turn` (`tools` = the text so far was interim, `final` = it is the answer), `phase` (review),
`refusal`, `error`, `unverified`, `planner`, `figure`, `loci` and `done` (usage, cost when priced, model, fallback). `loci`
lists where the genes and variants of a tool result sit (`ai.loci`: sites with their rsID or position and protein change,
gene symbols placed with the knowledge base), taken from the result the model itself received, so nothing a locked
section holds; the page links the answer's first mention of each to the chromosome view and maps them under the answer
(`linkAnswer` in `web/src/places.ts`, `AnswerMap`), and asks `/chromosomes/locate` about italic gene symbols and rsIDs the answer adds. `unverified` lists the answer's
links that no tool result, search or page read returned while answering (compared by PMID, PMCID, DOI or URL), so the
page can flag a source the model may have recalled rather than retrieved. `SYSTEM` asks for every statistic in the answer
to be written `[[text|what it means here]]` (and a term the sentence does not explain, with a third part naming its
Wikipedia article); `md.ts` draws each as a `.gl` button that shows the explanation in the glossary card (`GlossCard` in
`web/src/ui.tsx`), the card that the simple view's glossary marks (`glossary()`: the first mention of each term of
`web/src/glossary.ts` in a card, callout, details box or answer, added after React draws the page) also use. The stream starts with a `job` event (the question's id) and carries a `ping`
after `HEARTBEAT` seconds of silence (long thinking, slow look-ups and retries), since browsers and networks drop a quiet
stream. A client disconnect (Stop, a closed page, a dropped stream) sets `job.gone`; the loop stops at its next step
(`Job.check` before each request, during the stream, and between tool calls: `Interrupted`), so nothing more is spent.
A question that stopped before its answer, after an error too, is kept in memory (`PAUSED`, the newest 6, for an hour;
never on disk). A provider keeps its loop's state in `job.saved` (transcript, phase, turn, a tool batch in progress), and
a turn joins the transcript only with all its results, so `POST /api/ai/ask {resume: id, people, ...}` (`resume()`) goes
on from the last completed step with its budget, figures and retrieved links, while the viewer's provider, people and
unlocks still allow all it was asked with (`_narrowed`; it keeps its own scope). A Continue for a question still finishing
its step after its viewer left (`RUNNING`) waits for it to stop there.

The Ask page saves its conversation (`web/src/ai.tsx`) when a question's `job` event arrives and again when its answer
has ended, places included, to `POST /api/ai/conversations/<id>`: its turns as the page holds them (a running one as
stopped), the genomes it is about (`who`, which must exist) and the union of the unlocks each question was asked with
(`needs`, `unlocksOf` in `access.tsx`: what its answers may tell of). The page lists and opens them (`#/ask?c=<id>`),
showing one only while every unlock in its `needs` is on in this browser, and asks for the agreement otherwise; asking
in a reopened conversation sends its earlier answers as `history`, as always. `ai.forget` deletes a genome's
conversations with the genome. The couple planner's panel is not saved.

Exploratory mode (`mode: 'exploratory'`, from the Ask page; `MODES`) adds a brief to the question (`EXPLORE`: hypotheses
beyond the literature are allowed when labelled, each stated as H1/H0 with its test and side before it is run, effect
sizes with CIs, a multiple-testing correction over the question's tests, supported / not supported / untestable, never
proven) and three tools (`EXPLORE_TOOLS`): `run_statistical_test` (`stats.run`: exact binomial, Poisson and Fisher tests,
chi-square goodness of fit, z, Student/Welch t, Mann-Whitney U by enumeration or Monte Carlo, Pearson/Spearman
correlation, Benjamini-Hochberg/Bonferroni), `test_trait_burden` (a person's GWAS risk alleles for a trait against the
Hardy-Weinberg expectation from the study's allele frequencies, weighted and counted; the score is the planner's,
`couple.gwas_sites`, so the same traits and sites are locked, and it needs the person's `prs`) and `plot_figure` (a chart
of numbers from the look-ups, checked by `stats.ai_figure`). A tool result's `_figures` go to the page as numbered
`figure` events (`{n, figure: {kind: bar|xy|strip|forest, title, caption, series: [{name, style, points: [{x, y, lo, hi,
label, hl, obs}]}], refs, by: mendel|ai}}`) and only their numbers to the model, which places one with a `{{figure N}}`
line (`Figure` in `web/src/figures.tsx`). The `Toolbox` runs only the tools the question offers (`job.tools`), so planner and
exploratory tools stay with their modes; the planner answers in the evidence mode.

Planner mode (`planner: true`, from the couple planner's floating panel) needs the couple consent and exactly the two
partners. The job then offers one more tool, `add_to_planner(trait_id, explanation)` (`PLANNER_TOOLS`, at most
`DEPTHS[...]['traits']` per question), and the prompt gets a brief (`PLANNER`) naming the curated scores and the traits
already on the page (`shown`). The tool computes the spread with `couple.tendency()` under the couple's own unlocks
(`couple_gates`; `prs` is required) and returns it to the model without the partners' own scores unless both have
their polygenic scores unlocked; the full card goes to the page as a `planner` event, with any link in the
explanation that nothing retrieved (`unverified`).
