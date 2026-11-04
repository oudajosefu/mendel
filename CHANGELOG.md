# Changelog

All notable changes to Mendel are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and Mendel uses [semantic versioning](https://semver.org/)
(before 1.0, a minor version may change behaviour).

## [Unreleased]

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
