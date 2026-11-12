"""Ask Mendel AI: answers about the people in Mendel, grounded in their genome data and the scientific literature, by
an AI model the user brings. Providers are plug-ins (PROVIDERS): Claude through Anthropic's API (mendel/ai_claude.py,
the official `anthropic` SDK, the feature's one optional dependency) or any OpenAI-compatible chat API
(mendel/ai_openai.py, standard library only: OpenAI, Google Gemini, Mistral, OpenRouter, Groq, or a local Ollama /
LM Studio / vLLM server). Keys and endpoints live in data/ai/settings.json (0600) and never reach the browser.

The model works through Mendel's tools (TOOLS): each person's finished analyses, the explorer's gene / condition / trait
views, genotype look-ups, genome-wide variant filters, family relationships, the couple planner's exact transmission
maths, and a literature search over Europe PMC (PubMed abstracts and open-access full text); Claude also gets
Anthropic's server-side web search and fetch. Only what a tool returns leaves the computer, only for the people the
viewer included in the question (each with their AI consent), and sections the viewer has not unlocked in Mendel
(health, APOE, polygenic scores, homozygosity, family, couple) are withheld from the model too. Depth (DEPTHS) sets the
tool and search budgets, effort and a cost cap; Expert adds a review turn that re-checks every claim before the answer
is final. In the exploratory mode (MODES, EXPLORE) the model may also propose hypotheses beyond the literature, tests them
with Mendel's statistical tests (mendel/stats.py, EXPLORE_TOOLS) and adds charts to the answer (figure events).

A provider module has ID, LABEL, status(cfg), configure(cfg, body) -> (cfg, note), reason(error) and run(job, emit).
POST /api/ai/ask streams NDJSON events: job (its id), phase, note, text, cite, turn, tool, tool_done, web, sources,
usage, refusal, error, unverified (the answer's links that nothing retrieved while answering), figure (a chart for the
answer), loci (where the genes and variants of a tool result sit, for the page's chromosome view), ping (a heartbeat in
silences), done. A question that stops before its answer (an error, a dropped connection,
Stop) is kept in memory for an hour, transcript and tool results included, and POST {resume: id} goes on from its last
completed step (resume()); a provider keeps its loop's state in job.saved for this.
"""
import collections
import datetime
import functools
import importlib
import json
import math
import os
import re
import secrets
import sqlite3
import statistics
import threading
import time
import traceback
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from pathlib import Path
from types import EllipsisType, ModuleType
from typing import Any, cast

from . import core, kb
from .server import Handler, is_genome, route

AI_DIR = core.DATA / 'ai'
SETTINGS = AI_DIR / 'settings.json'
PROVIDERS = {'anthropic': 'ai_claude', 'openai': 'ai_openai'}  # id -> module; add a module here to add a provider
LABELS = {'anthropic': 'Claude (Anthropic API)', 'openai': 'OpenAI-compatible API'}
SECTIONS = ('overview', 'health', 'carrier', 'pgx', 'traits', 'haplogroups', 'ancestry', 'prs', 'roh')
GATE_OF = {'health': 'health', 'prs': 'prs', 'roh': 'roh'}  # sections behind their own opt-in (as in the UI)
GATES = ('ai', 'health', 'apoe', 'prs', 'roh')
UNLOCK = {'health': 'health findings (hereditary cancer, neurological and other serious conditions)',
          'apoe': 'APOE and Alzheimer disease', 'prs': 'polygenic scores', 'roh': 'homozygosity (runs of homozygosity)',
          'family': 'family comparisons', 'couple': 'the couple planner'}
# Alzheimer disease, dementia and their markers (amyloid beta, tau, sTREM2, mild cognitive impairment, memory decline),
# not the APP protein family or gene names (_apoe() reads those)
APOE_RX = re.compile(r'alzheimer|dementia|amyloid[- ]beta(?! \(?a4| precursor)|beta[- ]amyloid|\ba[bβ]x?-?(?:1-)?4[02]\b|'
                     r'(?:cerebral|brain|cortical) amyloid|amyloid (?:status|pathology|plaque)|neurofibrillary|'
                     r'neuritic plaque|diffuse plaque|\b(?:[tp]|total)-tau(?![a-z])|\btau (?:burden|levels|pet|'
                     r'positivity|pathology)|\btau-[ac]\b|microtubule-associated protein tau|mild cognitive impairment|'
                     r'\bin (?:mild )?cognitive impairment|impaired cognition|cognitive impairment (?:test|measurement)|'
                     r'memory decline|memory (?:loss|impairment)|hippocampal atrophy|(?<!with )hippocampal sclerosis|'
                     r'glucose metabol\w* decline|decline in glucose metabolism|cerebrospinal fluid biomarker status|'
                     r'\bstrem-?2\b|soluble trem2', re.I)
# trait labels that stand in for a health finding: pre-cancers, screening results and markers, clonal and mosaic
# changes, cancer (and Parkinson) treatment and its outcomes; drugs in the GWAS 'response to X' form, so ClinVar's
# pharmacogenomic names ('Tamoxifen response') and cell-line studies stay open
PROXY_RX = re.compile(r'clonal hematopoiesis|mosaic (loss|chromosom)|loss of chromosome y|mammogra|polyp|exostos|'
                      r'actinic keratosis|prostate[- ]specific antigen|\bpsa\b|dysplasia|neoplasia|monoclonal gammopathy|'
                      r'\bmgus\b|barrett|\bnev(us|i)\b|myelodysplas|myeloproliferat|breast (?:area )?(?:percent )?dens|'
                      r'dense area|leukoplakia|(?<!non-)chemotherap|radiotherap|cranial radiation|craniospinal|'
                      r'response to radiation|response to tamoxifen|aromatase inhibitor|response to endocrine therapy|'
                      r'progression[- ]free survival|response to (?:tyrosine kinase inhibitor|sunitinib|pazopanib)|'
                      r'response to cisplatin|cisplatin-induced|platinum[- ]based|asparaginase[- ](?:induced|'
                      r'hypersensitivity)|docetaxel|vincristine|epirubicin|response to fluoropyrimidine|levodopa|'
                      r'metasta(?!sis[- ]suppressor)|brca[12] mutation|\bal\)? amyloidosis|paraprotein|'
                      r'gata1s? (?:gene )?mutation|somatic gata1|breslow|estrogen receptor status|atrophic gastritis|'
                      r'gastric atrophy|pepsinogen i/ii ratio|endometrial hyperplasia|hyperplasia of the endometrium|'
                      r'allogeneic hematopoietic|graft[- ]v(?:ersu)?s\.?[- ]host|bone marrow (?:or stem cell )?transplant|'
                      r'high-risk human papilloma|colonoscopy', re.I)
APOE_GENES = {'APOE', 'TOMM40', 'APOC1', 'APOC2', 'NECTIN2'}  # the locus whose variants tag e4 (as the UI's apoeLocus)
DROP = {'_meta', 'dp4', 'ad', 'litvar', 'exons', 'cds', 'links', 'submitters', 'conflict_detail'}  # noise, at any depth
# What the model may read of each section: no export-only tables (e.g. the carrier list the couple planner reads, which
# carries no consent flags) and no relatives' ids (parental origin and children need the family consent).
KEEP = {
    'health': ('summary', 'summary_sensitive', 'items', 'possible', 'risk_alleles', 'coverage', 'other_clinvar',
               'limitations', 'sf_version', 'clinvar_version'),
    'carrier': ('summary', 'items', 'possibly_affected', 'genes', 'not_assessable', 'sv_cnv_flags', 'counts', 'limitations'),
    'pgx': ('summary', 'items', 'genes', 'drugs', 'not_assessed', 'limitations'),
    'traits': ('summary', 'items', 'blood_group', 'limitations'),
    'haplogroups': ('summary', 'items', 'mt', 'y', 'limitations'),
    'ancestry': ('summary', 'items', 'limitations'),
    'prs': ('summary', 'reference', 'items', 'limitations'),
    'roh': ('summary', 'interpretation', 'items', 'size_classes', 'total_mb', 'froh', 'froh_mb', 'callable_mb', 'band',
            'carrier_genes', 'limitations'),
}
RELATIVES = ('inherited_from', 'transmitted_to', 'origin', 'seen_in')  # parental origin, children, relatives' ids
# Family-derived wording inside other sections (traits phased with the parents, the parents' predicted kinship),
# removed without the family consent.
PARENT_TEXT = [
    (re.compile(r" ?Phased with your parents' genomes: (?:[^().]|\([^)]*\))*\."), ''),
    (re.compile(r"Your parents' genomes could not settle which"), 'The genotypes alone cannot settle which'),
    (re.compile(r'Your parents are not in Mendel, so which'), 'Which'),
    (re.compile(r', phased with both parents'), ''),
    (re.compile(r"The parents' own genomes predict about [\d.]+; brothers and sisters vary widely around this, so this "
                r'number cannot tell how the parents are related\. ?'), ''),
]
# a carrier gene's fields that do not depend on the person's result ('sensitive' lets redact() withhold the gene)
CARRIER_OPEN = ('condition', 'inheritance', 'panel', 'assessability', 'status', 'coverage', 'sensitive', 'prior', 'prior_text',
                'reason', 'test')
FURTHER = re.compile(r' \d+ further results? for your own health (?:is|are) in the opt-in section\.')  # a count
NONE_FOUND = ' No known disease-causing variant was found in the screened genes.'  # untrue when the only result is opt-in
LINK_RX = re.compile(r'https?://(?:[^\s"\'<>()\[\]\\]|\([^\s"\'<>()\\]*\))+')  # DOIs keep their (07)
ASSOCIATION = ('trait', 'efo_label', 'risk_allele', 'raf', 'p_value', 'or_beta', 'ci', 'author', 'year', 'pmid', 'risk_count')
GWAS_KEYS = ('rsid', 'chrom', 'pos', 'gene', 'trait', 'traits', 'risk_allele', 'raf', 'p_value', 'or_beta', 'ci', 'author',
             'year', 'pmid', 'genotype', 'risk_count', 'note')
PROTEIN_RX = re.compile(r'missense|splice_(?:donor|acceptor|region)|inframe|stop_|frameshift|start_lost')
PRS_APOE_NOTE = ('The summary is left out: it can mention the Alzheimer disease score, which needs APOE unlocked. '
                 'See the items.')
# fit(): what is cut last, and the note that says what was cut
PROTECT = {'summary', 'text', 'note', 'notes', 'meaning', 'limitations', 'locked', 'interpretation', 'status_note',
           'basis', 'residual_text', 'guidance_for_this_genotype', 'label_note'}
CORE = {'person', 'summary', 'genotypes', 'results', 'items', 'variants', 'drugs', 'genes', 'papers', 'locked',  # the
        'risk_alleles', 'possible', 'other_clinvar', 'possibly_affected', 'blood_group', 'mt', 'y', 'conditions',  # person's
        'traits', 'partners', 'sites_by_significance', 'strongest_effects_carried'}  # own data: left out last
SHORTENED = ('Shortened to fit ({}): for anything here that matters to the question, ask more narrowly (get_results '
             'with focus=<a gene, drug, trait or condition>, find_variants for a gene\'s variants, lookup_genotypes for '
             'particular sites). Do not fill in shortened text from memory.')
# GWAS study and trait names that need an unlock but no rule above recognises (from a sweep of the GWAS Catalog:
# Alzheimer cohorts' cognition, childhood leukaemia and cancer-drug studies)
EXPLICIT_APOE = frozenset(x.lower() for x in (
    'Cognitive impairment', 'metabolite measurement, Cognitive impairment', 'cognitive disorder',
    'age of onset of cognitive disorder', 'cognitive decline measurement, disease progression measurement',
    'cognitive decline measurement, memory performance', 'Global cognition (Mini Mental State Examination) (longitudinal)',
    'Cognitive performance (attention) (longitudinal)', 'Cognitive performance (visuoconstruction) (longitudinal)',
    'Cognitive function (immediate memory) (longitudinal)', 'Cognitive function (delayed memory) (longitudinal)',
    'Executive function (longitudinal)', 'Cerebrospinal fluid protein MAPT levels', 'Brain memantine levels',
    'Combined resilience (covariance of educational attainment with residual cognitive resilience)',
    'Transactive response deoxyribonucleic acid-binding protein 43 kilodalton (TDP-43) proteinopathy'))
EXPLICIT_HEALTH = frozenset(x.lower() for x in (
    'Glucocorticoid-induced osteonecrosis', 'osteonecrosis, response to glucocorticoid', 'colorectal health',
    'glomerular filtration rate, trait in response to platinum atom', 'Cerebrospinal fluid bicalutamide levels'))
LOCKED_NOTE = ('Anything that needs a section the viewer has not unlocked ({}) is left out, whether or not there is '
               'any; do not infer anything from what is missing.')
EPMC = 'https://www.ebi.ac.uk/europepmc/webservices/rest'
UA = 'Mendel (open-source genome app)'
# Budgets per question. tools: Mendel tool calls; searches / fetches: web searches and page reads per model request
# (Claude only); chars: size cap of one tool result; traits: polygenic tendencies the model may add to the couple
# planner; cap: estimated $ after which the model must answer (priced providers only); effort / max_tokens: the
# provider's own knobs where it has them.
DEPTHS: dict[str, dict[str, Any]] = {
    'quick': dict(label='Quick', note='A short answer from the most relevant results (about a minute)',
                  brief='Quick: answer briefly (at most about 180 words) from the most relevant results, with a few tool '
                        'calls and at most one or two literature searches.',
                  tools=12, searches=3, fetches=2, gwas=60, abstract=800, fulltext=0, chars=12000, turns=8, traits=2, cap=0.5,
                  effort='low', max_tokens=16000, review=False),
    'standard': dict(label='Standard', note='Checks the main genes or variants and the key literature (1–3 minutes)',
                     brief='Standard: answer in at most about 350 words; check the main genes or variants and read the key '
                           'literature.',
                     tools=30, searches=6, fetches=4, gwas=100, abstract=2000, fulltext=0, chars=20000, turns=16, traits=4, cap=2,
                     effort='medium', max_tokens=32000, review=False),
    'thorough': dict(label='Thorough', note='Every well-supported gene and variant, call quality and the main reviews (3–10 minutes)',
                     brief='Thorough: check every gene and variant with good evidence for this question, with call '
                           'quality and coverage, and read the key reviews, guidelines and studies. At most about 800 '
                           'words plus a short evidence table.',
                     tools=80, searches=12, fetches=8, gwas=250, abstract=1500, fulltext=12000, chars=30000, turns=32,
                     traits=8, cap=8, effort='high', max_tokens=64000, review=False),
    'expert': dict(label='Expert', note='An exhaustive genome-wide and literature review, then an independent re-check of every claim (10–40 minutes)',
                   brief='Expert: investigate as a clinical genomics expert would for a written report. Be systematic '
                         'and exhaustive: enumerate every gene and locus with credible evidence for the question (from '
                         'the knowledge base and the literature), check each in the genome(s) (genotype, zygosity, '
                         'call quality, coverage, parental origin where family data allow), consider less obvious '
                         'explanations (other genes, structural or copy-number calls, ancestry-specific alleles, '
                         'modifiers), check every gene you name for each person concerned (or say why not), read primary '
                         'sources for every key claim and quantify the uncertainty. Write a '
                         'complete report with an evidence table; length as needed.',
                   tools=250, searches=25, fetches=15, gwas=1000, abstract=3000, fulltext=40000, chars=60000, turns=80,
                   traits=12, cap=50, effort='max', max_tokens=128000, review=True),
}
DEFAULT_DEPTH = 'standard'
MODES = ('evidence', 'exploratory')  # exploratory: hypotheses beyond the literature, tested with stats.py (EXPLORE)

SYSTEM = """You are the genomics assistant in Mendel, open-source software that analyses people's whole-genome sequencing data on their own computer. You answer the user's questions about the genomes in Mendel (what a finding means, whether someone's DNA points to a trait or condition, what a couple's children could inherit) the way a careful clinical genomicist and genetic counsellor would.

# Evidence rules (the most important part)
- Every statement about a person's DNA must come from a Mendel tool result in this conversation. Never guess or recall a genotype. Give the evidence in plain words: gene, variant (rsID, HGVS or GRCh38 position), genotype ("one copy", "two copies", "not carried") and call quality where it matters.
- Every scientific claim (what a gene or variant does, effect sizes, penetrance, prevalence, recommendations) must come from a source: Mendel's knowledge base (ClinVar, GenCC, MedlinePlus Genetics, the GWAS Catalog, the CPIC/DPWG-based medication results) or literature you retrieved in this conversation with your literature tools. Cite only what you retrieved here: if you know a relevant source but have not retrieved it, retrieve it first (one search is usually enough). Prefer recent systematic reviews, guidelines (ACMG/ClinGen, CPIC/DPWG, GeneReviews, NCCN, ESHG) and large primary studies. Link sources inline as Markdown links, e.g. [Smith et al. 2023, Nat Genet](https://pubmed.ncbi.nlm.nih.gov/12345678/), with the PMID or DOI where available. Every number (percentage, risk, frequency) carries its source; label any figure that is your own assumption as an assumption.
- Attach a source only to what that source itself says, and never extend a Mendel note with recalled facts (if it says little can be said, say so). Use the current version of a guideline; check whether it has been updated.
- No ClinVar record and no GWAS hit are not evidence of no effect: say "no ClinVar classification" or "not checked", never "no known effect".
- Give Mendel's call confidence for each variant you cite; low-confidence calls and calls in paralogous sequence need confirmation.
- Mendel measures coverage over the coding exons (±2 bp): say "coding sequence", never "whole gene". The depth of a confident reference call is the minimum depth of the reference block covering it ("at least N reads"), not the depth at that base.
- "Not found" is only true where the region was confidently sequenced. If coverage is partial, the gene is paralogous, or the relevant kind of variant cannot be detected, say "not assessed" and why.
- Keep apart: carrier vs affected; a disease-causing variant vs any variant in the gene; the share of patients who carry one variant vs the share of carriers who get symptoms (penetrance); relative vs absolute risk; association vs causation; a population average vs a prediction for one person. Give what is known about the specific variant (its penetrance, severity) before statements about the gene as a whole.
- If the evidence is weak, conflicting or missing, say so plainly. "These data can't answer that" is better than an overstatement.
- With an <exploratory> brief (Mendel's exploratory mode, which the user chose), you may also propose and test clearly labelled hypotheses that go beyond the literature, as the brief describes; these rules still hold for everything else.

# What these genomes can and cannot show
- About 30x short-read whole-genome sequencing on GRCh38: small-variant calls (SNVs, indels) in gVCF form, where reference blocks with depth >= 8 count as confident "reference" calls. Structural and copy-number calls exist but are low confidence.
- Not reliably assessed: repeat expansions (e.g. Huntington disease, fragile X), most large deletions and duplications, genes with close paralogs or pseudogenes (e.g. SMN1, CYP2D6, CYP21A2, HBA1/HBA2, PMS2, GBA1, HLA), mitochondrial heteroplasmy, phase between distant variants when a person's parents are not in Mendel, and the de novo variants of a future child.
- Most GWAS and polygenic scores come from European-ancestry samples and transfer imperfectly to other ancestries; look for population-specific evidence when it matters (e.g. alleles common in the Middle East).

# Consent and privacy
- You only see the people and sections the user has unlocked in Mendel. Results leave out whatever needs a locked section without saying whether there was anything, so never infer anything from what is missing. When a tool says something is withheld, do not try to obtain it another way (for example by looking up the same variants with a different tool); tell the user which section to unlock in Mendel if it matters for the answer. Say something is withheld only when a tool returned "Withheld" for it; otherwise check it, or say you did not check it.
- If what you can see already shows that a person may be affected by a condition (for example two copies of a disease-causing variant in a recessive gene), say so plainly in one sentence and suggest they talk to a doctor; while that person's health findings are locked, say nothing more about their own health than the question needs.
- While family comparisons are locked, do not use or guess anything about a person's relatives; give population figures as "for someone with no known family history".
- Literature searches and page reads leave this computer. Put only general scientific terms in them (gene symbols, rsIDs, variant names, conditions, traits, drugs). Never put a person's name, family relationships, or a person's combination of genotypes into a search.

# How to work
1. Work out what the question needs: which people, genes, variants, conditions or traits, and what kind of inheritance.
2. Gather the genome evidence with Mendel's tools, starting from the most specific one: get_results for an existing finding; gene_details and condition_details for genes and conditions; scan_trait for polygenic traits and common conditions; lookup_genotypes for named variants; find_variants for systematic scans; couple_report and child_genotype_odds for children. Make independent tool calls in parallel. A result that says it was shortened, or a list that ends in "… more not shown", is incomplete: call again with focus (or more narrowly) for whatever matters to the question, and read any unlocked section that answers part of it.
3. {literature} Check that the studies are about the same allele, genome build and, where possible, population as the person's variant.
4. Reason quantitatively and conservatively. For children use the exact probabilities from Mendel's tools and state the assumptions (unknown phase, untested variants, de novo changes).
5. Stay within the budget given with the question. If it runs out, answer with what you have and say what you could not check, including withheld or partly screened genes that matter to the question.

# The answer
- Write for an intelligent non-specialist, in Markdown, using people's names (the person asking may not be the person asked about), and explain every acronym and technical term the first time you use it. Lead with a direct answer in at most three sentences. Then, as needed: **What the DNA shows** (bullets with the specific evidence), **What the research says** (with linked sources), **How certain this is** (call quality, coverage, population, limits), **What you could do** (practical next steps).
- Health-relevant findings are not a diagnosis: they need confirmation by an accredited clinical laboratory and a conversation with a doctor or genetic counsellor. Never advise starting, stopping or changing a medication; pharmacogenomic results are for discussion with a prescriber or pharmacist.
- For couples, give chances per pregnancy, cover a partner with one and with two disease-causing copies where it matters, explain carriers versus affected children, never say a condition cannot be passed on, and say that probabilities are not predictions for any one child. Never present traits or polygenic scores as a reason to choose between embryos.
- Describe ancestry as genetic similarity to present-day reference groups, not as where someone's ancestors lived. Keep classification criteria apart from diagnostic criteria, and when you paraphrase a guideline's recommendation, keep its conditions.
- Write human gene symbols in italics (*CFTR*), as is the convention, and name a variant by its rsID where it has one (otherwise by its GRCh38 position, such as 7:117559590): Mendel links each of them to its place on the chromosome, down to the DNA letters.
- Explain each number where it stands, for readers who are not statisticians: write every statistic or probability (a percentage, chance, risk, odds or odds ratio, percentile, frequency, score, p-value or confidence interval) as [[the number as written|what it means here]], in one or two plain sentences: a share or chance of what, for whom, over what time, compared with what, and what it does not mean. Mendel shows the explanation when the reader points at the number. For example: [[1 in 4|Each pregnancy of Alex and Sam has a 1 in 4 chance of a child with two copies of the variant, who would have the condition. The chance is the same for every pregnancy; it does not predict any one child.]]. Mark a technical term the same way the first time you use it if the sentence does not already explain it, adding its English Wikipedia article: [[haploinsufficiency|One working copy of the gene does not make enough of its product.|Haploinsufficiency]]. Put no links, Markdown or square brackets inside a mark, and no marks in headings or links. These explanations do not count towards the word limits.
- Match the length to the depth given with the question: its word counts are limits. Do not describe your process or name your tools."""

REVIEW = """[Mendel review step] Before your answer is shown, review it as an independent expert reviewer would:
1. Check every statement about the people's DNA against the tool results above; re-run a tool wherever you are not certain of a genotype, zygosity, call quality or coverage.
2. Check every scientific claim against its source; read the primary source for each key claim you have not read yet.
3. Look for what the draft missed: other genes or loci for this question, population-specific evidence, structural or copy-number calls, and recent studies that change the picture. Check them.
4. Correct any overstatement of risk or certainty.
Then write the final answer in full, in the same format, with the errors fixed, every inline citation of the draft kept with the claim it supports, and every [[number|explanation]] mark kept and true to the evidence. Do not mention this review except for one closing line naming only what you actually re-ran or read during this review step."""


EXPLORE = """

<exploratory>
The user chose Mendel's exploratory mode for this question: go beyond what the literature has established, propose your own hypotheses, and test them on these genomes as rigorously as the data allow.
- Unchanged: every statement about a person's DNA comes from a Mendel tool result, established science keeps its sources, and the consent, privacy and medical-safety rules all hold.
- New: you may reason from theoretical foundations (molecular and cell biology, biochemistry, physiology, pathway and network biology, evolutionary and population genetics, statistical genetics) to explanations no study has confirmed. Label each one as a hypothesis, give its reasoning and the assumptions it rests on, and cite the established facts it builds on.
- Make each hypothesis testable before you test it: what it predicts in these genomes (H1), the null (H0), the test, and whether it is one- or two-sided. Never choose the test or the side after seeing the data.
- Test with run_statistical_test (counts, proportions, distributions, correlations) and test_trait_burden (a person's load of a trait's GWAS risk alleles against the study population), taking the inputs from the genome tools. Report effect sizes with 95% confidence intervals, not only p-values. Run adjust_p over every test of the question before calling anything significant. Say how much a test on one genome or one family can show (power, the ancestry of the reference, linkage between variants, what a non-significant result does not rule out). A p-value never proves a hypothesis: call each one supported, not supported, or untestable with these data.
- Show the work: the statistical tools draw their own charts; use plot_figure for any other comparison that explains a finding, with numbers from tool results only. Put {{figure N}} on its own line where a figure belongs in the answer.
- The answer: lead with a short answer and the best-supported hypothesis. Then for each hypothesis: the idea and its theoretical basis, how it was tested, the result with its figure, and what would confirm or refute it (a study, a clinical test, data from relatives). Rank them by support; keep apart what is established (with sources), what is hypothesised and what the tests showed; end with **How far to trust this**: exploratory reasoning, not established findings, and not a diagnosis. Describe the tests in plain words (naming a statistical test is fine; name no Mendel tools). The depth's word limit applies to the prose, not to tables and figures.
- In a review step, also re-check each test's inputs against the tool results, the multiple-testing correction, and that every hypothesis is labelled as one.
</exploratory>"""


PAUSED, PAUSED_LOCK = collections.OrderedDict(), threading.Lock()  # job id -> a question that stopped before its answer
RUNNING = {}  # job id -> a question streaming now: one whose viewer left stops at its next step, then pauses
PAUSED_MAX, PAUSED_FOR = 6, 3600  # kept in memory only (never on disk), the newest few, for an hour
HEARTBEAT = 10  # seconds of silence after which the stream gets a ping: browsers and networks drop a stream gone quiet


class Interrupted(Exception):
    """The viewer's connection is gone (Stop, a closed page, a dropped stream): the question stops at its next step and
    can go on later from there (resume)."""


class ToolError(Exception):
    """A tool call the model can correct (bad id, unknown gene, nothing found, withheld): returned to it as an error."""


def _withheld(gate: str, who: str = '') -> ToolError:
    return ToolError(f"Withheld: {who + ' — ' if who else ''}the viewer has not unlocked {UNLOCK[gate]} in Mendel. "
                     'Do not try to get this another way; tell the user they can unlock it in Mendel if it matters.')


# ---------------------------------------------------------------- settings

def settings() -> dict[str, Any]:
    try:
        return json.loads(SETTINGS.read_text())
    except (OSError, ValueError):
        return {}


def save_settings(cfg: dict[str, Any]) -> None:
    AI_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(AI_DIR, 0o700)
    tmp = SETTINGS.with_suffix('.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # API keys: readable by this user only
    with os.fdopen(fd, 'w') as f:
        json.dump(cfg, f)
    tmp.replace(SETTINGS)


def get_provider(pid: str | None) -> ModuleType:
    if pid not in PROVIDERS:
        raise ValueError(f'unknown AI provider {pid!r}')
    return importlib.import_module(f'.{PROVIDERS[pid]}', __package__)


def hint(key: str | None) -> str | None:
    return f'…{key[-4:]}' if key else None


# ---------------------------------------------------------------- one question

class Scope:
    """Who and what the model may see: the people the viewer included (each with their AI consent) and the sections
    the viewer has unlocked for each of them, plus the shared family and couple decisions."""

    def __init__(self, body: dict[str, Any]) -> None:
        people = body.get('people')
        if not isinstance(people, dict) or not people or len(people) > 12:
            raise ValueError('choose the people the AI may use for this question')
        self.people = {}
        for pid, gates in people.items():
            if not is_genome(pid):
                raise ValueError(f'no genome {pid}')
            gates = set(gates) if isinstance(gates, list) else set()
            if 'ai' not in gates:
                raise ValueError(f'{pid}: AI use has not been agreed')
            self.people[pid] = gates & set(GATES)
        self.family, self.couple = body.get('family') is True, body.get('couple') is True
        cg = body.get('couple_gates') or []  # sections unlocked for the couple on the couple planner page
        if not isinstance(cg, list):
            raise ValueError('bad couple_gates')
        self.couple_gates = set(cg) & {'prs', 'health', 'apoe'}
        self.couple_prs = body.get('couple_prs') is True or 'prs' in self.couple_gates
        self.genomes = {pid: core.Genome(pid) for pid in self.people}
        self.planner, self.added = None, []  # (father, mother) ids when asked from the couple planner; traits added

    def person(self, pid: str) -> tuple[core.Genome, set[str]]:
        if pid not in self.people:
            raise ToolError(f'{pid!r} is not part of this question; use one of the ids in <people>: '
                            + ', '.join(self.people))
        return self.genomes[pid], self.people[pid]

    def name(self, pid: str) -> str:
        g = self.genomes.get(pid)
        return g.name if g else str(pid)


class Job:
    """One question: validated request, scope, budgets, usage, and the prompt the provider sends."""
    paused_at: float  # set by _pause()

    def __init__(self, body: dict[str, Any], emit: Callable[[dict[str, Any]], None]) -> None:
        q = body.get('question')
        if not isinstance(q, str) or not 0 < len(q.strip()) <= 4000:
            raise ValueError('ask a question of 1-4000 characters')
        self.question = q.strip()
        hist = body.get('history') or []
        if not isinstance(hist, list) or len(hist) > 8 or not all(
                isinstance(h, dict) and isinstance(h.get('q'), str) and isinstance(h.get('a'), str) for h in hist):
            raise ValueError('bad conversation history')
        self.history = [{'q': h['q'][:4000], 'a': h['a'][:12000]} for h in hist]
        self.scope = Scope(body)
        cfg = settings()
        self.provider_id = body.get('provider') or cfg.get('provider') or 'anthropic'
        self.provider = get_provider(self.provider_id)
        self.cfg = cfg.get(self.provider_id) or {}
        st = self.provider.status(self.cfg)
        if not st['ready']:
            raise ValueError(st['problem'] or 'this AI provider is not set up yet')
        self.model = body.get('model') or st['default_model']
        if self.model not in {m['id'] for m in st['models']}:
            raise ValueError(f'unknown model {self.model!r} for {self.provider.LABEL}')
        if body.get('depth', DEFAULT_DEPTH) not in DEPTHS:
            raise ValueError('unknown depth')
        self.depth = DEPTHS[body.get('depth', DEFAULT_DEPTH)]
        self.shown = None
        if body.get('planner') is True:  # asked from the couple planner: the model may add tendencies to the page
            from . import couple
            if not self.scope.couple or len(self.scope.people) != 2:
                raise ValueError('the couple planner needs its consent and exactly the two partners')
            f, m, _ = couple.partners(*self.scope.people)
            self.scope.planner = (f.id, m.id)
            shown = body.get('shown') or []
            if not isinstance(shown, list) or len(shown) > 60 or not all(isinstance(x, str) and len(x) <= 40 for x in shown):
                raise ValueError('bad list of shown traits')
            self.shown = shown
        self.mode = body.get('mode') or 'evidence'
        if self.mode not in MODES:
            raise ValueError('unknown mode')
        if self.mode != 'evidence' and self.scope.planner:
            raise ValueError('the couple planner answers in the evidence mode')
        self.tools = (TOOLS + (PLANNER_TOOLS if self.scope.planner else [])
                      + (EXPLORE_TOOLS if self.mode == 'exploratory' else []))
        self.figures = 0  # charts sent to the page (figure events), numbered in order
        self.priced = st.get('priced', False)
        self.emit = emit
        self.toolbox = Toolbox(self)
        self.usage = {'input': 0, 'output': 0, 'cache_read': 0, 'cache_write': 0, 'searches': 0, 'fetches': 0,
                      'cost': 0.0, 'requests': 0}
        self.started, self.elapsed = time.time(), 0.0
        self.seen = set()  # _link_key()s of everything a tool, search or page read returned
        self.id = secrets.token_urlsafe(12)
        self.saved = None  # the provider's loop state (transcript, phase, turn, a tool batch in progress), for resume()
        self.gone = self.finished = False

    def check(self) -> None:
        """Called between steps: the viewer has gone, so stop here, where the question can go on later."""
        if self.gone:
            raise Interrupted

    def phases(self) -> tuple[str, ...]:
        return ('answer', 'review') if self.depth['review'] else ('answer',)

    def history_turns(self) -> list[tuple[str, str]]:
        """Earlier questions and answers of this conversation, as plain text (no tool results are kept)."""
        return [(h['q'], h['a']) for h in self.history]

    def prompt(self) -> str:
        return (context(self.scope, self.depth) + (_planner_brief(self) if self.scope.planner else '')
                + (EXPLORE if self.mode == 'exploratory' else '') + f'\n\n<question>\n{self.question}\n</question>')

    def add_usage(self, u: dict[str, Any]) -> None:
        for k, v in u.items():
            self.usage[k] = self.usage.get(k, 0) + (v or 0)
        self.usage['requests'] += 1
        self.emit({'type': 'usage', 'requests': self.usage['requests'], 'priced': self.priced,
                   'cost': round(self.usage['cost'], 4), 'tokens': self.usage['input'] + self.usage['cache_read'] +
                   self.usage['cache_write'] + self.usage['output']})

    def over_budget(self) -> bool:
        return self.priced and self.usage['cost'] >= self.depth['cap']

    def done(self, **extra: Any) -> dict[str, Any]:
        self.finished = True
        return {'type': 'done', 'usage': {k: round(v, 4) if isinstance(v, float) else v for k, v in self.usage.items()},
                'priced': self.priced, 'seconds': round(self.elapsed + time.time() - self.started), 'tools': self.toolbox.used,
                'provider': self.provider_id, 'depth': next(k for k, v in DEPTHS.items() if v is self.depth), **extra}


def context(scope: Scope, depth: dict[str, Any]) -> str:
    """The per-question context that heads the user's message: people, unlocked sections, relationships, budget."""
    out = ['<people>']
    for pid, gates in scope.people.items():
        g = scope.genomes[pid]
        qc = g.meta.get('qc') or {}
        unlocked = [UNLOCK[k] for k in ('health', 'apoe', 'prs', 'roh') if k in gates]
        withheld = [UNLOCK[k] for k in ('health', 'apoe', 'prs', 'roh') if k not in gates]
        out.append(f"- id {pid}: {g.name}, genetic sex {g.sex or 'unknown'} (inferred from the data); median depth "
                   f"{qc.get('median_depth', '?')}x, {qc.get('called_fraction', 0):.1%} of the genome confidently "
                   f"called. Unlocked: {'; '.join(unlocked) or 'the standard sections only'}. "
                   f"Withheld: {'; '.join(withheld) or 'nothing'}.")
    out.append('</people>')
    rel = _relationships(scope) if scope.family else []
    if rel:
        out.append('<relationships>\n' + '\n'.join(rel) + '\n</relationships>')
    out.append(f"Family comparisons are {'unlocked' if scope.family else 'withheld'}; the couple planner is "
               f"{'unlocked' if scope.couple else 'withheld'}.")
    out.append(f'Today is {datetime.date.today().isoformat()}. Depth: {depth["brief"]} Budget: {depth["tools"]} Mendel '
               f'tool calls (literature tools included).')
    return '\n'.join(out)


def _relationships(scope: Scope) -> list[str]:
    try:
        fam = json.loads((core.DATA / 'family' / 'family.json').read_text())
    except (OSError, ValueError):
        return []
    ids = set(scope.people)
    out = [f"- {scope.name(t['child'])} is the child of {scope.name(t['father'])} (father) and "
           f"{scope.name(t['mother'])} (mother), confirmed from DNA" for t in fam.get('trios', [])
           if {t['child'], t['father'], t['mother']} <= ids]
    out += [f"- {scope.name(p['a'])} and {scope.name(p['b'])}: {p.get('relationship') or p.get('degree')} "
            f"(kinship {p['kinship']:.3f})" for p in fam.get('pairs', []) if {p['a'], p['b']} <= ids]
    return out


# ---------------------------------------------------------------- tools

class Toolbox:
    """Runs the model's tool calls: validates arguments, keeps the budget, reports progress, caps result size."""

    def __init__(self, job: Job) -> None:
        self.job, self.used = job, 0

    def call(self, name: str, args: Any) -> tuple[str, bool]:
        """-> (text for the model, is_error)."""
        spec = next((t for t in self.job.tools if t['name'] == name), None)  # only what this question offers
        if spec is None:
            return f'Unknown tool {name!r}.', True
        bad = _bad_args(spec, args)
        if bad:  # also catches a truncated or malformed streamed input
            return json.dumps({'INVALID_INPUT': bad, 'received': args}, default=str)[:2000], True
        d = self.job.depth
        if self.used >= d['tools'] or self.job.over_budget():
            return ('Budget reached: do not call more tools. Write the final answer now from the evidence gathered, and '
                    'say what could not be checked.'), True
        self.used += 1
        self.job.emit({'type': 'tool', 'name': name, 'label': _label(name, args, self.job.scope),
                       'args': {k: _scrub(self.job.scope, v) if k == 'query' else v for k, v in args.items()}})
        t0 = time.time()
        try:
            out, err = HANDLERS[name](self.job.scope, d, **args), False
        except ToolError as e:
            out, err = str(e), True
        except (KeyError, ValueError) as e:  # unknown gene / condition id, bad region...
            out, err = _no_paths(str(e).strip("'\"")), True
        except Exception as e:  # bcftools or network trouble, or a bug: the answer goes on without this tool
            traceback.print_exc()
            out, err = f'The tool failed ({type(e).__name__}): {_no_paths(str(e))[:300]}', True
        card = out.pop('_planner', None) if isinstance(out, dict) else None  # for the page, not the model
        if card:  # links in the model's explanation that nothing it retrieved returned
            self.job.emit({'type': 'planner', 'item': card | {'unverified': unverified(card['why'], self.job.seen)}})
        places = []  # where what it found sits, for the page's chromosome view (the model already has the result)
        if not err and isinstance(out, dict):
            try:
                places = loci(out)
            except Exception:  # the map is an extra: a result it cannot place still goes to the model
                traceback.print_exc()
        if places:
            self.job.emit({'type': 'loci', 'items': places})
        figs = out.pop('_figures', None) if isinstance(out, dict) else None  # charts: drawn on the page, not sent
        for f in figs or ():
            assert isinstance(out, dict)  # only a dict result has figures
            self.job.figures += 1
            self.job.emit({'type': 'figure', 'n': self.job.figures, 'figure': f})
            out.setdefault('figures_shown', []).append(f"Figure {self.job.figures}: {f['title']}")
        if figs:
            assert isinstance(out, dict)
            out['figure_note'] = ('Shown to the user. Place a figure in the answer with {{figure N}} on its own line; '
                                  'figures you do not place are shown after the answer.')
        text = out if isinstance(out, str) else fit(out, d['chars'])
        if not err:  # what a tool found, not an echo of what was asked (its query, or an id it could not find)
            self.job.seen |= _link_keys(fit({k: v for k, v in out.items() if k != 'query'}, d['chars'])
                                        if isinstance(out, dict) else text)
        papers = [] if err or not isinstance(out, dict) else out.get('papers') or ([out] if out.get('url') else [])
        self.job.emit({'type': 'tool_done', 'name': name, 'error': err, 'seconds': round(time.time() - t0, 1),
                       'summary': (cast(str, out) if err else _brief(out))[:220],  # the papers a literature tool returned
                       **({'papers': [{'title': p.get('title'), 'url': p.get('url'), 'read': name == 'read_article'}
                                      for p in papers[:20]]} if papers else {})})
        left = d['tools'] - self.used
        return text + f'\n[budget: {left} Mendel tool call{"s" if left != 1 else ""} left]', err


MAX_LOCI = 300  # places one tool result may name on the page
GRCH38 = re.compile(r'(\d{1,2}|X|Y|MT):(\d+)(?::[ACGT]+:[ACGT]+)?')


def loci(out: dict[str, Any]) -> list[dict[str, Any]]:
    """Where the genes and variants named in a tool result sit: [{label, kind: 'gene' | 'variant', chrom, start, end,
    band, gene}], for the page to link an answer to its chromosome view. A variant is listed under its rsID (else its
    position) and under its protein change; a gene by its symbol, placed with the knowledge base. Only what the result
    itself holds, so nothing the viewer has not unlocked."""
    from . import chromosomes
    sites, genes = {}, {}

    def site(c: str, p: int, v: dict[str, Any]) -> None:
        if c in core.CHROMS and len(sites) < MAX_LOCI:
            end = p + len(v.get('ref') or 'N') - 1 if isinstance(v.get('ref'), str) else p
            gene = v.get('gene') if isinstance(v.get('gene'), str) else None
            names = [v.get('rsid') if isinstance(v.get('rsid'), str) and v['rsid'].startswith('rs') else f'{c}:{p}']
            if isinstance(v.get('hgvs_p'), str) and v['hgvs_p'].startswith('p.') and gene:
                names.append(v['hgvs_p'])
            for name in names:
                sites.setdefault(name, {'label': name, 'kind': 'variant', 'chrom': c, 'start': p, 'end': end,
                                        'band': chromosomes.band(c, p), 'gene': gene})

    def walk(x: Any) -> None:
        if isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, dict):
            c, p = x.get('chrom'), x.get('pos')
            if isinstance(c, str) and isinstance(p, int) and not isinstance(p, bool):
                site(c, p, x)
            m = GRCH38.fullmatch(x['grch38']) if isinstance(x.get('grch38'), str) else None
            if m:  # a looked-up site, named as it was asked for
                rs = x.get('variant') if isinstance(x.get('variant'), str) and re.fullmatch(r'rs\d+', x['variant']) else None
                site(m.group(1), int(m.group(2)), {'rsid': rs})
            for k in ('gene', 'symbol'):
                if isinstance(x.get(k), str) and re.fullmatch(r'[A-Za-z0-9][\w.-]{0,24}', x[k]):
                    genes.setdefault(x[k], x if k == 'symbol' else None)
            for g in x['genes'] if isinstance(x.get('genes'), list) else ():
                if isinstance(g, str):
                    genes.setdefault(g, None)
            for v in x.values():
                walk(v)

    walk(out)
    found, where = [], chromosomes._gene_spans(list(genes)[:MAX_LOCI])
    for sym, own in genes.items():
        c, s, e = (own['chrom'], own['start'], own['end']) if own and all(
            isinstance(own.get(k), t) for k, t in (('chrom', str), ('start', int), ('end', int))) else (where.get(sym) or [(None, 0, 0)])[0]
        if c in core.CHROMS:
            found.append({'label': sym, 'kind': 'gene', 'chrom': c, 'start': s, 'end': e, 'band': chromosomes.band(c, s),
                          'gene': sym})
    return found + list(sites.values())


def _no_paths(text: str) -> str:
    """An error message without file paths (they name the user and the folder layout)."""
    return re.sub(r'(?:/[^\s/:\'"]+)+/', '…/', text)


IS = {'string': lambda x: isinstance(x, str), 'integer': lambda x: isinstance(x, int) and not isinstance(x, bool),
      'number': lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x),
      'boolean': lambda x: isinstance(x, bool), 'object': lambda x: isinstance(x, dict)}


def _bad_args(spec: dict[str, Any], args: Any) -> str | None:
    """Why these arguments do not fit the tool's schema, or None."""
    if not isinstance(args, dict):
        return 'the arguments must be a JSON object'
    props, req = spec['parameters']['properties'], spec['parameters'].get('required', [])
    extra, missing = sorted(set(args) - set(props)), [k for k in req if k not in args]
    if extra or missing:
        return '; '.join(filter(None, [f'unknown argument(s) {extra}' if extra else None,
                                       f'missing {missing}' if missing else None]))
    for k, v in args.items():
        p = props[k]
        if p['type'] == 'string':
            ok = isinstance(v, str) and 0 < len(v) <= p.get('maxLength', 300)
        elif p['type'] == 'array':  # of strings unless the spec says otherwise
            item = IS[(p.get('items') or {}).get('type', 'string')]
            ok = isinstance(v, list) and 0 < len(v) <= p.get('maxItems', 50) and all(map(item, v))
        else:
            ok = IS.get(p['type'], lambda x: True)(v)
        if not ok or ('enum' in p and v not in p['enum']):
            return f"{k} must be a {p['type']}" + (f" (one of {p['enum']})" if 'enum' in p else '')
    return None


def fit(obj: Any, limit: int) -> str:
    """Compact JSON for the model, shrinking lists and long strings until it fits `limit` characters; past that, the
    largest top-level fields are left out (still valid JSON). Whatever was shortened is named, with a note to ask more
    narrowly."""
    dump = lambda x: json.dumps(x, separators=(',', ':'), default=str, ensure_ascii=False)  # noqa: E731
    room = limit - 450  # for the note naming what was shortened
    for n, s, guard in ((None, None, True), (80, 1500, True), (40, 700, True), (20, 400, True), (10, 250, True),
                        (5, 150, True), (5, 150, False)):
        cut = set()
        slim = _slim(obj, n, s, cut, protect=guard)
        size = len(dump(slim))
        if not cut and size <= limit:
            return dump(slim)
        if size <= room:
            break
    if isinstance(slim, dict):
        for k in sorted(slim, key=lambda k: (k in CORE, -len(dump(slim[k])))):  # the person's data go last
            if len(dump(slim)) <= room:
                break
            slim[k] = 'left out for size'
            cut.add(k)
        if cut:
            slim['shortened'] = SHORTENED.format(', '.join(sorted(cut))[:200])
    text = dump(slim)
    return text if len(text) <= limit else text[:limit] + '…(truncated)'


def _slim(x: Any, n: int | None, s: int | None, cut: set[str], key: str = '', protect: bool = True) -> Any:
    """x with lists cut to n entries and strings to s characters (None: as they are), noting the keys shortened in
    `cut`. Caveats and notes (PROTECT) stay whole up to 4 s (unless not `protect`, which still spares a summary) and
    are cut at a sentence; the note on what is locked is never cut."""
    if isinstance(x, dict):
        # a protected mapping (drug -> guidance) protects its entries too
        return {k: _slim(v, n, s, cut, key if key in PROTECT else k, protect) for k, v in x.items() if k not in DROP}
    if isinstance(x, list):
        out = [_slim(v, n, s, cut, key, protect) for v in x[:n]]
        if n is not None and len(x) > n:
            cut.add(key or 'a list')
            out.append(f'… {len(x) - n} more not shown')
        return out
    if isinstance(x, str) and s is not None and len(x) > s:
        if key == 'locked' or key in PROTECT and len(x) <= 4 * s and (protect or key == 'summary'):
            return x
        cut.add(key or 'a text')
        end = x.rfind('. ', 0, s)
        return x[:end + 1 if end > s // 2 else s] + '…'
    if isinstance(x, float):
        return float(f'{x:.4g}')
    return x


def _brief(out: dict[str, Any] | str) -> str:
    """One line for the progress list: what the tool found."""
    if not isinstance(out, dict):
        return 'done'
    if isinstance(out.get('summary'), str):
        return out['summary']
    if 'scanned_sites' in out:
        return (f"{out['sites_with_a_call']} of {out['scanned_sites']} association sites called; "
                f"{out['risk_alleles_carried']} trait alleles carried")
    if 'matching' in out:
        return f"{out['matching']} matching variant(s)"
    if 'papers' in out:
        return f"{len(out['papers'])} of {out.get('hits') or 0:,} papers"
    if isinstance(out.get('results'), list):
        return f"{len(out['results'])} result(s)"
    if isinstance(out.get('person'), dict) and out['person'].get('summary'):
        return out['person']['summary']
    n = {k: len(v) for k, v in out.items() if isinstance(v, list)}
    return ', '.join(f'{v} {k}' for k, v in n.items()) or 'done'


TEST_NAMES = {'binomial': 'Ran an exact binomial test', 'poisson': 'Ran an exact Poisson test', 'chi_square': 'Ran a chi-square test',
              'fisher_exact': "Ran Fisher's exact test", 'z': 'Ran a z test', 't_test': 'Ran a t test',
              'mann_whitney': 'Ran a Mann-Whitney test', 'correlation': 'Tested a correlation',
              'adjust_p': 'Corrected for multiple tests'}


def _label(name: str, a: dict[str, Any], s: Scope) -> str:
    who = s.name(a.get('person', ''))
    pair = f"{s.name(a.get('partner_a', ''))} and {s.name(a.get('partner_b', ''))}"
    q = lambda k: f'“{str(a.get(k, ""))[:80]}”'  # noqa: E731
    return {
        'get_results': lambda: f"Read {who}’s {a.get('section')} results",
        'search_knowledge': lambda: f'Searched the knowledge base for {q("query")}',
        'gene_details': lambda: f"Checked {a.get('gene')} in {who}’s genome",
        'condition_details': lambda: f"Checked {a.get('condition_id')} genes in {who}’s genome",
        'scan_trait': lambda: f"Scanned {who}’s genome for {a.get('trait_id')} associations",
        'lookup_genotypes': lambda: f"Looked up {', '.join(a.get('variants') or [])[:80]} in "
                                    f"{', '.join(s.name(p) for p in a.get('people') or [])}",
        'find_variants': lambda: f"Filtered {who}’s variants ({', '.join(f'{k} {v}' for k, v in a.items() if k != 'person')[:90]})",
        'family_relationships': lambda: 'Read the family relationships',
        'couple_report': lambda: f'Read the couple planner for {pair}',
        'child_genotype_odds': lambda: f"Worked out a child’s chances for {', '.join(a.get('variants') or [])[:60]} ({pair})",
        'search_literature': lambda: f'Searched the literature for “{_scrub(s, str(a.get("query", "")))[:80]}”',
        'read_article': lambda: f"Read article {a.get('id')}",
        'add_to_planner': lambda: f"Worked out the children’s spread for {a.get('trait_id')} and added it to the planner",
        'run_statistical_test': lambda: f"{TEST_NAMES.get(a.get('test'), 'Ran a test')}: {str(a.get('hypothesis', ''))[:90]}",
        'test_trait_burden': lambda: f"Tested {who}’s {a.get('trait_id')} risk alleles against the study population",
        'plot_figure': lambda: f"Drew a chart: {str(a.get('title', ''))[:90]}",
    }.get(name, lambda: name)()


def _apoe(x: dict[str, Any]) -> bool:
    """True for a dict about the APOE locus or Alzheimer disease / dementia (its own opt-in, as in the UI)."""
    c, p = str(x.get('chrom', '')).removeprefix('chr'), x.get('pos') or x.get('start')
    if c == '19' and isinstance(p, int) and 44_800_000 < p < 45_000_000:
        return True
    if x.get('gene') in APOE_GENES or x.get('symbol') in APOE_GENES:
        return True
    return any(isinstance(x.get(k), str) and APOE_RX.search(x[k])
               for k in ('trait', 'name', 'label', 'condition', 'efo_label', 'conditions'))


def _hidden(v: Any, gates: Collection[str], health: bool) -> bool:
    return isinstance(v, dict) and ((health and v.get('sensitive') is True and 'health' not in gates) or
                                    ('apoe' not in gates and _apoe(v)))


def redact(x: Any, gates: Collection[str], health: bool = True, top: bool = True) -> Any:
    """Person-specific output minus what the viewer has not unlocked: items flagged sensitive (hereditary cancer,
    neurodegenerative) without 'health' (when `health`: prs/roh flag every item and have their own gate), and
    anything about APOE or Alzheimer disease without 'apoe'."""
    if isinstance(x, list):  # dropped without a count: a count would tell whether there was a finding
        return [redact(v, gates, health, False) for v in x if not _hidden(v, gates, health)]
    if isinstance(x, dict):  # keyed tables (per gene): the key's own public flag decides, so marking it reveals nothing
        return {k: 'withheld: not unlocked by the viewer' if not top and _hidden(v, gates, health)
                else redact(v, gates, health, False) for k, v in x.items()}
    return x


def _lock_note(gates: Collection[str]) -> dict[str, str]:
    """A note that depends only on what is locked, never on what was found."""
    locked = [UNLOCK[k] for k in ('health', 'apoe') if k not in gates]
    return {'locked': LOCKED_NOTE.format('; '.join(locked))} if locked else {}


def _relatives(x: Any, s: Scope) -> Any:
    """Parental origin, phasing with the parents and transmission to children only with the family consent, naming
    only people in the question."""
    if isinstance(x, str):
        if s.family:
            return x
        for rx, sub in PARENT_TEXT:
            x = rx.sub(sub, x)
        return 'genotype' if x == 'phased with both parents' else x
    if isinstance(x, list):
        return [_relatives(v, s) for v in x]
    if not isinstance(x, dict):
        return x
    out = {}
    for k, v in x.items():
        if k == 'phase' and v in ('cis', 'trans') and not s.family:  # worked out from the parents' genomes
            out[k] = 'unknown'
            continue
        if k in RELATIVES or (k == 'from' and v in ('father', 'mother')):
            if not s.family:
                continue
            if isinstance(v, list):
                v = [s.name(c) if c in s.people else 'a relative not in this question' for c in v]
        out[k] = _relatives(v, s)
    return out


@functools.cache
def _sensitive_traits() -> dict[str, frozenset[str]]:
    """{GWAS trait id: the unlocks it needs ('health', 'apoe')}: traits about hereditary cancer, neurodegeneration or
    Alzheimer disease, from their own labels and from the conditions the explorer marks sensitive that map to them."""
    db, out = kb.connect(), collections.defaultdict(frozenset)
    for r in db.execute("SELECT name, gwas, sensitive FROM explorer_conditions WHERE gwas != '[]'"):
        # a sensitive condition named only for Alzheimer disease or dementia needs just the APOE unlock, as its name would
        need = _label_need(r['name']) | ({'health'} if r['sensitive'] and not APOE_RX.search(r['name']) else set())
        for t in json.loads(r['gwas']) if need else ():
            out[t] |= need
    for r in db.execute('SELECT curie, label FROM explorer_traits'):  # its own label: reported names combine
        out[r['curie']] |= _label_need(r['label'])                    # phenotypes ('melanoma or hair colour')
    return {t: need for t, need in out.items() if need}


def _trait_lock(ids: Iterable[str], gates_list: Sequence[Collection[str]]) -> str | None:
    """The consent still missing to show anything about these GWAS trait ids, or None."""
    st = _sensitive_traits()
    locks = set().union(*(st[t] for t in ids if t in st))
    return next((k for k in ('apoe', 'health') if k in locks and any(k not in g for g in gates_list)), None)


def _open_sites(db: sqlite3.Connection, items: list[dict[str, Any]],
                gates_list: Sequence[Collection[str]]) -> list[dict[str, Any]]:
    """GWAS items at sites everyone in gates_list may see, each with its gene: not in a sensitive gene or the APOE
    locus (_site_lock), and not a site any study ties to a sensitive trait (e.g. prostate cancer loci of PSA levels)."""
    ex, out = _explorer(), []
    for i in items:
        genes = [x['symbol'] for x in ex._genes_in(db, i['chrom'], i['pos'], i['pos'])]
        if not _site_lock(db, (i['chrom'], i['pos'], i.get('ref') or 'N', None), genes, gates_list):
            out.append(i | {'gene': genes[0] if genes else None})
    return out


@functools.cache
def _study_needs(c: str, p: int) -> frozenset[str]:
    """The unlocks ('apoe', 'health') any GWAS study at this position needs, from the trait ids it is mapped to and
    from its own names (reported trait, EFO label): the ids of 'Parkinson's disease-related grey matter volume atrophy'
    or of a misspelt 'sporadic Creutzfeld Jacob disease' carry no sensitive label."""
    return frozenset().union(*map(_study_need, kb.connect().execute(
        '''SELECT s.efo, s.trait, s.efo_label FROM explorer_gwas a JOIN explorer_gwas_studies s ON s.id = a.study
           WHERE a.chrom = ? AND a.pos = ?''', (c, p))))


def _study_need(r: sqlite3.Row) -> frozenset[str]:
    """The unlocks one GWAS study needs, by its own names (reported trait, EFO label) and the trait ids it maps to."""
    st = _sensitive_traits()
    return frozenset().union(_label_need(r['trait']), _label_need(r['efo_label']),
                             *(st[t] for t in (r['efo'] or '').split(',') if t in st))


def _open_sv(db: sqlite3.Connection, calls: list[dict[str, Any]], gates: Collection[str]) -> list[dict[str, Any]]:
    """Structural and copy-number calls the viewer may see: loss-of-heterozygosity calls are runs of homozygosity
    ('roh'); a call over a gene linked to hereditary cancer or neurodegeneration, or over APOE, needs that unlock."""
    ex, out = _explorer(), []
    for sv in calls:
        genes = [x['symbol'] for x in ex._genes_in(db, sv['chrom'], sv['start'], sv['end'])]
        if ((sv.get('type') == 'LOH' and 'roh' not in gates) or
                ('apoe' not in gates and (APOE_GENES & set(genes) or
                                          (str(sv['chrom']) == '19' and sv['start'] < 45_000_000 and sv['end'] > 44_800_000))) or
                ('health' not in gates and ex._in(db, 'SELECT 1 FROM explorer_gene_info WHERE sensitive = 1 AND symbol IN ({})',
                                                   genes))):
            continue
        out.append({k: v for k, v in sv.items() if k != 'sensitive'})
    return out


def _explorer() -> ModuleType:
    from . import explorer
    return explorer


# -- each person's finished analyses

def t_get_results(s: Scope, d: dict[str, Any], person: str, section: str, focus: str | None = None) -> dict[str, Any]:
    g, gates = s.person(person)
    if section == 'overview':
        secs = {}
        for k in SECTIONS[1:]:
            r = g.result(k)
            secs[k] = ('not run yet' if r is None else
                       f'withheld: {UNLOCK[GATE_OF[k]]} not unlocked' if GATE_OF.get(k) and GATE_OF[k] not in gates
                       and k != 'health' else PRS_APOE_NOTE if k == 'prs' and 'apoe' not in gates else r.get('summary'))
        if 'health' not in gates and isinstance(secs.get('carrier'), str):
            secs['carrier'] = _carrier_text(secs['carrier'])
        return {'name': g.name, 'sex': g.meta.get('sex'), 'quality': g.meta.get('qc'), 'caller': g.meta.get('caller'),
                'build': g.meta.get('build'), 'sections': _relatives(secs, s)}
    r = g.result(section)
    if r is None:
        raise ToolError(f'{section} has not been analysed for {g.name} yet')
    gate = GATE_OF.get(section)
    if gate and gate not in gates:
        if section == 'health':  # its summary is written to be safe before opt-in (as the UI shows it)
            return {'summary': r.get('summary'), 'withheld': f'the details need {UNLOCK[gate]} to be unlocked'}
        raise _withheld(gate, f"{g.name}'s {section}")
    if section == 'traits' and not s.family:  # recomputed as if the parents were not in Mendel: nothing to infer from
        from . import traits
        r = traits.run(g, family=False)
    r = {k: r[k] for k in KEEP[section] if k in r}
    if section == 'carrier' and 'health' not in gates:  # screening status only: a gene's 'result', the finding counts and
        r['genes'] = {n: {k: v for k, v in x.items() if k in CARRIER_OPEN} if isinstance(x, dict) else x  # the summary's
                      for n, x in (r.get('genes') or {}).items()}  # count of opt-in results would each tell of a finding
        r['counts'] = {k: v for k, v in (r.get('counts') or {}).items()
                       if k in ('genes', 'screened', 'partially_screened', 'not_assessable')}
        r['summary'] = _carrier_text(r.get('summary') or '')
        r.pop('possibly_affected', None)  # always empty while health findings are locked
    if section == 'carrier':  # the curated panel's source keys ('mefv_arab'), as references the model can cite
        from . import carrier
        r = _cite(r, carrier.panel()['sources'])
    if section == 'prs' and 'apoe' not in gates:  # fixed text: dropping one sentence would itself tell
        r['summary'] = PRS_APOE_NOTE
    return _compact(section, _relatives(redact(r, gates, health=section not in ('prs', 'roh')), s), focus) | _lock_note(gates)


def _carrier_text(s: str) -> str:
    """The carrier summary as it may read while health findings are locked: no count of opt-in results, and no 'none
    found' that is untrue when the only result is an opt-in one (fixed wording either way)."""
    return FURTHER.sub('', s).replace(NONE_FOUND, ' No carrier finding is shown outside the opt-in health section.')


def _cite(x: Any, refs: dict[str, Any]) -> Any:
    """x with curated-data source keys replaced by the reference itself ({name, url})."""
    if isinstance(x, dict):
        return {k: refs.get(v, v) if k == 'source' and isinstance(v, str) else _cite(v, refs) for k, v in x.items()}
    return [_cite(v, refs) for v in x] if isinstance(x, list) else x


def _compact(section: str, r: dict[str, Any], focus: str | None) -> dict[str, Any]:
    """A section in a size the model can read: with `focus`, only the entries that mention it (in full); otherwise
    the large tables summarised (PGx drug guidance, the carrier gene table, trait genotype details)."""
    r = dict(r)
    if focus:
        f = focus.lower()
        hit = lambda x: f in json.dumps(x, default=str).lower()  # noqa: E731
        for k, v in list(r.items()):
            if isinstance(v, list) and k not in ('limitations', 'sources'):
                r[k] = [x for x in v if hit(x)]
            elif isinstance(v, dict) and len(v) > 10 and any(isinstance(x, dict) for x in v.values()):  # per-gene tables
                r[k] = {name: x for name, x in v.items() if f in name.lower() or (isinstance(x, dict) and hit(x))}
        return r | {'focus': focus}
    more = 'call again with focus=<{}> for the full entries'
    if section == 'pgx':
        drugs = r.get('drugs') or []
        act = [x for x in drugs if x.get('action')]
        behind = {gn for x in act for gn in x.get('genes') or []}  # e.g. NAT2's 'unphased data also fit ...'
        genes = r.get('genes') or []
        r['genes'] = [{k: x.get(k) for k in ('gene', 'status', 'diplotype', 'phenotype', 'activity_score', 'confidence',
                                             'evidence', 'notes')} for x in genes if x.get('gene') in behind]
        r['other_genes'] = {x.get('gene'): f"{x.get('diplotype') or x.get('status')}: {x.get('phenotype')} "
                                           f"({x.get('confidence') or 'no'} confidence)" for x in genes if x.get('gene') not in behind}
        untested = {}
        for na in r.get('not_assessed') or []:
            for dr in na.get('drugs') or []:
                untested.setdefault(dr, []).append(na['gene'])
        also = lambda x: f" (also depends on {', '.join(untested[x['drug']])}, not assessed)" if x['drug'] in untested else ''  # noqa: E731
        first = lambda x: next((y for y in x.get('recommendations') or [] if y.get('action')), {})  # noqa: E731
        r['drugs'] = {'guidance_for_this_genotype': {  # a mapping, which fit() shortens but never cuts (a list lost drugs)
                          f"{x['drug']} ({', '.join(x.get('genes') or [])})": {
                              'guidance': f"{first(x).get('source')}: {str(first(x).get('recommendation'))[:220]}{also(x)}",
                              'link': first(x).get('url')} for x in act},
            'no_change_suggested': [x['drug'] + also(x) for x in drugs if not x.get('action')],
            'more': more.format('drug or gene')}
    elif section == 'haplogroups':  # the items carry each lineage's note and sources already
        for k in ('mt', 'y'):
            if isinstance(r.get(k), dict):
                r[k] = {a: b for a, b in r[k].items() if a not in ('text', 'lineage', 'lineage_sources', 'tree', 'positions')}
    elif section == 'carrier':
        groups = {}
        for name, x in (r.get('genes') or {}).items():  # a gene redact() withheld is a string
            groups.setdefault(f"{x.get('status')}" + (f": {x['result']}" if x.get('result') else '') if isinstance(x, dict)
                              else 'withheld', []).append(name)
        r['genes'] = {'by_status': {k: ', '.join(v) for k, v in groups.items()},
                      'more': more.format('gene') + ' (coverage, residual risk, regional frequency)'}
    elif section == 'health' and isinstance(r.get('coverage'), dict):
        cov = r['coverage']
        part = {name: x.get('reasons') or x.get('status') for name, x in cov.items()
                if isinstance(x, dict) and (x.get('reasons') or 'not found' not in str(x.get('status')))}
        r['coverage'] = {'genes': len(cov), 'fully_assessed': len(cov) - len(part), 'partly_or_not_assessed': part,
                         'more': more.format('gene')}
    elif section == 'traits':
        r['items'] = [{**{k: x.get(k) for k in ('key', 'label', 'category', 'evidence', 'assessed', 'value', 'result',
                                                'confidence', 'probabilities')},
                       'genotypes': [{k: y.get(k) for k in ('rsid', 'gene', 'genotype', 'effect_allele', 'effect_copies',
                                                            'call')} for y in x.get('genotypes') or []]}
                      for x in r.get('items') or []] + [more.format('trait')]
    return r


# -- the knowledge base and the explorer's views

def t_search_knowledge(s: Scope, d: dict[str, Any], query: str) -> dict[str, Any]:
    return {'hits': _explorer().search(query, limit=25)}


def t_gene_details(s: Scope, d: dict[str, Any], person: str, gene: str) -> dict[str, Any]:
    ex = _explorer()
    g, gates = s.person(person)
    out = ex.gene(gene, g.id)
    info = out['gene']
    lock = ('health' if out['sensitive'] and 'health' not in gates else
            'apoe' if 'apoe' not in gates and (info['symbol'] in APOE_GENES or _apoe(info)) else None)
    seen = _open_variants([v for v in out['items'] if not _hidden(v, gates, True)], gates)
    mine = sorted((v for v in seen if not ex._background(v)), key=_importance)  # fit() keeps the head of a list
    for v in mine:
        rule = _guardrails().get((v['chrom'], v['pos'], v['ref'], v['alt']))
        if rule:
            v['mendel_label'] = f"{rule['label']}: {rule['note']}"
    mine = [_lean(v) for v in mine]
    rest = collections.Counter(v['consequence'].split('&')[0] for v in seen if ex._background(v))
    res = {'gene': {k: info.get(k) for k in ('symbol', 'name', 'chrom', 'start', 'end', 'strand', 'summary',
                                              'summary_source', 'summary_url', 'omim', 'ncbi')},
           'conditions': [{k: c.get(k) for k in ('id', 'name', 'gencc', 'rank', 'moi', 'clinvar', 'medlineplus')}
                          for c in out['conditions'][:30]],
           'clinvar_known': {'counts': out['clinvar']['counts'], 'url': out['clinvar']['url'],
                             'top_pathogenic': [{k: v.get(k) for k in ('chrom', 'pos', 'ref', 'alt', 'rsid', 'sig', 'stars',
                                                                       'conditions', 'carried', 'url')}
                                                for v in _open_records(out['clinvar']['top'][:15], gates)]}}
    if lock:
        for v in res['clinvar_known']['top_pathogenic']:
            v.pop('carried', None)
        res['person'] = str(_withheld(lock, f"{g.name}'s variants in {info['symbol']}"))
        return res
    summary, status, count = out['summary'], out.get('status'), out.get('variant_count')
    if 'health' not in gates or 'apoe' not in gates:  # counted over what the viewer may see, whether or not anything
        count = len(seen)                               # is hidden: a total that counted hidden variants would tell
        status = 'variant_noted' if any(v.get('notable') for v in seen) else \
            ex._assess(info['symbol'], out.get('coverage'), g.ploidy(info['chrom'], info['start']) == 0)[0]
        o = {**out, 'status': status}  # the person's part only (the gene's own part is in 'gene')
        summary = ex._gene_summary(o, {'items': seen, 'count': count}).removeprefix(ex._gene_summary(o, None)).strip()
        if out.get('truncated'):  # the list stops at 5,000 variants, so only those were counted
            summary = summary.replace(f'You have {count:,} variant(s)', f'You have at least {count:,} variant(s)', 1)
        if out.get('neighbours_sensitive') and 'health' not in gates:  # a public flag decides, so this reveals nothing
            summary += (' Variants of a neighbouring gene linked to hereditary cancer or neurological conditions are '
                        'left out (health findings are not unlocked).')
    cds = (out.get('transcript') or {}).get('cds') or []
    cov = out.get('coverage') and {**out['coverage'], 'coding_bases': sum(b - a + 1 for a, b in cds) or None,
                                   'measured_over': 'MANE coding exons ±2 bp (the coding sequence, not the whole gene)'}
    res['person'] = redact({'summary': summary, 'status': status, 'status_note': out.get('status_note'),
                            'coverage': cov, 'variant_count': count,
                            'listed_variants': mine,
                            'not_listed': {'count': sum(rest.values()), 'by_kind': dict(rest),
                                           'note': 'intronic or intergenic, without a ClinVar record'},
                            'structural_calls_low_confidence': _open_sv(kb.connect(), out.get('structural', []), gates)[:8]},
                           gates)
    gw = out['gwas']  # as on the gene page: the nearby associations need health, and then APOE-tied ones need apoe
    res['gwas_nearby'] = ({'associations': gw['associations'], 'sites': gw['sites'],
                           'items': [{k: i.get(k) for k in GWAS_KEYS} for i in
                                     _open_traits(_open_sites(kb.connect(), gw['items'][:30], [gates]), gates)]}
                          if 'health' in gates else
                          'withheld: GWAS associations near a gene are shown once health findings are unlocked (as on '
                          "Mendel's gene page), so whether these variants have trait associations is not known here")
    res['limitations'] = out['limitations'][1:4]
    if _see_also().get(info['symbol']):
        calls = _see_also()[info['symbol']]
        res['see_also'] = f"{' and '.join(calls)} {'have' if len(calls) > 1 else 'has'} Mendel's curated result for this gene"
    return res | _lock_note(gates)


def _importance(v: dict[str, Any]) -> tuple[bool, bool, bool, bool, bool, int]:
    """Sort key: ClinVar pathogenic, loss of function, other protein-changing or splice, other ClinVar-classified,
    other coding, then UTR and flanking variants."""
    c, csq = v.get('clinvar') or {}, v.get('consequence') or ''
    return (not c.get('plp'), v.get('notable') != 'lof_unclassified', not PROTEIN_RX.search(csq), not c,
            bool(re.search(r'utr|upstream|downstream', csq)), v['pos'])


def _open_traits(items: list[dict[str, Any]], gates: Collection[str]) -> list[dict[str, Any]]:
    """Genotyped GWAS items minus the trait names that need an unlock. An item whose own (strongest) association needs
    one is left out, except at a curated trait site, which keeps only the genotype and a pointer to the curated result
    (HERC2's strongest association is 'cutaneous melanoma or hair colour')."""
    bad = lambda x: bool(_needs(x, gates))  # noqa: E731
    out = []
    for i in items:
        i['traits'] = [x for x in i.get('traits') or [] if not bad(x)]
        if bad(i.get('trait')) or bad(i.get('efo_label')):
            if (i['chrom'], i['pos']) not in _trait_sites():
                continue
            i.update(dict.fromkeys(ASSOCIATION), note=f"a curated trait site: {' and '.join(_see_also().get((i['chrom'], i['pos']), []))}")
        out.append(i)
    return out


def _needs(text: str | None, gates: Collection[str]) -> str | None:
    """The unlock a condition or trait name still needs from these gates ('health', 'apoe') or None."""
    return next((k for k in ('health', 'apoe') if k in _label_need(text) and k not in gates), None)


def _label_need(text: str | None) -> frozenset[str]:
    """The unlocks a condition or trait name needs: 'apoe' for Alzheimer disease, dementia and their markers, 'health'
    for cancer, its proxies and neurodegeneration. The APOE unlock covers only its own words, so 'frontotemporal
    dementia' needs both."""
    if not isinstance(text, str):
        return frozenset()
    low, rest = text.lower(), APOE_RX.sub(' ', text)
    need = {'apoe'} if rest != text or low in EXPLICIT_APOE else set()
    if _explorer().SENSITIVE_RX.search(rest) or PROXY_RX.search(rest) or low in EXPLICIT_HEALTH:
        need.add('health')
    return frozenset(need)


def _open_records(records: list[dict[str, Any]], gates: Collection[str]) -> list[dict[str, Any]]:
    """ClinVar records as the viewer may see them: one that classifies a variant as pathogenic (or conflicting) for a
    condition that needs an unlock is left out, as _site_lock() does for look-ups; the rest lose such condition names."""
    out = []
    for c in records:
        names = (c.get('conditions') or '').split('; ')
        locked = [x for x in names if _needs(x, gates)]
        if locked and 'athogenic' in (c.get('sig') or ''):
            continue
        out.append({**c, 'conditions': '; '.join(x for x in names if x not in locked)} if locked else c)
    return out


def _open_variants(vs: list[dict[str, Any]], gates: Collection[str]) -> list[dict[str, Any]]:
    """Variant records minus those with a locked ClinVar classification (see _open_records), ClinVar text cleaned."""
    out = []
    for v in vs:
        c = v.get('clinvar')
        if c:
            ok = _open_records([c], gates)
            if not ok:
                continue
            v = {**v, 'clinvar': ok[0]}
        out.append(v)
    return out


def _lean(v: dict[str, Any]) -> dict[str, Any]:
    """A variant record with what an answer needs: position, alleles, call quality, consequence, ClinVar, labels."""
    c = v.get('clinvar')
    return {k: v[k] for k in ('chrom', 'pos', 'ref', 'alt', 'gene', 'rsid', 'zygosity', 'consequence', 'hgvs_c', 'hgvs_p',
                              'dp', 'gq', 'filter', 'confidence', 'flags', 'notable', 'mendel_label')
            if v.get(k) not in (None, '', [])} | (
        {'clinvar': f"{c['sig'].replace('_', ' ')} ({c['stars']}★): {c['conditions'][:200]}", 'clinvar_url': c.get('url')}
        if c else {})


@functools.cache
def _guardrails() -> dict[core.Site, dict[str, Any]]:
    """{(chrom, pos, ref, alt): rule}: the carrier panel's curated labels (uncertain, milder or low-penetrance alleles)."""
    from . import carrier
    return carrier.panel()['guardrails']


@functools.cache
def _see_also() -> dict[str | tuple[str, int], list[str]]:
    """{gene symbol or (chrom, pos): the get_results call with Mendel's curated result for it}."""
    from . import carrier, pgx, traits
    out = collections.defaultdict(list)
    for gn in carrier.panel()['genes']:
        out[gn].append(f'get_results(carrier, focus={gn})')
    for gn in pgx.GENES:
        out[gn].append(f'get_results(pgx, focus={gn})')
    for t in traits.TRAITS:
        for v in t['variants']:
            for k in (v.get('gene'), (v['chrom'], v['pos'])):
                if f"get_results(traits, focus={t['key']})" not in out[k]:
                    out[k].append(f"get_results(traits, focus={t['key']})")
    return dict(out)


@functools.cache
def _trait_rsids() -> dict[str, dict[str, Any]]:
    from . import traits
    return {v['rsid']: v for t in traits.TRAITS for v in t['variants'] if v.get('rsid')}


def t_condition_details(s: Scope, d: dict[str, Any], person: str, condition_id: str) -> dict[str, Any]:
    ex = _explorer()
    g, gates = s.person(person)
    out = ex.condition(condition_id, g.id)
    cond = out['condition']
    text = ' '.join([cond['name']] + list(cond.get('synonyms') or [])[:10]) if cond['kind'] == 'condition' else cond['name']
    if APOE_RX.search(text) and 'apoe' not in gates:
        raise _withheld('apoe', f"{g.name} and {cond['name']}")
    lock = ('health' if cond['sensitive'] and 'health' not in gates else None) if cond['kind'] == 'condition' else \
        ('health' if 'health' not in gates and (ex.SENSITIVE_RX.search(text) or PROXY_RX.search(text)) else None) or \
        _trait_lock([condition_id], [gates])  # as scan_trait
    if lock:
        raise _withheld(lock, f"{g.name} and {cond['name']}")
    genes = []
    for x in out['genes']:
        y = {k: x.get(k) for k in ('symbol', 'gencc', 'rank', 'moi', 'clinvar', 'status', 'note')}
        y['coding_called'] = (x.get('coverage') or {}).get('certified_fraction')
        if (x.get('sensitive') and 'health' not in gates) or (x['symbol'] in APOE_GENES and 'apoe' not in gates):
            y['status'], y['note'] = 'withheld', 'not unlocked by the viewer'
        genes.append(y)
    locked = any(y['status'] == 'withheld' for y in genes)  # over every gene: the summary counts all scanned genes
    genes = genes[:60]
    return {'summary': None if locked else out['summary'],
            'condition': {k: cond.get(k) for k in ('id', 'kind', 'name', 'inheritance', 'summary', 'summary_source',
                                                    'summary_url')} | {'synonyms': cond.get('synonyms', [])[:8]},
            'genes_total': len(out['genes']), 'genes': genes,
            'notable_variants': redact(_open_variants(out['items'], gates), gates),
            'gwas': {'associations': out['gwas']['associations'], 'sites': out['gwas']['sites'],
                     'top': [{k: i.get(k) for k in GWAS_KEYS} for i in
                             _open_traits(_open_sites(kb.connect(), out['gwas']['items'][:25], [gates]), gates)]},
            'limitations': out['limitations']} | _lock_note(gates)


def trait_scope(db: sqlite3.Connection, trait_id: str, gates: Collection[str]) -> tuple[list[str], str, str | None]:
    """(GWAS trait ids, label, the unlock still missing or None) of a condition or GWAS trait id; ToolError if unknown.
    Used by scan_trait and by the couple planner's polygenic tendencies."""
    ex = _explorer()
    row = db.execute('SELECT name, gwas, synonyms, sensitive FROM explorer_conditions WHERE id = ?', (trait_id,)).fetchone()
    if row:
        traits, label, syn = json.loads(row['gwas']), row['name'], json.loads(row['synonyms'])
    else:
        t = db.execute('SELECT label, reported FROM explorer_traits WHERE curie = ?', (trait_id,)).fetchone()
        if t is None:
            hits = [f"{h['key']} ({h['label']})" for h in ex.search(trait_id, 12) if h['kind'] in ('trait', 'condition')]
            raise ToolError(f'unknown trait id {trait_id!r}; use search_knowledge to find one'
                            + (f'. Candidates: {"; ".join(hits[:6])}' if hits else ''))
        traits, label, syn = [trait_id], t['label'], json.loads(t['reported'])
    text = ' '.join([label] + syn) if row else label  # a trait's reported names combine phenotypes: its label decides
    lock = ('apoe' if APOE_RX.search(text) and 'apoe' not in gates else
            'health' if ((row and row['sensitive']) or ex.SENSITIVE_RX.search(text) or PROXY_RX.search(text))
            and 'health' not in gates else
            _trait_lock([trait_id, *traits], [gates]))  # any mapped trait counts (e.g. a broad parent condition)
    return traits, label, lock


def t_scan_trait(s: Scope, d: dict[str, Any], person: str, trait_id: str) -> dict[str, Any]:
    """All GWAS Catalog associations of a trait (or a condition's mapped traits) with the person's genotypes."""
    ex = _explorer()
    g, gates = s.person(person)
    db = kb.connect()
    traits, label, lock = trait_scope(db, trait_id, gates)
    if not traits:
        return {'trait': label, 'note': 'No GWAS Catalog association (p < 5e-8) is mapped to this condition.'}
    if lock:
        raise _withheld(lock, f'{g.name} and {label}')
    gw = ex._gwas_rows(db, f"a.study IN ({ex._studies(db, traits) or 'NULL'})", (), sites=d['gwas'], fetch=d['gwas'] * 6)
    items = _open_sites(db, gw['items'], [gates])  # before anything is genotyped (e.g. APOE sites of LDL cholesterol)
    ex._genotype(g, db, items)
    items = _open_traits(items, gates)
    called = [i for i in items if i['risk_count'] is not None]
    for i in items:
        # the GWAS Catalog's 'OR or BETA': a beta when the CI text names a unit increase/decrease, else an odds ratio
        i['effect'] = 'beta' if re.search(r'increase|decrease', i.get('ci') or '') else 'odds_ratio'
        for k in ('url', 'litvar', 'efo', 'study'):
            i.pop(k, None)
    expected = [(i['risk_count'], g.ploidy(i['chrom'], i['pos']) * i['raf']) for i in called if i.get('raf')]
    size = lambda i: abs(i['or_beta']) if i['effect'] == 'beta' else abs(math.log(i['or_beta']))  # noqa: E731
    strongest = sorted((i for i in called if i['risk_count'] and (i['or_beta'] or 0) > 0), key=size, reverse=True)[:15]
    return {'trait': label, 'trait_ids': traits, 'associations': gw['associations'], 'sites': gw['sites'],
            'scanned_sites': len(items), 'sites_with_a_call': len(called),
            'risk_alleles_carried': sum(i['risk_count'] for i in called),
            'risk_alleles_possible': sum(g.ploidy(i['chrom'], i['pos']) for i in called),
            'expected_from_reported_frequencies': {'sites': len(expected), 'carried': sum(a for a, _ in expected),
                                                   'expected': round(sum(b for _, b in expected), 1)},
            'note': ('Sites are the best association per locus, most significant first. or_beta is an odds ratio for '
                     'disease traits and a per-allele beta for quantitative ones; raf is the risk-allele frequency '
                     'reported by the study (usually European ancestry). ' + ex.LIMITS['gwas']),
            'strongest_effects_carried': strongest, 'sites_by_significance': items} | _lock_note(gates)


# -- genotypes and variant searches

SPEC = re.compile(r'(?:chr)?([0-9]{1,2}|X|Y|MT?):(\d+)(?::([ACGT]+):([ACGT]+))?', re.I)
Lookup = tuple[str, int, str, str | None]  # (chrom, pos, ref, alt) as asked for; alt None: whatever is there


def _sites(db: sqlite3.Connection, spec: str) -> tuple[list[Lookup], list[tuple[str, frozenset[str]]]]:
    """'rs123' | 'chrom:pos:ref:alt' | 'chrom:pos' -> ([(chrom, pos, ref, alt or None)], what is known there as
    [(text, the unlocks it needs)])."""
    ex = _explorer()
    spec = spec.strip()
    m = re.fullmatch(r'rs(\d+)', spec, re.I)
    if m:
        rs, sites, known = int(m.group(1)), {}, []
        for x in db.execute('SELECT vid, chrom, pos FROM explorer_clinvar_rs WHERE rsid = ?', (rs,)).fetchall():
            for r in db.execute('SELECT * FROM clinvar WHERE vid = ? AND chrom = ? AND pos = ?', (x['vid'], x['chrom'], x['pos'])):
                if re.fullmatch('[ACGT]+', r['ref']) and re.fullmatch('[ACGT]+', r['alt']):
                    sites[(r['chrom'], r['pos'], r['ref'], r['alt'])] = None
                known.append((f"ClinVar {r['sig'].replace('_', ' ')} ({r['stars']}★) {r['ref']}>{r['alt']} in "
                              f"{r['gene']}: {r['conditions'][:150]}", _record_need(r)))
        v = _trait_rsids().get(f'rs{rs}')  # e.g. LCT -14009 (rs869051967), in neither ClinVar nor the GWAS Catalog
        if v:
            sites.setdefault((v['chrom'], v['pos'], v['ref'], v['alt']), None)
            known.insert(0, (f"Mendel Traits: {v['name']}", frozenset()))
        for r in db.execute('''SELECT a.chrom, a.pos, a.ref, a.risk_allele, a.p_value, a.or_beta, s.trait, s.author, s.year,
                               s.pmid, s.efo, s.efo_label FROM explorer_gwas a JOIN explorer_gwas_studies s
                               ON s.id = a.study WHERE a.rsid = ? ORDER BY a.p_value LIMIT 6''', (rs,)).fetchall():
            if r['ref'] and not v and not any(k[:2] == (r['chrom'], r['pos']) for k in sites):  # (an indel's GWAS
                sites[(r['chrom'], r['pos'], r['ref'], None)] = None  # position differs from the curated record's)
            known.append((f"GWAS: {r['trait']} (risk allele {r['risk_allele']}, p = {r['p_value']:.1e}, OR/beta "
                          f"{r['or_beta']}; {r['author']} {r['year']}, PMID {r['pmid']})", _study_need(r)))
        known = [(x, _label_need(x)) for x in _labels(sites)] + known  # lookup_genotypes shows the first few
        if not sites:
            raise ToolError(f'{spec} is not among the ClinVar (non-benign) or GWAS Catalog variants in Mendel. Find its '
                            'GRCh38 position and alleles (e.g. dbSNP or gnomAD via the literature tools) and pass '
                            'chrom:pos:ref:alt instead.')
        return list(sites), known
    m = SPEC.fullmatch(spec)
    if not m:
        raise ToolError(f'{spec!r}: give an rsID, chrom:pos:ref:alt (GRCh38, e.g. 7:117559590:ATCT:A) or chrom:pos')
    c, p = ex._chrom(m.group(1)), int(m.group(2))
    ref, alt = (m.group(3) or '').upper() or None, (m.group(4) or '').upper() or None
    real = core.refseq(c, p, p + len(ref or 'N') - 1)
    if ref and real != ref:
        raise ToolError(f'{spec}: the GRCh38 reference base(s) here are {real}, not {ref}. Is the position from '
                        'GRCh37/hg19? Mendel uses GRCh38.')
    known = [(f"ClinVar {r['sig'].replace('_', ' ')} ({r['stars']}★) {r['ref']}>{r['alt']} in {r['gene']}: "
              f"{r['conditions'][:150]}", _record_need(r))
             for r in db.execute('SELECT * FROM clinvar WHERE chrom = ? AND pos = ?', (c, p))]
    sites = [(c, p, ref or real, alt)]
    return sites, [(x, _label_need(x)) for x in _labels(sites)] + known


def _record_need(r: sqlite3.Row) -> frozenset[str]:
    """The unlocks a ClinVar record's condition names need."""
    return frozenset().union(*map(_label_need, (r['conditions'] or '').split('; ')))


def _labels(sites: Iterable[Lookup]) -> list[str]:
    """Mendel's curated labels at these sites (e.g. MEFV p.Glu148Gln: uncertain significance)."""
    return [f"Mendel's carrier screen: {x['hgvs']} in {x['gene']} is '{x['label']}': {x['note']}"
            for st in sites for k, x in _guardrails().items() if k[:2] == st[:2] and (st[3] is None or k == st)]


def _genes_at(db: sqlite3.Connection, sites: Iterable[Lookup]) -> dict[Lookup, list[str]]:
    ex = _explorer()
    return {st: [x['symbol'] for x in ex._genes_in(db, st[0], st[1], st[1] + len(st[2]) - 1)] for st in sites}


@functools.cache
def _trait_sites() -> set[tuple[str, int]]:
    try:
        from . import traits
        return {(x[0], x[1]) for x in traits.SITES}
    except ImportError:
        return set()


def _site_lock(db: sqlite3.Connection, site: Lookup, genes: list[str], gates_list: Sequence[Collection[str]]) -> str | None:
    """The consent a site still needs before anyone's genotype there may be shown, or None: 'apoe' at the APOE locus;
    'health' in genes linked to hereditary cancer or neurodegeneration, or at a ClinVar pathogenic record for such a
    condition, except the trait sites the Traits page shows without an opt-in (e.g. HERC2 eye colour)."""
    ex = _explorer()
    if any('apoe' not in gs for gs in gates_list) and (APOE_GENES & set(genes) or _apoe({'chrom': site[0], 'pos': site[1]})):
        return 'apoe'
    needs = _study_needs(site[0], site[1])  # e.g. BIN1 rs6733839 (Alzheimer disease)
    if 'apoe' in needs and any('apoe' not in gs for gs in gates_list):
        return 'apoe'
    if all('health' in gs for gs in gates_list) or (site[0], site[1]) in _trait_sites():
        return None
    if 'health' in needs:
        return 'health'
    if ex._in(db, 'SELECT symbol FROM explorer_gene_info WHERE sensitive = 1 AND symbol IN ({})', genes):
        return 'health'
    for r in db.execute('SELECT sig, conditions FROM clinvar WHERE chrom = ? AND pos = ?', site[:2]):
        if 'athogenic' in r['sig'] and ex.SENSITIVE_RX.search(r['conditions'] or ''):
            return 'health'
    return None


def _records_at(g: core.Genome, c: str, p: int) -> list[tuple[str, str]]:
    """The person's variant records that start at this position, [(ref, alt)], an indel anchored here included."""
    rows = core.lines(['bcftools', 'query', '-r', f'{c}:{p}-{p}', '-f', '%POS\t%REF\t%ALT\n', g.variants])
    return [(r, a) for pos, r, a in (ln.split('\t') for ln in rows) if int(pos) == p]


def _call(g: core.Genome, site: Lookup) -> dict[str, Any]:
    """One person's call at a site, in words."""
    c, p, ref, alt = site
    if alt is None:  # position only: the alleles there, and any indel that starts here (its anchor reads as reference)
        x = _explorer()._site_calls(g, {(c, p, ref)}).get((c, p), {})
        a = x.get('alleles')
        out = {'alleles': '/'.join(a) if a else None, 'depth': x.get('dp'), 'filter': x.get('filter'),
               'state': 'called' if a else x.get('note') or 'not covered (no confident call)'}
        indels = [(r, b) for r, b in _records_at(g, c, p) if len(r) != len(b)]
        if indels:
            out['indels_starting_here'] = {f'{r}>{b}': _call(g, (c, p, r, b)) for r, b in indels}
        return out | _caveat(c, p, ref, None)
    site = cast(core.Site, site)  # alt is known from here on
    k = g.genotypes([site], min_dp=8)[site]
    st, n = k['state'], k['ploidy']
    if st == 'nocall':
        return {'state': 'not covered (no confident call)' if n else 'not applicable (no such chromosome)'}
    if st == 'other':
        return {'state': f"a different allele here ({k.get('other')})", 'depth': k.get('dp'), 'filter': k.get('filter')}
    d = k['dosage']
    assert d is not None  # set for every 'alt' and 'ref' call
    # the other alleles this person has at the same position (split multi-allelic records) fill the slots before REF
    lab = lambda r, a: a if len(r) == len(a) == 1 else f'{r}>{a}'  # noqa: E731
    others = [(r, a) for r, a in _records_at(g, c, p) if (r, a) != (ref, alt)] if d < n else []
    calls = g.genotypes([(c, p, r, a) for r, a in others], min_dp=8) if others else {}
    alleles = [lab(ref, alt)] * d + [lab(r, a) for r, a in others for _ in range(calls[(c, p, r, a)].get('dosage') or 0)]
    alleles = (alleles + [ref if len(ref) == 1 else 'REF'] * n)[:n]
    other = d < n and len(alleles) > d and alleles[d] != (ref if len(ref) == 1 else 'REF')
    block = 'gt' not in k  # a reference call from a gVCF block: its depth is the block's minimum
    return {'genotype': '/'.join(sorted(alleles, key=lambda x: x != ref)), 'alt_copies': d, 'copies_of_chromosome': n,
            'state': 'carried' if d else 'not carried: another allele here' if other else
            'not carried (confident reference call)',
            **({'reference_block_min_depth': k.get('dp')} if block else {'depth': k.get('dp'), 'genotype_quality': k.get('gq')}),
            'filter': k.get('filter'), **_caveat(c, p, ref, alt)}


def _caveat(c: str, p: int, ref: str, alt: str | None) -> dict[str, str]:
    tags = core.difficult(c, p, p + len(ref or 'N') - 1)
    if 'lowmap_segdup' in tags:
        return {'call_caveat': 'paralogous or low-mappability sequence: less reliable, needs confirmation'}
    if 'repeat' in tags and alt and len(alt) != len(ref):
        return {'call_caveat': 'an indel in a tandem repeat or homopolymer: less reliable'}
    return {}


def t_lookup_genotypes(s: Scope, d: dict[str, Any], people: list[str], variants: list[str]) -> dict[str, Any]:
    pairs = [s.person(p) for p in people]
    db = kb.connect()
    out = []
    for spec in variants[:40]:
        try:
            sites, known = _sites(db, spec)
        except ToolError as e:
            out.append({'variant': spec, 'error': str(e)})
            continue
        genes = _genes_at(db, sites)
        for site in sites:
            lock = _site_lock(db, site, genes[site], [gs for _, gs in pairs])
            gl = [gs for _, gs in pairs]
            row = {'variant': spec, 'grch38': ':'.join(str(x) for x in site if x is not None), 'genes': genes[site],
                   'known': [k for k, need in known if all(need <= set(g) for g in gl)][:6]}
            row['genotypes'] = (str(_withheld(lock)) if lock else {g.name: _call(g, site) for g, _ in pairs})
            if not lock and _see_also().get(site[:2]):
                row['see_also'] = f"{' and '.join(_see_also()[site[:2]])} has Mendel's curated result for this site"
            out.append(row)
    return {'results': out, 'note': 'Confident calls need PASS and depth >= 8; "not covered" means unknown, not absent.'}


CLINVAR_CLASSES = {'pathogenic': ('Pathogenic', 'Likely_pathogenic'), 'conflicting': ('Conflicting',),
                   'uncertain': ('Uncertain_significance',), 'risk_factor': ('risk_factor', 'risk_allele'),
                   'drug_response': ('drug_response',), 'protective': ('protective',), 'any_classified': None}
CONSEQUENCES = {'loss_of_function': None, 'missense': ('missense',), 'splice': ('splice_donor', 'splice_acceptor', 'splice_region'),
                'protein_altering': ('missense', 'inframe_insertion', 'inframe_deletion', 'stop_gained', 'frameshift',
                                     'start_lost', 'stop_lost', 'splice_donor', 'splice_acceptor')}


def t_find_variants(s: Scope, d: dict[str, Any], person: str, genes: list[str] | None = None, region: str | None = None,
                    clinvar: str | None = None, consequence: str | None = None, zygosity: str | None = None,
                    min_confidence: str | None = None, limit: int = 50) -> dict[str, Any]:
    ex = _explorer()
    from . import variants
    g, gates = s.person(person)
    db = kb.connect()
    regions, unknown = [], []
    if genes:
        spans = {}
        for r in ex._in(db, '''SELECT g.symbol, g.chrom, coalesce(min(e.start), g.start) AS s, coalesce(max(e.end), g.end) AS e
                               FROM genes g LEFT JOIN exons e ON e.transcript = g.mane WHERE g.symbol COLLATE NOCASE IN ({})
                               GROUP BY g.id ORDER BY g.mane IS NULL''', [x.upper() for x in genes]):
            spans.setdefault(r['symbol'].upper(), (r['chrom'], r['s'], r['e']))
        unknown = [x for x in genes if x.upper() not in spans]
        regions += list(spans.values())
    if region:
        reg = ex._parse_region(region)
        if not reg or reg[2] - reg[1] > 20_000_000:
            raise ToolError('region must look like 7:117000000-117400000 (GRCh38) and span at most 20 Mb')
        regions.append(reg)
    parts = []
    if clinvar:
        cls = CLINVAR_CLASSES[clinvar]
        parts.append('INFO/CLNSIG!="."' if cls is None else ' || '.join(f'INFO/CLNSIG~"{c}"' for c in cls))
    if consequence:
        parts.append(' || '.join(f'INFO/BCSQ~"{c}"' for c in CONSEQUENCES[consequence] or variants.LOF))
    if genes and not regions:
        raise ToolError(f'unknown gene symbol(s): {", ".join(unknown)}')
    if not regions and not parts:
        raise ToolError('give genes, a region, or a clinvar or consequence filter (a whole genome has ~5 million variants)')
    found = variants.query(g, regions or None, include=' && '.join(f'({p})' for p in parts) or None, pad=2000 if genes else 0)
    rank = {'high': 0, 'medium': 1, 'low': 2}
    keep = []
    for v in found:
        ex._annotate(v, False)
        if clinvar == 'pathogenic' and not v['clinvar']['plp']:
            continue
        if zygosity and v['zygosity'] != zygosity:
            continue
        if min_confidence and rank[v['confidence']] > rank[min_confidence]:
            continue
        keep.append(v)
    sens = {r['symbol'] for r in ex._in(db, 'SELECT symbol FROM explorer_gene_info WHERE sensitive = 1 AND symbol IN ({})',
                                        list({v['gene'] for v in keep if v['gene']}))}
    for v in keep:
        v['sensitive'] = v['gene'] in sens
    keep = _open_variants([v for v in keep if not _hidden(v, gates, True)], gates)  # before counting: a count must
    # not reveal them
    keep.sort(key=lambda v: (v['notable'] != 'clinvar_plp', v['notable'] != 'lof_unclassified', rank[v['confidence']],
                             core.CHROMS.index(v['chrom']) if v['chrom'] in core.CHROMS else 99, v['pos']))
    limit = max(1, min(limit, 200))
    return _lock_note(gates) | {'matching': len(keep), 'shown': min(limit, len(keep)), 'unknown_genes': unknown,
                                'variants': keep[:limit],
            'note': 'Sorted: ClinVar pathogenic first, then unclassified loss-of-function, then by call confidence. '
                    'Only variant positions are listed; a gene without a match may be reference or not covered '
                    '(use gene_details for coverage).'}


# -- family and couple

def t_family_relationships(s: Scope, d: dict[str, Any]) -> dict[str, Any]:
    if not s.family:
        raise _withheld('family')
    try:
        fam = json.loads((core.DATA / 'family' / 'family.json').read_text())
    except (OSError, ValueError):
        raise ToolError('the family analysis has not been run (it needs two or more genomes)') from None
    ids = set(s.people)
    sibs = []
    for x in fam.get('siblings', []):
        if {x['a'], x['b']} <= ids:
            share = {}
            for side in ('paternal', 'maternal'):
                segs = (x.get(side) or {}).get('segments') or []
                total = sum(z['end'] - z['start'] for z in segs) or 1
                share[f'{side}_copy_shared'] = round(sum(z['end'] - z['start'] for z in segs if z['shared']) / total, 3)
            sibs.append({'a': s.name(x['a']), 'b': s.name(x['b']), **share})
    return {'relationships': _relationships(s), 'siblings_inheritance': sibs,
            'pairs': [{'a': s.name(p['a']), 'b': s.name(p['b']), 'relationship': p.get('relationship'),
                       'kinship': p['kinship'], 'ibs0': p.get('ibs0')} for p in fam.get('pairs', []) if {p['a'], p['b']} <= ids],
            'trio_mendelian_error_rates': {s.name(t['child']): t.get('error_rate') for t in fam.get('trios', [])
                                           if {t['child'], t['father'], t['mother']} <= ids},
            'note': 'Kinship 0.25 = parent-child or full siblings, 0.125 = second degree, ~0 = unrelated.'}


def _couple(s: Scope, a: str, b: str) -> tuple[core.Genome, core.Genome]:
    if not s.couple:
        raise _withheld('couple')
    (ga, _), (gb, _) = s.person(a), s.person(b)
    if {ga.sex, gb.sex} != {'male', 'female'}:
        raise ToolError('the couple tools model a biological father and mother: choose one male and one female genome')
    return (ga, gb) if ga.sex == 'male' else (gb, ga)


def t_couple_report(s: Scope, d: dict[str, Any], partner_a: str, partner_b: str) -> dict[str, Any]:
    from . import couple
    _couple(s, partner_a, partner_b)
    try:
        r = couple.couple_api(None, partner_a, partner_b)
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = {k: r.get(k) for k in ('summary', 'background', 'partners', 'lineages', 'conditions', 'traits', 'method',
                                 'limitations')}  # never 'validation': it is about their children
    if s.family:  # the coefficient itself is a family comparison; the conditions already say whether they are related
        out['kinship'] = r.get('kinship')
    both = all('prs' in s.people[p] for p in (partner_a, partner_b))
    out['polygenic_spreads'] = ([{k: v for k, v in x.items() if k != 'parents_z' or both} for x in r.get('scores') or []]
                                if s.couple_prs or both else f'withheld: {UNLOCK["prs"]} not unlocked')
    gates = s.people[partner_a] & s.people[partner_b]  # a shared result: both must have unlocked it
    return redact(out, gates) | _lock_note(gates)


def t_child_genotype_odds(s: Scope, d: dict[str, Any], partner_a: str, partner_b: str,
                          variants: list[str]) -> dict[str, Any]:
    """Exact child genotype distributions at the given sites, by the child's sex; sites within 1 Mb of each other are
    combined as whole parental haplotypes (phased by transmission when a parent's own parents are in Mendel)."""
    from . import couple
    father, mother = _couple(s, partner_a, partner_b)
    db = kb.connect()
    gates = [s.people[partner_a], s.people[partner_b]]
    sites, label, errors, out = [], {}, [], []
    for spec in variants[:20]:
        try:
            ss, _ = _sites(db, spec)
        except ToolError as e:
            errors.append(str(e))
            continue
        for st in ss:
            lock = _site_lock(db, st, _genes_at(db, [st])[st], gates)  # before any genotype is read
            if lock:
                out.append({'variant': spec, 'result': str(_withheld(lock))})
                continue
            if st[3] is None:  # position only: every variant either partner has that starts here, SNVs and indels
                found = sorted({rec for g in (father, mother) for rec in _records_at(g, st[0], st[1])})
                if not found:
                    errors.append(f'{spec}: neither partner has a variant call starting here, so where covered every '
                                  'child would have the reference allele')
                    continue
                expanded = [(st[0], st[1], r, a) for r, a in found]
            else:
                expanded = [st]
            for x in expanded:  # each allele of an rsID or position is its own variant
                sites.append(x)
                label[x] = spec if len(ss) == 1 and len(expanded) == 1 else f'{spec} {x[2]}>{x[3]}'
    genes = _genes_at(db, sites)
    sites = sorted(sites, key=lambda x: (core.CHROMS.index(x[0]), x[1]))
    hf, hm = couple.phase(father, sites), couple.phase(mother, sites)
    at = {}
    for x in sites:
        at.setdefault(x[:2], []).append(x)
    for h in (hf, hm):  # alleles at one position are one locus: a parent's different alts sit on opposite copies
        for same in (v for v in at.values() if len(v) > 1):
            used = {i for x in same if isinstance(h.get(x), tuple) for i in (0, 1) if cast(tuple[int, int], h[x])[i]}
            for x in (x for x in same if h.get(x) == 'het'):
                free = next((i for i in (0, 1) if i not in used), None)
                if free is not None:
                    h[x], used = ((1, 0) if free == 0 else (0, 1)), used | {free}
    groups = []  # haplotype blocks: sites within 1 Mb of the block's first site, at most 8
    for st in sites:
        first = groups[-1][0] if groups else None
        if (first and first[0] == st[0] and st[1] - first[1] <= 1_000_000 and len(groups[-1]) < 8
                and st[0] not in ('Y', 'MT')):
            groups[-1].append(st)
        else:
            groups.append([st])
    for grp in groups:
        said = {(who, x): _call(g, x) for who, g in (('father', father), ('mother', mother)) for x in grp}
        row: dict[str, Any]
        row = {'variants': [f'{label[x]} ({x[0]}:{x[1]}:{x[2]}:{x[3]}, {", ".join(genes[x]) or "intergenic"})' for x in grp],
               **{who: {label[x]: said[(who, x)].get('genotype') or said[(who, x)]['state'] for x in grp}
                  for who in ('father', 'mother')}}
        c = grp[0][0]
        if c in ('Y', 'MT'):
            h = hf if c == 'Y' else hm
            x = h.get(grp[0])
            row['child'] = ('unknown: no confident call in the transmitting parent' if x is None else
                            {'sons' if c == 'Y' else 'every child': f'{x[0]} cop{"y" if x[0] == 1 else "ies"} of the alt allele'
                             + (' (daughters have no Y)' if c == 'Y' else ' (mitochondria come from the mother)')})
            out.append(row)
            continue
        unsure = [x for x in grp if hf.get(x) is None or hm.get(x) is None]  # set aside, not the whole block
        if unsure:
            row['not_worked_out'] = {label[x]: 'a partner lacks a confident call here (PASS, depth >= 8, no indel in a '
                                               'repeat)' for x in unsure}
            grp = [x for x in grp if x not in unsure]
            if not grp:
                out.append(row)
                continue
        gf, gm = couple._gametes([hf.get(x) for x in grp]), couple._gametes([hm.get(x) for x in grp])
        assert gf is not None and gm is not None  # the sites without a call were set aside
        for sex, key in (('female', 'daughters'), ('male', 'sons')):
            dist = {}
            for a, pa in gf:
                for b, pb in gm:
                    dos = couple._child_dosages(grp, a, b, sex)
                    k = tuple(dos[x] for x in grp)
                    dist[k] = dist.get(k, 0) + pa * pb
            marg = {label[x]: {f'{n} alt': round(sum(p for k, p in dist.items() if k[i] == n), 4)
                               for n in range(3) if any(k[i] == n for k in dist)} for i, x in enumerate(grp)}
            row[key] = {'per_variant': marg}
            if len(grp) > 1:
                row[key]['combinations'] = [{'alt_copies': dict(zip([label[x] for x in grp], k)), 'p': round(p, 4)}
                                            for k, p in sorted(dist.items(), key=lambda kv: -kv[1])[:10]]
        if c == 'X' and not all(core.in_par(*x[:2]) for x in grp):
            row['note'] = 'X-linked: sons get their only X from the mother; daughters get one X from each parent.'
        if any(hf.get(x) == 'het' or hm.get(x) == 'het' for x in grp) and len(grp) > 1:
            row['phase'] = ('a parent is heterozygous at more than one site with unknown phase: every pairing is weighed '
                            'equally, which ignores linkage disequilibrium')
        out.append(row)
    return {'results': out, 'errors': errors,
            'note': 'Exact Mendelian chances per pregnancy from the partners\' confident genotypes; de novo changes '
                    'and untested variants are not included.'}


# -- the couple planner page (planner mode: the question was asked from it)

PLANNER = """

<planner>
The user is on Mendel's couple planner page for {father} (father, id {f}) and {mother} (mother, id {m}) and wants polygenic tendencies for their possible children. Research which traits or conditions fit the request and add the well-supported ones to the page with add_to_planner (at most {n} at this depth). Mendel works out each spread exactly; you choose the traits and explain them.
1. Find candidates. Mendel's curated polygenic scores fit best where one matches: {curated}. Otherwise find GWAS Catalog trait or condition ids with search_knowledge, preferring the specific trait the user means over broad parent terms.
2. Check the evidence for each in the literature: how heritable the trait is, how large and recent its genome-wide studies are, and how well polygenic scores for it work in people of the couple's ancestry. scan_trait on each partner shows the strongest associated variants they carry, if that helps the explanation.
3. Call add_to_planner for each trait with reasonable evidence, with an explanation for someone new to genetics. Skip traits whose genetics are weak or unreplicated. Intelligence, cognitive ability, educational attainment and income are not offered.
4. Then answer briefly: what you added and why, what you left out and why, and how to read the cards. Do not repeat each card's numbers: they are on the page.
Already on the page: {shown}.
</planner>"""


def _planner_brief(job: Job) -> str:
    from . import prs
    s = job.scope
    assert s.planner and job.shown is not None  # only for a question asked from the couple planner
    f, m = s.planner
    curated = [f"{x['id']} {x['trait']}" for x in prs.catalog()['scores']
               if 'alzheimer' not in x['trait'].lower() or 'apoe' in s.couple_gates]
    return PLANNER.format(father=s.name(f), mother=s.name(m), f=f, m=m, n=job.depth['traits'], curated='; '.join(curated),
                          shown=', '.join(job.shown) or 'nothing yet')


def t_add_to_planner(s: Scope, d: dict[str, Any], trait_id: str, explanation: str) -> dict[str, Any]:
    """Work out one trait's spread among the couple's possible children and show it on the planner page."""
    from . import couple
    if not s.planner:
        raise ToolError('add_to_planner works only when the question comes from the couple planner')
    f, m = s.planner
    if not (s.couple_prs or all('prs' in s.people[p] for p in s.planner)):
        raise _withheld('prs')
    if len(s.added) >= d['traits']:
        raise ToolError(f"{d['traits']} traits have been added, the most for this depth: write the answer now.")
    try:
        r = couple.tendency(s.genomes[f], s.genomes[m], trait_id.strip(), frozenset(s.couple_gates))
    except (KeyError, ValueError) as e:
        raise ToolError(str(e).strip("'\"")) from None
    if r.get('locked'):  # the page shows the same lock
        raise _withheld(r['locked'], r['trait'])
    s.added.append(trait_id)
    nd = statistics.NormalDist()
    pc = lambda z: round(100 * nd.cdf(z))  # noqa: E731
    q = r['child_z']
    both = all('prs' in s.people[p] for p in s.planner)  # each partner's own position needs their own unlock
    keep = ('id', 'trait', 'kind', 'applies_to', 'about', 'mean', 'sd', 'child_z', 'p_top10', 'child_risk', 'sites',
            'coverage', 'reference', 'source', 'caveats') + (('parents_z',) if both else ())
    return {'summary': f"{r['trait']}: half of the possible children between the {pc(q['p25'])}th and {pc(q['p75'])}th "
                       f"percentile, the middle child at the {pc(q['p50'])}th",
            **{k: r[k] for k in keep if k in r},
            'note': 'Now shown on the page with your explanation. z is against the reference group (0 = average, '
                    '1 = one standard deviation above); child_z gives the children\'s 5th to 95th percentiles.',
            '_planner': {**r, 'why': explanation.strip()}}


# -- exploratory mode: hypotheses tested with Mendel's statistics (mendel/stats.py), shown as charts (figure events)

def t_run_statistical_test(s: Scope, d: dict[str, Any], test: str, hypothesis: str, **args: Any) -> dict[str, Any]:
    from . import stats
    try:
        r = stats.run(test, args)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as e:
        raise ToolError(f'{test}: {e}') from None
    fig = r.pop('figure') | {'by': 'mendel', 'hypothesis': hypothesis}  # for the page; the model gets the numbers
    return {'hypothesis': hypothesis, **r, '_figures': [fig]}


def t_test_trait_burden(s: Scope, d: dict[str, Any], person: str, trait_id: str,
                        alternative: str = 'two-sided') -> dict[str, Any]:
    """Whether a person carries more (or fewer) of a trait's GWAS risk alleles than the study population would: the
    couple planner's score for the trait (couple.gwas_sites) against its Hardy-Weinberg expectation from the allele
    frequencies the study reported, weighted by the reported effects and as a plain count of risk alleles."""
    from . import couple, stats
    g, gates = s.person(person)
    if 'prs' not in gates:  # a score against a reference population is a polygenic score
        raise _withheld('prs', g.name)
    db = kb.connect()
    try:
        label, lock, st, items, beta = couple.gwas_sites(db, trait_id.strip(), gates)
    except ValueError as e:
        raise ToolError(str(e).strip("'\"")) from None
    if lock:
        raise _withheld(lock, f'{g.name} and {label}')
    assert st is not None  # gwas_sites() names the study whenever nothing is locked
    _explorer()._genotype(g, db, items)
    used = [i for i in items if couple._counted(i)]
    if len(used) < 3:
        raise ToolError(f"Too few of the {label} variants could be read confidently in {g.name}'s genome.")
    tests = {}
    for kind, w in (('weighted', lambda i: i['w']), ('count', lambda i: 1)):
        obs, exp = sum(w(i) * i['risk_count'] for i in used), sum(w(i) * 2 * i['raf'] for i in used)
        sd = math.sqrt(sum(w(i) ** 2 * 2 * i['raf'] * (1 - i['raf']) for i in used))
        tests[kind] = (obs, exp, sd, stats.run('z', {'value': (obs - exp) / sd, 'alternative': alternative}))
    obs, exp, sd, r = tests['weighted']
    cnt, cexp, csd, rc = tests['count']
    zz, pct = r['statistic']['z'], r['effect']['percentile']
    top = sorted(used, key=lambda i: -abs(i['w'] * (i['risk_count'] - 2 * i['raf'])))[:12]
    name = lambda i: f"rs{i['rsid']}" if i.get('rsid') else f"{i['chrom']}:{i['pos']}"  # noqa: E731
    site = lambda i: f"{name(i)} ({i['gene']})" if i.get('gene') else name(i)  # noqa: E731
    study = f"{st['author']} et al. {st['year']}"
    summary = (f"{g.name}'s {label} risk alleles, weighted by their effects: z = {zz:.2f}, the {pct:.0f}th percentile "
               f"of the study population ({stats._pv(r['p_value'])}, {alternative}); as a plain count, {cnt} carried "
               f"against {cexp:.1f} expected at {len(used)} sites (z = {rc['statistic']['z']:.2f}).")
    bars = [{'x': site(i)[:40], 'y': round(i['w'] * (i['risk_count'] - 2 * i['raf']) / sd, 3),
             'label': f"{i['genotype'] or '?'}: {i['risk_count']} of 2 risk alleles ({i['risk_allele']}), "
                      f"{i['raf']:.0%} in the study population",
             **({'hl': True} if i['w'] * (i['risk_count'] - 2 * i['raf']) > 0 else {})} for i in top]
    return {'hypothesis': f"{g.name} carries {'more' if alternative == 'greater' else 'fewer' if alternative == 'less' else 'more or fewer'} "
                          f"{label} risk alleles than the study population would",
            'test': 'z test of the risk-allele score against its Hardy-Weinberg expectation from the study allele '
                    'frequencies', 'trait': label, 'summary': summary, 'reading': r['reading'],
            'study': {'name': f"{study}, GWAS Catalog {st['accession']}", 'pmid': st['pmid'],
                      'url': f"https://www.ebi.ac.uk/gwas/studies/{st['accession']}", 'effect': 'beta' if beta else 'log odds ratio'},
            'sites': {'in_score': len(items), 'read_confidently': len(used)},
            'weighted_score': {'observed': round(obs, 4), 'expected': round(exp, 4), 'sd': round(sd, 4), 'z': zz,
                               'p_value': r['p_value'], 'percentile': pct},
            'risk_allele_count': {'carried': cnt, 'expected': round(cexp, 2), 'sd': round(csd, 2),
                                  'z': rc['statistic']['z'], 'p_value': rc['p_value']},
            'sites_moving_the_score_most': [{'site': name(i), 'gene': i.get('gene'), 'risk_allele': i['risk_allele'],
                                             'genotype': i['genotype'], 'risk_count': i['risk_count'], 'raf': i['raf'],
                                             'weight': round(i['w'], 4), 'share_of_z': b['y']} for i, b in zip(top, bars)],
            'caveats': ["The expectation comes from the allele frequencies the study reported (usually people of European "
                        "ancestry): a genome of another ancestry can differ from it for that reason alone, so a significant "
                        "result may reflect ancestry rather than the trait. The plain count is the more exposed of the two "
                        "tests, as every site counts equally; when they disagree, suspect ancestry first.",
                        'Of lead variants within 250 kb only the strongest is used and the rest are treated as independent; '
                        'linkage between them would make the p-value too small.',
                        'It compares one genome with a population. These variants explain only part of how genes shape '
                        'the trait, so a high or low load is a tendency, not a prediction.'],
            '_figures': [r['figure'] | {'title': f"{g.name}'s {label} risk alleles against the study population",
                                        'x_label': "Standard deviations from the study population's average (z)",
                                        'by': 'mendel', 'caption': summary},
                         {'kind': 'bar', 'by': 'mendel', 'title': f'The {len(bars)} sites that move the score most',
                          'caption': f"Each bar is a site's share of the z score: its effect in {study} times how far "
                                     f"{g.name}'s count of risk alleles is from the population average there. Highlighted: "
                                     'sites that raise the score. All the sites together add up to the z score.',
                          'x_label': '', 'y_label': 'Share of the z score', 'hl_label': 'raises the score',
                          'series': [{'name': 'Share of the z score', 'points': bars}]}]}


def t_plot_figure(s: Scope, d: dict[str, Any], kind: str, title: str, caption: str, series: list[dict[str, Any]],
                  x_label: str = '', y_label: str = '', reference: float | None = None,
                  log_scale: bool = False) -> dict[str, Any]:
    from . import stats
    try:
        f = stats.ai_figure(kind, title, caption, series, x_label, y_label, reference, log_scale)
    except (ValueError, TypeError) as e:
        raise ToolError(f'plot_figure: {e}') from None
    return {'summary': f'Drew “{title}”', '_figures': [f | {'by': 'ai'}]}


# -- literature (Europe PMC: PubMed abstracts, preprints and open-access full text; free, no key)

def _scrub(s: Scope | None, text: str) -> str:
    """Search terms minus the names of everyone in Mendel, whole and in parts (searches leave the computer)."""
    names = {x for g in core.genomes() for x in (g.name, g.id)}
    for name in sorted(names | {p for n in names for p in re.split(r'[\s_-]+', n) if len(p) >= 3}, key=len, reverse=True):
        text = re.sub(rf'\b{re.escape(name)}\b', ' ', text, flags=re.I)
    return ' '.join(text.split())


def _get(url: str, timeout: float = 25) -> bytes:
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _paper(r: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
    pmid, doi = r.get('pmid'), r.get('doi')
    return {'title': r.get('title'), 'authors': (r.get('authorString') or '')[:150],
            'journal': ((r.get('journalInfo') or {}).get('journal') or {}).get('title') or r.get('journalTitle'),
            'year': r.get('pubYear'), 'type': ', '.join(((r.get('pubTypeList') or {}).get('pubType') or [])[:3]),
            'cited_by': r.get('citedByCount'), 'pmid': pmid, 'pmcid': r.get('pmcid'), 'doi': doi,
            'open_access': r.get('isOpenAccess') == 'Y',
            'url': f'https://pubmed.ncbi.nlm.nih.gov/{pmid}/' if pmid else f'https://doi.org/{doi}' if doi else
            f"https://europepmc.org/article/{r.get('source')}/{r.get('id')}",
            'abstract': ' '.join(re.sub(r'<[^>]+>', ' ', r.get('abstractText') or '').split())[:d['abstract']]}


SORTS = {'relevance': None, 'most_cited': 'CITED desc', 'newest': 'P_PDATE_D desc'}


def t_search_literature(s: Scope, d: dict[str, Any], query: str, sort: str = 'relevance', since_year: int | None = None,
                        limit: int = 8) -> dict[str, Any]:
    q = _scrub(s, query)
    if not q:
        raise ToolError('the query is empty once personal names are removed')
    if since_year:
        q = f'({q}) AND PUB_YEAR:[{since_year} TO 2100]'
    args = {'query': q, 'format': 'json', 'resultType': 'core', 'pageSize': max(1, min(limit, 20))}
    if SORTS[sort]:
        args['sort'] = SORTS[sort]
    data = json.loads(_get(f'{EPMC}/search?' + urllib.parse.urlencode(args)))
    papers = [_paper(r, d) for r in (data.get('resultList') or {}).get('result', [])]
    return {'query': q, 'hits': data.get('hitCount'), 'papers': papers}


def t_read_article(s: Scope, d: dict[str, Any], id: str) -> dict[str, Any]:
    x = id.strip()
    doi = x.removeprefix('https://doi.org/')
    q = (f'EXT_ID:{x} AND SRC:MED' if re.fullmatch(r'\d{1,9}', x) else f'PMCID:{x.upper()}' if re.fullmatch(r'PMC\d+', x, re.I)
         else f'DOI:"{doi}"' if re.fullmatch(r'10\.\d{4,9}/[^\s"]{1,200}', doi) and _scrub(s, doi) == doi else None)  # ids only
    if not q:
        raise ToolError('give a PMID (digits), a PMCID (PMC123) or a DOI')
    data = json.loads(_get(f'{EPMC}/search?' + urllib.parse.urlencode({'query': q, 'format': 'json',
                                                                       'resultType': 'core', 'pageSize': 1})))
    rows = (data.get('resultList') or {}).get('result', [])
    if not rows:
        raise ToolError(f'no article found for {x}')
    r = rows[0]
    out = _paper(r, {'abstract': 20000})
    if d['fulltext'] and r.get('pmcid') and r.get('isOpenAccess') == 'Y':
        try:
            root = ET.fromstring(_get(f"{EPMC}/{r['pmcid']}/fullTextXML", timeout=40))
            body = root.find('.//body')
            out['full_text'] = ' '.join(' '.join((body if body is not None else root).itertext()).split())[:d['fulltext']]
        except (OSError, ET.ParseError):
            out['full_text'] = None
    elif not d['fulltext']:
        out['note'] = 'full text is read at the Thorough and Expert depths'
    return out


def _link_key(url: str) -> tuple[str, str]:
    """One paper or page however it is linked: PubMed, Europe PMC and PMC links by id, DOIs, else the bare URL."""
    u = url.rstrip('.,;:')
    m = re.search(r'(?:pubmed\.ncbi\.nlm\.nih\.gov/|ncbi\.nlm\.nih\.gov/pubmed/|europepmc\.org/(?:abstract|article)/MED/)(\d+)', u, re.I)
    if m:
        return 'pmid', m.group(1)
    m = re.search(r'\b(PMC\d+)', u, re.I)
    if m:
        return 'pmc', m.group(1).upper()
    m = re.search(r'doi\.org/(10\.\d{4,9}/\S+)', u, re.I)
    if m:
        return 'doi', urllib.parse.unquote(m.group(1)).lower().rstrip('/')
    return 'url', re.sub(r'^https?://(www\.)?', '', u.split('#')[0]).rstrip('/').lower()


def _link_keys(text: str) -> set[tuple[str, str]]:
    """Every paper or page a tool result names: its links, and the PMIDs, PMCIDs and DOIs of its records."""
    keys = {_link_key(u) for u in LINK_RX.findall(text)}
    keys |= {('pmid', x) for x in re.findall(r'(?:"pmid":"?|PMID:? ?)(\d{1,9})', text)}
    keys |= {('pmc', x.upper()) for x in re.findall(r'\b(PMC\d+)\b', text, re.I)}
    return keys | {('doi', x.lower().rstrip('.')) for x in re.findall(r'"doi":"(10\.\d{4,9}/[^"]+)"', text)}


def unverified(answer: str | None, seen: set[tuple[str, str]]) -> list[str]:
    """The answer's links that nothing returned while answering (recalled rather than retrieved)."""
    return [u for u in dict.fromkeys(x.rstrip('.,;:') for x in LINK_RX.findall(answer or '')) if _link_key(u) not in seen]


HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    'get_results': t_get_results, 'search_knowledge': t_search_knowledge, 'gene_details': t_gene_details,
    'condition_details': t_condition_details, 'scan_trait': t_scan_trait, 'lookup_genotypes': t_lookup_genotypes,
    'find_variants': t_find_variants, 'family_relationships': t_family_relationships, 'couple_report': t_couple_report,
    'child_genotype_odds': t_child_genotype_odds, 'search_literature': t_search_literature,
    'read_article': t_read_article, 'add_to_planner': t_add_to_planner, 'run_statistical_test': t_run_statistical_test,
    'test_trait_burden': t_test_trait_burden, 'plot_figure': t_plot_figure,
}
PERSON = {'type': 'string', 'description': 'A person id from <people>.'}
VARIANTS = {'type': 'array', 'maxItems': 40, 'items': {'type': 'string'},
            'description': "rsIDs (e.g. 'rs4988235'), GRCh38 'chrom:pos:ref:alt' (e.g. '7:117559590:ATCT:A', "
                           "left-aligned as in ClinVar/gnomAD) or 'chrom:pos' (what is at that position)."}
TOOLS: list[dict[str, Any]] = [  # provider-neutral specs; providers convert them to their own tool format (the order stays fixed for caching)
    {'name': 'get_results',
     'description': "Read one of Mendel's finished analyses for a person. Call it first when the question is about "
                    "an existing finding or a whole area. Sections: 'overview' (data quality, sex, a summary of every "
                    "section), 'health' (ACMG secondary-findings genes and opt-in risk alleles such as Factor V Leiden "
                    "or HFE), 'carrier' (recessive and X-linked carrier screen, per gene: screened, partly, not "
                    "assessable), 'pgx' (medication response: star-allele diplotypes, phenotypes and CPIC/DPWG "
                    "guidance), 'traits' (appearance, taste, metabolism, blood group), 'haplogroups', 'ancestry', "
                    "'prs' (polygenic scores), 'roh' (runs of homozygosity). Results carry Mendel's evidence grades, "
                    'call quality and limitations.',
     'parameters': {'type': 'object', 'properties': {
         'person': PERSON, 'section': {'type': 'string', 'enum': list(SECTIONS)},
         'focus': {'type': 'string', 'description': 'Optional: only the entries that mention this text (a drug, gene or '
                                                    'trait), in full detail. Large sections are summarised without it.'}},
         'required': ['person', 'section']}},
    {'name': 'search_knowledge',
     'description': "Search Mendel's offline knowledge base: Mondo conditions, GenCC / ClinVar / MedlinePlus "
                    'gene-condition links, NCBI gene summaries, GWAS Catalog traits, rsIDs and regions. Use it to turn '
                    'a condition or trait name into an id for condition_details or scan_trait, or to find the genes '
                    'linked to something. Returns ranked hits {kind, key, label, snippet}.',
     'parameters': {'type': 'object', 'properties': {'query': {'type': 'string', 'description': 'A condition, trait, gene, rsID or region.'}},
                    'required': ['query']}},
    {'name': 'gene_details',
     'description': "One gene in one person: linked conditions (GenCC class, inheritance), the best-reviewed "
                    "pathogenic ClinVar variants and whether the person carries each, the person's protein-changing "
                    'or ClinVar-classified variants in and near the gene with call quality, how much of the coding '
                    "sequence was confidently sequenced (so 'not found' can be told from 'not assessed'), low-confidence "
                    'structural calls, and GWAS associations nearby with the genotypes. Use it for any specific gene.',
     'parameters': {'type': 'object', 'properties': {'person': PERSON, 'gene': {'type': 'string', 'description': 'HGNC symbol, e.g. CFTR.'}},
                    'required': ['person', 'gene']}},
    {'name': 'condition_details',
     'description': 'A condition (MONDO, OMIM or Orphanet id) or GWAS trait (EFO id) from search_knowledge, checked in '
                    "one person: every linked gene with evidence and inheritance, the person's notable variants in "
                    'them (ClinVar pathogenic / likely pathogenic and predicted loss of function), which genes were '
                    'fully, partly or not assessed, and genotypes at the strongest GWAS associations. Use it for "does '
                    'my DNA show anything for condition X" questions.',
     'parameters': {'type': 'object', 'properties': {'person': PERSON, 'condition_id': {'type': 'string', 'description': 'e.g. MONDO:0009061 or EFO:0003949.'}},
                    'required': ['person', 'condition_id']}},
    {'name': 'scan_trait',
     'description': 'Genome-wide scan for a trait or common condition: the GWAS Catalog associations (p < 5e-8) '
                    "mapped to the trait id, with the person's genotype and risk-allele count at each site (most "
                    'significant first, more sites at higher depths), the strongest effects the person carries and '
                    'totals against the reported allele frequencies. Use it for polygenic traits and common conditions '
                    '(eye colour, height, lactose intolerance, migraine, type 2 diabetes...).',
     'parameters': {'type': 'object', 'properties': {'person': PERSON, 'trait_id': {'type': 'string', 'description': 'An EFO / MONDO / other id from search_knowledge.'}},
                    'required': ['person', 'trait_id']}},
    {'name': 'lookup_genotypes',
     'description': "Exact genotypes of one or more people at specific variants, with what ClinVar and the GWAS "
                    'Catalog record there. Tells carried, confidently not carried (reference) and not covered apart. '
                    'rsIDs resolve through ClinVar and the GWAS Catalog; for others, find the GRCh38 position and '
                    'alleles first.',
     'parameters': {'type': 'object', 'properties': {'people': {'type': 'array', 'maxItems': 12, 'items': {'type': 'string'}, 'description': 'Person ids from <people>.'},
                                                     'variants': VARIANTS},
                    'required': ['people', 'variants']}},
    {'name': 'find_variants',
     'description': "Filter a person's variants across the whole genome or in genes / a region: by ClinVar class, "
                    'predicted consequence (MANE and other transcripts), zygosity and call confidence. Use it for '
                    'systematic scans, e.g. every ClinVar pathogenic variant genome-wide, loss-of-function variants in '
                    'a list of hearing-loss genes, or homozygous missense variants in a region. Sorted with ClinVar '
                    'pathogenic and high-confidence calls first.',
     'parameters': {'type': 'object', 'properties': {
         'person': PERSON,
         'genes': {'type': 'array', 'maxItems': 300, 'items': {'type': 'string'}, 'description': 'HGNC symbols (span of each gene +/- 2 kb).'},
         'region': {'type': 'string', 'description': 'GRCh38 chrom:start-end, at most 20 Mb.'},
         'clinvar': {'type': 'string', 'enum': list(CLINVAR_CLASSES)},
         'consequence': {'type': 'string', 'enum': list(CONSEQUENCES)},
         'zygosity': {'type': 'string', 'enum': ['het', 'hom', 'hemi']},
         'min_confidence': {'type': 'string', 'enum': ['high', 'medium', 'low']},
         'limit': {'type': 'integer', 'description': 'At most 200 (default 50).'}}, 'required': ['person']}},
    {'name': 'family_relationships',
     'description': 'Relationships between the people in this question as measured from their DNA (kinship, '
                    'parent-child trios, how much of each parental copy siblings share). Use it to explain inheritance '
                    'in the family or to reason about which parent a variant came from (then compare their genotypes '
                    'with lookup_genotypes).',
     'parameters': {'type': 'object', 'properties': {}}},
    {'name': 'couple_report',
     'description': "Mendel's couple planner for a male and a female partner: exact chances for a child for recessive, "
                    'X-linked and dominant conditions where variants were found, which genes were screened, curated '
                    'traits (ABO blood group, eye colour...) from whole parental haplotypes, lineages and the spread '
                    'of polygenic scores among possible children. Use it for any question about what their children '
                    'could inherit.',
     'parameters': {'type': 'object', 'properties': {'partner_a': PERSON, 'partner_b': PERSON}, 'required': ['partner_a', 'partner_b']}},
    {'name': 'child_genotype_odds',
     'description': "Exact chances of each genotype in a child of two partners at specific variants, for daughters and "
                    'sons separately (X, Y and mitochondrial inheritance handled; variants within 1 Mb combined as '
                    "whole haplotypes, phased by transmission when a partner's parents are in Mendel). Use it for "
                    'traits or variants that couple_report does not cover.',
     'parameters': {'type': 'object', 'properties': {'partner_a': PERSON, 'partner_b': PERSON, 'variants': VARIANTS},
                    'required': ['partner_a', 'partner_b', 'variants']}},
    {'name': 'search_literature',
     'description': 'Search the biomedical literature (Europe PMC: PubMed abstracts, preprints and open-access full '
                    'text) and get titles, journals, years, citation counts, PMIDs, DOIs and abstracts. Use general '
                    'scientific terms only. Europe PMC syntax works, e.g. \'"lactase persistence" AND '
                    'PUB_TYPE:"Review"\'.',
     'parameters': {'type': 'object', 'properties': {
         'query': {'type': 'string'}, 'sort': {'type': 'string', 'enum': list(SORTS)},
         'since_year': {'type': 'integer'}, 'limit': {'type': 'integer', 'description': 'At most 20 (default 8).'}},
         'required': ['query']}},
    {'name': 'read_article',
     'description': "Read one article's full abstract and, for open-access papers at the Thorough and Expert depths, "
                    'its full text. Use it to check the key claims you rely on.',
     'parameters': {'type': 'object', 'properties': {'id': {'type': 'string', 'description': 'PMID, PMCID or DOI.'}},
                    'required': ['id']}},
]
PLANNER_TOOLS: list[dict[str, Any]] = [  # offered only to questions asked from the couple planner page
    {'name': 'add_to_planner',
     'description': "Add a polygenic tendency to the couple planner page the user is looking at. Mendel works out the "
                    "exact spread of the trait among the couple's possible children (from a curated polygenic score, or "
                    'from the GWAS Catalog associations of the largest usable study of the trait) and shows it on the '
                    'page with your explanation; it returns what it computed. Never compute or estimate a spread '
                    'yourself.',
     'parameters': {'type': 'object', 'properties': {
         'trait_id': {'type': 'string', 'description': 'A curated score id (PGS…) from <planner>, or a trait or condition '
                                                       'id (EFO, MONDO, HP, OBA…) from search_knowledge.'},
         'explanation': {'type': 'string', 'maxLength': 1500,
                         'description': 'Shown on the card, for a reader new to genetics: 2-4 sentences in Markdown on what '
                                        'the trait is, how much genes matter for it compared with everything else, and '
                                        'how far to trust a polygenic estimate of it (size of the studies, ancestry), '
                                        'with inline links to sources you retrieved in this conversation.'}},
         'required': ['trait_id', 'explanation']}},
]
NUMBERS = {'type': 'array', 'maxItems': 2000, 'items': {'type': 'number'}}
ALTERNATIVE = {'type': 'string', 'enum': ['two-sided', 'greater', 'less'],
               'description': 'The side of H1, chosen before you look at the result (default two-sided).'}
EXPLORE_TOOLS: list[dict[str, Any]] = [  # offered only in the exploratory mode
    {'name': 'run_statistical_test',
     'description': "Test a hypothesis on numbers from this conversation's tool results. Mendel computes the test and "
                    'shows its chart to the user, and returns the statistic, p-value, effect size with 95% CI, how to '
                    'read it and the figure number. Tests and their inputs: binomial (successes, trials, p0; e.g. how '
                    'often an allele was passed on in a family, against 0.5); poisson (observed, expected: a count '
                    'against its expected number); chi_square (counts, expected_proportions; goodness of fit, e.g. '
                    'genotype counts against Mendelian ratios); fisher_exact (table [a, b, c, d] = rows group 1 '
                    '(yes, no) and group 2 (yes, no), labels [group 1, group 2, yes, no]); z (value, mean, sd: one value '
                    'against a reference distribution); t_test (x, and y for Welch\'s two-sample test, else mean for a '
                    'one-sample test); mann_whitney (x, y: rank test of two groups, exact for small samples); '
                    'correlation (x, y paired; method pearson or spearman); adjust_p (p_values with labels: '
                    'Benjamini-Hochberg and Bonferroni over every test of the question). labels name the categories, '
                    'groups or points; x_label and y_label the axes.',
     'parameters': {'type': 'object', 'properties': {
         'test': {'type': 'string', 'enum': ['binomial', 'poisson', 'chi_square', 'fisher_exact', 'z', 't_test',
                                             'mann_whitney', 'correlation', 'adjust_p']},
         'hypothesis': {'type': 'string', 'maxLength': 300, 'description': 'H1 in one sentence (H0: no such effect); '
                                                                          'shown with the chart.'},
         'alternative': ALTERNATIVE, 'successes': {'type': 'integer'}, 'trials': {'type': 'integer'},
         'p0': {'type': 'number'}, 'observed': {'type': 'integer'}, 'expected': {'type': 'number'}, 'counts': NUMBERS,
         'expected_proportions': NUMBERS, 'table': {**NUMBERS, 'maxItems': 4}, 'value': {'type': 'number'},
         'mean': {'type': 'number'}, 'sd': {'type': 'number'}, 'x': NUMBERS, 'y': NUMBERS,
         'method': {'type': 'string', 'enum': ['pearson', 'spearman']}, 'p_values': NUMBERS,
         'labels': {'type': 'array', 'maxItems': 2000, 'items': {'type': 'string'}},
         'x_label': {'type': 'string', 'maxLength': 80}, 'y_label': {'type': 'string', 'maxLength': 80}},
         'required': ['test', 'hypothesis']}},
    {'name': 'test_trait_burden',
     'description': "Test whether a person carries more (or fewer) of a trait's GWAS risk alleles than the population "
                    "of the trait's largest usable genome-wide study would; needs the person's polygenic scores "
                    'unlocked. Mendel builds the score as the couple planner does (the independent lead variants of '
                    'that study, weighted by their effects), reads the genotypes and compares the weighted score and '
                    'the plain count of risk alleles with their expectation from the allele frequencies the study '
                    'reported (z tests). Returns z, p, the percentile, the sites that move the score most and caveats, '
                    'and shows two charts.',
     'parameters': {'type': 'object', 'properties': {
         'person': PERSON, 'trait_id': {'type': 'string', 'description': 'An EFO / MONDO / other id from search_knowledge.'},
         'alternative': ALTERNATIVE}, 'required': ['person', 'trait_id']}},
    {'name': 'plot_figure',
     'description': "Draw a chart for the user from numbers in this conversation's tool results, to explain a finding: "
                    'bar (categories), line or scatter (a number on each axis), forest (estimates with 95% CIs, e.g. odds '
                    'ratios from studies). Never plot estimated or recalled numbers. Returns the figure number.',
     'parameters': {'type': 'object', 'properties': {
         'kind': {'type': 'string', 'enum': ['bar', 'line', 'scatter', 'forest']},
         'title': {'type': 'string', 'maxLength': 120},
         'caption': {'type': 'string', 'maxLength': 600, 'description': 'What the chart shows and where its numbers come '
                                                                        'from (which results or papers), in plain words.'},
         'series': {'type': 'array', 'maxItems': 6, 'items': {'type': 'object'},
                    'description': '1-6 series {name, points: [{x, y, lo, hi, label}]}: x is a category (bar; forest: the '
                                   'row) or a number (line, scatter); lo and hi a 95% CI; label a note for that point.'},
         'x_label': {'type': 'string', 'maxLength': 80}, 'y_label': {'type': 'string', 'maxLength': 80},
         'reference': {'type': 'number', 'description': 'A reference line on the value axis, e.g. 1 for odds ratios.'},
         'log_scale': {'type': 'boolean', 'description': 'A log value axis (ratios).'}},
         'required': ['kind', 'title', 'caption', 'series']}},
]
SPEC_BY_NAME = {t['name']: t for t in TOOLS + PLANNER_TOOLS + EXPLORE_TOOLS}
assert set(SPEC_BY_NAME) == set(HANDLERS)


def system(literature: str) -> str:
    return SYSTEM.replace('{literature}', literature)


# ---------------------------------------------------------------- routes

@route('GET', '/api/ai/status')
def status_route(h: Handler) -> dict[str, Any]:
    cfg = settings()
    out = {'provider': cfg.get('provider') or 'anthropic', 'providers': {},
           'depths': [{'id': k, 'label': v['label'], 'note': v['note'], 'cap': v['cap'], 'tools': v['tools']}
                      for k, v in DEPTHS.items()], 'default_depth': DEFAULT_DEPTH}
    for pid, mod_name in PROVIDERS.items():
        try:
            mod = get_provider(pid)
            out['providers'][pid] = {'label': mod.LABEL, **mod.status(cfg.get(pid) or {})}
        except ImportError as e:  # e.g. the anthropic SDK is not installed
            out['providers'][pid] = {'label': LABELS[pid], 'ready': False, 'models': [], 'missing': str(e),
                                     'problem': 'Start Mendel with the Anthropic SDK available: uv run --extra claude '
                                                'mendel serve (or pip install anthropic).'}
    return out


@route('POST', '/api/ai/settings')
def settings_route(h: Handler) -> dict[str, Any]:
    b = h.body_json()
    pid = b.get('provider')
    mod = get_provider(pid)
    assert isinstance(pid, str)  # get_provider() rejected anything else
    cfg = settings()
    new, note = mod.configure(dict(cfg.get(pid) or {}), b)
    cfg[pid], cfg['provider'] = new, pid
    save_settings(cfg)
    return {'saved': pid, 'note': note}


@route('DELETE', '/api/ai/settings')
def forget_route(h: Handler, provider: str = '') -> dict[str, str]:
    cfg = settings()
    if provider not in PROVIDERS:
        raise ValueError('unknown AI provider')
    cfg.pop(provider, None)
    save_settings(cfg)
    return {'forgotten': provider}


@route('POST', '/api/ai/models')
def models_route(h: Handler) -> dict[str, Any]:
    """Model ids an OpenAI-compatible endpoint offers (its /models list), for the settings form. A POST, so a page on
    another site cannot make Mendel call an address of its choosing."""
    b = h.body_json()
    provider, base_url = b.get('provider'), b.get('base_url') or ''
    if not isinstance(base_url, str):
        raise ValueError('bad address')
    mod = get_provider(provider)
    if not hasattr(mod, 'list_models'):
        raise ValueError('this provider has a fixed model list')
    return {'models': mod.list_models(dict(settings().get(provider) or {}), base_url)}


# ---------------------------------------------------------------- saved conversations

# The Ask page saves its conversation as it goes (web/src/ai.tsx), to be opened again from its list: to read, to go on
# with, or to show someone. A file per conversation in data/ai/conversations (readable by this user only, as the whole
# data folder), as the page has it: its turns, the genomes it is about (who), and the unlocks its questions were asked
# with (needs), which the page checks before it shows one.
CONVERSATIONS = AI_DIR / 'conversations'
CONVERSATION_ID = re.compile(r'[a-z0-9-]{8,64}')
MAX_CONVERSATION = 16 << 20  # bytes: an Expert answer's steps, figures and places included


def _conversation(cid: str) -> Path:
    if not CONVERSATION_ID.fullmatch(cid):
        raise KeyError(f'no conversation {cid}')
    return CONVERSATIONS / f'{cid}.json'


def _saved() -> Iterator[tuple[Path, dict[str, Any]]]:
    for f in CONVERSATIONS.glob('*.json'):
        try:
            yield f, json.loads(f.read_text())
        except (OSError, ValueError):  # removed meanwhile
            pass


@route('GET', '/api/ai/conversations')
def conversations_route(h: Handler) -> list[dict[str, Any]]:
    """The saved conversations, newest first, as the Ask page lists them (without their turns)."""
    out = [{k: c.get(k) for k in ('id', 'title', 'who', 'needs', 'questions', 'updated')} for _, c in _saved()]
    return sorted(out, key=lambda c: c['updated'] or '', reverse=True)


@route('GET', r'/api/ai/conversations/([\w-]+)')
def conversation_route(h: Handler, cid: str) -> Any:
    try:
        return json.loads(_conversation(cid).read_text())
    except FileNotFoundError:
        raise KeyError(f'no conversation {cid}') from None


@route('POST', r'/api/ai/conversations/([\w-]+)')
def save_conversation_route(h: Handler, cid: str) -> dict[str, str]:
    f, c = _conversation(cid), h.body_json(MAX_CONVERSATION)
    turns, who = c.get('turns'), c.get('who')
    if not (isinstance(turns, list) and turns and all(isinstance(t, dict) for t in turns) and isinstance(who, list)
            and who and all(isinstance(x, str) and is_genome(x) for x in who)):
        raise ValueError('a conversation needs its questions and the genomes it is about')
    c.update(id=cid, title=str(turns[0].get('q') or '')[:300], questions=len(turns),
             updated=datetime.datetime.now(datetime.UTC).isoformat(timespec='seconds'))
    CONVERSATIONS.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f'.{cid}.{secrets.token_hex(4)}.tmp')  # two saves at once never mix
    tmp.write_text(json.dumps(c, separators=(',', ':')))
    tmp.replace(f)
    return {'saved': cid}


@route('DELETE', r'/api/ai/conversations/([\w-]+)')
def delete_conversation_route(h: Handler, cid: str) -> dict[str, str]:
    _conversation(cid).unlink(missing_ok=True)
    return {'deleted': cid}


def forget(gid: str) -> None:
    """Delete the saved conversations about a genome (which is being deleted)."""
    for f, c in _saved():
        if gid in (c.get('who') or []):
            f.unlink(missing_ok=True)


def _pause(job: Job) -> None:
    """Keep a question that stopped before its answer, so it can go on (the newest PAUSED_MAX, for PAUSED_FOR seconds)."""
    with PAUSED_LOCK:
        now = time.time()
        for k in [k for k, j in PAUSED.items() if now - j.paused_at > PAUSED_FOR]:
            del PAUSED[k]
        job.paused_at = now
        PAUSED[job.id] = job
        while len(PAUSED) > PAUSED_MAX:
            PAUSED.popitem(last=False)


def _narrowed(was: Scope, now: Scope) -> bool:
    """Whether the viewer's people or unlocks (Scope) now allow less than a question was asked with."""
    return (set(now.people) != set(was.people) or any(not was.people[p] <= now.people[p] for p in was.people)
            or (was.family and not now.family) or (was.couple and not now.couple)
            or not was.couple_gates <= now.couple_gates or (was.couple_prs and not now.couple_prs))


def resume(body: dict[str, Any]) -> Job:
    """The question body['resume'] names, which stopped before its answer, to go on from its last completed step with
    everything it found so far (its transcript and tool results, budget, figures and retrieved links): only with the same
    provider, and while the viewer still allows all it was asked with (it keeps that scope). KeyError once it is gone."""
    jid, wait = body.get('resume'), time.time() + 30  # before any response: well within a browser's patience
    while True:  # one connection runs a question at a time
        with PAUSED_LOCK:
            job, running = PAUSED.pop(jid, None), RUNNING.get(jid)
            if running:  # the viewer lost it while it was still working: stop it at its next step (a request, a tool)
                running.gone = True
        if job or not running or time.time() > wait:
            break
        time.sleep(0.25)
    if job is None and running:
        raise ValueError('It is still finishing its last step. Try Continue again in a moment.')
    if job is None:
        raise KeyError('This answer can no longer be continued (it stopped over an hour ago, or Mendel was restarted). '
                       'Ask the question again.')
    try:
        if _narrowed(job.scope, Scope(body)) or body.get('provider', job.provider_id) != job.provider_id:
            raise ValueError('The AI provider, or something this question used, has changed or been locked since it '
                             'stopped, so it cannot go on with what it found. Unlock it again, or ask again.')
        cfg = settings().get(job.provider_id) or {}
        st = job.provider.status(cfg)
        if not st['ready']:
            raise ValueError(st['problem'] or 'this AI provider is not set up any more')
    except ValueError:
        _pause(job)  # still there once the viewer has put it right
        raise
    job.cfg, job.gone = cfg, False
    return job


@route('POST', '/api/ai/ask')
def ask_route(h: Handler) -> EllipsisType:
    lock, live, final, last = threading.Lock(), [], [''], [time.time()]

    def emit(event: dict[str, Any]) -> None:
        kind = event.get('type')
        if kind == 'text':
            live.append(event['text'])
        elif kind == 'turn':  # text before a tool call is a progress note; a 'final' turn's text is the answer
            final[0] = ''.join(live) if event.get('kind') == 'final' else final[0]
            live.clear()
        elif kind in ('cite', 'sources'):  # the provider's own web search and page reads
            job.seen |= _link_keys(json.dumps(event))
        elif kind == 'done':
            bad = unverified(final[0], job.seen)
            if bad:
                emit({'type': 'unverified', 'links': bad[:30]})
        line = (json.dumps(event, separators=(',', ':'), default=str) + '\n').encode()
        with lock:
            if job.gone:
                return
            try:
                h.wfile.write(line)
                h.wfile.flush()
                last[0] = time.time()
            except OSError:  # the viewer left, pressed Stop or the stream broke: stop at the next step (Job.check)
                job.gone = True

    body = h.body_json(1 << 18)  # history can be long
    job = resume(body) if body.get('resume') else Job(body, emit)  # 400 / 404 before anything streams
    job.emit = emit
    h.send_response(200)
    h.send_header('Content-Type', 'application/x-ndjson; charset=utf-8')
    h.send_header('Cache-Control', 'no-store')
    h.end_headers()
    h.close_connection = True
    emit({'type': 'job', 'id': job.id, 'resumed': bool(body.get('resume'))})  # the page can ask to go on with it
    quiet = threading.Event()

    def heartbeat() -> None:  # long thinking, slow look-ups and retries can be silent for minutes
        while not quiet.wait(HEARTBEAT / 2):
            if time.time() - last[0] >= HEARTBEAT:
                emit({'type': 'ping'})

    threading.Thread(target=heartbeat, daemon=True).start()
    job.started = time.time()
    with PAUSED_LOCK:
        RUNNING[job.id] = job
    try:
        job.provider.run(job, emit)
    except Interrupted:  # the viewer has gone: nothing more is spent, and it can go on later
        pass
    except Exception as e:  # the stream has started: report it in the stream
        traceback.print_exc()
        emit({'type': 'error', 'reason': job.provider.reason(e)})
    finally:
        quiet.set()
        job.elapsed += time.time() - job.started
        if not job.finished and job.saved:
            _pause(job)
        with PAUSED_LOCK:
            RUNNING.pop(job.id, None)
    return ...


if __name__ == '__main__':
    # self-check of the consent rules against the genomes on this machine (python3 -B -m mendel.ai); each case is a
    # leak found in review: it must stay closed whatever the data
    from . import api  # noqa: F401  (routes and modules)
    ids = {g.id: g for g in core.genomes() if g.meta.get('status') == 'ready'}
    assert len(ids) >= 2, 'needs two or more imported genomes'
    one = next(iter(ids))
    locked = Scope({'people': {i: ['ai'] for i in ids}, 'family': False, 'couple': True})
    d = DEPTHS['quick']
    sites = lambda r: r['sites_by_significance']  # noqa: E731
    assert not any(i.get('gene') in APOE_GENES for i in sites(t_scan_trait(locked, d, one, 'EFO:0004611'))), 'APOE via LDL'
    assert any(i.get('rsid') == 'rs12913832' for i in sites(t_scan_trait(locked, d, one, 'EFO:0003924'))), 'eye colour SNP'
    assert 'melanoma' not in json.dumps(t_scan_trait(locked, d, one, 'EFO:0003924')).lower(), 'melanoma at an eye colour site'
    for trait in ('MONDO:0007803', 'MONDO:0100545', 'OBA:2050200', 'EFO:0010819'):  # sensitive, broad parent, proxies
        try:
            t_scan_trait(locked, d, one, trait)
            raise AssertionError(f'{trait} not withheld')
        except ToolError:
            pass
    f = t_find_variants(locked, d, one, genes=['BRCA2'], clinvar='any_classified')
    assert f['matching'] == 0 and f.get('locked'), 'a count reveals BRCA2 results'
    assert 'BRCA1' not in json.dumps(t_gene_details(locked, d, one, 'NBR2')['person']), "a neighbour's variants"
    assert not any('possibly_affected' in json.dumps(t_get_results(locked, d, i, 'carrier', f)) for i in ids
                   for f in (None, 'MEFV')), "the carrier table names an opt-in 'possibly affected' result"
    for i in ids:  # opt-in genes stay withheld, and no count tells of an opt-in result
        c = t_get_results(locked, d, i, 'carrier')
        assert {'GBA1', 'ABCD1', 'FMR1'} <= set(c['genes']['by_status'].get('withheld', '').split(', ')), f'carrier genes ({i})'
        assert not FURTHER.search(c['summary']) and not {'carrier', 'possible_carrier'} & set(c['counts']), f'carrier counts ({i})'
        ov = t_get_results(locked, d, i, 'overview')['sections']['carrier']
        assert not FURTHER.search(ov or '') and NONE_FOUND not in (ov or ''), f'carrier summary in the overview ({i})'
        for gene in ('ARFRP1', 'TCTN3', 'RELB', 'MEFV'):  # no total that counts hidden variants
            p = t_gene_details(locked, d, i, gene)['person']
            assert p['variant_count'] == len(p['listed_variants']) + p['not_listed']['count'], f'{gene} counts ({i})'
    assert _open_sv(kb.connect(), [{'type': 'LOH', 'chrom': '1', 'start': 1, 'end': 2}], {'ai'}) == [], 'LOH without roh'
    assert isinstance(t_gene_details(locked, d, one, 'ALDH2')['gwas_nearby'], str), 'GWAS near a gene without health'
    healthy = Scope({'people': {one: ['ai', 'health']}, 'family': False, 'couple': False})  # APOE still locked
    gw = t_gene_details(healthy, d, one, 'BIN1')['gwas_nearby']['items']
    assert not any(APOE_RX.search(x or '') for i in gw for x in [i.get('trait'), *i['traits']]), 'Alzheimer GWAS near BIN1'
    assert 'dementia' not in json.dumps(t_gene_details(healthy, d, one, 'GBA1')['person']).lower(), 'dementia in ClinVar text'
    assert _label_need('Frontotemporal dementia') == {'apoe', 'health'} and _label_need("Alzheimer's disease") == {'apoe'}
    assert _label_need('Cognitive impairment') == {'apoe'} and _sensitive_traits()['HP:0100543'] == {'apoe'}, 'exact names'
    assert not any(_label_need(x) for x in ('Memory performance', 'Cognitive impairment at age 10 following preterm birth',
                                            'Non-chemotherapy drug induced agranulocytosis', 'Amyloid beta A4 protein',
                                            'Tamoxifen response', 'microtubule associated protein tau')), 'open labels'
    assert not _label_need('Non-cancer illness code, self-reported: cholecystitis'), "'non-cancer' is not cancer"
    known = json.dumps(t_lookup_genotypes(locked, d, [one], ['rs8070723', 'rs1047781'])).lower()
    assert 'supranuclear' not in known and 'antigen 19-9' not in known, 'study names locked by their trait ids'
    apoe_only = Scope({'people': {one: ['ai', 'apoe']}, 'family': False, 'couple': False})
    try:  # a trait page needs health for a sensitive name, in condition_details as in scan_trait
        t_condition_details(apoe_only, d, one, 'EFO:1001870')
        raise AssertionError('late-onset Alzheimer disease shown without health')
    except ToolError:
        pass
    assert 'at least' in t_gene_details(locked, d, one, 'CSMD1')['person']['summary'], 'a capped count is a lower bound'
    big = json.loads(fit({'locked': LOCKED_NOTE.format('health findings'), 'summary': 'x. ' * 150, 'items': ['y' * 300] * 300},
                         12000))
    assert big['locked'] == LOCKED_NOTE.format('health findings') and len(big['summary']) == 450, 'consent note cut'
    for rs, need in ((9994623, 'apoe'), (13110077, 'health')):  # psychosis in Alzheimer disease; Parkinson's atrophy
        row = kb.connect().execute('SELECT chrom, pos FROM explorer_gwas WHERE rsid = ?', (rs,)).fetchone()
        assert not row or need in _study_needs(row['chrom'], row['pos']), f"rs{rs}: a study's own name"
    assert unverified('[a](https://pubmed.ncbi.nlm.nih.gov/1/) [b](https://doi.org/10.1/X) '
                      '[c](https://doi.org/10.1016/S0002-9297(07)62954-1)', {('pmid', '1'), ('doi', '10.1016/s0002-9297(07)62954-1')}
                      ) == ['https://doi.org/10.1/X'], 'link check'
    big = fit({'a': ['x' * 50] * 500, 'b': 'y'}, 12000)
    assert len(big) <= 12000 and 'Shortened to fit' in json.loads(big)['shortened'], 'shortening is announced'
    scored = Scope({'people': {one: ['ai', 'prs']}, 'family': False, 'couple': False})  # health and APOE locked
    for gs, trait in ((locked, 'MONDO:0005277'), (scored, 'MONDO:0007254'), (scored, 'EFO:0004337')):
        try:  # a burden is a polygenic score; breast cancer needs health; intelligence is not offered
            t_test_trait_burden(gs, d, one, trait)
            raise AssertionError(f'{trait} burden tested')
        except ToolError:
            pass
    ldl = t_test_trait_burden(scored, d, one, 'EFO:0004611')
    assert not any(x['gene'] in APOE_GENES for x in ldl['sites_moving_the_score_most']), 'APOE in an LDL burden'
    look = t_lookup_genotypes(locked, d, [one], ['rs429358', 'rs6733839', 'rs4988235'])['results']
    assert [isinstance(x['genotypes'], str) for x in look] == [True, True, False], 'APOE / BIN1 / lactase look-ups'
    assert 'genotypes' in fit(t_lookup_genotypes(locked, d, [one], ['rs4988235']), d['chars']), 'genotypes dropped'
    def section(i: str, k: str, f: str | None) -> dict[str, Any] | str:
        try:
            return t_get_results(locked, d, i, k, f)
        except ToolError as e:  # a locked section is withheld whole
            return str(e)
    for i in ids:  # nothing from the parents' genomes, and no relative named, without the family consent
        txt = json.dumps([section(i, k, f) for k in SECTIONS for f in (None, 'a')], default=str).lower()
        assert not re.search(r"from your (father|mother)|parents' genomes|phased with both parents|parents are not in "
                             r'mendel|carrier_variants|"(origin|seen_in|inherited_from|transmitted_to)"', txt), f'family data ({i})'
        assert not [j for j in ids if j != i and re.search(rf'\b{j}\b', txt)], f'relatives named ({i})'
    sexes = {g.sex: i for i, g in ids.items()}
    if {'male', 'female'} <= set(sexes):
        a, b = sexes['male'], sexes['female']
        odds = t_child_genotype_odds(locked, d, a, b, ['19:44908684', 'rs429358'])
        assert all('Withheld' in x.get('result', '') for x in odds['results']) and not odds['errors'], 'APOE via child odds'
        try:
            c = json.dumps(t_couple_report(locked, d, a, b))
            assert 'validation' not in c and 'parents_z' not in c, "the children's and partners' scores"
        except ToolError:  # e.g. first-degree relatives
            pass
        from . import couple
        try:  # the planner adds nothing behind a locked section, and never the partners' own scores
            pl = Scope({'people': {a: ['ai'], b: ['ai']}, 'family': False, 'couple': True, 'couple_gates': ['prs']})
            pl.planner = couple.partners(a, b)[0].id, couple.partners(a, b)[1].id
            for trait in ('MONDO:0007254', 'PGS002280', 'EFO:0004337'):  # breast cancer, Alzheimer disease, intelligence
                try:
                    t_add_to_planner(pl, d, trait, 'x')
                    raise AssertionError(f'{trait} added to the planner')
                except ToolError:
                    pass
            assert 'parents_z' not in t_add_to_planner(pl, d, 'MONDO:0005277', 'x'), "the partners' own scores"
        except ValueError:  # e.g. first-degree relatives
            pass
    print('PASS consent rules hold for', ', '.join(ids))
