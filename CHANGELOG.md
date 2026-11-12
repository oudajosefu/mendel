# Changelog

All notable changes to Mendel are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and Mendel uses [semantic versioning](https://semver.org/)
(before 1.0, a minor version may change behaviour).

## [Unreleased]

### Added

- **Explanations on hover.** In the simple view, the first mention of each genetics or statistics term in a card or
  section is marked with a dotted underline: variant, allele, heterozygous, carrier, penetrance, polygenic score, odds
  ratio, percentile, ClinVar, rsID and about 120 more, in Mendel's own words and in results alike. Pointing at a mark,
  focusing it or tapping it shows what the term means in plain words, with a link to its Wikipedia article. The
  Advanced view has no marks.
- Ask AI's answers carry the same marks, and **the AI explains its numbers** where it gives them: pointing at a
  percentage, chance, odds ratio or percentile in an answer shows what it means there (a chance of what, for whom,
  compared with what), and the AI explains the same way any technical term the sentence does not. Copy answer leaves
  the explanations out.
- **Saved Ask AI conversations.** The Ask page saves each conversation on this computer as you ask (in
  `data/ai/conversations`, readable only by you), with what the AI checked, its sources and its figures. The page lists
  them: open one to read it again, to go on asking in it, or to show it to someone, or delete it. A conversation whose
  questions used a section you had unlocked opens only where that section is unlocked too (it asks for the same
  agreement), and deleting a genome deletes the conversations about it.
- A **chromosome view**. The new Chromosomes page draws a person's genome as its chromosomes, each as many times as
  they have it, with a dot wherever one of their results sits. Any chromosome can be zoomed into: an arm, a band, a
  gene, and down to a window of DNA letters of a chosen size, with the person's own variants on each copy, the amino
  acids the codons stand for, how confidently each stretch was read and what ClinVar and the GWAS Catalog record there.
  A simple view explains what is on screen in plain words; the professional view (Advanced view) adds coordinates,
  both strands, consequence classes, call quality and known pathogenic records. Each chromosome can also be shown as
  the two sister chromatids it becomes before a cell divides. The view opens from a small chromosome button beside
  genes and variants throughout Mendel, and locked sections stay hidden in it, with the same agreement to unlock them.
- Ask AI answers show **where they are in the genome**: a map of the chromosomes with the genes and variants the
  answer names, each of which opens the chromosome view at that place, and the first mention of each in the text is a
  link to it.
- An **Access** menu in the top bar shows every opt-in from any page: for each genome (Ask AI, health findings, APOE,
  polygenic scores, homozygosity), between genomes (family comparisons, the couple planner) and for couples, with what
  Ask AI cannot read for the genomes it uses. Any of them can be changed there, or all at once with Accept all; unlocking
  asks, in the menu, for the same agreement as the section's own notice.
- Ask AI's **Exploratory** mode: the AI may propose hypotheses that go beyond the published literature, reasoning from
  biology, genetics and population genetics, and tests each one on the genomes with Mendel's own statistics (exact
  binomial, Poisson and Fisher tests, chi-square, z, t and Mann-Whitney tests, correlations, a person's load of a trait's
  GWAS risk alleles against the study population, and a Benjamini-Hochberg correction). Every test draws an interactive
  chart in the answer (values on hover or focus, series that can be hidden, the data behind each chart), and the AI can
  add charts of the numbers it looked up. A burden test needs the person's polygenic scores unlocked.
- **Continue where it stopped** for Ask AI: an answer that stops before it is finished (an error, a lost connection, or
  Stop) goes on from its last completed step, with everything it found and checked so far and the rest of its budget.
  Mendel keeps a stopped question in memory (never on disk) for an hour, and goes on only while the people and unlocks
  it used are still allowed.
- The couple planner can show a few simulated example children (each one's traits, and which of each parent's two
  copies every stretch of its chromosomes came from), labelled as examples, not predictions. They appear only once
  you turn on its child simulator and confirm a notice about the two in-force US patents that claim generating
  "virtual progeny". It stays off by default; the choice is saved in `data/settings.json` and needs no restart.
- **Copy answer** under each finished Ask AI answer, on the Ask page and in the couple planner's panel: it copies the
  answer formatted, for notes, emails and documents, with its Markdown as the plain text.

### Changed

- The explorer's region page is now the chromosome view: a variant or region found by search opens there, and old
  `#/region/...` links still work.
- `MENDEL_SIMULATE=1` now turns on those example children instead of replacing the planner's exact numbers with
  Monte Carlo estimates: the planner's report, and Ask AI's couple tools, are always exact.
- Ask AI reads as a conversation: the answers come first and the question box follows the latest one, a new question
  scrolls into view, Stop sits in the answer being written, and the cursor stays at the end of the streaming text.
  What the AI checked scrolls in a box of its own that follows the newest step, instead of pushing the answer down by
  hundreds of lines at Thorough and Expert depth. A link that opens Ask AI with a question puts the cursor in the
  question box. The couple planner's panel works the same way.
- The web UI is now written in React 19 (`web/src`), so that it is easier to change and extend. It looks and works as
  before. Vite builds it into `web/dist`, which the repository carries, so running Mendel still needs only Python;
  changing the UI needs Node.js (see CONTRIBUTING.md), and CI checks that `web/dist` matches its source.
- Mendel is a [uv](https://docs.astral.sh/uv/) project: `uv.lock` pins its development tools, `uv sync` sets them up,
  and CI runs its checks with uv. Running Mendel still needs only Python; `uv run mendel serve` gives the `mendel`
  command without a virtual environment to manage.
- Every function in the Python code is annotated with types, which Astral's [ty](https://docs.astral.sh/ty/) checks
  (and ruff that none is left out), in CI too.
- The web UI is written in strict TypeScript: `npm run build` type-checks it before Vite builds it, and the Markdown
  check is `node tests/md_check.ts` (Node.js 22.18 or newer).

### Fixed

- Ask AI answers that went quiet for a while (long thinking, slow look-ups, retries) could be dropped by the browser
  mid-answer, for example with Safari's "Error in input stream": Mendel now sends a heartbeat during silences, and
  the page says the connection was lost and offers to continue instead of showing the browser's error.
- Agreeing to let Ask AI use a genome failed silently in browsers that block pop-up dialogs, such as the Claude desktop
  app's browser pane: the agreement now appears in the page, in the Access menu, instead of a browser dialog.
- The Ask AI page keeps its Stop button while an answer is streaming when the page is redrawn (for example after an
  unlock), and preselects the person shown in the header when none was chosen yet.
- An "Ask AI about this" link cut its question short at an `&` (as in a condition named "… & …") and turned a `+` into
  a space; the whole question now arrives in the question box.
- Pages opened at `localhost` or `[::1]` now move to `127.0.0.1`. The browser keeps opt-ins and settings per address,
  so unlocks made at one address were missing at the other, and Ask AI then saw sections as locked.
- Ask AI answers show Markdown the way models write it: points nest under their item by indentation, numbered lists
  keep counting across blank lines and sub-points instead of starting again at 1, bold works around a star allele
  (`**CYP2C19*2**`), and quotes, code blocks, smaller headings, rules, table column alignment and line breaks show as
  such instead of as raw symbols. `node tests/md_check.ts` checks the renderer, in CI too.

## [0.1.0] - 2026-11-04

The first public release.

### Added

- Read-only import of GRCh38 gVCFs and VCFs from whole-genome sequencing providers, with both Sequencing.com pipeline
  flavours, Manta SV and Canvas CNV files, genetic sex inferred from the data, and certified hom-ref calls from gVCF
  reference blocks.
- Per-person reports: ACMG SF v3.3 health findings and opt-in risk alleles; an ACMG 2021 Tier-3 carrier screen with
  additions for conditions common in the Middle East; a native PharmCAT-compatible pharmacogenomics caller over CPIC
  and DPWG data; evidence-graded traits; mtDNA and Y haplogroups; regional ancestry; opt-in polygenic scores; runs of
  homozygosity.
- Family analyses: relationships verified from DNA (KING-robust kinship), Mendelian consistency in trios and a map of
  the chromosome copies siblings share.
- The couple planner: exact probabilities for a future child's conditions, traits, lineages and polygenic tendencies
  for any trait, explained in plain words with interactive charts. Its Monte Carlo meiosis simulator is off by default.
- The genome explorer: conditions, genes, traits and rsIDs linked to a person's own variants.
- Ask AI (optional): questions answered by the user's own AI provider (Claude, any OpenAI-compatible API or a local
  model) through Mendel's tools, with consent enforced on the server and a cost cap per depth.
- A local web UI on 127.0.0.1 with per-person consent gates for sensitive sections, DNS-rebinding and CSRF guards.
- `mendel demo`, a synthetic demo couple for trying Mendel without anyone's genome.
- Unit tests and CI that need no genomes or reference data, a `mendel` command (`pip install -e .`), and the
  contributing guide, code of conduct, security policy and issue templates.

[Unreleased]: https://github.com/oudajosefu/mendel/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/oudajosefu/mendel/releases/tag/v0.1.0
