"""Reproductive carrier screening over the ACMG 2021 Tier-3 panel (97 autosomal recessive + 16 X-linked genes) plus
Levantine additions (MEFV, G6PD) curated in data/carrier_genes.json, from ClinVar pathogenic/likely pathogenic small
variants, per-gene callability, SV/CNV hints and approximate residual risk. Besides summary/limitations/sources the
result has: `items` = carrier findings, one per heterozygous P/LP variant (a woman's X-linked variants included), in
the shared variant shape plus condition, inheritance ('AR'|'XL'), tier (variants.tier), evidence ('strong'|'moderate'|
'limited'), status ('carrier'|'possible_carrier'), label (curated mild/low-penetrance note or None), inherited_from
('father'|'mother'|'both parents'|'not seen in parents'|None = undetermined), transmitted_to (ids of children who
received it from this person, when children were sequenced), sensitive, meaning, next_step and limitations;
`possibly_affected` = [{gene, condition, inheritance, reason ('homozygous'|'two variants in trans'|'two variants,
phase unknown'|'hemizygous (male)'), variants, evidence, sensitive: true, meaning, next_step, limitations}]; `genes` =
{symbol: {condition, inheritance, panel, assessability ('snv_indel'|'partial'|'not_assessable'), status ('screened'|
'partially_screened'|'not_assessable'), result ('carrier'|'possible_carrier'|'possibly_affected'|'none_found'|
'none_found_partial'|'not_assessed'), coverage {cds_bp, certified_fraction, paralog_fraction, plp_sites,
plp_sites_called}, prior, prior_text, residual ({prior, detection, risk, one_in, middle_east?}: a best-case chance of
still being a carrier after a negative screen, or None), residual_text, reason, test, sensitive}}; `not_assessable` =
[{gene, condition, status, reason, test, prior_text}] for every gene that was not
fully screened; `sv_cnv_flags` = [{source ('manta'|'canvas'), type ('deletion'|'duplication'), chrom, start, end,
size, genes, cds_exons, region, filter, genotype, copy_number, support, seen_in, confidence, evidence, note,
limitations}] (never findings until confirmed); `carrier_variants` = compact export for the couple module, every P/LP
carried incl. possible ones and those in possibly_affected: [{gene, inheritance, chrom, pos, ref, alt, zygosity, tier,
status ('carrier'|'possible_carrier'|'possibly_affected'), confidence, label}]; `guardrail_hits` = curated mild,
uncertain or pseudodeficiency alleles present and whether they were reported ('label') or left out ('exclude');
`family` = {father, mother, children} genome ids used for inheritance and phase; `counts` = {genes, screened,
partially_screened, not_assessable, carrier, possible_carrier, possibly_affected, sv_cnv_flags}."""
import collections
import functools
import json
import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Any, cast

from . import core, kb, variants

PANEL = Path(__file__).parent / 'data' / 'carrier_genes.json'
MIN_CERTIFIED = 0.95  # share of the MANE CDS confidently called for 'screened'
MAX_PARALOG = 0.2  # above this share of CDS in GIAB low-mappability/segdup sequence a gene is paralog-dominated
MIN_CALLED = 0.5  # below this share a gene is not assessable at all
# ponytail: one detection-rate ceiling for an unvalidated pipeline, scaled by the share of known P/LP sites called;
# upgrade: per-gene DR weighted by gnomAD v4.1 (incl. Middle Eastern) P/LP allele frequencies and measured sensitivity.
MAX_DR = 0.95
# Manta events this large are mostly artefacts between segmental duplications or around centromeres: kept only where
# Canvas read depth calls the same change over at least half of them (Canvas events of any size are kept, so large DMD
# deletions and PLP1 duplications are not lost)
BIG_SV = 1_000_000
PAD = 2000
DEFAULT_TEST = 'Clinical carrier screening that sequences {gene} in an accredited laboratory.'


@functools.cache
def panel() -> dict[str, Any]:
    """Curated panel: genes by symbol, guardrails by (chrom, pos, ref, alt), sources."""
    d = json.loads(PANEL.read_text())
    return {'genes': {x['symbol']: x for x in d['genes']}, 'sources': d['sources'], 'version': d['version'],
            'guardrails': {(x['chrom'], x['pos'], x['ref'], x['alt']): x for x in d['guardrails']}}


def test_for(gene: str, m: dict[str, Any]) -> str:
    return m.get('test') or DEFAULT_TEST.format(gene=gene)


def kb_step(db: sqlite3.Connection) -> None:
    """carrier_genes and carrier_guardrails tables from the curated panel (guardrail REF checked against GRCh38)."""
    p = panel()
    bad = [k for k in p['guardrails'] if core.refseq(k[0], k[1], k[1] + len(k[2]) - 1) != k[2]]
    if bad:
        raise ValueError(f'carrier guardrail REF does not match GRCh38: {bad}')
    db.executescript('''
      DROP TABLE IF EXISTS carrier_genes;
      CREATE TABLE carrier_genes(symbol TEXT PRIMARY KEY, condition TEXT, inheritance TEXT, panel TEXT,
                                 assessability TEXT, reason TEXT, test TEXT, max_cf REAL);
      DROP TABLE IF EXISTS carrier_guardrails;
      CREATE TABLE carrier_guardrails(gene TEXT, chrom TEXT, pos INT, ref TEXT, alt TEXT, hgvs TEXT, action TEXT,
                                      label TEXT, note TEXT);
      CREATE INDEX carrier_guardrails_pos ON carrier_guardrails(chrom, pos);''')
    db.executemany('INSERT INTO carrier_genes VALUES (?,?,?,?,?,?,?,?)',
                   [(s, m['condition'], m['inheritance'], m['panel'], m['assessability'], m.get('reason'),
                     test_for(s, m), m.get('prior', {}).get('max_cf')) for s, m in p['genes'].items()])
    db.executemany('INSERT INTO carrier_guardrails VALUES (?,?,?,?,?,?,?,?,?)',
                   [(x['gene'], *k, x['hgvs'], x['action'], x['label'], x['note']) for k, x in p['guardrails'].items()])


def guardrail(v: dict[str, Any]) -> tuple[str, str, str] | None:
    """(action, label, note) for a curated or ClinVar-flagged mild/uncertain allele, else None.
    'exclude' = not a carrier finding (uncertain, benign, pseudodeficiency); 'label' = report with a caveat."""
    rule = panel()['guardrails'].get((v['chrom'], v['pos'], v['ref'], v['alt']))
    if rule:
        return rule['action'], rule['label'], rule['note']
    c = v.get('clinvar') or {}
    terms = [t for t in (c.get('conditions') or '').lower().split('; ') if t not in ('not provided', 'not specified', '')]
    if terms and all('pseudodeficiency' in t for t in terms):
        return 'exclude', 'pseudodeficiency (ClinVar)', 'ClinVar links this variant only to enzyme pseudodeficiency.'
    if any('pseudodeficiency' in t for t in terms):
        return 'label', 'pseudodeficiency also reported', 'ClinVar also links this variant to enzyme pseudodeficiency.'
    if c.get('low_penetrance'):
        return 'label', 'low penetrance (ClinVar)', 'ClinVar classifies this variant as pathogenic with low penetrance.'
    return None


def clinvar_gene(geneinfo: str, bcsq: str, genes: dict[str, dict[str, Any]]) -> str | None:
    """Panel gene a ClinVar record belongs to. ClinVar lists every gene a variant overlaps (in no meaningful order),
    so with several genes the one whose protein-coding transcript the variant changes (bcftools csq) wins; the first
    listed gene is used only when none is changed (deep intronic). None for a neighbour's variant, e.g. a TYMP
    frameshift that ClinVar also lists under SCO2."""
    listed = [x.split(':')[0] for x in geneinfo.split('|') if x not in ('', '.') and not x.startswith('LOC')]
    if len(listed) < 2:
        return listed[0] if listed and listed[0] in genes else None
    coding = {f[1] for f in (x.lstrip('@').split('|') for x in bcsq.split(',')) if len(f) > 3 and
              f[3] == 'protein_coding' and not f[0].lstrip('*').startswith(('5_prime', '3_prime', 'non_coding'))}
    hit = [s for s in listed if s in coding]
    if hit:
        return next((s for s in hit if s in genes), None)
    return listed[0] if listed[0] in genes else None


def clinvar_annotations(g: core.Genome, regions: Iterable[tuple[str, int, int]]) -> dict[core.Site, tuple[str, str]]:
    """(chrom, pos, ref, alt) -> (INFO/GENEINFO, INFO/BCSQ) of ClinVar-annotated calls (variants.shape drops both)."""
    regs = ','.join(f'{c}:{max(1, s - PAD)}-{e + PAD}' for c, s, e in regions)
    fmt = '%CHROM\t%POS\t%REF\t%ALT\t%INFO/GENEINFO\t%INFO/BCSQ\n'
    out = {}
    for ln in core.lines(['bcftools', 'query', '-r', regs, '-i', 'INFO/CLNSIG!="."', '-f', fmt, g.variants]):
        c, p, r, a, gi, bcsq = ln.split('\t')
        out[(c, int(p), r, a)] = (gi, bcsq)
    return out


def plp_calls(g: core.Genome, genes: dict[str, dict[str, Any]],
              rows: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """ClinVar P/LP calls (tier finding or possible) in panel genes after guardrails, plus guardrail hits."""
    regions = [(r['chrom'], r['start'], r['end']) for r in rows.values()]
    curated, ann = panel()['guardrails'], clinvar_annotations(g, regions)
    found, hits = [], []
    for v in variants.query(g, regions, include='INFO/CLNSIG!="."', pad=PAD):
        key = (v['chrom'], v['pos'], v['ref'], v['alt'])
        # ClinVar's own gene, so variants of overlapping or neighbouring genes are not borrowed
        gene = curated[key]['gene'] if key in curated else clinvar_gene(*ann.get(key, ('.', '.')), genes)
        if gene not in genes:
            continue
        rule = guardrail(v)
        tier = variants.tier(v)
        if rule:
            hits.append({'gene': gene, 'chrom': v['chrom'], 'pos': v['pos'], 'ref': v['ref'], 'alt': v['alt'],
                         'hgvs_p': v['hgvs_p'], 'zygosity': v['zygosity'], 'action': rule[0], 'label': rule[1],
                         'note': rule[2], 'reported': bool(tier) and rule[0] == 'label'})
        if not tier or (rule and rule[0] == 'exclude'):
            continue
        v = {**v, 'gene': gene, 'label': rule[1] if rule else None, 'label_note': rule[2] if rule else None}
        if g.sex == 'male' and v['chrom'] == 'X' and not core.in_par('X', v['pos']) and v['ad'] and None not in v['ad'] \
                and sum(v['ad']) and v['ad'][-1] / sum(v['ad']) < 0.8:
            v['flags'] = v['flags'] + ['heterozygous-looking call on a male X chromosome (possible artefact)']
            v['confidence'] = 'low'
        found.append(v)
    return found, hits


def family(g: core.Genome) -> dict[str, Any]:
    """Parents and children of g (genome ids) from the family module's trios, if it has run."""
    p = core.DATA / 'family' / 'family.json'
    trios = json.loads(p.read_text()).get('trios', []) if p.exists() else []
    out = {'father': None, 'mother': None, 'children': []}
    for t in trios:
        if t['child'] == g.id:
            out['father'], out['mother'] = t['father'], t['mother']
        elif g.id in (t['father'], t['mother']):
            out['children'].append((t['child'], t['mother'] if t['father'] == g.id else t['father']))
    return out


def origin(father: str | None, mother: str | None, son_x: bool = False) -> str | None:
    """Parent of origin from the parents' call states ('alt'|'ref'|'other'|'nocall', None = not sequenced). A parent
    is ruled out only by a confident call without the allele, and a son's X always comes from his mother."""
    no = ('ref', 'other')
    if son_x:
        father = 'ref'
    if father == mother == 'alt':
        return 'both parents'
    if father == 'alt':
        return 'father' if mother in no else None
    if mother == 'alt':
        return 'mother' if father in no else None
    return 'not seen in parents' if father in no and mother in no else None


def trace(g: core.Genome, found: list[dict[str, Any]], fam: dict[str, Any]) -> dict[str, str]:
    """Add inherited_from / transmitted_to to found variants; return {gene: 'cis'|'trans'} where the family resolves
    the phase of two heterozygous variants in one gene (recombination inside a gene is negligible). Relatives'
    reference calls count only at depth >= 8, so a no-call is never read as 'does not carry'."""
    sites = [(v['chrom'], v['pos'], v['ref'], v['alt']) for v in found]
    ids = {fam['father'], fam['mother'], *(i for pair in fam['children'] for i in pair)} - {None}
    ids = {i for i in ids if (core.GENOMES / i / 'meta.json').exists()}
    gts = {i: core.Genome(i).genotypes(sites, min_dp=8) for i in ids}
    sex = {i: core.Genome(i).sex for i in ids}
    state = lambda i, s: gts[i][s]['state'] if i in gts else None  # noqa: E731
    has = lambda i, s: state(i, s) == 'alt'  # noqa: E731
    ref = lambda i, s: state(i, s) in ('ref', 'other')  # noqa: E731

    def sent(c: str, other: str, s: core.Site, x: bool) -> bool:
        """Child c received this variant from g (not possibly from the other parent)."""
        if x and g.sex == 'male':  # a father's only X goes to every daughter and to no son
            return sex.get(c) == 'female' and has(c, s)
        return has(c, s) and ((x and sex.get(c) == 'male') or ref(other, s) or gts[c][s]['dosage'] == 2)

    f, m = fam['father'], fam['mother']
    for v, s in zip(found, sites):
        x = s[0] == 'X' and not core.in_par('X', s[1])
        v['inherited_from'] = origin(state(f, s), state(m, s), x and g.sex == 'male')
        v['transmitted_to'] = [c for c, o in fam['children'] if sent(c, o, s, x)] if fam['children'] else None
    phase, het = {}, collections.defaultdict(list)
    for v, s in zip(found, sites):
        if v['zygosity'] == 'het':
            het[v['gene']].append((v, s))
    for gene, vs in het.items():
        if len(vs) != 2:  # ponytail: three or more variants in one gene stay 'phase unknown'
            continue
        (a, sa), (b, sb) = vs
        src = {a.get('inherited_from'), b.get('inherited_from')}
        if src == {'father', 'mother'}:
            phase[gene] = 'trans'
        elif len(src) == 1 and src <= {'father', 'mother'}:
            phase[gene] = 'cis'
        for c, other in fam['children']:
            if gene not in phase and ref(other, sa) and ref(other, sb):
                if has(c, sa) and has(c, sb):
                    phase[gene] = 'cis'
                elif (has(c, sa) and ref(c, sb)) or (has(c, sb) and ref(c, sa)):
                    phase[gene] = 'trans'
    return phase


def grade(v: dict[str, Any], m: dict[str, Any]) -> str:
    """Evidence for a P/LP call: 'strong' (ClinVar 2+ stars, good call, assessable gene); each weakness (1-star
    ClinVar record, low-confidence call, gene not assessable) costs a step down to 'moderate' and 'limited'."""
    weak = (variants.tier(v) != 'finding') + (v['confidence'] == 'low') + (m['assessability'] == 'not_assessable')
    return ('strong', 'moderate', 'limited')[min(weak, 2)]


def caveats(v: dict[str, Any], m: dict[str, Any]) -> list[str]:
    out = []
    if variants.tier(v) == 'possible':
        out.append('ClinVar classification from a single submitter (1 star); professional review recommended.')
    if v['confidence'] == 'low':
        out.append('Low-confidence call: ' + '; '.join(v['flags']) + '.')
    if m['assessability'] != 'snv_indel':
        out.append(m['reason'])
    if v.get('label'):
        out.append(f"{v['label'].capitalize()}: {v['label_note']}")
    return out + ['Detected from short-read genome data, not a validated clinical assay.']


def classify(found: list[dict[str, Any]], sex: str | None, genes: dict[str, dict[str, Any]],
             phase: dict[str, str] | None = None
             ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Split P/LP calls into carrier items, possibly-affected entries and the compact couple export."""
    phase = phase or {}
    by_gene = collections.defaultdict(list)
    for v in found:
        by_gene[v['gene']].append(v)
    items, affected = [], []
    for gene, vs in by_gene.items():
        m = genes[gene]
        for v in vs:
            v.update(condition=m['condition'], inheritance=m['inheritance'], tier=variants.tier(v), evidence=grade(v, m))
            v['status'] = 'carrier' if v['evidence'] == 'strong' else 'possible_carrier'
        het = [v for v in vs if v['zygosity'] == 'het']
        if len(het) < len(vs) or (len(het) > 1 and phase.get(gene) != 'cis'):
            reason = ('hemizygous (male)' if any(v['zygosity'] == 'hemi' for v in vs) else
                      'homozygous' if len(het) < len(vs) else
                      'two variants in trans' if phase.get(gene) == 'trans' else 'two variants, phase unknown')
            for v in vs:
                v['status'] = 'possibly_affected'
            affected.append(affected_entry(gene, m, vs, reason))
        else:
            items += [carrier_item(v, m, cis=len(het) > 1) for v in het]
    keys = ('gene', 'inheritance', 'chrom', 'pos', 'ref', 'alt', 'zygosity', 'tier', 'status', 'confidence', 'label')
    return items, affected, [{k: v.get(k) for k in keys} for v in found]


def carrier_item(v: dict[str, Any], m: dict[str, Any], cis: bool = False) -> dict[str, Any]:
    gene = v['gene']
    you = 'You carry' if v['status'] == 'carrier' else 'You may carry'
    if m['inheritance'] == 'XL':
        meaning = (f"{you} a variant on one X chromosome linked to {m['condition']}. Each son would have a 1 in 2 "
                   'chance of being affected and each daughter a 1 in 2 chance of being a carrier.')
        step = 'Confirm in an accredited laboratory and talk to a genetic counsellor before a pregnancy.'
    else:
        meaning = (f"{you} one copy of a variant linked to {m['condition']}. Carriers are usually healthy; if a "
                   'partner also carries a disease-causing variant in this gene, each pregnancy has a 1 in 4 chance of '
                   'an affected child.')
        step = (f'Confirm in an accredited laboratory. A partner can be checked by full sequencing of {gene}; '
                'genetic counselling is recommended.')
    if cis:
        meaning += ' Family data show two variants on the same copy of the gene, so this counts as one carrier copy.'
    if m.get('note'):
        meaning += ' ' + m['note']
    return {k: x for k, x in v.items() if k != 'label_note'} | {
        'meaning': meaning, 'next_step': step, 'sensitive': bool(m.get('sensitive')), 'limitations': caveats(v, m)}


def affected_entry(gene: str, m: dict[str, Any], vs: list[dict[str, Any]], reason: str) -> dict[str, Any]:
    if reason == 'hemizygous (male)':
        meaning = (f"A variant linked to {m['condition']} was found on your only X chromosome. In men this usually "
                   'means the condition itself or a milder form. All of your daughters would inherit it as carriers; '
                   'your sons would not.')
    else:
        what = {'homozygous': f'Both copies of {gene} carry the same disease-linked variant.',
                'two variants in trans': f'Two disease-linked variants were found in {gene}, one on each copy '
                                         '(shown by family data).',
                'two variants, phase unknown': f'Two disease-linked variants were found in {gene}; it is not known '
                                               'whether they are on different copies of the gene.'}[reason]
        meaning = (f"{what} Two affected copies can cause {m['condition']}, although some variants are mild or have "
                   'reduced penetrance, and the result may be a technical error.')
    if m.get('affected_note'):
        meaning += ' ' + m['affected_note']
    lim = [c for v in vs for c in caveats(v, m)]
    if reason == 'two variants, phase unknown':
        lim.append('Phase unknown: if both variants are on the same copy (cis) you are a carrier, not affected; '
                   "testing a parent or long-read sequencing can tell.")
    order = ['strong', 'moderate', 'limited']
    return {'gene': gene, 'condition': m['condition'], 'inheritance': m['inheritance'], 'reason': reason,
            'variants': [{k: x for k, x in v.items() if k != 'label_note'} for v in vs],
            'evidence': max((v['evidence'] for v in vs), key=order.index), 'sensitive': True, 'meaning': meaning,
            'next_step': 'Please discuss this with a doctor or genetic counsellor and confirm it in an accredited '
                         'laboratory before acting on it.', 'limitations': list(dict.fromkeys(lim))}


def sites_called(g: core.Genome, genes: dict[str, dict[str, Any]]) -> dict[str, list[int]]:
    """Per gene: [known ClinVar P/LP small-variant sites (1+ star), how many were confidently genotyped
    (reference block depth >= 8 or a PASS call), how many lie in GIAB low-mappability/segdup sequence]."""
    db = kb.connect()
    q = (f"SELECT gene, chrom, pos, ref, alt FROM clinvar WHERE gene IN ({','.join('?' * len(genes))}) AND stars >= 1 "
         "AND sig LIKE '%athogenic%' AND sig NOT LIKE 'Conflicting%' AND length(ref) <= 50 AND length(alt) <= 50")
    sites = {(r['chrom'], r['pos'], r['ref'], r['alt']): r['gene'] for r in db.execute(q, list(genes))}
    gt = g.genotypes(sites, min_dp=8)
    out = collections.defaultdict(lambda: [0, 0, 0])
    for s, gene in sites.items():
        c = gt[s]
        n = out[gene]
        n[0] += 1
        n[1] += c['state'] == 'ref' or (c['state'] in ('alt', 'other') and c.get('filter') == 'PASS')
        n[2] += 'lowmap_segdup' in core.difficult(s[0], s[1])
    return out


def gene_status(m: dict[str, Any], called: float | None, paralog: float) -> tuple[str, str | None]:
    """('screened'|'partially_screened'|'not_assessable', reason) from curation and measured callability."""
    a = m['assessability']
    if a == 'not_assessable':
        return 'not_assessable', m['reason']
    if called is None:
        return 'partially_screened', 'Callability could not be measured for this gene.'
    if called < MIN_CALLED:
        return 'not_assessable', f'Only {called:.1%} of the coding sequence was confidently called.'
    if a == 'partial':
        return 'partially_screened', m['reason']
    if paralog > MAX_PARALOG:
        return 'partially_screened', (f'{paralog:.0%} of the coding sequence lies in paralogous or low-mappability '
                                      'sequence where calls are less reliable.')
    if called < MIN_CERTIFIED:
        return 'partially_screened', f'Only {called:.1%} of the coding sequence was confidently called.'
    return 'screened', None


def residual(c: float, dr: float) -> float:
    """Chance of still being a carrier after a negative screen (Bayes): c(1-DR)/(1-c*DR); never zero for DR < 1."""
    return c * (1 - dr) / (1 - c * dr)


def one_in(p: float) -> str:
    return f'1 in {round(1 / p):,}'


def prior_text(m: dict[str, Any]) -> str | None:
    p = m.get('prior') or {}
    me = p.get('middle_east', {})
    if 'low' in me:
        return f"about {one_in(me['high'])} to {one_in(me['low'])} in Levantine populations"
    if 'max_cf' in p:
        return f"up to about {one_in(p['max_cf'])}, the highest gnomAD population frequency"
    if 'published' in p:
        return f"about {p['published']} ({p['population']})"
    if 'value' in me:
        return f"{me['value']:.0%} of healthy Arab adults carry some {m['symbol']} variant (incl. uncertain ones)"
    return None


def gene_table(genes: dict[str, dict[str, Any]], cov: dict[str, dict[str, Any]], called: dict[str, list[int]],
               items: list[dict[str, Any]], affected: list[dict[str, Any]],
               sex: str | None) -> dict[str, dict[str, Any]]:
    result = {}
    for v in items:
        result.setdefault(v['gene'], v['status'])
        if v['status'] == 'carrier':
            result[v['gene']] = 'carrier'
    result.update({a['gene']: 'possibly_affected' for a in affected})
    out = {}
    for gene, m in genes.items():
        c = cov.get(gene, {})
        sites, ok, para = called.get(gene, (0, 0, 0))
        site_frac = ok / sites if sites else None
        cert = c.get('certified_fraction')
        pf = c.get('paralog_fraction') if cert is not None else (para / sites if sites else None)
        status, reason = gene_status(m, cert if cert is not None else site_frac, pf or 0)
        res = result.get(gene) or {'screened': 'none_found', 'partially_screened': 'none_found_partial'}.get(
            status, 'not_assessed')
        p = m.get('prior') or {}
        risk: dict[str, Any] | None = None
        if res == 'none_found' and ('max_cf' in p or 'low' in p.get('middle_east', {})):
            dr = round(MAX_DR * (site_frac if site_frac is not None else cast(float, cert)), 3)  # screened: one is set
            risk = {'detection': dr}
            if 'max_cf' in p:
                r = residual(p['max_cf'], dr)
                risk |= {'prior': p['max_cf'], 'risk': round(r, 6), 'one_in': round(1 / r)}
            me = p.get('middle_east', {})
            if 'low' in me:
                lo, hi = residual(me['low'], dr), residual(me['high'], dr)
                risk['middle_east'] = {'prior': [me['low'], me['high']], 'risk': [round(lo, 6), round(hi, 6)],
                                       'one_in': [round(1 / hi), round(1 / lo)]}
        pt = prior_text(m)
        if res == 'none_found' and sex == 'male' and m['inheritance'] == 'XL':
            text = 'No known disease-causing variant was found on your X chromosome.'
        elif res == 'none_found':
            text = 'No known disease-causing variant was found'
            if risk:
                after = [f"about 1 in {risk['one_in']:,} at the highest population frequency"] if 'one_in' in risk else []
                if 'middle_east' in risk:
                    lo, hi = risk['middle_east']['one_in']
                    after.append(f'about 1 in {lo:,} to 1 in {hi:,} for Levantine ancestry')
                text += (f"; rough chance of still being a carrier: {'; '.join(after)} (before testing: {pt}). This "
                         f"is a best case that assumes {risk['detection']:.0%} of carrier variants are recognised, but "
                         'only variants already classified in ClinVar are, so the true chance may be higher; it is '
                         'never zero.')
            else:
                text += '; this lowers, but does not remove, the chance of being a carrier.'
        elif res == 'none_found_partial':
            text = ('Only partly assessed: no known disease-causing variant in the parts that could be read, but this '
                    'is not a negative test' + (f' (chance before testing: {pt}).' if pt else '.'))
        elif res == 'not_assessed':
            text = ('Not assessed from these files; your chance of being a carrier is unchanged'
                    + (f' ({pt}).' if pt else '.') + f' Recommended test: {test_for(gene, m)}')
        else:
            text = None
        out[gene] = {'condition': m['condition'], 'inheritance': m['inheritance'], 'panel': m['panel'],
                     'assessability': m['assessability'], 'status': status, 'result': res,
                     'coverage': {'cds_bp': c.get('cds_bp'), 'certified_fraction': cert, 'paralog_fraction': pf,
                                  'plp_sites': sites, 'plp_sites_called': ok},
                     'prior': m.get('prior'), 'prior_text': pt, 'residual': risk, 'residual_text': text,
                     'reason': reason, 'test': test_for(gene, m), 'sensitive': bool(m.get('sensitive'))}
    return out


def _alt_reads(x: str) -> int | None:
    return int(x.split(',')[-1]) if x not in ('.', '') else None


def sv_records(g: core.Genome) -> list[dict[str, Any]]:
    """Deletions/duplications from Manta (sv.vcf.gz) and copy-number changes from Canvas (cnv.vcf.gz)."""
    out = []
    if g.sv.exists():
        fmt = '%CHROM\t%POS\t%INFO/END\t%FILTER\t%INFO/SVTYPE\t%INFO/IMPRECISE\t[%GT]\t[%PR]\t[%SR]\n'
        for ln in core.lines(['bcftools', 'query', '-i', 'INFO/SVTYPE="DEL" || INFO/SVTYPE="DUP"', '-f', fmt, g.sv]):
            c, p, e, flt, t, imp, gt, pr, sr = ln.split('\t')
            out.append({'source': 'manta', 'type': 'deletion' if t == 'DEL' else 'duplication', 'chrom': c,
                        'start': int(p), 'end': int(e), 'filter': flt, 'genotype': gt, 'copy_number': None,
                        'support': {'pairs': _alt_reads(pr), 'split_reads': _alt_reads(sr)}, 'precise': imp != '1'})
    if g.cnv.exists():
        for ln in core.lines(['bcftools', 'query', '-f', '%CHROM\t%POS\t%INFO/END\t%FILTER\t%ALT\t[%GT]\t[%CN]\n', g.cnv]):
            c, p, e, flt, alt_, gt, cn = ln.split('\t')
            if alt_ == '.' or not cn.isdigit() or int(cn) == g.ploidy(c, int(p)):
                continue  # reference or copy-neutral (LOH) segment
            out.append({'source': 'canvas', 'type': 'deletion' if int(cn) < g.ploidy(c, int(p)) else 'duplication',
                        'chrom': c, 'start': int(p), 'end': int(e), 'filter': flt, 'genotype': gt,
                        'copy_number': int(cn), 'support': None, 'precise': False})
    return out


def select_sv(records: list[dict[str, Any]], cds: dict[str, tuple[str, list[tuple[int, int]]]],
              alpha: tuple[str, int, int]) -> list[dict[str, Any]]:
    """Events overlapping coding exons of panel genes ({gene: (chrom, [(start, end)])}) or the alpha-globin
    cluster (chrom, start, end); filtered events are kept only in the alpha-globin cluster, and Manta events of
    BIG_SV or more only where Canvas calls the same change over at least half of them."""
    out, canvas = [], [r for r in records if r['source'] == 'canvas' and r['filter'] == 'PASS']
    for r in records:
        size = r['end'] - r['start'] + 1
        in_alpha = r['chrom'] == alpha[0] and r['start'] <= alpha[2] and r['end'] >= alpha[1]
        if r['filter'] != 'PASS' and not in_alpha:
            continue
        if r['source'] == 'manta' and size >= BIG_SV and 2 * sum(
                max(0, min(c['end'], r['end']) - max(c['start'], r['start']) + 1) for c in canvas
                if c['chrom'] == r['chrom'] and c['type'] == r['type']) < size:
            continue  # read depth does not confirm it
        hit = {}
        for s, (c, ivs) in cds.items():
            n = sum(a <= r['end'] and b >= r['start'] for a, b in ivs) if c == r['chrom'] else 0
            if n:
                hit[s] = n
        if not hit and not in_alpha:
            continue
        genes = sorted(hit) or ['HBA1', 'HBA2']
        where = ('the alpha-globin gene cluster (HBA1/HBA2), where deletions are the commonest cause of '
                 'alpha-thalassemia' if in_alpha else f"{', '.join(genes)} ({sum(hit.values())} coding exons)")
        segdup = any('lowmap_segdup' in core.difficult(r['chrom'], x) for x in (r['start'], r['end']))
        low = r['source'] == 'canvas' or r['filter'] != 'PASS' or not r['precise'] or segdup
        out.append({k: r[k] for k in ('source', 'type', 'chrom', 'start', 'end')} | {
            'size': size, 'genes': genes, 'cds_exons': sum(hit.values()), 'region': 'alpha-globin cluster' if in_alpha
            else None, 'filter': r['filter'], 'genotype': r['genotype'], 'copy_number': r['copy_number'],
            'support': r['support'], 'confidence': 'low' if low else 'medium', 'evidence': 'limited',
            'note': f"Possible {r['type']} overlapping {where}; needs confirmation (e.g. MLPA, array or gap-PCR).",
            'limitations': ['Short-read SV/CNV calls have frequent false positives and imprecise breakpoints.',
                            'Not counted as a carrier finding until confirmed by a clinical test.']})
    return out


def sv_flags(g: core.Genome, genes: dict[str, dict[str, Any]], rows: dict[str, dict[str, Any]],
             fam: dict[str, Any]) -> list[dict[str, Any]]:
    """SV/CNV hints for panel genes, with the relatives in whom an overlapping event of the same type was called."""
    db = kb.connect()
    cds = {s: (r['chrom'], [(x['start'], x['end']) for x in db.execute(
        "SELECT start, end FROM exons WHERE transcript=? AND kind='CDS'", (r['mane'],))] or [(r['start'], r['end'])])
        for s, r in rows.items()}
    ab = variants.gene_rows(['HBZ', 'HBQ1'])
    flags = select_sv(sv_records(g), cds, ('16', ab['HBZ']['start'], ab['HBQ1']['end']))
    rel = {fam['father'], fam['mother'], *(c for c, _ in fam['children'])} - {None}
    others = {i: sv_records(core.Genome(i)) for i in rel if flags and (core.GENOMES / i / 'meta.json').exists()}
    for f in flags:
        f['seen_in'] = sorted(i for i, rs in others.items() if any(
            r['chrom'] == f['chrom'] and r['type'] == f['type'] and
            min(r['end'], f['end']) - max(r['start'], f['start']) + 1 >= 0.5 * max(f['size'], r['end'] - r['start'] + 1)
            for r in rs))
    return flags


def clinvar_version() -> str | None:
    for ln in core.lines(['bcftools', 'view', '-h', core.RES / 'clinvar' / 'clinvar.norm.vcf.gz']):
        if ln.startswith('##fileDate='):
            return ln.split('=', 1)[1]
    return None


def run(g: core.Genome) -> dict[str, Any]:
    """Carrier screen of one genome (result keys in the module docstring)."""
    if 'ID=CLNSIG,' not in core.run(['bcftools', 'view', '-h', g.variants]):  # else every gene would look negative
        raise RuntimeError('variants.vcf.gz has no ClinVar annotation: run `python -m mendel setup`, then re-import.')
    p = panel()
    genes = p['genes']
    rows = variants.gene_rows(list(genes))
    fam = family(g)
    found, hits = plp_calls(g, genes, rows)
    phase = trace(g, found, fam) if found else {}
    items, affected, cv = classify(found, g.sex, genes, phase)
    table = gene_table(genes, variants.cds_coverage(g, list(genes)), sites_called(g, genes), items, affected, g.sex)
    flags = sv_flags(g, genes, rows, fam)
    n = collections.Counter(e['status'] for e in table.values())
    counts = {'genes': len(table), 'screened': n['screened'], 'partially_screened': n['partially_screened'],
              'not_assessable': n['not_assessable'], 'carrier': sum(v['status'] == 'carrier' for v in items),
              'possible_carrier': sum(v['status'] == 'possible_carrier' for v in items),
              'possibly_affected': len(affected), 'sv_cnv_flags': len(flags)}
    na = sorted((gene for gene, e in table.items() if e['status'] != 'screened'),
                key=lambda s: (table[s]['status'] != 'not_assessable', s))
    return {'summary': summary(counts, items, affected),
            'items': items, 'possibly_affected': affected, 'genes': table,
            'not_assessable': [{'gene': s, 'condition': table[s]['condition'], 'status': table[s]['status'],
                                'reason': table[s]['reason'], 'test': table[s]['test'],
                                'prior_text': table[s]['prior_text']} for s in na],
            'sv_cnv_flags': flags, 'carrier_variants': cv, 'guardrail_hits': hits,
            'family': {'father': fam['father'], 'mother': fam['mother'], 'children': [c for c, _ in fam['children']]},
            'counts': counts, 'limitations': limitations(g), 'sources': sources(p)}


def summary(counts: dict[str, int], items: list[dict[str, Any]], affected: list[dict[str, Any]]) -> str:
    """Plain-language overview; opt-in (sensitive) results are counted, not named."""
    s = (f"Checked {counts['genes']} carrier-screening genes: {counts['screened']} fully screened, "
         f"{counts['partially_screened']} partly screened and {counts['not_assessable']} not assessable from these "
         'files.')
    shown = [v for v in items if not v['sensitive']]
    strong = sorted({f"{v['gene']} ({v['condition']})" for v in shown if v['status'] == 'carrier'})
    weak = sorted({v['gene'] for v in shown if v['status'] == 'possible_carrier'})
    if strong:
        s += f" Carrier of: {'; '.join(strong)}."
    if weak:
        s += f" Possible findings that need confirmation: {', '.join(weak)}."
    if not shown:
        s += ' No known disease-causing variant was found in the screened genes.'
    extra = len(affected) + len(items) - len(shown)
    if extra:
        s += f" {extra} further result{'s' if extra > 1 else ''} for your own health {'are' if extra > 1 else 'is'} in " \
             'the opt-in section.'
    s += (' Spinal muscular atrophy (SMN1), fragile X (FMR1), congenital adrenal hyperplasia (CYP21A2), Friedreich ataxia (FXN) '
          'and alpha-thalassemia deletions need separate tests.')
    return s


def limitations(g: core.Genome) -> list[str]:
    out = ['Only known ClinVar pathogenic/likely pathogenic small variants are used (2+ review stars = finding, '
           '1 star = possible finding); 0-star records, variants of uncertain significance and novel variants, '
           'including predicted loss-of-function, are not evaluated.',
           'Copy-number changes, repeat expansions, inversions and pseudogene-confounded genes (e.g. SMN1, HBA1/HBA2 '
           'deletions, FMR1, FXN, CYP21A2, GBA1, the F8 intron-22 inversion) are not or only partly assessed; see '
           'not_assessable for the recommended clinical tests.',
           'A gene counts as screened only where at least 95% of its MANE coding sequence was confidently called '
           '(depth >= 8) and at most 20% lies in paralogous sequence; depth alone does not prove reads were uniquely '
           'mapped.',
           'Residual risks are rough best-case figures: they use the highest carrier frequency in any gnomAD v2 '
           'population (ACMG 2021), which had no Middle Eastern samples, and assume this screen recognises up to 95% '
           'of carrier variants, although it only recognises variants already classified in ClinVar (often fewer in '
           'under-studied populations). ACMG notes that precise residual risks cannot be given for multi-gene '
           'screens, and risk is never zero.',
           'SV/CNV hints come from short-read callers with frequent false positives and are never findings until '
           'confirmed.',
           'Some genes also carry dominant-acting variants, and some variants are milder than their ClinVar label; '
           'the ClinVar condition and curated labels are shown with each finding.',
           'This is not a clinical test: confirm any finding in an accredited laboratory and discuss it with a genetic '
           'counsellor. A partner should be tested by full sequencing of any gene in which a carrier variant was '
           'found. Carrier screening cannot detect new (de novo) variants in a child.']
    if g.sex == 'male':
        out.append('X-linked carrier status applies to women. In a man, an X-linked variant usually affects him '
                   'directly (G6PD deficiency is the common example) and is passed to all of his daughters.')
    return out


def sources(p: dict[str, Any]) -> list[dict[str, Any]]:
    s = [{'name': x['name'], 'version': None, 'url': x['url']} for x in p['sources'].values()]
    return s + [{'name': 'Mendel carrier panel (mendel/data/carrier_genes.json)', 'version': p['version'], 'url': None},
                {'name': 'ClinVar', 'version': clinvar_version(), 'url': kb.CLINVAR_URL},
                {'name': 'Ensembl GRCh38 gene annotation (MANE Select)', 'version': '116', 'url': kb.GFF_URL},
                {'name': 'GIAB genome stratifications', 'version': 'v3.6', 'url': kb.GIAB},
                {'name': 'Manta SV and Canvas CNV calls from the sequencing provider', 'version': None, 'url': None}]


def _selftest() -> bool:
    """Synthetic cases plus real-data sanity and family checks; prints PASS/FAIL lines."""
    fails = []

    def check(name: str, ok: object) -> None:
        print(('PASS' if ok else 'FAIL'), name)
        if not ok:
            fails.append(name)

    p = panel()
    genes = p['genes']
    acmg = [m for m in genes.values() if m['panel'].startswith('ACMG')]
    check('panel: ACMG 2021 Tier 3 = 97 AR + 16 X-linked genes', (sum(m['inheritance'] == 'AR' for m in acmg),
          sum(m['inheritance'] == 'XL' for m in acmg)) == (97, 16))
    check('panel: every symbol is a protein-coding gene in the KB', set(variants.gene_rows(list(genes))) == set(genes))
    check('panel: partial / not_assessable genes have a reason and a test', all(
        m.get('reason') and m.get('test') for m in genes.values() if m['assessability'] != 'snv_indel'))
    check('guardrails: REF matches GRCh38 and gene is in the panel', all(
        core.refseq(c, pos, pos + len(r) - 1) == r and x['gene'] in genes for (c, pos, r, a), x in p['guardrails'].items()))

    def v(gene: str, pos: int, zyg: str = 'het', stars: int = 2, conf: str = 'high',
          chrom: str = '1') -> dict[str, Any]:
        return {'chrom': chrom, 'pos': pos, 'ref': 'A', 'alt': 'G', 'gene': gene, 'zygosity': zyg, 'confidence': conf,
                'flags': [] if conf == 'high' else ['low depth'], 'label': None, 'label_note': None,
                'clinvar': {'plp': True, 'stars': stars, 'conflicting': False, 'conditions': 'x'}}

    it, af, cv = classify([v('CFTR', 1)], 'female', genes)
    check('AR heterozygous 2-star P/LP -> carrier, strong', len(it) == 1 and it[0]['status'] == 'carrier' and
          it[0]['evidence'] == 'strong' and not af and cv[0]['tier'] == 'finding')
    it, af, cv = classify([v('CFTR', 1, stars=1)], 'female', genes)
    check('AR 1-star P/LP -> possible_carrier', it[0]['status'] == 'possible_carrier' and cv[0]['tier'] == 'possible')
    it, af, _ = classify([v('PAH', 1, 'hom')], 'male', genes)
    check('AR homozygous -> possibly_affected (sensitive)', not it and af[0]['reason'] == 'homozygous' and af[0]['sensitive'])
    two = lambda: [v('PAH', 1), v('PAH', 2)]  # noqa: E731
    check('AR two variants, phase unknown -> possibly_affected',
          classify(two(), 'female', genes)[1][0]['reason'] == 'two variants, phase unknown')
    check('AR two variants in trans -> possibly_affected',
          classify(two(), 'female', genes, {'PAH': 'trans'})[1][0]['reason'] == 'two variants in trans')
    it, af, _ = classify(two(), 'female', genes, {'PAH': 'cis'})
    check('AR two variants in cis -> two carrier items', len(it) == 2 and not af)
    it, af, _ = classify([v('G6PD', 154534419, chrom='X')], 'female', genes)
    check('X-linked heterozygous woman -> carrier', len(it) == 1 and not af)
    it, af, _ = classify([v('G6PD', 154534419, 'hemi', chrom='X')], 'male', genes)
    check('X-linked hemizygous man -> possibly_affected', not it and af[0]['reason'] == 'hemizygous (male)'
          and 'G6PD deficiency' in af[0]['meaning'])
    it, _, _ = classify([v('SMN1', 1)], 'female', genes)
    check('call in a not-assessable gene is only a possible finding', it[0]['status'] == 'possible_carrier')
    it, _, _ = classify([v('CFTR', 1, conf='low')], 'female', genes)
    check('low-confidence call -> possible_carrier with a limitation', it[0]['status'] == 'possible_carrier'
          and any('Low-confidence' in x for x in it[0]['limitations']))
    e148q = {'chrom': '16', 'pos': 3254626, 'ref': 'C', 'alt': 'G', 'clinvar': {}}
    v37i = {'chrom': '13', 'pos': 20189473, 'ref': 'C', 'alt': 'T', 'clinvar': {}}
    pd = {'chrom': '1', 'pos': 1, 'ref': 'A', 'alt': 'G', 'clinvar': {'conditions': 'ARYLSULFATASE A PSEUDODEFICIENCY'}}
    t5 = {'chrom': '7', 'pos': 117548628, 'ref': 'GTT', 'alt': 'G', 'clinvar': {}}
    check('guardrails: MEFV p.Glu148Gln and CFTR 5T excluded, GJB2 p.Val37Ile labelled, pseudodeficiency-only excluded',
          (guardrail(e148q) or (None,))[0] == (guardrail(t5) or (None,))[0] == 'exclude' and
          (guardrail(v37i) or (None,))[0] == 'label' and (guardrail(pd) or (None,))[0] == 'exclude')
    csq = lambda s, kind='missense', bt='protein_coding': f'{kind}|{s}|ENST1|{bt}|+|1A>1V|1A>G'  # noqa: E731
    check('ClinVar gene: G6PD variant listed behind IKBKG kept, TYMP frameshift listed under SCO2 and MMAB splice '
          'variant listed under MVK not borrowed, deep-intronic and LOC-listed records kept',
          [clinvar_gene('IKBKG:8517|G6PD:2539', csq('G6PD'), genes),
           clinvar_gene('TYMP:1890|SCO2:9997', csq('TYMP', 'frameshift'), genes),
           clinvar_gene('MMAB:326625|MVK:4598', csq('MMAB', 'splice_donor') + ',' + csq('MVK', 'non_coding', 'lncRNA'),
                        genes),
           clinvar_gene('CFTR:1080', '.', genes), clinvar_gene('CYP21A2:1589|LOC106780800:106780800', '.', genes),
           clinvar_gene('PRDX1:5052|MMACHC:25974', csq('MMACHC', '3_prime_utr') + ',' + csq('PRDX1', 'splice_acceptor'),
                        genes)] == ['G6PD', None, None, 'CFTR', 'CYP21A2', None])
    check('parent of origin needs a confident call without the allele in the other parent; sons get X from mothers',
          [origin('alt', 'ref'), origin('alt', 'nocall'), origin('nocall', 'alt'), origin('other', 'alt'),
           origin('alt', 'alt'), origin('ref', 'ref'), origin('alt', 'ref', son_x=True), origin(None, None)] ==
          ['father', None, None, 'mother', 'both parents', 'not seen in parents', 'not seen in parents', None])
    check('residual risk c=0.04, DR=0.98 -> about 1 in 1,200', 1150 < 1 / residual(0.04, 0.98) < 1250)
    check('residual risk never zero at the detection ceiling', residual(0.5, MAX_DR) > 0)
    snv = {'assessability': 'snv_indel'}
    check('gene status thresholds', [gene_status(snv, 0.99, 0.0)[0], gene_status(snv, 0.9, 0.0)[0],
                                     gene_status(snv, 0.99, 0.5)[0], gene_status(snv, 0.3, 0.0)[0],
                                     gene_status(genes['SMN1'], 1.0, 1.0)[0], gene_status(genes['F8'], 1.0, 0)[0]]
          == ['screened', 'partially_screened', 'partially_screened', 'not_assessable', 'not_assessable',
              'partially_screened'])
    recs = [{'source': 'manta', 'type': 'deletion', 'chrom': '7', 'start': 117530000, 'end': 117532000, 'filter': 'PASS',
             'genotype': '0/1', 'copy_number': None, 'support': None, 'precise': True},
            {'source': 'manta', 'type': 'duplication', 'chrom': '7', 'start': 1, 'end': 150_000_000, 'filter': 'PASS',
             'genotype': '0/1', 'copy_number': None, 'support': None, 'precise': False},
            {'source': 'canvas', 'type': 'deletion', 'chrom': '16', 'start': 170000, 'end': 178000, 'filter': 'q10',
             'genotype': '0/1', 'copy_number': 1, 'support': None, 'precise': False},
            {'source': 'manta', 'type': 'deletion', 'chrom': '7', 'start': 117600000, 'end': 117600100,
             'filter': 'PASS', 'genotype': '0/1', 'copy_number': None, 'support': None, 'precise': True},
            {'source': 'canvas', 'type': 'deletion', 'chrom': 'X', 'start': 31_000_000, 'end': 32_500_000,
             'filter': 'PASS', 'genotype': '0/1', 'copy_number': 1, 'support': None, 'precise': False},
            {'source': 'manta', 'type': 'deletion', 'chrom': 'X', 'start': 30_900_000, 'end': 32_100_000,
             'filter': 'PASS', 'genotype': '0/1', 'copy_number': None, 'support': None, 'precise': True}]
    sel = select_sv(recs, {'CFTR': ('7', [(117530899, 117531114)]), 'DMD': ('X', [(31_100_000, 31_100_200)])},
                    ('16', 142728, 181181))
    check('SV filter: exon deletion, alpha-cluster loss and >1 Mb DMD losses (Manta confirmed by Canvas) kept; '
          'intronic events and a huge duplication without read-depth support dropped',
          [(s['source'], s['genes'], s['region']) for s in sel] ==
          [('manta', ['CFTR'], None), ('canvas', ['HBA1', 'HBA2'], 'alpha-globin cluster'), ('canvas', ['DMD'], None),
           ('manta', ['DMD'], None)])

    results = {}
    for g in core.genomes():
        results[g.id] = r = run(g)
        t = r['genes']
        check(f'{g.id}: SMN1 and FMR1 not assessable, HBB screened', t['SMN1']['status'] == t['FMR1']['status'] ==
              'not_assessable' and t['HBB']['status'] == 'screened')
        check(f'{g.id}: every reported item has evidence and limitations', all(
            'evidence' in x and isinstance(x['limitations'], list) for x in r['items'] + r['possibly_affected']))
        check(f'{g.id}: no excluded guardrail allele reported', not {(h['chrom'], h['pos'], h['ref'], h['alt'])
              for h in r['guardrail_hits'] if h['action'] == 'exclude'} & {(c['chrom'], c['pos'], c['ref'], c['alt'])
                                                                          for c in r['carrier_variants']})
        res = [e['residual'] for e in t.values() if e['residual'] and 'risk' in e['residual']]
        check(f'{g.id}: residual risks present and never zero ({len(res)} genes)', res and all(x['risk'] > 0 for x in res))
        print(f"     {g.id}: {r['counts']}")
    trios = [(c, r['family']['father'], r['family']['mother']) for c, r in results.items()
             if r['family']['father'] in results and r['family']['mother'] in results]
    for child, fa, mo in trios:
        cv = results[child]['carrier_variants']
        sites = [(c['chrom'], c['pos'], c['ref'], c['alt']) for c in cv]
        gf, gm = core.Genome(fa).genotypes(sites), core.Genome(mo).genotypes(sites)
        male = core.Genome(child).sex == 'male'
        ok = all(gm[s]['state'] == 'alt' or (gf[s]['state'] == 'alt' and not (male and s[0] == 'X')) for s in sites)
        both = all(gf[s]['state'] == gm[s]['state'] == 'alt' for s, c in zip(sites, cv) if c['zygosity'] == 'hom')
        check(f'family: all {len(sites)} carrier variants of {child} are present in a parent (homozygous in both)',
              ok and both)
    snps = 'GT="het" && FILTER="PASS" && TYPE="snp"'
    mark = lambda vs: [{**v, 'gene': 'MEFV'} for v in vs]  # noqa: E731
    for child, fa, mo in trios[:1]:  # phase logic on real heterozygous SNPs of known parental origin near MEFV
        g, win = core.Genome(child), [('16', 3_100_000, 3_400_000)]
        het = variants.query(g, win, include=snps)
        sites = [(v['chrom'], v['pos'], v['ref'], v['alt']) for v in het]
        gf, gm = core.Genome(fa).genotypes(sites, min_dp=8), core.Genome(mo).genotypes(sites, min_dp=8)
        pat = [v for v, s in zip(het, sites) if gf[s]['state'] == 'alt' and gm[s]['state'] == 'ref']
        mat = [v for v, s in zip(het, sites) if gm[s]['state'] == 'alt' and gf[s]['state'] == 'ref']
        check(f'trio phase in {child}: paternal + maternal -> trans, two paternal -> cis', len(pat) > 1 and mat and
              trace(g, mark([pat[0], mat[0]]), family(g)) == {'MEFV': 'trans'} and
              trace(g, mark(pat[:2]), family(g)) == {'MEFV': 'cis'})
        p = core.Genome(fa)
        het = variants.query(p, win, include=snps)
        sites = [(v['chrom'], v['pos'], v['ref'], v['alt']) for v in het]
        gc, gm = g.genotypes(sites, min_dp=8), core.Genome(mo).genotypes(sites, min_dp=8)
        sent = [v for v, s in zip(het, sites) if gc[s]['state'] == 'alt' and gm[s]['state'] == 'ref']
        kept = [v for v, s in zip(het, sites) if gc[s]['state'] == gm[s]['state'] == 'ref']
        check(f'parent phase in {fa} from children: transmitted + untransmitted -> trans, both transmitted -> cis',
              len(sent) > 1 and kept and trace(p, mark([sent[0], kept[0]]), family(p)) == {'MEFV': 'trans'} and
              trace(p, mark(sent[:2]), family(p)) == {'MEFV': 'cis'})
    rows = variants.gene_rows(list(genes))
    for parent in sorted({x for _, fa, mo in trios for x in (fa, mo)}):
        p = core.Genome(parent)
        het = [v for v in variants.query(p, [(r['chrom'], r['start'], r['end']) for r in rows.values()], include=snps)
               if v['chrom'] != 'X']
        trace(p, het, family(p))
        for c in results[parent]['items']:
            print(f"     carrier variant {parent} {c['gene']} transmitted to {c['transmitted_to']}")
        for c, other in family(p)['children']:
            go = core.Genome(other).genotypes([(v['chrom'], v['pos'], v['ref'], v['alt']) for v in het], min_dp=8)
            inf = [v for v in het if go[(v['chrom'], v['pos'], v['ref'], v['alt'])]['state'] == 'ref']
            rate = sum(c in v['transmitted_to'] for v in inf) / len(inf)
            check(f'transmission {parent} -> {c}: {rate:.2f} of {len(inf)} heterozygous panel-gene SNPs (expect ~0.5)',
                  0.35 < rate < 0.65)
        if p.sex == 'male':  # X-linked rule on real data: a father's X goes to every daughter and to no son
            xs = variants.query(p, [(r['chrom'], r['start'], r['end']) for r in rows.values() if r['chrom'] == 'X'],
                                include='GT="alt" && FILTER="PASS" && TYPE="snp"')
            trace(p, xs, family(p))
            kids = {c: core.Genome(c).sex for c, _ in family(p)['children']}
            rate = sum(all(c in v['transmitted_to'] for c, s in kids.items() if s == 'female') for v in xs) / len(xs)
            check(f"X-linked: {rate:.2f} of {len(xs)} X variants of {parent} in panel genes passed to every daughter, "
                  'none to a son', rate > 0.9 and not any(c in v['transmitted_to'] for v in xs
                                                           for c, s in kids.items() if s == 'male'))
    print('ALL PASS' if not fails else f'{len(fails)} FAILED')
    return not fails


if __name__ == '__main__':
    raise SystemExit(0 if _selftest() else 1)
