# Validation

How Mendel was checked on real data: five 30x genomes from one family of five (two parents, their daughter and son,
and the daughter's partner). The family is the test harness: every inherited result has to be explainable by the
parents, and the couple model can be tested against two children who already exist. The figures below summarise
the run of 2026-11-03 (Ensembl 116, ClinVar 2026-11-01). They are given as ranges and outcomes, not per person, so
that they reveal nothing about anyone's genome.

## 1. Source data stayed untouched

The source drive was snapshotted (path, size, mtime and permissions of all 30 files) before any work and compared
at the end: **identical, and zero new files on the drive.** Imports copy only the small VCFs; indexes and all
derived files live under `data/`.

## 2. Data quality

| Measure | Range across the five genomes |
|---|---|
| Caller (provider pipeline) | bcftools 1.11 for one genome, bcftools 1.22 for four |
| Median depth at SNVs (chr20) | 30–40× |
| PASS SNVs (autosomes) | 3.80–3.88 M |
| Ti/Tv | 1.99–2.02 |
| Genome confidently called (PASS) | 96.9–98.7% |
| REF mismatches vs GRCh38 | 0 |
| Genetic sex inferred from the data | correct for all five |

One man's file codes the male X as diploid; Mendel infers male from the data (X heterozygosity, Y calls) and treats
non-PAR X/Y as haploid. Zero REF mismatches after normalising ~24 M records against Ensembl GRCh38 confirms that the
reference sequence matches the provider's.

## 3. Family structure, from DNA alone

KING-robust kinship (≈5.9 M SNPs per pair) recovers the pedigree exactly, with no input about who is related:

| Pairs | Kinship | IBS0 | Inferred |
|---|---|---|---|
| Parent–child (4 pairs) | 0.247–0.264 | 0.003 | parent–child |
| The two children | 0.242 | 0.019 | full siblings |
| The partner with each of the others | −0.008 … 0.012 | 0.070–0.076 | unrelated |
| The two parents | below 0.0442 | 0.065 | unrelated |

* **Mendelian consistency:** 99.1–99.2% of ~5.8 M sites per trio; the remaining errors concentrate in repeats and
  duplicated regions, as expected for bcftools calls. Only PASS calls and PASS reference blocks with depth ≥ 8 count
  (an earlier, laxer rule gave ~1.0% errors).
* **Sibling inheritance map:** the siblings share the same paternal and the same maternal copy over 48–49% of the
  genome each (expected 50%; full-sibling IBD 0.498 ± 0.036 [Visscher 2006]). The crossover counts fall inside or at
  the edge of the 90% Poisson range for two meioses.
* **Runs of homozygosity agree with the parents:** inside the children's runs the parents are almost never opposite
  homozygotes (IBS0 about 50 times lower than elsewhere), the children's genome-wide F_ROH is consistent with the
  value predicted from their parents' kinship, and where the siblings inherited the same parental copies their runs
  are identical.

## 4. Module checks

| Module | Self-check | Family / real-data validation |
|---|---|---|
| health (ACMG SF v3.3) | 16/16 | every variant reported in a child traced to a parent, except one low-quality, strand-biased artefact; 18/18 curated REF bases verified |
| carrier (ACMG Tier 3 + Levant) | 50/50 | every carrier variant found in a child is present in a parent; heterozygous transmission 0.43–0.54 per parent–child pair (expected 0.5) |
| pgx (native PharmCAT-compatible) | 46/46 | 22/22 genes called per genome; 0 Mendelian errors at ~1,060 PGx positions per trio; children's diplotypes composable from the parents' |
| traits | 40/40 | 31/31 trait positions Mendelian in both children; ABO haplotypes phased through the trio |
| haplogroups | 17/17 | both children carry their mother's mtDNA haplogroup on every mutation; father and son agree at over 240,000 Y markers; 21/21 HaploGrep test samples reproduced |
| ancestry (regional clusters) | synthetic recovery ≤ 5.5 pp | each child within 4.2–4.8 pp of the parents' average (90% CIs 9–20 pp wide); 0 liftover REF mismatches |
| prs | 12/12 | children vs mid-parent within −0.98…+1.17 SD; LD variance factors measured on 1000 Genomes (1.00–1.70) |
| roh | 27/27 | male X positive control fully covered; female X negative control 10–12% |
| explorer | 6/6 | search, gene, condition and region views; "not found" never claimed in duplicated genes |

## 5. Couple model checked against real children

Run on the two parents as if they were a prospective couple, the model predicts the children they could have; their
two real children are two draws from it.

* **Single genes and haplotype traits** are exact: every real child's genotype is among the predicted outcomes, with
  the Mendelian probabilities (for example 50% for a trait one parent carries once and the other not at all).
* **Polygenic spreads:** across 9 scores × 2 children the real children sit between the 8th and 95th percentile of
  the predicted sibling distribution (a calibrated model gives uniform draws).
* An earlier version placed both children at an extreme percentile for one score; tracing it found two homopolymer
  indel errors in a parent's file, which led to the rule that indels inside GIAB repeats are never passed to a
  predicted child.

## 6. Known limits of this validation

* The ACMG secondary-finding rule paths are tested with synthetic and ClinVar-derived cases, not with real findings.
* Nothing was benchmarked against a truth set (e.g. GIAB HG002 sequenced on the same DNBSEQ platform); call accuracy
  figures come from the literature (`docs/RESEARCH.md` §3.4).
* CYP2D6, HLA, SMN1, alpha-globin deletions and repeat expansions are reported as not assessed: they need the raw
  reads (FASTQ) and tools that were not run.
* Five genomes from one family are a small sample: they test data handling, code paths, phasing and ploidy, not how
  well probabilities are calibrated across populations.
