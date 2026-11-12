"""Pharmacogenomics: a native, PharmCAT-compatible star-allele caller (PharmCAT itself is never run).

PharmCAT 3.4.0's data (allele definitions, phenotype maps, CPIC/DPWG/FDA guidance; MPL-2.0) is read from
resources/pgx. Definition positions are REF-checked and normalised once (kb_step -> table pgx_sites) and genotyped
with Genome.genotypes(): hom-ref only where a PASS reference block of depth >= 8 covers the site, alt calls only if
PASS with a plausible allele balance; anything else is a missing position, never assumed reference. The matcher
follows PharmCAT's Named Allele Matcher for unphased data: alleles whose defining positions are all missing drop out,
unspecified positions of the rest take the reference allele, both haplotypes must fit the genotype at every position,
a diplotype scores the defined positions of its alleles (IUPAC wobbles matching the reference count one less) and all
top scores are kept (a tie = ambiguous). DPYD/RYR1 use PharmCAT's lowest-function rule, NAT2 its unphased priority
list, SLCO1B1 falls back to rs4149056, G6PD is haploid in males, MT-RNR1 is read from MT calls, and CYP2D6 and
HLA-A/B are not assessed.
Result keys: summary; items = genes whose result changes a recommendation ({gene, diplotype, phenotype,
activity_score, drugs, evidence, confidence, sensitive}); genes = one row per gene incl. MT-RNR1 ({gene, status
'called'|'not_called', diplotype (display; ' or ' between tied calls), diplotypes [{diplotype, alleles, functions,
phenotype, activity_score, lookup}], phenotype, activity_score, ambiguous, partial (positions missing), confidence
'high'|'medium'|'low'|None, group 'actionable'|'typical'|'indeterminate'|'informational'|'not_called', drugs (the
ones this gene changes), evidence, positions {total, called, missing, why}, variants (shared variant shape,
non-reference calls), extra (CYP2C9 rs12777823), notes, sensitive}); drugs = [{drug, action, genes,
recommendations [{source 'CPIC'|'DPWG'|'FDA', guideline, url, strength, recommendation, implications, population,
lookup {gene: value}, action (ClinPGx tags it as dosing / alternative-drug / other guidance and it says more than
'prescribe as usual'; FDA label text counts only where CPIC/DPWG are silent on that drug), drivers (genes whose result
triggers it), applies_to (diplotypes, when a tie changes the lookup)}], notes}], actionable first; not_assessed =
[{gene, reason, how, drugs}]; advanced = {data_version, min_depth, cyp2d6 (SNV-only provisional call, variants and
SV/CNV copy-number hints; never used for drugs)}; limitations; sources.
"""
import functools
import html
import itertools
import json
import os
import re
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from . import core, kb

PGX = core.RES / 'pgx'
MIN_DP = 8  # depth for a reference block to count as a hom-ref call (the provider's own PASS threshold)
GENES = ('ABCG2', 'CACNA1S', 'CFTR', 'CYP2B6', 'CYP2C19', 'CYP2C9', 'CYP3A4', 'CYP3A5', 'CYP4F2', 'DPYD', 'F2', 'F5',
         'G6PD', 'IFNL3', 'NAT2', 'NUDT15', 'RYR1', 'SLCO1B1', 'TPMT', 'UGT1A1', 'VKORC1')
IUPAC = dict(R='AG', Y='CT', S='CG', W='AT', K='GT', M='AC', B='CGT', D='AGT', H='ACT', V='ACG', N='ACGT')
UNDOCUMENTED_AS_REF = {'CACNA1S', 'DPYD', 'G6PD', 'NUDT15', 'RYR1', 'TPMT'}  # PharmCAT's toxicity-gene rule
HAPB3 = 'c.1129-5923C>G, c.1236G>A (HapB3)'
HAPB3_INTRONIC = 'c.1129-5923C>G'
MT_RISK = ('increased risk', 'uncertain risk', 'normal risk')
TYPICAL = {'Normal Metabolizer', 'Normal Function', 'Normal', 'Uncertain Susceptibility', 'Factor V Leiden negative',
           'Prothrombin 20210A negative', 'ivacaftor non-responsive in CF patients',
           'normal risk of aminoglycoside-induced hearing loss'}
TAGS = ('dosingInformation', 'alternateDrugAvailable', 'otherPrescribingGuidance')  # ClinPGx's curated advice tags
# ponytail: a tagged recommendation counts as advice unless every sentence matches these "prescribe as usual"
# patterns; upgrade to a per-recommendation action flag if new guideline wording slips past them.
STANDARD = re.compile(
    r'(initiate therapy with (the )?(recommended starting|standard recommended|recommended standard of care) dos(e|ing)'
    r'|initiate standard starting (daily )?dose|initiate \S+ with standard dosing.*|no recommendation|no action is '
    r'(required|needed) for (this|the) gene-drug interaction|use \S+ (per standard dosing guidelines|according to the '
    r'product label)|if considering \S+, use at standard dose.*|the guideline does not provide a recommendation.*|use '
    r'aminoglycoside antibiotics at standard doses.*|evaluate regularly for hearing loss.*|no adjustments needed from '
    r'typical dosing.*|(use|utiliz\w+) therapeutic drug monitoring.*|in accordance with the (\S+ )?prescribing '
    r'information.*|(there is )?no (need|reason) to avoid.*|inform the patient.*|(no \S+ genotype is available|(based '
    r'on \S+ status, )?clinical findings, family history, further genetic testing and other laboratory data should '
    r'guide use).*|(may )?(results?|alters?|affects?) (in )?(higher|lower|systemic|dosage).*|see label for more '
    r'information.*|note: the fda table refers to.*)\.?', re.I)
INFORMATIONAL = {'CFTR'}  # ivacaftor guidance applies only to people diagnosed with cystic fibrosis
PHENOTYPE_WORDS = re.compile(r'\b(ultrarapid|rapid|normal|intermediate|poor)\b(?=(?:,? (?:or|and) \w+)* '
                             r'(?:metabolizer|acetylator))', re.I)
TYPICAL_VALUES = TYPICAL | {'2.0'}  # lookup values of a typical result (activity score genes)
CONTEXT = [  # (gene, phenotype contains, plain-language note)
    ('RYR1', 'Uncertain', 'No malignant hyperthermia variant was found among those checked. This does not rule out '
                          'susceptibility: about half of susceptible people have no known variant.'),
    ('CACNA1S', 'Uncertain', 'No malignant hyperthermia variant was found among those checked; this does not rule out '
                             'susceptibility.'),
    ('G6PD', 'Variable', 'One deficient copy: enzyme activity can range from normal to deficient, so an enzyme '
                         'activity test is needed before G6PD-sensitive medicines.'),
    ('UGT1A1', 'Poor', 'Two decreased-function copies usually cause Gilbert syndrome, a common and harmless mild '
                       'rise in bilirubin.'),
    ('F5', 'positive', 'Factor V Leiden also raises the chance of blood clots in the veins (more with two copies than '
                       'one), although most people with one copy never have one; mention it before estrogen-containing '
                       'medicines, surgery or long immobility.'),
    ('F2', 'positive', 'The prothrombin 20210A variant also raises the chance of blood clots in the veins, although '
                       'most people with one copy never have one; mention it before estrogen-containing medicines, '
                       'surgery or long immobility.'),
    ('IFNL3', '', 'The CPIC guideline linking IFNL3 to peginterferon response has been retired; shown for information '
                  'only.')]
UNSURE = 'These differ in phenotype, so the phenotype is uncertain'
NOT_ASSESSED = {
    'CYP2D6': ('Not called: whole-gene deletion (*5), duplications (xN) and CYP2D6/CYP2D7 hybrids (*13, *36, *68) '
               'change the result and need copy-number analysis of the reads, which SNV/indel calls cannot provide '
               '(in CPIC\'s Near Eastern frequencies roughly 1 person in 6 carries such an allele; an apparent *4/*4 '
               'may be *4/*5, a normal metabolizer may be ultrarapid).',
               'Clinical CYP2D6 test with copy number, or a copy-number-aware caller on aligned reads (e.g. '
               'StellarPGx, Cyrius, PyPGx).'),
    'HLA-A': ('Not assessed: HLA alleles (*31:01) need HLA typing from the raw reads; they cannot be read from the '
              'variant file.', 'Clinical HLA typing, or HLA typing from the FASTQ files (e.g. T1K, optional).'),
    'HLA-B': ('Not assessed: HLA alleles (*57:01, *58:01, *15:02) need HLA typing from the raw reads; they cannot be '
              'read from the variant file.', 'Clinical HLA typing, or HLA typing from the FASTQ files (e.g. T1K, '
              'optional).')}


def kb_step(db: sqlite3.Connection) -> None:
    """Table pgx_sites: every allele-defining position (PharmCAT definitions + CPIC MT-RNR1 variants), its REF check
    against our reference, and the normalised site(s) (atoms) each allele has in variants.vcf.gz."""
    db.executescript('''
      DROP TABLE IF EXISTS pgx_sites;
      CREATE TABLE pgx_sites(gene TEXT, idx INT, chrom TEXT, pos INT, rsid TEXT, ref TEXT, allele TEXT, atoms TEXT,
                             ref_ok INT);
      CREATE INDEX pgx_sites_gene ON pgx_sites(gene);''')
    rows: list[list[Any]] = []
    for gene, variants in _raw_positions():
        for i, v in enumerate(variants):
            chrom, pos, ref = v['chromosome'].removeprefix('chr'), v['position'], v['ref']
            ok = int(core.refseq(chrom, pos, pos + len(ref) - 1) == ref)
            for a in v['alts']:
                atoms = None
                if len(a) == len(ref) > 1:  # MNP: callers report its SNVs as separate records
                    atoms = [[chrom, pos + k, r, x] for k, (r, x) in enumerate(zip(ref, a)) if r != x]
                rows.append([gene, i, chrom, pos, v.get('rsid'), ref, a, atoms, ok])
    todo = [r for r in rows if r[7] is None]
    for r, atom in zip(todo, _normalise([(r[2], r[3], r[5], r[6]) for r in todo])):
        r[7] = [atom]
    db.executemany('INSERT INTO pgx_sites VALUES (?,?,?,?,?,?,?,?,?)',
                   [r[:7] + [json.dumps(r[7]), r[8]] for r in rows])


def _raw_positions() -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """(gene, variants) from the PharmCAT definitions (+ exemption extra positions) and MT-RNR1."""
    for f in sorted(PGX.glob('*_translation.json')):
        d = json.loads(f.read_text())
        yield d['gene'], d['variants'] + _exemptions().get(d['gene'], {}).get('extraPositions', [])
    yield 'MT-RNR1', _mt_variants()


@functools.cache
def _mt_variants() -> list[dict[str, Any]]:
    """CPIC MT-RNR1 variants (names like m.1555A>G, m.961T>del) as VCF-style positions; 'names' maps alt -> name."""
    out = {}
    for name in json.loads((PGX / 'MT_RNR1.json').read_text())['haplotypes']:
        m = re.fullmatch(r'm\.(\d+)([ACGT])>([ACGT]|del)', name)
        if not m:  # 'Reference', and m.961T>del+Cn (variable C insertion) has no single representation
            continue
        p, r, a = int(m[1]), m[2], m[3]
        if a == 'del':
            p -= 1
            r = core.refseq('MT', p) + r
            a = r[0]
        v = out.setdefault((p, r), {'chromosome': 'MT', 'position': p, 'ref': r, 'alts': [], 'rsid': None, 'names': {}})
        v['alts'].append(a)
        v['names'][a] = name
    return [out[k] for k in sorted(out)]


def _normalise(recs: Sequence[core.Site]) -> list[list[str | int]]:
    """bcftools norm (left-align, trim) of (chrom, pos, ref, alt) records against our reference."""
    if not recs:
        return []
    with tempfile.NamedTemporaryFile('w', suffix='.vcf', delete=False) as t:
        t.write('##fileformat=VCFv4.2\n' + ''.join(f'##contig=<ID={c}>\n' for c in core.CHROMS))
        t.write('#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n')
        for k in sorted(range(len(recs)), key=lambda k: (core.CHROMS.index(recs[k][0]), recs[k][1])):
            t.write('{}\t{}\t{k}\t{}\t{}\t.\t.\t.\n'.format(*recs[k], k=k))
    try:
        out = {}
        for ln in core.lines(['bcftools', 'norm', '-f', core.REF, '-c', 'w', t.name]):
            if not ln.startswith('#'):
                c, p, k, r, a = ln.split('\t')[:5]
                out[int(k)] = [c, int(p), r, a]
    finally:
        os.unlink(t.name)
    return [out[k] for k in range(len(recs))]


@functools.cache
def _sites() -> dict[str, dict[int, dict[str, Any]]]:
    """pgx_sites grouped as {gene: {idx: position}} (built on first use if setup has not run yet)."""
    db = kb.connect()
    try:
        rows = db.execute('SELECT * FROM pgx_sites').fetchall()
    except sqlite3.OperationalError:
        kb_step(db)
        db.commit()
        rows = db.execute('SELECT * FROM pgx_sites').fetchall()
    out = {}
    for r in rows:
        p = out.setdefault(r['gene'], {}).setdefault(r['idx'], {'chrom': r['chrom'], 'pos': r['pos'], 'rsid': r['rsid'],
                                                                'ref': r['ref'], 'ok': bool(r['ref_ok']), 'alts': {}})
        p['alts'][r['allele']] = [tuple(a) for a in json.loads(r['atoms'])]
    return out


@functools.cache
def _json(name: str) -> Any:
    return json.loads((PGX / name).read_text())


def _exemptions() -> dict[str, Any]:
    return _json('exemptions.json')


@functools.cache
def definition(gene: str) -> dict[str, Any]:
    """A gene's positions (with normalised atoms) and named alleles after PharmCAT's exemptions."""
    sites = _sites()[gene]
    if gene == 'MT-RNR1':
        vs = _mt_variants()
        return {'gene': gene, 'positions': [sites[i] for i in range(len(vs))], 'extra': [],
                'names': {(i, a): n for i, v in enumerate(vs) for a, n in v['names'].items()}}
    d = _json(f'{gene}_translation.json')
    ex = _exemptions().get(gene, {})
    ignored = {p['position'] for p in ex.get('ignoredPositions', [])}
    keep = [i for i, v in enumerate(d['variants']) if v['position'] not in ignored]
    alleles = {a['name']: [a['alleles'][i] for i in keep] for a in d['namedAlleles']
               if a['name'] not in ex.get('ignoredAlleles', [])}
    n = len(d['variants'])
    return {'gene': gene, 'positions': [sites[i] for i in keep], 'alleles': alleles,
            'reference': next(a['name'] for a in d['namedAlleles'] if a['reference']),
            'sub': d.get('suballelesMap') or {},
            'extra': [sites[i] for i in range(n, n + len(ex.get('extraPositions', [])))],
            'amp1': set(ex.get('amp1Positions', [])), 'required': set(ex.get('requiredPositions', [])),
            'priorities': ex.get('unphasedDiplotypePriorities', []), 'version': d['version']}


def _expand(x: str) -> frozenset[str]:
    """Alleles a definition cell accepts: IUPAC wobbles, 'A or B' repeat wobbles, else itself."""
    if len(x) == 1 and x in IUPAC:
        return frozenset(IUPAC[x])
    return frozenset(x.split(' or '))


def label(p: dict[str, Any]) -> str:
    return p['rsid'] or f"{p['chrom']}:{p['pos']}"


# --- genotypes -----------------------------------------------------------------------------------------------------

def observe(g: core.Genome, defs: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Genotype every position of the given definitions: {gene: [obs]} with obs = {'gt': tuple of definition alleles
    (one per copy) or None, 'why', 'as_ref' (genotype if undocumented alleles are read as reference), 'dp', 'flags'}."""
    positions = [p for d in defs for p in d['positions'] + d['extra']]
    atoms = {a for p in positions for al in p['alts'].values() for a in al}
    calls = g.genotypes(atoms, min_dp=MIN_DP)
    recs = _records(g.variants, atoms)
    obs = {id(p): _genotype(p, calls, recs, g.ploidy(p['chrom'], p['pos'])) for p in positions}
    return {d['gene']: [obs[id(p)] for p in d['positions']] for d in defs} | \
           {d['gene'] + ':extra': [obs[id(p)] for p in d['extra']] for d in defs if d['extra']}


def _records(path: Path, atoms: Iterable[core.Site]) -> dict[str, list[dict[str, Any]]]:
    """Variant records overlapping the sites, by chromosome (to spot undocumented alleles and spanning deletions)."""
    with tempfile.NamedTemporaryFile('w', suffix='.tsv', delete=False) as t:
        for c, p in sorted({a[:2] for a in atoms}, key=lambda x: (core.CHROMS.index(x[0]), x[1])):
            t.write(f'{c}\t{p}\n')
    out = {}
    try:
        fmt = '%CHROM\t%POS\t%REF\t%ALT\t%FILTER\t[%GT]\t[%AD]\n'
        for ln in core.lines(['bcftools', 'query', '-R', t.name, '-f', fmt, path]):
            c, p, r, a, flt, gt, ad = ln.split('\t')
            out.setdefault(c, {})[(int(p), r, a)] = {'pos': int(p), 'ref': r, 'alt': a, 'filter': flt, 'gt': gt,
                                                     'ad': ad}
    finally:
        os.unlink(t.name)
    return {c: list(v.values()) for c, v in out.items()}


def _snv(r: str, a: str) -> bool:
    return len(r) == len(a) == 1


def _genotype(p: dict[str, Any], calls: Mapping[core.Site, Mapping[str, Any]], recs: dict[str, list[dict[str, Any]]],
              ploidy: int) -> dict[str, Any]:
    """One position's genotype as definition alleles, or None with the reason (never assumes reference)."""
    own = {a for al in p['alts'].values() for a in al}
    at = {a[1]: _snv(a[2], a[3]) for a in own}
    o = {'gt': None, 'why': None, 'dp': None, 'flags': []}
    if not p['ok']:
        return o | {'why': 'definition does not match the reference genome'}
    undoc, cross = [], {}
    for r in recs.get(p['chrom'], ()):
        if (p['chrom'], r['pos'], r['ref'], r['alt']) in own:
            continue
        if r['pos'] in at:
            if _snv(r['ref'], r['alt']) != at[r['pos']]:  # an indel sharing an SNV's anchor base leaves it unchanged
                cross.setdefault(r['pos'], []).append(r)
            elif r['filter'] != 'PASS':  # a low-quality call leaves the genotype unknown, not undocumented
                return o | {'why': f"filtered call ({r['filter']})"}
            else:
                undoc.append(f"{r['ref']}>{r['alt']}")
        elif len(r['ref']) > 1 and any(r['pos'] < q < r['pos'] + len(r['ref']) for q in at):
            return o | {'why': f"inside a deletion called at {r['pos']}"}
    dose = {}
    for allele, atoms in p['alts'].items():
        cs = [calls[a] for a in atoms]
        states = {c['state'] for c in cs}
        if 'alt' not in states:
            continue
        if states != {'alt'} or len({c['dosage'] for c in cs}) > 1:
            return o | {'why': 'multi-base allele only partly present'}
        c = cs[0]
        gt = c['gt'].replace('|', '/').split('/')
        if c['filter'] != 'PASS':
            return o | {'why': f"filtered call ({c['filter']})"}
        if '.' in gt:
            return o | {'why': 'partial genotype'}
        if ploidy == 1 and len(set(gt)) > 1:
            return o | {'why': 'heterozygous call on a haploid chromosome'}
        rec = next((r for r in recs.get(p['chrom'], ()) if (p['chrom'], r['pos'], r['ref'], r['alt']) == atoms[0]),
                   None)
        ab = _balance(rec, recs.get(p['chrom'], ()))
        if ploidy == 2 and c['dosage'] == 1 and ab is not None and not 0.2 <= ab <= 0.8:
            return o | {'why': f"allele balance {ab:.2f} does not support the heterozygous call (the reads suggest "
                               f"{'two copies' if ab > 0.8 else 'no copy'})"}
        if ploidy == 2 and c['dosage'] == 2 and ab is not None and ab < 0.7:
            return o | {'why': f'allele balance {ab:.2f} does not support the homozygous call (the reads suggest one '
                               'copy)'}
        dose[allele] = c['dosage']
        o['dp'] = c['dp']
        o['flags'] += _flags(p, atoms[0], c, ab, ploidy)
    total = sum(dose.values())
    if total > ploidy:
        return o | {'why': 'conflicting calls'}
    gt = tuple(a for a, n in dose.items() for _ in range(n)) + (p['ref'],) * (ploidy - total)
    if undoc:  # PharmCAT does not call a gene with an allele outside its definitions (except toxicity genes)
        return o | {'why': f"undocumented allele {', '.join(undoc)}", 'as_ref': gt}
    if not total:
        for a in own:
            c = calls[a]
            if not (c['state'] == 'ref' and c.get('filter') == 'PASS' or c['state'] == 'other' and a[1] in cross
                    and all(r['filter'] == 'PASS' for r in cross[a[1]])):
                return o | {'why': 'not confidently called'}
            o['dp'] = o['dp'] or c.get('dp')
    return o | {'gt': gt}


def _balance(rec: dict[str, Any] | None, recs: Iterable[dict[str, Any]] = ()) -> float | None:
    """Alt read fraction of a call (None without usable AD, or below 10 reads). Reads of other alt alleles called at
    the same position count in the total, so each allele of a split 1/2 call reads about 0.5 rather than 1.0."""
    def ad(r: dict[str, Any]) -> list[int]:
        return [int(x) for x in r.get('ad', '.').split(',') if x.isdigit()]
    own = ad(rec or {})
    if len(own) != 2:
        return None
    assert rec  # an AD pair comes from a record
    total = sum(own) + sum(ad(r)[1] for r in recs if r is not rec and r['pos'] == rec['pos'] and '1' in r['gt']
                           and len(ad(r)) == 2)
    return own[1] / total if total >= 10 else None


def _flags(p: dict[str, Any], atom: core.Site, call: Mapping[str, Any], ab: float | None, ploidy: int) -> list[str]:
    flags = []
    if call.get('dp') is not None and call['dp'] < 15:
        flags.append('low depth')
    if ab is not None and ploidy == 2 and call['dosage'] == 1 and not 0.25 <= ab <= 0.75:
        flags.append(f'allele balance {ab:.2f}')
    if ab is not None and ploidy == 1 and ab < 0.9:  # ponytail: heteroplasmy only from called sites' AD; low-level
        flags.append(f'possible heteroplasmy or mosaicism ({ab:.0%} of reads)')  # needs a read-level MT pileup
    tags = core.difficult(p['chrom'], atom[1], atom[1] + len(atom[2]) - 1)
    if 'lowmap_segdup' in tags:
        flags.append('paralogous / low-mappability region')
    if 'repeat' in tags and not _snv(atom[2], atom[3]):
        flags.append('indel in repeat or homopolymer')
    return flags


# --- matching ------------------------------------------------------------------------------------------------------

def match(d: dict[str, Any], geno: list[Any]) -> list[tuple[int, tuple[str, ...]]]:
    """PharmCAT's Named Allele Matcher on unphased genotypes: [(score, (allele1, allele2))], best first.

    Alleles whose defining positions are all missing drop out; unspecified positions take the reference allele
    (PharmCAT's assume-reference mode); wobbles count one less when they match the reference base."""
    # ponytail: unphased only (provider gVCFs carry no phase); upgrade: phase children from parents and accept phased
    # haplotypes here, which removes the "presumed in trans" ties for multi-variant genes.
    avail = [i for i, x in enumerate(geno) if x is not None]
    if not avail:
        return []
    refal = d['alleles'][d['reference']]
    pats = {}
    for name, al in d['alleles'].items():
        score = sum(al[i] is not None for i in avail)
        if not score:
            continue
        pat = []
        for i in avail:
            x = al[i] if al[i] is not None else refal[i]
            if al[i] is None and len(_expand(x)) > 1:
                x = d['positions'][i]['ref']
            pat.append((_expand(x), al[i] is not None and len(_expand(al[i])) > 1))
        pats[name] = (score, pat)
    gs = [geno[i] for i in avail]
    refs = [d['positions'][i]['ref'] for i in avail]
    names = [n for n, (_, pat) in pats.items() if all(s & set(x) for (s, _), x in zip(pat, gs))]
    out = []
    if len(gs[0]) == 1:
        for n in names:
            score, pat = pats[n]
            out.append((score - sum(w and x[0] == r for (_, w), x, r in zip(pat, gs, refs)), (n,)))
    else:
        for a, b in itertools.combinations_with_replacement(names, 2):
            pen = 0
            for (sa, wa), (sb, wb), (x, y), r in zip(pats[a][1], pats[b][1], gs, refs):
                fits = [(wa and u == r) + (wb and v == r) for u, v in {(x, y), (y, x)} if u in sa and v in sb]
                if not fits:
                    break
                pen += min(fits)
            else:
                out.append((pats[a][0] + pats[b][0] - pen, tuple(sorted((a, b), key=_order(d)))))
    return sorted(out, key=lambda x: -x[0])


def _order(d: dict[str, Any]) -> Callable[[str], tuple[int, int, str]]:
    """Star alleles in numeric order (*2/*17/*38), otherwise the reference allele first."""
    def key(name: str) -> tuple[int, int, str]:
        m = re.match(r'\*(\d+)(.*)', name)
        return (0, int(m[1]), m[2]) if m else (1, name != d['reference'], name)
    return key


def _top(d: dict[str, Any], cands: list[tuple[int, tuple[str, ...]]], geno: list[Any],
         notes: list[str]) -> list[tuple[str, ...]]:
    """Top-scoring diplotypes; NAT2's unphased priority list overrides scores like PharmCAT."""
    if not cands:
        return []
    het = sum(len(set(x)) > 1 for x in geno if x)
    if d['priorities'] and het > 1:
        names = {'/'.join(dip): dip for _, dip in cands}
        for pr in d['priorities']:
            if set(pr['list']) <= names.keys():
                phens = {x: describe(d['gene'], names[x], d.get('sub'))['phenotype'] for x in pr['list']}
                notes.append(f"Unphased data fit {' or '.join(pr['list'])}; {pr['pick']} was chosen by PharmCAT's "
                             'population-frequency priority list.' + (
                                 f" {UNSURE} ({'; '.join(f'{k}: {v}' for k, v in phens.items())})."
                                 if len(set(phens.values())) > 1 else ''))
                return [names[pr['pick']]]
    return [dip for s, dip in cands if s == cands[0][0]]


def _lowest_function(d: dict[str, Any], geno: list[Any], notes: list[str]) -> tuple[list[tuple[str, ...]], str | None]:
    """PharmCAT's DPYD/RYR1 rule: list the variant alleles found (twice if homozygous), then use the two with the
    lowest function (DPYD activity value; RYR1 malignant hyperthermia associated first), presumed in trans."""
    gene = d['gene']
    ph = phenotypes(gene)
    assert ph  # DPYD and RYR1 have phenotype maps
    found = []
    for name, al in d['alleles'].items():
        idx = [i for i, x in enumerate(al) if x is not None]
        if not idx or name in (d['reference'], HAPB3, HAPB3_INTRONIC) or any(geno[i] is None for i in idx):
            continue
        found += [name] * min(sum(x in _expand(al[i]) for x in geno[i]) for i in idx)
    if gene == 'DPYD':  # HapB3 is called from the intronic SNP, the exonic one only stands in when it is missing
        hap, intron = d['alleles'][HAPB3], d['alleles'][HAPB3_INTRONIC]
        ii = next(i for i, x in enumerate(intron) if x is not None)
        ie = next(i for i, x in enumerate(hap) if x is not None and i != ii)
        n_in = geno[ii].count(intron[ii]) if geno[ii] else None
        n_ex = geno[ie].count(hap[ie]) if geno[ie] else None
        if n_in is not None:
            found += [HAPB3 if (n_ex or 0) >= n_in else HAPB3_INTRONIC] * n_in
            if n_ex is not None and n_ex != n_in:
                notes.append(_message('pcat-dpyd-hapB3-intronic-mismatch-exonic'))
        elif n_ex:
            found += [HAPB3] * n_ex
            notes.append(_message('pcat-dpyd-hapB3-exonic-only'))
    if gene == 'DPYD':
        key = lambda n: (float(ph['activity'].get(n) or 2.0), n)  # noqa: E731
    else:
        key = lambda n: ('Malignant' not in (ph['haplotypes'].get(n) or ''), n)  # noqa: E731
    found.sort(key=key)
    shown = None
    if len(set(found)) > 1:
        shown = ' + '.join(found) + ' (phase unknown)'
        notes.append(f"Variants found: {', '.join(found)}. Their phase is unknown, so the two lowest-function ones are "
                     'presumed to be on different copies, as CPIC and PharmCAT do; on the same copy the result could '
                     'be milder.')
    return [tuple(sorted((found + [d['reference']] * 2)[:2], key=_order(d)))], shown


# --- phenotypes ----------------------------------------------------------------------------------------------------

@functools.cache
def phenotypes(gene: str) -> dict[str, Any] | None:
    f = PGX / f"{gene.replace('-', '_')}.json"
    if not f.exists():
        return None
    d = json.loads(f.read_text())
    return {'haplotypes': d['haplotypes'], 'activity': d['activityValues'],
            'diplotypes': {frozenset((k, int(n)) for k, n in x['diplotypekey'].items()): x for x in d['diplotypes']}}


def describe(gene: str, alleles: Sequence[str], sub: dict[str, Any] | None = None) -> dict[str, Any]:
    """Phenotype of one diplotype (alleles: 1 for haploid, 2 for diploid) from PharmCAT's phenotype map."""
    alleles = [(sub or {}).get(a, a) for a in alleles]
    ph = phenotypes(gene)
    rec = ph and ph['diplotypes'].get(frozenset(Counter(alleles).items()))
    functions = [ph['haplotypes'].get(a) for a in alleles] if ph else None
    phen = rec and rec['generesult']
    if ph and not ph['diplotypes'] and functions:  # F2/F5: a single variant with no diplotype table
        phen = next((f for f in functions if 'positive' in f), functions[0])
    return {'diplotype': '/'.join(alleles), 'alleles': alleles, 'functions': functions, 'phenotype': phen,
            'activity_score': rec and rec['activityScore'], 'lookup': rec and rec['lookupkey']}


def call_gene(gene: str, obs: list[dict[str, Any]], extra: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """Call one gene from its per-position observations (see observe()); returns the gene row."""
    d = definition(gene)
    notes, geno, undoc = [], [], []
    for p, o in zip(d['positions'], obs):
        gt = o['gt']
        if gt is None and o.get('as_ref'):
            if gene in UNDOCUMENTED_AS_REF:
                gt = o['as_ref']
                notes.append(f"{o['why'].capitalize()} at {label(p)} was read as reference (PharmCAT rule for this "
                             'gene); a rare variant there is not assessed.')
            else:
                undoc.append(f"{o['why']} at {label(p)}")
        geno.append(gt)
    missing = [p for p, x in zip(d['positions'], geno) if x is None]
    why_missing = {label(p): o['why'] for p, x, o in zip(d['positions'], geno, obs) if x is None}
    row = {'gene': gene, 'status': 'called', 'diplotype': None, 'diplotypes': [], 'phenotype': None,
           'activity_score': None, 'ambiguous': False, 'partial': bool(missing), 'confidence': None,
           'positions': {'total': len(geno), 'called': len(geno) - len(missing),
                         'missing': [label(p) for p in missing][:60], 'why': dict(list(why_missing.items())[:60])},
           'variants': [], 'notes': notes, 'sensitive': False}
    if undoc:
        why = (f"Not called: {'; '.join(undoc)}. PharmCAT does not call a gene when a defining position carries an "
               'allele outside its definitions.')
    elif len(missing) == len(geno):
        why = 'Not called: none of the defining positions were confidently called.'
    elif {p['pos'] for p in missing} & d['required']:
        why = (f"Not called: required position(s) {', '.join(label(p) for p in missing if p['pos'] in d['required'])} "
               'missing (PharmCAT needs all five key NAT2 positions).')
    else:
        why = None
        dips, shown = (_lowest_function(d, geno, notes) if gene in ('DPYD', 'RYR1')
                       else (_top(d, match(d, geno), geno, notes), None))
        if not dips:
            why = ('Not called: no pair of defined alleles fits the genotype (possibly a novel allele or a combination '
                   'PharmCAT only reports in research mode).')
    if gene == 'SLCO1B1' and why:
        i = next(k for k, p in enumerate(d['positions']) if p['rsid'] == 'rs4149056')
        if geno[i]:
            n = geno[i].count('C')
            phen = ('Normal Function', 'Decreased Function', 'Poor Function')[n]
            row['diplotypes'] = [{'diplotype': 'rs4149056 ' + '/'.join(sorted(geno[i], reverse=True)), 'alleles': [],
                                  'functions': None, 'phenotype': phen, 'activity_score': None, 'lookup': phen}]
            notes.append(f'{why} Star alleles could not be assigned, so the result falls back to rs4149056 (c.521T>C) '
                         'as PharmCAT does.')
            why, dips, shown = None, [], None
    if why:
        return row | {'status': 'not_called', 'notes': notes + [why], 'group': 'not_called'}
    row['diplotypes'] = row['diplotypes'] or [describe(gene, dip, d['sub']) for dip in dips]
    _summarise(row)
    row['diplotype'] = shown or row['diplotype']
    row['variants'] = [_variant(gene, p, x, o) for p, x, o in zip(d['positions'], geno, obs)
                       if x and any(a != p['ref'] for a in x)]
    if extra:
        row['extra'] = {label(p): '/'.join(o['gt']) if o['gt'] else None for p, o in zip(d['extra'], extra)}
    row['notes'] += _missing_note(missing, len(geno)) + _gene_messages(row, d, geno)
    row['confidence'] = _confidence(row, d, missing, geno)
    return row


def _missing_note(missing: list[dict[str, Any]], total: int) -> list[str]:
    if not missing:
        return []
    names = ', '.join(label(p) for p in missing[:8]) + (', ...' if len(missing) > 8 else '')
    return [f'{len(missing)} of {total} defining positions could not be called confidently and were not assessed '
            f'({names}); an allele defined there would be missed.']


def _summarise(row: dict[str, Any]) -> None:
    dips = row['diplotypes']
    row['diplotype'] = ' or '.join(x['diplotype'] for x in dips)
    phens = list(dict.fromkeys(x['phenotype'] for x in dips))
    row['phenotype'] = ' or '.join(map(str, phens)) if phens != [None] else None
    scores = list(dict.fromkeys(x['activity_score'] for x in dips))
    row['activity_score'] = ' or '.join(map(str, scores)) if scores != [None] else None
    row['ambiguous'] = len(dips) > 1


def _variant(gene: str, p: dict[str, Any], gt: tuple[str, ...], o: dict[str, Any]) -> dict[str, Any]:
    alts = [a for a in gt if a != p['ref']]
    zyg = 'hemi' if len(gt) == 1 else 'hom' if len(alts) == 2 and alts[0] == alts[1] else 'het'
    flags = o['flags']
    conf = 'low' if any('paralog' in f or 'repeat' in f for f in flags) else 'medium' if flags else 'high'
    return {'chrom': p['chrom'], 'pos': p['pos'], 'ref': p['ref'], 'alt': ','.join(dict.fromkeys(alts)),
            'rsid': p['rsid'], 'gene': gene, 'zygosity': zyg, 'genotype': '/'.join(gt), 'dp': o['dp'],
            'filter': 'PASS', 'confidence': conf, 'flags': flags}


def _confidence(row: dict[str, Any], d: dict[str, Any], missing: list[dict[str, Any]], geno: list[Any]) -> str:
    lookups = {x['lookup'] for x in row['diplotypes']}
    flags = [f for v in row['variants'] for f in v['flags']]
    para = sum('lowmap_segdup' in core.difficult(p['chrom'], p['pos']) for p in d['positions']) / len(d['positions'])
    if para > 0.25:
        row['notes'].append(f'{para:.0%} of the defining positions lie in paralogous / low-mappability sequence; '
                            'reference calls there are less certain.')
    shaky = [v for v in row['variants'] if v['confidence'] == 'low' and len(v['flags']) > 1]  # e.g. repeat indel + AB
    if {p['pos'] for p in missing} & d['amp1'] or len(lookups) > 1 or shaky:
        return 'low'
    unsure = any(UNSURE in n for n in row['notes'])  # the unphased alternatives differ in phenotype
    return 'medium' if missing or row['ambiguous'] or unsure or flags or para > 0.25 else 'high'


# --- MT-RNR1 -------------------------------------------------------------------------------------------------------

def call_mt(obs: list[dict[str, Any]]) -> dict[str, Any]:
    """MT-RNR1 from MT calls: any CPIC increased-risk variant -> increased risk, else uncertain, else normal; normal
    only if the three increased-risk positions were confidently called."""
    d = definition('MT-RNR1')
    found = [d['names'][(i, o['gt'][0])] for i, (p, o) in enumerate(zip(d['positions'], obs))
             if o['gt'] and o['gt'][0] != p['ref']]
    ph = phenotypes('MT-RNR1')
    assert ph  # definition() above read the same MT_RNR1.json
    risk = {n: ph['haplotypes'][n] for n in found}
    missing = [p for p, o in zip(d['positions'], obs) if not o['gt']]
    key_missing = [n for (i, a), n in d['names'].items() if not obs[i]['gt']
                   and 'Increased' in ph['haplotypes'][n]]
    row = {'gene': 'MT-RNR1', 'status': 'called', 'ambiguous': False, 'partial': bool(missing), 'activity_score': None,
           'positions': {'total': len(obs), 'called': len(obs) - len(missing), 'missing': [label(p) for p in missing]},
           'notes': [], 'sensitive': False,
           'variants': [_variant('MT-RNR1', p, o['gt'], o) for p, o in zip(d['positions'], obs)
                        if o['gt'] and o['gt'][0] != p['ref']]}
    pick = next((n for level in MT_RISK for n in found if risk[n].lower().startswith(level)), None)
    if pick is None and key_missing:
        return row | {'status': 'not_called', 'group': 'not_called', 'confidence': None, 'diplotypes': [],
                      'diplotype': None, 'phenotype': None,
                      'notes': [f"Not called: {', '.join(key_missing)} not confidently called."]}
    row['diplotypes'] = [describe('MT-RNR1', [pick or 'Reference'])]
    row['notes'] += _missing_note(missing, len(obs))
    if len(found) > 1:
        row['notes'].append(f"MT-RNR1 variants found: {', '.join(found)}; the highest-risk one sets the result.")
    row['notes'].append('Mitochondrial DNA is inherited from the mother; maternal relatives share this result. '
                        'Low-level heteroplasmy may be missed by the variant caller.')
    _summarise(row)
    flags = [f for v in row['variants'] for f in v['flags']]
    row['confidence'] = 'medium' if key_missing or flags else 'high'
    return row


# --- recommendations -----------------------------------------------------------------------------------------------

def _plain(text: str | None) -> str:
    text = re.sub(r'Learn more about the [\w ]+ tag\s*\(opens in new window\)', ' ', text or '')  # ClinPGx UI residue
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', text))).strip()


def _acts(rec: dict[str, Any], headline: bool = False) -> bool:
    """Does a recommendation change prescribing? Only one ClinPGx tagged as dosing, alternate-drug or other guidance
    can, and only if its wording (with headline=True: its first sentence) is more than 'prescribe as usual'."""
    sents = [s for s in re.split(r'(?<=\.)\s+', _plain(rec['text']['html']).replace('"', '')) if s]
    return (any(rec.get(k) for k in TAGS) and (rec.get('classification') or {}).get('term') != 'No recommendation'
            and not all(STANDARD.fullmatch(s) for s in sents[:1 if headline else None]))


def _addressed(text: str, rows: list[dict[str, Any]]) -> bool:
    """Is a label's advice meant for this person? FDA texts matched to intermediate metabolizers often only advise
    poor metabolizers ("consider a dose reduction in poor metabolizers")."""
    named = {w.lower() for w in PHENOTYPE_WORDS.findall(text)}
    mine = {w.lower() for r in rows for w in re.findall(r'\w+', r['phenotype'] or '')}
    return not named or bool(named & mine)


def _fits(want: Any, opt: dict[str, Any]) -> bool:
    if want == 'No Result':
        return opt['value'] == 'No Result'
    if opt['value'] == 'No Result':
        return False
    if want == 'Any Result':
        return True
    if isinstance(want, dict):
        return opt['key'] == Counter({k: int(v) for k, v in want.items()})
    return opt['value'] == want


def recommendations(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """CPIC, DPWG and FDA recommendations for the person's results, matched like PharmCAT: diplotype-specific
    lookup keys first, then phenotype / activity score; 'No Result' for genes not called or not assessed."""
    none = [{'value': 'No Result', 'key': None, 'diplotype': None}]
    opts = {r['gene']: [{'value': x['lookup'], 'key': Counter(x['alleles']), 'diplotype': x['diplotype']}
                        for x in r['diplotypes']] for r in rows if r['status'] == 'called'}
    cyp2c9 = next((r for r in rows if r['gene'] == 'CYP2C9'), {})
    if any((cyp2c9.get('extra') or {}).values()):
        opts['rs12777823'] = [{'value': 'Any Result', 'key': None, 'diplotype': cyp2c9['extra'].get('rs12777823')}]
    group = {r['gene']: r for r in rows}
    drugs = {}
    for x in _json('prescribing_guidance.json')['guidelines']:
        gl, src = x['guideline'], x['guideline']['source']
        per_drug = {}
        for rec in x['recommendations'] or []:
            for chem in rec['relatedChemicals']:
                per_drug.setdefault(chem['name'], []).append(rec)
        for drug, recs in per_drug.items():
            hits = []
            for rec in recs:
                for lk in rec['lookupKey']:
                    genes = list(lk)
                    for combo in itertools.product(*(opts.get(gn, none) for gn in genes)):
                        if all(_fits(lk[gn], o) for gn, o in zip(genes, combo)):
                            dip = any(isinstance(v, dict) for v in lk.values())
                            hits.append((dip, rec, lk, dict(zip(genes, combo))))
            dipkey = {}  # a genotype-specific key beats a phenotype one, separately for each candidate diplotype
            for dip, _, _, combo in hits:
                k = frozenset((gn, o['diplotype']) for gn, o in combo.items())
                dipkey[k] = dipkey.get(k, False) or dip
            hits = [h for h in hits if h[0] or not dipkey[frozenset((gn, o['diplotype']) for gn, o in h[3].items())]]
            combos = {}
            for _, rec, lk, combo in hits:
                combos.setdefault(rec['id'], []).append(combo)
            for _, rec, lk, combo in hits:
                if rec['id'] not in combos:
                    continue
                matched = combos.pop(rec['id'])
                text = _plain(rec['text']['html'])
                strength = (rec.get('classification') or {}).get('term')
                lookup = {gn: o['diplotype'] if isinstance(lk[gn], dict) or o['value'] is None else o['value']
                          for gn, o in combo.items()}
                called = [gn for gn, o in combo.items() if o['value'] != 'No Result' and gn in group]
                odd = [gn for gn in called if not _typical(group[gn])]
                # CPIC/DPWG advice counts as tagged; for a usual result only when its headline departs from standard
                # prescribing (CYP3A5 normal metabolizers need more tacrolimus; a CYP2C19 normal metabolizer's PPI
                # advice starts with the standard dose). FDA label text only counts where no CPIC/DPWG advice covers
                # the drug and gene, for an unusual result the label actually addresses.
                action = bool(_acts(rec, headline=not odd) and set(called) - INFORMATIONAL
                              and 'Any Result' not in lk.values()
                              and (src != 'FDA' or odd and not any(_guided(drug, gn) for gn in called)
                                   and _addressed(text, [group[gn] for gn in called])))
                # in a multi-gene recommendation a gene drives the action unless the same guideline gives no action
                # for its result when the other genes are typical (e.g. CYP2B6 RM in sertraline + CYP2C19 PM)
                pool = odd or called
                drivers = [x for x in pool if x not in INFORMATIONAL and (len(pool) == 1 or not any(
                    not _acts(r2) for r2 in recs for l2 in r2['lookupKey'] if l2.get(x) == lk[x]
                    and all(l2.get(y) in TYPICAL_VALUES for y in pool if y != x)))] if action else []
                split = [gn for gn in combo if gn in group and len({x['lookup'] for x in group[gn]['diplotypes']}) > 1]
                out = drugs.setdefault(drug, {'drug': drug, 'action': False, 'genes': set(), 'recommendations': [],
                                              'notes': []})
                out['genes'] |= set(called)
                out['action'] |= action
                out['recommendations'].append({
                    'source': src, 'guideline': re.sub(r'^Annotation of ', '', gl['name']), 'url': x['url'],
                    'strength': strength, 'recommendation': text if len(text) < 1500 else text[:1500] + '...',
                    'implications': [_plain(i) for i in rec['implications'] or []], 'population': rec['population'],
                    'lookup': lookup, 'action': action, 'drivers': drivers,  # applies_to: if the call is ambiguous
                    'applies_to': {gn: sorted({c[gn]['diplotype'] for c in matched}) for gn in split} or None})
    order = {'CPIC': 0, 'DPWG': 1, 'FDA': 2}
    for dr in drugs.values():
        dr['genes'] = sorted(dr['genes'])
        dr['recommendations'].sort(key=lambda r: order[r['source']])
        dr['notes'] = _drug_messages(dr['drug'], group)
    return sorted(drugs.values(), key=lambda dr: (not dr['action'], dr['drug']))


# --- PharmCAT messages ---------------------------------------------------------------------------------------------

def _message(rule: str) -> str:
    return next(m['message'] for m in _json('messages.json') if m['rule_name'] == rule)


def _gene_messages(row: dict[str, Any], d: dict[str, Any], geno: list[Any]) -> list[str]:
    """PharmCAT's gene-level warnings that apply (ambiguity of unphased calls, missing key positions)."""
    out = []
    called = {a for x in row['diplotypes'] for a in x['alleles']}
    missing_rs = {p['rsid'] for p, x in zip(d['positions'], geno) if x is None}
    present_rs = {p['rsid'] for p, x in zip(d['positions'], geno) if x and any(a != p['ref'] for a in x)}
    missing_haps = {n for n, al in d['alleles'].items()
                    if any(x is not None and geno[i] is None for i, x in enumerate(al))}
    for m in _json('messages.json'):
        mt = m['matches']
        conditional = any(mt.get(k) for k in ('dips', 'variant', 'hapsCalled', 'hapsMissing', 'variantsMissing'))
        if mt.get('gene') != row['gene'] or m['exception_type'] not in ('ambiguity', 'gene-specific warnings', 'note') \
                or not m['message'] or m['exception_type'] == 'note' and mt.get('drugs') and not conditional:
            continue  # drug notes go to the drugs (_drug_messages)
        dips = [Counter(x.split('/')) for x in mt.get('dips') or []]
        if (dips and not any(Counter(x['alleles']) in dips for x in row['diplotypes'])
                or mt.get('variant') and not set(mt['variant']) <= present_rs
                or mt.get('hapsCalled') and not called & {h for x in mt['hapsCalled'] for h in x.split('; ')}
                or mt.get('hapsMissing') and not set(mt['hapsMissing']) & missing_haps
                or mt.get('variantsMissing') and not set(mt['variantsMissing']) <= missing_rs):
            continue
        out.append(_plain(m['message']))
    return out


def _drug_messages(drug: str, group: dict[str, dict[str, Any]]) -> list[str]:
    out = []
    for m in _json('messages.json'):
        mt = m['matches']
        if drug in (mt.get('drugs') or ()) and m['message'] and m['exception_type'] == 'note' and not mt.get('dips') \
                and (not mt.get('gene') or group.get(mt['gene'], {}).get('status') == 'called'):
            out.append(_plain(m['message']))
    return out


# --- CYP2D6 (advanced only) ----------------------------------------------------------------------------------------

def cyp2d6(g: core.Genome, obs: list[dict[str, Any]]) -> dict[str, Any]:
    """SNV/indel-only CYP2D6 call (PharmCAT 'research mode' equivalent) plus SV/CNV records over the gene: never used
    for drugs, shown only in the advanced view."""
    d = definition('CYP2D6')
    geno = [o['gt'] for o in obs]
    dips = _top(d, match(d, geno), geno, [])
    rows = [describe('CYP2D6', dip) for dip in dips]
    gene = kb.connect().execute("SELECT chrom, start, end FROM genes WHERE symbol='CYP2D6'").fetchone()
    hints = []
    for path, src, fmt in ((g.sv, 'Manta', '%POS\t%INFO/END\t%INFO/SVTYPE\t%FILTER\t[%GT]\t.\n'),
                           (g.cnv, 'Canvas', '%POS\t%INFO/END\t%ID\t%FILTER\t[%GT]\t[%CN]\n')):
        if gene and path.exists():
            region = f"{gene['chrom']}:{gene['start']}-{gene['end']}"
            for ln in core.lines(['bcftools', 'query', '-r', region, '-f', fmt, path]):
                pos, end, kind, flt, gt, cn = ln.split('\t')
                if ':REF:' not in kind:
                    hints.append({'source': src, 'type': kind.split(':')[1] if ':' in kind else kind, 'start': int(pos),
                                  'end': int(end) if end != '.' else None, 'filter': flt, 'genotype': gt,
                                  'copy_number': None if cn == '.' else int(cn)})
    missing = [label(p) for p, x in zip(d['positions'], geno) if x is None]
    return {'status': 'provisional' if rows else 'no_match', 'diplotypes': rows,
            'diplotype': ' or '.join(x['diplotype'] for x in rows) or None,
            'activity_score': ' or '.join(dict.fromkeys(str(x['activity_score']) for x in rows)) if rows else None,
            'phenotype': ' or '.join(dict.fromkeys(str(x['phenotype']) for x in rows)) if rows else None,
            'positions': {'total': len(geno), 'called': len(geno) - len(missing), 'missing': missing},
            'variants': [_variant('CYP2D6', p, x, o) for p, x, o in zip(d['positions'], geno, obs)
                         if x and any(a != p['ref'] for a in x)],
            'notes': [] if rows else ['No pair of SNV/indel-defined CYP2D6 alleles fits these calls: a hybrid, '
                                      'duplication, deletion or undefined allele may be present.'],
            'copy_number_hints': hints,
            'caveat': 'SNV/indel-only call: it cannot see the *5 deletion, duplications or CYP2D6/CYP2D7 hybrids, and '
                      'many positions sit in sequence shared with CYP2D7. PharmCAT does not recommend VCF-based CYP2D6 '
                      'calls; this is not used for any drug recommendation. Structural-variant records overlapping the '
                      'gene are listed as hints only.'}


# --- module entry --------------------------------------------------------------------------------------------------

def run(g: core.Genome) -> dict[str, Any]:
    """Pharmacogenomic result for genome g (see the module docstring for the keys)."""
    defs = [definition(x) for x in GENES + ('CYP2D6', 'MT-RNR1')]
    obs = observe(g, defs)
    rows = [call_gene(x, obs[x], obs.get(x + ':extra', ())) for x in GENES] + [call_mt(obs['MT-RNR1'])]
    g6pd = next(r for r in rows if r['gene'] == 'G6PD')
    if g.sex is None and g6pd['status'] == 'called':  # X ploidy unknown: a male's hemizygous call reads as one copy
        g6pd['confidence'] = 'low'
        g6pd['notes'].append('Sex could not be determined from the data, so G6PD was read as two copies; for a male '
                             'this result may be wrong.')
    drugs = recommendations(rows)
    for r in rows:
        acts = [dr['drug'] for dr in drugs if any(r['gene'] in rec['drivers'] for rec in dr['recommendations'])]
        r['drugs'] = acts
        r['evidence'] = _evidence(r['gene'])
        r['notes'] += [note for gn, has, note in CONTEXT if gn == r['gene'] and r['status'] == 'called'
                       and has in (r['phenotype'] or '')]
        if r['gene'] == 'CFTR' and r['status'] == 'called':
            r['group'] = 'informational'
            r['notes'].append('Ivacaftor guidance applies only to people with cystic fibrosis. One CFTR variant does '
                              'not cause the disease; carrier status belongs to carrier screening.')
        elif r['status'] == 'called':
            phen = r['phenotype'] or ''
            r['group'] = ('actionable' if acts else 'indeterminate' if 'Indeterminate' in phen
                          else 'typical' if _typical(r) else 'informational')
    not_assessed = [{'gene': gn, 'reason': why, 'how': how, 'drugs': _drugs_for(gn)}
                    for gn, (why, how) in NOT_ASSESSED.items()]
    not_assessed += [{'gene': r['gene'], 'reason': r['notes'][-1], 'how': 'A clinical pharmacogenomic test.',
                      'drugs': _drugs_for(r['gene'])} for r in rows if r['status'] != 'called']
    items = [{'gene': r['gene'], 'diplotype': r['diplotype'], 'phenotype': r['phenotype'],
              'activity_score': r['activity_score'], 'drugs': r['drugs'], 'evidence': r['evidence'],
              'confidence': r['confidence'], 'sensitive': False} for r in rows if r.get('group') == 'actionable']
    called = [r for r in rows if r['status'] == 'called']
    summary = (f'{len(called)} of {len(rows)} drug-response genes called from this genome '
               f"({len(rows) - len(called)} not called); CYP2D6, HLA-A and HLA-B were not assessed. ")
    summary += (f"{len(items)} result(s) may change how some medicines are prescribed: "
                + '; '.join(f"{i['gene']} {i['phenotype'] or i['diplotype']}" for i in items) + '. '
                if items else 'No called result changes a guideline recommendation. ')
    summary += 'Research-grade: do not start, stop or change any medicine without your clinician.'
    return {'summary': summary, 'items': items, 'genes': rows, 'drugs': drugs, 'not_assessed': not_assessed,
            'advanced': {'data_version': f"PharmCAT 3.4.0 definitions {definition('CYP2C19')['version']}",
                         'min_depth': MIN_DP, 'cyp2d6': cyp2d6(g, obs['CYP2D6'])},
            'limitations': LIMITATIONS, 'sources': SOURCES}


def _typical(row: dict[str, Any]) -> bool:
    phen = row['phenotype'] or ''
    return phen in TYPICAL or (row['gene'], phen) == ('NAT2', 'Rapid Metabolizer') or row['gene'] == 'CFTR'


@functools.cache
def _guideline_genes() -> dict[str, set[tuple[str, tuple[str, ...]]]]:
    out = {}
    for x in _json('prescribing_guidance.json')['guidelines']:
        if x['recommendations']:
            for gn in x['guideline']['relatedGenes']:
                out.setdefault(gn['symbol'], set()).add((x['guideline']['source'],
                                                         tuple(c['name'] for c in x['guideline']['relatedChemicals'])))
    return out


def _guided(drug: str, gene: str) -> bool:
    """Does CPIC or DPWG give advice for this drug and gene?"""
    return any(s != 'FDA' and drug in chems for s, chems in _guideline_genes().get(gene, ()))


def _evidence(gene: str) -> str:
    srcs = {s for s, _ in _guideline_genes().get(gene, ())}
    return ('CPIC guideline' if 'CPIC' in srcs else 'DPWG guideline' if 'DPWG' in srcs else 'FDA label'
            if 'FDA' in srcs else 'informational')


def _drugs_for(gene: str) -> list[str]:
    return sorted({c for s, chems in _guideline_genes().get(gene, ()) if s in ('CPIC', 'DPWG') for c in chems})


LIMITATIONS = [
    'Research-grade, not a clinical test: do not start, stop or change any medicine based on this report; talk to '
    'your clinician or pharmacist, who may order a clinical pharmacogenomic test to confirm.',
    'CYP2D6 is not called (copy number and hybrid genes need read-level analysis) and HLA-A/HLA-B are not typed, so '
    'medicines that depend on them (e.g. codeine, tramadol, tamoxifen, abacavir, allopurinol, carbamazepine) are '
    'not covered here.',
    'Genotypes are unphased: variants are assumed to be on opposite copies, as PharmCAT does; where several '
    'diplotypes fit equally well all are shown.',
    'Only alleles in the PharmCAT 3.4.0 definitions are recognised; rare or novel variants in these genes are not '
    'assessed and are never reported as harmful. Alleles defined by structural variants (e.g. CYP2B6*29/*30, '
    'CYP2C19*36/*37, CYP4F2*16, SLCO1B1*48/*49, large G6PD deletions) cannot be seen.',
    'Positions without a confident call are treated as missing, never as normal; a gene with missing positions may '
    'carry an allele that could not be seen (flagged as partial).',
    'At insertion/deletion positions (e.g. the UGT1A1 TA repeat and indels in DPYD, NUDT15, TPMT) a reference call '
    'means the variant caller saw no indel in well-covered sequence; an indel it missed would be read as reference.',
    'A negative RYR1/CACNA1S result does not rule out malignant hyperthermia susceptibility; a G6PD result in women '
    '("Variable") needs an enzyme activity test; MT-RNR1 heteroplasmy at low levels may be missed, and m.961T>del+Cn '
    '(uncertain risk) cannot be represented in a VCF and is not assessed.',
    'Repeat and paralogous regions (UGT1A1 TA repeat, CYP2B6/CYP2B7, CYP2D6/CYP2D7) are less reliable with short '
    'reads; such calls carry lower confidence.',
    'Guidelines change; recommendations reflect the CPIC/DPWG/FDA annotations bundled with PharmCAT 3.4.0.']
SOURCES = [
    {'name': 'PharmCAT allele definitions, phenotype maps and prescribing guidance',
     'version': '3.4.0 (data 2026-07-13)', 'url': 'https://pharmcat.clinpgx.org/', 'licence': 'MPL-2.0'},
    {'name': 'CPIC guidelines', 'url': 'https://cpicpgx.org/guidelines/', 'licence': 'CC0 1.0'},
    {'name': 'DPWG guidelines and FDA label annotations via ClinPGx', 'url': 'https://www.clinpgx.org/',
     'licence': 'CC BY-SA 4.0'},
    {'name': 'PharmVar star-allele nomenclature', 'url': 'https://www.pharmvar.org/'}]


# --- self-check ----------------------------------------------------------------------------------------------------

def _synthetic(gene: str, ploidy: int = 2, missing: tuple[str, ...] = (),
               **calls: tuple[str, ...]) -> list[dict[str, Any]]:
    """Observations for a synthetic genome: reference everywhere except rsid=genotype (tuple) or rsid=None."""
    d = definition(gene)
    obs = []
    for p in d['positions']:
        key = p['rsid'] or f"{p['chrom']}:{p['pos']}"
        gt = calls.get(key, (p['ref'],) * ploidy)
        obs.append({'gt': None if key in missing else gt, 'why': 'missing' if key in missing else None, 'dp': 30,
                    'flags': []})
    return obs


def _selfcheck() -> bool:
    ok = True

    def check(name: str, cond: object) -> None:
        nonlocal ok
        print('PASS' if cond else 'FAIL', name)
        ok = ok and bool(cond)

    def call(gene: str, **kw: Any) -> dict[str, Any]:
        return call_gene(gene, _synthetic(gene, **kw))

    sites = _sites()
    bad = [(gn, p['pos']) for gn, ps in sites.items() for p in ps.values() if not p['ok']]
    ignored = {x['position'] for x in _exemptions()['G6PD']['ignoredPositions']}
    check(f'every definition REF matches GRCh38 except PharmCAT-ignored ones (mismatches: {bad})',
          all(gn == 'G6PD' and pos in ignored for gn, pos in bad))
    check('UGT1A1 TA repeat normalised like variants.vcf.gz (C>CAT = *28)',
          sites['UGT1A1'][1]['alts']['CATAT'] == [('2', 233760233, 'C', 'CAT')])
    check('RYR1 MNP split into SNVs', sites['RYR1'][286]['alts']['AA'] == [('19', 38580039, 'T', 'A'),
                                                                             ('19', 38580040, 'T', 'A')])
    one: dict[str, Any] = dict(rs3758581=('G', 'G'))
    r = call('CYP2C19', rs12769205=('A', 'G'), rs4244285=('G', 'A'), **one)
    check(f"CYP2C19 *1/*2 -> Intermediate Metabolizer ({r['diplotype']}: {r['phenotype']})",
          r['diplotype'] == '*1/*2' and r['phenotype'] == 'Intermediate Metabolizer' and r['confidence'] == 'high')
    r = call('CYP2C19', rs12248560=('T', 'T'), **one)
    check(f"CYP2C19 *17/*17 -> Ultrarapid ({r['diplotype']}: {r['phenotype']})",
          r['diplotype'] == '*17/*17' and r['phenotype'] == 'Ultrarapid Metabolizer')
    r = call('CYP2C19', rs12769205=('G', 'G'), rs4244285=('A', 'A'), **one)
    check(f"CYP2C19 *2/*2 -> Poor ({r['diplotype']}: {r['phenotype']})",
          r['diplotype'] == '*2/*2' and r['phenotype'] == 'Poor Metabolizer')
    r = call('CYP2C19', rs12769205=('A', 'G'), rs4244285=('G', 'A'), rs12248560=('C', 'T'), **one)
    check(f"CYP2C19 *2 + *17 unphased -> *2/*17, not *1/*2 ({r['diplotype']})", r['diplotype'] == '*2/*17')
    r = call('CYP2C19', missing=('rs12248560',), **one)
    check(f"CYP2C19 missing rs12248560 -> *1/*1, partial, *17 warning ({r['confidence']})",
          r['diplotype'] == '*1/*1' and r['partial'] and r['confidence'] == 'low'
          and any('*17' in n for n in r['notes']))
    r = call('CYP2C19', missing=('rs3758581',))
    check(f"CYP2C19 missing rs3758581 -> tie reported as ambiguous ({r['diplotype']})",
          r['ambiguous'] and {'*1/*1', '*1/*38', '*38/*38'} == {x['diplotype'] for x in r['diplotypes']}
          and r['phenotype'] == 'Normal Metabolizer' and any('rs3758581' in n for n in r['notes']))
    r = call('CYP2C9', rs1057910=('A', 'C'))
    check(f"CYP2C9 *1/*3 -> AS 1.0 Intermediate ({r['diplotype']}: {r['activity_score']} {r['phenotype']})",
          r['diplotype'] == '*1/*3' and r['activity_score'] == '1.0' and r['phenotype'] == 'Intermediate Metabolizer')
    r = call('SLCO1B1', rs4149056=('C', 'C'))
    check(f"SLCO1B1 rs4149056 C/C -> Poor Function ({r['diplotype']}: {r['phenotype']})",
          r['phenotype'] == 'Poor Function')
    obs = _synthetic('SLCO1B1', rs4149056=('T', 'C'))
    obs[next(i for i, p in enumerate(definition('SLCO1B1')['positions']) if p['rsid'] == 'rs2306283')] = \
        {'gt': None, 'why': 'undocumented allele A>C', 'as_ref': ('A', 'A'), 'dp': 30, 'flags': []}
    r = call_gene('SLCO1B1', obs)
    check(f"SLCO1B1 uncallable star allele falls back to rs4149056 T/C ({r['phenotype']})",
          r['status'] == 'called' and r['phenotype'] == 'Decreased Function')
    r = call('DPYD', rs3918290=('C', 'T'))
    check(f"DPYD c.1905+1G>A het -> activity score 1.0 ({r['diplotype']}: {r['activity_score']})",
          r['activity_score'] == '1.0' and r['phenotype'] == 'Intermediate Metabolizer')
    r = call('DPYD', rs3918290=('C', 'T'), rs67376798=('T', 'A'))
    check(f"DPYD *2A + c.2846A>T -> activity score 0.5 ({r['activity_score']} {r['phenotype']})",
          r['activity_score'] == '0.5')
    r = call('DPYD', rs75017182=('G', 'C'), rs56038477=('C', 'T'))
    check(f"DPYD HapB3 het -> 1.5 ({r['diplotype']})", r['activity_score'] == '1.5' and HAPB3 in r['diplotype'])
    r = call('TPMT', rs1800460=('C', 'T'), rs1142345=('T', 'C'))
    check(f"TPMT *1/*3A -> Intermediate, *3B/*3C warning ({r['diplotype']}: {r['phenotype']})",
          r['diplotype'] == '*1/*3A' and r['phenotype'] == 'Intermediate Metabolizer'
          and any('*3B/*3C' in n for n in r['notes']))
    r = call('NUDT15', rs116855232=('C', 'T'))
    check(f"NUDT15 *1/*3 -> Intermediate ({r['diplotype']}: {r['phenotype']})",
          r['diplotype'] == '*1/*3' and r['phenotype'] == 'Intermediate Metabolizer')
    d = definition('CYP3A5')
    i3 = next(i for i, p in enumerate(d['positions']) if p['rsid'] == 'rs776746')
    a3 = d['alleles']['*3'][i3]
    r = call('CYP3A5', rs776746=(a3, a3))
    check(f"CYP3A5 *3/*3 -> Poor ({r['diplotype']}: {r['phenotype']})",
          r['diplotype'] == '*3/*3' and r['phenotype'] == 'Poor Metabolizer')
    r = call('VKORC1', rs9923231=('T', 'T'))
    drugs = {dr['drug']: dr for dr in recommendations([r])}
    check(f"VKORC1 rs9923231 T/T -> variant/variant, DPWG warfarin dose advice ({r['diplotype']})",
          r['diplotype'] == 'rs9923231 variant (T)/rs9923231 variant (T)'
          and any(x['source'] == 'DPWG' and x['action'] for x in drugs['warfarin']['recommendations']))
    r = call('G6PD', ploidy=1, rs5030868=('A',))
    check(f"G6PD male hemizygous Mediterranean -> Deficient ({r['diplotype']}: {r['phenotype']})",
          r['phenotype'] == 'Deficient' and r['variants'][0]['zygosity'] == 'hemi')
    r = call('G6PD', rs5030868=('G', 'A'))
    check(f"G6PD female heterozygous -> Variable ({r['phenotype']})", r['phenotype'] == 'Variable')
    r = call('NAT2', missing=('rs1801280',))
    check('NAT2 missing a required position -> not called', r['status'] == 'not_called')
    obs = _synthetic('CYP2C19', **one)
    obs[0] = {'gt': None, 'why': 'undocumented allele C>G', 'as_ref': ('C', 'C'), 'dp': 30, 'flags': []}
    check('CYP2C19 undocumented allele -> not called', call_gene('CYP2C19', obs)['status'] == 'not_called')
    obs = _synthetic('TPMT')
    obs[0] = {'gt': None, 'why': 'undocumented allele X>Y', 'as_ref': (obs[0]['gt'][0],) * 2, 'dp': 30, 'flags': []}
    check('TPMT undocumented allele read as reference (toxicity gene)', call_gene('TPMT', obs)['diplotype'] == '*1/*1')
    d = definition('MT-RNR1')
    i = next(i for (i, a), n in d['names'].items() if n == 'm.1555A>G')
    obs = [{'gt': ('G',) if k == i else (p['ref'],), 'dp': 500, 'flags': []} for k, p in enumerate(d['positions'])]
    r = call_mt(obs)
    check(f"MT-RNR1 m.1555A>G -> increased risk ({r['phenotype']})",
          r['phenotype'] == 'increased risk of aminoglycoside-induced hearing loss')
    r = call('CYP2C19', rs12769205=('A', 'G'), rs4244285=('G', 'A'), **one)
    clop = {dr['drug']: dr for dr in recommendations([r])}['clopidogrel']
    check('CPIC clopidogrel advice for CYP2C19 IM is actionable', clop['action'] and
          clop['recommendations'][0]['source'] == 'CPIC')

    def acts(*rows: dict[str, Any]) -> set[str]:
        return {dr['drug'] for dr in recommendations(list(rows)) if dr['action']}
    check('CYP2C19 IM: label advice addressed to poor metabolizers (brivaracetam) is not applied',
          'brivaracetam' not in acts(r) and 'clopidogrel' in acts(r))
    check('CYP3A5 *1/*1 (normal metabolizer) -> CPIC tacrolimus dose increase is actionable',
          'tacrolimus' in acts(call('CYP3A5')))
    check('CYP2C19 *38/*38 and *1/*1 -> no action (PPI advice for NMs starts with the standard dose)',
          not acts(call('CYP2C19')) and not acts(call('CYP2C19', **one)))
    r = call('CYP2C9', rs1799853=('C', 'T'))
    check(f"CYP2C9 *1/*2 (AS {r['activity_score']}) -> standard NSAID dosing, DPWG phenytoin dose reduction",
          not {'celecoxib', 'meloxicam', 'ibuprofen', 'fosphenytoin', 'warfarin'} & acts(r) and 'phenytoin' in acts(r))
    r = call('SLCO1B1', rs2306283=('G', 'G'), rs11045819=('A', 'A'))
    check(f"SLCO1B1 *14/*14 ({r['phenotype']}) -> no statin action", not acts(r))
    r = call('NAT2', rs1801280=('C', 'C'))
    check(f"NAT2 {r['diplotype']} PM -> FDA-only amifampridine actionable, PK-only isoniazid note not",
          {'amifampridine', 'hydralazine'} <= acts(r) and 'isoniazid' not in acts(r))
    d = definition('MT-RNR1')
    i = next(i for (i, a), n in d['names'].items() if n == 'm.663A>G')
    r = call_mt([{'gt': ('G',) if k == i else (p['ref'],), 'dp': 500, 'flags': []}
                 for k, p in enumerate(d['positions'])])
    check(f"MT-RNR1 m.663A>G ({r['phenotype']}) -> aminoglycosides at standard doses, no action", not acts(r))
    p = next(p for p in definition('TPMT')['positions'] if p['rsid'] == 'rs1142345')
    (ac,), (ag,) = p['alts']['C'], p['alts']['G']

    def rec(a: core.Site, gt: str, ad: str, flt: str = 'PASS') -> dict[str, Any]:
        return {'pos': a[1], 'ref': a[2], 'alt': a[3], 'filter': flt, 'gt': gt, 'ad': ad}
    calls = {ac: {'state': 'alt', 'dosage': 1, 'gt': '1/0', 'filter': 'PASS', 'dp': 29},
             ag: {'state': 'alt', 'dosage': 1, 'gt': '0/1', 'filter': 'PASS', 'dp': 29}}
    o = _genotype(p, calls, {'6': [rec(ac, '1/0', '0,15'), rec(ag, '0/1', '0,14')]}, 2)
    check(f"split 1/2 call (TPMT rs1142345 C/G, AD 0,15,14) keeps both alleles ({o['gt']})",
          sorted(o['gt'] or ()) == ['C', 'G'])
    calls = {a: {'state': 'other', 'dosage': 0, 'filter': 'LowQUAL', 'dp': 23} for a in (ac, ag)}
    o = _genotype(p, calls, {'6': [rec(('6', ac[1], 'T', 'A'), '0/1', '20,3', 'LowQUAL')]}, 2)
    check(f"filtered undocumented allele -> missing, not read as reference ({o['why']})",
          o['gt'] is None and not o.get('as_ref') and o['why'].startswith('filtered'))

    gs = {g.id: g for g in core.genomes()}
    res = {gid: run(g) for gid, g in gs.items()}
    for gid, out in res.items():
        called = sum(r['status'] == 'called' for r in out['genes'])
        check(f'{gid}: envelope complete, {called}/{len(out["genes"])} genes called, {len(out["drugs"])} drugs',
              {'summary', 'items', 'limitations', 'sources', 'genes', 'drugs', 'not_assessed'} <= out.keys()
              and called >= 18)
    fam = core.DATA / 'family' / 'family.json'
    for t in json.loads(fam.read_text())['trios'] if fam.exists() else []:
        if not {t['child'], t['father'], t['mother']} <= res.keys():
            continue
        c, f, m = ({r['gene']: r for r in res[x]['genes']} for x in (t['child'], t['father'], t['mother']))
        tested, bad = 0, []
        for gene in GENES:
            rc, rf, rm = c[gene], f[gene], m[gene]
            if any(r['status'] != 'called' or r['ambiguous'] or not r['diplotypes'][0]['alleles']
                   for r in (rc, rf, rm)):
                continue
            ca, fa, ma = (r['diplotypes'][0]['alleles'] for r in (rc, rf, rm))
            if any('phase unknown' in r['diplotype'] for r in (rc, rf, rm)):  # DPYD/RYR1 presume trans
                continue
            tested += 1
            if len(ca) == 1:
                good = ca[0] in ma
            elif len(fa) == 1:
                good = any(Counter([fa[0], b]) == Counter(ca) for b in ma)
            else:
                good = any(Counter([a, b]) == Counter(ca) for a in fa for b in ma)
            if not good:
                bad.append(f'{gene} {"/".join(fa)} x {"/".join(ma)} -> {"/".join(ca)}')
        check(f"{t['child']}: {tested} unambiguous gene calls explained by one allele from each parent {bad or ''}",
              not bad and tested >= 12)
        check(f"{t['child']}: MT-RNR1 result matches the mother's",
              c['MT-RNR1']['phenotype'] == m['MT-RNR1']['phenotype']
              and [v['alt'] for v in c['MT-RNR1']['variants']] == [v['alt'] for v in m['MT-RNR1']['variants']])
        defs = [definition(x) for x in GENES]
        oc, of, om = (observe(gs[x], defs) for x in (t['child'], t['father'], t['mother']))
        n, errors = 0, []
        for d in defs:
            for p, xc, xf, xm in zip(d['positions'], oc[d['gene']], of[d['gene']], om[d['gene']]):
                gc, gf, gm = xc['gt'], xf['gt'], xm['gt']
                if gc and gf and gm:
                    n += 1
                    if not (gc[0] in gm if len(gc) == 1 else
                            any(Counter([a, b]) == Counter(gc) for a in gf for b in gm)):
                        errors.append(f"{d['gene']} {label(p)}")
        check(f"{t['child']}: {n} PGx positions called in the trio, {len(errors)} Mendelian errors {errors}",
              n > 1000 and len(errors) <= n * 0.002)
    print('ALL PASS' if ok else 'SOME CHECKS FAILED')
    return ok


if __name__ == '__main__':
    raise SystemExit(0 if _selfcheck() else 1)
