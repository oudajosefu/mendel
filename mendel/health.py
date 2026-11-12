"""Health: medically actionable findings (ACMG SF v3.3) and opt-in risk alleles.

Reports only ClinVar pathogenic/likely pathogenic (P/LP) alleles matched exactly (CHROM/POS/REF/ALT) in the 84 ACMG SF
v3.3 genes, gated by review status, population frequency and the per-gene SF rules; a new variant is never called
pathogenic. Result keys: `summary` = plain counts for the 54 genes outside the opt-in sensitive categories only (it
reads the same whether or not a sensitive gene has a finding, so it is safe to show before opt-in); `summary_sensitive`
= the same for the 30 sensitive genes (show only after opt-in); `items` = reportable findings, one per gene-level
result: {gene, condition, category (cancer|cardiovascular|metabolic|other), inheritance, rule, sensitive, tier:
'finding', evidence (strong|moderate|limited), evidence_basis, zygosity (het|hom|hemi|compound het), phase
(trans|cis|unknown|null), variants: [variant], confidence (high|medium|low), flags: [str], limitations: [str] (the
gene's coverage caveats), action, note}; `possible` = the same shape with tier 'possible' (1-star ClinVar,
low-penetrance label, unexpectedly common, or a gene rule that ClinVar's condition names cannot settle: needs
professional review); `advanced` = SF-gene ClinVar calls that are not reportable (carriers, gene-rule exclusions,
conflicting with a P/LP submission, 0 stars, frequency above 5%), each a variant plus {sf_gene, category, sensitive,
reason}; `risk_alleles` = opt-in curated alleles: [{id, name, gene, sensitive, genotype, result (identified|not
identified|not assessed), headline, absolute_risk, action, evidence, confidence, sites: [{rsid, chrom, pos, ref, alt,
label, state, dosage, dp, filter}], limitations, sources}]; `coverage` = {symbol: {category, sensitive, cds_bp,
certified_fraction, paralog_fraction, plp_sites, plp_sites_not_assessed, status (finding|possible|not found|partially
assessed), reasons}} (hide sensitive genes' status before opt-in); `other_clinvar` = ClinVar P/LP (>=1 star, not
conflicting) outside the SF genes, as variants with sensitive=true and no interpretation (professional view); `family` =
for a child of a trio in data/family/family.json {father, mother, checked, inherited, not_explained: [..], not_assessed:
[..] (each with `sensitive`), note}, else null; plus `limitations`, `sources`, `sf_version`, `clinvar_version`. Variants
use the shared shape plus `af` ({exac, tgp, esp, max}: ClinVar's legacy population frequencies), `sensitive` and, in
trio children, `origin` (paternal|maternal|either parent|both parents|seen in a parent|not explained by parents|parents
not assessed). Without ClinVar annotation every SF key is empty and both summaries say 'Not assessed'.
"""
import functools
import itertools
import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Container, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Never, cast

from . import core, kb, variants

HERE = Path(__file__).parent / 'data'
CLINVAR = core.RES / 'clinvar' / 'clinvar.norm.vcf.gz'
MIN_DP = 8  # provider PASS depth, as in variants.cds_coverage
TRUNCATING = ('stop_gained', 'frameshift', 'splice_donor', 'splice_acceptor')
CARDIAC = re.compile(r'cardi|heart|arrhythm|conduction|atrial|ventric|sudden|emery', re.I)
MH = re.compile(r'malignant hyperthermia|king.denborough|flurane|halothane|succinylcholine', re.I)  # + anaesthetics
VAGUE = re.compile(r'\.|not provided|not specified|see cases|inborn genetic diseases|[\w-]+-related (disorder|condition)s?',
                   re.I)  # ClinVar condition names that name no specific disease
GRADE = {4: 'strong', 3: 'strong', 2: 'moderate', 1: 'limited', 0: 'insufficient'}
LEVELS = ('high', 'medium', 'low')
INHERITED = ('paternal', 'maternal', 'either parent', 'both parents', 'seen in a parent')
EXCLUDED = {'hfe_c282y_hom': 'HFE: only p.Cys282Tyr homozygotes are reportable',
            'ttn_truncating': 'TTN: only truncating variants are reportable',
            'ryr1_mh_only': 'RYR1: only malignant hyperthermia variants are reportable',
            'lmna_cardiac': 'LMNA: missense variants never linked to cardiac disease are not reportable'}
ACTION = {'finding': 'Confirm in an accredited clinical laboratory (CLIA/CAP or ISO 15189) before any medical decision, '
                     'then discuss it with a genetics professional; relatives may benefit from testing.',
          'possible': 'Ask a genetics professional to review this variant; do not act on it before that review and '
                      'clinical confirmation.'}


@functools.cache
def sf() -> dict[str, Any]:
    """The ACMG SF list with per-gene rules and the ClinGen BA1 exceptions (mendel/data/acmg_sf.json)."""
    return json.loads((HERE / 'acmg_sf.json').read_text())


@functools.cache
def panels() -> list[dict[str, Any]]:
    """Curated risk-allele panels (mendel/data/risk_alleles.json)."""
    return json.loads((HERE / 'risk_alleles.json').read_text())['panels']


def key(v: dict[str, Any]) -> core.Site:
    return v['chrom'], v['pos'], v['ref'], v['alt']


def run(g: core.Genome) -> dict[str, Any]:
    genes = {x['symbol']: x for x in sf()['genes']}
    if not (CLINVAR.exists() and g.meta.get('normalise', {}).get('clinvar')):
        msg = 'Not assessed: this genome has no ClinVar annotation (run `python3 -m mendel setup`, then re-import it).'
        return {'summary': msg, 'summary_sensitive': msg, 'items': [], 'possible': [], 'advanced': [],
                'risk_alleles': risk_alleles(g), 'coverage': {}, 'other_clinvar': [], 'family': None,
                'limitations': [msg], 'sources': sources(), 'sf_version': '3.3', 'clinvar_version': clinvar_version()}
    # ponytail: SNVs/small indels only; upgrade: intersect the Manta/Canvas calls with SF exons as possible findings
    # ponytail: exact allele match, so ClinVar multi-base substitutions (delins) are missed when the caller splits them;
    # upgrade: atomise ClinVar MNPs and require every part in cis
    calls = variants.query(g, include='INFO/CLNSIG~"athogenic"')  # P, LP and conflicting-with-pathogenic records
    extra = clinvar_extra(calls)
    by_gene, other = {}, []
    for v in calls:
        e = extra.get(key(v), {})
        v['af'] = e.get('af')
        mixed(v)
        sym = next((s for s in e.get('genes', []) + [v['gene']] if s in genes), None)
        if sym and (v['clinvar']['plp'] or 'athogenic' in e.get('conf', '')):
            v['sensitive'] = genes[sym]['sensitive']
            by_gene.setdefault(sym, []).append(v)
        elif not sym and v['clinvar']['plp'] and v['clinvar']['stars'] >= 1:
            v['sensitive'] = True
            other.append(v)
    family = family_check(g, [v for vs in by_gene.values() for v in vs] + other)
    exceptions = {key(x) for x in sf()['ba1_exceptions']['variants']}
    items, possible, advanced = [], [], []
    for sym in sorted(by_gene):
        for out, part in zip((items, possible, advanced), classify(genes[sym], by_gene[sym], exceptions)):
            out += part
    cov = coverage(g, genes, items + possible)
    for u in items + possible:
        u['limitations'] = cov[u['gene']]['reasons']
    return {'summary': summary(items, possible, cov, False), 'summary_sensitive': summary(items, possible, cov, True),
            'items': items, 'possible': possible, 'advanced': advanced, 'risk_alleles': risk_alleles(g),
            'coverage': cov, 'other_clinvar': other, 'family': family, 'limitations': limitations(cov),
            'sources': sources(), 'sf_version': '3.3', 'clinvar_version': clinvar_version()}


def mixed(v: dict[str, Any]) -> None:
    """A one-copy (male X/Y) call with many reference reads is not a clean hemizygous call: flag it, lower confidence."""
    ad = v.get('ad') or []
    if v['zygosity'] == 'hemi' and v['chrom'] in ('X', 'Y') and len(ad) == 2 and None not in ad and sum(ad):
        frac = ad[1] / sum(ad)
        if frac < 0.8:
            v['flags'].append(f'mixed reads on a single-copy chromosome (alt fraction {frac:.2f}): possibly an artefact, '
                              'a paralog or mosaicism')
            v['confidence'] = 'low'


def clinvar_extra(vs: list[dict[str, Any]]) -> dict[core.Site, dict[str, Any]]:
    """Legacy population frequencies, conflict breakdown and genes of the ClinVar records matching vs exactly."""
    want, out = {key(v) for v in vs}, {}
    if not want:
        return out
    order = lambda s: (core.CHROMS.index(s[0]) if s[0] in core.CHROMS else 99, s[1])
    with tempfile.NamedTemporaryFile('w', suffix='.tsv', delete=False) as t:
        t.writelines(f'{c}\t{p}\n' for c, p in sorted({k[:2] for k in want}, key=order))
    fmt = '%CHROM\t%POS\t%REF\t%ALT\t%INFO/AF_EXAC\t%INFO/AF_TGP\t%INFO/AF_ESP\t%INFO/CLNSIGCONF\t%INFO/GENEINFO\n'
    try:
        for ln in core.lines(['bcftools', 'query', '-R', t.name, '-f', fmt, CLINVAR]):
            c, p, r, a, exac, tgp, esp, conf, gi = ln.split('\t')
            if (c, int(p), r, a) in want:
                af = {'exac': _float(exac), 'tgp': _float(tgp), 'esp': _float(esp)}
                af['max'] = max((x for x in af.values() if x is not None), default=None)
                out[(c, int(p), r, a)] = {'af': af, 'conf': conf, 'genes': [x.split(':')[0] for x in gi.split('|')]}
    finally:
        os.unlink(t.name)
    return out


def classify(gene: dict[str, Any], calls: list[dict[str, Any]], exceptions: Container[core.Site] = frozenset()
             ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Gate one SF gene's ClinVar calls and apply its SF rule -> (findings, possible, advanced)."""
    tiers, gated, adv = {}, [], []
    for v in calls:
        tier, why, flags = gate(v, gene, exceptions)
        if tier:
            tiers[key(v)] = tier, flags
            gated.append(v)
        else:
            adv.append(_advanced(v, gene, why))
    units, excluded = apply_rule(gene, gated)
    adv += [_advanced(v, gene, why) for v, why in excluded]
    res = [result(gene, u, tiers) for u in units]
    return [r for r in res if r['tier'] == 'finding'], [r for r in res if r['tier'] == 'possible'], adv


def gate(v: dict[str, Any], gene: dict[str, Any],
         exceptions: Container[core.Site]) -> tuple[str | None, str | None, list[str]]:
    """Consumer tier of one call after evidence, label and frequency checks -> (tier|None, reason, flags)."""
    c, af, flags = v['clinvar'], (v.get('af') or {}).get('max'), []
    if not c['plp']:
        return None, 'conflicting ClinVar classifications (at least one pathogenic submission)', flags
    if not c['stars']:
        return None, 'ClinVar pathogenic without assertion criteria (0 stars)', flags
    # ponytail: ClinVar's legacy global ExAC/1000G/ESP frequencies; upgrade: gnomAD v4.1 grpmax FAF for SF genes
    if af is not None and af > 0.05 and key(v) not in exceptions:
        return None, f'population frequency {af:.1%} is above 5% (ACMG/AMP BA1): too common to cause a rare disease', flags
    tier = variants.tier(v)
    if c['low_penetrance'] and gene['rule'] != 'hfe_c282y_hom':
        tier = 'possible'
        flags.append('ClinVar lists this variant as pathogenic with low penetrance')
    if af is not None and af > 0.01 and gene['inheritance'] != 'AR':
        tier = 'possible'
        flags.append(f'population frequency {af:.1%} is unexpectedly high for a dominant, highly penetrant condition '
                     '(possibly low penetrance or misclassified)')
    if by_condition(gene, v) and vague(v):
        tier = 'possible'
        flags.append(f"ClinVar names no specific disease for this variant ({EXCLUDED[gene['rule']]}), so whether it "
                     'counts needs professional review')
    return tier, None, flags


def truncating(v: dict[str, Any]) -> bool:
    return any(t in (v['consequence'] or '') for t in TRUNCATING)


def by_condition(gene: dict[str, Any], v: dict[str, Any]) -> bool:
    """True when the gene's SF rule turns on the disease ClinVar names (RYR1: malignant hyperthermia; LMNA missense:
    cardiac disease, as SF v3.3 footnote e excludes only missense variants never linked to it)."""
    return gene['rule'] == 'ryr1_mh_only' or (gene['rule'] == 'lmna_cardiac' and 'missense' in (v['consequence'] or ''))


def vague(v: dict[str, Any]) -> bool:
    """ClinVar names no specific disease (only e.g. 'not provided' or 'RYR1-related disorder')."""
    return all(VAGUE.fullmatch(c.strip()) for c in v['clinvar']['conditions'].split(';') if c.strip())


def apply_rule(gene: dict[str, Any], calls: list[dict[str, Any]]
               ) -> tuple[list[list[dict[str, Any]]], list[tuple[dict[str, Any], str | None]]]:
    """The gene's SF reporting rule -> (units, excluded): a unit is the call(s) making one reportable result,
    excluded holds (call, reason)."""
    rule = gene['rule']
    # ponytail: TTN without the high-PSI exon filter, LMNA cardiac evidence and RYR1 MH association from ClinVar
    # condition names (vague names pass as 'possible'); upgrade: ClinGen gene-specific guidance tables
    test = {'any_plp': lambda v: True, 'any_zygosity': lambda v: True, 'ttn_truncating': truncating,
            'hfe_c282y_hom': lambda v: key(v) == key(gene['variant']) and v['zygosity'] == 'hom',
            'ryr1_mh_only': lambda v: vague(v) or bool(MH.search(v['clinvar']['conditions'])),
            'lmna_cardiac': lambda v: not by_condition(gene, v) or vague(v) or
            bool(CARDIAC.search(v['clinvar']['conditions']))}.get(rule)
    if test:
        return [[v] for v in calls if test(v)], [(v, EXCLUDED.get(rule)) for v in calls if not test(v)]
    # biallelic (AR) and abcd1 (XL): homozygous/hemizygous, or two different heterozygous variants not in cis
    units = [[v] for v in calls if v['zygosity'] != 'het']
    het = [v for v in calls if v['zygosity'] == 'het']
    if len(het) > 1 and phase(het) != 'cis':
        return units + [het], []
    why = ('both variants are on the same chromosome copy (cis), so this is carrier status' if len(het) > 1 else
           'single heterozygous variant (carrier): ' + ('not reported for ABCD1 under SF v3.3' if rule == 'abcd1'
                                                         else 'the condition needs two'))
    return units, [(v, why) for v in het]


def phase(calls: list[dict[str, Any]]) -> str:
    """cis/trans from the parental origin of a trio child's heterozygous variants, else unknown."""
    # ponytail: parents are not phased from their children's transmissions; upgrade: transmission-based phasing
    o = {v.get('origin') for v in calls}
    if o <= {'paternal', 'maternal'}:
        return 'trans' if len(o) == 2 else 'cis'
    return 'unknown'


def result(gene: dict[str, Any], calls: list[dict[str, Any]],
           tiers: dict[core.Site, tuple[str, list[str]]]) -> dict[str, Any]:
    """One reportable gene-level result from the call(s) that make it."""
    tier = 'finding' if all(tiers[key(v)][0] == 'finding' for v in calls) else 'possible'
    flags = [f for v in calls for f in tiers[key(v)][1]]
    ph = phase(calls) if len(calls) > 1 else None
    if ph == 'unknown':
        flags.append('two variants of unknown phase: if both sit on the same chromosome copy this is only carrier '
                     "status; testing both parents resolves it")
    conf = max((v['confidence'] for v in calls), key=LEVELS.index)
    if conf == 'low':
        flags.append('low-confidence call (see variant flags): it may be a sequencing artefact')
    basis = '; '.join(f"ClinVar {v['clinvar']['sig']} ({v['clinvar']['review']}; {v['clinvar']['stars']} stars)"
                      for v in calls)
    return {'gene': gene['symbol'], 'condition': gene['condition'], 'category': gene['category'],
            'inheritance': gene['inheritance'], 'rule': gene['rule'], 'sensitive': gene['sensitive'], 'tier': tier,
            'evidence': GRADE[min(v['clinvar']['stars'] for v in calls)], 'evidence_basis': basis,
            'zygosity': calls[0]['zygosity'] if len(calls) == 1 else 'compound het', 'phase': ph,
            'variants': calls, 'confidence': conf, 'flags': flags, 'action': ACTION[tier], 'note': gene.get('note')}


def _advanced(v: dict[str, Any], gene: dict[str, Any], reason: str | None) -> dict[str, Any]:
    return v | {'sf_gene': gene['symbol'], 'category': gene['category'], 'sensitive': gene['sensitive'], 'reason': reason}


def _trio(g: core.Genome) -> tuple[core.Genome, core.Genome] | None:
    """(father, mother) Genomes when g is the child of a trio found by the family analysis."""
    p = core.DATA / 'family' / 'family.json'
    if p.exists():
        for t in json.loads(p.read_text()).get('trios', []):
            if t['child'] == g.id and all((core.GENOMES / x / 'meta.json').exists() for x in (t['father'], t['mother'])):
                return core.Genome(t['father']), core.Genome(t['mother'])
    return None


def family_check(g: core.Genome, vs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """For a trio child: annotate each variant's parental origin (in place) and summarise the exceptions."""
    trio = _trio(g)
    if not trio:
        return None
    f, m = trio
    gf, gm = f.genotypes([key(v) for v in vs], MIN_DP), m.genotypes([key(v) for v in vs], MIN_DP)
    for v in vs:
        v['origin'] = origin(v, gf[key(v)], gm[key(v)])
    pick = lambda o: [{k: v.get(k) for k in ('chrom', 'pos', 'ref', 'alt', 'gene', 'zygosity', 'confidence', 'flags',
                                             'sensitive')} for v in vs if v['origin'] == o]
    return {'father': f.id, 'mother': m.id, 'checked': len(vs), 'inherited': sum(v['origin'] in INHERITED for v in vs),
            'not_explained': pick('not explained by parents'), 'not_assessed': pick('parents not assessed'),
            'note': 'A variant not seen in either parent is most likely a genotyping error (in the child or a parent); '
                    'a true new (de novo) variant is rare. Either way it needs laboratory confirmation.'}


def passed_ref(c: Mapping[str, Any]) -> bool:
    """A reference call that passed the provider's filters (a FAIL/LowQUAL 0/0 record can hide alt reads)."""
    return c['state'] == 'ref' and c.get('filter') == 'PASS'


def origin(v: dict[str, Any], f: Mapping[str, Any], m: Mapping[str, Any]) -> str:
    """Parental origin of a child's allele (v) from the father's and mother's calls at the same site."""
    has, ref, zyg = (lambda c: c['state'] == 'alt'), passed_ref, v['zygosity']
    if zyg == 'hemi':  # a son's X and everyone's mitochondria come from the mother, a Y from the father
        side, p = ('paternal', f) if v['chrom'] == 'Y' else ('maternal', m)
        return side if has(p) else 'not explained by parents' if ref(p) else 'parents not assessed'
    if zyg == 'hom':
        return ('both parents' if has(f) and has(m) else 'not explained by parents' if ref(f) or ref(m)
                else 'parents not assessed')
    if has(f) and has(m):
        return 'either parent'
    if has(f) or has(m):
        return ('paternal' if has(f) else 'maternal') if ref(m if has(f) else f) else 'seen in a parent'
    return 'not explained by parents' if ref(f) and ref(m) else 'parents not assessed'


def coverage(g: core.Genome, genes: dict[str, dict[str, Any]],
             results: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per SF gene: confidently called coding fraction, paralogous fraction, and known P/LP sites without a call."""
    cov = variants.cds_coverage(g, list(genes))
    q = (f"SELECT gene, chrom, pos, ref, alt FROM clinvar WHERE gene IN ({','.join('?' * len(genes))}) AND stars >= 1 "
         "AND alt != '.' AND (sig LIKE 'Pathogenic%' OR sig LIKE 'Likely_pathogenic%')")
    sites = {}
    for r in kb.connect().execute(q, list(genes)):
        sites.setdefault(r['gene'], []).append((r['chrom'], r['pos'], r['ref'], r['alt']))
    gt = g.genotypes([s for ss in sites.values() for s in ss], MIN_DP)
    best = {}
    for u in results:
        best[u['gene']] = 'finding' if 'finding' in (u['tier'], best.get(u['gene'])) else u['tier']
    # a site is settled by the allele itself (low quality is flagged on the finding) or a passing ref/other-allele call
    settled = lambda c: c['state'] == 'alt' or (c['state'] in ('ref', 'other') and c.get('filter') == 'PASS')
    for sym, c in cov.items():
        n, cf, pf = len(sites.get(sym, ())), c['certified_fraction'] or 0, c['paralog_fraction'] or 0
        miss = sum(not settled(gt[s]) for s in sites.get(sym, ()))
        reasons = []
        if cf < 0.95:
            reasons.append(f'only {cf:.0%} of the coding sequence was confidently called')
        if pf >= 0.1:
            reasons.append(f'{pf:.0%} of the coding sequence lies in paralogous or low-mappability DNA, '
                           'where short reads can be misplaced')
        if miss > 0.05 * n:
            reasons.append(f'{miss} of {n} known pathogenic sites could not be assessed')
        c.update(category=genes[sym]['category'], sensitive=genes[sym]['sensitive'], plp_sites=n,
                 plp_sites_not_assessed=miss, reasons=reasons,
                 status=best.get(sym) or ('partially assessed' if reasons else 'not found'))
    return cov


def risk_alleles(g: core.Genome) -> list[dict[str, Any]]:
    """Curated risk-allele genotypes with absolute-risk wording (opt-in)."""
    gt = g.genotypes([key(s) for p in panels() for s in p['sites']], MIN_DP)
    out = []
    for p in panels():
        calls = [gt[key(s)] for s in p['sites']]
        # no call, another allele or a failed reference record at a site leaves the genotype open
        nocall = not all(c['state'] == 'alt' or passed_ref(c) for c in calls)
        gtype = None if nocall else genotype(p, cast(list[int], [c['dosage'] for c in calls]))  # all sites called
        r = p['results'].get(gtype) or {'result': 'not assessed', 'absolute_risk': None, 'action': None, 'headline':
                                        'Not assessed: ' + ('no confident call (or an unexpected allele) at one of the '
                                                            'positions.' if nocall else 'an unexpected allele '
                                                            'combination; a clinical test can clarify it.')}
        conf = ('low' if any(c['state'] == 'alt' and c.get('filter') != 'PASS' for c in calls) else
                'medium' if any((c.get('dp') or 0) < 15 for c in calls) else 'high')
        sites = [{k: s[k] for k in ('rsid', 'chrom', 'pos', 'ref', 'alt', 'label')} |
                 {k: c.get(k) for k in ('state', 'dosage', 'dp', 'filter')} for s, c in zip(p['sites'], calls)]
        out.append({'id': p['id'], 'name': p['name'], 'gene': p['gene'], 'sensitive': p['sensitive'], 'genotype': gtype,
                    'result': r['result'], 'headline': r['headline'], 'absolute_risk': r['absolute_risk'],
                    'action': r.get('action', p['action']), 'evidence': p['evidence'], 'confidence': conf,
                    'sites': sites, 'limitations': p['limitations'], 'sources': p['sources']})
    return out


def genotype(panel: dict[str, Any], dosages: Sequence[int]) -> str | None:
    """Result key of a panel from the alt-allele dosages at its sites (None if impossible)."""
    if panel['model'] == 'count':
        return '2+' if sum(dosages) > 1 else str(sum(dosages))
    if panel['model'] == 'apoe':  # rs429358-C marks e4, rs7412-T marks e2, e3 carries neither
        return {(0, 0): 'e3/e3', (0, 1): 'e2/e3', (0, 2): 'e2/e2', (1, 0): 'e3/e4', (1, 1): 'e2/e4',
                (2, 0): 'e4/e4'}.get(tuple(dosages), 'rare')
    alleles = [s['label'] for s, d in zip(panel['sites'], dosages) for _ in range(d)]
    return '/'.join(alleles + ['normal'] * (2 - len(alleles))) if len(alleles) <= 2 else None


def summary(items: list[dict[str, Any]], possible: list[dict[str, Any]], cov: dict[str, dict[str, Any]],
            sensitive: bool) -> str:
    """Plain-language counts for the SF genes inside (sensitive=True) or outside the opt-in sensitive categories. The
    default (sensitive=False) never depends on a sensitive gene, so it is safe to show before opt-in."""
    k = sum(x['sensitive'] == sensitive for x in sf()['genes'])
    where = (f'the {k} opt-in ACMG SF v3.3 genes (hereditary cancer and other sensitive conditions)' if sensitive else
             f'the {k} ACMG SF v3.3 genes outside the opt-in categories')
    n, p = (sum(u['sensitive'] == sensitive for u in x) for x in (items, possible))
    out = (f"{n} medically actionable finding{'s' * (n != 1)} in {where}: confirm in a clinical laboratory before acting."
           if n else f'No medically actionable variant was found in the assessed parts of {where}.')
    if p:
        out += f" {p} possible finding{'s' * (p != 1)} need{'s' * (p == 1)} review by a genetics professional."
    partial = sum(bool(c['reasons']) for c in cov.values() if c['sensitive'] == sensitive)
    if partial:
        out += f' {partial} of these genes could only be partially assessed.'
    if not sensitive:
        out += (' Hereditary cancer and the other opt-in categories are reported separately for those who choose to see '
                'them. About 2-3% of people have a finding somewhere in the 84 genes.')
    return out


def limitations(cov: dict[str, dict[str, Any]]) -> list[str]:
    partial = sorted(s for s, c in cov.items() if c['reasons'])  # by coverage alone, so it reveals no finding
    para = sorted(s for s, c in cov.items() if (c['paralog_fraction'] or 0) >= 0.1)
    return [
        'Only variants already classified pathogenic or likely pathogenic in ClinVar are reported; new or unclassified '
        'variants are not interpreted, so a negative result does not rule out a condition and family history still matters.',
        'Large deletions, duplications and other structural variants (the Manta and Canvas calls) are not assessed here; '
        'they cause a meaningful share of cases in genes such as BRCA1, MSH2, PMS2 and LDLR.',
        'Repeat expansions cannot be detected from these files.',
        'Mosaic variants can be missed, and variants present only in blood cells (clonal hematopoiesis, e.g. in TP53) '
        'can look inherited.',
        f"Genes with paralogs or pseudogenes ({', '.join(para) or 'none'}) are only partly reliable with short reads: "
        'variants there can be missed or false.',
        f"Partially assessed genes ({', '.join(partial) or 'none'}): a negative result there is not reassuring.",
        'Every finding needs confirmation by an accredited clinical laboratory before any medical decision; in one study '
        '40% of variants from consumer raw data failed clinical confirmation (Tandy-Connor 2018).',
        "Frequency checks use ClinVar's legacy ExAC, 1000 Genomes and ESP frequencies, where Middle Eastern populations "
        'are under-represented, so founder variants can look rare or common.',
        'Some SF rules are approximated: the TTN exon-usage restriction is not applied, and LMNA cardiac evidence and '
        'RYR1 malignant hyperthermia association are judged from ClinVar condition names (when ClinVar names no '
        'specific disease, the variant is listed as a possible finding for professional review).',
        'ClinVar variants written as a multi-base substitution (delins) can be missed, because matching is exact and '
        'the caller reports the parts of such a change separately.',
        'Two variants in one recessive gene are phased only for children with both parents sequenced.',
        'ClinVar classifications change over time; this report reflects the ClinVar release listed in the sources.',
        'The ACMG SF list is a minimum list designed for clinical sequencing and is not validated for screening '
        'healthy people.']


@functools.cache
def clinvar_version() -> str | None:
    if not CLINVAR.exists():
        return None
    m = re.search(r'^##fileDate=(\S+)', core.run(['bcftools', 'view', '-h', CLINVAR]), re.M)
    return m and m.group(1)


def sources() -> list[dict[str, Any]]:
    d = sf()
    return [{'name': 'ACMG SF v3.3 (Lee et al., Genet Med 2025)', 'version': '3.3', 'url': d['url']},
            {'name': 'ClinVar', 'version': clinvar_version(), 'url': 'https://www.ncbi.nlm.nih.gov/clinvar/'},
            {'name': 'ClinGen ACMG SF gene curations', 'url': 'https://search.clinicalgenome.org/kb/genes/acmgsf'},
            {'name': 'ClinGen BA1 exception list', 'url': d['ba1_exceptions']['source']},
            {'name': 'ClinGen low-penetrance and risk-allele guidance (Schmidt et al., Genet Med 2024)',
             'url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC10939896/'},
            {'name': 'GIAB genome stratifications v3.6', 'version': '3.6', 'url': kb.GIAB},
            {'name': 'Ensembl gene models (MANE Select)', 'version': '116', 'url': kb.GFF_URL},
            {'name': 'Tandy-Connor et al., false positives in consumer raw data, Genet Med 2018',
             'url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC6301953/'}]


def check_curated() -> int:
    """Every curated allele's REF must match GRCh38; returns the number checked."""
    sites = ([s for p in panels() for s in p['sites']] + sf()['ba1_exceptions']['variants'] +
             [x['variant'] for x in sf()['genes'] if 'variant' in x])
    bad = [s for s in sites if core.refseq(s['chrom'], s['pos'], s['pos'] + len(s['ref']) - 1) != s['ref']]
    assert not bad, f'curated REF does not match the reference: {bad}'
    return len(sites)


def kb_step(db: sqlite3.Connection) -> None:
    """health_sf: the ACMG SF v3.3 genes (for gene cards and search); also validates the curated data."""
    genes = sf()['genes']
    have = {r[0] for r in db.execute(f"SELECT symbol FROM genes WHERE symbol IN ({','.join('?' * len(genes))})",
                                     [x['symbol'] for x in genes])}
    missing = [x['symbol'] for x in genes if x['symbol'] not in have]
    assert len(genes) == 84 and not missing, f'SF genes missing from the kb genes table: {missing}'
    check_curated()
    db.executescript('''
      DROP TABLE IF EXISTS health_sf;
      CREATE TABLE health_sf(symbol TEXT PRIMARY KEY, condition TEXT, category TEXT, inheritance TEXT, rule TEXT,
                             sensitive INT, mim TEXT, note TEXT);''')
    db.executemany('INSERT INTO health_sf VALUES (?,?,?,?,?,?,?,?)',
                   [(x['symbol'], x['condition'], x['category'], x['inheritance'], x['rule'], int(x['sensitive']),
                     x['mim'], x.get('note')) for x in genes])


def _float(x: str) -> float | None:
    try:
        return float(x)
    except ValueError:
        return None


def _selfcheck() -> Never:
    """python3 -m mendel.health: synthetic rule cases plus sanity checks on the imported genomes."""
    G = {x['symbol']: x for x in sf()['genes']}
    c282y = key(G['HFE']['variant'])

    def v(pos: int = 100, zyg: str = 'het', stars: int = 2, csq: str = 'stop_gained', cond: str = 'disease',
          af: float | None = None, origin: str | None = None, lp: bool = False, plp: bool = True,
          site: core.Site | None = None) -> dict[str, Any]:
        chrom, p, r, a = site or ('1', pos, 'C', 'T')
        return {'chrom': chrom, 'pos': p, 'ref': r, 'alt': a, 'gene': None, 'zygosity': zyg, 'consequence': csq,
                'af': {'max': af}, 'confidence': 'high', 'flags': [], **({'origin': origin} if origin else {}),
                'clinvar': {'sig': 'Pathogenic', 'review': 'test', 'stars': stars, 'conditions': cond, 'plp': plp,
                            'conflicting': not plp, 'low_penetrance': lp, 'risk_factor': False}}

    def n(sym: str, *calls: dict[str, Any], exc: Container[core.Site] = frozenset()) -> tuple[int, ...]:
        return tuple(len(x) for x in classify(G[sym], list(calls), exc))

    def dominant() -> None:
        assert n('BRCA2', v()) == (1, 0, 0) and n('BRCA2', v(stars=1)) == (0, 1, 0)
        assert n('BRCA2', v(stars=0)) == (0, 0, 1) and n('BRCA2', v(plp=False)) == (0, 0, 1)
        assert n('TP53', v(lp=True)) == (0, 1, 0), 'low penetrance -> possible'

    def recessive() -> None:
        assert n('MUTYH', v()) == (0, 0, 1), 'single het is a carrier'
        assert n('MUTYH', v(zyg='hom')) == (1, 0, 0)
        assert n('MUTYH', v(1, origin='paternal'), v(2, origin='maternal')) == (1, 0, 0), 'trans'
        assert n('MUTYH', v(1, origin='paternal'), v(2, origin='paternal')) == (0, 0, 2), 'cis'
        f, _, _ = classify(G['MUTYH'], [v(1), v(2)])
        assert f and f[0]['phase'] == 'unknown' and any('phase' in x for x in f[0]['flags'])

    def gene_rules() -> None:
        assert n('HFE', v(zyg='hom', site=c282y)) == (1, 0, 0)
        assert n('HFE', v(site=c282y)) == (0, 0, 1) and n('HFE', v(zyg='hom')) == (0, 0, 1)
        assert n('TTN', v(csq='frameshift')) == (1, 0, 0) and n('TTN', v(csq='missense')) == (0, 0, 1)
        assert n('RYR1', v(cond='Malignant hyperthermia, susceptibility to, 1')) == (1, 0, 0)
        assert n('RYR1', v(csq='missense', cond='Central core disease')) == (0, 0, 1)
        assert n('LMNA', v(csq='missense', cond='Dilated cardiomyopathy 1A')) == (1, 0, 0)
        assert n('LMNA', v(csq='missense', cond='Familial partial lipodystrophy 2')) == (0, 0, 1)
        # SF v3.3 footnote e restricts only LMNA missense; ClinVar condition names that settle nothing -> review
        assert n('LMNA', v(csq='inframe_deletion', cond='Familial partial lipodystrophy 2')) == (1, 0, 0)
        assert n('LMNA', v(csq='missense', cond='not provided')) == (0, 1, 0)
        assert n('LMNA', v(csq='stop_gained', cond='not provided')) == (1, 0, 0)
        assert n('RYR1', v(csq='missense', cond='RYR1-related disorder; not provided')) == (0, 1, 0)
        assert n('RYR1', v(csq='missense', cond='halothane response - Toxicity')) == (1, 0, 0)
        # the real ClinVar record of HFE C282Y (pathogenic with low penetrance, risk factor) through the HFE rule
        fmt = '%REF\t%ALT\t%INFO/CLNSIG\t%INFO/CLNREVSTAT\t%INFO/CLNDN\t%INFO/CLNVID\n'
        rec = next(ln.split('\t') for ln in core.run(['bcftools', 'query', '-r', f'{c282y[0]}:{c282y[1]}', '-f', fmt,
                                                      CLINVAR]).splitlines() if ln.split('\t')[:2] == list(c282y[2:]))
        cv = variants.clinvar(dict.fromkeys(variants.FIELDS, '.') | dict(zip(('clnsig', 'clnrevstat', 'clndn', 'clnvid'),
                                                                               rec[2:])))
        assert cv  # the C282Y record has a CLNSIG
        assert n('HFE', v(zyg='hom', site=c282y) | {'clinvar': cv}) == (1, 0, 0), cv['sig']
        assert n('HFE', v(site=c282y) | {'clinvar': cv}) == (0, 0, 1)

    def x_linked() -> None:
        assert n('ABCD1', v(zyg='hemi')) == (1, 0, 0) and n('ABCD1', v()) == (0, 0, 1)
        assert n('ABCD1', v(1, origin='paternal'), v(2, origin='maternal')) == (1, 0, 0)
        assert n('GLA', v()) == (1, 0, 0) and n('OTC', v(zyg='hemi')) == (1, 0, 0)
        x, y, mt = (cast(dict[str, Any], v(zyg='hemi', site=(c, 100, 'C', 'T')) | {'ad': ad}) for c, ad in
                    (('X', [9, 4]), ('X', [0, 12]), ('MT', [9, 4])))  # still variants, not dict[str, Any | list[int]]
        for z in (x, y, mt):
            mixed(z)
        assert x['confidence'] == 'low' and 'mixed reads' in x['flags'][-1], 'male X call with many ref reads'
        assert y['confidence'] == mt['confidence'] == 'high', 'clean hemizygous call; heteroplasmy is not flagged'

    def frequency() -> None:
        assert n('BRCA2', v(af=0.08)) == (0, 0, 1), 'BA1 demotes'
        assert n('HFE', v(zyg='hom', site=c282y, af=0.08), exc={c282y}) == (1, 0, 0), 'BA1 exception'
        assert n('BRCA2', v(af=0.02)) == (0, 1, 0), 'dominant gene above 1% -> possible'
        assert n('MUTYH', v(zyg='hom', af=0.02)) == (1, 0, 0), 'no 1% flag for recessive genes'

    def genotypes() -> None:
        apoe, hfe, lpa = (next(p for p in panels() if p['id'] == i) for i in ('apoe', 'hfe', 'lpa'))
        assert [genotype(apoe, d) for d in ((0, 0), (1, 0), (2, 0), (1, 1), (0, 2), (2, 2))] == \
            ['e3/e3', 'e3/e4', 'e4/e4', 'e2/e4', 'e2/e2', 'rare']
        assert [genotype(hfe, d) for d in ((2, 0), (1, 1), (0, 1), (2, 1))] == \
            ['C282Y/C282Y', 'C282Y/H63D', 'H63D/normal', None]
        assert genotype(lpa, (1, 1)) == '2+' and genotype(lpa, (0, 1)) == '1'
        for p in panels():  # every genotype the model can produce has wording
            for d in itertools.product(range(3), repeat=len(p['sites'])):
                k = genotype(p, list(d))
                assert k is None or k in p['results'], (p['id'], d, k)

    def risk_states() -> None:
        site = key(next(p for p in panels() if p['id'] == 'f5_leiden')['sites'][0])

        class Stub:  # a genome whose calls are passing reference calls except at the given sites
            def __init__(self, at: dict[core.Site, dict[str, Any]]) -> None:
                self.at = at

            def genotypes(self, sites: Iterable[core.Site], min_dp: int = 0) -> dict[core.Site, dict[str, Any]]:
                return {s: self.at.get(s, {'state': 'ref', 'dosage': 0, 'dp': 30, 'filter': 'PASS'}) for s in sites}

        res = lambda c: next(r for r in risk_alleles(cast(core.Genome, Stub({site: c})))  # uses only genotypes()
                             if r['id'] == 'f5_leiden')['result']
        assert res({'state': 'alt', 'dosage': 1, 'dp': 30, 'filter': 'PASS'}) == 'identified'
        assert res({'state': 'ref', 'dosage': 0, 'dp': 30, 'filter': 'PASS'}) == 'not identified'
        for c in ({'state': 'ref', 'dosage': 0, 'dp': 30, 'filter': 'FAIL'}, {'state': 'nocall', 'dosage': None},
                  {'state': 'other', 'dosage': 0, 'dp': 30, 'filter': 'PASS'}):
            assert res(c) == 'not assessed', c

    def origins() -> None:
        A, R, F, N = {'state': 'alt'}, {'state': 'ref', 'filter': 'PASS'}, {'state': 'ref', 'filter': 'FAIL'}, \
            {'state': 'nocall'}
        o = lambda zyg, f, m, chrom='1': origin({'zygosity': zyg, 'chrom': chrom}, f, m)
        assert o('het', A, R) == 'paternal' and o('het', R, A) == 'maternal'
        assert o('het', A, A) == 'either parent' and o('het', A, N) == 'seen in a parent'
        assert o('het', R, R) == 'not explained by parents' and o('het', R, N) == 'parents not assessed'
        assert o('het', A, F) == 'seen in a parent' and o('het', F, F) == 'parents not assessed', 'failed ref record'
        assert o('hom', A, A) == 'both parents' and o('hom', A, R) == 'not explained by parents'
        assert o('hemi', R, A, 'X') == 'maternal' and o('hemi', A, R, 'X') == 'not explained by parents'
        assert o('hemi', A, R, 'Y') == 'paternal' and o('hemi', R, A, 'MT') == 'maternal'

    def disclosure() -> None:
        cov = {s: {'sensitive': x['sensitive'], 'status': 'not found', 'reasons': ['paralogs'] * (s == 'PMS2'),
                   'paralog_fraction': 0.8 * (s == 'PMS2')} for s, x in G.items()}
        hit = cov | {'PMS2': cov['PMS2'] | {'status': 'finding'}}  # a finding in a partially assessed opt-in gene
        f, _, _ = classify(G['PMS2'], [v()])
        assert f[0]['sensitive'] and summary(f, [], hit, False) == summary([], [], cov, False), 'opt-in leak'
        assert limitations(hit) == limitations(cov) and summary(f, [], hit, True) != summary([], [], cov, True)

    def no_clinvar() -> None:
        global CLINVAR
        saved, CLINVAR = CLINVAR, Path('/nonexistent/clinvar.norm.vcf.gz')
        clinvar_version.cache_clear()
        try:
            r = run(core.genomes()[0])
        finally:
            CLINVAR = saved
            clinvar_version.cache_clear()
        assert r['summary'].startswith('Not assessed') and not r['items'] and not r['coverage'] and r['risk_alleles']

    def sf_list() -> str:
        assert len(G) == 84
        cats = {c: sum(x['category'] == c for x in G.values()) for c in ('cancer', 'cardiovascular', 'metabolic', 'other')}
        assert cats == {'cancer': 28, 'cardiovascular': 41, 'metabolic': 7, 'other': 8}, cats
        assert set(variants.gene_rows(list(G))) == set(G), 'every SF symbol is a protein-coding gene in kb genes'
        assert {x['rule'] for x in G.values()} <= set(sf()['rules'])
        return 'categories ' + ', '.join(f'{k} {v}' for k, v in cats.items())

    def curated() -> str:
        return f'{check_curated()} curated alleles match GRCh38'

    @functools.cache
    def results() -> dict[str, dict[str, Any]]:
        return {g.id: run(g) for g in core.genomes()}

    def real() -> str:
        res = results()
        assert res, 'no genomes imported'
        for gid, r in res.items():
            assert len(r['coverage']) == 84 and len(r['risk_alleles']) == len(panels()) and r['limitations']
            assert r['summary'] and r['summary_sensitive'] and all('sensitive' in c for c in r['coverage'].values())
            cf = sorted(c['certified_fraction'] or 0 for c in r['coverage'].values())
            assert cf[len(cf) // 2] >= 0.95, (gid, 'median certified fraction', cf[len(cf) // 2])
            for u in r['items'] + r['possible']:
                assert u['variants'] and all(x['clinvar']['plp'] and x['clinvar']['stars'] >= 1 for x in u['variants'])
            assert all(x['sensitive'] for x in r['other_clinvar'])
        return '; '.join(f"{gid}: {len(r['items'])} findings, {len(r['possible'])} possible, {len(r['advanced'])} "
                         f"advanced, {len(r['other_clinvar'])} other ClinVar, "
                         f"{sum(c['status'] == 'partially assessed' for c in r['coverage'].values())} partial genes"
                         for gid, r in res.items())

    def positive_control() -> str:
        """Real ClinVar P/LP calls (outside the SF list) pushed through the rules of a dominant and a recessive gene."""
        calls = [x for r in results().values() for x in r['other_clinvar'] if x['clinvar']['stars'] >= 2 and
                 not x['clinvar']['low_penetrance'] and ((x['af'] or {}).get('max') or 0) <= 0.01]
        assert calls, 'no 2-star ClinVar P/LP call in any genome'
        for x in calls:
            assert n('BRCA2', x) == (1, 0, 0), key(x)
            assert n('MUTYH', x) == ((0, 0, 1) if x['zygosity'] == 'het' else (1, 0, 0)), key(x)
        return f'{len(calls)} calls'

    def end_to_end() -> str:
        """Genes with real ClinVar P/LP calls (outside the SF list) swapped in as dominant SF genes: the whole run()
        must report each one, with a matching coverage status and summary."""
        global sf
        gid, r = next((gid, r) for gid, r in results().items() if r['other_clinvar'])
        syms = {x['gene'] for x in r['other_clinvar'] if x['gene'] and ((x['af'] or {}).get('max') or 0) <= 0.05}
        test = [dict(symbol=s, condition='test', mim='', category='other', inheritance='AD', rule='any_plp',
                     sensitive=False) for s in syms]
        stand_in = dict(sf(), genes=sf()['genes'] + test)
        saved, sf = sf, lambda: stand_in  # ty: ignore[invalid-assignment]  # stand-in for the cached loader
        try:
            t = run(core.Genome(gid))
        finally:
            sf = saved
        own = {u['gene'] for u in r['items'] + r['possible']}  # the genome's own SF results stay reported
        assert {u['gene'] for u in t['items'] + t['possible']} == syms | own
        assert all(t['coverage'][s]['status'] in ('finding', 'possible') for s in syms)
        assert t['summary'].startswith(f"{len(t['items'])} medically" if t['items'] else 'No medically')
        return f"{gid}: {len(t['items'])} findings and {len(t['possible'])} possible from {len(syms)} stand-in genes"

    def family() -> str:
        res, ids = results(), {g.id for g in core.genomes()}
        p = core.DATA / 'family' / 'family.json'
        trios = [t for t in (json.loads(p.read_text())['trios'] if p.exists() else [])
                 if {t['child'], t['father'], t['mother']} <= ids]
        if not trios:
            return 'skipped: no trio among the imported genomes'
        reported = lambda r: ([x for k in ('items', 'possible') for u in r[k] for x in u['variants']] +
                              r['advanced'] + r['other_clinvar'])
        transmits = {0: (0,), 1: (0, 1), 2: (1,)}  # alleles a parent with this dosage can pass on
        notes = []
        for t in trios:
            r, fam = res[t['child']], res[t['child']]['family']
            assert fam and (fam['father'], fam['mother']) == (t['father'], t['mother'])
            assert len(fam['not_explained']) <= max(1, fam['checked'] // 5), fam['not_explained']
            assert not [x for u in r['items'] + r['possible'] for x in u['variants']
                        if x['origin'] == 'not explained by parents' and x['confidence'] == 'high']
            pat, mat = ({key(x) for x in reported(res[p])} for p in (t['father'], t['mother']))
            parent = {'paternal': pat, 'maternal': mat, 'either parent': pat & mat, 'both parents': pat & mat}
            for x in reported(r):  # an inherited variant is also reported for the parent(s) it came from
                assert key(x) in parent.get(x['origin'], {key(x)}), (t['child'], key(x), x['origin'])
            for a in r['risk_alleles']:  # risk-allele dosages must be transmissible
                f, m = (next(b for b in res[p]['risk_alleles'] if b['id'] == a['id']) for p in (t['father'], t['mother']))
                for c, cf, cm in zip(a['sites'], f['sites'], m['sites']):
                    if None not in (c['dosage'], cf['dosage'], cm['dosage']):
                        assert c['dosage'] in {i + j for i in transmits[cf['dosage']] for j in transmits[cm['dosage']]}, \
                            (t['child'], c['rsid'])
            notes.append(f"{t['child']}: {fam['inherited']}/{fam['checked']} inherited, {len(fam['not_explained'])} not "
                         f"explained, {len(fam['not_assessed'])} not assessed")
        return '; '.join(notes)

    tests = [('dominant genes, evidence tiers, low penetrance', dominant), ('recessive genes and cis/trans', recessive),
             ('HFE, TTN, RYR1 and LMNA rules', gene_rules),
             ('X-linked rules (ABCD1, GLA, OTC), mixed male X calls', x_linked),
             ('frequency gate (BA1, exceptions, 1% dominant)', frequency), ('risk-allele genotype keys', genotypes),
             ('risk alleles: open calls are not assessed', risk_states),
             ('parental origin (X, Y, MT, failed reference records)', origins),
             ('summary reveals nothing about opt-in genes', disclosure), ('missing ClinVar annotation', no_clinvar),
             ('ACMG SF v3.3 list', sf_list), ('curated coordinates', curated), ('all imported genomes', real),
             ('real ClinVar calls through the SF rules', positive_control),
             ('end to end with stand-in genes', end_to_end), ('family consistency', family)]
    failed = 0
    for name, fn in tests:
        try:
            note = fn()
            print(f'PASS {name}' + (f' ({note})' if note else ''))
        except Exception as e:  # report every check, not just the first failure
            failed += 1
            print(f'FAIL {name}: {type(e).__name__}: {e}')
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    _selfcheck()
