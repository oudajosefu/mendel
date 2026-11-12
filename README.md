# Mendel

**Private, open-source insights from your own whole-genome sequencing data.**

[![CI](https://github.com/oudajosefu/mendel/actions/workflows/ci.yml/badge.svg)](https://github.com/oudajosefu/mendel/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![ty](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ty/main/assets/badge/v0.json)](https://github.com/astral-sh/ty)

Mendel turns the files you get from a whole-genome sequencing provider (Sequencing.com, Nebula / DNA Complete, Dante
and others) into clear, evidence-graded reports, with an advanced view for genetics professionals. Everything runs
on your own computer: genomes are never uploaded, there is no account and no telemetry. The optional **Ask AI**
feature answers questions with an AI provider you bring (your own Claude API key, any OpenAI-compatible service, or a
model on your own computer) and sends it only what it looks up.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/couple-dark.png">
    <img src="docs/images/couple-light.png" alt="Mendel's couple planner for the demo couple: both partners carry a cystic fibrosis variant, so each pregnancy has a 1 in 4 chance of an affected child" width="900">
  </picture>
  <br><sub>All screenshots show Mendel's synthetic demo couple, not real people.</sub>
</p>

> [!IMPORTANT]
> Mendel is educational software, **not a medical device**. Sequencing data contains errors: confirm anything
> health-related with an accredited clinical laboratory and a genetic counsellor before acting on it.

## Features

| Area | What you get |
|---|---|
| **Health findings** | ACMG Secondary Findings v3.3 (84 medically actionable genes), ClinVar-gated with review stars, per-gene coverage, opt-in risk alleles (APOE, Factor V Leiden, HFE…) |
| **Carrier status** | ACMG 2021 Tier-3 recessive and X-linked genes plus conditions common in the Middle East, with "screened / partially screened / not assessable" per gene |
| **Medications** | Native PharmCAT-compatible star-allele caller over CPIC/DPWG data (CYP2C19, CYP2C9, DPYD, TPMT, NUDT15, SLCO1B1, UGT1A1, CYP3A5, VKORC1, G6PD, MT-RNR1, …) |
| **Traits** | Evidence-graded traits including lactase persistence with the Middle Eastern alleles, ABO blood group, earwax, alcohol flush and secretor status |
| **Ancestry & lineages** | Regional admixture against present-day reference populations (including Levantine groups), mtDNA and Y haplogroups |
| **Polygenic scores** | Opt-in, educational, gVCF-aware, normalised against Middle Eastern and European references |
| **Genome explorer** | Search any condition, gene, trait or rsID; see the linked genes (GenCC, ClinVar, MedlinePlus) and *your* variants there |
| **Chromosome view** | Your genome as chromosomes, with where your results sit; zoom into any chromosome, band or gene, follow either copy, and open the DNA letters there with your own variants, in plain words or in a professional view. It opens from any gene or variant on any page, and from Ask AI's answers |
| **Family** | Verifies relationships from DNA, checks Mendelian consistency, and maps which chromosome copies siblings share |
| **Couple planner** | Exact probabilities for a future child: recessive, X-linked and dominant conditions, traits from whole parental haplotypes, lineages, and the spread of polygenic tendencies for any trait you choose, each explained in plain words with an interactive chart; validated against real children when a couple's children are imported |
| **Plain words** | Genetics and statistics terms on every page are marked in the simple view: point at one, focus it or tap it for what it means, with a link to its Wikipedia article |
| **Ask AI** (optional) | Ask what a finding means, whether someone's DNA points to a trait, or what a couple's children could inherit; the AI looks the evidence up in the genomes and the literature and shows what it checked. An exploratory mode proposes hypotheses beyond the literature and tests them statistically on the genomes, with interactive charts |

<table>
  <tr>
    <td width="50%"><img src="docs/images/carrier.png" alt="Carrier status: one cystic fibrosis variant, with its ClinVar classification, what it means and the next step"></td>
    <td width="50%"><img src="docs/images/tendency.png" alt="A polygenic tendency in the couple planner: the spread of the couple's possible children compared with a reference group"></td>
  </tr>
  <tr>
    <td align="center"><sub>Carrier status</sub></td>
    <td align="center"><sub>Polygenic tendencies for a couple's children</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/medications.png" alt="Medications: the pharmacogenes called from the genome, with each result and what it means"></td>
    <td width="50%"><img src="docs/images/explorer.png" alt="The genome explorer's gene page: a summary of the gene, its exons with the person's variants, and its conditions"></td>
  </tr>
  <tr>
    <td align="center"><sub>Medications</sub></td>
    <td align="center"><sub>Genome explorer</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/chromosomes.png" alt="The Chromosomes page: every chromosome drawn as the pair of copies the person has, with dots where their results sit"></td>
    <td width="50%"><img src="docs/images/chromosome-view.png" alt="The chromosome view zoomed in on the CFTR gene: the two copies of chromosome 7, the genes in the stretch, what Mendel found there and the person's variants"></td>
  </tr>
  <tr>
    <td align="center"><sub>Chromosomes</sub></td>
    <td align="center"><sub>Zoomed in on a gene</sub></td>
  </tr>
</table>

## Privacy and security

* The server binds to `127.0.0.1` only, rejects foreign `Host` headers (a DNS-rebinding guard) and requires a custom
  header on every state-changing request (a CSRF guard). The UI loads no third-party scripts.
* Reference data are downloaded as whole public files. No genotype leaves the computer unless you use Ask AI, which
  sends only what the AI looks up to the provider you chose (see [Ask AI](#ask-ai-bring-your-own-ai)).
* Imports only read the source files: the small VCFs are copied into `data/`, and nothing is ever written next to the
  originals (no index files, no temporary files), so an external drive stays untouched.
* `data/` (personal) and `resources/` (downloaded) are git-ignored. Deleting a person in the UI removes every file
  derived from their genome.
* Mendel does not encrypt files itself: keep it on a disk protected by FileVault (or equivalent), and outside folders
  that sync to the cloud (for example iCloud Desktop & Documents).
* Results about one person can reveal information about their relatives. Sensitive sections (hereditary cancer,
  APOE, polygenic scores, relatedness and homozygosity) are opt-in and stay hidden until the viewer agrees. The
  **Access** menu in the top bar lists every opt-in, for each genome, between genomes and for couples, shows what Ask
  AI cannot read for the genomes it uses, and changes any of them from any page: one at a time, or all at once with
  **Accept all**, after the same agreement each section asks for.

Found a security problem? Please report it privately as described in [SECURITY.md](SECURITY.md).

## Quick start

### Requirements

* macOS or Linux
* Python 3.11 or newer (standard library only; Claude in Ask AI also needs the `anthropic` package)
* bcftools, samtools and htslib 1.18 or newer
* about 5 GB of disk for the reference data, plus about 0.5 GB per genome

### Install and run

```bash
brew install bcftools samtools htslib     # or: sudo apt-get install bcftools samtools tabix
```

```bash
git clone https://github.com/oudajosefu/mendel.git && cd mendel
```

```bash
python3 -m mendel setup                   # downloads the reference data once (~3 GB)
```

```bash
python3 -m mendel import "/Volumes/MyDrive/Sequencing/Alex" --name "Alex"    # a provider's download folder, or a VCF
```

```bash
python3 -m mendel serve                   # opens http://127.0.0.1:8765
```

Mendel needs no installation beyond the clone. `import` analyses the new genome and redoes the family comparisons;
`python3 -m mendel analyze` re-runs every analysis. You can also add genomes from the web UI, by uploading a VCF or
pointing to a folder. To get a `mendel` command instead of `python3 -m mendel`, run Mendel with
[uv](https://docs.astral.sh/uv/) from the clone: `uv run mendel serve`, and so on.

**No genome yet?** `python3 -m mendel demo` imports a made-up couple whose genotypes are random draws from public
allele frequencies, with a few well-known variants added so that every page has something to show. It is how the
screenshots above were made, and the safe way to try Mendel, report a bug or develop without anyone's real data.

To use Claude in Ask AI, start Mendel with Anthropic's SDK available (other providers need nothing extra):

```bash
uv run --extra claude mendel serve      # or, in a virtual environment: pip install -e '.[claude]'
```

## Supported input

* **GRCh38 gVCF or VCF** (single sample). gVCF reference blocks are used to tell "you don't carry it" apart from "not
  sequenced", the single most important accuracy detail for consumer WGS. Both Sequencing.com pipeline flavours are
  handled (bcftools 1.11 `INFO/MinDP` with LowQUAL/LowGQ/LowDP filters, and bcftools 1.22 `FORMAT/MIN_DP` with `FAIL`
  and explicit no-call blocks).
* Manta SV and Canvas CNV VCFs, shown as supporting evidence.
* Genetic sex is inferred from the data (X heterozygosity, Y calls) and male X/Y are treated as haploid, even when a
  file codes them as diploid.

GRCh37 files, chip genotype files (23andMe-style) and FASTQ reads are not analysed yet.

## Ask AI: bring your own AI

Ask AI is off until you set up a provider under **Ask AI → AI settings**:

* **Claude (Anthropic API)** with your own API key (or `ANTHROPIC_API_KEY`). Uses Anthropic's official SDK, and adds
  server-side web search and fetch (limited to scholarly and clinical sites), effort levels and refusal fallbacks.
  Models: Opus 5.5 (default), Sonnet 5.5, Haiku 5.5, Fable 5.1. Each answer shows its cost.
* **Any OpenAI-compatible API** with tool calling: OpenAI, Google Gemini, Mistral, OpenRouter, Groq, Together, or a
  model on your own computer through Ollama, LM Studio, vLLM or llama.cpp (then nothing leaves the computer except
  literature searches). No SDK needed. Answers show token counts.

The AI never sees the genome files. It works through Mendel's tools (each person's results, gene, condition and trait
views, genotype look-ups, genome-wide variant filters, family relationships, the couple planner's exact transmission
maths, and a Europe PMC literature search), and only what those tools return is sent. You choose which people it may
use (each needs an AI consent), and sections you have not unlocked in Mendel (health findings, APOE, polygenic
scores, homozygosity, family and couple comparisons) stay withheld from the AI too: the **Access** menu in the top bar
shows what is withheld for the genomes Ask AI uses. People's names are removed from literature searches. Keys are kept in `data/ai/settings.json` (readable only by you) and never sent to the browser. If
an answer links a source that none of its look-ups, searches or page reads returned, the page flags that link so you
can check it.

Under each answer, **Where this is in the genome** maps the genes and variants it names onto the chromosomes, and their
first mention in the text becomes a link: either opens the [chromosome view](#chromosome-view) at that place, down to
the person's own DNA letters there. The places come from what the AI looked up, plus the rsIDs and the gene symbols in
italics in its answer that the knowledge base recognises.

Every number in an answer carries the AI's explanation of what it means there (a chance of what, for whom, compared
with what), shown when you point at the number, focus it or tap it; so do technical terms the answer does not explain in
the text. Terms it leaves unexplained show the glossary's meaning, as on every page of the simple view.

| Depth | What the AI does | Claude cost cap |
|---|---|---|
| Quick | A short answer from the most relevant results | ~$0.50 |
| Standard | The main genes or variants and the key literature | ~$2 |
| Thorough | Every well-supported gene and variant, call quality, the main reviews and guidelines | ~$8 |
| Expert | An exhaustive genome-wide and literature review, then a second pass that re-checks every claim | ~$50 |

AI answers can be wrong and are not medical advice; each answer lists what the AI checked and the sources it used.

Conversations on the Ask page are **saved** on this computer as you ask, in `data/ai/conversations` (readable only by
you), with what the AI checked, its sources and its figures. The page lists them, newest first: open one to read it
again, to go on asking in it (the AI gets its earlier answers, as in any conversation), or to show it to someone, or
delete it. A conversation keeps the unlocks its questions were asked with, and opens only where they are unlocked too,
since its answers may tell of any of them; deleting a genome deletes the conversations about it.

If an answer stops before it is finished (an error, a lost connection, or Stop), **Continue where it stopped** picks it
up from its last completed step, with everything it found and checked so far and the rest of its budget, so nothing is
looked up twice. Mendel keeps a stopped question in its memory (never on disk) for an hour, and goes on only while the
people and unlocks it used are still allowed. While the AI works, Mendel also sends a small heartbeat whenever the answer
has been silent for a few seconds, so a browser does not drop a stream that has gone quiet.

The **Exploratory** mode (next to the depth) lets the AI go beyond what the literature has established: it may propose
hypotheses from biology, genetics and population genetics, states each one as a testable prediction before testing it,
and tests it on the genomes with Mendel's own statistics (exact binomial, Poisson and Fisher tests, chi-square, z, t and
Mann-Whitney tests, correlations, a person's load of a trait's GWAS risk alleles against the study population, and a
Benjamini-Hochberg correction over every test). Mendel computes every test and draws its chart; the AI can add charts of
numbers from its look-ups, labelled as such. The charts sit in the answer: hover or focus a mark for its value, click a
legend entry to hide a series, or open the data. Exploratory answers keep apart what is established (with sources),
what is hypothesised and what the tests showed; treat them as ideas to investigate, not findings. A burden test needs
that person's polygenic scores unlocked, and every other opt-in still applies.

On the couple planner, the **✦ Ask AI** button (bottom right) opens a panel where you describe what you want to know
about a couple's possible children ("heart and metabolic health"). The AI researches both genomes and the literature
at the depth and model you choose, then adds the polygenic tendencies it finds well supported to the page, each with
its explanation. Mendel computes every spread itself; the AI only chooses and explains the traits.

## Chromosome view

The **Chromosomes** page draws a person's genome as its chromosomes, each as many times as they have it (two copies
of chromosomes 1 to 22, one inherited from each parent; one X and one Y, or two X; and the small mitochondrial DNA),
with a dot wherever one of their results sits. From there, or from the small chromosome button beside any gene or
variant anywhere in Mendel, the view zooms in:

* **Any part of any chromosome.** Drag on the map of the chromosome, type a gene, an rsID, a band such as `7q31.2` or
  a position, or use the four depths (whole chromosome, neighbourhood, gene, DNA letters). The map of the whole
  chromosome stays on screen with a box around what is shown.
* **Either copy.** The person's variants are drawn in a lane per copy. A variant on both copies spans both lanes; one
  on a single copy sits in that copy's lane when a parent's genome settles which it is (both parents in Mendel, family
  comparisons unlocked), and astride the two lanes when it does not. "Show as copied chromosomes" draws each copy as
  the two sister chromatids it becomes before a cell divides, and explains why either chromatid shows the same DNA.
* **The DNA letters.** A window of 60 to 6,000 letters shows the reference sequence, the person's own letters on each
  copy where they differ, the amino acid each codon stands for, how confidently each letter was read, and what ClinVar
  and the GWAS Catalog record at each position.
* **Two presentations of the same facts.** The simple view explains what is on screen at each depth, with a glossary,
  and says what a variant does and does not mean. The professional view (the top bar's Advanced view) adds coordinates,
  both strands, consequence classes, call quality, ClinVar's pathogenic records, structural calls and difficult regions.

<p align="center">
  <img src="docs/images/letters.png" alt="The DNA letters around the demo person's CFTR variant: the reference, the two copies with three letters missing on one of them, and the amino acids above" width="900">
</p>

Whatever a section's opt-in hides elsewhere stays hidden here: variants in genes linked to hereditary cancer or
neurological conditions and at the APOE locus, long identical stretches, and which parent a copy came from. The view
says where something is hidden, never whether anything is there, and asks for the same agreement to unlock it. The
research behind the design is in [docs/RESEARCH.md](docs/RESEARCH.md) §13.

## Couple planner and the simulator flag

The couple planner computes **exact** probabilities: per-gene Mendelian risks, traits from every combination of
the parents' haplotypes, and the closed-form spread of polygenic scores among possible children. Beyond the curated
scores, a tendency can be shown for any GWAS Catalog trait or condition: Mendel builds it from the study of that trait
with the most usable associations (independent lead variants weighted by their reported effects, compared with the
allele frequencies that study reported), so it is clearly labelled as less validated than a curated score.
Intelligence, cognitive ability, educational attainment and income are not offered. A Monte Carlo
meiosis simulator in `mendel/couple.py` can also show a few **simulated example children** (each one's traits and
which of each parent's two copies every stretch of its chromosomes came from), labelled as examples, not
predictions. It is **off by default**: two in-force US patents owned by Ancestry.com DNA LLC claim generating
"virtual progeny" from two parents' genomes (US 11,545,235 and US 10,658,068; see `docs/RESEARCH.md` §5.8). To turn
it on, choose **Turn it on…** under the planner's traits and confirm the notice (the choice is saved in
`data/settings.json` and needs no restart), or start Mendel with `MENDEL_SIMULATE=1`. Enabling it is your own
decision and this is not legal advice — get a freedom-to-operate opinion before enabling or distributing the
simulator. The exact mode gives the same answers for everything the planner shows: its numbers, and Ask AI's couple
tools, never come from the simulator.

## Limitations

These need the raw reads (the FASTQ files) and read-level tools, so they are reported as **not assessed** rather than
guessed: CYP2D6 copy number and hybrids, HLA types (e.g. HLA-B\*57:01, B\*58:01, B\*15:02), SMN1 copy number (SMA
carriers), alpha-globin deletions, CYP21A2 conversions, repeat expansions (fragile X, Huntington and others) and
mitochondrial heteroplasmy. A future optional tier can add them by baiting the relevant reads out of the FASTQ
(read-only, streamed) and running open tools such as T1K (HLA) or ExpansionHunter v5 (Apache-2.0 tag); see
`docs/RESEARCH.md` §3.6.

More broadly: a negative result is never a guarantee; most polygenic scores were developed in people of European
ancestry and transfer less well to others; and every pregnancy keeps a background risk that no parental test removes.

## How it works

```
provider gVCF ─► copy + index ─► bcftools norm/csq (Ensembl 116) + ClinVar ─► variants.vcf.gz
                         │                                                        │
                         └─ reference blocks ─► certified hom-ref lookups ◄───────┘
                                                        │
         health · carrier · pgx · traits · haplogroups · ancestry · prs · roh  (results/*.json)
                                                        │
                    family (kinship, trios, inheritance) · couple (exact probabilities) · explorer
                                                        │
                                  local web UI on 127.0.0.1 (no external requests)
```

Mendel is written in plain Python (standard library only) around the bcftools, samtools and htslib command-line
tools, with a single-page UI in React and TypeScript that the repository carries ready-built, so running Mendel
needs no Node.js. Published algorithms (PharmCAT's named-allele matcher, HaploGrep's classifier, supervised
admixture, KING kinship) are re-implemented natively against their open data.

## Validation

The pipeline was checked end to end on a real family of five (two parents, their two children and one child's
partner): the pedigree was recovered from DNA alone, about 99% of sites were Mendelian-consistent, every inherited
result was traced to a parent, and the couple model was tested against the two real children. See
[docs/VALIDATION.md](docs/VALIDATION.md); no one's results are published.

## Documentation

* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): the modules, data contracts, API and Ask AI's design
* [docs/RESEARCH.md](docs/RESEARCH.md): the research behind every feature (evidence, licences, feasibility)
* [docs/VALIDATION.md](docs/VALIDATION.md): how Mendel was checked on real data
* [CHANGELOG.md](CHANGELOG.md): what changed in each release

## Contributing

Contributions are welcome: bug reports, fixes, new evidence-backed analyses and documentation. Start with
[CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and the checks to run, and please follow the
[Code of Conduct](CODE_OF_CONDUCT.md). **Never post real genome data, results or screenshots of them** in issues or
pull requests: use the demo couple or synthetic records instead. Questions about your own results belong with a doctor
or a genetic counsellor; the maintainers cannot interpret them.

## Licence and data sources

The code is released under the [MIT License](LICENSE). Bundled curated tables cite their sources; downloaded databases
keep their own licences (ClinVar public domain, GenCC CC0, MONDO CC BY 4.0, MedlinePlus public domain, PharmCAT data
MPL-2.0, CPIC CC0, gnomAD CC0, AADR CC0, PGS Catalog per score). The chromosome bands are NCBI's GRCh38 ideogram as
distributed by the UCSC Genome Browser (no restrictions).

## Disclaimer

Mendel is provided "as is", without warranty of any kind (see the [licence](LICENSE)). It is educational and research
software, not a medical device, and it has not been cleared or approved by any regulator. It does not diagnose, treat
or prevent any disease, and it cannot tell you that you or your children are healthy. Do not start, stop or change a
medicine, and do not make reproductive or other medical decisions, based on Mendel's results: confirm them with an
accredited clinical laboratory and discuss them with a doctor or a genetic counsellor.
