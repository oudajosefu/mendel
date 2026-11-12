# Mendel — Research Synthesis for an Open, Local-First Personal Genome Platform

*Lead-scientist synthesis · status as of 2026-11-03 · companion to `docs/ARCHITECTURE.md`*

> **Scope.** What an open-source, local-first alternative to Sequencing.com can responsibly offer one family of five (two parents, their daughter and son, and the daughter's partner) from the files they already hold: which features are worth building, how, in what order, and how to validate them.
>
> **Provenance.** This report synthesises nine research sweeps (commercial landscape; clinical reporting; carrier and couple risk; pharmacogenomics; ancestry, relatedness and traits; polygenic scores and the knowledge base; open-source tool stack; technical feasibility on these files and a typical laptop; UX, ethics and privacy), a critic pass that raised six gaps and seven contradictions, and five follow-up investigations that resolved them (reference FASTA; zero-coverage semantics; hom-ref certification threshold; licensing of Illumina special-locus callers at their release tags; GenePeeks/Ancestry offspring-simulation patents). **No genome data was opened to write it.** Everything said about the test family's files comes from a read-only inspection summary, and several checks must still be run locally (§3.10, §12). Web-search budgets ran out during several sweeps; affected facts were verified by fetching primary sources directly, and anything that could not be confirmed is marked *unverified*. Nothing here is medical or legal advice.

**Contents** — 1 Executive summary · 2 Market and science · 3 Data inventory · 4 Feature catalogue · 5 Couple/offspring science and design · 6 Knowledge base and licensing · 7 UX, ethics, privacy · 8 Architecture and tool stack · 9 Roadmap · 10 Validation plan · 11 Risks · 12 Open questions · 13 Chromosome view · References

## How to read this report
- **Evidence grade** (the science behind the *feature*, not our implementation): **Strong** = guideline-backed or replicated clinical evidence; **Moderate** = consistent research evidence with real limits (ancestry transfer, penetrance, assay limits); **Weak** = small effects, inconsistent findings or mostly marketing; **None**.
- **Feasibility with this data**: **Yes** = buildable from files on disk; **Partial** = buildable with stated blind spots or extra steps (e.g., local re-alignment of FASTQ); **No** = needs data we do not have.
- **Tier**: **MVP** (first release), **v2** (next), **Later** (needs legal clearance, more data or more hardware), **Exclude** (will not build, with reason).
- Citations are inline as [n]; see References at the end.

## 1. Executive summary

1. **The raw data is the asset; the reports are not.** Sequencing.com sells 30x WGS in $399/$599/$999 bundles plus apps and a subscription [1][2][4]; what it delivers matches the files used here (FASTQ, a small-variant gVCF, SV and CNV VCFs, a GRCh37 "compatibility" genotype file) [3]. We found no native couple or offspring report. An open, local-first platform can do better on four things that matter: saying exactly what was and was not assessed, free re-interpretation as databases change, family-aware analysis, and privacy.

2. **The gVCF is the source of truth, and its semantics are now settled from source code.** In a bcftools 1.11 `mpileup | call -m -g 0,100` gVCF, a position with no usable reads has *no record at all*; MinDP=0 blocks mean reads were present but at least one base in the block had zero high-quality bases; blocks carry only GT and minimum depth (no GQ, AD or PL), and their GT is copied from the block's first site [179][180][181]. Every result must therefore use a four-state model — **VARIANT / REF_CERTIFIED / UNCERTIFIED / NOT_ASSESSED** — and "no variant found" may be said only for REF_CERTIFIED positions (§3.2).

3. **The reference genome is almost certainly an NCBI GRCh38 analysis set with "chr" stripped, not Ensembl.** The contig set (EBV plus `*_alt`, `*_random` and `Un_*` contigs) matches the NCBI/bwa-kit lineage; Ensembl's primary assembly has no EBV or alt contigs [214][218][217]. Confirm with a one-minute header-vs-`.fai` diff, then use the renamed `GRCh38_full_analysis_set` (861 MB) for normalisation, merging and annotation [216] (§3.3).

4. **The hom-ref certification threshold must be measured, not chosen.** GQ is unusable on reference blocks. Until a family-calibrated threshold t* exists: say "no variant found" only for diploid blocks with depth ≥15 and haploid (male X/Y) blocks with depth ≥6; show depth 8–14 as "covered, lower confidence"; below 8 or gaps as "not checked" (§3.2, §10.3). The current `ARCHITECTURE.md` uses ≥8 for "certified"; we recommend splitting "covered" (≥8) from "certified absent" (≥t*).

5. **MVP medical content** = an ACMG SF v3.3 screen (84 genes) with strict ClinVar tiering, frequency sanity checks and coverage-aware negatives [32][36][39]; a curated, opt-in risk-allele module; PharmCAT-compatible pharmacogenomics (the native named-allele matcher planned in `ARCHITECTURE.md`, validated against PharmCAT 3.4.0) for the 21 genes callable from VCF plus MT-RNR1, with CYP2D6 explicitly labelled partial [88][92]; and carrier screening of the ACMG 2021 Tier-3 genes' SNV/indel layer with explicit "not assessed" labels for SMN1, alpha-globin deletions, CYP21A2, FMR1 and the F8 inversion [61].

6. **Couple feature: exact Mendelian arithmetic now; Monte Carlo "virtual children" only after patent counsel.** The original GenePeeks patents are dead — US 8,805,620 expired 12 Aug 2026 (Official Gazette, 1551 OG 22–23) [242][244]; US 8,620,594 expired 31 Dec 2025 [243][245]; US 10,916,332 expired 9 Feb 2025 [246] — but two later GenePeeks-origin patents owned by Ancestry.com DNA LLC are in force and claim generating many virtual progenies from two parents' sequencing-derived profiles: US 11,545,235 (estimated to 2037) and US 10,658,068 (estimated to 2034) [247][248]. Exact per-variant probabilities give the same answer as simulation for independent single-gene risks, so nothing essential is lost; the meiosis simulator planned in `couple.py` should ship disabled behind this gate (§5).

7. **Illumina's special-locus callers can be bundled — at their tagged releases.** ExpansionHunter v5.0.0 and SMNCopyNumberCaller v1.1.2 are Apache-2.0; Gauchian v1.0.2 is GPL-3.0-or-later; Cyrius v1.1.1 has an Apache LICENSE but GPL source headers (treat as GPL). Only later master branches are PolyForm Strict [227]–[232]. The real blocker is data: all of them need aligned reads, and no BAM/CRAM was delivered — which is why `ARCHITECTURE.md` keeps them as optional future add-ons reported as "not assessed" today (§3.6, §6).

8. **Ancestry references for the Levant are thin.** gnomAD's Middle Eastern genome group was 158 genomes in v3.1 [176]; the CC0 AADR Human Origins release contains present-day Druze, Palestinian, Bedouin, Jordanian, Lebanese and Syrian samples and is on GRCh37 — the same build as the providers' compatibility genotype files [108][109]. Results must be presented as projections onto a named reference panel, with uncertainty (§4.6).

9. **Polygenic scores are v2, opt-in, and framed as absolute-risk ranges.** Median detection rate at a 5% false-positive rate is about 11% across 926 published scores [150]; UK-trained scores retained ~72% of their accuracy in an Iranian-born group [147], and European-derived scores lost ~43% of effect size in Saudi Arabs [148]. Scores must be computed "block-aware" and normalised against a panel that contains Middle Eastern genomes (§4.8).

10. **Local-first must be enforced in software, not promised.** Analysis runs in a process without network access; only whole, public reference files are downloaded, by a separate updater; no per-variant or per-gene lookups ever leave the machine, because variant queries can re-identify people [166]; no telemetry; deletion by key destruction (§7.9).

11. **Disk (~38 GB free) shapes the design more than CPU or RAM.** MVP reference data fits in ~6–8 GB. Full FASTQ re-alignment does not fit (a 30x CRAM is ~35–60 GB plus sort space) and needs a second writable SSD; a targeted k-mer "bait" pass that keeps few-GB mini-BAMs is the v2 path [213] (§3.6, §3.8).

12. **Biggest risks**: false positives from an unvalidated pipeline (40% of DTC raw-data variants failed clinical confirmation [22]); false reassurance from negatives; thin Middle Eastern reference data; sensitive family inferences (relatedness of partners, misattributed parentage); unclear regulatory status of a local interpreter [277]; and patent exposure for offspring simulation (§11).

### What the MVP is, in one paragraph
A local web app (Python stdlib + bcftools, served on 127.0.0.1) that imports each person's gVCF read-only, identifies and enforces the correct reference, builds a per-position callability map, confirms the family structure (sex, relatedness, Mendelian consistency, haplogroups), and produces: an opt-in actionable-findings report (ACMG SF v3.3) with a clinician letter; a carrier report with explicit "not assessed" genes; a couple report using exact Mendelian probabilities (first validated by running the two parents as a couple and comparing with their real children); a PharmCAT-compatible medication report with a safety card; and a condition-first genome explorer (condition → genes → your variants and coverage) grounded in ClinVar, GenCC, MONDO and MedlinePlus — with every result carrying an evidence grade, its limitations and its data versions.

### Decisions this synthesis makes
| Question | Decision | Basis |
|---|---|---|
| Reference FASTA | NCBI `GCA_000001405.15_GRCh38_full_analysis_set` renamed `chrN→N`, `chrM→MT`; use only after an empty diff against the gVCF `##contig` lines | §3.3 [214][216][218] |
| Meaning of absent positions | NOT_ASSESSED (no usable reads, or REF=N) — never hom-ref | bcftools/htslib source [179][180] |
| Hom-ref "no variant found" | Interim ≥15 (diploid) / ≥6 (haploid) block depth; measure t* on the family and a GIAB DNBSEQ benchmark | §3.2, §10.3 [219][220] |
| Consequence annotation | `bcftools csq --local-csq` with the Ensembl 116 GFF3; VEP (Docker, GFF mode) only for HGVS on short lists; no 27.6 GB VEP cache | [184][164][196] |
| Population frequencies | Region-restricted gnomAD v4.1.1 subset keeping AF/AC/AN/nhomalt/grpmax/faf and the `_mid` fields | §4.2, §6 [173][174] |
| Native re-implementations (PharmCAT matcher, HaploGrep classifier, KING-robust, supervised admixture, PGS scorer) | Keep the stdlib-only product, but treat each reference tool (PharmCAT 3.4.0, Haplogrep 3, PLINK 2, fastmixture, pgsc_calc) as a **development-time oracle**: native output must match it on public test sets before release; reimplement from documentation and open data, do not copy MPL/GPL code into a differently licensed codebase | §8.3 [88][117][124][152] |
| Polygenic scoring | Native block-aware dosage extraction with explicit missingness; gnomAD-frequency calibration only for sparse (near-independent) scores; dense genome-wide scores need individual-level reference genotypes | §4.8 [143][144][152] |
| Phasing | Deterministic transmission phasing in `couple.phase()`; a partner without sequenced parents stays unphased (both configurations modelled); no statistical phaser in MVP (Beagle 5.5 is the reference if ever needed; SHAPEIT5's repository was disabled) | [136][137] |
| Special-locus callers | Optional future add-ons; if shipped, only pinned commits of the Apache/GPL release tags — never Illumina master or PyPI `cyrius` | §6 [227]–[241] |
| Offspring Monte Carlo | `couple.py` meiosis simulator ships disabled until a written freedom-to-operate opinion; MVP uses exact enumeration | §5.8 [247][248] |
| Embryo ranking, IQ/behaviour scores, partner-pool ranking | Excluded | [18][19][84][85] |

### Must be done before writing feature code (blocking)
1. Header audit of every gVCF: exact mpileup/call/filter command lines, `##reference`, `MinDP` vs `MIN_DP`, whether a sex file was used (§3.10).
2. Reference identification by `##contig` diff (§3.3).
3. Record census and gap tests on one person: MinDP=0 blocks, GT-missing blocks, merged span vs non-N length, deletion-interior and female-chrY tests (§3.2, §10.1).
4. Per-person mean depth from the gVCF; FASTQ size is a poor proxy (§3.6).
5. Whether the LowDP/LowQUAL/LowGQ filters were applied to reference blocks (§3.2).

## 2. What Sequencing.com and competitors offer — and what is science-backed

### 2.1 Sequencing.com (checked 2026-11-03)
- **Bundles** [1]: Standard $399 (list $539; 7–8 weeks; 5 health areas including a "15,000+ conditions" screen and carrier screening); Comprehensive $599 (list $859; 4–6 weeks; 10 areas, adding heart, brain, medication and drug response, reproductive/hormonal and cancer risk); Professional $999 (list $1,699; 2–3 weeks; 20 areas plus provider, rheumatologist and geneticist reports and a coaching session). Build-your-own tiers cost $399–$999 by number of reports, +$50 expedited, +$200 ultra-rapid, with FASTQ/BAM/VCF downloads at no extra fee [2].
- **Apps and plans**: a marketplace of 100+ in-house and third-party apps — EvE conversion/alignment/calling (Free; $19.99; $399 batch; the Premium listing says it is unavailable pending an upgrade scheduled for Summer 2026) [5]; Genome Explorer v3 (free, with search options and columns gated by plan) [6]; Carrier Status ($29; Absent/Carrier/Affected) [7]; a $129 third-party PGx guide; SelfDecode and Galatea ancestry; GenoPalate nutrition. "Genome Plans" (Free/Plus/Premium/Professional; Professional listed at $129/month on a listing about two years old) add "Health Scan" re-analysis, AI reports and AI chat; kits include a month or a year of Premium [4].
- **Deliverables** [3]: paired FASTQ, a small-variant gVCF, an SV VCF and a CNV VCF; BAM and a mitochondrial-heteroplasmy VCF on request. Its pages disagree on build (GRCh38 vs GRCh37+rCRS), but the inspected files are GRCh38.
- **Claims**: "clinical-grade accuracy (30x depth)" from a US lab with CAP/CLIA badges. We found no FDA authorization or diagnostic claim; the company says genetic results alone are not a diagnosis. The small-variant calls delivered to customers come from bcftools 1.11 (2020). Whether Sequencing.com's own reports use the same calls or a separate clinical pipeline is unknown.
- **Couples**: no native couple or baby report found; its blog discusses HLA "dating" compatibility only.

**Practical action:** ask Sequencing.com for each person's **BAM/CRAM and the mtDNA heteroplasmy VCF** [2][3]. Aligned reads would unlock most of the v2 special-locus work (SMN1, CYP2D6, HLA, repeat loci, heteroplasmy) without local re-alignment and would remove the disk problem in §3.6.

### 2.2 Competitors and what to learn from them
| Product | What it offers | Lesson for Mendel |
|---|---|---|
| 23andMe (owned by the nonprofit TTAM Research Institute after a 2025 bankruptcy sale [13]) | Premium $199 list then $99/yr; FDA-reviewed reports are narrow (BRCA: 3 founder variants; PGx: CYP2C19 ×3, DPYD ×2, SLCO1B1 ×1); breast/prostate/colorectal PRS "powered by 23andMe Research", not FDA-reviewed [8]; an extra opt-in plus tutorial before Alzheimer's, Parkinson's, BRCA and MUTYH results [9] | Opt-in gating with education for sensitive results; be explicit about narrow coverage |
| DNA Complete (Nebula) | $245 (1x) / $595 (30x) / $1,295 (100x); CRAM and VCF downloads; genome browser [10]; an Illinois GIPA class action alleging tracking pixels shared genetic data survived a motion to dismiss (Mar 2026) [12] | Never load third-party scripts or trackers |
| Dante Labs | From $449 + $99/yr Premium; AI "explain in plain English", chat and MCP access; BAM/FASTQ/VCF [11]; third-party reports of long turnaround (low confidence) | AI explanations are on the market; none publish validation |
| Clinical carrier labs (Myriad, Natera, Labcorp/Invitae, IVI/Juno) | ACMG-compliant panels (Myriad up to 274 genes, F8 and FXN added Oct 2025 [14]; Natera with free counselling [15]); special assays for SMN1, FMR1 and alpha-globin; residual-risk figures; partner-matched reports | What a WGS gVCF cannot do (special assays) must be stated and referred |
| Color | Physician-ordered 73-gene panel with counselling [21] | Clinician pathway and counselling access |
| Orchid / Nucleus | Embryo WGS ($2,500/embryo); a Couple Report simulating parental combinations for 10 diseases (listed at $998) [16]; Nucleus Preview couples test ($499/kit) claiming 2,000+ conditions and traits including IQ [17] | Polygenic embryo/child prediction is judged not ready by ASRM (Dec 2025) [18] and is unlawful in the UK [19] — do not copy |
| Genomelink, Promethease/SNPedia | Mostly trait entertainment (Genomelink lists intelligence, personality and political reports and discloses Meta/Google/Microsoft/TikTok trackers [20]); SNPedia is an unreviewed wiki under CC BY-NC-SA | Do not ship low-evidence or stigmatising traits |

### 2.3 How strong is the science?
| Strength | Feature classes |
|---|---|
| **Strong** | Actionable monogenic findings in ACMG SF v3.3 genes [32]; carrier status and Mendelian couple risk (ACMG 2021 Tier 3 = 113 genes; Tier 4 with consanguinity) [61]; pharmacogenomics for CPIC level A/B pairs (PREPARE cluster-randomised trial: clinically relevant adverse drug reactions OR 0.70 with a 12-gene panel) [28]; mtDNA/Y haplogroups; relatedness and pedigree checks [115] |
| **Moderate** | Polygenic risk for a few diseases (several-fold less accurate outside European ancestry [27]); sub-regional ancestry; short-read SV/CNV screening; curated risk alleles (APOE, HFE, F5, LPA) with absolute-risk framing [44] |
| **Weak / none** | Nutrition (DIETFITS found no genotype × diet interaction for weight loss [30]); fitness (ACTN3 genotype vs sport performance OR 1.03 [31]); sleep, skin, personality, intelligence, politics; HLA "compatibility"; polygenic "virtual babies" (expected gains from embryo selection ≈2.5 cm height or ≈2.5 IQ points with wide intervals [25][26]) |

Two facts cut across every feature:
- **Confirmation is mandatory before any medical action.** In one clinical-lab series, 40% of variants in DTC raw data sent for confirmation were false positives [22]; SNP-chip calls of very rare variants had 16% PPV and rare BRCA1/2 calls 4.2% [23]. WGS is far better than chips, but this pipeline is unvalidated.
- **Risk information alone does not change behaviour** (systematic review [24]). The product's value is enabling clinical action and informed decisions, not "motivation".

### 2.4 Where an open, local-first platform can do better
1. **Honest coverage**: every gene page shows what was examined, how much of it was callable, and what this data cannot detect (§3.2, §7.3).
2. **Condition-first explorer**: search a condition → linked genes (with validity grades) → the person's variants and coverage in a browser (§4.9).
3. **Free, continuous re-interpretation**: diff each new ClinVar/GenCC/CPIC release against the family's variants locally, with a dated changelog (§4.11).
4. **Family-aware analysis**: Mendelian QC, transmission phasing, a cascade view, and a couple engine validated on a real trio (§5, §10).
5. **Pharmacogenomics done properly**: PharmCAT with explicit no-calls and named gaps (CYP2D6 structural alleles, HLA) [92][93].
6. **Per-person consent and sensitive-result gating** across five relatives on one machine (§7.5).
7. **Clinician-ready output**: HGVS on MANE transcripts, evidence, provenance and a confirmation recommendation (§4.10).
8. **Privacy by architecture**: no accounts, no servers, no trackers (§7.9).

### 2.5 What we will deliberately not copy
Condition counts as a quality metric ("15,000+ conditions"); intelligence, personality or political "reports"; HLA matchmaking; embryo or partner ranking; nutrition and fitness "DNA diets"; AI narratives without citations or validation; analytics pixels; selling or "sharing for research" by default.

## 3. Data inventory: what the family's files can and cannot support

### 3.1 Files per person
| File | Producer / format | Size | Build | Strengths | Hard limits |
|---|---|---|---|---|---|
| Paired FASTQ | MGI/DNBSEQ, 2×150 bp, gzip | 40–90 GB | — | The only route to read-level evidence (paralogs, repeats, HLA, CYP2D6 copy number, heteroplasmy) | No BAM/CRAM delivered; re-alignment needs disk (§3.6) |
| `snp-indel.genome.vcf.gz` | bcftools 1.11 `mpileup` + `call -m` (multiallelic caller); gVCF blocks `-g 0,100` (INFO `END`, `MinDP`); FORMAT `GT:PL:DP:AD:GQ`; FILTERs LowQUAL (QUAL<10), LowGQ (GQ<10), LowDP (DP<8 autosomes, DP<6 X/Y); `--ploidy GRCh38`; rsIDs from dbSNP | 200–300 MB bgzipped, **no .tbi/.csi** | GRCh38 (labelled "p13"); Ensembl-style names plus alt/random/Un/EBV contigs | Variant calls **and** reference blocks, so hom-ref can be told apart from no-call | Older caller; weak indels in repeats; blocks carry only GT and minimum depth |
| Manta 1.5.0 VCF | Structural-variant caller | ~10k records (DEL, INS, DUP:TANDEM, BND) | GRCh38 | Large deletions/duplications with unique breakpoints | High false-positive rate for short-read SVs; no reads to inspect; repository archived [225] |
| Canvas 1.39 VCF | Copy-number caller, bin-level | ~250 records (CN0–CN5) | GRCh38 | Large copy-number changes | Too coarse for exon-level events, SMN1, alpha-globin `-α3.7`, RHD or CYP2D6 copies [226] |
| 23andMe-format text | "Ultimate Compatibility" genotype subset | ~632k SNPs | **GRCh37** | Interoperability; build-matched to the AADR ancestry panel | SNP-only, no depth or quality; probably derived from the same WGS (unverified), so not independent |

### 3.2 What a bcftools 1.11 gVCF position really means
From the bcftools/htslib 1.11 source (unchanged through 1.25) [179]–[183]:
- **Records exist only where the pileup had reads.** htslib's pileup iterator jumps over read-free positions [180]; mpileup has no gap-filling path; the gVCF block writer flushes a block on a positional gap (the code comment reads "a gap encountered") [179]. A position missing from the file therefore had no read that passed mpileup's filters — or its reference base is N, because `bcftools call` skips REF=N sites unless `-M` is given [182].
- **Read filters.** By default mpileup skips unmapped, secondary, QC-fail and duplicate reads, drops non-proper-pair ("orphan") reads unless `-A`, and uses a minimum mapping quality of **0**, so MAPQ-0 reads in paralogous regions count towards depth [178].
- **FORMAT/DP counts high-quality bases, not reads.** Bases need base quality ≥13 after BAQ; reads carrying a deletion at a position are not counted. A covered position can therefore have DP=0 (e.g., inside a homozygous deletion).
- **Blocks are rebuilt from scratch.** With `-g 0,100` the lowest depth band is 0, so all hom-ref sites with DP 0–99 share one band and a block runs from one variant to the next (or to a gap). The block record keeps only GT (copied from the block's **first** site), the per-sample minimum FORMAT/DP, INFO/END and INFO/MinDP; QUAL is unset; GQ and AD are not written; `call -m` removes PL at ref-only sites [179][181]. A single DP=0 base can therefore mark a whole variant-to-variant stretch as MinDP=0, often with GT `./.`.
- **Tag name.** `MinDP` became `MIN_DP` in bcftools 1.19 [183]; parsers must accept `INFO/MinDP`, `INFO/MIN_DP` and (per `ARCHITECTURE.md`) `FORMAT/MIN_DP`.
- **Ploidy.** `--ploidy GRCh38` makes male X haploid outside the PARs (X:1–9,999 and 2,781,480–155,701,381), male Y haploid, female Y ploidy 0, and MT haploid in both sexes; it understands both `X/Y/MT` and `chrX/chrY/chrM` names [182]. **If no sex file (`-S`) was given, every sample is assigned the last sex in the table (female)** — check the header and the male X genotypes.
- **Filters on blocks.** In `bcftools filter`, a comparison involving a missing value evaluates to false, so blocks without QUAL or GQ cannot fail LowQUAL or LowGQ; whether LowDP (on FORMAT/DP) was applied to blocks must be checked on the files.

**The four-state model (plus one) that every module must use**

| State | Rule | Plain-language label |
|---|---|---|
| VARIANT | Any overlapping record with a non-reference allele in GT (for deletions, the deleted bases); overrides overlapping blocks | "Variant found" (+ confidence) |
| REF_CERTIFIED | Covered only by ref-only records with an all-0 GT, block depth ≥ t (interim **15 diploid / 6 haploid**), FILTER PASS or `.`, and outside GIAB low-mappability/segmental-duplication strata | "Checked — no variant found" |
| UNCERTIFIED | Record present but GT missing, depth below t, filtered, or in a difficult stratum | "Reads present, but not enough good-quality data here" |
| NOT_ASSESSED | No record | "Not checked: no usable reads in this file (or the reference base is unknown)" |
| NOT_APPLICABLE | Female chrY (ploidy 0) | hidden |

**Why 15 and not 8 for "no variant found".** A true heterozygote sequenced at 8 reads shows ≤1 alternate read 3.5% of the time and ≤2 alternate reads 14.5% of the time (binomial, allele fraction 0.5); at 15 reads the figures are 0.05% and 0.37%. Meynert et al. measured 16% of heterozygous SNVs missed at 8x and 95% detection only at ≥13x [219]. A haploid call cannot hide a heterozygote, so ≥6 is adequate for male non-PAR X and Y. gnomAD's "adj" genotype filter uses DP ≥10 and GQ ≥20 for diploid and DP ≥5 for haploid calls [222], and the Medical Genome Initiative notes that universal coverage cutoffs are not established [223]. Because block depth is a *minimum* over long stretches, the stricter threshold may discard much more sequence: a simulation for this synthesis put the certifiable fraction at 90–99.98% at ≥8 versus 48–94% at ≥15, depending on coverage spread (model output, not a measurement). The real fractions must be measured per person (§10.3) and published in each report's provenance. `ARCHITECTURE.md` currently uses depth ≥8 both for `cds_coverage()` "certified" and for `couple.trusted()`; keep ≥8 (with PASS) as the trust rule for *variant* calls and as "covered", but require t* before any "no variant found" statement.

**Couple and PGx engines must treat UNCERTIFIED and NOT_ASSESSED genotypes as unknown**, with population priors — never as hom-ref.

### 3.3 Which reference genome? (resolved, pending one local check)
- Primary-chromosome lengths are identical in every GRCh38 build, so only non-primary contigs discriminate. The gVCF's EBV + `*_alt` + `*_random` + `Un_*` contigs match the NCBI `GCA_000001405.15` analysis-set lineage: `full_analysis_set` (= bwa-kit `hs38a`, 456 contigs), `full_plus_hs38d1` (2,841) and `hs38DH` (3,366) [214][218]. Ensembl 116 `primary_assembly` has 194 sequences and no EBV or alt contigs [217]; UCSC hg38 has 455 contigs and no EBV.
- The NCBI analysis sets hard-mask 49 intervals (14,245,431 bp: both chrY PARs and duplicate centromeric arrays on chr5, 14, 19, 21 and 22) and keep 94 IUPAC ambiguity codes [215]. Contrary to its README, Ensembl 116's chrY contains PAR sequence.
- `bcftools norm --check-ref` will usually **not** discriminate between candidates: masked positions get no records, and IUPAC reference bases become N and are skipped by the caller.
- **Decision procedure**: (a) diff the `##contig` names, lengths and order against the renamed `.fai` of each candidate — an exact match is required; (b) read `##reference=file://…` and `##bcftools_mpileupCommand`; (c) count records inside the 49 masked intervals and compare X-PAR1 depth with autosomal depth (masked Y PARs ⇒ no Y-PAR records and normal X-PAR1 depth).
- **Use**: `GCA_000001405.15_GRCh38_full_analysis_set.fna.gz` (861 MB), renamed `chrN→N` and `chrM→MT`, bgzipped and faidx-indexed — or the 2,841/3,366-contig variant if the header lists decoy/HLA contigs [216]. Refuse to import a genome whose dictionary does not match `resources/ref/GRCh38.fa.gz`. The Ensembl 116 GFF3 (seqids 1–22, X, Y, MT) works for `bcftools csq` on the primary chromosomes [164].
- **Consequence for the couple model**: with the Y PARs masked, all PAR reads align to X, so male PAR variants are called diploid on X and must be modelled as pseudo-autosomal, not X-linked.

### 3.4 How accurate are these calls?
- No peer-reviewed 30x benchmark of bcftools 1.11 exists. A peer-reviewed GIAB comparison at only ~10–14x found bcftools SNV F1 95.67% vs DeepVariant 96.07% [206]. Informal ~29x HG002 benchmarks found bcftools SNV F1 ≈0.994 (close to GATK's 0.994) but **indel F1 0.87–0.94 vs GATK's 0.954**, with 85–88% of bcftools errors in tandem repeats and homopolymers [207]. DeepVariant 1.10 reports SNP and indel F1 ≈0.996 on HG003 [209]. Every pipeline loses accuracy in the 273 challenging medically relevant genes [208].
- DNBSEQ: a 7-platform study found more duplicates on DNBSEQ-T7 (8.77%) and more missed SNVs than NovaSeq 6000, but better coverage of GC-rich sequence [210]. An Illumina-authored comparison reports MGI coverage loss above 60% GC; treat vendor-authored claims cautiously.
- **Implications**: tag every call with GIAB v3.6 stratifications (all-difficult union, homopolymers, tandem repeats, low-mappability/segdup, MHC, KIR, GRCh38 false duplications) [203] — `core.difficult()` already plans this; cap indels in repeats at "low confidence"; never claim the absence of an indel; require clinical confirmation for anything actionable; run the GIAB DNBSEQ self-benchmark (§10.7).

### 3.5 Manta SVs and Canvas CNVs
Manta scores SVs ≥50 bp and documents blind spots: most tandem-repeat expansions or contractions, dispersed duplications, inversions under ~200 bp, and breakends in repeats approaching read or fragment length [225]. Canvas calls are bin-level (~250 per genome). Both repositories are archived and neither can be re-run without reads. Use them as **supporting evidence only**: a large DEL/DUP overlapping a reportable gene's exons is shown as "possible deletion/duplication — confirm by MLPA, microarray or long-read testing"; a private NOT_ASSESSED gap that coincides with a Manta DEL or Canvas CN0 call can be relabelled "both copies likely deleted". Neither can resolve SMN1, alpha-globin `-α3.7/-α4.2`, the RHD deletion, CYP21A2 chimeras or CYP2D6 copy number.

### 3.6 FASTQ: what re-alignment buys and what it costs
- **Compute is fine; disk is not.** bwa 0.7.19 and minimap2 2.31 run natively on arm64 [212]; estimated (unmeasured) 10–20 h (bwa) or 3–7 h (minimap2 `-ax sr`) per 30x genome on 10 cores. A 30x CRAM is ~35–60 GB plus sort space, against ~38 GB free. bwa-mem2 index construction needs ~28N GB of RAM (~87 GB for GRCh38) [211]; DRAGMAP is x86-only and needs 64 GB; DeepVariant has no native arm64 build.
- **Future path: k-mer baiting into mini-BAMs.** Stream each person's FASTQ once (read-only) through BBDuk (k=31; keeps pairs together; ~20 bytes per reference k-mer) [213], baiting: target loci ±1–2 kb (SMN1/2, CYP2D6/7, HBA1/2, CYP21A2/TNXB, GBA1, FMR1, HTT and other repeat loci, chrM, HLA/KIR, the genes affected by GRCh38 false duplications), the ~3,000 two-kilobase normalisation regions used by Cyrius and SMNCopyNumberCaller, and repeat-motif k-mers. Align the baited pairs with `bwa mem` to the **full** analysis set (or the GIAB-masked GRCh38 for false-duplication genes [290]) so paralog reads land where they belong, and keep a few-GB mini-BAM per person. Validate baited vs full-alignment results on a public GIAB sample before trusting any copy-number call. This is the natural home of the optional add-ons in `ARCHITECTURE.md`.
- **Unknowns that gate this tier**: actual depth per person (public DNBSEQ sets range from 1.6 to 3.3 GB of gzipped FASTQ per 1x, so 40–90 GB means anything from ~12x to >50x — measure it from the gVCF), whether the library was PCR-free (ExpansionHunter's documentation requires PCR-free data [292]), and how Illumina-trained callers behave on DNBSEQ reads.
- MGI read IDs break some BAM tools; `fastp --fix_mgi_id` repairs them.

### 3.7 The GRCh37 compatibility file
Use it for interoperability exports, identity and build cross-checks against the WGS, ancestry against the GRCh37 AADR panel without liftover [109], and as a liftover test fixture. Never report rare variants from it (§2.3). Convert with `bcftools convert --tsv2vcf` (SNPs only; indel rows are skipped) [178]; lift with BCFtools/liftover, which drops the fewest variants and swaps REF/ALT correctly, unlike CrossMap for genotype VCFs [200][201]. Because it is probably derived from the same WGS, concordance tests file integrity, not genotype accuracy.

### 3.8 Hardware and disk budget (a reference laptop: Apple M1 Max, 10 cores, 32 GB RAM, ~38 GB free)
| Item | Size | Tier |
|---|---|---|
| Five gVCF copies + indexes; Manta/Canvas/23andMe copies | ~1.3–1.8 GB | MVP |
| NCBI GRCh38 analysis-set FASTA (bgzip + .fai/.gzi) | ~0.9 GB | MVP |
| Ensembl 116 GFF3 | 0.1 GB | MVP |
| ClinVar GRCh38 VCF + index | ~0.2 GB (`variant_summary` +0.46 GB in v2) | MVP |
| MANE v1.5, GenCC, ClinGen, MONDO, Orphadata, MedlinePlus, NCBI Gene summaries, HPO | ~0.3–0.5 GB | MVP/v2 |
| GIAB v3.6 selected BEDs | ~0.06 GB | MVP |
| gnomAD v4.1.1 region-restricted subset (SF + Tier 3 + PGx + risk alleles + PGS sites) | est. 1–3 GB (measure) | MVP (global AF) / v2 (`_mid`) |
| PGx allele definitions + CPIC database | <0.1 GB | MVP |
| AlphaMissense hg38 | 0.64 GB | v2 |
| HGDP plink2 "statphase" build | 1.61 GB + 0.47 GB pvar | v2 |
| AADR v66.p1 Human Origins (`.geno` + `.snp` + `.ind`) | ~4.1 GB | MVP/v2 (ancestry) |
| Mini-BAMs from FASTQ baiting | est. 2–5 GB per person (measure) | Later (optional add-ons) |
| pgsc_calc HGDP+1kGP panel | 15 GB | avoid |
| HGDP+1kGP phased BCFs | 20.1 GB [112] | avoid |
| VEP GRCh38 cache | 27.6 GB | exclude |
| Full 30x CRAM per person | ~35–60 GB + temporary space | Later, second SSD only |

MVP needs ~6–8 GB (plus ~4 GB if `ancestry.py` ships in MVP with AADR); v2 adds ~5–10 GB. Keep ≥5 GB working space. RAM constrains nothing in MVP or v2 (HLA*LA's 40 GB graph indexing is the only candidate tool ruled out on RAM). The system Python 3.15 lacks wheels for some packages (cyvcf2 0.34.0 stops at cp314 [198]); the stdlib-only design avoids this.

### 3.9 Capability matrix
| Question | Best source | Feasibility | Tier |
|---|---|---|---|
| SNVs/small indels in unique sequence | gVCF | Yes | MVP |
| "No variant here" | gVCF blocks + threshold + strata | Yes, with REF_CERTIFIED rules | MVP |
| Indels in homopolymers/tandem repeats | gVCF | Low confidence only | MVP (flagged) |
| Paralog genes (SMN1/2, HBA1/2, CYP21A2, GBA1, PMS2, CYP2D6) | Reads | Partial (mini-BAM) / clinical test | Later / refer |
| Repeat expansions (FMR1, HTT, C9orf72, FXN) | PCR-free reads | Research flag only / clinical PCR | Later (HTT never in lay view) |
| F8 intron-22 inversion | Long reads / clinical assay | No | Refer |
| Large CNV / SV | Canvas / Manta | Partial, confirm | v2 |
| Heteroplasmy | Reads or vendor VCF | Partial | Later (request vendor VCF) |
| HLA alleles | FASTQ (T1K) | Partial | Later (optional add-on) |
| Ancestry, haplogroups, relatedness | gVCF (+ GRCh37 file) | Yes | MVP/v2 |
| Phase | Family transmission; nothing for people without sequenced parents | Partial | MVP (children) |

### 3.10 Pre-flight checks (run on local copies; the source drive stays read-only)
```bash
F=data/genomes/<id>/input.vcf.gz          # local copy made by ingest; never the original
bcftools index -t "$F"
# 1. Provenance: exact commands, reference, tags
bcftools view -h "$F" | grep -E '^##(bcftools|reference|FILTER|INFO=<ID=(END|MinDP|MIN_DP|DP),|FORMAT=)'
# 2. Reference: contig dictionary vs candidate .fai (after renaming chrN->N, chrM->MT)
bcftools view -h "$F" | awk -F'[<>,=]' -v OFS='\t' '/^##contig/{print $4,$6}' > contigs.gvcf.tsv
diff contigs.gvcf.tsv <(cut -f1,2 resources/ref/GRCh38.fa.gz.fai) && echo "reference matches"
# 3. Were LowDP/LowQUAL/LowGQ ever applied to reference blocks?
bcftools query -i 'INFO/END>0' -f '%FILTER\n' "$F" | sort | uniq -c
# 4. Was sex-aware ploidy applied? (male non-PAR X should show haploid GTs)
bcftools query -r X:2781480-155701381 -i 'GT="alt"' -f '[%GT]\n' "$F" | sort | uniq -c
# 5. Depth: median FORMAT/DP at variant records; MinDP histogram over blocks
bcftools query -i 'GT="alt"' -f '[%DP]\n' "$F" | sort -n | awk '{a[NR]=$1} END{print "median DP", a[int(NR/2)]}'
```
Then run the gap tests described in §10.1 (merged record span vs NCBI non-N length per chromosome — chr1 has 230,481,121 non-N bases [224]; the deletion-interior test; the female chrY test).

## 4. Feature catalogue

Each feature lists its method, evidence grade (E), feasibility with this data (F) and tier (T). The full feature matrix is also returned in machine-readable form with this report. "Oracle" means a reference tool used only during development to validate a native implementation, never shipped.

### 4.1 Data foundation and quality control
| Feature | Method | E | F | T |
|---|---|---|---|---|
| Read-only ingestion and vault | Copy the small VCFs and the 23andMe file from the external drive with sha256 manifests; write indexes only beside local copies; stream FASTQ, never copy it | Strong | Yes | MVP |
| Reference harmonisation | Contig diff → renamed NCBI analysis set; `bcftools norm -m -any -f`; primary contigs 1–22, X, Y, MT; trim unobserved `<*>` alleles | Strong | Yes | MVP |
| Callability engine (four states) | Interval map from records (`%POS0`, `%END`, block depth, GT, FILTER) intersected with MANE v1.5 CDS and GIAB v3.6 strata; per gene "% REF_CERTIFIED / % covered / % paralog" | Strong | Yes | MVP |
| Family joint matrix | `bcftools merge --gvcf ref.fa` of the five gVCFs so every person has an explicit hom-ref or no-call at every variant site; use bcftools ≥1.22 for the block-splitting fixes [178][183] | Strong | Yes | MVP |
| Sample QC | Sex and ploidy (chrX heterozygosity, Y calls; oracle `bcftools +guess-ploidy`), depth, Ti/Tv, het/hom ratio, calls on alt/decoy/EBV contigs | Strong | Yes | MVP |
| Identity and relatedness | KING-robust kinship, IBS0, HETHET in `family.py` (native); oracles PLINK 2 `--make-king-table` [116] and somalier (works on gVCFs, less accurate than BAM) [135] | Strong | Yes | MVP |
| Mendelian consistency and threshold calibration | Native trio checks with GRCh38 X/Y inheritance rules (oracle `bcftools +mendelian2 --rules GRCh38` [202]) plus anchored hom-ref miss-rate estimators by depth bin (§10.3) | Strong | Yes | MVP |
| Genotype QC flags | Allele balance from AD (heterozygotes outside ~0.3–0.7), hom calls with many reference reads, low-VAF calls in TP53 and other clonal-haematopoiesis genes (clonal expansion explained 91% of evaluable TP53 results with abnormal metrics [55]) | Strong | Yes | MVP |
| Difficult-region masking | GIAB v3.6 low-mappability/segdup, homopolymer, tandem-repeat, MHC/KIR and false-duplication BEDs [203]; no "absent" claims there | Moderate | Yes | MVP |
| 23andMe-format ingestion and exports | `--tsv2vcf`, liftover, concordance; exports regenerated from the gVCF so no-calls are never written as reference | Strong | Yes | v2 |
| Targeted re-analysis tier (mini-BAMs) | BBDuk baiting → `bwa mem` (§3.6) feeding the optional add-ons | Moderate | Partial | Later |
| Full re-alignment and re-calling | minimap2/bwa → CRAM → modern caller; GIAB-validated before replacing vendor calls | Moderate | Partial | Later (second SSD) |

### 4.2 Health: actionable findings and risk alleles

**ACMG SF v3.3 actionable-findings screen — MVP · E Strong · F Partial.** ACMG SF v3.3 (Genet Med 2025;27(8):101454) lists 84 genes; it added ABCD1, CYP27A1 and PLN to v3.2 [32][33]. Encode the reporting rules in a versioned rule table (`data/acmg_sf.json`) [32][33][35]:
- Report P/LP only, never VUS. Dominant genes: one P/LP allele.
- Two P/LP alleles required (phase may be unknown): MUTYH, CASQ2, TRDN, BTD, GAA, RPE65, ATP7B, CYP27A1.
- HFE: only p.Cys282Tyr homozygotes (NM_000410.3). GLA and OTC: any zygosity. ABCD1: hemizygous, homozygous or two heterozygous P/LP — never a single heterozygote.
- TTN: truncating variants or splice variants in highly used exons only. LMNA: only with case-level cardiac evidence. RYR1: malignant-hyperthermia P/LP only.
- Gene groups: cancer (28, including APC, BRCA1/2, PALB2, the Lynch genes MLH1/MSH2/MSH6/PMS2, TP53, the SDH genes, VHL, RET), cardiovascular (41, including aortopathy, ARVC, CPVT, DCM, HCM and LQTS/Brugada genes, FH genes LDLR/APOB/PCSK9, CALM1–3 and PLN) and metabolic/other (15, including HFE, TTR, GLA, OTC, GAA, BTD, ATP7B, RYR1/CACNA1S and HNF1A).
- Method: restrict to MANE v1.5 Select CDS ±20 bp of SF genes; normalise; annotate from ClinVar by exact CHROM/POS/REF/ALT (never by rsID); apply the rule table; route each hit to manual review and opt-in disclosure; generate a clinician letter recommending orthogonal confirmation in an accredited lab.
- Expectation: 2.3% of 6,045 Qatari genomes carried P/LP variants in 59 ACMG genes [56], so "nothing found in the regions we could assess" is the normal result and must be explained, with the assessed fraction.
- Caveats: SNVs and small indels only; CNVs, repeats, deep-intronic, mosaic and pseudogene-region variants are out of reach; the TTN high-PSI and LMNA case-evidence rules need curated inputs not yet sourced; the list is a minimum and is not validated for population screening [34].

**ClinVar evidence tiering and term routing — MVP · E Moderate · F Yes.** The ClinVar GRCh38 VCF is released weekly (release 2026-11-01: ~192 MiB) and uses unprefixed contig names that match the family files [36][37]. Tier A (consumer "finding"): P, LP or P/LP with ≥2 stars (multiple submitters without conflict, expert panel or practice guideline) **and** passing the frequency checks — this is `variants.tier() == 'finding'`. Tier B: 1-star P/LP → "possible finding, professional review recommended". Tier C: conflicting, 0-star or unclassified → professional view only. Route "Pathogenic, low penetrance", risk-allele, risk-factor, association, protective and drug-response terms to the risk-allele or PGx modules; ignore the somatic `ONC*`/`SCI*` fields [37]. Stars: 0 = no criteria; 1 = single submitter or conflicting; 2 = multiple submitters, no conflict; 3 = expert panel; 4 = practice guideline [38]. The VCF omits variants >10 kb and imprecise CNVs; `variant_summary.txt.gz` (458 MB) covers those.

**Population-frequency sanity checks — MVP · E Strong · F Partial.** Flag any P/LP variant whose gnomAD grpmax filtering AF exceeds 5% (BA1) unless it is on ClinGen's nine-variant exception list (ACAD9 c.-44_-41dupTAAG; GJB2 p.Val37Ile; HFE p.His63Asp and p.Cys282Tyr; MEFV p.Pro369Ser and p.Arg408Gln; PIBF1 p.Arg405Gln; ACADS p.Arg171Trp; BTD p.Asp444His) [39]. Flag variants above a disease-specific maximum credible allele frequency: in one re-review, 45 of 47 "too common" cardiac ClinVar P/LP variants turned out to be VUS [40]. Display which gnomAD group was used and its allele number; Middle Eastern founder variants can look misleadingly rare or common.

**Coverage-aware negatives — MVP · E Strong · F Yes.** For each SF gene: % of CDS bases REF_CERTIFIED, known P/LP sites that could not be assessed, variant classes not assessed, and the ClinVar release used. Fixed wording: "No variant found does not mean no risk" [29].

**Risk-allele module (opt-in; ClinGen low-penetrance terminology) — MVP for HFE, F5, F2, LPA and TTR; v2 for APOE · E Strong/Moderate · F Yes.** Use a curated table (`data/risk_alleles.json`) rather than ClinVar, because ClinVar mixes pathogenic, low-penetrance, risk-factor and even benign labels for these alleles [44]. Report only effects ≥2–3-fold, use the headline "Result identified" (not "positive"), give absolute risk and respect zygosity [44]. GRCh38 positions (verified via Ensembl in the research): APOE rs429358 19:44908684 T>C and rs7412 19:44908822 C>T; HFE C282Y rs1800562 6:26092913 G>A and H63D rs1799945 6:26090951 C>G; F5 Leiden rs6025 1:169549811 (Leiden allele T on the plus strand); F2 G20210A rs1799963 11:46739505 G>A; LPA rs10455872 6:160589086 A>G and rs3798220 6:160540105 T>C; TTR V142I rs76992529 18:31598655 G>A. Match on alleles, not rsIDs (several are multiallelic), and validate each REF with `core.refseq()`.
- **HFE**: C282Y homozygotes — iron-overload disease in 28.4% of men and 1.2% of women [50]; in UK Biobank 21.7% of homozygous men and 9.8% of women were diagnosed during follow-up [49]; the action is ferritin and transferrin saturation. C282Y/H63D and heterozygotes get low-risk wording. Both alleles are BA1 exceptions, so frequency filters must not drop them.
- **F5 Leiden / F2 G20210A**: about 1 venous clot per 1,000 people per year at baseline vs 3–8 for FVL heterozygotes [51]; ASH 2023 recommends against general testing before combined oral contraceptives [52], so the message is "discuss with your clinician if you or relatives have had clots, or before estrogen, pregnancy or major surgery".
- **LPA SNPs** → "likely genetically higher Lp(a); a one-time blood test is recommended for all adults anyway" (EAS 2022) [53]. Most Lp(a) variation is KIV-2 copy number, which this data cannot see.
- **TTR p.Val142Ile** is an SF finding with reduced, age-dependent penetrance (about 3% of Black ARIC participants; heart-failure HR 1.47 [59]) → non-deterministic wording.
- **APOE (v2, gated)**: opt-in with Huntington-style safeguards [47]; ancestry-specific odds ratios vs ε3/ε3 (ε4/ε4: 13.0 White, 6.5 Black, 3.6 Hispanic; no Middle Eastern estimates) [45]; ε4/ε4 behaves like a genetic form of Alzheimer biology (mean symptom onset 65.1 years) [46]; counselled disclosure caused no significant distress in the REVEAL trial [48]; APOE ε4 status is now required before lecanemab treatment because of ARIA risk [60]. Never for minors.

**Extended cancer genes (CHEK2, ATM, BARD1, RAD51C/D) — v2 · E Strong · F Partial (opt-in).** Breast-cancer odds ratios for protein-truncating variants: CHEK2 2.54, ATM 2.10, BARD1 2.09, RAD51C 1.93, RAD51D 1.80 (PALB2 5.02, BRCA2 5.85, BRCA1 10.57) [54]. Frame as moderate risk with referral, not "BRCA-like"; CHEK2 c.1100delC failed confirmation in 2 of 4 DTC cases [22].

**Other health features**
| Feature | E | F | T | Note |
|---|---|---|---|---|
| SF-gene CNV/SV screen (Manta/Canvas × exons × ClinGen dosage) | Moderate | Partial | v2 | "Possible deletion — confirm" only [169] |
| Novel predicted-LoF triage (ClinGen PVS1 tree, PM2_Supporting) | Moderate | Partial | v2 | Professional view only; never labelled Pathogenic — expert labs agreed on only 34% of classifications before consensus [41] |
| Calibrated missense evidence (one pre-chosen predictor; REVEL PP3 ≥0.644/0.773/0.932) | Strong | Partial | v2 | AlphaMissense is CC BY 4.0; REVEL licence unverified [42][170] |
| ACMG/AMP points sandbox (supporting 1, moderate 2, strong 4, very strong 8; P ≥10) | Strong | Yes | Later | Watermarked "not a clinical classification" [43] |
| Broad rare-disease screen | Moderate | Yes | v2 | GenCC definitive/strong/moderate genes only; inheritance-aware zygosity; no condition counts |
| Repeat-expansion screening (ExpansionHunter v5.0.0 on mini-BAMs, STRchive catalogue [238]) | Moderate | Partial | Later | Research flag only; 16% of prospective calls were not full pathogenic expansions [235]; HTT never in the lay view |
| Mitochondrial heteroplasmy | Moderate | Partial | Later | Request the vendor's heteroplasmy VCF |
| Regulatory, privacy and "know your rights" notices | Moderate | Yes | MVP | §7.10 |
| Pre-results expectation-setting (most people have no SF finding) | Moderate | Yes | MVP | [56] |
| Genetic-counselling triage and question sheets | Strong | Yes | MVP | Flags findings that warrant counselling; directory links [276] |

### 4.3 Carrier screening
**Tier-3 carrier screen (SNV/indel layer) — MVP · E Strong · F Partial.** ACMG 2021 recommends offering Tier 3 (carrier frequency ≥1/200: 97 autosomal-recessive + 16 X-linked = 113 genes) to everyone pregnant or planning a pregnancy; male partners get the AR portion; Tier 4 (no frequency floor) applies to couples who are second cousins or closer [61]. NSGC 2023 recommends offering expanded carrier screening to everyone considering reproduction [62]. Gruzin 2025 found that with gnomAD v4.1 data, 44 Tier-3 AR genes no longer meet ACMG's own criteria and 19 excluded genes now do — so the panel must be versioned and data-driven [63]. WGS covers introns, so deep-intronic Levantine beta-thalassaemia alleles such as IVS-II-745 (14.2% of Jordanian alleles) are visible where some panels miss them [64].

**Hemoglobinopathy module (HBB) — MVP · E Strong · F Yes.** Levant beta-thal carrier rates are 2–6% (Jordan 3.04–5.93%, Lebanon 2–3%, Palestinian territories 4.3%, Syria 5%); HbS trait is 3–6% in northern Jordan; IVS-I-110 is the most common allele in Lebanon (34.2%), Syria (24.1%) and Jordan (25%), and IVS-I-6 dominates in the West Bank (48.5%); premarital screening is mandatory in Jordan (since 2004) and the Palestinian territories (since 2000) [64]. Plain-language next steps: CBC/MCV, HbA2, haemoglobin electrophoresis and alpha-globin deletion testing.

**X-linked carriers (women) — MVP · E Strong · F Partial.** The 16 Tier-3 X-linked genes are ABCD1, AFF2, ARX, DMD, F8, F9, FMR1, GLA, L1CAM, MID1, NR0B1, OTC, PLP1, RPGR, RS1 and SLC6A8 [61]: each son has a 1/2 chance of being affected and each daughter a 1/2 chance of being a carrier. G6PD is reported as a drug-trigger trait (§4.5), not as a carrier finding.

**FMF (MEFV) add-on — MVP · E Moderate · F Yes.** 18.4% of a pooled healthy Arab cohort carried an MEFV variant (allele frequency 0.101), but the most common one, E148Q, is a VUS per the INSAID expert group and is excluded from couple matching by default [66][67]. M694V, M694I, M680I and V726A are reported as pathogenic carrier alleles.

**Genes the gVCF cannot answer** (label and refer; never "negative"):
| Gene / mechanism | Why | What the app says | Path |
|---|---|---|---|
| SMN1 (SMA) | Copy number of a near-identical paralog; ~1 in 50 people are carriers; dosage tests detect 90–95% and miss 2+0 "silent" carriers [70] | "Not assessed — an SMN1 copy-number test is recommended for everyone planning a pregnancy" | Optional add-on: mini-BAM + SMNCopyNumberCaller v1.1.2 (99.8% SMN1 copy-number concordance; carrier recall 97.8% [69]) or Parascopy (MIT) [71] |
| HBA1/HBA2 (alpha-thalassaemia) | About half of Jordanian alleles are deletions (`-α3.7` 43%, `--MED` 7%); polyA (31%) and `α-5nt` (18%) are point/indel variants [64] | "Partially assessed — ask for CBC/MCV and alpha-globin deletion testing" | No open short-read deletion caller found; clinical GAP-PCR/MLPA |
| CYP21A2 (CAH) | Pseudogene conversions and chimeric deletions | "Not reliably assessed" | Clinical test |
| GBA1 | GBAP1 recombinant alleles | "Partially assessed" (Parkinson-risk wording is opt-in) | Optional research add-on: Gauchian (accuracy contested [236]) |
| FMR1, FXN, AFF2 | Repeat sizing; AGG interruptions drive expansion risk [74] | "Not assessed — consider FMR1 PCR testing" | Clinical; ExpansionHunter flag only |
| F8 intron-22 inversion | ~45% of families with severe haemophilia A [72]; no copy-number change | "Partially assessed" | Clinical inversion assay |
| DMD exon deletions/duplications | 80% of DMD mutations are large deletions/duplications [73] | "Partially assessed" | Manta/Canvas flags; clinical MLPA |
| PKD1 (dominant) | 5′ exons lie in segmental duplications | Exon-level "partially assessed" | GIAB strata |

**Levant-aware priors (v2).** Carrier priors summed from ClinVar P/LP allele frequencies in gnomAD `_mid`, the Greater Middle East Variome (Syrian Desert subregion n = 81 [68]) and HGDP Middle Eastern genomes, overlaid with published Levant data and shown as ranges; CTGA (Catalogue for Transmission Genetics in Arabs) as a curation source [87]. Levant-specific frequencies for CFTR, SMN1, CYP21A2, PAH, GJB2 and G6PD were not verified in this research.

**Interpretation guardrails — MVP.** A versioned curation table (`carrier_guardrails`): MEFV E148Q (VUS); CYP21A2 p.Val282Leu (nonclassic — name explicitly); CFTR R117H and poly-T/TG context; GJB2 p.Met34Thr and p.Val37Ile (mild/variable); HEXA pseudodeficiency alleles; GALT Duarte; BTD partial deficiency; the ACMG 2023 CFTR 100-variant set as a floor, not a ceiling. Adult-onset conditions are excluded from couple matching by default.

### 4.4 Couples and offspring (details in §5)
| Feature | E | F | T |
|---|---|---|---|
| Exact Mendelian couple engine (AR, XL, AD, MT, PAR) with couple-level reporting and dual consent | Strong | Yes | MVP |
| Partner kinship check and Tier-4 trigger (opt-in) | Strong | Yes | MVP |
| Phase-aware compound-heterozygote handling (children trio-phased; a partner without sequenced parents modelled in both phases) | Strong | Partial | MVP |
| Validation of the engine against the real children (the parents run as a couple → their two children) | Strong | Yes | MVP |
| Per-gene residual-risk calculator with explicit detection-rate assumptions (professional view) | Strong | Partial | v2 |
| Levant-aware carrier priors with ranges | Moderate | Partial | v2 |
| Couple PGx inheritance explorer | Moderate | Partial | v2 |
| Monte Carlo meiosis simulator / "virtual offspring" (`couple.py`) | Strong (science) | Yes | Later — ships disabled until patent counsel clears it |
| Polygenic "sibling lottery" explainer (no ranking) | Weak | Partial | Later, off by default |
| De novo and chromosomal context (what parents' genomes cannot predict) | Strong | Yes (static content) | MVP |
| Embryo screening (PGT-M/PGT-P) | — | No | Exclude (education only) |
| Donor/partner pool ranking | Weak | No | Exclude |

### 4.5 Pharmacogenomics
**PharmCAT-compatible caller (`pgx.py`) — MVP · E Strong · F Yes.** PharmCAT 3.4.0 (MPL-2.0; released 14 Jul 2026) calls 21 genes from VCF — ABCG2, CACNA1S, CFTR, CYP2B6, CYP2C19, CYP2C9, CYP3A4, CYP3A5, CYP4F2, DPYD, F2, F5, G6PD, IFNL3, NAT2, NUDT15, RYR1, SLCO1B1, TPMT, UGT1A1, VKORC1 — and needs outside calls for CYP2D6, HLA-A, HLA-B and MT-RNR1 [88][94]. On 2026-11-03 CPIC listed 135 gene–drug pairs at level A, A/B or B (96 A, 7 A/B, 32 B) [95]. Because `ARCHITECTURE.md` rules out Java, the product re-implements the named-allele matcher natively; PharmCAT itself becomes the **oracle**. Requirements for the native caller:
1. **Positions and definitions**: use the PharmCAT 3.4.0 positions file (1,226 GRCh38 positions, `chr`-prefixed) [287] and the allele definitions it ships, cross-checked against the CPIC database (CC0) [96][97]; PharmVar's redistribution terms for star-allele definitions were not verified — confirm before bundling derived JSON.
2. **No-call semantics**: a position is called hom-ref only if REF_CERTIFIED (§3.2); otherwise it is missing. PharmCAT treats absent positions as no-calls and documents `--absent-to-ref`, `--unspecified-to-ref` and `-0` as DANGEROUS (one user saw 8 of 19 wrong calls) [89][90][91]. Never fill missing data with the reference — the reference genome does not always carry the `*1` allele (e.g., CYP2C19 `*1` vs `*38`).
3. **Indels**: hom-ref at an indel position needs explicit evidence; consecutive hom-ref SNV sites are not proof (PharmCAT's VCF requirements) [89].
4. **Phase**: unphased data are matched assuming variants are on opposite chromosomes (PharmCAT's convention) [107]; use trio phase for the children; report variant lists rather than diplotypes when ambiguous (e.g., DPYD with several variants).
5. **Outputs**: per gene — diplotype, phenotype/activity score, matched and missing positions, confidence; then CPIC recommendation lookup from the local CPIC database.
6. **Oracle test**: convert each gVCF with the bcftools adapter in §8.4 and run PharmCAT 3.4.0 (jar or arm64 Docker image); native and PharmCAT diplotypes and phenotypes must agree for all five family members and a panel of public GeT-RM samples before release. PharmCAT's own preprocessor refuses gVCFs (issue #79 open) and extracts sites with position-only matching that silently drops blocks starting upstream — the adapter exists to avoid both problems [90][91].

**Gene-specific notes**
- **CYP2D6 — MVP "partial" / later copy-number aware.** PharmCAT advises against VCF-based CYP2D6 calls: duplications (ultrarapid), `*5` deletions and `*13/*36/*68` hybrids are invisible, and a `*5` makes the other allele look homozygous [92]. In CPIC's Near Eastern table `*1x2` is 3.1%, `*2x2` 3.3% and `*5` 1.8%, so roughly 1 person in 8 would carry an undetected duplication (random-mating estimate). MVP: SNV-defined alleles only, labelled "Partial — copy number not assessed", with the range of phenotypes compatible with the call (e.g., `*1/*4` is an intermediate metabolizer, but `*1x2/*4` would be normal), and a recommendation for clinical testing before codeine, tramadol, tamoxifen, atomoxetine, tricyclics, SSRIs or 5-HT3 antagonists. Optional add-on: mini-BAM + a consensus of StellarPGx (MIT) [101], PyPGx (MIT) [102] and Cyrius v1.1.1 (GPL-treated) [103], reporting a call only when at least two agree — only 56.6% of 1,850 SG10K genomes received identical calls from Cyrius, Aldy and StellarPGx [104], and a 2026 benchmark found the Cyrius-based ursaPGx the most accurate open caller [105].
- **HLA-A/B — later (optional add-on).** T1K (MIT) types HLA directly from FASTQ (`--preset hla-wgs`, reference built locally from IPD-IMGT/HLA 3.66.0, which is CC BY-ND and must not be redistributed) [99][100]; OptiType (BSD-3) as a second opinion; HLA*LA is ruled out by its 40 GB RAM need. PharmCAT accepts two-field HLA-A/B outside calls and advises against imputing HLA from VCF [93]. CPIC Near Eastern frequencies: B*57:01 2.3%, B*58:01 1.9%, B*15:02 0.02%, A*31:01 1.1%. Until then: "HLA not assessed".
- **MT-RNR1 — MVP.** Read m.1555A>G, m.1494C>T and m.1095T>C (CPIC: increased risk of aminoglycoside-induced hearing loss; avoid aminoglycosides unless the benefit outweighs the risk) from the MT records with a depth check. Inheritance is maternal: if a mother carries a variant, all her children do. Heteroplasmy is not represented in the haploid gVCF.
- **G6PD — MVP.** Mediterranean c.563C>T (rs5030868) and other PharmCAT-defined alleles; CPIC phenotypes Normal / Deficient / Deficient with CNSHA / Variable / Indeterminate; a heterozygous woman is "Variable — an enzyme activity test is recommended" [95]. Treat male non-PAR X as hemizygous regardless of how the file coded it (as `ARCHITECTURE.md` specifies); add a plain-language note on fava beans and drug triggers.
- **RYR1/CACNA1S — MVP.** "Malignant hyperthermia susceptible" produces an anaesthesia card; a negative or uncertain result does not rule MH out (about half of confirmed MH survivors have no identified variant) [95]; dominant inheritance — first-degree relatives should be told.
- **DPYD, TPMT, NUDT15 — MVP**, with explicit handling of the defining indels. **UGT1A1** TA repeat (rs3064744 at chr2:233760233) — MVP with a verification flag (indel calling in short repeats is error-prone).
- **Everyday-prescribing genes** (CYP2C19, CYP2C9, VKORC1, CYP4F2, SLCO1B1, ABCG2, CYP3A5, CYP2B6, NAT2) — MVP; structurally defined alleles (CYP2B6 `*29/*30`, CYP2C19 `*36/*37`, SLCO1B1 `*48/*49`) are invisible [107].

**Presentation and knowledge — MVP.** Local CPIC database v1.61.0 (CC0; no CPIC logo or acronym branding without NIH permission) [96][97]; ClinPGx/PharmGKB (CC BY-SA 4.0, not for sale) as a separate attributed pack in v2 [98]; the FDA Table of Pharmacogenetic Associations for regulatory context [106]. Lay groups: "Tell your prescriber or pharmacist" (CPIC A/B actionable), "Typical response expected", "Not assessed or incomplete"; a one-page medication safety card. The FDA has authorised no DTC test that predicts drug response, so the report says "do not start, stop or change a medicine based on this report" [29]. Level C/D pairs and retired guidelines (e.g., IFNL3) appear only in the advanced view.

| Other PGx feature | E | F | T |
|---|---|---|---|
| Per-gene quality gates and mapping diagnostics (called fraction, depth, missing positions) | Strong | Yes | MVP |
| Family PGx consistency (MT-RNR1 from the mother, a son's G6PD allele from his mother) and trio phasing for multi-variant genes | Strong | Yes | MVP |
| Couple PGx inheritance explorer (G6PD X-linked, MT-RNR1 maternal, RYR1 dominant) | Moderate | Partial | v2 |
| Population-context panel (CPIC Near Eastern frequencies) | Moderate | Yes | v2 |
| Versioned re-analysis on new CPIC/PharmCAT releases | Moderate | Yes | v2 |
| HLA non-PGx insights (celiac DQ2/DQ8 rule-out, B27, B51) | Moderate | Partial | Later |
| Locityper FASTQ-native complex-locus genotyping [291] | Moderate | Partial | Later |

### 4.6 Ancestry, haplogroups, relatedness, ROH and archaic segments
| Feature | Method | E | F | T |
|---|---|---|---|---|
| Family structure verification | KING-robust in `family.py` (first degree 0.177–0.354; parent–offspring vs full siblings separated by IBS0 / zero-IBD <0.1 vs 0.1–0.365) [114][115]; oracles PLINK 2 [116] and somalier [135] | Strong | Yes | MVP |
| Sibling inheritance map | Trio inheritance-state HMM over parent-informative sites (Roach-style) [221] | Strong | Yes | MVP |
| mtDNA haplogroups (all five) | Native Kulczynski classifier over PhyloTree 17; oracle Haplogrep 3 v3.3.2 (MIT) with tree `phylotree-rcrs@17.3` [117][118]; heteroplasmy not representable | Strong | Yes | MVP |
| Y haplogroups (men) | Native classifier over the YFull tree (CC BY 4.0) [120]; oracle Yleaf 4.1.6 (GPL-3.0; hg38 VCF input supported) [119]; **not** yhaplo (GRCh37-only; non-commercial, no redistribution) [121]; YBrowse/ISOGG terms unverified | Strong | Yes | MVP |
| Partner kinship (a prospective couple) | Same kinship table; shown only after opt-in | Strong | Yes | MVP |
| Supervised regional admixture (`ancestry.py`) | Native EM on AADR v66.p1 Human Origins (CC0; 584,131 SNPs; 27,594 individuals incl. Druze 83, Palestinian 83, BedouinA/B 90, Jordanian 12, Lebanese 28, Syrian 7) [108][109]; oracle fastmixture v1.3.0 (GPL-3.0) [124]; GRCh37 coordinates — use the GRCh37 compatibility file directly or lift AADR sites to GRCh38 once; hom-ref only from REF_CERTIFIED | Moderate | Yes | MVP (with conservative labels) or v2 |
| PCA projection | Shrinkage-corrected projection (FRAPOSA OADP method, MIT) [125] onto HGDP (Bedouin 46, Palestinian 46, Druze 42, Mozabite 27 of 929) [110][111] or the harmonized HGDP+1kGP resource [112][113] | Moderate | Yes | v2 |
| Runs of homozygosity / FROH | `bcftools roh` with external allele frequencies (five samples cannot estimate them) [122]; report long ROH only — ROH ≤4 Mb are common in outbred people; FROH links to recessive-risk context at population level [123]; neutral framing, opt-in | Strong | Yes | v2 |
| IBD segments | Phase-free segment calling (KING `--ibdseg`/IBIS-style) or hap-ibd after phasing [138] | Strong | Partial | v2 |
| Local ancestry painting | FLARE (Apache-2.0) [139] — reference panels mismatch the Levant | Moderate | Partial | Later |
| Archaic (Neanderthal/Denisovan) segments | hmmix 0.8.8 (MIT) with hg38 helper files (~3.5 GB, CC BY 4.0) [126]; report segments and method, not a headline percentage | Moderate | Yes | Later |
| Small ancestry-informative-marker panel | Continental resolution only | Moderate | Yes | Exclude (redundant) |

Every ancestry output is a projection onto a named, versioned reference with uncertainty (bootstrap or cross-validation), and the UI lists which reference populations exist and which are missing. gnomAD warns that its ancestry classifier can fail silently on under-represented groups [140]. Never presume ancestry from names or self-report alone; infer genetic ancestry locally (opt-in) before applying any ancestry-specific statement.

### 4.7 Traits
A small, curated, evidence-labelled pack (`traits.py`), and nothing stigmatising or near-useless.
| Trait | Method | E | T |
|---|---|---|---|
| Lactase persistence, including Middle Eastern alleles | rs4988235 (−13910), rs41380347 (−13915, the Arabian allele), rs41525747 (−13907), rs145946881 (−14010), rs869051967 (−14009), all within ~100 bp of 2:135851076; in gnomAD's Middle Eastern group rs41380347*C ≈0.109 vs rs4988235*A ≈0.061, so testing only the European variant mis-calls many Middle Eastern genomes [127]; output likely / unlikely / indeterminate | Strong | v2 |
| Earwax type / axillary odour | ABCC11 rs17822931 (16:48224287) [128] | Strong | v2 |
| Secretor status / norovirus resistance | FUT2 rs601338 (+ rs1047781); non-secretors resisted Norwalk virus in a challenge study [129] | Strong | v2 |
| Alcohol flushing / metabolism | ALDH2 rs671 (mostly East Asian; elsewhere usually "not carried"), ADH1B rs1229984 | Strong | v2 |
| Bitter taste (PTC) | TAS2R38 three-SNP haplotypes, trio-phased; "ambiguous" if unphased | Strong | v2 |
| Red hair / UV sensitivity | MC1R loss-of-function genotypes | Strong | v2 |
| ABO group | Exon 6/7 variants (rs8176719, rs8176746, rs8176747, rs41302905, rs1053878); enumerate compatible groups when unphased; "not for transfusion" | Strong | v2 |
| RhD | Needs the ~57 kb RHD deletion inside a near-identical duplication [133]; RBCeq2 rejects gVCF input and declares no licence [132]; default "indeterminate" unless SV/CNV evidence | Moderate | Later |
| Eye/hair/skin colour | Show the 41 HIrisPlex-S genotypes only; do **not** re-implement the predictor (reproduction forbidden; EP2195448 runs to 2027-08-20) [130][131] | Strong | Later |
| Cilantro, photic sneeze, caffeine, ACTN3 performance | Weak effects (e.g., ACTN3 OR 1.03 [31]); label as curiosities | Weak | Later |
| Intelligence, personality, politics, nutrition, fitness, HLA matchmaking | — | None/Weak | Exclude |

### 4.8 Polygenic scores (`prs.py`; v2, opt-in)
**Why block-aware extraction matters.** pgsc_calc (v2.3.0; v3 still alpha) states that WGS is not natively supported because hom-ref sites are missing from variant-only VCFs; a maintainer thread reported 33% match rates with such files, while a bcftools gVCF-expansion workflow reached 86.6% [143][144]. PLINK 2 `--score` mean-imputes missing genotypes unless `no-mean-imputation` is set, and with five samples allele frequencies must come from outside [152]. Method:
1. For each harmonized GRCh38 score site (`hm_chr`, `hm_pos`, effect/other allele; contigs are unprefixed like ours [142]) take the dosage from a VARIANT record, 0 or 2 from a REF_CERTIFIED block (2 when the effect allele is the reference base), or *missing*. Match on position and alleles; handle palindromic A/T and C/G SNPs and multiallelic sites; X needs ploidy-aware dosage.
2. Score natively; report SUM, the matched fraction, the REF_CERTIFIED fraction, and an uncertainty band from missing sites (Σ w² · 2p(1−p) using reference-group allele frequencies). Oracles: PLINK 2 `--score … no-mean-imputation` and pgsc_calc on expanded VCFs.
3. **Calibration** (`prs.reference()` / `prs.zscore()`): the expected mean in a reference group is exact from allele frequencies (Σ w · 2p), but the variance formula Σ w² · 2p(1−p) assumes linkage equilibrium and is **biased for dense, LD-aware scores** (PRS-CS/LDpred scores with ~1M correlated variants). Use gnomAD-frequency calibration only for sparse, clumped scores (e.g., PGS000004, 313 SNPs); for dense scores compute the reference distribution from individual-level genotypes that include Middle Eastern genomes (the HGDP plink2 build, 1.61 GB) — the PCA-adjusted mean-and-variance approach used by eMERGE for clinical returns [151] — rather than downloading the 15 GB pgsc_calc HGDP+1kGP panel [146][145]. Compute the reference over exactly the sites present in the person, and remember gnomAD's Middle Eastern group is small (158 genomes in v3.1 [176]).

**Portability evidence.** UK Biobank-trained scores kept ~72% of their UK accuracy in an Iranian-born group (vs 18% in Nigerians) [147]; in 5,399 Saudi Arabs, European-derived scores lost ~43% of effect size, and Arab-optimised scores (PGS003866–PGS003891) raised the type 2 diabetes OR per SD from 1.41 to 1.83 and CAD from 1.41 to 1.51 [148]; European-derived CHD scores reached OR per SD up to 1.81 in Qatari WGS, though the 9p21 locus did not replicate [149]. The PGS Catalog notes that no suitable Greater Middle Eastern reference population exists [153].

**Starter panel (licence-checked; downloaded on the user's machine, never redistributed)** [141][142]: CAD PGS003725 (GPSmult, 1.30M variants) and PGS000018 (validated in Qatari WGS); type 2 diabetes PGS002308; breast cancer PGS000004 (313 SNPs; OR 1.61 per SD, AUROC 0.63 in Europeans); prostate cancer PGS000662; atrial fibrillation PGS005168; LDL PGS000888; BMI PGS005198 (CC BY 4.0); Alzheimer's polygenic background PGS002280 (APOE excluded; APOE reported separately); colorectal cancer PGS003851. Avoid the Khera "GPS" scores (PGS000013/14/16/27, academic research use only) and CC BY-NC-ND scores in the default panel. Arab-optimised scores serve as a professional sensitivity analysis (Later).

**Presentation.** Across 926 catalogued scores the median detection rate at a 5% false-positive rate is ~11% (CAD 12%, breast cancer 10%) [150]: lead with absolute-risk ranges in icon arrays anchored to population incidence, show the percentile only as context, say "probabilistic, not diagnostic", and keep the section visually separate from monogenic results. Height is offered only as an educational example of non-portability (40% of variance explained in Europeans vs ~10–20% in other ancestries [134]). No intelligence, education or behavioural scores.

### 4.9 Genome explorer (condition → genes → your variants)
| Feature | Method | E | F | T |
|---|---|---|---|---|
| Synonym-aware condition search | SQLite FTS over MONDO labels and synonyms (CC BY 4.0) [155], MedlinePlus Genetics names [158] and Orphanet names (CC BY 4.0) [157]; MONDO IDs as join keys (also used by GenCC and the PGS Catalog) | Strong | Yes | MVP |
| Gene–disease validity layer | GenCC (CC0; weekly; 20 downloads per IP per day; OMIM content excluded) [154]; ClinGen validity, dosage and actionability (CC0) [168][169]; hide Limited/Disputed/Refuted links in the lay view | Strong | Yes | MVP |
| Gene-region view | MANE v1.5 transcripts (19,363 MANE Select) [163] or the Ensembl 116 GFF3 [164]; the person's variants plus REF_CERTIFIED / UNCERTIFIED / NOT_ASSESSED stretches and Manta/Canvas overlaps. `ARCHITECTURE.md` uses React; igv.js 3.8 (MIT, single bundle, local reference with alias map) is the drop-in option if a full browser is wanted [189] | Strong | Yes | MVP |
| ClinVar panel | Classification, stars, conflicts, conditions, release date [36][37] | Strong | Yes | MVP |
| Plain-language condition and gene pages | MedlinePlus Genetics summaries (public-domain text; images excluded; attribution "Courtesy of MedlinePlus from the National Library of Medicine") [158][282] | Strong | Yes | MVP |
| Professional gene cards | NCBI Gene summaries [159], UniProt function/disease text (CC BY 4.0) [160], gnomAD v4.1.2 constraint (LOEUF, pLI) [162] | Strong | Yes | v2 |
| Phenotype → gene search | HPO (no alteration; show version; acknowledgement) [156] | Strong | Yes | v2 |
| Offline literature index | PubTator3 `mutation2pubtator3.gz` (111 MB; US Government work) [165]; store PMIDs and titles, not abstracts | Moderate | Yes | v2 |
| Opt-in online literature lookups | LitVar2/PubTator3/E-utilities at gene or condition level only, never genotypes; NLM logs search terms, time and city-level location [167]; variant queries can re-identify [166] | Strong | Yes | v2 |
| GWAS association browser | GWAS Catalog (EBI terms; summary statistics CC0) [161]; "association, not prediction" | Weak | Yes | Later |
| SNPedia layer | CC BY-NC-SA; stale; unreviewed | Weak | Yes | Exclude |

### 4.10 Advanced / professional view
| Feature | Method | E | F | T |
|---|---|---|---|---|
| Variant table | Gene, consequence (BCSQ on the MANE transcript), GRCh38 position, zygosity incl. hemizygous, QUAL, FILTER, DP, AD, allele balance, GQ, callability state, family segregation, gnomAD AF/AN, ClinVar, ACMG SF flag, ClinGen validity, GIAB tags | Strong | Yes | MVP |
| HGVS c./p. on MANE | `bcftools csq` emits amino-acid changes but not full HGVS strings; generate HGVS natively from MANE transcripts and the reference, validated against VEP 116.3 (arm64 Docker, `--gff` + `--fasta`, no cache) on the reportable list [197] | Strong | Yes | v2 |
| Population panel with ancestry groups and AN | gnomAD subset including `AF_mid`/`AN_mid`; warn when AN is small | Strong | Partial | v2 |
| Predictor panel | One calibrated predictor + AlphaMissense; SpliceAI and CADD only if the user installs them (non-commercial terms) [171][172] | Strong | Partial | v2 |
| CNV/SV tracks with dosage annotation | Manta/Canvas × ClinGen haploinsufficiency/triplosensitivity (CC0) | Moderate | Partial | v2 |
| Family filters and compound heterozygotes | Inheritance filters and gene-level compound-het grouping over the merged family BCF (oracle: slivar `compound-hets`, which reads BCSQ) [188] | Strong | Yes | v2 |
| De novo candidate screening | Trio filters (oracle `bcftools +trio-dnm3`); research only — without reads most candidates are artefacts | Moderate | Partial | Later |
| Export and provenance | VCF/TSV/clinician PDF with build, callers, thresholds, knowledge-base versions and app version | Strong | Yes | MVP |
| Clinician letter and confirmation pathway | Gene, MANE HGVS, position, zygosity, depth/allele balance, ClinVar accession/stars/date, rule applied; "confirm in a CLIA/CAP or ISO 15189 laboratory" | Strong | Yes | MVP |

### 4.11 Monitoring and re-analysis
Download whole ClinVar releases (weekly files; monthly archive on the first Thursday), re-annotate locally and keep a dated changelog per person (VUS→LP, P→B, new conflicts, new expert-panel reviews), prioritising changes that affect management. **MVP**: re-annotation and changelog on demand. **v2**: notifications within each person's opted-in categories, plus GenCC, CPIC and PharmCAT-definition diffs. Never query per-variant web APIs; the downloads are identical for every user and reveal nothing personal.

### 4.12 AI explanations (Later)
A local model (llama.cpp or MLX, sized for 32 GB) may explain *deterministic, versioned findings* with a citation per claim and refusals for diagnosis or dosing. Any MCP server must bind to 127.0.0.1 and warn that cloud LLM clients move genotype data off the machine. No published evidence shows that AI narratives improve understanding; build only after the core is validated.

## 5. Couple and offspring prediction: science and responsible design

### 5.1 What can be computed exactly
For independent single-gene conditions, a child's chances follow directly from the parents' genotypes; simulation adds nothing.

| Situation | Per-pregnancy chance |
|---|---|
| Both partners carry P/LP variants in the same autosomal-recessive gene (same or different variants) | 1/4 affected, 1/2 carrier, 1/4 neither; different variants produce compound heterozygotes, automatically *in trans* |
| One partner carries two P/LP variants in the same AR gene | in trans: always transmits one; in cis: transmits both or neither (1/2 each) |
| Mother carries an X-linked P/LP variant | each son 1/2 affected; each daughter 1/2 carrier |
| Father hemizygous for an X-linked variant | all daughters carriers; sons unaffected |
| One parent carries an autosomal-dominant P/LP variant | 1/2 × penetrance |
| Mother carries MT-RNR1 m.1555A>G | all children inherit it (heteroplasmy levels may shift) |
| Pseudo-autosomal regions | model as autosomal (the Y PARs are masked in this reference, §3.3) |
| Several independent conditions | P(any) = 1 − Π(1 − rᵢ) |

If one partner is a confirmed carrier and the other is **not assessed** in that gene, the chance is 1/4 × c, where c is the population carrier frequency. Chances apply independently to every pregnancy, and the report must say so.

### 5.2 Residual risk after a negative result
P(carrier | negative) = c(1 − DR) / (1 − c·DR). Examples: HBB with c = 0.04 and DR = 0.98 gives ≈0.083% (~1 in 1,200); with a known-carrier partner the offspring risk is ~1 in 4,800. For SMA when SMN1 is not assessed, DR = 0 and c stays ≈1/50; with a known-carrier partner the risk is 1 in 200; a dosage test (DR 90–95%) lowers the residual to ~1 in 700 [70]. DR must be derived per gene from the callability engine (the share of the gene's P/LP allele mass that falls in assessed regions and variant classes). ACMG notes that residual risk is never zero and advises against numeric residual-risk figures for multigene panels [61], so per-gene numbers belong in the professional view with their assumptions, and the lay view uses qualitative wording.

### 5.3 Relatedness of partners
Kinship estimates and runs of homozygosity show whether partners share recent ancestors. For first cousins F = 1/16; given that one partner carries an allele, the chance the other carries the same allele by descent is 1/8 (second cousins 1/32), so offspring risk is at least 1/32 (1/128). First-cousin marriage ranges from about 7% to 39% across Levantine countries, though it is declining [65]; a 2012 review gives the excess risk of birth defects for first-cousin offspring as roughly 1.7–2.8 percentage points above a 2–3% baseline [86]. If the partners are second cousins or closer, ACMG Tier 4 applies: widen the search genome-wide to all shared heterozygous P/LP or high-confidence loss-of-function variants [61]. This analysis is opt-in, framed neutrally and never presented as a verdict.

### 5.4 Phase
Two variants in one recessive gene in one person mean "affected" if in trans and "carrier" if in cis. A child's variants can be phased by transmission from both sequenced parents (`couple.phase()`), except at sites where all three trio members are heterozygous. A partner without sequenced parents cannot be phased this way: read-backed phasing needs reads, and statistical phasing of rare variants is unreliable, so the engine models both configurations and says "phase unknown". If a statistical phaser is ever needed, Beagle 5.5 (GPL-3.0; no pedigree option) is the reference; SHAPEIT5's GitHub repository was disabled when checked on 2026-11-03 [136][137].

### 5.5 What simulation is (and is not) for
Monte Carlo meiosis adds value only for linkage between nearby loci, genome-wide inheritance visualisations, sibling variability and polygenic distributions. The science behind it is well characterised:
- sex-specific genetic maps — deCODE 2019 (4.5 million crossovers; about 26 paternal and 44 maternal autosomal crossovers per meiosis) [79] or Bherer 2017 (GRCh37) [82];
- crossover interference (Housworth–Stahl gamma-escape model; Campbell 2015 parameters ship with ped-sim, GPL-3.0) [81]; modelling interference reduces the SD of relatives' IBD by 10.4%, and sex-specific maps raise it by 4.2% [80];
- full-sibling genome-wide IBD averages 0.498 (SD 0.036; range 0.374–0.617) [78];
- chrX: only the mother recombines; a father transmits his X intact to every daughter.
These numbers are also the validation targets for the family (§10.5) — which do not require simulating anyone.

### 5.6 Polygenic predictions for children
A child's polygenic score is distributed around the mid-parent value with variance equal to half the population variance [83]. Expected gains from embryo selection are small (about 2.5 cm of height or 2.5 IQ points, with wide intervals) [25]; within-family effects are smaller than population estimates and accuracy drops outside European ancestry [26][27]. ACMG (2024) says polygenic embryo screening is not appropriate for clinical use and should not be offered direct to consumers [84]; ESHG (2022) calls it unproven and unethical [85]; ASRM (Dec 2025) says it is not ready [18]; the UK HFEA says it is unlawful [19]. **Design**: at most an opt-in "sibling lottery" explainer showing absolute-risk ranges for validated medical scores; no ranking; no intelligence, education or behavioural traits; ancestry-accuracy warnings; off by default.

### 5.7 What parents' genomes cannot predict
About 70 de novo mutations per child, rising by ~1.51 per year of paternal age and ~0.37 per year of maternal age [76]; developmental disorders caused by de novo mutations in about 1 in 213 to 1 in 448 births, depending on parental age [77]; a 2–3% background risk of birth defects; chromosomal aneuploidy (maternal age; handled by prenatal screening). Every couple report must say that a "clean" report does not guarantee a healthy baby.

### 5.8 Patent landscape and the release gate (not legal advice)
| Patent / application | Scope | Owner | Status (source) |
|---|---|---|---|
| US 8,620,594 B2 | Virtual progeny genome from two parents | Ancestry.com DNA LLC | Expired 31 Dec 2025 for an unpaid maintenance fee (Official Gazette 24 Feb 2026, 1543 OG 373) [243][245] |
| US 8,805,620 B2 | Selecting a donor or reproductive partner via virtual progeny | Ancestry.com DNA LLC | Expired 12 Aug 2026 (Official Gazette 6 Oct 2026, 1551 OG 22–23) [242]; Google Patents still shows "Active – Reinstated" — stale; the reinstatement happened in 2018 [244] |
| US 10,916,332 B2 | Monte Carlo haplopaths with LD-based linkage probabilities | Ancestry.com DNA LLC | Expired 9 Feb 2025 (unpaid 3.5-year fee) [246] |
| US 17/160,191 (US 2021/0210161 A1) | Gamete-donor recommendation | Ancestry.com DNA LLC | Abandoned 6 Feb 2025 [249] |
| EP 2491170 / WO 2011/050076 | Same family | — | Refused / ceased |
| **US 11,545,235 B2** | Two parents' sequencing-derived diploid profiles → many virtual progenies whose gametes are simulated locus by locus with partly random, LD-derived linkage probabilities → per-gene phenotype probabilities → combined distribution (independent claims 1 and 10) | Ancestry.com DNA LLC | **In force** (3.5-year fee paid 23 Jun 2026; estimated expiry 2037-05-27) [247] |
| **US 10,658,068 B2** | Random virtual progenies + machine-learning deleteriousness scoring built on a phylogenetic tree (independent claims 1 and 22) | Ancestry.com DNA LLC | **In force** (fee paid 7 Nov 2023; estimated expiry 2034-12-12; next fee due 2027-11-19) [248] |
| US 8,543,339 B2 (23andMe) | Gamete donor selection via genetic calculations | 23andMe Genomics LLC | Expired 24 Sep 2025 [252] |

Residual risks on the dead patents: an expired patent can be reinstated on petition if the delay was unintentional (35 U.S.C. 41(c)(1); MPEP 2590) — US 8,805,620 was reinstated once before — and an abandoned application can be revived; intervening rights under 41(c)(2) are equitable, not automatic [250][251]. No reinstatement of US 8,805,620 appeared in the Gazette up to the 3 Nov 2026 issue [253]. Both active patents are US-only as far as could be verified (their European counterparts were withdrawn).

**Design options to put to counsel**: (a) exact per-variant Mendelian probabilities with no virtual progeny generated — the MVP; (b) a Monte Carlo simulator driven by pedigree-based, sex-specific genetic maps instead of LD-derived linkage probabilities (HapMap-style maps are themselves estimated from population/LD data, so the map's provenance matters); (c) a full GenePeeks-style simulator; (d) any machine-learning or phylogenetic scoring of simulated offspring (US 10,658,068). **Recommendation**: ship (a); keep the `couple.py` meiosis simulator behind a disabled feature flag and build or enable (b) only after a written freedom-to-operate opinion that also covers distributing an open-source tool run locally by end users; do not build (c), (d) or partner/donor pool ranking. Re-verify every status in USPTO Patent Center and the weekly Gazette immediately before release; automated access to Patent Center failed during this research.

### 5.9 Consent and reporting for couples
Both partners consent in the same session to the specific comparison. Default output is couple-level only: conditions where both carry P/LP variants in the same AR gene, and X-linked P/LP variants in the female partner — not each person's full carrier list. VUS are shown only in the partner of an identified carrier, and only with consent [61]. Adult-onset conditions are excluded by default. Every positive routes to genetic counselling and clinical carrier screening (including the SMN1, alpha-globin and FMR1 assays this data cannot replace). For context, Mackenzie's Mission screened 9,107 couples across ≥1,281 genes: 1.9% were at increased chance and 76.6% of those used or planned reproductive interventions, but at-risk participants reported more anxiety [75].

## 6. Knowledge base and licensing matrix
Dispositions: **Bundle** (ship in the repository/installer), **First-run** (downloaded by the separate updater as whole public files, identical for every user), **Oracle** (used only in development/CI to validate a native implementation; never shipped), **User-installed** (the app may call it if the user installs it under their own terms), **Link-only**, **Exclude**.

### 6.1 Data resources
| Resource | Licence / terms | Size | Build | Disposition | Notes |
|---|---|---|---|---|---|
| NCBI GRCh38 full analysis set FASTA [216] | NCBI: no restrictions | 861 MB | GRCh38 | First-run | Rename to match the header; MVP |
| Ensembl 116 GFF3 [164] | Ensembl open data (not re-verified) | 108 MB | GRCh38.p14 | First-run | MVP; `bcftools csq` |
| MANE v1.5 [163] | NCBI/EMBL-EBI public | ~20 MB | GRCh38 | First-run | MVP; uses `NC_` accessions — map to 1–22/X/Y |
| ClinVar GRCh38 VCF [36] | NCBI: no restrictions; not for diagnosis without professional review | ~192 MiB | GRCh38, no prefix | First-run + weekly | MVP |
| ClinVar `variant_summary` | NCBI | 458 MB | both | First-run (optional) | v2; CNVs and >10 kb variants |
| gnomAD v4.1.1 region subset [162][173][174] | CC0 (SpliceAI-derived fields CC BY-NC → drop them) | est. 1–3 GB | GRCh38, `chr` prefix | Built on first run by streaming fixed regions, or a project-hosted CC0 mirror | MVP global AF; v2 `_mid`; full genomes ~527 GiB; v4.1.1 updated annotations, not frequencies [175] |
| echtvar gnomAD v3.1.2 archive [185][186] | CC0 data | 7.6 GB (popmax 2.7 GB) | GRCh38 | Optional | No per-ancestry fields; the community v4.1 archive was withdrawn [187] |
| GIAB v3.6 stratifications [203] | NIST public | ~60 MB selected | GRCh38 (`chr`) | Bundle selected BEDs | MVP |
| GenCC [154] | CC0 | 27 MB | — | Bundle | MVP |
| ClinGen validity, dosage, actionability, BA1 list [168][169] | CC0 (logo restricted) | small | GRCh38 | Bundle | MVP |
| MONDO [155] | CC BY 4.0 | 51 MB OBO | — | Bundle | MVP; attribution |
| Orphadata [157] | CC BY 4.0 | 3 MB JSON / 52 MB XML | — | Bundle | MVP |
| MedlinePlus Genetics [158] | Public-domain text; images excluded | ~8 MB | — | Bundle | MVP; attribution |
| NCBI Gene summaries [159] | NCBI | 22 MB (filter to human) | — | Bundle | v2 |
| HPO [156] | Custom: no alteration, show version, acknowledgement | ~130 MB | — | First-run, unmodified | v2 |
| UniProt [160] | CC BY 4.0 | REST stream, filtered | — | Bundle filtered | v2 |
| PubTator3 mutation file [165] | US Government work | 111 MB | — | First-run | v2 |
| GWAS Catalog [161] | EBI terms; summary statistics CC0 | ~160 MB | GRCh38 | First-run | Later |
| AlphaMissense [170] | CC BY 4.0 | 0.64 GB | GRCh38 | First-run | v2 |
| REVEL | Unverified | — | — | Link-only until verified | — |
| CADD [172] | Non-commercial | very large | — | User-installed | — |
| SpliceAI [171] | Code PolyForm Strict; models CC BY-NC; scores academic-only | — | — | User-installed | — |
| OMIM | Licensed | — | — | Link-only | — |
| CPIC database v1.61.0 [96][97] | CC0 (no CPIC logo/acronym branding) | small | — | Bundle | MVP |
| ClinPGx/PharmGKB [98] | CC BY-SA 4.0 + usage policy (not for sale) | small | — | Separate attributed pack, first-run | v2 |
| PharmCAT 3.4.0 positions and allele definitions [287] | Distributed with PharmCAT (MPL-2.0); PharmVar terms unverified | 11 KB (positions) | GRCh38 (`chr`) | Bundle after terms check | MVP |
| IPD-IMGT/HLA 3.66.0 [100] | CC BY-ND | — | — | First-run; build the T1K reference locally; never redistribute derived files | Later |
| PGS Catalog scoring files [142] | Per score (EBI default; some CC BY-NC-ND; Khera GPS academic-only) | KB to 80 MB each | GRCh38 harmonized | Download on demand with the licence shown | v2 |
| HGDP plink2 build [110][111] | No analysis restrictions; cite Bergström 2020 | 1.6–2.3 GB | GRCh38 | First-run | v2 |
| 1000 Genomes 30x pgen [110] | Open | 3.2 GB | GRCh38 | Optional | v2 |
| AADR v66.p1 [108] | CC0 | ~4.1 GB (Human Origins) | GRCh37 | First-run | MVP/v2 (`ancestry.py`) |
| pgsc_calc reference panels [146] | Not stated | 6.9 / 15 GB | both | Avoid | — |
| PhyloTree 17 trees (haplogrep-trees) [118] | Tool MIT; PhyloTree data terms unverified | small | rCRS | Bundle after terms check | MVP |
| FamilyTreeDNA Mitotree | CC BY-NC-ND | small | — | User-installed | — |
| YFull YTree [120] | CC BY 4.0 | small | — | Bundle | MVP |
| YBrowse SNP data | Unverified | — | — | Check before bundling | MVP |
| hmmix hg38 helper files [126] | CC BY 4.0 | ~3.5 GB | hg38 | First-run | Later |
| HIrisPlex-S model [130] | Reproduction forbidden; EP2195448 [131] | — | — | Link-only | Later |
| CTGA [87] | Open web database; bulk terms unknown | — | — | Link-only | — |
| SNPedia | CC BY-NC-SA | — | — | Exclude | — |

### 6.2 Software
`ARCHITECTURE.md` ships only the Python standard library and bcftools/htslib/samtools; everything else is an oracle, an optional add-on or excluded.

| Tool | Licence | Disposition | Tier |
|---|---|---|---|
| bcftools / htslib / samtools 1.25 [177][289] | MIT/Expat (GPL when built with GSL; Homebrew lists GPL-3.0-or-later) | Product dependency (Homebrew) | MVP |
| PharmCAT 3.4.0 [88] | MPL-2.0 | Oracle for `pgx.py` (jar or arm64 Docker image) | MVP |
| Haplogrep 3 v3.3.2 [117] | MIT | Oracle for `haplogroups.py` | MVP |
| Yleaf 4.1.6 [119] | GPL-3.0 | Oracle | MVP |
| PLINK 2.0 beta 1.3 [116][152] | GPL-3.0+ | Oracle (KING, `--score`) | MVP |
| somalier 0.3.6 [135] | MIT | Oracle (identity/relatedness) | MVP |
| bedtools 2.31.1 | MIT | Development convenience | MVP |
| igv.js 3.8.10 [189] | MIT | Optional bundled JS | MVP/v2 |
| fastmixture 1.3.0 [124] | GPL-3.0 | Oracle for `ancestry.py` | MVP/v2 |
| FRAPOSA [125] | MIT | Oracle / reference for PCA projection | v2 |
| pgsc_calc 2.3.0 [143] | Apache-2.0 | Oracle for `prs.py` | v2 |
| slivar 0.3.4 [188], echtvar 0.2.4 [185] | MIT | Oracles / optional | v2 |
| Beagle 5.5 [136] | GPL-3.0+ | Reference only | Later |
| VEP 116.3 Docker [197] | Apache-2.0 | Oracle for native HGVS | v2 |
| T1K 1.0.10 [99] | MIT | Optional add-on | Later |
| ExpansionHunter v5.0.0, commit `9f5db1d4ab72016b2d93330b9792842d71582622` [227] | Apache-2.0 at the tag (COPYRIGHT.txt keeps an outdated GPL paragraph [240]) | Optional add-on, pinned commit; or the maintained Apache-2.0 fork bw2/ExpansionHunter [237] | Later |
| SMNCopyNumberCaller v1.1.2, commit `7fc5ca5a177f667a03d13f5b2f6d27cb8e0f3258` [228] | Apache-2.0 at the tag | Optional add-on, pinned commit | Later |
| Cyrius v1.1.1, commit `7c060db889a8c62dcb1244ed55b371062af4ad9b` [229] | Apache LICENSE file, GPL-3.0+ headers → treat as GPL | Optional add-on, separate process | Later |
| Gauchian v1.0.2, commit `371a6d79599389e590038c4fecf13ec853abb8ab` [230] | GPL-3.0+ | Optional research add-on, separate process | Later |
| Parascopy [71], StellarPGx [101], PyPGx 0.27.0 [102] | MIT | Optional add-ons | Later |
| bwa 0.7.19, minimap2 2.31, BBTools 40.05 | GPL-3.0 / MIT / BSD-3 | Optional add-on tier | Later |
| ped-sim [81] | GPL-3.0 | Reference only; not until FTO clearance | Later |
| hmmix [126], FLARE [139] | MIT / Apache-2.0 | Later | Later |
| OpenCRAVAT 3.2.4 core [190][191] | MIT (modules vary; large modules exceed the disk) | User-installed | Later |
| Exomiser 15.1.0 [192] | AGPL-3.0 (≥100 GB free disk recommended) | Later | Later |
| seqr [193], VarFish [194] | AGPL-3.0 / MIT | Design references only (≥32–64 GB RAM, ≥500 GB disk) | Exclude |
| Illumina master branches; PyPI `cyrius` 1.1.1 [232][241] | PolyForm Strict 1.0.0 | Exclude | — |
| Nirvana [195], ANNOVAR, SpliceAI code | Non-open | Exclude | — |
| ADMIXTURE, Neural ADMIXTURE, EIGENSOFT, yhaplo, Aldy, HLA-HD, xHLA | Academic/non-commercial | User-installed or exclude | — |
| GangSTR [239] | GPL-3.0+ (contradictory LICENSE file) | Not needed | — |

### 6.3 Licence-compliance rules for the build
1. **Native re-implementations** (PharmCAT matcher, HaploGrep classifier, KING-robust, supervised admixture, PGS scoring) are written from published methods and open data. Do not copy PharmCAT (MPL-2.0, file-level copyleft) or GPL code into Mendel unless those files keep their licence and Mendel's own licence is compatible; record the provenance of every data file the native engines read.
2. Pin any third-party source by **commit and tree SHA**, not by tag name; record the SWHID, LICENSE path, blob SHA-1 and SHA-256 and SPDX expression in an SBOM. Canonical blob SHA-1s: Apache-2.0 `d645695673349e3947e8e5ae42332d0ac3164cd7`; GPL-3.0 `f288702d2fa16d3cdf0035b15a9fcbc552cd88e7`; PolyForm Strict (reject) `062a8f073263ffa018ca4b11a1f6ea880111135d`. GitHub's licence detection reports NOASSERTION for several of these tags and must not be trusted.
3. CI fails if "PolyForm" appears anywhere in a vendored tree, or if any dependency resolves to PyPI `cyrius`.
4. Run any GPL add-on as a separate program (GPLv3 "aggregate" clause [234]) and ship its source and licence; keep Apache LICENSE/COPYRIGHT files and mark changes (Apache-2.0 §4 [233]).
5. Show attribution, version and access date for every data resource in the app; never alter HPO terms; keep ClinPGx in its own share-alike pack.
6. The Illumina tag analysis is engineering due diligence, not legal advice; a public question to Illumina about ExpansionHunter's licence files (issue #219) is unanswered [240].

## 7. UX, ethics and privacy guidelines

### 7.1 Report structure
Layered and result-first: a one-line plain-language result → "What this means for you" → "What you can do next" → "Support and trusted information" → a collapsible "Technical details" layer, plus a printable clinician page [254][43]. Single column, clear headings, short paragraphs, a personal tone, risk graphics, and links only to vetted sources. Render both the lay summary and the ACMG-style technical report from the same result object (the `summary` / `items` / `limitations` / `sources` envelope in `ARCHITECTURE.md` already fits). Borrow FDA's special control for DTC genetic-health-risk tests — at least 90% comprehension of each concept in user testing — as an internal QA target [258].

### 7.2 Risk communication
Use absolute natural frequencies with one fixed denominator and an explicit time frame ("about 45 of 100 people with this result by age 70, compared with about 12 of 100 in the general population"), put the baseline next to the incremental risk, use 100-icon arrays, and give both positive and negative framing; never relative risk alone, and never "1 in X" formats with changing denominators [255][256][257]. Keep icon-array size constant across the app, because 1,000-icon arrays make risks feel more serious [256]. Penetrance tables need a citation, an age range and a range rather than a point estimate — and most published estimates come from European-ancestry cohorts.

### 7.3 Status vocabulary and negative results
Five statuses per condition: **Variant found / Carrier**; **No variant found** (REF_CERTIFIED coverage only, with residual-risk wording where validated); **Partially assessed** (names the common causes that could not be checked); **Not assessed** ("this is not a negative result", with the population chance and the exact clinical test that would answer the question); **Uncertain variant** (hidden by default). Every gene or condition page carries a "What this test could not see" panel: the callability bar, the variant classes not assessed (repeat expansions, small CNVs, copy-number genes, pseudogene regions, mosaicism) and the fixed sentence "No variant found does not mean no risk" [29][61]. Use one controlled vocabulary — "likely pathogenic" means "more than 90% certain to be disease-causing" [43] — never "damaging" in lay text, and add a lint step that blocks forbidden terms in lay templates.

### 7.4 Variants of uncertain significance
Hidden from the lay view (at most a neutral count): 91% of reclassified hereditary-cancer VUS were downgraded [259], and 80% of reclassified VUS among 1.69 million people became benign or likely benign; people outside European-White groups carry more VUS per gene [260], so users of under-represented ancestries should expect more. The professional view lists VUS with conflicts, last-evaluated date and a "watch" flag fed by the ClinVar diff (§4.11).

### 7.5 Consent tiers and gating
All high-impact categories are locked by default. Each unlocks after a short decision aid and a comprehension check, with consent recorded locally (timestamp, content version) and revocable at any time [258][281]. Tiers:
- **A** — serious conditions with limited prevention (APOE, neurodegenerative genes);
- **B** — actionable adult-onset findings (ACMG SF v3.3: cancer, cardiac, metabolic);
- **C** — reproductive carrier status and the couple comparison;
- **D** — pharmacogenomics;
- **E** — family-structure analyses (relatedness, ROH, partner kinship).

HTT and other untreatable predictive repeat results are not offered in the lay view [47]. For minors: block predictive adult-onset results, APOE and carrier results that are not clinically indicated; disclose only findings with clinical utility in childhood (ASHG 2015) [261].

### 7.6 Family-specific ethics
- **Relatives**: a result that implies something about another profile ("this may matter for your family") is a disclosure; inferred status of another person is shown only with that person's consent. Offer a family letter the user shares themselves; never auto-share between profiles.
- **Unexpected relatedness / misattributed parentage**: trio QC will detect it. Ask each adult *before* analysis whether they want to be told. The default message is neutral and private ("the data do not match the relationships entered; sample mix-ups are a common cause"), with no "non-paternity" label, no kinship coefficients in the lay view, and a suggestion to talk to a genetic counsellor first [262].
- **ROH and consanguinity**: long ROH in a child reveal the parents' relatedness — private information about the parents. ACMG advises a deliberate reporting policy [263]. Show ROH only after opt-in, framed neutrally ("common in many communities"), and link it only to recessive-condition relevance.
- **Couples**: dual consent and couple-level outputs (§5.9).

### 7.7 Emotional safety
One sensitive topic at a time; a pre-unlock check-in ("Is now a good time? Would you like someone with you, or to view this with a counsellor?"); options to defer and to re-hide; coping content; crisis resources localised to the user's country. REVEAL's reassuring results came *with* counselling, and baseline distress predicted distress after disclosure [48]; patients who viewed abnormal results before speaking with a clinician reported more worry (16.5% vs 5.0% for normal results) [293].

### 7.8 Confirm-and-counsel pathway
Every potentially actionable result says it is not a diagnosis; recommends confirmation in a clinical (CLIA/CAP or ISO 15189) laboratory before any medical decision [22][23]; offers the clinician letter; and links a genetic-counsellor directory (NSGC's covers the US and Canada only — localise for the user's country) [276]. Pharmacogenomic results add "do not start, stop or change a medicine based on this result" [29].

### 7.9 Privacy architecture (local-first, enforced)
- **Network isolation**: the analysis process has no outgoing-network permission (for a sandboxed macOS app, the `com.apple.security.network.client` entitlement is absent) [266]; a separate updater with no access to genome data fetches only whole public files with checksums and shows exactly what it fetched. A CI test fails on any outbound connection from the analysis core.
- **No per-variant or per-gene lookups** against external services: variant-presence queries can re-identify people (about 5,000 queries suffice for a 1,000-person beacon) [166], and genomes reveal surnames and relatives [264][265]. Remote region queries to gnomAD buckets reveal the gene and the user's IP to the cloud host — never in default mode.
- **Zero telemetry**: avoid or disable tools that report usage by default (Homebrew analytics — set `HOMEBREW_NO_ANALYTICS=1` [272]; Next.js telemetry [273]; DuckDB installs extensions from the internet on first use [285]); no CDN fonts or scripts; CSP `connect-src 'self'`; bind to 127.0.0.1 and reject foreign Host headers (already in `ARCHITECTURE.md`).
- **Read-only ingestion**: user-selected read-only access to the external drive [286]; checksums; never write indexes or temporary files beside the originals.
- **Encryption at rest**: require FileVault. For per-person encryption without third-party Python packages, store each person's `data/genomes/<id>/` in an encrypted APFS disk image (`hdiutil`, built into macOS) with its passphrase in the login Keychain (`security`); if a dependency is acceptable, SQLCipher (BSD-style) [270], DuckDB's AES-256-GCM database encryption [268] or `age` (BSD-3) [269] are alternatives, with keys wrappable by a non-exportable Secure Enclave key gated by Touch ID [267]. Always keep a printed recovery passphrase — Secure Enclave keys are device-bound.
- **Deletion**: destroy the person's key or disk image first, then remove files; per-file overwriting is unreliable on SSDs (NIST SP 800-88 Rev. 2) [271]. Keep data out of iCloud-synced Desktop/Documents folders, warn when exporting there, and default exports to an encrypted container.
- **No accounts and no servers.** The 2023 23andMe breach (about 6.9 million users) and the transfer of its data through bankruptcy [13][294] are the clearest arguments for this design.

### 7.10 Legal and regulatory notices
Mendel is not a diagnostic test. FDA authorised DTC genetic-health-risk reports under 21 CFR 866.5950 with special controls [258]; its authorised BRCA report covers only three Ashkenazi founder variants, and no DTC test that predicts drug response is authorised [29]. The LDT rule was vacated on 31 Mar 2025 and the regulation reverted on 19 Sep 2025 [57]. FDA re-issued its clinical-decision-support and general-wellness guidances in January 2026, and how they apply to a free, local, open-source interpreter is unsettled [277][278]. GINA covers health insurance and employers with ≥15 employees, but not life, disability or long-term-care insurance [58]; GDPR treats genetic data as special-category data [279]. Rules differ by jurisdiction and none of this is legal advice — **get regulatory counsel before offering Mendel as a product or service**.

### 7.11 Accessibility and language
Target WCAG 2.2 AA: 4.5:1 text contrast, 3:1 for chart elements, no meaning carried by colour alone, reflow at 320 CSS px, 24×24 px pointer targets, and no cognitive-test authentication (support Touch ID and password managers) [274]. About 1 in 12 men have a colour-vision deficiency [283], so use the Okabe–Ito or Paul Tol palettes with redundant encoding [284], and give every chart an equivalent data table. Write to the CDC Clear Communication Index (one main message first; probability words paired with numbers) [275]. Offer other languages (e.g. Arabic) alongside English; MedlinePlus Genetics is English-only, so translations need professional review.

## 8. Recommended architecture and tool stack

### 8.1 Fit with `ARCHITECTURE.md`, and recommended deltas
The "Mendel" design — Python standard library plus the bcftools/htslib/samtools CLIs, a single-page UI on 127.0.0.1, read-only sources, evidence grades, layered disclosure, opt-in sensitive categories, and native re-implementations of published algorithms instead of Java or third-party Python packages — matches what the research supports and fits the hardware and disk [280]. Full platforms are not a viable base on such a laptop: seqr wants ≥32 GB RAM, 500 GB disk and ~350 GB of reference data [193]; VarFish 64 GB RAM and 600+ GB disk [194]; Exomiser ≥100 GB free disk [192]; Nirvana is archived under PolyForm Strict [195]; OpenCRAVAT's useful modules exceed the disk (gnomAD4 23 GB, CADD 87 GB) [191]. Recommended deltas:
1. **Two thresholds, not one.** Keep `cds_coverage()`'s depth ≥8 as "covered" and `couple.trusted()`'s PASS + depth ≥8 as the trust rule for *variant* calls; add `ref_certified` at t* (interim ≥15 diploid / ≥6 haploid) and use only that for "no variant found". Parse `INFO/MinDP`, `INFO/MIN_DP` and `FORMAT/MIN_DP`.
2. **Richer genotype states.** `Genome.genotypes()` should return `variant | ref_certified | uncertified | not_assessed | not_applicable` (instead of `alt | ref | other | nocall`) plus the reason (depth, GT missing, filter, stratum). Absent positions are `not_assessed`, never `ref`.
3. **Reference gate.** `resources/ref/GRCh38.fa.gz` must be the renamed NCBI analysis set whose `.fai` exactly matches the gVCF `##contig` lines (§3.3); `ingest.py` refuses mismatches.
4. **PARs.** `Genome.ploidy()` treats X PARs as diploid for males (the Y PARs are masked in this reference).
5. **Couple endpoint.** `/couple` returns exact chances; the meiosis simulator in `couple.py` ships behind a disabled feature flag until the freedom-to-operate opinion (§5.8). Rename the endpoint's purpose from "offspring simulation" to "offspring chances".
6. **Oracles in CI.** Each native engine has a pinned oracle and a golden test set (table below); a release requires agreement.
7. **Network split.** `kb.setup()` (network) runs as a separate process from analysis (no network), with a signed download manifest.
8. **Provenance in every result.** Add `thresholds` (t*, per-bin miss rates), `reference` (FASTA name + checksum), tool versions and knowledge-base versions to `_meta`/`sources`.

### 8.2 Components
```
External drive (read-only) ──copy small files──► ingest.py ──► data/genomes/<id>/ (input.vcf.gz + .tbi, sv, cnv, 23andMe, sha256)
                                                     │  reference gate · header audit · normalise · csq · ClinVar · sex · QC
                                                     ▼
Analysis core — no network (Python stdlib + bcftools/htslib/samtools)
  core.genotypes() four-state lookup · variants.py · health · carrier · pgx (native matcher) · haplogroups · traits
  family (KING-robust, Mendel errors, inheritance HMM) · couple (exact engine; simulator flag OFF) · ancestry · prs · roh · explorer
                                                     ▼
resources/kb.sqlite (versioned knowledge) · data/genomes/<id>/results/*.json · consent ledger
                                                     ▼
server.py on 127.0.0.1 (React UI; optional igv.js) · printable clinician pages
Updater (separate process; whole public files only; checksums; no genome access)
Development only: oracle tools (PharmCAT, Haplogrep 3, PLINK 2, somalier, Yleaf, fastmixture, pgsc_calc, VEP Docker)
Optional future add-ons: FASTQ baiting → mini-BAMs → T1K, CYP2D6 consensus, SMN1 caller, ExpansionHunter
```

### 8.3 Tool versions (macOS arm64)
| Role | Tool | Version | Install |
|---|---|---|---|
| Product | bcftools / htslib (bgzip, tabix) / samtools | 1.25 (27 Oct 2026) | `brew install bcftools htslib samtools` [289] |
| Product | Python | standard library only (system Python 3.15 is fine) | — |
| Oracle | PharmCAT | 3.4.0 (14 Jul 2026) | `pharmcat-3.4.0-all.jar` (Java 21 present) or `pgkb/pharmcat:3.4.0` arm64 Docker [88] |
| Oracle | Haplogrep 3 | 3.3.2; tree `phylotree-rcrs@17.3` | release jar; `haplogrep3 install-tree phylotree-rcrs@17.3` [117][118] |
| Oracle | Yleaf | 4.1.6 | bioconda (noarch) [119] |
| Oracle | PLINK 2 | beta 1.3 (2026-10-31) | `plink2_mac_arm64_20261031.zip` or `brew install plink-ng` [116] |
| Oracle | somalier | 0.3.6 | `brew install somalier` + `sites.hg38.nochr.vcf.gz` [135] |
| Oracle | fastmixture | 1.3.0 | `pip install fastmixture` in a throwaway env [124] |
| Oracle | pgsc_calc | 2.3.0 | Nextflow + Docker (`-profile docker,arm`) [143] |
| Oracle | VEP | 116.3 | `ensemblorg/ensembl-vep:release_116.3` (arm64) [197] |
| Optional UI | igv.js | 3.8.10 | vendored JS [189] |
| Add-on (Later) | bwa 0.7.19 · minimap2 2.31 · BBTools 40.05 · T1K 1.0.10 · ExpansionHunter 5.0.0 · SMNCopyNumberCaller 1.1.2 · Cyrius 1.1.1 · StellarPGx · PyPGx 0.27.0 | — | Homebrew/bioconda/pinned commits |

### 8.4 Core pipeline (templates; validate on one chromosome first)
```bash
set -euo pipefail
REF=resources/ref/GRCh38.fa.gz                                  # renamed NCBI analysis set
NCBI=https://ftp.ncbi.nlm.nih.gov/genomes/all/GCA/000/001/405/GCA_000001405.15_GRCh38/seqs_for_alignment_pipelines.ucsc_ids
# 0. Reference (only after the §3.10 contig diff is empty; verify against md5checksums.txt)
curl -O "$NCBI/GCA_000001405.15_GRCh38_full_analysis_set.fna.gz"
gzip -dc GCA_000001405.15_GRCh38_full_analysis_set.fna.gz \
 | awk '/^>/{n=substr($1,2); if(n=="chrM")n="MT"; else sub(/^chr/,"",n); print ">" n; next}{print}' \
 | bgzip -@8 > "$REF" && samtools faidx "$REF"

# 1. Ingest one person (the source path is read-only; everything is written under data/)
cp "/Volumes/<drive>/<person>/snp-indel.genome.vcf.gz" data/genomes/P/input.vcf.gz
shasum -a 256 data/genomes/P/input.vcf.gz >> data/genomes/P/MANIFEST.sha256
bcftools index -t data/genomes/P/input.vcf.gz

# 2. Family gVCF merge: explicit hom-ref / no-call for everyone at every site
PRIMARY=$(echo {1..22} X Y MT | tr ' ' ',')
bcftools merge -g "$REF" -r "$PRIMARY" data/genomes/*/input.vcf.gz -Ob -o work/family.g.bcf && bcftools index work/family.g.bcf

# 3. Variant view: sites where anyone is non-ref; trim unobserved alleles; split and left-align
bcftools view -a -i 'GT="alt"' work/family.g.bcf -Ou \
 | bcftools norm -m -any -f "$REF" -Ou \
 | bcftools view -i 'GT="alt"' -Ob -o work/family.var.bcf

# 4. Consequences (one record at a time) and ClinVar (match normalised alleles, never rsIDs)
bcftools csq --local-csq --phase a -f "$REF" -g resources/ensembl/Homo_sapiens.GRCh38.116.gff3.gz \
  work/family.var.bcf -Ob -o work/family.csq.bcf
bcftools annotate -a resources/clinvar/clinvar.vcf.gz \
  -c INFO/CLNSIG,INFO/CLNREVSTAT,INFO/CLNDN,INFO/CLNSIGCONF,INFO/ALLELEID,INFO/GENEINFO,INFO/CLNVC \
  work/family.csq.bcf -Ob -o work/family.ann.bcf     # confirm allele-exact matching in the installed version

# 5. Callability intervals per person (blocks and single-site ref records)
bcftools query -i 'GT="ref"' -f '%CHROM\t%POS0\t%END\t[%DP]\t%FILTER\n' data/genomes/P/input.vcf.gz > work/P.ref.tsv
#    REF_CERTIFIED = DP >= t (15 diploid / 6 haploid) and FILTER in {PASS,.}, minus GIAB lowmap/segdup intervals;
#    UNCERTIFIED = other ref records; NOT_ASSESSED = complement of all record spans.

# 6. Runs of homozygosity at panel sites (blocks lack PL in these files, so use GT-only mode)
bcftools view -R resources/roh/panel.bed data/genomes/P/input.vcf.gz -Ou \
 | bcftools convert --gvcf2vcf -f "$REF" -Ou \
 | bcftools view -T resources/roh/panel.bed -Ou \
 | bcftools +setGT -Ou -- -t q -n . -i 'GT="ref" && FMT/DP<15' \
 | bcftools roh -G30 --AF-file resources/roh/panel.tsv.gz -o work/P.roh.txt
```

**Oracle commands (development and CI only)**
```bash
# Relatedness and Mendelian checks
plink2 --bcf work/family.var.bcf --chr 1-22 --snps-only --max-alleles 2 --make-pgen --out work/fam
plink2 --pfile work/fam --make-king-table --out work/fam            # KINSHIP, IBS0, HETHET ...
somalier extract -d work/somalier -s sites.hg38.nochr.vcf.gz -f "$REF" data/genomes/P/input.vcf.gz
somalier relate --ped family.ped work/somalier/*.somalier
bcftools +mendelian2 work/family.var.bcf -P family.ped --rules GRCh38 -m c
# Haplogroups
bcftools view -r MT -i 'GT="alt"' data/genomes/P/input.vcf.gz -Oz -o work/P.MT.vcf.gz
haplogrep3 classify --tree phylotree-rcrs@17.3 --in work/P.MT.vcf.gz --out work/P.hg.txt --extend-report
Yleaf -vcf work/P.Y.vcf.gz -o work/P.yleaf --reference_genome hg38    # test whether chrY naming is required
# PharmCAT oracle: chr names, forced records at every PGx position, low-quality genotypes set to missing
awk 'BEGIN{for(i=1;i<=22;i++)print i"\tchr"i; print "X\tchrX"; print "Y\tchrY"; print "MT\tchrM"}' > chrmap.txt
bcftools annotate --rename-chrs chrmap.txt data/genomes/P/input.vcf.gz -Oz -o work/P.chr.g.vcf.gz && bcftools index -t work/P.chr.g.vcf.gz
POS=pharmcat_positions_3.4.0.vcf.bgz                                 # from the PharmCAT 3.4.0 release
CHRREF=GCA_000001405.15_GRCh38_full_analysis_set.chr.fa.gz            # original chr-named FASTA, bgzipped + faidx
bcftools merge -g "$CHRREF" work/P.chr.g.vcf.gz "$POS" -Ou \
 | bcftools view -s ^PharmCAT -T "$POS" -Ou \
 | bcftools annotate -x INFO/END -Ou \
 | bcftools +setGT -Ou -- -t q -n . -i 'GT="ref" && FMT/DP<15' \
 | bcftools +setGT -Ou -- -t q -n . -i 'GT="alt" && (FMT/DP<8 || FMT/GQ<20)' \
 | bcftools view -a -Oz -o work/P.pgx.vcf.gz
pharmcat_vcf_preprocessor -vcf work/P.pgx.vcf.gz -refFna GRCh38.p13.fa.gz -o work/pgx/   # PharmCAT's reference [288]
java -jar pharmcat-3.4.0-all.jar -vcf <preprocessed VCF> -po work/P.outside.tsv \
  -reporterJson -reporterHtml -reporterCallsOnlyTsv -o work/pgx/
```
Notes: never pass `-0`/`--missing-to-ref` to the preprocessor; keep its `missing_pgx_var.vcf`; PharmCAT 3.4.0 recommends bcftools 1.24 or later. Each native engine must reproduce the oracle's diplotypes, kinship categories, haplogroups and scores on the golden set before release.

### 8.5 Data model additions
- `kb.sqlite`: `health_sf` (versioned SF rule table), `carrier_genes` (Tier 3 + Levant add-ons, version and source), `carrier_guardrails`, `risk_alleles`, `pgx_sites` / `pgx_alleles` / CPIC recommendation tables, `explorer_conditions` (MONDO, MedlinePlus, Orphanet), `gencc`, `clingen_dosage`, `kb_versions` (resource, version, date, checksum, licence, attribution string).
- Per person: a compact callability track (`callability.bed.gz` with state codes), `results/*.json` in the existing envelope with `_meta.thresholds` and `_meta.reference`, and a consent ledger (category, decision, timestamp, content version).
- Family: `family/<run>.json` with kinship table, Mendelian error rates by stratum and depth bin, t* estimates and phase sets.

## 9. Roadmap

### 9.1 MVP (first release)
| Area | Contents | Why now |
|---|---|---|
| Foundation | Read-only ingest; reference gate; header audit; four-state callability map; family merge; sample QC; KING-robust relatedness; Mendelian QC; GIAB tags; t* calibration | Every other result depends on it |
| Health (`health.py`) | ACMG SF v3.3 (opt-in tier B), ClinVar tiering, frequency checks, coverage-aware negatives, clinician letter; opt-in risk alleles HFE, F5, F2, LPA, TTR | Strong evidence; actionable |
| Carrier (`carrier.py`) | Tier-3 SNV/indel layer, HBB module, X-linked carriers, MEFV with guardrails, explicit "not assessed" genes, curation guardrails | Strong evidence; Levant relevance |
| Couple (`couple.py`) | Exact Mendelian engine, couple-level reporting, dual consent, opt-in partner kinship and Tier-4 trigger, validated on the parents against their children; simulator flag OFF | Core goal; no patent exposure |
| PGx (`pgx.py`) | Native PharmCAT-compatible matcher for 21 genes + MT-RNR1; CYP2D6 "partial"; sex-aware G6PD; RYR1 card; medication explorer; safety card; QC gates; family consistency; PharmCAT oracle agreement | Strong evidence; inexpensive |
| Haplogroups | mtDNA (all five) and Y (three males) with family-consistency checks | Inexpensive; strong validation value |
| Explorer | Condition search, GenCC/ClinGen validity, gene-region view with coverage, ClinVar, MedlinePlus pages | Core goal |
| Advanced | Variant table; export with provenance | Professional use |
| Trust | Consent ledger and gating, privacy hardening, notices, accessibility, ClinVar re-annotation changelog | Non-negotiable |
| Optional in MVP | `ancestry.py` regional admixture (opt-in, conservative labels, uncertainty shown); ROH computed internally for the Tier-4 trigger but displayed only after tier-E opt-in | Already designed; low marginal cost |

### 9.2 v2
gnomAD `_mid` subset with residual-risk calculator and Levant priors; APOE (opt-in with education); extended moderate-penetrance cancer genes; SF CNV/SV screen; novel-LoF triage; calibrated predictors and AlphaMissense; native HGVS validated against VEP; compound heterozygotes and family filters; PCA projection; ROH display; IBD segments; polygenic scores (block-aware, sparse scores first, HGDP-based reference distributions for dense scores, absolute-risk display); traits pack (lactase with Middle Eastern alleles, ABCC11, FUT2, ALDH2/ADH1B, TAS2R38, MC1R, ABO); professional gene cards, HPO search, offline literature, opt-in gene-level online literature; ClinVar/GenCC/CPIC change notifications; per-person encryption; couple PGx explorer; 23andMe-format ingestion and exports; Arabic language layer; family-communication letters. If `prs.py` must ship earlier, restrict it to sparse scores whose gnomAD calibration has been validated, opt-in and labelled "research preview".

### 9.3 Later
Optional read-based add-ons (FASTQ baiting → mini-BAMs: SMN1/2 copy number, CYP2D6 consensus, HLA via T1K, ExpansionHunter research flags, UGT1A1 re-genotyping, GBA1 research calls); Monte Carlo offspring simulation (only after FTO); polygenic "sibling lottery" explainer; local ancestry; archaic segments; qpAdm models; local AI explainer and localhost MCP; full re-alignment and modern re-calling (needs a ≥200 GB writable SSD); mitochondrial heteroplasmy (vendor VCF); Exomiser-style phenotype prioritisation; ACMG points sandbox; HLA non-PGx insights; Locityper; GWAS browser; RhD; HIrisPlex-S genotype display (after 2027-08-20 and licence review); weak "fun" traits; Arab-optimised PGS sensitivity analysis; de novo candidate screening.

### 9.4 Excluded, with reasons
- Embryo ranking (PGT-P) and polygenic "virtual babies" — professional bodies advise against; unlawful in the UK [18][19][84][85].
- Intelligence, education, personality, political, nutrition and fitness reports; HLA matchmaking — no or weak evidence, and real potential for stigma [30][31].
- Donor/partner pool ranking — no data, ethical risk, and closest to the patent claims [244][249].
- HTT and other untreatable predictive results in the lay view [47].
- Condition-count marketing ("15,000+ conditions").
- PolyForm Strict builds; ADMIXTURE, EIGENSOFT and yhaplo as dependencies; bundled SpliceAI or CADD (licences).
- Per-variant online queries, third-party scripts, telemetry and user accounts (privacy).
- SNPedia layer (non-commercial share-alike, stale, unreviewed).
- Re-implementing the HIrisPlex-S predictor (reproduction forbidden; patent to 2027-08-20).
- Full platforms (seqr, VarFish, Exomiser) as a base (hardware) [192][193][194].

### 9.5 Gates between tiers
- **Before MVP code**: the §3.10 checks are done, the reference is confirmed, and certifiable fractions are measured.
- **Before MVP release**: the §10.9 acceptance criteria are met; a genetic counsellor has reviewed the lay copy; regulatory counsel has been consulted; the no-egress test passes; native engines agree with their oracles.
- **Before read-based add-ons**: per-person depth known (≥30x, or a documented lower value), PCR-free status known, and baited-vs-full concordance shown on a GIAB sample.
- **Before any Monte Carlo**: a written FTO opinion and a fresh Gazette check.
- **Before polygenic scores**: licence gating and the reference distribution work; lay copy has been tested.

## 10. Validation plan using the family

Two children cannot calibrate probabilities; the family validates *data, code paths, phasing and ploidy*. External truth comes from GIAB.

### 10.1 Pre-flight and gap tests (one person first)
1. Header audit and reference diff (§3.10).
2. Record census: counts and base pairs of blocks, MinDP=0 blocks and GT-missing blocks; FILTER × depth on blocks.
3. **Merged-span test**: merge `[POS0, END)` record intervals per chromosome and compare with the NCBI non-N length on chromosomes the analysis set leaves unmasked (1–4, 6–13, 15–18, 20, X) [224]. Expected: span < non-N length, because read-free positions are omitted. A span equal to the full contig length, or any record inside an N-run, means the vendor post-processed the file — revisit §3.2.
4. **Deletion-interior test**: the record right after a homozygous deletion should be a block starting at POS+1 with MinDP=0 (often GT `./.`), proving that MinDP=0 does not mean "no reads".
5. **Female chrY test** (the women): the ~23.3 Mb of non-N male-specific Y sequence should be almost entirely absent.

### 10.2 Identity, sex and relatedness (expected outcomes)
| Sample / pair | Expected | If not |
|---|---|---|
| The men | Male: haploid non-PAR X genotypes, Y calls present | Check whether a sex file was used; stop and investigate |
| The women | Female | Same |
| Each parent–child pair | KING kinship 0.177–0.354 and IBS0 ≈ 0 (parent–offspring) [114][115] | Suspect a sample swap first; follow each adult's pre-declared disclosure preference |
| The two children | Kinship ≈0.25 with IBS0 > 0 (full siblings) | Same |
| The two parents | <0.0442 if unrelated; 0.0442–0.0884 = third degree | Informs Tier-4 context for their children (opt-in) |
| The partner vs each of the others | Unrelated | Any signal → couple Tier-4 flag (opt-in) |

The native KING-robust implementation must agree with PLINK 2 and somalier; disagreements are treated as pipeline or sample problems first.

### 10.3 Mendelian consistency and hom-ref threshold calibration
- Trio checks for both children against their parents with GRCh38 X/Y rules: error rates by GIAB stratum (easy vs difficult), variant type (SNV/indel) and depth bin; flag anyone whose rate exceeds twice the family median.
- Raw Mendelian errors understate hom-ref misses: a child's missed heterozygote is detectable only when a parent is hom-alt; at most ~34% of genotyping errors are detectable in four-person families [220], and inheritance-state analysis of a quartet caught ~70% of sequencing errors [221]. So use **anchored estimators** inside GIAB not-in-all-difficult regions, minus any Manta/Canvas copy-number change:
  - **E1 (child miss)**: a child's certified 0/0 block at a site where a parent is a confident hom-alt;
  - **E2 (parent miss)**: a parent's certified 0/0 block at a site where a child is a confident heterozygote and the other parent is certified 0/0 at depth ≥25;
  - anchors: depth 20–60, GQ ≥30, biallelic, heterozygote allele balance 0.3–0.7;
  - depth bins of the focal person's block: 6–7, 8–9, 10–11, 12–14, 15–19, 20–24, ≥25; miss rate = misses ÷ (anchor density × base pairs in the bin);
  - SNVs, indels and haploid X/Y separately; optionally a sibling IBD2-discordance estimator (in IBD2 segments, one sibling's certified 0/0 opposite the other's confident heterozygote is a miss).
- **Pre-registered decision rule**: t* is the lowest bin whose miss rate is within 2× of the ≥25 plateau (Holm-adjusted p > 0.05), with every higher bin also passing. Publish t*, the per-bin table with Clopper–Pearson intervals, and each person's certified CDS fraction at t* in every report's provenance. Modelling puts t* for SNVs anywhere from ~8 to ~15, higher for indels — the data must decide.

### 10.4 Uniparental and X checks
The mtDNA haplogroup is identical for the mother and both children; the son's Y haplogroup is identical to the father's; the son's non-PAR X alleles are all present in the mother; wherever the father is hemizygous alt on non-PAR X, the daughter carries the alt allele; the partner is independent of all of these.

### 10.5 Sibling IBD and crossovers
After transmission phasing: the siblings' genome-wide IBD near 0.498 (SD 0.036) with IBD2 near 25% [78]; autosomal crossover counts per meiosis in the expected ranges (about 26 paternal, about 44 maternal) [79]. These come from the inheritance-state map, not from simulation.

### 10.6 Predicted versus actual offspring (the parents run as a "couple")
1. Run the couple engine on the parents exactly as it will later run on a prospective couple.
2. **Possibility check**: every observed genotype of both children at every carrier, PGx and risk-allele locus must be among the predicted possible outcomes — 100% expected; any violation is a bug, a genotype error or a de novo event to review.
3. **Transmission check**: across thousands of sites where exactly one parent is heterozygous and the other is certified hom-ref, the fraction transmitted to each child should be ≈0.5 (binomial test); a skew suggests reference bias or mis-calls.
4. **Phase-dependent predictions**: where a parent carries two variants in one gene, each child must have received one parental haplotype consistent with the trio phase.
5. **PGx**: each child's diplotype is composed of parental haplotypes; MT-RNR1 status matches the mother's; the son's G6PD allele is one of his mother's.
6. **PGS (v2)**: across many scores, z = (PGS_child − midparent) / √(Var/2) should look roughly standard normal — a weak, correlated check.
7. Report all of these as consistency checks, not as calibration of probabilities.

### 10.7 External accuracy: GIAB HG002 DNBSEQ self-benchmark
Stream chr20 from the public HG002 BGIseq 2×150 bp 100x GRCh38 BAM (390 GB in total; its library included a PCR step) [204]; subsample to each family member's depth; call with bcftools 1.11 (biocontainer under amd64 emulation) using the exact command lines from the test files' headers; score against GIAB v5.0q and v4.2.1 within the v3.6 strata [205][203]; compute per-stratum precision/recall and the miss rate of certified blocks per depth bin. Use it to check the anchored estimators and to calibrate confidence tiers. Caveat: the vendor's aligner and preprocessing are unknown.

### 10.8 Cross-file checks
The 23andMe-format file vs the WGS after liftover (expect near-perfect concordance if it was derived from the same data; disagreements expose strand, build or naming bugs); Manta/Canvas deletions vs private NOT_ASSESSED gaps; X/Y ploidy vs sex; the native engines vs their oracles (§8.4).

### 10.9 Acceptance criteria for the MVP release
| Check | Pass condition |
|---|---|
| Reference | Header contigs exactly match the renamed FASTA `.fai` |
| Pedigree | All pairs fall in the expected KING category (or a documented, consented explanation) |
| Sex | Inferred sex matches for all five |
| Uniparental | mtDNA and Y consistency as in §10.4 |
| Mendelian | Error rate in GIAB easy regions within the pre-registered bound; nobody >2× the family median |
| Threshold | t* estimated with intervals and published |
| Couple engine | 100% of the children's observed genotypes fall within predicted outcomes when the parents are run as a couple |
| PGx | Native caller agrees with PharmCAT 3.4.0 for all five people and the public test panel; missing positions reported per gene; family PGx consistent |
| Haplogroups and kinship | Native results agree with Haplogrep 3, Yleaf, PLINK 2 and somalier |
| Privacy | The analysis core passes the no-egress test; no telemetry endpoints |
| Content | Lay copy reviewed by a genetic counsellor; comprehension testing done |

## 11. Risks and limitations
| Risk | Impact | Mitigation |
|---|---|---|
| False positives from an unvalidated pipeline (40% of DTC raw-data variants failed confirmation [22]) | Anxiety, unnecessary procedures | Strict tiering, QC flags, mandatory confirmation, clinician letter |
| False reassurance from negatives | Missed risk | Four-state model; "could not see" panel; "not assessed" is never "negative" |
| Wrong reference or contig mapping | Silent errors everywhere | Contig-diff gate at import |
| Native re-implementations drift from the reference tools | Wrong diplotypes, haplogroups, kinship | Oracle agreement in CI on golden sets; versioned definitions |
| Thin Middle Eastern reference data (gnomAD MID 158 genomes [176]; GME Syrian Desert n = 81 [68]) | Mis-judged rarity, priors and percentiles | Show AN and ranges; HGDP/AADR references; avoid bare percentiles; infer ancestry locally |
| Special loci unassessable without reads | Missed SMA, alpha-thalassaemia or FMR1 carriers | Explicit labels; clinical test recommendations; request BAM/CRAM from the vendor; later mini-BAM add-ons |
| Illumina-trained callers on DNBSEQ or PCR libraries | Wrong copy numbers or repeat sizes | Research-grade labels; trio consistency; GIAB validation; caller consensus |
| Disk (~38 GB free) | Cannot hold re-alignments or large panels | Region-restricted resources; mini-BAMs; second SSD for the Later tier |
| Sensitive family inferences (consanguinity, parentage) | Relationship harm | Pre-declared preferences; neutral, private messaging; opt-in |
| Psychological harm (APOE, cancer genes) | Distress | Gating, education, counsellor links, defer/re-hide |
| Privacy leakage through online lookups | Re-identification | Network-isolated core; whole-file updater; no per-variant queries [166] |
| Regulatory ambiguity (FDA CDS/wellness guidance, EU IVDR; rules differ by jurisdiction) | Enforcement or forced changes | Regulatory counsel; disclaimers; no treatment instructions [277][278] |
| Patent exposure for simulation | Litigation | Exact engine only; FTO before Monte Carlo; Gazette monitoring [247][248] |
| Licence violations (PolyForm, non-commercial data, copied MPL/GPL code) | Distribution blocked | SBOM, pinned commits, CI licence checks, clean-room reimplementation |
| Tool abandonment (Manta, Canvas and SMNCopyNumberCaller archived; SHAPEIT5 disabled) | Maintenance burden | Pin and vendor; maintained forks (bw2/ExpansionHunter [237]); alternatives |
| Insurance discrimination gaps (GINA excludes life, disability and long-term-care insurance) | Financial harm | Clear notices [58] |
| Key loss with device-bound keys | Data loss | Printed recovery passphrase |
| Over-interpretation of polygenic scores | Misguided decisions | Absolute ranges, separation from monogenic results, off by default |
| AI hallucination (Later) | Misinformation | Deterministic findings only, citations, refusals |

## 12. Open questions (prioritised)
**Blocking for MVP — answerable locally in minutes to hours**
1. Exact header contents: contig count (456 / 2,841 / 3,366), `##reference`, the mpileup/call/filter command lines (MAPQ floor `-q`, `-A`, `-B`, `-M`, sex file `-S`), `MinDP` vs `MIN_DP`.
2. Were LowDP/LowQUAL/LowGQ applied to reference blocks?
3. Certifiable coding fraction per person at depth 8/10/12/15/20; base pairs in MinDP=0 and GT-missing blocks.
4. Mean depth per person; library PCR-free status (ask the vendor).
5. Do the native PGx and haplogroup engines handle haploid male chrX genotypes and `MT`/`Y` contig names as their oracles do?
6. Terms for PharmVar-derived allele definitions, PhyloTree 17 data and YBrowse SNP data before bundling derived tables.

**For v2**
7. Size and per-gene `AN_mid` of the region-restricted gnomAD v4.1.1 subset; Levant-specific carrier frequencies (CFTR, SMN1, CYP21A2, PAH, GJB2, G6PD) from primary literature and CTGA [87].
8. Can the HGDP plink2 statphase build replace both the 15 GB pgsc_calc panel and the 20 GB phased BCFs for PCA, phasing checks and PGS reference distributions?
9. REVEL and ClinPGx redistribution terms; gnomAD field-level terms.

**For the read-based add-ons (Later)**
10. Mini-BAM vs full-alignment concordance for SMN1 and CYP2D6 on GIAB; DNBSEQ behaviour of the callers; T1K runtime and RAM on 30x FASTQ.

**Legal and policy**
11. Freedom-to-operate opinion on US 11,545,235 and US 10,658,068 for design option (b); a Gazette re-check before release.
12. Regulatory status of a free, local, open-source interpreter in each user's jurisdiction.
13. Illumina's (or counsel's) view of ExpansionHunter's outdated COPYRIGHT.txt paragraph and Cyrius's mixed licence files.

**Clinical**
14. Which laboratory (and CLIA number) sequenced the samples; can it issue confirmations or provide BAM/CRAM and the heteroplasmy VCF?
15. Counselling resources and counsellor directories outside the US and Canada, including in Arabic.

## 13. Chromosome view: research and design
*Added 2026-11-12. Three research sweeps (genome-browser conventions; ideograms, chromosome copies and chromatids; explaining a genome to lay readers, and accessibility) read the documentation and public source code of the tools named below and the literature cited. Numbers taken from source code are the defaults on each project's main branch that day. No user testing has been done yet (§13.12).*

**What was asked for.** A view of the genome as chromosomes that magnifies: any chromosome, any part of it, either copy of it, down to a window of DNA letters of a chosen size, shown professionally or in plain words, and reachable from wherever Mendel names a gene or a variant, Ask AI's answers included.

### 13.1 Why Mendel draws its own
The established browsers (UCSC, Ensembl, IGV and igv.js, JBrowse 2, NCBI's Sequence Viewer, gnomAD) share one grammar: zoom buttons, drag to pan, a rubber band on the ruler, one location box, an ideogram with a box for the current window, and tracks that change with depth [295]–[300]. They are built for people who already read tracks. In the one large study of lay users, a zoomable display scored worst for comprehension (4.63 of 10, against 6.30 for a flat overview; n = 731): "zoomability might compromise understandability" [306]; ten clinical geneticists hit 193 usability issues in tools of this kind, mostly layout and navigation (abstract only) [350], and testers of a genome browser could not predict what a click would do [309]. Published guidance asks for overview first, details on demand, plain language for lay reports, no good/bad colour coding and no lag [303][307][308].

igv.js (MIT) remains the drop-in if a full track browser is ever wanted (§4.9), but it has no lay presentation, no path from a karyotype to the letters, no link to Mendel's results or opt-ins, and it would be the first library the UI bundles besides React. The chromosome view is therefore native (`mendel/chromosomes.py`, `web/src/viewer.tsx`): the shared grammar, plus captions, named depths and a table for everything drawn.

### 13.2 Navigation
| Decision | Basis |
|---|---|
| Zoom in steps of ×2; move in steps of 40% of the window | IGV, igv.js, JBrowse 2, NCBI and both Ensembl sites step ×2; UCSC and gnomAD offer 1.5×/3×/10× [295][296][297][300] |
| Four named depths (whole chromosome, neighbourhood of 2 Mb, one gene, DNA letters) beside the zoom buttons | From 250 Mb to 100 letters is 21 doublings; learners lose track of scale below the visible and experts bridge it with landmarks (abstract only) [351]; UCSC binds keys 1–6 to fixed window sizes [295] |
| Drag pans; Shift+drag picks a stretch; double-click zooms in | IGV and UCSC [295][296] |
| Ctrl/⌘+wheel and pinch zoom; a plain wheel scrolls the page; a sideways wheel pans | JBrowse 2's default, after its own design record found a wheel with two meanings confusing [300][301]; scroll hijacking disoriented most participants in NN/g's study [302]. UCSC, classic Ensembl and igv.js have no wheel zoom |
| Arrow keys move, + and − zoom, Home shows the whole chromosome, only while the view has focus | Leaflet, Google Maps and IGV use arrows and +/−; WCAG 2.1.4 forbids page-wide single-key shortcuts [345] |
| Buttons for everything a drag does | WCAG 2.5.7: a keyboard alternative alone is not enough [345] |
| Smallest window 40 letters | IGV and igv.js stop at 40 bp, the new Ensembl at 30 [297] |
| One box that takes a gene, an rsID, a band (7q31.2), a chromosome or a position (7:117,559,590, 7:117.2M-117.7M) | IGV, JBrowse 2 and UCSC accept ranges with commas, symbols and, for JBrowse, k/M suffixes [296][300] |
| A move is eased over 260 ms, with the span eased geometrically; no animation under `prefers-reduced-motion` | Scaling and panning large objects are vestibular triggers (WCAG 2.3.3) [345] |

### 13.3 Staying oriented
Below chromosome scale, track browsers lose the reader's sense of place, and few link views at several scales [303][304]. The view therefore keeps the whole chromosome on screen with a box for the window (UCSC, IGV and igv.js draw the same red box; in IGV it can be dragged [295][296]), a trail of crumbs (All chromosomes › Chromosome 7 › band q31.2 › CFTR), and the locus with its size (`7:117,287,120-117,715,971 · 429 kb`, the UCSC form). The simple view adds one fixed ruler for the imagination, since people judge relative size better than absolute size [351]: at 1 mm per letter the genome is about 3,100 km, chromosome 1 about 249 km, a median gene 26 m and a median exon 13 cm (computed from [341][342]).

### 13.4 What each depth carries
Thresholds are set by what a window can hold and by the pixel sizes at which other browsers switch [298][310][311]:

| Window | Carries | Compare |
|---|---|---|
| Any width | Protein-coding genes (their density while there are more than 60), the person's result marks | UCSC falls back to density above 250 rows [295] |
| ≤ 5 Mb | Every named gene | |
| ≤ 3 Mb | Exon structures; variants that change a protein or are classified in ClinVar, over a density of all of them; ClinVar's pathogenic records; GWAS Catalog sites; SV calls | igv.js draws a VCF up to 1 Mb, IGV up to 100 kb [299] |
| ≤ 400 kb | Every variant, in a lane per copy; how well each stretch was read; difficult regions | |
| ≤ 12 kb | The reference letters and the codons of the MANE transcripts | IGV shows sequence below 2 bp per pixel [310] |
| Drawn at ≥ 1 px per letter | Base tiles; from 9 px, the letters themselves | Letters at ≥ 8 px (IGV), ≥ 10 px (igv.js), ≥ 12 px (JBrowse 2) [298][310][311] |

Gosling's authors criticise tracks that go blank with a "zoom in" message and replace them with summaries [305]. Mendel follows them between 400 kb and 3 Mb (a density), but shows no density of a person's variants at chromosome scale: it would outline their runs of homozygosity, which are opt-in (§7.6). There the track says that variants appear from 3 Mb and zooms on a click.

### 13.5 The DNA letters
* **Layout.** Lines of a multiple of ten letters with the position above every tenth, as GenBank and Ensembl's text views number them [313]. Rows: the amino acids, the reference, in the professional view its complement, the person's copies, and what is known at each position. Codons are shaded alternately with the amino acid under the middle letter, the start green and stops red: Ensembl's cDNA view, IGV and UCSC all do this [310][313]. The translation is Mendel's own (`chromosomes.codons`, standard and vertebrate mitochondrial codes), checked against known protein starts on both strands.
* **Strand.** The letters stay on the forward strand, where rsIDs and GWAS alleles are reported; a gene on the reverse strand shows an arrow, and the professional view can flip the display (IGV flips, JBrowse 2 and NCBI draw both strands [296][300]).
* **Colour.** The classic green A, blue C, orange G, red T fail readers with deuteranopia: IGV's G and T become the same olive (CIEDE2000 difference 0.7 under simulation), and no published palette clears 3:1 against both white and near-black (computed; igv.js ships two colour-blind sets [312]). Mendel uses Okabe–Ito hues that stay at least 20 apart under deuteranopia and pass 4.5:1 as text: on light `#00805C` `#0072B2` `#1A1A1A` `#C24E00`, on dark `#009E73` `#56B4E9` `#F0E442` `#D55E00` (A, C, G, T; G is black on light as in Sanger traces, yellow on dark). Untested with users. The letter is always printed; colour is the second cue (§7.11).
* **The person's letters.** Greyed where they match the reference (a dot in the professional view, as alignment viewers do), a tile in the letter's colour where they differ, a dash for a deleted letter, a "+" for inserted ones, hatched where nothing was read. This is the four-state model of §3.2 at single-letter scale.

### 13.6 Variants, copies and what is not known
* **Zygosity is drawn twice**, by position and by size: a mark across both lanes is on both copies, a mark in one lane is on that copy. IGV and igv.js use colour alone (dark blue heterozygous, cyan homozygous) [299].
* **Phase.** Short reads do not show which copy carries a heterozygous variant: "one does not directly observe which of the two parental chromosomes ... a particular allele falls on" [325]. JBrowse 2 splits calls into haplotype rows only when they are phased and paints unphased ones black [315]; consumer tools label the two copies neutrally until a parent is identified, say that the order is arbitrary and grey what is unassigned (AncestryDNA "Parent 1/Parent 2", 23andMe, FamilyTreeDNA) [326][327][328]. Mendel draws an unphased heterozygous variant astride the two lanes, paler, and in the letters as a boxed pair, and says in words that which copy is not known. Where both parents are in Mendel and family comparisons are unlocked, a variant is traced to the copy from the father or the mother only if that parent was seen to carry it and the other could not have passed it on (`chromosomes.origin`); ruling one parent out is not seeing it in the other.
* **Colour.** The professional view uses gnomAD's four classes (predicted loss of function, protein-altering, synonymous, other) [314]. The simple view uses one neutral colour, a second for ClinVar's disease-causing classifications and a dot for anything that changes a protein: lay reports should avoid colour that reads as good or bad [307].
* **What is known.** ClinVar's records are triangles, filled where carried; GWAS sites are diamonds, filled where the person has the reported allele. Each opens a card that keeps apart what the database says, what the person has and whether the position was read.

### 13.7 Chromosomes, copies and chromatids
The pictures must not teach anything wrong, and this is where pictures most often do:

* A person has two homologous copies of each autosome, one from each parent [321]. The X shape is something else: one chromosome that has been copied before a cell divides, its two halves (sister chromatids) identical and joined at the centromere [321]. Both halves come from the same parent. Chromosomes are not even visible when a cell is not dividing [322].
* Only 33% of biology students knew that a replicated chromosome carries one parent's information [323]; 74% of 35 undergraduates drew chromosomes as X shapes and most misread chromosome diagrams (preprint) [324].
* Sequencing cannot tell sister chromatids apart and need not: they are one molecule, copied.

So Mendel draws each chromosome as a rod with a waist, once per copy the person has: two for the autosomes, one X and one Y for a male, two X for a female, with the mitochondrial DNA apart and not to scale. "Show as copied chromosomes" turns each rod into its two sister chromatids, leaning apart from the centromere, with the explanation beside it; choosing a chromatid follows its copy and says that its sister is identical. A chromatid is never offered as something with variants of its own.

Special cases: a male's X and Y are single copies outside the pseudo-autosomal regions (PAR1 X:10,001–2,781,479, PAR2 X:155,701,383–156,030,895 [329]); mitochondrial DNA is in hundreds to thousands of copies per cell, so a variant there is a share of copies, which these files do not measure (README, Limitations); GRCh38 has almost no sequence for the short arms of chromosomes 13, 14, 15, 21 and 22 or for the large heterochromatin blocks (1q12, 9q12, 16q11.2, Yq12), which therefore show as not read.

### 13.8 The band table
`mendel/data/cytobands.json` holds the 862 bands of chromosomes 1–22, X and Y from UCSC's hg38 `cytoBand` table [316], which UCSC built from NCBI's ISCN 850-band ideogram (`ideogram_9606_GCF_000001305.14_850_V1`; the rows are identical) [319]. UCSC: "All the files and tables in this directory are freely usable for any purpose" [316], and for its tables in general "No license is needed" [317]; NCBI: information "created by or for the US government on this site is within the public domain", with acknowledgement requested [318]. Ideogram.js (CC0) and igv.js (MIT) ship the same rows [320]. Band edges are approximate (every boundary is a multiple of 100 kb), so the view names bands but never presents an edge as exact. Dark bands are AT-rich, gene-poorer, late-replicating stretches, the same in everyone, not genes [330]; a band name is an address read outwards from the centromere (7q31.2: chromosome 7, long arm, region 3, band 1, sub-band 2) [331]. The two `acen` bands are drawn as wedges that meet (UCSC, Ideogram.js); `gvar` and `stalk` are hatched as well as tinted, so they do not rest on colour alone.

### 13.9 Plain words
* **A trail, not a metaphor.** In interviews with 62 adults only about a third of answers placed genes in every cell, and in 500 student essays 55.6% held a misconception, such as using gene, DNA and chromosome interchangeably or assuming one gene per trait [332][333]. The crumbs keep the nesting on screen, and the first caption says this DNA is in nearly every cell.
* **"Instructions", not "blueprint".** The blueprint metaphor produced stronger essentialist beliefs than "instructions" (n = 324, abstract) [334]; people treat genetic causes as fixed and all-or-nothing [335]. No metaphor removes this, so limits are stated outright, beside the variant (§7.2).
* **"Variant", "reference".** ACMG/AMP recommend "variant" because "mutation" implies harm [336]. The reference is "not the DNA sequence of a single person" [337]: about 70% of it came from one donor, and at about 2 million positions it carries the less common letter [338]. The rows are labelled Reference and with the person's name, never "normal".
* **Normalising first.** A typical genome differs from the reference at 4.1–5.0 million sites and carries 149–182 protein-truncating variants [339]; NHGRI and MedlinePlus both say most variants have no effect [340]. The caption at variant depth says so before any single variant is shown.
* **Captions over tours.** Tutorials are skipped and do not improve performance; contextual help does [343]. A "What am I looking at?" caption changes with the depth, with a glossary paraphrased from NHGRI's Talking Glossary and MedlinePlus Genetics (both US government works).
* **One tool, two presentations.** Progressive disclosure helps both novices and experts when the route to more is obvious, and a mode must show which state it is in [343]. Simple and Professional are the app's existing Advanced switch, shown in the viewer as a two-way control; they differ in how much is shown, never in the facts (positions, counts, classifications).

### 13.10 Accessibility
The drawings are groups with labelled, focusable marks, not `role="img"`, which hides interactive children [344]; marks take focus only while there are few of them, as Chartability advises against one tab stop per mark, and every variant in view is in a table under the drawing [344][347]. Targets are at least 24 px except dense data marks (WCAG 2.5.8) [345]. The quick look is a native modal `<dialog>`: the page behind it is inert, Esc closes it and focus returns to the control that opened it; focus lands on its heading, not its first button [346]. Because a modal dialog makes the rest of the page inert, an unlock is asked for inside the viewer rather than in the top bar's Access menu.

### 13.11 In an Ask AI answer
A lone coloured word reads as important, and linked unfamiliar words get re-read (press summary) [352], so only the first mention of a gene or variant is marked, with a dotted underline. The main launcher is a strip under the answer with a small map of the chromosomes: this layout is our own synthesis, and no study comparing it with inline links was found. Europe PMC's SciLite and Wikipedia's page previews are the precedents for tagging entities with a preview of where they lead [348][349]. Only names that resolve are linked, and the strip lists exactly the names linked in the text: the genes and variants in the tool results of that answer (`ai.loci`, taken from results already cut to what the viewer unlocked) and, for names the answer adds from the literature, rsIDs and symbols written in italics that the knowledge base knows. The model is asked to italicise gene symbols, which is also the convention; bold is not taken as the sign of a gene, since a bold FH or CAD is more often a condition than the gene of that name. A gene is linked only where its symbol is written as it is, capitals and all: *WAS* is a gene and "was" is not.

### 13.12 Open
* No one outside the project has used the view. Borrow §7.1's target (90% comprehension of each key limit) and test with at least three users of mixed skill [309].
* The base palette and the stain colours are computed, not tested with colour-blind readers.
* The agents could not verify: wheel behaviour in IGV desktop and NCBI's viewer; the conventional reading of `gvar`; whether ISCN's publisher claims rights over band names.
* A gene that an answer's look-ups returned is linked wherever its symbol is written in capitals, so a symbol that is also an abbreviation (AR, MAF, HR, CAD, FH) can be linked where the other sense was meant. If that proves common, link such a symbol only in italics whenever the answer italicises its genes.
* Not built: phase for a parent from their children; long-read or statistical phasing; a docked, non-modal panel beside an answer on wide screens; other languages (§7.11).

## References
Accessed or verified between 2026-10 and 2026-11-03 unless noted. Patent Gazette URLs (`weekNN`) are reused every year; cite them by volume and page.

**Market and cross-cutting evidence**
1. Sequencing.com — shop all bundles. https://get.sequencing.com/shop-all-bundles/
2. Sequencing.com — build your own bundle. https://get.sequencing.com/build-your-own-bundle/
3. Sequencing.com — what types of data are provided. https://sequencing.com/knowledge-center/faqs/what-types-data-are-provided-your-dna-testing-and-genome-sequencing
4. Sequencing.com — Genome Plans. https://sequencing.com/products/membership
5. Sequencing.com — EvE Premium. https://sequencing.com/marketplace/eve-premium-dna-genome-data-bioinformatics-pipelines
6. Sequencing.com — Genome Explorer. https://sequencing.com/marketplace/genome-explorer-dna-data-search
7. Sequencing.com — Carrier Status app. https://sequencing.com/marketplace/carrier-status-rare-disease-genetic-report
8. 23andMe — Premium Ancestry + Health. https://www.23andme.org/shop/premium-ancestry-health/
9. 23andMe — opt-in reports (blog). https://blog.23andme.com/articles/taking-a-leap-into-my-dna-part-ii
10. DNA Complete (Nebula). https://dnacomplete.com/
11. Dante Labs. https://dantelabs.com/
12. Bloomberg Law — Nebula Genomics genetic-privacy lawsuit may proceed (2026). https://news.bloomberglaw.com/litigation/nebula-genomics-user-can-proceed-with-genetic-privacy-lawsuit
13. NPR — 23andMe sale approved (30 Jun 2025). https://www.npr.org/2025/06/30/nx-s1-5451398/23andme-sale-approved-dna-data
14. Myriad Foresight carrier screen. https://myriad.com/womens-health/provider-foresight/
15. Natera Horizon carrier screening. https://www.natera.com/womens-health/horizon-advanced-carrier-screening/
16. Orchid — Couple Report. https://www.orchidhealth.com/couple-report
17. Nucleus — Preview. https://mynucleus.com/preview
18. ASRM — polygenic embryo screening not ready for clinical use (Dec 2025). https://www.asrm.org/news-and-events/asrm-news/press-releasesbulletins/asrm-ethics-and-practice-committees-release-new-report-concluding-polygenic-embryo-screening-is-not-ready-for-clinical-use
19. HFEA — PGT-P is not lawful in the UK. https://www.hfea.gov.uk/about-us/our-blog/pgt-p-is-not-lawful-in-the-uk-is-not-supported-by-evidence-and-may-reduce-the-chances-of-having-a-baby-overall
20. Genomelink. https://genomelink.io/
21. Color — Extended panel. https://www.color.com/learn/extended
22. Tandy-Connor S et al. False-positive results released by direct-to-consumer genetic tests. Genet Med 2018. https://doi.org/10.1038/gim.2018.38
23. Weedon MN et al. Use of SNP chips to detect rare pathogenic variants. BMJ 2021. https://doi.org/10.1136/bmj.n214
24. Hollands GJ et al. Communicating DNA-based disease risk estimates and behaviour change. BMJ 2016. https://doi.org/10.1136/bmj.i1102
25. Karavani E et al. Screening human embryos for polygenic traits has limited utility. Cell 2019. https://doi.org/10.1016/j.cell.2019.10.033
26. Turley P et al. Problems with using polygenic scores to select embryos. NEJM 2021. https://doi.org/10.1056/NEJMsr2105065
27. Martin AR et al. Clinical use of current polygenic risk scores may exacerbate health disparities. Nat Genet 2019. https://doi.org/10.1038/s41588-019-0379-x
28. Swen JJ et al. A 12-gene pharmacogenetic panel to prevent adverse drug reactions (PREPARE). Lancet 2023. https://doi.org/10.1016/S0140-6736(22)01841-4
29. FDA — Direct-to-consumer tests. https://www.fda.gov/medical-devices/in-vitro-diagnostics/direct-consumer-tests
30. Gardner CD et al. DIETFITS randomized trial. JAMA 2018. https://doi.org/10.1001/jama.2018.0245
31. ACTN3 R577X and athletic performance: meta-analysis (PMID 23358679). https://pubmed.ncbi.nlm.nih.gov/23358679/

**Clinical reporting and risk alleles**
32. Lee K et al. ACMG SF v3.3 list. Genet Med 2025;27(8):101454. https://pmc.ncbi.nlm.nih.gov/articles/PMC12318660/
33. Miller DT et al. ACMG SF v3.2 list. Genet Med 2023;25(8):100866. https://pmc.ncbi.nlm.nih.gov/articles/PMC10524344/
34. ACMG policy statement on secondary findings in clinical exome and genome sequencing. https://pmc.ncbi.nlm.nih.gov/articles/PMC12175738/
35. ClinGen — ACMG SF gene curations. https://search.clinicalgenome.org/kb/genes/acmgsf
36. ClinVar GRCh38 VCF directory. https://ftp.ncbi.nlm.nih.gov/pub/clinvar/vcf_GRCh38/
37. ClinVar VCF README. https://ftp.ncbi.nlm.nih.gov/pub/clinvar/README_VCF.txt
38. ClinVar — review status. https://www.ncbi.nlm.nih.gov/clinvar/docs/review_status/
39. ClinGen — BA1 exception list. https://clinicalgenome.org/docs/ba1-exception-list/
40. Whiffin N et al. Using high-resolution variant frequencies (maximum credible allele frequency). bioRxiv 384271. https://www.biorxiv.org/content/10.1101/384271.full.pdf
41. Amendola LM et al. Performance of ACMG-AMP variant-interpretation guidelines among nine laboratories. AJHG 2016. https://doi.org/10.1016/j.ajhg.2016.03.024
42. Pejaver V et al. Calibration of computational tools for PP3/BP4. AJHG 2022. https://pmc.ncbi.nlm.nih.gov/articles/PMC9748256/
43. Richards S et al. ACMG/AMP standards for the interpretation of sequence variants. Genet Med 2015. https://pmc.ncbi.nlm.nih.gov/articles/PMC4544753/
44. Schmidt RJ et al. ClinGen recommendations for low-penetrance and risk alleles. Genet Med 2024. https://pmc.ncbi.nlm.nih.gov/articles/PMC10939896/
45. Belloy ME et al. APOE genotype and Alzheimer disease risk across ancestries. JAMA Neurol 2023. https://pmc.ncbi.nlm.nih.gov/articles/PMC10628838/
46. Fortea J et al. APOE4 homozygosity represents a distinct genetic form of Alzheimer's disease. Nat Med 2024. https://doi.org/10.1038/s41591-024-02931-w
47. Goldman JS et al. Genetic counseling and testing for Alzheimer disease (ACMG/NSGC). Genet Med 2011. https://pmc.ncbi.nlm.nih.gov/articles/PMC3326653/
48. Green RC et al. Disclosure of APOE genotype for risk of Alzheimer's disease (REVEAL). NEJM 2009. https://doi.org/10.1056/NEJMoa0809578
49. Pilling LC et al. Common conditions associated with hereditary haemochromatosis genetic variants. BMJ 2019. https://doi.org/10.1136/bmj.k5222
50. Allen KJ et al. Iron-overload-related disease in HFE hereditary hemochromatosis. NEJM 2008. https://doi.org/10.1056/NEJMoa073286
51. MedlinePlus Genetics — Factor V Leiden thrombophilia. https://medlineplus.gov/genetics/condition/factor-v-leiden-thrombophilia/
52. ASH 2023 guidelines on thrombophilia testing. Blood Adv 2023. https://doi.org/10.1182/bloodadvances.2023010177
53. Kronenberg F et al. Lipoprotein(a) in atherosclerotic cardiovascular disease (EAS consensus). Eur Heart J 2022. https://doi.org/10.1093/eurheartj/ehac361
54. Dorling L et al. Breast cancer risk genes in >113,000 women (BCAC). NEJM 2021. https://pmc.ncbi.nlm.nih.gov/articles/PMC7611105/
55. Weitzel JN et al. Somatic TP53 variants and clonal hematopoiesis in germline testing. Genet Med 2018. https://doi.org/10.1038/gim.2017.196
56. Qatar Genome Program — secondary findings in 6,045 genomes. Hum Mutat 2021. https://doi.org/10.1002/humu.24278
57. FDA — Laboratory developed tests. https://www.fda.gov/medical-devices/in-vitro-diagnostics/laboratory-developed-tests
58. NHGRI — Genetic discrimination (GINA). https://www.genome.gov/about-genomics/policy-issues/Genetic-Discrimination
59. Quarta CC et al. The amyloidogenic V122I transthyretin variant in elderly Black Americans (ARIC). NEJM 2015. https://pmc.ncbi.nlm.nih.gov/articles/PMC4382209/
60. FDA — traditional approval of lecanemab (6 Jul 2023). https://www.fda.gov/news-events/press-announcements/fda-converts-novel-alzheimers-disease-treatment-traditional-approval

**Carrier screening, couples and offspring**
61. Gregg AR et al. Screening for autosomal recessive and X-linked conditions (ACMG practice resource). Genet Med 2021. https://pmc.ncbi.nlm.nih.gov/articles/PMC8488021/
62. Sagaser KG et al. Expanded carrier screening (NSGC guideline). J Genet Couns 2023. https://doi.org/10.1002/jgc4.1676
63. Gruzin M et al. Carrier-screening gene selection with gnomAD v4.1. Genet Med 2025. https://doi.org/10.1016/j.gim.2025.101387
64. Hamamy HA, Al-Allawi NAS. Epidemiological profile of common haemoglobinopathies in Arab countries. J Community Genet 2013. https://pmc.ncbi.nlm.nih.gov/articles/PMC3666833/
65. Tadmouri GO et al. Consanguinity and reproductive health among Arabs. Reprod Health 2009. https://pmc.ncbi.nlm.nih.gov/articles/PMC2765422/
66. MEFV variant carrier rates in healthy Arab populations. Saudi Med J. https://smj.org.sa/content/24/10/1055
67. Van Gijn ME et al. INSAID classification of hereditary recurrent-fever variants. J Med Genet 2018. https://doi.org/10.1136/jmedgenet-2017-105216
68. Scott EM et al. Greater Middle East Variome. Nat Genet 2016. https://pmc.ncbi.nlm.nih.gov/articles/PMC5019950/
69. Chen X et al. SMA diagnosis and carrier screening from genome sequencing data (SMNCopyNumberCaller). Genet Med 2020. https://doi.org/10.1038/s41436-020-0754-0
70. SMN1 dosage-based carrier screening detection rates by ethnicity. Genet Med 2017. https://doi.org/10.1038/gim.2016.215
71. Prodanov T, Bansal V. Paralog-specific copy number with Parascopy. 2022. https://pmc.ncbi.nlm.nih.gov/articles/PMC9184528/
72. Lakich D et al. Inversions disrupting the factor VIII gene cause severe haemophilia A. Nat Genet 1993. https://doi.org/10.1038/ng1193-236
73. Bladen CL et al. The TREAT-NMD DMD Global Database. Hum Mutat 2015. https://doi.org/10.1002/humu.22758
74. Nolin SL et al. FMR1 AGG interruptions and expansion risk. Genet Med 2015. https://doi.org/10.1038/gim.2014.106
75. Kirk EP et al. Reproductive genetic carrier screening for couples (Mackenzie's Mission). NEJM 2024. https://doi.org/10.1056/NEJMoa2314768
76. Jónsson H et al. Parental influence on human germline de novo mutations. Nature 2017. https://doi.org/10.1038/nature24018
77. Birth prevalence of developmental disorders caused by de novo mutations, by parental age. https://pmc.ncbi.nlm.nih.gov/articles/PMC6016744/
78. Visscher PM et al. Genome-wide IBD sharing between full siblings. PLoS Genet 2006. https://pmc.ncbi.nlm.nih.gov/articles/PMC1413498/
79. Halldorsson BV et al. Characterizing mutagenic effects of recombination (sex-specific maps). Science 2019. https://doi.org/10.1126/science.aau1043
80. Caballero M et al. Crossover interference and sex-specific maps shape IBD sharing. PLoS Genet 2019. https://doi.org/10.1371/journal.pgen.1007979
81. ped-sim. https://github.com/williamslab/ped-sim
82. Bherer C et al. Refined genetic maps reveal sexual dimorphism in recombination. Nat Commun 2017. https://pubmed.ncbi.nlm.nih.gov/28440270/
83. Lencz T et al. Utility of polygenic embryo screening. eLife 2021. https://elifesciences.org/articles/64716
84. Grebe TA et al. Clinical utility of polygenic risk scores for embryo selection (ACMG points to consider). Genet Med 2024. https://doi.org/10.1016/j.gim.2023.101052
85. Forzano F et al. The use of polygenic risk scores in pre-implantation genetic testing (ESHG). Eur J Hum Genet 2022. https://doi.org/10.1038/s41431-021-01000-x
86. Hamamy H. Consanguineous marriages. J Community Genet 2012. https://pmc.ncbi.nlm.nih.gov/articles/PMC3419292/
87. CTGA — Catalogue for Transmission Genetics in Arabs. http://cags.org.ae/ctga/

**Pharmacogenomics**
88. PharmCAT releases (v3.4.0). https://github.com/PharmGKB/PharmCAT/releases
89. PharmCAT — VCF requirements. https://pharmcat.clinpgx.org/using/VCF-Requirements/
90. PharmCAT — VCF preprocessor. https://pharmcat.clinpgx.org/using/VCF-Preprocessor/
91. PharmCAT issue #79 — gVCF support. https://github.com/PharmGKB/PharmCAT/issues/79
92. PharmCAT — calling CYP2D6. https://pharmcat.clinpgx.org/using/Calling-CYP2D6/
93. PharmCAT — calling HLA. https://pharmcat.clinpgx.org/using/Calling-HLA/
94. PharmCAT — outside call format. https://pharmcat.clinpgx.org/using/Outside-Call-Format/
95. CPIC API. https://api.cpicpgx.org/v1/
96. CPIC database releases. https://github.com/cpicpgx/cpic-data/releases
97. CPIC data licence. https://raw.githubusercontent.com/cpicpgx/cpic-data/main/LICENSE.md
98. ClinPGx API. https://api.clinpgx.org/
99. T1K. https://github.com/mourisl/T1K
100. IPD-IMGT/HLA. https://github.com/ANHIG/IMGTHLA
101. StellarPGx. https://github.com/SBIMB/StellarPGx
102. PyPGx. https://github.com/sbslee/pypgx
103. Chen X et al. Cyrius: accurate CYP2D6 genotyping from WGS. 2021. https://pmc.ncbi.nlm.nih.gov/articles/PMC7997805
104. CYP2D6 caller concordance in 1,850 Singapore genomes. Sci Rep 2024. https://www.nature.com/articles/s41598-024-67691-6
105. Benchmark of open-access star-allele callers. Clin Pharmacol Ther 2026. https://doi.org/10.1002/cpt.70365
106. FDA — Table of Pharmacogenetic Associations. https://www.fda.gov/medical-devices/precision-medicine/table-pharmacogenetic-associations
107. PharmCAT — disclaimers. https://pharmcat.clinpgx.org/Disclaimers/

**Ancestry, haplogroups, relatedness and traits**
108. Allen Ancient DNA Resource (AADR) v66.p1, Harvard Dataverse. https://doi.org/10.7910/DVN/FFIDCW
109. Mallick S et al. The Allen Ancient DNA Resource. Sci Data 2024. https://pmc.ncbi.nlm.nih.gov/articles/PMC10858950/
110. PLINK 2 — resources (1000 Genomes and HGDP builds). https://www.cog-genomics.org/plink/2.0/resources
111. HGDP whole genomes (Sanger). https://ngs.sanger.ac.uk/production/hgdp/hgdp_wgs.20190516/
112. HGDP+1kGP phased haplotypes (gnomAD resource bucket). https://storage.googleapis.com/storage/v1/b/gcp-public-data--gnomad/o?prefix=resources/hgdp_1kg/phased_haplotypes_v2/
113. Koenig Z et al. A harmonized public resource of deeply sequenced diverse human genomes. Genome Res 2024. https://pubmed.ncbi.nlm.nih.gov/38749656/
114. KING manual. https://www.kingrelatedness.com/manual.shtml
115. Manichaikul A et al. Robust relationship inference in genome-wide association studies (KING). Bioinformatics 2010. https://pmc.ncbi.nlm.nih.gov/articles/PMC3025716
116. PLINK 2 — relationship/KING tables. https://www.cog-genomics.org/plink/2.0/distance
117. Haplogrep 3. https://github.com/genepi/haplogrep3
118. Haplogrep trees. https://genepi.github.io/haplogrep-trees/
119. Yleaf. https://github.com/genid/Yleaf
120. YFull YTree. https://github.com/YFullTeam/YTree
121. yhaplo licence. https://raw.githubusercontent.com/23andMe/yhaplo/master/LICENSE.txt
122. bcftools — runs of homozygosity how-to. https://samtools.github.io/bcftools/howtos/roh-calling.html
123. Clark DW et al. Associations of autozygosity with a broad range of human phenotypes. Nat Commun 2019. https://pubmed.ncbi.nlm.nih.gov/31673082/
124. fastmixture. https://github.com/Rosemeis/fastmixture
125. FRAPOSA. https://github.com/daviddaiweizhang/fraposa
126. hmmix (Introgression-detection). https://github.com/LauritsSkov/Introgression-detection
127. Enattah NS et al. Independent introduction of lactase-persistence alleles into the Middle East. AJHG 2008. https://pmc.ncbi.nlm.nih.gov/articles/PMC2253962/
128. Yoshiura K et al. A SNP in ABCC11 determines earwax type. Nat Genet 2006. https://pubmed.ncbi.nlm.nih.gov/16444273/
129. Lindesmith L et al. Human susceptibility and resistance to Norwalk virus infection. Nat Med 2003. https://pubmed.ncbi.nlm.nih.gov/12692541/
130. HIrisPlex-S. https://hirisplex.erasmusmc.nl/
131. EP2195448 — method to predict iris color. https://patents.google.com/patent/EP2195448A1/en
132. RBCeq2 (PyPI). https://pypi.org/project/rbceq2/
133. Wagner FF, Flegel WA. RHD gene deletion occurred in the Rhesus box. Blood 2000. https://pubmed.ncbi.nlm.nih.gov/10845894/
134. Yengo L et al. A saturated map of common genetic variants associated with human height. Nature 2022. https://pubmed.ncbi.nlm.nih.gov/36224396/
135. somalier. https://github.com/brentp/somalier
136. Beagle 5.5. https://faculty.washington.edu/browning/beagle/beagle.html
137. SHAPEIT5 repository (disabled when checked). https://github.com/odelaneau/shapeit5
138. hap-ibd. https://github.com/browning-lab/hap-ibd
139. FLARE. https://github.com/browning-lab/flare
140. gnomAD — using the ancestry PCA loadings and random-forest classifier. https://gnomad.broadinstitute.org/news/2021-09-using-the-gnomad-ancestry-principal-components-analysis-loadings-and-random-forest-classifier-on-your-dataset

**Polygenic scores**
141. PGS Catalog — REST info (release 2026-10-23). https://www.pgscatalog.org/rest/info
142. PGS Catalog — downloads and scoring-file format. https://www.pgscatalog.org/downloads/
143. pgsc_calc — variant matching. https://pgsc-calc.readthedocs.io/en/latest/explanation/match.html
144. pgsc_calc discussion #123 — WGS input. https://github.com/PGScatalog/pgsc_calc/discussions/123
145. pgsc_calc — genetic ancestry normalisation. https://pgsc-calc.readthedocs.io/en/latest/explanation/geneticancestry.html
146. PGS Catalog reference panels. https://ftp.ebi.ac.uk/pub/databases/spot/pgs/resources/
147. Privé F et al. Portability of 245 polygenic scores across ancestries. AJHG 2022. https://pmc.ncbi.nlm.nih.gov/articles/PMC8764121/
148. Shim I et al. Polygenic scores in Saudi Arabs and Arab-optimised scores. 2023. https://pmc.ncbi.nlm.nih.gov/articles/PMC10584889/
149. Polygenic scores for coronary heart disease in Qatari genomes. Circ Genom Precis Med. https://doi.org/10.1161/CIRCGEN.122.003712
150. Hingorani AD et al. Performance of polygenic risk scores in screening, prediction and risk stratification. BMJ Medicine 2023. https://doi.org/10.1136/bmjmed-2023-000554
151. eMERGE — ancestry-calibrated polygenic risk scores for clinical return. https://pmc.ncbi.nlm.nih.gov/articles/PMC10878968/
152. PLINK 2 — `--score`. https://www.cog-genomics.org/plink/2.0/score
153. PGS Catalog — ancestry categories. https://www.pgscatalog.org/docs/ancestry/

**Knowledge base**
154. GenCC downloads. https://thegencc.org/download
155. MONDO downloads. https://mondo.monarchinitiative.org/pages/download/
156. HPO licence. https://human-phenotype-ontology.github.io/license.html
157. Orphadata. https://sciences.orphadata.com/
158. MedlinePlus Genetics data files and API. https://medlineplus.gov/about/developers/geneticsdatafilesapi/
159. NCBI Gene data. https://ftp.ncbi.nlm.nih.gov/gene/DATA/
160. UniProt licence. https://ftp.uniprot.org/pub/databases/uniprot/LICENSE
161. GWAS Catalog releases. https://ftp.ebi.ac.uk/pub/databases/gwas/releases/latest/
162. gnomAD terms of use. https://raw.githubusercontent.com/broadinstitute/gnomad-browser/main/browser/about/policies/terms.md
163. MANE (current release, v1.5). https://ftp.ncbi.nlm.nih.gov/refseq/MANE/MANE_human/current/
164. Ensembl 116 GFF3 (human). https://ftp.ensembl.org/pub/release-116/gff3/homo_sapiens/
165. PubTator3 bulk files. https://ftp.ncbi.nlm.nih.gov/pub/lu/PubTator3/
166. Shringarpure SS, Bustamante CD. Privacy risks from genomic data-sharing beacons. AJHG 2015. https://doi.org/10.1016/j.ajhg.2015.09.010
167. NLM web policies. https://www.nlm.nih.gov/web_policies.html
168. ClinGen terms of use. https://clinicalgenome.org/docs/terms-of-use/
169. ClinGen downloads. https://search.clinicalgenome.org/kb/downloads
170. AlphaMissense. https://github.com/google-deepmind/alphamissense
171. SpliceAI. https://github.com/Illumina/SpliceAI
172. CADD. https://cadd.gs.washington.edu/
173. gnomAD v4.1 release. https://gnomad.broadinstitute.org/news/2024-04-gnomad-v4-1/
174. gnomAD v4 downloads listing (source). https://github.com/broadinstitute/gnomad-browser/blob/main/browser/src/DataPage/GnomadV4Downloads.tsx
175. gnomAD changelog. https://gnomad.broadinstitute.org/news/changelog/
176. gnomAD v3.1 release notes (Middle Eastern group). https://gnomad.broadinstitute.org/news/2020-10-gnomad-v3-1-new-content-methods-annotations-and-data-availability/

**Tools and source code**
177. bcftools releases. https://github.com/samtools/bcftools/releases
178. bcftools manual. https://samtools.github.io/bcftools/bcftools.html
179. bcftools 1.11 `gvcf.c`. https://raw.githubusercontent.com/samtools/bcftools/1.11/gvcf.c
180. htslib 1.11 `sam.c` (pileup iterator). https://github.com/samtools/htslib/blob/1.11/sam.c
181. bcftools 1.11 `mcall.c`. https://raw.githubusercontent.com/samtools/bcftools/1.11/mcall.c
182. bcftools 1.11 `vcfcall.c`. https://raw.githubusercontent.com/samtools/bcftools/1.11/vcfcall.c
183. bcftools NEWS. https://raw.githubusercontent.com/samtools/bcftools/develop/NEWS
184. Danecek P, McCarthy SA. BCFtools/csq: haplotype-aware variant consequences. Bioinformatics 2017. https://doi.org/10.1093/bioinformatics/btx100
185. echtvar. https://github.com/brentp/echtvar
186. Pedersen BS, de Ridder J. Echtvar: compressed variant representation for rapid annotation and filtering. NAR 2023. https://doi.org/10.1093/nar/gkac931
187. echtvar issue #48 (gnomAD v4.1 archive withdrawn). https://github.com/brentp/echtvar/issues/48
188. slivar. https://github.com/brentp/slivar
189. igv.js. https://github.com/igvteam/igv.js
190. OpenCRAVAT releases. https://github.com/KarchinLab/open-cravat/releases
191. OpenCRAVAT module store manifest. https://store.opencravat.org/manifest.yml
192. Exomiser installation. https://exomiser.readthedocs.io/en/latest/installation.html
193. seqr-helm. https://github.com/broadinstitute/seqr-helm
194. VarFish installation. https://varfish-server.readthedocs.io/en/latest/admin_install.html
195. Illumina Nirvana (archived). https://github.com/Illumina/Nirvana
196. Ensembl VEP 116 indexed cache. https://ftp.ensembl.org/pub/release-116/variation/indexed_vep_cache/
197. Ensembl VEP Docker image. https://hub.docker.com/r/ensemblorg/ensembl-vep
198. cyvcf2 (PyPI). https://pypi.org/project/cyvcf2/
199. DuckDB (PyPI). https://pypi.org/project/duckdb/
200. BCFtools/liftover (freeseek/score). https://github.com/freeseek/score
201. Genovese G et al. BCFtools/liftover. Bioinformatics 2024. https://academic.oup.com/bioinformatics/article/40/2/btae038/7585532
202. bcftools `+mendelian2` plugin source. https://raw.githubusercontent.com/samtools/bcftools/develop/plugins/mendelian2.c

**Technical feasibility and validation**
203. GIAB genome stratifications v3.6. https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/release/genome-stratifications/v3.6/
204. GIAB HG002 BGIseq 2×150 bp 100x data. https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/NIST_BGIseq_2x150bp_100x/
205. GIAB HG002 v5.0q benchmark. https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/release/AshkenazimTrio/HG002_NA24385_son/v5.0q/
206. Comparison of germline variant callers at ~10–14x on GIAB samples (2023). https://pmc.ncbi.nlm.nih.gov/articles/PMC10720095/
207. Informal HG002 ~30x benchmark of bcftools vs GATK. https://github.com/LuckyAllieCat/germline-variant-calling
208. DRAGEN accuracy including challenging medically relevant genes (bioRxiv 2024). https://www.biorxiv.org/content/10.1101/2024.01.02.573821v1.full
209. DeepVariant 1.10 metrics. https://github.com/google/deepvariant/blob/r1.10/docs/metrics.md
210. Seven-platform sequencing comparison. GigaScience 2021. https://academic.oup.com/gigascience/article/10/3/giab014/6168811
211. bwa-mem2. https://github.com/bwa-mem2/bwa-mem2
212. minimap2. https://github.com/lh3/minimap2
213. BBDuk guide. https://raw.githubusercontent.com/bbushnell/BBTools/master/docs/guides/BBDukGuide.txt
214. NCBI GRCh38 analysis sets README. https://ftp.ncbi.nlm.nih.gov/genomes/all/GCA/000/001/405/GCA_000001405.15_GRCh38/seqs_for_alignment_pipelines.ucsc_ids/README_analysis_sets.txt
215. NCBI masked CEN/PAR intervals. https://ftp.ncbi.nlm.nih.gov/genomes/all/GCA/000/001/405/GCA_000001405.15_GRCh38/seqs_for_alignment_pipelines.ucsc_ids/unmasked_cognates_of_masked_CEN_PAR.txt
216. NCBI GRCh38 full analysis set FASTA. https://ftp.ncbi.nlm.nih.gov/genomes/all/GCA/000/001/405/GCA_000001405.15_GRCh38/seqs_for_alignment_pipelines.ucsc_ids/GCA_000001405.15_GRCh38_full_analysis_set.fna.gz
217. Ensembl 116 human FASTA directory. https://ftp.ensembl.org/pub/release-116/fasta/homo_sapiens/dna/
218. bwa-kit `run-gen-ref` (hs38, hs38a, hs38DH). https://raw.githubusercontent.com/lh3/bwa/master/bwakit/run-gen-ref
219. Meynert AM et al. Quantifying single nucleotide variant detection sensitivity in exome sequencing. BMC Bioinformatics 2013. https://pmc.ncbi.nlm.nih.gov/articles/PMC3695811/
220. Douglas JA, Skol AD, Boehnke M. Probability of detection of genotyping errors and mutations as inheritance inconsistencies. AJHG 2002. https://pmc.ncbi.nlm.nih.gov/articles/PMC419989/
221. Roach JC et al. Analysis of genetic inheritance in a family quartet by whole-genome sequencing. Science 2010. https://pmc.ncbi.nlm.nih.gov/articles/PMC3037280/
222. gnomad_methods — genotype "adj" filter defaults. https://raw.githubusercontent.com/broadinstitute/gnomad_methods/main/gnomad/utils/annotations.py
223. Marshall CR et al. Best practices for analytical validation of clinical WGS (Medical Genome Initiative). npj Genom Med 2020. https://pmc.ncbi.nlm.nih.gov/articles/PMC7585436/
224. NCBI GRCh38.p13 assembly statistics. https://ftp.ncbi.nlm.nih.gov/genomes/all/GCF/000/001/405/GCF_000001405.39_GRCh38.p13/GCF_000001405.39_GRCh38.p13_assembly_stats.txt
225. Manta user guide. https://raw.githubusercontent.com/Illumina/manta/master/docs/userGuide/README.md
226. Canvas repository. https://github.com/Illumina/canvas

**Licensing of special-locus callers**
227. ExpansionHunter v5.0.0 LICENSE (Apache-2.0 at the tag). https://github.com/Illumina/ExpansionHunter/blob/v5.0.0/LICENSE.txt
228. SMNCopyNumberCaller v1.1.2 LICENSE. https://github.com/Illumina/SMNCopyNumberCaller/blob/v1.1.2/LICENSE.txt
229. Cyrius v1.1.1 LICENSE. https://github.com/Illumina/Cyrius/blob/v1.1.1/LICENSE.txt
230. Gauchian v1.0.2 LICENSE. https://github.com/Illumina/Gauchian/blob/v1.0.2/LICENSE.txt
231. ExpansionHunter relicensing commit (2022-12-08). https://github.com/Illumina/ExpansionHunter/commit/0c9864d229b810fd6ad1a17962a7e7fc5dada0db
232. PolyForm Strict License 1.0.0. https://polyformproject.org/licenses/strict/1.0.0
233. Apache License 2.0. https://www.apache.org/licenses/LICENSE-2.0.txt
234. GNU General Public License v3. https://www.gnu.org/licenses/gpl-3.0.txt
235. Ibañez K et al. Whole genome sequencing for repeat-expansion disorders (100,000 Genomes Project). Lancet Neurol 2022. https://doi.org/10.1016/S1474-4422(21)00462-2
236. Independent evaluation of Gauchian in Gaucher disease (medRxiv). https://doi.org/10.1101/2023.10.26.23297627
237. bw2/ExpansionHunter (maintained Apache-2.0 fork). https://github.com/bw2/ExpansionHunter
238. STRchive. https://github.com/dashnowlab/STRchive
239. GangSTR. https://github.com/gymreklab/GangSTR
240. ExpansionHunter issue #219 (licence question). https://github.com/Illumina/ExpansionHunter/issues/219
241. PyPI `cyrius` 1.1.1 (PolyFormStrict metadata). https://pypi.org/project/cyrius/1.1.1/

**Patents**
242. USPTO Official Gazette, 6 Oct 2026 (Vol. 1551 No. 1), notices of expiration (pp. 22–23). https://patentsgazette.uspto.gov/week40/OG/TOC.htm
243. USPTO Official Gazette, 24 Feb 2026 (1543 OG 373). https://patentsgazette.uspto.gov/week08/OG/TOC.htm
244. US 8,805,620 B2. https://patents.google.com/patent/US8805620B2/en
245. US 8,620,594 B2. https://patents.google.com/patent/US8620594B2/en
246. US 10,916,332 B2. https://patents.google.com/patent/US10916332B2/en
247. US 11,545,235 B2. https://patents.google.com/patent/US11545235B2/en
248. US 10,658,068 B2. https://patents.google.com/patent/US10658068B2/en
249. US 2021/0210161 A1 (Appl. 17/160,191). https://patents.google.com/patent/US20210210161A1/en
250. 35 U.S.C. § 41. https://www.law.cornell.edu/uscode/text/35/41
251. MPEP 2590. https://www.uspto.gov/web/offices/pac/mpep/s2590.html
252. US 8,543,339 B2. https://patents.google.com/patent/US8543339B2/en
253. USPTO Official Gazette, 3 Nov 2026 (Vol. 1552 No. 1). https://patentsgazette.uspto.gov/week44/OG/TOC.htm

**UX, ethics, privacy and regulation**
254. Farmer GD et al. Design of genetic test reports for non-specialists. Eur J Hum Genet 2020. https://doi.org/10.1038/s41431-020-0579-y
255. Trevena LJ et al. Presenting quantitative information about decision outcomes (IPDAS). BMC Med Inform Decis Mak 2013. https://doi.org/10.1186/1472-6947-13-S2-S7
256. Galesic M et al. Using icon arrays to communicate medical risks. Health Psychol 2009. https://doi.org/10.1037/a0014474
257. Fagerlin A et al. Helping patients decide: ten steps to better risk communication. JNCI 2011. https://doi.org/10.1093/jnci/djr318
258. 21 CFR 866.5950 — genetic health risk assessment system. https://www.law.cornell.edu/cfr/text/21/866.5950
259. Mersch J et al. Prevalence of variant reclassification after hereditary cancer testing. JAMA 2018. https://doi.org/10.1001/jama.2018.13152
260. Chen E et al. Rates and classification of VUS across 1.69 million people. JAMA Netw Open 2023. https://doi.org/10.1001/jamanetworkopen.2023.39571
261. Botkin JR et al. Points to consider: genetic testing in children and adolescents (ASHG). AJHG 2015. https://doi.org/10.1016/j.ajhg.2015.05.022
262. Hercher L, Jamal L. An old problem in a new age: misattributed parentage. Appl Transl Genom 2016. https://doi.org/10.1016/j.atg.2016.01.004
263. Rehder CW et al. Genomic findings that reveal consanguinity (ACMG). Genet Med 2013. https://doi.org/10.1038/gim.2012.169
264. Erlich Y et al. Identity inference of genomic data using long-range familial searches. Science 2018. https://doi.org/10.1126/science.aau4832
265. Gymrek M et al. Identifying personal genomes by surname inference. Science 2013. https://doi.org/10.1126/science.1229566
266. Apple — `com.apple.security.network.client` entitlement. https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.network.client
267. Apple — protecting keys with the Secure Enclave. https://developer.apple.com/documentation/security/protecting-keys-with-the-secure-enclave
268. DuckDB — ATTACH and database encryption. https://duckdb.org/docs/2.0/sql/statements/attach.html
269. age file encryption. https://github.com/FiloSottile/age
270. SQLCipher Community Edition. https://www.zetetic.net/sqlcipher/open-source/
271. NIST SP 800-88 Rev. 2 — guidelines for media sanitization. https://csrc.nist.gov/pubs/sp/800/88/r2/final
272. Homebrew analytics. https://docs.brew.sh/Analytics
273. Next.js telemetry. https://nextjs.org/telemetry
274. W3C WCAG 2.2. https://www.w3.org/TR/WCAG22/
275. CDC Clear Communication Index. https://www.cdc.gov/ccindex/index.html
276. NSGC — Find a Genetic Counselor. https://findageneticcounselor.nsgc.org/
277. FDA — Clinical decision support software guidance. https://www.fda.gov/regulatory-information/search-fda-guidance-documents/clinical-decision-support-software
278. FDA — General wellness: policy for low-risk devices. https://www.fda.gov/regulatory-information/search-fda-guidance-documents/general-wellness-policy-low-risk-devices
279. GDPR Article 9. https://gdpr-info.eu/art-9-gdpr/
280. Kleppmann M et al. Local-first software. Onward! 2019. https://www.inkandswitch.com/essay/local-first/
281. Bombard Y et al. Genomics ADvISER decision aid RCT. Genet Med 2020. https://doi.org/10.1038/s41436-019-0702-z
282. MedlinePlus — copyright and reuse. https://medlineplus.gov/copyright.html
283. National Eye Institute — colour blindness. https://www.nei.nih.gov/learn-about-eye-health/eye-conditions-and-diseases/color-blindness
284. Paul Tol — colour schemes. https://sronpersonalpages.nl/~pault/
285. DuckDB — extensions overview (auto-install). https://duckdb.org/docs/2.0/extensions/overview.html
286. Apple — user-selected read-only file entitlement. https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.files.user-selected.read-only

**Additional resources**
287. PharmCAT 3.4.0 positions file. https://github.com/PharmGKB/PharmCAT/releases/download/v3.4.0/pharmcat_positions_3.4.0.vcf.bgz
288. PharmCAT GRCh38 reference FASTA (Zenodo 7288118). https://zenodo.org/records/7288118
289. Homebrew — bcftools formula. https://formulae.brew.sh/formula/bcftools
290. GIAB GRCh38 reference files (incl. masked false-duplication reference). https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/release/references/GRCh38/
291. Locityper. https://locityper.vercel.app/
292. ExpansionHunter usage documentation. https://raw.githubusercontent.com/Illumina/ExpansionHunter/master/docs/03_Usage.md
293. Steitz BD et al. Perspectives of patients receiving test results via online portals. JAMA Netw Open 2023. https://doi.org/10.1001/jamanetworkopen.2023.3572
294. 23andMe — Wikipedia (breach and bankruptcy chronology; secondary source). https://en.wikipedia.org/wiki/23andMe

**Chromosome view** (accessed 2026-11-11 and 2026-11-12)
295. UCSC Genome Browser source (kent) — hgTracks.c: zoom steps, keys, density fallback. https://github.com/ucscGenomeBrowser/kent/blob/master/src/hg/hgTracks/hgTracks.c
296. IGV desktop user guide — navigation. https://igv.org/doc/desktop/UserGuide/navigation/
297. IGV source — ReferenceFrame.java (zoom step, minimum window). https://github.com/igvteam/igv/blob/main/src/main/java/org/igv/ui/panel/ReferenceFrame.java
298. igv.js source — sequenceTrack.js. https://github.com/igvteam/igv.js/blob/master/js/sequenceTrack.js
299. igv.js source — variantTrack.js. https://github.com/igvteam/igv.js/blob/master/js/variant/variantTrack.js
300. JBrowse 2 — basic usage. https://jbrowse.org/jb2/docs/user_guides/basic_usage/
301. JBrowse 2 — ADR-027, wheel input semantics. https://github.com/GMOD/jbrowse-components/blob/main/agent-docs/architecture-decision-records/adr-027-wheel-input-semantics.md
302. Nielsen Norman Group — Scrolljacking 101. https://www.nngroup.com/articles/scrolljacking-101/
303. Nusrat S, Harbig T, Gehlenborg N. Tasks, techniques, and tools for genomic data visualization. 2019. https://pmc.ncbi.nlm.nih.gov/articles/PMC6876635/
304. Goodstadt M, Marti-Renom MA. Challenges for visualizing three-dimensional data in genomic browsers. 2017. https://pmc.ncbi.nlm.nih.gov/articles/PMC5638070
305. L'Yi S et al. Gosling: a grammar-based toolkit for scalable and interactive genomics data visualization. 2021. https://pmc.ncbi.nlm.nih.gov/articles/PMC8826597/
306. Shaer O et al. Informing the design of direct-to-consumer interactive personal genomics reports. 2015. https://pmc.ncbi.nlm.nih.gov/articles/PMC4526936/
307. Farmer GD et al. Recommendations for designing genetic test reports to be understood by patients and non-specialists. 2020. https://pmc.ncbi.nlm.nih.gov/articles/PMC7316722/
308. Durant E et al. Ten simple rules for developing visualization tools in genomics. 2022. https://pmc.ncbi.nlm.nih.gov/articles/PMC9648702/
309. Greiner K, Taylor J. Usability evaluation of a genome browser (poster, 2006). https://escholarship.org/uc/item/7hq4181f
310. IGV source — SequenceRenderer.java; user guide — sequence track. https://github.com/igvteam/igv/blob/main/src/main/java/org/igv/renderer/SequenceRenderer.java
311. JBrowse 2 source — LinearReferenceSequenceDisplay. https://github.com/GMOD/jbrowse-components/blob/main/plugins/sequence/src/LinearReferenceSequenceDisplay/model.ts
312. igv.js source — nucleotideColors.js. https://github.com/igvteam/igv.js/blob/master/js/util/nucleotideColors.js
313. Ensembl webcode (release 116) — TranscriptSeq.pm, TextSequence.pm. https://github.com/Ensembl/ensembl-webcode/blob/release/116/modules/EnsEMBL/Web/Component/Transcript/TranscriptSeq.pm
314. gnomAD browser source — VariantTrack.tsx (consequence categories). https://github.com/broadinstitute/gnomad-browser/blob/main/browser/src/VariantList/VariantTrack.tsx
315. JBrowse 2 source — getPhasedColor.ts. https://github.com/GMOD/jbrowse-components/blob/main/plugins/variants/src/shared/getPhasedColor.ts
316. UCSC — hg38 database downloads: cytoBand.txt.gz and README.txt. https://hgdownload.soe.ucsc.edu/goldenPath/hg38/database/README.txt
317. UCSC Genome Browser — licence page. https://genome.ucsc.edu/license/
318. NCBI — website and data usage policies. https://www.ncbi.nlm.nih.gov/home/about/policies/
319. UCSC — hg38 build notes (cytoBand from NCBI's ideogram file). https://github.com/ucscGenomeBrowser/kent/blob/master/src/hg/makeDb/doc/hg38/hg38.txt
320. Ideogram.js (CC0). https://github.com/eweitz/ideogram
321. NHGRI Talking Glossary — Chromosome; Chromatid. https://www.genome.gov/genetics-glossary/Chromosome ; https://www.genome.gov/genetics-glossary/Chromatid
322. MedlinePlus Genetics — What is a chromosome? https://medlineplus.gov/genetics/understanding/basics/chromosome/
323. Students' understanding of chromosomes in meiosis (33% knew a replicated chromosome carries one parent's information). https://pmc.ncbi.nlm.nih.gov/articles/PMC3516798/
324. Interview study of how undergraduates draw and read chromosomes (preprint, 2024). https://pmc.ncbi.nlm.nih.gov/articles/PMC11463503
325. Browning SR, Browning BL. Haplotype phasing: existing methods and new developments. 2011. https://pmc.ncbi.nlm.nih.gov/articles/PMC3217888/
326. AncestryDNA — Chromosome Painter. https://help.ancestry.com/hc/en-us/articles/53933269863699-Chromosome-Painter
327. 23andMe — Parental inheritance and family phasing. https://support.23andme.org/hc/en-us/articles/42958362724119-Parental-Inheritance-and-Family-Phasing
328. FamilyTreeDNA — Chromosome painter guide. https://help.familytreedna.com/hc/en-us/articles/4405775422223-Chromosome-Painter-Chromosome-Painting-View-Guide
329. NCBI — GRCh38.p14 assembly regions (pseudo-autosomal regions). https://ftp.ncbi.nlm.nih.gov/genomes/all/GCF/000/001/405/GCF_000001405.40_GRCh38.p14/GCF_000001405.40_GRCh38.p14_assembly_regions.txt
330. Niimura Y, Gojobori T. In silico chromosome staining: reconstruction of Giemsa bands from the whole human genome sequence. 2002. https://pmc.ncbi.nlm.nih.gov/articles/PMC117385/
331. MedlinePlus Genetics — How do geneticists indicate the location of a gene? https://medlineplus.gov/genetics/understanding/howgeneswork/genelocation/
332. Interview study of 62 US adults' understanding of genes. https://pmc.ncbi.nlm.nih.gov/articles/PMC3832055
333. Analysis of 500 student essays on genetics (misconceptions). https://pmc.ncbi.nlm.nih.gov/articles/PMC2278104/
334. Defining genes using "blueprint" versus "instruction" metaphors (abstract). https://pure.psu.edu/en/publications/defining-genes-using-blueprint-versus-instruction-metaphors-effec/
335. Dar-Nimrod I, Heine SJ. Genetic essentialism: on the deceptive determinism of DNA. 2011. https://pmc.ncbi.nlm.nih.gov/articles/PMC3394457
336. Richards S et al. Standards and guidelines for the interpretation of sequence variants (ACMG/AMP). 2015. https://pmc.ncbi.nlm.nih.gov/articles/PMC4544753/
337. NHGRI Talking Glossary — Human Genome Reference Sequence. https://www.genome.gov/genetics-glossary/Human-Genome-Reference-Sequence
338. Ballouz S, Dobin A, Gillis JA. Is it time to change the reference genome? 2019. https://pmc.ncbi.nlm.nih.gov/articles/PMC6688217/
339. The 1000 Genomes Project Consortium. A global reference for human genetic variation. 2015. https://pmc.ncbi.nlm.nih.gov/articles/PMC4750478/
340. NHGRI — Human genomic variation fact sheet; MedlinePlus Genetics — Do all gene variants affect health? https://www.genome.gov/about-genomics/educational-resources/fact-sheets/human-genomic-variation
341. GENCODE — human statistics (19,442 protein-coding genes, release 50). https://www.gencodegenes.org/human/stats.html
342. Piovesan A et al. Human protein-coding genes and gene feature statistics in 2019. https://pmc.ncbi.nlm.nih.gov/articles/PMC6549324/
343. Nielsen Norman Group — Progressive disclosure; Modes; Onboarding tutorials; Tooltip guidelines. https://www.nngroup.com/articles/progressive-disclosure/
344. W3C — WAI-ARIA Graphics Module; WAI tutorial on complex images. https://www.w3.org/TR/graphics-aria-1.0/ ; https://www.w3.org/WAI/tutorials/images/complex/
345. W3C — Understanding WCAG 2.2 (1.4.1, 1.4.11, 2.1.4, 2.3.3, 2.5.7, 2.5.8). https://www.w3.org/WAI/WCAG22/Understanding/
346. W3C — ARIA Authoring Practices: modal dialog pattern. https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/
347. Chartability — POUR-CAF heuristics. https://chartability.github.io/POUR-CAF/
348. Wikimedia — Page Previews A/B tests (2017–18). https://www.mediawiki.org/wiki/Page_Previews/2017-18_A/B_Tests
349. Venkatesan A et al. SciLite: a platform for displaying text-mined annotations. 2017. https://www.ncbi.nlm.nih.gov/pmc/articles/PMC5527546/
350. Shyr C et al. Usability study of clinical exome analysis software (abstract). 2014. https://dspace.library.uvic.ca/items/a5483edc-4c0f-436e-a2b2-5e0e78896b04/full
351. Conceptions of scale and scaling: the expert-novice continuum (abstract). https://istardb.org/aerpublications/conceptions-of-scale-and-scaling-the-expert-novice-continuum/
352. Hyperlinks and reading behaviour: press summary of an eye-tracking study. https://www.eurekalert.org/news-releases/559641
