"""Genome explorer: offline search over conditions, genes and GWAS traits, plus gene / condition / region views that
overlay one person's variants, coverage and GWAS genotypes (not a per-genome module: kb_step builds the explorer_*
tables, the routes below serve /api/search, /api/gene, /api/condition, /api/region). search(q) returns a ranked list of
{kind: condition|gene|trait|variant|region, key, label, snippet} (variant and region hits add chrom, start, end);
exact symbol, rsID, region and ontology-id matches come first, then exact condition/trait names and synonyms, gene
aliases, and FTS5 bm25 with the genes linked to the best matching conditions. gene(symbol, gid=None), condition(cid,
gid=None) and region(gid, chrom, start, end) return the envelope {summary, items, limitations, sources}: items are the
person's variants in the shared variant shape plus tier (variants.tier), evidence (ClinVar call with stars and/or
'predicted loss of function on the MANE transcript'), notable ('clinvar_plp' | 'lof_unclassified' = MANE loss of
function without a ClinVar pathogenic or benign call, at any call quality: check confidence | None), litvar URL and
sensitive; condition items are only the notable ones and add link {gene, gencc, moi}. gene adds gene {symbol, name,
ensembl, ncbi, hgnc, omim, chrom, start, end, strand, biotype, synonyms, summary, summary_source, summary_url,
reviewed}, transcript {id, strand, start, end, exons, cds} (MANE Select, sorted 1-based [start, end] pairs) or None,
conditions [{id, name, gencc (strongest GenCC class), rank (0-2 Definitive/Strong/Moderate, 3 causal ClinVar or
MedlinePlus link (incl. GenCC Supportive confirmed by either), 4 other Supportive or ClinVar modifier links, 5 Limited,
7-9 Disputed/Refuted/no relationship; <= 3 counts as established), moi, submitters [{submitter, classification, moi,
date}], clinvar ('causal'|'modifier, susceptibility or response'|None), medlineplus, sensitive}], clinvar {counts {plp,
plp_2stars, conflicting, other}, top [{vid, chrom, pos, ref, alt, rsid, sig, stars, conditions, type, url, carried}],
url}, gwas {items, associations, sites, window, sensitive}, links {name: url}, sensitive, and with a genome coverage
{cds_bp, certified_fraction, paralog_fraction} (or None), status and status_note (as for condition genes),
variant_count, truncated (items capped at 5000, keeping ClinVar and exonic/splice variants first), structural [{caller,
type, chrom, start, end, filter, gt, cn, confidence}], and carried on the ClinVar top list (True | False = confidently
reference or another allele | None = not assessed). condition adds condition {id, kind: condition|trait, name,
synonyms, xrefs, summary, summary_source, summary_url, reviewed, inheritance, sensitive, related}, genes [{symbol, name,
chrom, gencc, rank, moi, submitters, clinvar, medlineplus, sensitive, pubmed} + with a genome coverage, status
(variant_noted | not_found: >= 95% of the MANE CDS confidently called, <= 20% paralogous and no curated limit such as
repeat expansions or copy-number changes | partly_assessed | not_assessed | not_scanned) and note (why not fully
assessed, or None)], gwas and links. region adds region {chrom, start, end}, genes [{symbol, name, biotype, start,
end}] and truncated. GWAS items (best association per site, p < 5e-8, up to 200 sites) are {rsid, chrom, pos, ref,
risk_allele, p_value, or_beta, ci, raf, trait, efo, efo_label, study, pmid, author, year, n, traits, url, litvar} plus,
with a genome, genotype, risk_count (None when strand-ambiguous or not called) and note, dp, filter.
"""
import collections
import csv
import functools
import gzip
import io
import json
import math
import os
import re
import sqlite3
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Collection, Iterable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import core, kb, variants
from .server import Handler, route

SRC = core.RES / 'kbsrc'
GWAS_ZIP = 'gwas-catalog-associations_ontology-annotated-full.zip'
FILES = {  # key: (official URL, local copy)
    'mondo': ('https://purl.obolibrary.org/obo/mondo.obo', SRC / 'mondo' / 'mondo.obo'),
    'gencc': ('https://thegencc.org/download/action/submissions-export-tsv?format=new', SRC / 'gencc_submissions.tsv'),
    'clinvar': ('https://ftp.ncbi.nlm.nih.gov/pub/clinvar/gene_condition_source_id', SRC / 'gene_condition_source_id'),
    'medlineplus': ('https://medlineplus.gov/download/ghr-summaries.xml', SRC / 'ghr-summaries.xml'),
    'gene_info': ('https://ftp.ncbi.nlm.nih.gov/gene/DATA/GENE_INFO/Mammalia/Homo_sapiens.gene_info.gz',
                  SRC / 'ncbi' / 'Homo_sapiens.gene_info.gz'),
    'gene_summary': ('https://ftp.ncbi.nlm.nih.gov/gene/DATA/gene_summary.gz', SRC / 'ncbi' / 'gene_summary.gz'),
    'gwas': ('https://ftp.ebi.ac.uk/pub/databases/gwas/releases/latest/' + GWAS_ZIP, SRC / 'gwas' / GWAS_ZIP),
}
RAW = ('mondo', 'gene_info', 'gene_summary', 'gwas')  # large and only needed to rebuild: deleted after kb_step
SOURCES = {  # key: (name, licence, url)
    'mondo': ('Mondo Disease Ontology', 'CC BY 4.0', 'https://mondo.monarchinitiative.org/'),
    'gencc': ('GenCC gene-disease validity', 'CC0 1.0', 'https://thegencc.org/'),
    'clinvar': ('ClinVar gene-condition links', 'NCBI (no restrictions)', 'https://www.ncbi.nlm.nih.gov/clinvar/'),
    'medlineplus': ('MedlinePlus Genetics', 'Public domain. Source: MedlinePlus, National Library of Medicine',
                    'https://medlineplus.gov/genetics/'),
    'gene_info': ('NCBI Gene (gene_info, RefSeq and Alliance summaries)',
                  'NCBI (no restrictions); Alliance of Genome Resources summaries CC BY 4.0',
                  'https://www.ncbi.nlm.nih.gov/gene/'),
    'gwas': ('NHGRI-EBI GWAS Catalog', 'EMBL-EBI terms of use', 'https://www.ebi.ac.uk/gwas/'),
}
CLINVAR_VCF = core.RES / 'clinvar' / 'clinvar.norm.vcf.gz'
CARRIER_GENES = core.ROOT / 'mendel' / 'data' / 'carrier_genes.json'
RANK = {'Definitive': 0, 'Strong': 1, 'Moderate': 2, 'Supportive': 4, 'Limited': 5, 'Animal Model Only': 6,
        'Disputed Evidence': 7, 'Refuted Evidence': 8, 'No Known Disease Relationship': 9}  # GenCC classes
CURATED = 3  # a ClinVar/MedlinePlus link GenCC has not graded; ranks up to here count as established
SCAN = 4  # ranks up to Supportive (mostly Orphanet, incl. modifier genes) are scanned for the person's variants
MIN_CERTIFIED, MAX_PARALOG = 0.95, 0.2  # as in carrier.py: 'not found' needs 95% of the CDS called, <= 20% paralogous
XREFS = ('OMIM', 'Orphanet', 'UMLS', 'MESH', 'EFO', 'DOID', 'NCIT', 'GARD', 'ICD10CM')
SENSITIVE = {'MONDO:0023370', 'MONDO:0015356', 'MONDO:0005070',  # neoplastic disease, hereditary neoplastic syndrome
             'MONDO:0005559', 'MONDO:0001627', 'MONDO:0021095'}  # neurodegenerative, dementia, parkinsonian disorder
SENSITIVE_RX = re.compile(r'(?<!non-)cancer|carcinoma|neopla|tumou?r(?!al| necrosis|-associated)|lymphoma|leuka?emia|sarcoma|melanoma|'
                          r'myeloma|adenoma|astrocytoma|schwannoma|erdheim|(?<!pseudo)glioma|blastoma|polyposis|lynch|'
                          r'huntington|alzheimer|dementia|amyotrophic|(?<!wolff-)parkinson|corticobasal|'
                          r'prion|creutzfeld|gerstmann|fatal familial insomnia|lewy bod(?:y|ies)|motor neuron disease|'
                          r'spinocerebellar|frontotemporal|neurodegenerat|cerebral degeneration|'
                          r'degenerative disease of the spinal cord|rem sleep behaviou?r disorder', re.I)
SENSITIVE_GENES = {'APOE'}
PANEL = core.RES / 'roh' / 'panel.tsv.gz'  # 1000 Genomes alleles of common SNPs (built by roh.py)
# Genes whose main disease alleles are repeat expansions that short-read small-variant calls cannot measure
# (HD, SCAs, DRPLA, SBMA, FRDA, fragile X, DM1/2, C9orf72 ALS/FTD, OPMD, NIID, OPDM, FECD3, EPM1, FAME, CANVAS, CCHS).
REPEAT_GENES = {'HTT', 'ATN1', 'AR', 'ATXN1', 'ATXN2', 'ATXN3', 'CACNA1A', 'ATXN7', 'ATXN8OS', 'ATXN10', 'PPP2R2B',
                'TBP', 'BEAN1', 'NOP56', 'DAB1', 'FGF14', 'ZFHX3', 'RFC1', 'FXN', 'FMR1', 'AFF2', 'DMPK', 'CNBP',
                'C9orf72', 'JPH3', 'PABPN1', 'NOTCH2NLC', 'LRP12', 'GIPC1', 'RILPL1', 'TCF4', 'CSTB', 'XYLT1', 'STARD7',
                'SAMD12', 'TNRC6A', 'RAPGEF2', 'MARCHF6', 'YEATS2', 'PHOX2B'}
REPEAT_NOTE = 'repeat expansions, the cause of some conditions linked to this gene, cannot be measured from these files'
# Genes where deletions, duplications or rearrangements cause much of the linked disease (CMT1A/HNPP, X-linked
# ichthyosis, incontinentia pigmenti, Smith-Magenis, Williams, 22q11.2, Angelman/Prader-Willi, FSHD, colour vision,
# Sotos, MECP2 duplication, ADLD, APP/SNCA duplication, NF1 and 17q21.31/17q12 microdeletions).
CNV_GENES = {'PMP22', 'STS', 'IKBKG', 'RAI1', 'ELN', 'TBX1', 'UBE3A', 'SNRPN', 'DUX4', 'OPN1LW', 'OPN1MW', 'NSD1',
             'MECP2', 'LMNB1', 'APP', 'SNCA', 'NF1', 'KANSL1', 'HNF1B'}
CNV_NOTE = ('deletions, duplications or rearrangements, the cause of some conditions linked to this gene, are not '
            'reliably detected from these files')
CLINVAR_LINK = [None, 'causal', 'modifier, susceptibility or response']
WEAK_RX = re.compile(r'susceptib|modifier|resistan|response|protect', re.I)  # ClinVar concepts that are not causal links
NON_HUMAN = 'MONDO:0005583'
GWAS_P = 5e-8
COMP = str.maketrans('ACGT', 'TGCA')
NOTABLE = ' || '.join(['INFO/CLNSIG~"Pathogenic"', 'INFO/CLNSIG~"Likely_pathogenic"'] +
                     [f'INFO/BCSQ~"{c}"' for c in variants.LOF])  # bcftools regex: case-sensitive, no alternation
STOP = {'of', 'the', 'and', 'a', 'an', 'in', 'to', 'with', 'for', 'or', 'on', 'by'}
CAPS = {'condition': 12, 'gene': 10, 'trait': 8}
REGION_RX = re.compile(r'(?:chr)?(\d{1,2}|X|Y|MT?)[:\s]\s*([\d,]+)(?:\s*[-–]\s*([\d,]+))?', re.I)
CURIE_RX = re.compile(r'([A-Za-z]+)[:_]([\w.-]+)')
PREFIX = {p.upper(): p for p in ('MONDO', 'EFO', 'OMIM', 'Orphanet', 'HP', 'OBA', 'UMLS', 'MEDGEN', 'MESH', 'DOID',
                                  'NCIT', 'GO', 'MEDLINEPLUS')} | {'ORPHA': 'Orphanet', 'MIM': 'OMIM'}
LITVAR = 'https://www.ncbi.nlm.nih.gov/research/litvar2/docsum?variant=litvar%40{rs}%23%23&query={rs}'
ALIAS_SQL = "instr(upper('|' || synonyms || '|'), upper(?)) > 0"  # whole alias, case-insensitive, no LIKE wildcards
MAX_ITEMS = 5000  # variants listed per gene or region view
MAX_SCAN = 250  # genes scanned for the person's notable variants on a condition page
LIMITS = {
    'links': 'Gene-condition links come from GenCC (each submitter\'s classification is listed), ClinVar and MedlinePlus '
             'Genetics. A link says the gene can cause the condition, not that your variants do.',
    'clinvar': 'ClinVar classifications are submitted by laboratories, change over time and are not a diagnosis. Only '
               'ClinVar calls a variant pathogenic here; loss-of-function variants without such a call are marked '
               '"unclassified" (judged from the MANE transcript consequence alone). Check each call\'s confidence: '
               'low-quality calls, especially in paralogous genes, are often sequencing artefacts.',
    'coverage': 'Coverage is measured over MANE Select coding exons (+/- 2 bp): a PASS call or a reference block with '
                'depth >= 8. "Not found" means no ClinVar pathogenic or predicted loss-of-function small variant in a '
                'gene whose coding sequence was confidently called; it does not rule a condition out. Large deletions '
                'and duplications, inversions, repeat expansions, non-coding changes and paralogous regions '
                '(pseudogenes, segmental duplications) are not reliably assessed from these files.',
    'sv': 'Structural and copy-number calls (Manta, Canvas) from short reads have imprecise breakpoints and many false '
          'positives; they are shown for orientation only.',
    'gwas': 'GWAS associations (p < 5e-8, GWAS Catalog) are population averages: single variants have small effects, '
            'do not predict an individual\'s risk, and most studies are of European ancestry. Authors report risk '
            'alleles on either strand: they are matched to the GRCh38 forward strand or its complement, A/T and C/G '
            'sites are counted only when you are heterozygous, and where the other allele is unknown the forward '
            'strand is assumed (see each note).',
    'links_out': 'Link-outs open external websites; opening a variant or gene link tells that site what you looked at.',
}


# ---------------------------------------------------------------- knowledge base

def kb_step(db: sqlite3.Connection) -> None:
    """Build the explorer_* tables from Mondo, GenCC, ClinVar, MedlinePlus Genetics, NCBI Gene and the GWAS Catalog."""
    f = {k: kb.fetch(url, path) for k, (url, path) in FILES.items()}
    mondo = _Mondo(f['mondo'])
    conds, links = {}, {}
    _gencc(f['gencc'], mondo, conds, links)
    _clinvar_links(f['clinvar'], mondo, conds, links)
    mp_genes = _medlineplus(f['medlineplus'], mondo, conds, links)
    traits = _gwas(db, f['gwas'], mondo)
    _conditions(db, mondo, conds, links, traits)
    _genes(db, f, mp_genes, links, conds)
    _rsids(db)
    _index(db, traits)
    _sources(db, f, mondo)
    db.commit()
    for k in RAW:  # ponytail: rebuilds re-download these (~155 MB); keep them if rebuilds become frequent
        f[k].unlink()
        if not any(f[k].parent.iterdir()):
            f[k].parent.rmdir()


class _Mondo:
    """mondo.obo: human disease terms with synonyms, cross-references, is_a ancestry and lookups by id or name."""

    def __init__(self, path: str | Path) -> None:
        t: dict[str, Any] | None
        self.terms, self.version, t = {}, None, None
        with open(path, encoding='utf-8') as fh:
            for ln in fh:
                if ln.startswith('['):
                    t = {'syn': [], 'xref': [], 'is_a': []} if ln.startswith('[Term]') else None
                    continue
                if ': ' not in ln:
                    continue
                k, v = ln.rstrip('\n').split(': ', 1)
                if t is None:
                    if k == 'data-version':
                        self.version = v.rsplit('/', 1)[-1]
                elif k == 'id':
                    if v.startswith('MONDO:'):
                        self.terms[v] = t
                elif k == 'name':
                    t['name'] = v
                elif k == 'def':
                    m = re.match(r'"((?:[^"\\]|\\.)*)"\s*\[(.*)\]', v)
                    if m and 'OMIM:' not in m.group(2):  # OMIM-derived text is not bundled (link-out only)
                        t['def'] = m.group(1).replace('\\"', '"').replace('\\n', ' ')
                elif k == 'synonym':
                    m = re.match(r'"((?:[^"\\]|\\.)*)" (\w+)', v)
                    if m:
                        t['syn'].append((m.group(1).replace('\\"', '"'), m.group(2)))
                elif k == 'xref':
                    t['xref'].append((v.split(' ', 1)[0], 'MONDO:equivalentTo' in v))
                elif k == 'is_a':
                    t['is_a'].append(v.split(' ', 1)[0])
                elif k == 'is_obsolete' and v == 'true':
                    t['obsolete'] = True
                elif k == 'replaced_by':
                    t['replaced_by'] = v
        self._anc, self.eq, self.other, self.names, self.children = {}, {}, {}, {}, {}
        self.human = {i for i, t in self.terms.items() if not t.get('obsolete') and NON_HUMAN not in self.ancestors(i)}
        for i in self.human:
            t = self.terms[i]
            for x, eq in t['xref']:
                (self.eq if eq else self.other).setdefault(x, []).append(i)
            for s in [t.get('name')] + [s for s, scope in t['syn'] if scope == 'EXACT']:
                if s:
                    self.names.setdefault(s.lower(), []).append(i)
            for p in t['is_a']:
                self.children.setdefault(p, []).append(i)

    def ancestors(self, i: str) -> set[str]:
        a = self._anc.get(i)
        if a is None:
            self._anc[i] = a = set()  # set before recursing: guards against cycles
            for p in self.terms.get(i, {}).get('is_a', ()):
                a |= {p} | self.ancestors(p)
        return a

    def resolve(self, i: str) -> str | None:
        """Current human MONDO id for i (following replaced_by), else None."""
        for _ in range(5):
            t = self.terms.get(i)
            if t is None:
                return None
            if not t.get('obsolete'):
                return i if i in self.human else None
            i = t.get('replaced_by')
        return None

    def find(self, keys: list[str], name: str | None = None) -> str | None:
        """One MONDO id for external ids like 'OMIM:219700' or 'UMLS:C0010674' (equivalence xrefs first), else by
        exact name or EXACT synonym; None when absent or ambiguous."""
        for idx in (self.eq, self.other):
            for k in keys:
                ids = set(idx.get(k, ()))
                if len(ids) == 1:
                    return ids.pop()
        ids = set(self.names.get((name or '').lower(), ()))
        return ids.pop() if len(ids) == 1 else None

    def match(self, keys: list[str], name: str | None) -> tuple[str | None, bool]:
        """(MONDO id, by name) for a MedlinePlus condition, which often groups subtypes under one name: the term with
        that exact name or EXACT synonym, else the one term its ids map to or that is an ancestor of all of them."""
        ids = set(self.names.get((name or '').lower(), ()))
        if len(ids) == 1:
            return ids.pop(), True
        cands = set()
        for k in keys:
            for idx in (self.eq, self.other):
                hit = set(idx.get(k, ()))
                if len(hit) == 1:
                    cands |= hit
                    break
        top = [c for c in cands if all(c == o or c in self.ancestors(o) for o in cands)]
        return (top[0] if len(top) == 1 else None), False

    def equivalents(self, i: str, prefix: str) -> list[str]:
        return [x for x, eq in self.terms.get(i, {}).get('xref', ()) if eq and x.startswith(prefix + ':')]

    def sensitive(self, i: str) -> bool:
        return i in SENSITIVE or bool(self.ancestors(i) & SENSITIVE)


def _cond(conds: dict[str, dict[str, Any]], mondo: _Mondo, cid: str, name: str | None = None) -> dict[str, Any]:
    """Get or create a condition record, seeded with Mondo's name, synonyms, equivalent ids and definition."""
    c: dict[str, Any] | None = conds.get(cid)
    if c is None:
        t = mondo.terms.get(cid, {})
        c = conds[cid] = {'name': (None if t.get('obsolete') else t.get('name')) or name,
                          'syn': [s for s, scope in t.get('syn', ()) if scope != 'BROAD'],
                          'xrefs': {}, 'summary': t.get('def'), 'summary_source': 'Mondo' if t.get('def') else None,
                          'url': None, 'reviewed': None, 'inheritance': []}
        for x, eq in t.get('xref', ()):
            if eq and x.split(':')[0] in XREFS:
                _xref(c, x)
    if name:
        c['syn'].append(name)
    return c


def _xref(c: dict[str, Any], x: str) -> None:
    p = x.split(':')[0]
    if x not in c['xrefs'].get(p, ()):
        c['xrefs'].setdefault(p, []).append(x)


def _link(links: dict[tuple[str, str], dict[str, Any]], symbol: str, cid: str) -> dict[str, Any]:
    return links.setdefault((symbol, cid), {'gencc': [], 'clinvar': False, 'medlineplus': False})


def _rank(link: dict[str, Any]) -> int:
    """Strongest GenCC class (0 = Definitive) when GenCC assessed the pair, else CURATED for a causal ClinVar or a
    MedlinePlus link. GenCC's ungraded 'Supportive' (Orphanet) counts as established when ClinVar or MedlinePlus agree
    (e.g. BRCA1 and hereditary breast-ovarian cancer); graded Limited/Disputed/Refuted classes are kept."""
    r = min((RANK[s['classification']] for s in link['gencc'] if s['classification'] in RANK), default=None)
    curated = link['clinvar'] is True or link['medlineplus']
    if r is None:
        return CURATED if curated else SCAN if link['clinvar'] else 10
    return CURATED if r == RANK['Supportive'] and curated else r


def _gencc(path: Path, mondo: _Mondo, conds: dict[str, dict[str, Any]],
           links: dict[tuple[str, str], dict[str, Any]]) -> None:
    """GenCC submissions: one classification per submitter, gene and MONDO disease."""
    csv.field_size_limit(1 << 24)
    with open(path, newline='', encoding='utf-8') as fh:
        for r in csv.DictReader(fh, delimiter='\t'):
            cid = mondo.resolve(r['disease_curie']) or r['disease_curie']
            _cond(conds, mondo, cid, r['disease_title'])
            _link(links, r['gene_symbol'], cid)['gencc'].append(
                {'submitter': r['submitter_title'], 'classification': r['classification_title'],
                 'moi': r['moi_title'], 'date': r['submitted_as_date'][:10]})


def _clinvar_links(path: Path, mondo: _Mondo, conds: dict[str, dict[str, Any]],
                   links: dict[tuple[str, str], dict[str, Any]]) -> None:
    """ClinVar gene_condition_source_id: gene -> MedGen concept (AssociatedGenes only; RelatedGenes are merely
    inside a deleted or duplicated region)."""
    with open(path, encoding='utf-8') as fh:
        for ln in fh:
            f = ln.rstrip('\n').split('\t')
            if ln.startswith('#') or len(f) < 8 or not f[1]:
                continue
            gene, cui, name, src, mim = f[1], f[3], f[4], f[6], f[7]
            keys = [f'UMLS:{cui}'] + ([f'OMIM:{mim}'] if mim else [])
            cid = (mondo.resolve(src) if src.startswith('MONDO:') else None) or mondo.find(keys, name) or f'MEDGEN:{cui}'
            c = _cond(conds, mondo, cid, name)
            _xref(c, f'UMLS:{cui}' if cui.startswith('C') else f'MEDGEN:{cui}')
            if mim:
                _xref(c, f'OMIM:{mim}')
            l = _link(links, gene, cid)
            l['clinvar'] = True if not WEAK_RX.search(name) else l['clinvar'] or 'weak'


def _paras(el: ET.Element) -> str:
    """MedlinePlus <html:p> paragraphs -> plain text."""
    return '\n\n'.join(' '.join(''.join(p.itertext()).split()) for p in el.iter('{http://www.w3.org/1999/xhtml}p'))


def _medlineplus(path: Path, mondo: _Mondo, conds: dict[str, dict[str, Any]],
                 links: dict[tuple[str, str], dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """MedlinePlus Genetics: plain-language condition summaries (mapped to MONDO by exact name, else by MedGen/OMIM ids
    when they agree; ambiguous ones stay MEDLINEPLUS:<slug>), inheritance and related genes; returns gene summaries
    {symbol: {summary, url, reviewed}}."""
    genes, found = {}, []
    for el in ET.parse(path).getroot():
        tag = el.tag.rsplit('}', 1)[-1]
        if tag not in ('gene-summary', 'health-condition-summary'):
            continue
        rec = {'summary': _paras(el), 'url': el.findtext('{*}ghr-page'), 'reviewed': el.findtext('{*}reviewed')}
        if tag == 'gene-summary':
            genes[el.findtext('{*}gene-symbol')] = rec
            continue
        name, keys = el.findtext('{*}name'), {}
        for k in el.iterfind('.//{*}db-key'):
            keys.setdefault(k.findtext('{*}db'), []).append(k.findtext('{*}key'))
        ids = [f'UMLS:{k}' for k in keys.get('GTR', [])] + [f'OMIM:{k}' for k in keys.get('OMIM', [])]
        found.append((*mondo.match(ids, name), name, ids, rec, el))
    taken = set()
    for cid, _, name, ids, rec, el in sorted(found, key=lambda x: not x[1]):  # name matches claim their term first
        if cid in taken:
            cid = None
        taken.add(cid)
        cid = cid or 'MEDLINEPLUS:' + rec['url'].rstrip('/').rsplit('/', 1)[-1]
        c = _cond(conds, mondo, cid, name)
        if c['name'] and c['name'].lower() != name.lower():
            c['syn'].append(c['name'])
        c.update(name=name, summary=rec['summary'], summary_source='MedlinePlus Genetics', url=rec['url'],
                 reviewed=rec['reviewed'],
                 inheritance=[_moi(p.findtext('{*}memo')) for p in el.iterfind('.//{*}inheritance-pattern')])
        c['syn'] += [s.text for s in el.iterfind('.//{*}synonym') if s.text]
        for x in ids:
            _xref(c, x)
        for g in el.iterfind('.//{*}related-gene'):
            _link(links, g.findtext('{*}gene-symbol'), cid)['medlineplus'] = True
    return genes


def _moi(memo: str | None) -> str:
    """MedlinePlus inheritance memo, e.g. 'Autosomal dominant+New variant' -> 'Autosomal dominant (new variant)'."""
    a, _, b = (memo or '').partition('+')
    a = a[:1].upper() + a[1:]
    return f'{a} ({b[:1].lower() + b[1:]})' if b else a


def _num(x: str) -> float | None:
    try:
        return float(x)
    except ValueError:
        return None


def _gwas(db: sqlite3.Connection, path: Path, mondo: _Mondo) -> dict[str, dict[str, Any]]:
    """explorer_gwas(+_studies, _traits): GWAS Catalog associations with p < 5e-8 at one valid GRCh38 position, with
    the reference base at each site. Returns {trait id: {'label', 'reported': Counter, 'n', 'studies'}}."""
    studies, labels = {}, {}
    rows: dict[tuple[int, str, int, str, float], list[Any]] = {}
    with zipfile.ZipFile(path) as z, z.open(z.infolist()[0]) as fb:
        r = csv.reader(io.TextIOWrapper(fb, encoding='utf-8', newline=''), delimiter='\t')
        ix = {c: i for i, c in enumerate(next(r))}
        for f in r:
            col = lambda name: f[ix[name]].strip()  # noqa: E731
            p, c, pos = _num(col('P-VALUE')), col('CHR_ID'), col('CHR_POS')
            if p is None or p >= GWAS_P or c not in core.CHROMS or not pos.isdigit():
                continue
            uris = [u.strip().rsplit('/', 1)[-1].replace('_', ':', 1)
                    for u in col('MAPPED_TRAIT_URI').split(',') if u.strip()]
            mapped = col('MAPPED_TRAIT')
            names = [mapped] if len(uris) == 1 else mapped.split(', ')
            if len(names) == len(uris):
                for u, n in zip(uris, names):
                    labels.setdefault(u, n)
            key = (col('STUDY ACCESSION'), col('DISEASE/TRAIT'), ','.join(uris))
            if key not in studies:
                pmid, year = col('PUBMEDID'), col('DATE')[:4]
                studies[key] = (len(studies) + 1, int(pmid) if pmid.isdigit() else None, col('FIRST AUTHOR'),
                                int(year) if year.isdigit() else None, mapped)
            sid = studies[key][0]
            ra, snp = col('STRONGEST SNP-RISK ALLELE'), col('SNPS')
            risk = ra.rsplit('-', 1)[-1].upper() if '-' in ra else ''
            rows[(sid, c, int(pos), risk, p)] = [int(snp[2:]) if re.fullmatch(r'rs\d+', snp) else None, c, int(pos), None,
                                                 risk if re.fullmatch('[ACGT]+', risk) else None,
                                                 _num(col('RISK ALLELE FREQUENCY')), p, _num(col('OR or BETA')),
                                                 col('95% CI (TEXT)') or None, sid]
    ref = _ref_bases({(v[1], v[2]) for v in rows.values()})
    for v in rows.values():
        v[3] = ref.get((v[1], v[2]))
    db.executescript('''
      DROP TABLE IF EXISTS explorer_gwas_studies;
      CREATE TABLE explorer_gwas_studies(id INTEGER PRIMARY KEY, accession TEXT, pmid INT, author TEXT, year INT,
                                         trait TEXT, efo TEXT, efo_label TEXT);
      DROP TABLE IF EXISTS explorer_gwas;
      CREATE TABLE explorer_gwas(rsid INT, chrom TEXT, pos INT, ref TEXT, risk_allele TEXT, raf REAL, p_value REAL,
                                 or_beta REAL, ci TEXT, study INT);''')
    db.executemany('INSERT INTO explorer_gwas_studies VALUES (?,?,?,?,?,?,?,?)',
                   [(sid, acc, pmid, author, year, trait, uris, mapped)
                    for (acc, trait, uris), (sid, pmid, author, year, mapped) in studies.items()])
    db.executemany('INSERT INTO explorer_gwas VALUES (?,?,?,?,?,?,?,?,?,?)',
                   sorted(rows.values(), key=lambda v: (core.CHROMS.index(v[1]), v[2])))
    db.executescript('''
      CREATE INDEX explorer_gwas_pos ON explorer_gwas(chrom, pos);
      CREATE INDEX explorer_gwas_rsid ON explorer_gwas(rsid);
      CREATE INDEX explorer_gwas_study ON explorer_gwas(study);''')
    per_study = collections.Counter(v[9] for v in rows.values())
    traits = {}
    for (acc, trait, uris), (sid, *_) in studies.items():
        for u in filter(None, uris.split(',')):
            t = traits.setdefault(u, {'reported': collections.Counter(), 'n': 0, 'studies': set()})
            t['reported'][trait] += per_study[sid]
            t['n'] += per_study[sid]
            t['studies'].add(acc)
    for u, t in traits.items():
        t['label'] = labels.get(u) or mondo.terms.get(u, {}).get('name') or t['reported'].most_common(1)[0][0]
    db.executescript('''
      DROP TABLE IF EXISTS explorer_traits;
      CREATE TABLE explorer_traits(curie TEXT PRIMARY KEY, label TEXT, reported TEXT, associations INT, studies INT);''')
    db.executemany('INSERT INTO explorer_traits VALUES (?,?,?,?,?)',
                   [(u, t['label'], json.dumps([n for n, _ in t['reported'].most_common(10)]), t['n'], len(t['studies']))
                    for u, t in traits.items()])
    db.commit()
    return traits


def _ref_bases(sites: Iterable[tuple[str, int]]) -> dict[tuple[str, int], str]:
    """Reference base at each (chrom, pos), in one samtools call."""
    with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as t:
        for c, p in sorted(sites, key=lambda s: (core.CHROMS.index(s[0]), s[1])):
            t.write(f'{c}:{p}-{p}\n')
    out, key = {}, None
    try:
        for ln in core.lines(['samtools', 'faidx', core.REF, '-r', t.name]):
            if ln.startswith('>'):
                c, rng = ln[1:].rsplit(':', 1)
                key = (c, int(rng.split('-')[0]))
            else:
                out[key] = ln.upper()
    finally:
        os.unlink(t.name)
    return out


def _conditions(db: sqlite3.Connection, mondo: _Mondo, conds: dict[str, dict[str, Any]],
                links: dict[tuple[str, str], dict[str, Any]], traits: dict[str, dict[str, Any]]) -> None:
    """explorer_conditions, and explorer_gene_condition with the strongest GenCC class, MOI, every submission and
    whether ClinVar and MedlinePlus link the pair."""
    moi, assessed = {}, {cid for (_, cid), l in links.items() if _rank(l) <= 2}
    for (sym, cid), l in links.items():
        moi.setdefault(cid, collections.Counter()).update(s['moi'] for s in l['gencc'] if s['moi'] != 'Unknown')
        l['rank'] = _rank(l)
        if l['rank'] == CURATED and not l['medlineplus'] and cid in assessed:
            l['rank'] = SCAN  # a ClinVar-only gene for a disease GenCC assessed without it: often a modifier (OMIM)
    rows = []
    for cid, c in conds.items():
        c['sensitive'] = (cid in mondo.terms and mondo.sensitive(cid)) or bool(SENSITIVE_RX.search(c['name'] or ''))
        c['inheritance'] = c['inheritance'] or [m for m, _ in moi.get(cid, collections.Counter()).most_common()]
        gw = []
        for t in [cid] + mondo.children.get(cid, []):  # GWAS traits of the condition and its direct subtypes
            gw += [x for x in [t] + mondo.equivalents(t, 'EFO') if x in traits and x not in gw]
        seen, syn = {(c['name'] or '').lower()}, []
        for s in c['syn']:
            if s.lower() not in seen:
                seen.add(s.lower())
                syn.append(s)
        rows.append((cid, c['name'], json.dumps(syn), json.dumps(c['xrefs']), c['summary'], c['summary_source'],
                     c['url'], c['reviewed'], json.dumps(c['inheritance']), int(c['sensitive']), json.dumps(gw)))
    db.executescript('''
      DROP TABLE IF EXISTS explorer_conditions;
      CREATE TABLE explorer_conditions(id TEXT PRIMARY KEY, name TEXT, synonyms TEXT, xrefs TEXT, summary TEXT,
                                       summary_source TEXT, url TEXT, reviewed TEXT, inheritance TEXT, sensitive INT,
                                       gwas TEXT);
      DROP TABLE IF EXISTS explorer_gene_condition;
      CREATE TABLE explorer_gene_condition(symbol TEXT, condition TEXT, gencc TEXT, rank INT, moi TEXT, submitters TEXT,
                                           clinvar INT, medlineplus INT);''')
    db.executemany('INSERT INTO explorer_conditions VALUES (?,?,?,?,?,?,?,?,?,?,?)', rows)
    out = []
    for (sym, cid), l in links.items():
        best = min((s['classification'] for s in l['gencc'] if s['classification'] in RANK), key=RANK.__getitem__, default=None)
        mois = [m for m, _ in collections.Counter(s['moi'] for s in l['gencc'] if s['moi'] != 'Unknown').most_common()]
        out.append((sym, cid, best, l['rank'], ', '.join(mois or conds[cid]['inheritance']), json.dumps(l['gencc']),
                    {True: 1, 'weak': 2}.get(l['clinvar'], 0), int(l['medlineplus'])))
    db.executemany('INSERT INTO explorer_gene_condition VALUES (?,?,?,?,?,?,?,?)', out)
    db.executescript('''
      CREATE INDEX explorer_gc_symbol ON explorer_gene_condition(symbol);
      CREATE INDEX explorer_gc_condition ON explorer_gene_condition(condition);''')
    db.commit()


def _genes(db: sqlite3.Connection, f: dict[str, Path], mp_genes: dict[str, dict[str, Any]],
           links: dict[tuple[str, str], dict[str, Any]], conds: dict[str, dict[str, Any]]) -> None:
    """explorer_gene_info: NCBI names and aliases, and a plain-language summary (MedlinePlus Genetics, else the NCBI
    RefSeq/Alliance summary; OMIM-sourced summaries are skipped) for every named gene in the genes table."""
    ncbi, by_ens, by_sym = {}, {}, {}
    with gzip.open(f['gene_info'], 'rt', encoding='utf-8') as fh:
        for ln in fh:
            x = ln.rstrip('\n').split('\t')
            if x[0] != '9606':
                continue
            xr = x[5].split('|')
            ncbi[x[1]] = {'syn': [] if x[4] == '-' else x[4].split('|'), 'name': x[11] if x[11] != '-' else x[8],
                          'mim': next((v[4:] for v in xr if v.startswith('MIM:')), None)}
            for v in xr:
                if v.startswith('Ensembl:'):
                    by_ens[v[8:]] = x[1]
            by_sym.setdefault(x[2], x[1])
    summ = {}
    with gzip.open(f['gene_summary'], 'rt', encoding='utf-8') as fh:
        for ln in fh:
            if ln.startswith('9606\t'):
                _, gid, src, text = ln.rstrip('\n').split('\t', 3)
                if src in ('RefSeq', 'Alliance of Genome Resources'):
                    summ[gid] = (text, f'NCBI Gene ({src})')
    sens = {sym for (sym, cid), l in links.items() if l['rank'] <= CURATED and conds[cid]['sensitive']} | SENSITIVE_GENES
    rows, seen = [], set()
    q = '''SELECT id, symbol, name FROM genes WHERE symbol NOT LIKE 'ENSG%'
           ORDER BY mane IS NULL, biotype != 'protein_coding' '''
    for ens, sym, name in db.execute(q).fetchall():
        if sym in seen:
            continue
        seen.add(sym)
        gid = by_ens.get(ens) or by_sym.get(sym)
        n, mp = ncbi.get(gid, {}), mp_genes.get(sym)
        text, src = (mp['summary'], 'MedlinePlus Genetics') if mp else summ.get(gid, (None, None))
        rows.append((sym, ens, gid, n.get('name') or name, '|'.join(n.get('syn', [])), n.get('mim'), text, src,
                     mp and mp['url'], mp and mp['reviewed'], int(sym in sens)))
    db.executescript('''
      DROP TABLE IF EXISTS explorer_gene_info;
      CREATE TABLE explorer_gene_info(symbol TEXT PRIMARY KEY, ensembl TEXT, ncbi TEXT, name TEXT, synonyms TEXT,
                                      omim TEXT, summary TEXT, summary_source TEXT, url TEXT, reviewed TEXT,
                                      sensitive INT);''')
    db.executemany('INSERT INTO explorer_gene_info VALUES (?,?,?,?,?,?,?,?,?,?,?)', rows)
    db.commit()


def _rsids(db: sqlite3.Connection) -> None:
    """explorer_clinvar_rs: dbSNP ids of the records in the kb clinvar table, with their normalised position."""
    vids = {v for (v,) in db.execute('SELECT vid FROM clinvar')}
    rows = {}
    for ln in core.lines(['bcftools', 'query', '-f', '%INFO/CLNVID\t%INFO/RS\t%CHROM\t%POS\n', CLINVAR_VCF]):
        vid, rs, c, p = ln.split('\t')
        if rs != '.' and int(vid) in vids:
            for x in re.split('[,|]', rs):
                if x.isdigit():
                    rows[(int(vid), int(x))] = (c, int(p))
    db.executescript('''
      DROP TABLE IF EXISTS explorer_clinvar_rs;
      CREATE TABLE explorer_clinvar_rs(vid INT, rsid INT, chrom TEXT, pos INT, PRIMARY KEY (vid, rsid)) WITHOUT ROWID;''')
    db.executemany('INSERT INTO explorer_clinvar_rs VALUES (?,?,?,?)', [k + v for k, v in sorted(rows.items())])
    db.execute('CREATE INDEX explorer_clinvar_rs_rsid ON explorer_clinvar_rs(rsid)')
    db.commit()


def _index(db: sqlite3.Connection, traits: dict[str, dict[str, Any]]) -> None:
    """explorer_search (FTS5): conditions (name, synonyms), genes (symbol, name, aliases, linked conditions, summary
    opening) and GWAS traits (ontology label, reported trait names)."""
    db.executescript('''
      DROP TABLE IF EXISTS explorer_search;
      CREATE VIRTUAL TABLE explorer_search USING fts5(kind UNINDEXED, key UNINDEXED, label, text,
                                                      tokenize='unicode61 remove_diacritics 2', prefix='3');''')
    rows = [('condition', cid, name, '; '.join(json.loads(syn)))
            for cid, name, syn in db.execute('SELECT id, name, synonyms FROM explorer_conditions')]
    linked = {}
    for sym, name in db.execute('''SELECT l.symbol, c.name FROM explorer_gene_condition l JOIN explorer_conditions c
                                   ON c.id = l.condition WHERE l.rank <= ? ORDER BY l.rank''', (CURATED,)):
        linked.setdefault(sym, []).append(name)
    for sym, name, syn, text in db.execute('SELECT symbol, name, synonyms, summary FROM explorer_gene_info'):
        rows.append(('gene', sym, f'{sym} · {name}',
                     ' | '.join(['; '.join(linked.get(sym, [])), syn.replace('|', ' '), _opening(text)])))
    for curie, t in traits.items():
        rows.append(('trait', curie, t['label'], '; '.join(n for n, _ in t['reported'].most_common(30))))
    db.executemany('INSERT INTO explorer_search VALUES (?,?,?,?)', rows)
    db.commit()


def _opening(text: str | None, n: int = 300) -> str:
    """First sentences of a summary, about n characters."""
    if not text:
        return ''
    text = text.split('\n\n')[0]
    cut = text.find('. ', n)
    return text if cut < 0 else text[:cut + 1]


def _sources(db: sqlite3.Connection, f: dict[str, Path], mondo: _Mondo) -> None:
    """explorer_sources: name, version, licence and url of every source, shown with each result."""
    day = lambda p: time.strftime('%Y-%m-%d', time.localtime(p.stat().st_mtime))  # noqa: E731
    with zipfile.ZipFile(f['gwas']) as z:
        gwas = '{:04d}-{:02d}-{:02d}'.format(*z.infolist()[0].date_time[:3])
    clinvar = next((h.split('=', 1)[1] for h in core.run(['bcftools', 'view', '-h', CLINVAR_VCF]).splitlines()
                    if h.startswith('##fileDate=')), None)
    version = {k: day(f[k]) for k in SOURCES} | {'mondo': mondo.version, 'gwas': gwas}
    rows = [(k, n, version[k], lic, url) for k, (n, lic, url) in SOURCES.items()] + [
        ('clinvar_variants', 'ClinVar variant classifications', clinvar, 'NCBI (no restrictions)',
         'https://www.ncbi.nlm.nih.gov/clinvar/'),
        ('ensembl', 'Ensembl genes and MANE Select transcripts', core.GFF.name.split('.')[2], 'Ensembl (no restrictions)',
         'https://www.ensembl.org/'),
        ('giab', 'GIAB genome stratifications (difficult regions)', 'v3.6', 'NIST (public domain)',
         'https://www.nist.gov/programs-projects/genome-bottle')]
    db.executescript('''DROP TABLE IF EXISTS explorer_sources;
      CREATE TABLE explorer_sources(key TEXT PRIMARY KEY, name TEXT, version TEXT, licence TEXT, url TEXT);''')
    db.executemany('INSERT INTO explorer_sources VALUES (?,?,?,?,?)', rows)


# ---------------------------------------------------------------- search

def search(q: str, limit: int = 40) -> list[dict[str, Any]]:
    """Ranked hits: exact gene symbol, rsID, region and ontology-id matches first, then exact condition/trait names and
    synonyms, gene aliases, and full text (FTS5 bm25, weighted toward curated and well-studied entries) together with
    the genes linked to the best-matching conditions."""
    q = ' '.join((q or '').split())[:200]
    if not q:
        return []
    db = kb.connect()
    hits, aliases, structured = _exact(db, q)
    if structured:
        return hits[:limit]
    rows = []
    for e in filter(None, _fts(q)):
        rows = db.execute('''SELECT kind, key, label, snippet(explorer_search, 3, '', '', '\u2026', 12) AS snip,
                                    bm25(explorer_search, 0, 0, 8.0, 1.0) AS score FROM explorer_search
                             WHERE explorer_search MATCH ? ORDER BY score LIMIT 300''', (e,)).fetchall()
        if rows:
            break
    keys = collections.defaultdict(list)
    for r in rows:
        keys[r['kind']].append(r['key'])
    conds = {r['id']: r for r in _in(db, '''SELECT id, name, synonyms, summary_source FROM explorer_conditions
                                            WHERE id IN ({})''', keys['condition'] + keys['trait'])}
    genes = {r['symbol']: r for r in _in(db, '''SELECT symbol, max(biotype = 'protein_coding') AS coding,
        (SELECT min(rank) FROM explorer_gene_condition l WHERE l.symbol = g.symbol) AS best FROM genes g
        WHERE symbol COLLATE NOCASE IN ({}) GROUP BY symbol''', keys['gene'])}
    traits = {r['curie']: r['associations']
              for r in _in(db, 'SELECT curie, associations FROM explorer_traits WHERE curie IN ({})', keys['trait'])}
    ql, seen, cand = q.lower(), {(h['kind'], h['key']) for h in hits + aliases}, {}
    for r in rows:
        kind, key, label, score, snip = r['kind'], r['key'], r['label'], r['score'], r['snip']
        if kind == 'trait' and key in conds:  # the condition page shows its GWAS associations too
            kind, label, snip = 'condition', conds[key]['name'], '; '.join(json.loads(conds[key]['synonyms'])[:4])
        c = conds.get(key) if kind == 'condition' else None
        if c:  # MedlinePlus Genetics covers the conditions people most often look up
            score *= 1.5 if c['summary_source'] == 'MedlinePlus Genetics' else 1
            exact = label.lower() == ql or ql in {x.lower() for x in json.loads(c['synonyms'])}
        elif kind == 'gene':  # protein-coding, well-established disease genes and symbol prefixes first
            x = genes.get(key) or {'coding': 0, 'best': None}
            score *= ((1.3 if x['coding'] else 1) * (1.3 if x['best'] is not None and x['best'] <= 2 else 1) *
                      (3 if len(ql) >= 3 and key.lower().startswith(ql) else 1))
            exact = key.lower() == ql
        else:  # well-studied traits first
            score *= 1 + 0.15 * math.log10(1 + traits.get(key, 0))
            exact = label.lower() == ql
        if (kind, key) not in seen and ((kind, key) not in cand or cand[(kind, key)][:2] > (not exact, score)):
            cand[(kind, key)] = (not exact, score, {'kind': kind, 'key': key, 'label': label, 'snippet': snip})
    _linked_genes(db, cand, seen)
    ranked, per = [], collections.Counter()
    for tier, score, h in sorted(cand.values(), key=lambda x: x[:2]):
        if per[h['kind']] < CAPS.get(h['kind'], 5):
            per[h['kind']] += 1
            ranked.append((tier, h))
    # exact names and synonyms (e.g. 'ALS') rank above gene aliases (IGFALS has the alias ALS)
    return (hits + [h for t, h in ranked if not t] + aliases + [h for t, h in ranked if t])[:limit]


def _linked_genes(db: sqlite3.Connection, cand: dict[tuple[str, str], tuple[bool, float, dict[str, Any]]],
                  seen: set[tuple[str, str]], top: int = 12, n: int = 8) -> None:
    """Add the genes with established links to the best-matching conditions (supportive-only links when a condition
    has nothing better), ranked by how strongly and how often they are linked, placed right after the conditions."""
    best = sorted((v for k, v in cand.items() if k[0] == 'condition'), key=lambda x: x[:2])[:top]
    if not best:
        return
    weight, score, why = {0: 3, 1: 2.5, 2: 2, 3: 1, 4: 0.5}, collections.Counter(), {}
    names = {h['key']: (tier, s, h['label']) for tier, s, h in best}
    rows = _in(db, f'''SELECT symbol, condition, gencc, rank FROM explorer_gene_condition
                       WHERE rank <= {SCAN} AND condition IN ({{}})''', list(names))
    strong = {r['condition'] for r in rows if r['rank'] <= CURATED}
    for r in rows:
        if r['rank'] > CURATED and r['condition'] in strong:
            continue
        score[r['symbol']] += weight[r['rank']]  # ty: ignore[invalid-assignment]  # float weights: most_common only orders them
        tier, s, label = names[r['condition']]
        if r['symbol'] not in why or (tier, s) < why[r['symbol']][:2]:
            why[r['symbol']] = (tier, s, f"{r['gencc'] or 'Curated'} link to {label}")
    full = {r['symbol']: r['name'] for r in _in(db, 'SELECT symbol, name FROM explorer_gene_info WHERE symbol IN ({})',
                                                list(score))}
    for i, (sym, _) in enumerate(score.most_common(n)):
        tier, s, note = why[sym]
        new = (tier, s * (0.999 - i / 1000), {'kind': 'gene', 'key': sym, 'label': f'{sym} \u00b7 {full.get(sym, sym)}',
                                              'snippet': note})
        if ('gene', sym) not in seen and (('gene', sym) not in cand or cand[('gene', sym)][:2] > new[:2]):
            cand[('gene', sym)] = new


def _in(db: sqlite3.Connection, sql: str, keys: Iterable[str]) -> list[sqlite3.Row]:
    keys = list(dict.fromkeys(keys))
    return db.execute(sql.format(','.join('?' * len(keys))), keys).fetchall() if keys else []


def _fts(q: str) -> list[str | None]:
    """FTS5 expressions for a query: all words (last one as a prefix), then any word."""
    words = re.findall(r'\w+', q.lower())
    words = [w for w in words if w not in STOP] or words
    if not words:
        return []
    terms = [f'"{w}"' for w in words]
    terms[-1] += '*'
    loose = [t for t, w in zip(terms, words) if len(w) > 1]  # single letters would match almost everything
    return [' '.join(terms), ' OR '.join(loose) if len(terms) > 1 and loose else None]


def _exact(db: sqlite3.Connection, q: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """(exact hits, gene-alias hits, whether q was a structured query (rsID, region, ontology id) that needs no
    full-text search)."""
    m = re.fullmatch(r'rs(\d+)', q, re.I)
    if m:
        return _rsid_hits(db, int(m.group(1))), [], True
    reg = _parse_region(q)
    if reg:
        c, s, e = reg
        genes = _genes_in(db, c, s, e)
        return [{'kind': 'region', 'key': f'{c}:{s}-{e}', 'label': f'chr{c}:{s:,}-{e:,}', 'chrom': c, 'start': s,
                 'end': e, 'snippet': 'Genes: ' + ', '.join(g['symbol'] for g in genes[:8]) if genes else
                 'No annotated gene'}], [], True
    m = CURIE_RX.fullmatch(q)
    if m and m.group(1).upper() in PREFIX:
        cid, out = f'{PREFIX[m.group(1).upper()]}:{m.group(2)}', []
        for r in db.execute('SELECT id, name FROM explorer_conditions WHERE id = ? OR xrefs LIKE ? LIMIT 10',
                            (cid, f'%"{cid}"%')):
            out.append({'kind': 'condition', 'key': r['id'], 'label': r['name'], 'snippet': f'Matches {cid}'})
        r = db.execute('SELECT curie, label, associations FROM explorer_traits WHERE curie = ?', (cid,)).fetchone()
        if r and not any(h['key'] == cid for h in out):
            out.append({'kind': 'trait', 'key': cid, 'label': r['label'],
                        'snippet': f"{r['associations']} GWAS associations"})
        return out, [], True
    out, aliases = [], []
    if re.fullmatch(r'[A-Za-z0-9][\w.-]{0,24}', q):
        r = db.execute('''SELECT g.symbol, g.name, i.name AS full FROM genes g LEFT JOIN explorer_gene_info i
                          ON i.symbol = g.symbol WHERE g.symbol = ? COLLATE NOCASE
                          ORDER BY g.mane IS NULL, g.biotype != 'protein_coding' LIMIT 1''', (q,)).fetchone()
        if r:
            out.append({'kind': 'gene', 'key': r['symbol'], 'label': f"{r['symbol']} \u00b7 {r['full'] or r['name']}",
                        'snippet': 'Gene symbol'})
        for r in db.execute(f'SELECT symbol, name FROM explorer_gene_info WHERE {ALIAS_SQL} LIMIT 5', (f'|{q}|',)):
            if all(h['key'] != r['symbol'] for h in out):
                aliases.append({'kind': 'gene', 'key': r['symbol'], 'label': f"{r['symbol']} \u00b7 {r['name']}",
                                'snippet': f'{q.upper()} is an alias of {r["symbol"]}'})
    return out, aliases, False


def _rsid_hits(db: sqlite3.Connection, rs: int) -> list[dict[str, Any]]:
    """One variant hit per rsID: ClinVar records (normalised position) and GWAS Catalog associations."""
    notes, site = [], None
    for x in db.execute('SELECT vid, chrom, pos FROM explorer_clinvar_rs WHERE rsid = ?', (rs,)).fetchall():
        for r in db.execute('SELECT * FROM clinvar WHERE chrom = ? AND pos = ? AND vid = ?', tuple(x)[1:] + (x['vid'],)):
            site = site or (r['chrom'], r['pos'], r['pos'] + len(r['ref']) - 1, r['gene'])
            notes.append(f"ClinVar {r['sig'].replace('_', ' ')} ({r['stars']}\u2605) {r['ref']}>{r['alt']}: "
                         f"{r['conditions'][:80]}")
    for r in db.execute('SELECT chrom, pos, count(*) AS n FROM explorer_gwas WHERE rsid = ? GROUP BY chrom, pos', (rs,)):
        if site is None:
            g = _genes_in(db, r['chrom'], r['pos'], r['pos'])
            site = (r['chrom'], r['pos'], r['pos'], g[0]['symbol'] if g else None)
        notes.append(f"{r['n']} GWAS association(s)")
    if site is None:
        return []
    c, p, e, gene = site
    return [{'kind': 'variant', 'key': f'rs{rs}', 'label': f"rs{rs} \u00b7 {gene or 'intergenic'} \u00b7 chr{c}:{p:,}",
             'snippet': '; '.join(notes[:4]), 'chrom': c, 'start': p, 'end': e, 'gene': gene}]


def _chrom(c: str) -> str:
    c = str(c).removeprefix('chr').removeprefix('Chr').upper()
    c = 'MT' if c == 'M' else c
    if c not in core.CHROMS:
        raise ValueError(f'unknown chromosome {c!r}')
    return c


def _parse_region(q: str) -> tuple[str, int, int] | None:
    m = REGION_RX.fullmatch(q.strip())
    if not m:
        return None
    s = int(m.group(2).replace(',', ''))
    e = int(m.group(3).replace(',', '')) if m.group(3) else s
    try:
        return (_chrom(m.group(1)), min(s, e), max(s, e)) if s > 0 else None
    except ValueError:
        return None


# ---------------------------------------------------------------- gene, condition, region views

def gene(symbol: str, gid: str | None = None) -> dict[str, Any]:
    """Gene card (location, MANE structure, conditions, known ClinVar variants, GWAS hits within 50 kb, link-outs);
    with gid also the person's variants (MANE span +/- 2 kb), CDS coverage, SV/CNV calls and GWAS genotypes."""
    db = kb.connect()
    g = _genome(gid) if gid else None
    r = _gene_row(db, symbol)
    sym = r['symbol']
    i = dict(db.execute('SELECT * FROM explorer_gene_info WHERE symbol = ?', (sym,)).fetchone() or {})
    tx = _transcript(db, r['mane'], r['strand'])
    chrom, s, e = r['chrom'], (tx or r)['start'], (tx or r)['end']
    sensitive = bool(i.get('sensitive'))
    conds = [_link_row(x) | {'id': x['condition'], 'name': x['name'], 'sensitive': bool(x['sensitive'])}
             for x in db.execute('''SELECT l.*, c.name, c.sensitive FROM explorer_gene_condition l
                                    JOIN explorer_conditions c ON c.id = l.condition WHERE l.symbol = ?
                                    ORDER BY l.rank, c.name''', (sym,))]
    out: dict[str, Any]
    out = {'gene': {'symbol': sym, 'name': i.get('name') or r['name'], 'ensembl': r['id'], 'ncbi': i.get('ncbi'),
                    'hgnc': r['hgnc'], 'omim': i.get('omim'), 'chrom': chrom, 'start': r['start'], 'end': r['end'],
                    'strand': r['strand'], 'biotype': r['biotype'],
                    'synonyms': i['synonyms'].split('|') if i.get('synonyms') else [], 'summary': i.get('summary'),
                    'summary_source': i.get('summary_source'), 'summary_url': i.get('url'),
                    'reviewed': i.get('reviewed')},
           'transcript': tx, 'conditions': conds, 'clinvar': _clinvar_known(db, sym), 'sensitive': sensitive,
           'links': _gene_links(sym, r, i)}
    win: list[Any] = [chrom, max(1, s - 50000), e + 50000]
    out['gwas'] = _gwas_rows(db, 'a.chrom = ? AND a.pos BETWEEN ? AND ?', win) | {'window': win}
    items, person = [], None
    near = {x['symbol'] for x in _genes_in(db, chrom, s - 2000, e + 2000)} - {sym}
    out['neighbours_sensitive'] = bool(_in(db, 'SELECT 1 FROM explorer_gene_info WHERE sensitive = 1 AND symbol IN ({})',
                                           list(near)))  # public: whether this window holds another gene's sensitive variants
    if g:
        items = [_annotate(v, sensitive) for v in variants.query(g, [(chrom, s, e)], pad=2000)]
        own = {x for v in items for x in [v['gene'], *((v['clinvar'] or {}).get('genes') or [])] if x}
        flagged = {r['symbol'] for r in _in(db, 'SELECT symbol FROM explorer_gene_info WHERE sensitive = 1 AND symbol IN ({})',
                                            list(own))}
        for v in items:  # a neighbouring gene's variant follows that gene's flag (e.g. BRCA1 variants near NBR2)
            v['sensitive'] = sensitive or v['gene'] in flagged or any(x in flagged for x in (v['clinvar'] or {}).get('genes') or [])
        out['variant_count'], out['truncated'] = len(items), len(items) > MAX_ITEMS
        if out['truncated']:  # keep every ClinVar-annotated and exonic/splice variant, then intronic ones in order
            items = sorted(sorted(items, key=lambda v: (_background(v), v['pos']))[:MAX_ITEMS], key=lambda v: v['pos'])
        _carried(g, out['clinvar']['top'])
        out['coverage'] = variants.cds_coverage(g, [sym])[sym] if r['biotype'] == 'protein_coding' else None
        st, out['status_note'] = _assess(sym, out['coverage'], g.ploidy(chrom, s) == 0)
        out['status'] = 'variant_noted' if any(v['notable'] for v in items) else st
        out['structural'] = _structural(g, chrom, s, e)
        for sv in out['structural']:  # a long call can cover a sensitive gene the page itself is not about
            syms = [x['symbol'] for x in _genes_in(db, sv['chrom'], sv['start'], sv['end'])]
            sv['sensitive'] = bool(_in(db, 'SELECT 1 FROM explorer_gene_info WHERE sensitive = 1 AND symbol IN ({})', syms))
        _genotype(g, db, out['gwas']['items'])
        person = {'items': items, 'count': out['variant_count']}
    limits = [LIMITS[k] for k in ('links', 'clinvar', 'coverage', 'sv', 'gwas', 'links_out')]
    return _envelope(db, _gene_summary(out, person), items, limits, **out)


def condition(cid: str, gid: str | None = None) -> dict[str, Any]:
    """Condition card (summary, inheritance, genes with evidence, GWAS associations, link-outs); with gid also the
    person's notable variants in the linked genes, per-gene coverage and genotypes at GWAS sites. A GWAS trait id
    (e.g. EFO:0004611, LDL cholesterol) returns the same shape with the GWAS part only."""
    db = kb.connect()
    g = _genome(gid) if gid else None
    row = db.execute('SELECT * FROM explorer_conditions WHERE id = ?', (cid,)).fetchone()
    if row:
        cond = {'id': cid, 'kind': 'condition', 'name': row['name'], 'synonyms': json.loads(row['synonyms']),
                'xrefs': json.loads(row['xrefs']), 'summary': row['summary'], 'summary_source': row['summary_source'],
                'summary_url': row['url'], 'reviewed': row['reviewed'], 'inheritance': json.loads(row['inheritance']),
                'sensitive': bool(row['sensitive']), 'related': []}
        traits = json.loads(row['gwas'])
    else:
        t = db.execute('SELECT * FROM explorer_traits WHERE curie = ?', (cid,)).fetchone()
        if t is None:
            raise KeyError(f'unknown condition or trait {cid}')
        related = db.execute('SELECT id, name FROM explorer_conditions WHERE gwas LIKE ?', (f'%"{cid}"%',)).fetchall()
        cond = {'id': cid, 'kind': 'trait', 'name': t['label'], 'synonyms': json.loads(t['reported']), 'xrefs': {},
                'summary': None, 'summary_source': None, 'summary_url': None, 'reviewed': None, 'inheritance': [],
                'sensitive': True, 'related': [dict(r) for r in related]}
        traits = [cid]
    genes: list[dict[str, Any]]
    genes = [_link_row(x) | {'symbol': x['symbol'], 'name': x['name'], 'chrom': x['chrom'],
                             'sensitive': bool(x['sensitive'])}
             for x in db.execute('''SELECT l.*, i.name, i.sensitive, (SELECT chrom FROM genes WHERE symbol = l.symbol
                                    COLLATE NOCASE ORDER BY mane IS NULL LIMIT 1) AS chrom FROM explorer_gene_condition l
                                    LEFT JOIN explorer_gene_info i ON i.symbol = l.symbol WHERE l.condition = ?
                                    ORDER BY l.rank, l.symbol''', (cid,))]
    gw = _gwas_rows(db, f"a.study IN ({_studies(db, traits) or 'NULL'})", ())
    items = None
    if g:
        scan = [x for x in genes if x['rank'] <= SCAN][:MAX_SCAN]
        cov = variants.cds_coverage(g, [x['symbol'] for x in scan]) if scan else {}
        items = _notable(g, db, {x['symbol']: x for x in scan}, cond['sensitive'])
        hit = {v['link']['gene'] for v in items}
        for x in genes:
            c = x['coverage'] = cov.get(x['symbol'])
            x['status'], x['note'] = ('not_scanned', None) if c is None else \
                _assess(x['symbol'], c, g.ploidy(x['chrom'], 1) == 0)
            if x['symbol'] in hit:
                x['status'] = 'variant_noted'
        _genotype(g, db, gw['items'])
    limits = [LIMITS[k] for k in ('links', 'clinvar', 'coverage', 'gwas', 'links_out')]
    if sum(x['rank'] <= SCAN for x in genes) > MAX_SCAN:
        limits.append(f'Only the {MAX_SCAN} best-supported genes were scanned for your variants.')
    out = {'condition': cond, 'genes': genes, 'gwas': gw, 'links': _condition_links(cond, genes, traits)}
    return _envelope(db, _condition_summary(cond, genes, gw, items), items or [], limits, **out)


def region(gid: str, chrom: str, start: int | str, end: int | str, limit: int | None = None) -> dict[str, Any]:
    """The person's variants in chrom:start-end (first `limit`, with `truncated`) and the genes overlapping it."""
    g, c, limit = _genome(gid), _chrom(chrom), limit or MAX_ITEMS
    s, e = int(start), int(end)
    if s < 1 or e < s:
        raise ValueError('need 1 <= start <= end')
    db = kb.connect()
    items, truncated = [], False
    for ln in core.lines(['bcftools', 'query', '-r', f'{c}:{s}-{e}', '-f', variants.FMT, g.variants]):
        if len(items) == limit:
            truncated = True
            break
        items.append(_annotate(variants.shape(g, dict(zip(variants.FIELDS, ln.split('\t')))), False))
    genes = _genes_in(db, c, s, e)
    sens = {r['symbol'] for r in _in(db, 'SELECT symbol FROM explorer_gene_info WHERE sensitive = 1 AND symbol IN ({})',
                                     [x['symbol'] for x in genes])}
    for v in items:
        v['sensitive'] = v['gene'] in sens
    n = f'The first {limit:,} variants' if truncated else f'{len(items):,} variant(s)'
    summary = (f'{n} in chr{c}:{s:,}-{e:,} ({e - s + 1:,} bp), overlapping {len(genes)} gene(s).'
               + (' The list is truncated; narrow the window to see all variants.' if truncated else ''))
    limits = ['Only variant positions are listed; a position without a variant may be reference or not covered.',
              LIMITS['clinvar']]
    return _envelope(db, summary, items, limits, region={'chrom': c, 'start': s, 'end': e}, genes=genes,
                     truncated=truncated)


def _genome(gid: str) -> core.Genome:
    if not re.fullmatch(r'[\w-]+', gid or '') or not (core.GENOMES / gid / 'meta.json').exists():
        raise KeyError(f'no genome {gid}')
    return core.Genome(gid)


def _gene_row(db: sqlite3.Connection, symbol: str) -> sqlite3.Row:
    q = "SELECT * FROM genes WHERE symbol = ? COLLATE NOCASE ORDER BY mane IS NULL, biotype != 'protein_coding' LIMIT 1"
    r = db.execute(q, (symbol,)).fetchone()
    if r is None and re.fullmatch(r'[\w.-]+', symbol or ''):
        a = db.execute(f'SELECT symbol FROM explorer_gene_info WHERE {ALIAS_SQL} LIMIT 1', (f'|{symbol}|',)).fetchone()
        r = a and db.execute(q, (a['symbol'],)).fetchone()
    if r is None:
        raise KeyError(f'unknown gene {symbol}')
    return r


def _transcript(db: sqlite3.Connection, tx: str | None, strand: str) -> dict[str, Any] | None:
    if not tx:
        return None
    parts = db.execute('SELECT start, end, kind FROM exons WHERE transcript = ? ORDER BY start', (tx,)).fetchall()
    exons = [[a, b] for a, b, k in parts if k == 'exon']
    return {'id': tx, 'strand': strand, 'start': exons[0][0], 'end': max(b for _, b in exons), 'exons': exons,
            'cds': [[a, b] for a, b, k in parts if k == 'CDS']} if exons else None


def _link_row(x: sqlite3.Row) -> dict[str, Any]:
    return {'gencc': x['gencc'], 'rank': x['rank'], 'moi': x['moi'], 'submitters': json.loads(x['submitters']),
            'clinvar': CLINVAR_LINK[x['clinvar']], 'medlineplus': bool(x['medlineplus'])}


def _annotate(v: dict[str, Any], sensitive: bool) -> dict[str, Any]:
    """Shared variant dict + tier, evidence, notable and sensitive."""
    c = v['clinvar']
    lof = bool(v['transcript'] and v['transcript'] == variants.mane().get(v['gene']) and
               any(x in variants.LOF for x in v['consequence'].split('&')))
    v['tier'] = variants.tier(v)
    v['litvar'] = LITVAR.format(rs=v['rsid']) if v['rsid'] else None
    v['evidence'] = (f"ClinVar: {c['sig']} ({c['stars']} star{'s' if c['stars'] != 1 else ''}, {c['review']})"
                     if c else None)
    benign = bool(c and not c['conflicting'] and 'benign' in c['sig'].lower())
    v['notable'] = 'clinvar_plp' if c and c['plp'] else 'lof_unclassified' if lof and not benign else None
    if v['notable'] == 'lof_unclassified':
        v['evidence'] = (v['evidence'] + '; ' if v['evidence'] else 'Unclassified: ') + \
            'predicted loss of function on the MANE transcript'
    v['sensitive'] = sensitive
    return v


def _background(v: dict[str, Any]) -> bool:
    """True for the intronic/intergenic variants without ClinVar records that fill most of a large gene."""
    return not v['clinvar'] and set(v['consequence'].split('&')) <= {'intron', 'intergenic'}


def _carried(g: core.Genome, top: list[dict[str, Any]]) -> None:
    """carried on known ClinVar variants: True, False (confidently reference or another allele at depth >= 8) or None
    (no confident call: not assessed)."""
    calls = g.genotypes([(v['chrom'], v['pos'], v['ref'], v['alt']) for v in top], min_dp=8)
    for v in top:
        st = calls[(v['chrom'], v['pos'], v['ref'], v['alt'])]['state']
        v['carried'] = True if st == 'alt' else False if st in ('ref', 'other') else None


@functools.cache
def _known_limits() -> dict[str, str]:
    """{symbol: why small-variant calls cannot rule out disease}: the carrier panel's curated notes (pseudogenes,
    exon deletions, inversions, repeats) plus well-known repeat-expansion and copy-number genes."""
    out = dict.fromkeys(REPEAT_GENES, REPEAT_NOTE) | dict.fromkeys(CNV_GENES, CNV_NOTE)
    try:
        out |= {x['symbol']: x['reason'][:1].lower() + x['reason'][1:].rstrip('.')
                for x in json.loads(CARRIER_GENES.read_text())['genes']
                if x.get('assessability') in ('partial', 'not_assessable') and x.get('reason')}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return out


def _assess(sym: str, cov: dict[str, Any] | None, absent: bool = False) -> tuple[str, str | None]:
    """(status, note) of a gene scan without a notable variant: 'not_found' only when >= 95% of the MANE CDS was
    confidently called, at most 20% of it is paralogous and no curated limit applies; else 'partly_assessed' or
    'not_assessed', with the reason."""
    f = cov['certified_fraction'] if cov else None
    if absent:
        return 'not_assessed', 'not applicable: this genome has no Y chromosome'
    if f is None:  # ponytail: PAR genes land here until variants.gene_rows prefers the MANE (X) row
        return 'not_assessed', 'coverage of a MANE Select coding sequence could not be measured'
    assert cov  # f is not None
    p = cov['paralog_fraction'] or 0
    note = (_known_limits().get(sym) or
            (f'{p:.0%} of the coding sequence lies in paralogous or low-mappability DNA, where short-read calls are '
             'unreliable' if p > MAX_PARALOG else None) or
            (f'only {f:.0%} of the coding sequence was confidently called' if f < MIN_CERTIFIED else None))
    return ('partly_assessed', note) if note else ('not_found', None)


def _clinvar_known(db: sqlite3.Connection, sym: str, top: int = 25) -> dict[str, Any]:
    """Counts and the best-reviewed pathogenic/likely pathogenic ClinVar records for a gene."""
    rows = db.execute('SELECT * FROM clinvar WHERE gene = ?', (sym,)).fetchall()
    plp = [r for r in rows if _plp(r['sig'])]
    conflicting = sum('Conflicting' in r['sig'] for r in rows)
    best = sorted(plp, key=lambda r: (-r['stars'], r['pos']))[:top]
    rs = {}
    if best:
        for v, x in db.execute(f"SELECT vid, rsid FROM explorer_clinvar_rs WHERE vid IN ({','.join('?' * len(best))})",
                               [r['vid'] for r in best]):
            rs.setdefault(v, f'rs{x}')
    return {'counts': {'plp': len(plp), 'plp_2stars': sum(r['stars'] >= 2 for r in plp), 'conflicting': conflicting,
                       'other': len(rows) - len(plp) - conflicting},
            'top': [{'vid': r['vid'], 'chrom': r['chrom'], 'pos': r['pos'], 'ref': r['ref'], 'alt': r['alt'],
                     'rsid': rs.get(r['vid']), 'sig': r['sig'].replace('_', ' '), 'stars': r['stars'],
                     'conditions': r['conditions'], 'type': r['type'], 'carried': None,
                     'url': f"https://www.ncbi.nlm.nih.gov/clinvar/variation/{r['vid']}/"} for r in best],
            'url': f'https://www.ncbi.nlm.nih.gov/clinvar/?term={quote(sym)}%5Bgene%5D'}


def _plp(sig: str) -> bool:
    terms = set(re.split(r'[|/,]', sig.replace(',_', ',')))
    return not any(t.startswith('Conflicting') for t in terms) and bool(terms & {'Pathogenic', 'Likely_pathogenic'})


def _studies(db: sqlite3.Connection, traits: Collection[str]) -> str:
    """Comma-separated ids of the GWAS studies mapped to any of these trait ids."""
    if not traits:
        return ''
    where = ' OR '.join(["(',' || efo || ',') LIKE ?"] * len(traits))
    return ','.join(str(r[0]) for r in db.execute(f'SELECT id FROM explorer_gwas_studies WHERE {where}',
                                                  [f'%,{t},%' for t in traits]))


def _gwas_rows(db: sqlite3.Connection, where: str, args: Sequence[Any], sites: int = 200, fetch: int = 5000) -> dict[str, Any]:
    """Best association per site (smallest p) for up to `sites` sites, with how many associations and traits each has."""
    total = db.execute(f"SELECT count(*), count(DISTINCT a.chrom || ':' || a.pos) FROM explorer_gwas a WHERE {where}",
                       args).fetchone()
    out = {}
    for r in db.execute(f'''SELECT a.*, s.accession, s.pmid, s.author, s.year, s.trait, s.efo, s.efo_label
                            FROM explorer_gwas a JOIN explorer_gwas_studies s ON s.id = a.study WHERE {where}
                            ORDER BY a.p_value LIMIT {fetch}''', args):
        k = (r['chrom'], r['pos'])
        x: dict[str, Any] | None = out.get(k)
        if x is None:
            if len(out) == sites:
                continue
            rs = f"rs{r['rsid']}" if r['rsid'] else None
            x = out[k] = {'rsid': rs, 'chrom': r['chrom'], 'pos': r['pos'], 'ref': r['ref'],
                          'risk_allele': r['risk_allele'], 'p_value': r['p_value'], 'or_beta': r['or_beta'],
                          'ci': r['ci'], 'raf': r['raf'],
                          'trait': r['trait'], 'efo': r['efo'], 'efo_label': r['efo_label'], 'study': r['accession'],
                          'pmid': r['pmid'], 'author': r['author'], 'year': r['year'], 'n': 0, 'traits': [],
                          'url': f'https://www.ebi.ac.uk/gwas/variants/{rs}' if rs else None,
                          'litvar': LITVAR.format(rs=rs) if rs else None}
        x['n'] += 1
        if r['trait'] not in x['traits'] and len(x['traits']) < 5:
            x['traits'].append(r['trait'])
    return {'items': list(out.values()), 'associations': total[0], 'sites': total[1], 'sensitive': True}


def _genotype(g: core.Genome, db: sqlite3.Connection, items: list[dict[str, Any]]) -> None:
    """Add the person's genotype and risk-allele count to GWAS items."""
    calls = _site_calls(g, {(i['chrom'], i['pos'], i['ref']) for i in items if i['ref']})
    known = _site_alleles(db, {(i['chrom'], i['pos']) for i in items})
    for i in items:
        k = (i['chrom'], i['pos'])
        c = calls.get(k, {})
        a = c.get('alleles')
        i['genotype'] = '/'.join(a) if a else None
        i['risk_count'], i['note'] = _risk_count(a, i['ref'], i['risk_allele'], known.get(k, ()))
        i['dp'], i['filter'] = c.get('dp'), c.get('filter')
        if c.get('note'):
            i['note'] = c['note']
        elif g.ploidy(*k) == 0:
            i['note'] = 'not applicable: this genome has no Y chromosome'


def _site_alleles(db: sqlite3.Connection, sites: Iterable[tuple[str, int]]) -> dict[tuple[str, int], collections.Counter[str]]:
    """{site: Counter(base: votes)}: evidence for each site's other allele, used to recognise A/T and C/G sites: the
    single bases GWAS associations report (one vote per association, on either strand), ClinVar's alternate bases (one
    vote each: often a rare allele at a common SNP) and, decisively, the 1000 Genomes alternate of a common SNP (the
    homozygosity panel)."""
    out, by_chrom = collections.defaultdict(collections.Counter), collections.defaultdict(list)
    for c, p in sites:
        by_chrom[c].append(p)
    for c, ps in by_chrom.items():
        q = ','.join('?' * len(ps))
        for p, a, n in db.execute(f'''SELECT pos, risk_allele, count(*) FROM explorer_gwas WHERE chrom = ? AND pos IN ({q})
                                      GROUP BY pos, risk_allele UNION ALL SELECT pos, alt, 1 FROM clinvar WHERE chrom = ?
                                      AND pos IN ({q}) AND length(ref) = 1''', [c, *ps, c, *ps]):
            if a in ('A', 'C', 'G', 'T'):
                out[(c, p)][a] += n
        for i in range(0, len(ps) if PANEL.exists() else 0, 500):
            for ln in core.lines(['tabix', PANEL, *(f'{c}:{p}-{p}' for p in ps[i:i + 500])]):
                _, p, _, alt, _ = ln.split('\t')
                out[(c, int(p))][alt] += 10 ** 6
    return out


def _site_calls(g: core.Genome, sites: Iterable[tuple[str, int, str]]) -> dict[tuple[str, int], dict[str, Any]]:
    """The person's alleles at SNP sites {(chrom, pos, ref)}: from SNV records, else a covering reference block with
    depth >= 8 (or only an indel anchored there). Sites inside a called deletion are left unresolved."""
    want = {(c, p): ref for c, p, ref in sites}
    if not want:
        return {}
    alts, out = {}, {}
    with tempfile.NamedTemporaryFile('w', suffix='.tsv', delete=False) as t:
        for c, p in sorted(want, key=lambda k: (core.CHROMS.index(k[0]), k[1])):
            t.write(f'{c}\t{p}\n')
    try:
        fmt = '%CHROM\t%POS\t%REF\t%ALT\t%FILTER\t[%GT]\t[%DP]\n'
        for ln in core.lines(['bcftools', 'query', '-R', t.name, '-f', fmt, g.variants]):
            c, p, ref, alt, flt, gt, dp = ln.split('\t')
            p, dp = int(p), int(dp) if dp.isdigit() else None
            if len(ref) == len(alt) == 1:
                if (c, p) in want:
                    a = alts.setdefault((c, p), {'alts': [], 'dp': dp, 'filter': flt})
                    a['alts'] += [alt] * sum(x == '1' for x in gt.replace('|', '/').split('/'))
            else:  # bases changed or deleted by an indel / complex variant (an insertion's anchor base is unchanged)
                for q in range(p if ref[0] != alt[0] else p + 1, p + len(ref)):
                    if (c, q) in want:
                        out[(c, q)] = {'alleles': None, 'dp': dp, 'filter': flt,
                                       'note': 'inside a called indel or complex variant'}
    finally:
        os.unlink(t.name)
    for k, a in alts.items():
        n = g.ploidy(*k)
        out[k] = out.get(k) or {'alleles': ([want[k]] * max(0, n - len(a['alts'])) + a['alts'])[:n] if n else None,
                  'dp': a['dp'], 'filter': a['filter']}
    rest = [(c, p, ref, ref) for (c, p), ref in want.items() if (c, p) not in out]
    for (c, p, ref, _), call in g.genotypes(rest, min_dp=8).items():
        ok = call['state'] in ('ref', 'other') and call['ploidy']  # 'other' = only an indel anchored at the site
        out[(c, p)] = {'alleles': [ref] * call['ploidy'] if ok else None, 'dp': call.get('dp'),
                       'filter': call.get('filter')}
    return out


def _risk_count(alleles: list[str] | None, ref: str | None, risk: str | None,
                known: Iterable[str] = ()) -> tuple[int | None, str | None]:
    """Copies of a GWAS risk allele among the person's alleles -> (count or None, note). Authors report risk alleles
    on either strand, so A/T and C/G sites are counted only when heterozygous. The site's other allele is the person's
    own, else what `known` votes for (a Counter from _site_alleles, or a set): an alternate is reported as itself or its
    complement, both outside {ref, complement of ref}, while the complement of ref is also ref read on the other
    strand, so it must outvote them; a tie counts as an A/T or C/G site."""
    if not alleles:
        return None, 'no call (not covered with depth >= 8)'
    if not risk or len(risk) != 1 or not ref:
        return None, 'risk allele not reported as a single base'
    seen, flip = set(alleles) | {ref}, ref.translate(COMP)
    other = (seen | set(known)) - {ref}
    # one study reporting C at a G>A site (rs671) does not make it a C/G site, nor do stray A/T reports at the C/G site
    # rs174545 make it a C>A one
    votes = collections.Counter(known) if not isinstance(known, collections.Counter) else known
    mine = set(alleles) - {ref}
    vf, vp = votes[flip], sum(votes[b] for b in 'ACGT' if b not in (ref, flip))
    if len(mine) == 1:
        pal = mine == {flip}
    else:  # with no evidence at all, the risk allele being ref's complement makes it one
        pal = vf >= vp if vf or vp else risk.translate(COMP) == ref
    if pal:
        het = len(set(alleles)) == 2 and risk in alleles
        return (1, 'A/T or C/G site; heterozygous, so strand does not matter') if het else \
            (None, 'A/T or C/G site: strand ambiguous, not counted')
    if risk in seen:
        return alleles.count(risk), None if other else 'other allele unknown: assumes the forward strand'
    if risk.translate(COMP) in seen:
        return alleles.count(risk.translate(COMP)), 'risk allele read on the opposite strand'
    return 0, None


def _structural(g: core.Genome, chrom: str, s: int, e: int) -> list[dict[str, Any]]:
    """Manta SV and Canvas CNV calls overlapping [s, e] (imprecise breakpoints: orientation only)."""
    out = []
    for path, caller in ((g.sv, 'Manta'), (g.cnv, 'Canvas')):
        if not path.exists():
            continue
        for ln in core.lines(['bcftools', 'query', '-r', f'{chrom}:{s}-{e}', '-f',
                              f'%POS\t%ID\t%INFO/END\t%FILTER\t[%GT]\t{_cn_field(path)}\n', path]):
            pos, vid, end, flt, gt, n = ln.split('\t')
            if vid.startswith('Canvas:REF'):
                continue
            kind = vid.split(':')[1] if caller == 'Canvas' else re.sub(r'^Manta([A-Z]+).*', r'\1', vid)
            out.append({'caller': caller, 'type': kind, 'chrom': chrom, 'start': int(pos),
                        'end': int(end) if end.isdigit() else int(pos), 'filter': flt, 'gt': gt,
                        'cn': int(n) if n.isdigit() else None, 'confidence': 'low'})
    return out


@functools.cache
def _cn_field(path: Path) -> str:
    return '[%CN]' if 'ID=CN,' in core.run(['bcftools', 'view', '-h', path]) else '.'


def _notable(g: core.Genome, db: sqlite3.Connection, genes: dict[str, dict[str, Any]],
             sensitive: bool) -> list[dict[str, Any]]:
    """The person's ClinVar P/LP variants (any stars) and MANE loss-of-function variants (any call quality: check
    `confidence`) in these genes; a ClinVar variant outside any transcript (e.g. a promoter) counts for its ClinVar
    gene."""
    spans = {}
    for r in _in(db, '''SELECT g.symbol, g.chrom, coalesce(min(e.start), g.start) AS s, coalesce(max(e.end), g.end) AS e
                        FROM genes g LEFT JOIN exons e ON e.transcript = g.mane WHERE g.symbol COLLATE NOCASE IN ({})
                        GROUP BY g.id ORDER BY g.mane IS NULL''', list(genes)):
        spans.setdefault(r['symbol'], (r['chrom'], r['s'], r['e']))
    out = []
    for v in variants.query(g, list(spans.values()), include=NOTABLE, pad=2000) if spans else []:
        kind = _annotate(v, sensitive)['notable']
        sym = v['gene'] if v['gene'] in genes else next((x for x in v['clinvar']['genes'] if x in genes), None) \
            if kind == 'clinvar_plp' else None
        if kind and sym:
            v['sensitive'] = sensitive or genes[sym]['sensitive']
            v['link'] = {'gene': sym, 'gencc': genes[sym]['gencc'], 'moi': genes[sym]['moi']}
            out.append(v)
    return out


def _genes_in(db: sqlite3.Connection, c: str, s: int, e: int) -> list[dict[str, Any]]:
    return [dict(r) for r in db.execute(
        '''SELECT symbol, name, biotype, start, end FROM genes WHERE chrom = ? AND start <= ? AND end >= ?
           AND symbol NOT LIKE 'ENSG%' ORDER BY biotype != 'protein_coding', start''', (c, e, s))]


def _gene_links(sym: str, r: sqlite3.Row, i: dict[str, Any]) -> dict[str, str | None]:
    q = quote(sym)
    return {'medlineplus': i.get('url'),
            'clinvar': f'https://www.ncbi.nlm.nih.gov/clinvar/?term={q}%5Bgene%5D',
            'ncbi_gene': f"https://www.ncbi.nlm.nih.gov/gene/{i['ncbi']}" if i.get('ncbi') else
            f'https://www.ncbi.nlm.nih.gov/gene/?term={q}%5Bsym%5D+AND+human%5Borgn%5D',
            'genereviews': f'https://www.ncbi.nlm.nih.gov/books/NBK1116/?term={q}',
            'gnomad': f"https://gnomad.broadinstitute.org/gene/{r['id']}?dataset=gnomad_r4",
            'omim': f"https://omim.org/entry/{i['omim']}" if i.get('omim') else f'https://omim.org/search?search={q}',
            'gencc': f"https://search.thegencc.org/genes/HGNC:{r['hgnc']}" if r['hgnc'] else None,
            'pubmed': f'https://pubmed.ncbi.nlm.nih.gov/?term={q}%5Btiab%5D'}


def _condition_links(cond: dict[str, Any], genes: list[dict[str, Any]], traits: list[str]) -> dict[str, Any]:
    name, x = quote(f'"{cond["name"]}"'), cond['xrefs']
    out = {'medlineplus': cond['summary_url'] if cond['summary_source'] == 'MedlinePlus Genetics' else None,
           'mondo': f"https://monarchinitiative.org/{cond['id']}" if cond['id'].startswith('MONDO:') else None,
           'omim': [f'https://omim.org/entry/{o.split(":")[1]}' for o in x.get('OMIM', [])],
           'orphanet': [f'https://www.orpha.net/en/disease/detail/{o.split(":")[1]}' for o in x.get('Orphanet', [])],
           'medgen': [f'https://www.ncbi.nlm.nih.gov/medgen/{o.split(":")[1]}'
                      for o in x.get('UMLS', []) + x.get('MEDGEN', [])],
           'clinvar': f'https://www.ncbi.nlm.nih.gov/clinvar/?term={name}',
           'genereviews': f'https://www.ncbi.nlm.nih.gov/books/NBK1116/?term={name}',
           'pubmed': f'https://pubmed.ncbi.nlm.nih.gov/?term={name}',
           'gwas_catalog': [f"https://www.ebi.ac.uk/gwas/efotraits/{t.replace(':', '_')}" for t in traits]}
    for x in genes[:20]:
        x['pubmed'] = f"https://pubmed.ncbi.nlm.nih.gov/?term={quote(x['symbol'])}%5Btiab%5D+AND+{name}"
    return out


def _gene_summary(out: dict[str, Any], person: dict[str, Any] | None) -> str:
    gn = out['gene']
    linked = [c for c in out['conditions'] if c['rank'] <= CURATED]
    s = (f"{gn['symbol']} ({gn['name']}) is on chromosome {gn['chrom']}. " +
         (f'GenCC, ClinVar or MedlinePlus link it to {len(linked)} condition(s).' if linked else
          'No established condition link is recorded in GenCC, ClinVar or MedlinePlus.'))
    if person is None:
        return s
    if out['status_note'] and out['status_note'].startswith('not applicable'):
        return s + ' This genome has no Y chromosome, so the gene does not apply.'
    items, n = person['items'], person['count']
    plp = [v for v in items if v['notable'] == 'clinvar_plp']
    lof = [v for v in items if v['notable'] == 'lof_unclassified']
    if not n:
        s += ' No variant was called in or near it.'
    else:
        s += f' You have {n:,} variant(s) in or near it' + \
            (f', {len(plp)} classified pathogenic or likely pathogenic in ClinVar ({_zyg(plp)}).' if plp else
             '; none is classified pathogenic or likely pathogenic in ClinVar.')
    if lof:
        s += f' {len(lof)} predicted loss-of-function variant(s) lack a ClinVar pathogenic classification ({_zyg(lof)})'
        s += '.' if all(v['confidence'] == 'high' for v in lof) else \
            '; check their call quality, low-quality calls are often artefacts.'
    s += _carrier_note(plp + lof, ', '.join(c['moi'] for c in out['conditions'] if c['rank'] <= CURATED))
    f, note = (out['coverage'] or {}).get('certified_fraction'), out['status_note']
    if note:
        s += f" {'Not assessed' if out['status'] == 'not_assessed' else 'Only partly assessed'}: {note}."
    elif f is not None:
        s += f' {f:.0%} of its coding sequence was confidently called.'
    return s


def _zyg(vs: list[dict[str, Any]]) -> str:
    """'1 heterozygous, 1 homozygous' for a list of variants."""
    n = collections.Counter(v['zygosity'] for v in vs)
    return ', '.join(f'{n[z]} {w}' for z, w in (('het', 'heterozygous'), ('hom', 'homozygous'),
                                                ('hemi', 'hemizygous')) if n[z])


def _carrier_note(vs: list[dict[str, Any]], moi: str) -> str:
    """Context for heterozygous variants when every linked inheritance mode is recessive."""
    m = (moi or '').lower()
    if not vs or any(v['zygosity'] != 'het' for v in vs) or 'recessive' not in m or 'dominant' in m:
        return ''
    if len(vs) == 1:
        return ' One copy of a variant for a recessive condition usually means carrier status, not the condition.'
    return (' These variants are each in one copy; whether they sit on the same or on different copies of the gene '
            '(which matters for a recessive condition) cannot be told from these files.')


def _names(xs: list[str], n: int = 3) -> str:
    return ', '.join(xs[:n]) + (f' and {len(xs) - n} more' if len(xs) > n else '')


def _condition_summary(cond: dict[str, Any], genes: list[dict[str, Any]], gw: dict[str, Any],
                       items: list[dict[str, Any]] | None) -> str:
    if cond['kind'] == 'trait':
        s = f"{cond['name']}: {gw['associations']:,} GWAS association(s) at {gw['sites']:,} site(s) with p < 5e-8."
        return s if items is None else s + ' Your genotypes at the top sites are shown; they are not a risk prediction.'
    linked = [x['symbol'] for x in genes if x['rank'] <= CURATED]
    s = (cond['name'] + (f" ({', '.join(cond['inheritance']).lower()})" if cond['inheritance'] else '') +
         f': {len(linked)} gene(s) with an established link' + (f' ({_names(linked)})' if linked else '') + '.')
    if items is None:
        return s
    scanned = [x for x in genes if x['status'] != 'not_scanned']
    base = [x for x in scanned if x['rank'] <= CURATED] or scanned  # what the summary speaks for
    part = [x for x in base if x['status'] in ('partly_assessed', 'not_assessed')]
    if items:
        plp = [v for v in items if v['notable'] == 'clinvar_plp']
        lof = [v for v in items if v['notable'] == 'lof_unclassified']
        hi = [v for v in lof if v['confidence'] == 'high']
        parts = []
        if plp:
            parts.append(f'{len(plp)} variant(s) classified pathogenic or likely pathogenic in ClinVar ({_zyg(plp)})')
        if hi:
            parts.append(f'{len(hi)} predicted loss-of-function variant(s) without a ClinVar pathogenic classification '
                         f'({_zyg(hi)})')
        if len(lof) > len(hi):
            parts.append(f'{len(lof) - len(hi)} lower-quality loss-of-function call(s), often sequencing artefacts')
        s += ' In your genome: ' + '; '.join(parts) + '.' + _carrier_note(plp + hi, ', '.join(cond['inheritance']))
    elif base and any(x['status'] == 'not_found' for x in base):
        s += (' No ClinVar pathogenic or predicted loss-of-function variant was found in '
              f"{_names([x['symbol'] for x in base if x['status'] == 'not_found'])} (coding sequence confidently "
              'called).')
    if part:
        s += f" Only partly assessed: {_names([x['symbol'] for x in part])}" + \
            (f" ({part[0]['note']})." if len(part) == 1 else ' (see each gene).')
    if base and not items:
        s += (' This does not rule the condition out: large deletions or duplications, repeat expansions and most '
              'non-coding changes are not detected.')
    return s


def _envelope(db: sqlite3.Connection, summary: str, items: list[dict[str, Any]], limitations: list[str],
              **rest: Any) -> dict[str, Any]:
    sources = [dict(r) for r in db.execute('SELECT name, version, licence, url FROM explorer_sources')]
    return {'summary': summary, 'items': items, 'limitations': limitations, 'sources': sources, **rest}


# ---------------------------------------------------------------- routes

@route('GET', '/api/search')
def _search_route(h: Handler, q: str = '', **_: str) -> list[dict[str, Any]]:
    return search(q)


@route('GET', '/api/gene/([^/]+)')
def _gene_route(h: Handler, symbol: str, genome: str | None = None, **_: str) -> dict[str, Any]:
    return gene(symbol, genome)


@route('GET', '/api/condition/([^/]+)')
def _condition_route(h: Handler, cid: str, genome: str | None = None, **_: str) -> dict[str, Any]:
    return condition(cid, genome)


@route('GET', '/api/region')
def _region_route(h: Handler, genome: str | None = None, chrom: str | None = None, start: str | None = None,
                  end: str | None = None, **_: str) -> dict[str, Any]:
    if not (genome and chrom and start and end):
        raise ValueError('genome, chrom, start and end are required')
    return region(genome, chrom, start, end)


# ---------------------------------------------------------------- self-check: python3 -m mendel.explorer

def _check_synthetic() -> None:
    assert _risk_count(['A', 'G'], 'A', 'G') == (1, None) and _risk_count(['G', 'G'], 'A', 'G') == (2, None)
    assert _risk_count(['A', 'A'], 'A', 'G') == (0, None) and _risk_count(['A', 'A'], 'A', 'A', {'G'}) == (2, None)
    assert (_risk_count(['A', 'A'], 'A', 'A')[1] or '').startswith('other allele unknown')  # could be an A/T site
    assert _risk_count(['A', 'A'], 'A', 'A', {'T'})[0] is None  # A/T site known from other studies or ClinVar
    assert _risk_count(['G'], 'A', 'G') == (1, None)  # hemizygous
    assert _risk_count(['A', 'C'], 'A', 'G')[0] == 1  # G cannot occur at an A/C site: read as C on the other strand
    assert _risk_count(['A', 'A'], 'A', 'T')[0] is None and _risk_count(['A', 'T'], 'A', 'T')[0] == 1  # A/T site
    assert _risk_count(None, 'A', 'G')[0] is None and _risk_count(['A', 'G'], 'A', None)[0] is None
    vote = collections.Counter
    assert _risk_count(['G', 'G'], 'G', 'A', vote(A=40, C=1)) == (0, None)  # rs671: a C report is G on the other strand
    assert _risk_count(['G', 'A'], 'G', 'C', vote(A=40, C=1))[0] == 1  # ... and its risk allele C counts the G
    assert _risk_count(['C', 'C'], 'T', 'C', vote(C=30, A=5, G=3)) == (2, None)  # rs1229984 (T>C), on both strands
    assert _risk_count(['T', 'T'], 'T', 'A', vote(C=30, A=5, G=3))[0] == 2  # A = T read on the other strand
    assert _risk_count(['C', 'C'], 'C', 'G', vote(G=43, A=17, T=11))[0] is None  # rs174545, a C/G site: stray A/T
    assert _risk_count(['G', 'G'], 'G', 'A', vote(A=1, C=1))[0] is None  # a tie with the complement: not counted
    assert _risk_count(['C', 'C'], 'C', 'T', vote(T=76, C=6, G=1)) == (0, None)  # rs1800407: a rare ClinVar C>G
    assert _risk_count(['C', 'C'], 'C', 'T', vote(G=14, T=7, C=6, A=4))[0] is None  # ref read on the other strand...
    assert _risk_count(['C', 'C'], 'C', 'T', vote(G=14, T=7 + 10 ** 6, C=6, A=4)) == (0, None)  # ... the panel decides
    assert _parse_region('chr7:117,559,590-117,559,600') == ('7', 117559590, 117559600)
    assert _parse_region('chrM:100') == ('MT', 100, 100) and _parse_region('X 5-1') == ('X', 1, 5)
    assert _parse_region('BRCA1') is None and _parse_region('chr99:1-2') is None
    assert _fts('cancer of the breast') == ['"cancer" "breast"*', '"cancer" OR "breast"*']
    assert _plp('Pathogenic,_low_penetrance') and _plp('Likely_pathogenic') and not _plp('Benign')
    assert not _plp('Conflicting_classifications_of_pathogenicity')
    el = ET.fromstring('<x xmlns:h="http://www.w3.org/1999/xhtml"><h:p>A <h:i>B</h:i>\n c.</h:p><h:p>D</h:p></x>')
    assert _paras(el) == 'A B c.\n\nD'
    obo = """data-version: releases/2099-01-01

[Term]
id: MONDO:0005070
name: neoplasm

[Term]
id: MONDO:0000002
name: test cancer syndrome
def: "A made-up syndrome." [PMID:1]
synonym: "TCS" EXACT []
synonym: "tumour thing" BROAD []
xref: OMIM:100000 {source="MONDO:equivalentTo"}
xref: EFO:0000002 {source="MONDO:equivalentTo"}
is_a: MONDO:0005070 ! neoplasm

[Term]
id: MONDO:0000003
name: obsolete old name
is_obsolete: true
replaced_by: MONDO:0000002

[Term]
id: MONDO:0000004
name: dog disease
xref: OMIM:100001 {source="MONDO:equivalentTo"}
is_a: MONDO:0005583

[Term]
id: MONDO:0000005
name: grouped syndrome
xref: OMIM:100005 {source="MONDO:equivalentTo"}

[Term]
id: MONDO:0000006
name: grouped syndrome 1
xref: OMIM:100006 {source="MONDO:equivalentTo"}
is_a: MONDO:0000005

[Term]
id: MONDO:0000007
name: grouped syndrome 2
xref: OMIM:100007 {source="MONDO:equivalentTo"}
is_a: MONDO:0000005
"""
    with tempfile.NamedTemporaryFile('w', suffix='.obo', delete=False) as t:
        t.write(obo)
    try:
        m = _Mondo(t.name)
    finally:
        os.unlink(t.name)
    assert m.version == '2099-01-01' and m.resolve('MONDO:0000003') == 'MONDO:0000002'
    assert m.find(['OMIM:100000']) == m.find([], 'tcs') == 'MONDO:0000002' and m.find(['OMIM:100001']) is None
    assert m.sensitive('MONDO:0000002') and m.equivalents('MONDO:0000002', 'EFO') == ['EFO:0000002']
    c = _cond({}, m, 'MONDO:0000002', 'Test cancer syndrome')
    assert c['summary'] == 'A made-up syndrome.' and 'tumour thing' not in c['syn']
    assert c['xrefs']['OMIM'] == ['OMIM:100000']
    # MedlinePlus groups subtypes: exact name first, else the term that is an ancestor of all mapped ids
    assert m.match(['OMIM:100006'], 'Grouped syndrome') == ('MONDO:0000005', True)
    assert m.match(['OMIM:100006', 'OMIM:100005'], 'Other name') == ('MONDO:0000005', False)
    assert m.match(['OMIM:100006', 'OMIM:100007'], 'Other name') == (None, False)
    assert _rank({'gencc': [{'classification': 'Limited'}], 'clinvar': True, 'medlineplus': False}) == RANK['Limited']
    assert _rank({'gencc': [{'classification': 'Supportive'}], 'clinvar': True, 'medlineplus': False}) == CURATED
    assert _rank({'gencc': [{'classification': 'Supportive'}], 'clinvar': 'weak', 'medlineplus': False}) == SCAN
    assert _rank({'gencc': [], 'clinvar': 'weak', 'medlineplus': False}) == SCAN
    assert _moi('Autosomal dominant+New variant') == 'Autosomal dominant (new variant)' and _moi('mitochondrial') == \
        'Mitochondrial'
    cov = lambda f, p: {'cds_bp': 900, 'certified_fraction': f, 'paralog_fraction': p}  # noqa: E731
    assert _assess('CFTR', cov(0.99, 0)) == ('not_found', None) and _assess('CFTR', None)[0] == 'not_assessed'
    assert {_assess(*a)[0] for a in (('CFTR', cov(0.9, 0)), ('PKD1', cov(1, 0.8)), ('HTT', cov(1, 0)),
                                      ('SMN1', cov(1, 0)), ('PMP22', cov(1, 0)))} == {'partly_assessed'}
    assert _assess('SRY', cov(0, 0), True)[0] == 'not_assessed'
    het, hom = {'zygosity': 'het'}, {'zygosity': 'hom'}
    assert 'carrier' in _carrier_note([het], 'Autosomal recessive') and not _carrier_note([hom], 'Autosomal recessive')
    assert not _carrier_note([het], 'Autosomal dominant, Autosomal recessive')
    assert _zyg([het, hom, het]) == '2 heterozygous, 1 homozygous'
    assert not any(SENSITIVE_RX.search(n) for n in ('tumor necrosis factor receptor-associated periodic syndrome',
                                                     'tumoral calcinosis', 'Osteoporosis-pseudoglioma syndrome',
                                                     'Wolff-Parkinson-White syndrome'))
    assert all(SENSITIVE_RX.search(n) for n in ('Wilms tumor 1', 'paraganglioma', 'Lynch syndrome', 'Prion disease',
                                                 'Parkinson disease'))


def _check_search() -> None:
    keys = lambda q, kind: [h['key'] for h in search(q) if h['kind'] == kind]  # noqa: E731
    assert search('cystic fibrosis')[0]['key'] == 'MONDO:0009061' and 'CFTR' in keys('cystic fibrosis', 'gene')
    assert 'MEFV' in keys('familial mediterranean fever', 'gene')
    assert {'BRCA1', 'BRCA2'} <= set(keys('breast cancer', 'gene')) and keys('breast cancer', 'trait')
    assert search('CFTR')[0]['key'] == 'CFTR' and search('abcc7')[0]['key'] == 'CFTR'
    assert search('ALS')[0]['key'] == 'MONDO:0004976'  # the condition's exact synonym beats IGFALS's alias 'ALS'
    assert search("Parkinson's disease")[0]['key'] == 'MONDO:0005180'  # MedlinePlus PD on the general term
    assert search('ORPHA:586')[0]['key'] == 'MONDO:0009061'
    v = search('rs113993960')[0]
    assert v['kind'] == 'variant' and (v['chrom'], v['start'], v['gene']) == ('7', 117559590, 'CFTR')
    assert core.refseq('7', 117559590, 117559593) == 'ATCT'  # F508del: ClinVar's normalised REF
    r = search('chr7:117,559,590-117,559,600')[0]
    assert r['kind'] == 'region' and 'CFTR' in r['snippet']
    assert search('OMIM:219700')[0]['key'] == search('MONDO:0009061')[0]['key'] == 'MONDO:0009061'


def _check_kb() -> None:
    db = kb.connect()
    rows = db.execute('SELECT chrom, pos, ref FROM explorer_gwas WHERE rowid % 40009 = 1').fetchall()
    assert len(rows) > 10 and all(r['ref'] == core.refseq(r['chrom'], r['pos']) for r in rows), 'GWAS REF mismatch'
    assert db.execute('SELECT count(*) FROM explorer_gwas WHERE p_value >= 5e-8').fetchone()[0] == 0
    n = dict(db.execute('SELECT summary_source, count(*) FROM explorer_conditions GROUP BY summary_source').fetchall())
    assert n['MedlinePlus Genetics'] > 1000 and n['Mondo'] > 3000
    assert db.execute("SELECT count(*) FROM explorer_gene_info WHERE summary_source LIKE '%OMIM%'").fetchone()[0] == 0
    cf = db.execute("SELECT * FROM explorer_gene_condition WHERE symbol = 'CFTR' AND condition = ?", ('MONDO:0009061',))
    cf = cf.fetchone()
    assert cf['gencc'] == 'Definitive' and cf['rank'] == 0 and cf['clinvar'] == 1 and cf['medlineplus'] == 1
    assert db.execute("SELECT sensitive FROM explorer_gene_info WHERE symbol = 'BRCA1'").fetchone()[0] == 1
    assert db.execute("SELECT sensitive FROM explorer_gene_info WHERE symbol = 'CFTR'").fetchone()[0] == 0
    mp = lambda slug: db.execute('SELECT id, sensitive FROM explorer_conditions WHERE url = ?',  # noqa: E731
                                 (f'https://medlineplus.gov/genetics/condition/{slug}',)).fetchone()
    assert tuple(mp('parkinsons-disease')) == ('MONDO:0005180', 1), 'MedlinePlus PD must map to the general term'
    assert mp('spinal-muscular-atrophy')[0] == 'MONDO:0001516' and mp('cystic-fibrosis')[0] == 'MONDO:0009061'
    hboc = db.execute("SELECT rank FROM explorer_gene_condition WHERE symbol IN ('BRCA1', 'BRCA2') AND condition = ?",
                      ('MONDO:0003582',)).fetchall()
    assert len(hboc) == 2 and all(r[0] <= CURATED for r in hboc), 'BRCA1/2 must be established for HBOC'
    curated = REPEAT_GENES | CNV_GENES
    known = {r[0] for r in _in(db, 'SELECT symbol FROM genes WHERE symbol IN ({})', list(curated))}
    assert known == curated, f'unknown curated gene symbols: {curated - known}'


def _gid() -> str:
    gs = [g.id for g in core.genomes()]
    assert gs, 'no genomes imported'
    return gs[0]


def _check_views() -> None:
    gid = _gid()
    r = gene('CFTR', gid)
    tx, cov = r['transcript'], r['coverage']
    assert tx['id'] == 'ENST00000003084' and len(tx['exons']) == len(tx['cds']) == 27
    assert all(core.refseq('7', a, a + 2) == 'ATG' for a, _ in tx['cds'][:1])  # MANE CDS starts at the start codon
    assert cov['cds_bp'] > 4000 and cov['certified_fraction'] > 0.9
    assert next(c for c in r['conditions'] if c['id'] == 'MONDO:0009061')['gencc'] == 'Definitive'
    assert r['clinvar']['counts']['plp'] > 500 and r['items'] and all(i['ref'] for i in r['gwas']['items'])
    assert all(v['chrom'] == '7' and tx['start'] - 2000 <= v['pos'] <= tx['end'] + 2000 for v in r['items'])
    assert r['status'] in ('not_found', 'variant_noted') and r['variant_count'] == len(r['items'])
    assert {v['carried'] for v in r['clinvar']['top']} <= {True, False, None}
    c = condition('MONDO:0009061', gid)
    assert c['condition']['inheritance'] == ['Autosomal recessive'] and c['genes'][0]['symbol'] == 'CFTR'
    assert c['genes'][0]['status'] in ('not_found', 'variant_noted', 'partly_assessed')
    assert c['sources'] and c['limitations'] and c['summary']
    # 'not found' is never claimed where short reads cannot see the main disease alleles
    for cid, sym in (('MONDO:0001516', 'SMN1'), ('MONDO:0007739', 'HTT'), ('MONDO:0008728', 'CYP21A2')):
        x = next(x for x in condition(cid, gid)['genes'] if x['symbol'] == sym)
        assert x['status'] in ('partly_assessed', 'variant_noted') and x['note'], (cid, sym, x['status'])
    b = gene('RBFOX1', gid)  # 1.7 Mb: the capped list keeps ClinVar and exonic variants, the count stays exact
    capped = b['variant_count'] > MAX_ITEMS  # a real 30x genome has more than MAX_ITEMS here; the demo's sparser one not
    assert bool(b['truncated']) == capped and len(b['items']) == min(MAX_ITEMS, b['variant_count'])
    t = condition('MONDO:0004989', gid)  # a GWAS trait (breast carcinoma)
    assert t['condition']['kind'] == 'trait' and any(i['risk_count'] is not None for i in t['gwas']['items'])
    g = region(gid, 'chr7', 117559000, 117561000)
    assert 'CFTR' in [x['symbol'] for x in g['genes']] and not g['truncated']
    g = region(gid, '1', 1, 20_000_000)
    assert g['truncated'] and len(g['items']) == 5000


def _check_speed() -> None:
    gid, out = _gid(), []
    for fn, arg in ((gene, 'CFTR'), (gene, 'BRCA2'), (condition, 'MONDO:0009061'), (condition, 'MONDO:0018088')):
        fn(arg, gid)  # warm the per-chromosome caches
        t = time.time()
        fn(arg, gid)
        out.append((arg, time.time() - t))
    print('     ' + ', '.join(f'{a} {s:.2f}s' for a, s in out))
    assert all(s < 1.5 for _, s in out), 'slower than 1.5 s (is the machine busy?)'


def _check_family() -> None:
    """Children's variants and GWAS genotypes must be explainable by their parents (trios from family.json)."""
    f = core.DATA / 'family' / 'family.json'
    trios = json.loads(f.read_text()).get('trios', []) if f.exists() else []
    if not trios:
        return print('     skipped: no trio among the imported genomes (the family analysis finds them)')
    cache, n_var, ok_var, n_gt, ok_gt = {}, 0, 0, 0, 0
    for t in trios:
        for sym in ('CFTR', 'MEFV', 'HBB', 'BRCA2'):
            child, dad, mom = (cache.setdefault((sym, i), gene(sym, i)) for i in (t['child'], t['father'], t['mother']))
            held = {(v['chrom'], v['pos'], v['ref'], v['alt']) for p in (dad, mom) for v in p['items']}
            for v in child['items']:
                if v['confidence'] == 'high':
                    n_var += 1
                    ok_var += (v['chrom'], v['pos'], v['ref'], v['alt']) in held
            gts = [{(i['chrom'], i['pos']): i['genotype'] for i in p['gwas']['items']} for p in (child, dad, mom)]
            for k, c in gts[0].items():
                d, m = gts[1].get(k), gts[2].get(k)
                if c and d and m and k[0] in core.AUTOSOMES:
                    a, b = c.split('/')
                    n_gt += 1
                    ok_gt += (a in d.split('/') and b in m.split('/')) or (b in d.split('/') and a in m.split('/'))
    print(f'     {ok_var}/{n_var} high-confidence child variants seen in a parent, '
          f'{ok_gt}/{n_gt} child GWAS genotypes consistent with the parents')
    assert n_var > 100 and ok_var / n_var > 0.97 and n_gt > 20 and ok_gt / n_gt > 0.97


if __name__ == '__main__':
    import sys
    failed = 0
    for name, fn in (('synthetic parsers and risk-allele logic', _check_synthetic), ('knowledge base tables', _check_kb),
                     ('search', _check_search), ('gene / condition / region views', _check_views),
                     ('response time', _check_speed), ('family consistency', _check_family)):
        try:
            fn()
            print(f'PASS {name}')
        except Exception as e:
            failed += 1
            print(f'FAIL {name}: {type(e).__name__}: {e}')
    sys.exit(1 if failed else 0)
