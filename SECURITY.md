# Security policy

Mendel handles some of the most sensitive data there is: people's genomes and, through them, their relatives'.
Security reports are very welcome.

## Reporting a vulnerability

**Please do not open a public issue.** Report it privately through GitHub instead: open the repository's
**Security** tab and choose **Report a vulnerability**
([direct link](https://github.com/oudajosefu/mendel/security/advisories/new)).

Please include:

* the Mendel version or commit, your operating system, and your Python and bcftools versions;
* the steps to reproduce, and what an attacker could do with it.

> [!CAUTION]
> Never include real genome data in a report: no VCF, gVCF, BAM or FASTQ contents, genotypes, results, names,
> screenshots of results or API keys, not even your own. Reproduce the problem with the demo genome
> (`mendel demo`) or with a few hand-written synthetic VCF records.

## What to expect

* An acknowledgement within 7 days.
* A fix and coordinated disclosure, normally within 90 days, with credit in the advisory unless you prefer
  otherwise.
* There is no bug bounty.

## Supported versions

Mendel is pre-1.0. Security fixes go into the latest release and `main` only.

## Scope

In scope: anything that could let genomes, results or keys leave the computer or reach someone who should not see
them, for example:

* the local server on `127.0.0.1`: DNS rebinding, cross-site requests, missing CSRF checks, path traversal, script
  injection through VCF fields, file names or people's names, and upload handling;
* command or argument injection into bcftools, samtools or tabix;
* Ask AI sending more than it documents (people without an AI consent, sections the viewer has not unlocked,
  names in literature searches), an API key reaching the browser, a log or another address, or a model reaching
  data outside its tools;
* the integrity of downloaded reference data;
* file permissions that let other users of the computer read `data/`.

Out of scope:

* an attacker who already controls your user account or computer;
* running Mendel where others can reach it (port forwarding, a reverse proxy, a shared server): it is built for one
  person's own computer and listens on `127.0.0.1` only;
* bugs in bcftools, htslib, Python, the browser or an AI provider themselves (report them upstream, but do tell us
  if Mendel uses them unsafely);
* what an AI provider does with data you chose to send it;
* scanner or AI-tool output without a reproduced, demonstrated impact.

Reports written with the help of AI tools are welcome when you have checked the problem yourself and include a
reproduction that works.
