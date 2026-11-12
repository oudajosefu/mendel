"""Traits: evidence-graded physical, metabolic and 'fun' traits, plus ABO blood group and RhD.

Definitions live in data/traits.json (GRCh38, + strand alleles verified against the reference by the
self-check, gnomAD v4.1 frequencies, sources). Three models:
  count      effect-allele copies summed over a trait's variants -> first outcome with min <= total; undetermined
             when a no-call could change the outcome (lactase: any persistence allele => persistent).
  haplotype  diplotypes from known haplotypes (TAS2R38, FUT2, ABO): trio-phased when both parents are imported
             (couple.phase; a heterozygous site counts as phased only where both parents' calls are certified and
             Mendelian), otherwise enumerated with haplotype priors and reported with their ambiguity.
  rhd        'not assessed' unless sv.vcf.gz / cnv.vcf.gz holds a clean PASS deletion of the whole RHD gene.

Result keys: summary, items, blood_group, advanced, family_check (only with both parents imported), limitations,
sources.
  items[]: key, label, category (appearance|nutrition|metabolism|senses|blood|fitness|other), evidence
    (strong|moderate|weak), assessed (bool), value (str|None), result (plain text), confidence (high|medium|None;
    medium = a call below quality thresholds, a paralogous region or <99% haplotype certainty), basis, diplotype
    (haplotype traits), haplotypes ([{name, note, from}]), probabilities ({value: p}|None), genotypes[], about,
    population, limitations, sources.
  genotypes[]: rsid, gene, name, note (strand / gene-strand naming, when curated), chrom, pos, ref, alt, effect_allele,
    genotype ('A/G', + strand), effect_copies, dosage, call (certified|low quality|other allele|no call),
    other_allele ('REF>ALT' found instead), dp, gq, filter, flags, freq (gnomAD alt AF by group).
  blood_group: {display, evidence, abo: {value, diplotype, basis, confidence, result}, rhd: {value, assessed, result}}.
  advanced: {pigmentation: {label, note, sources, genotypes[]} (41 HIrisPlex-S markers, genotypes only),
    rhd: {sv_records, cds_certified_fraction, paralog_fraction, note}}.
  family_check: {father, mother, sites, inconsistent: [rsid], abo_consistent, abo: 'paternal/maternal alleles'}.

Couple simulator interface: SITES (every trait position) and predict(dosages, sex) -> {key: {label, value,
probabilities}}; pure and genotype-level (no phasing). phase_hint(phases) is called by couple.phase for a trio-less
parent: it phases heterozygous haplotype-trait sites by the most likely diplotype, so simulated gametes carry whole
haplotypes instead of per-site coin flips.
"""
import functools
import json
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, cast

from . import core

SPEC = json.loads((Path(__file__).parent / 'data' / 'traits.json').read_text())
TRAITS = [t for t in SPEC['traits'] if t['model'] in ('count', 'haplotype')]
BY_KEY = {t['key']: t for t in SPEC['traits']}
PANEL = SPEC['panels'][0]
MIN_DP, MIN_GQ = 8, 20  # provider PASS depth for reference blocks; usual genotype-quality floor


def site(v: dict[str, Any]) -> core.Site:
    return (v['chrom'], v['pos'], v['ref'], v['alt'])


SITES = list(dict.fromkeys(site(v) for t in TRAITS for v in t['variants']))


def _ploidy(s: core.Site, sex: str | None) -> int:
    return 1 if s[0] == 'MT' or (s[0] in ('X', 'Y') and sex == 'male' and not core.in_par(s[0], s[1])) else 2


def _can(d: int | None) -> set[int]:
    """Alt alleles (0/1) a diploid parent with alt dosage d can transmit."""
    return {0} if d == 0 else {1} if d == 2 else {0, 1}


def _certified(c: Mapping[str, Any]) -> bool:
    """A confident call: PASS hom-ref block or variant with depth >= MIN_DP (variants also GQ >= MIN_GQ)."""
    return c['state'] in ('ref', 'alt') and c.get('filter') == 'PASS' and (c.get('dp') or 0) >= MIN_DP and (
        c['state'] == 'ref' or c.get('gq') is None or c['gq'] >= MIN_GQ)


def count(t: dict[str, Any], dos: Sequence[int | None], sex: str | None = None) -> dict[str, Any] | None:
    """Outcome of a count trait from alt dosages (None = no call), or None if a no-call could change it."""
    lo = hi = 0
    for v, d in zip(t['variants'], dos):
        n = _ploidy(site(v), sex)
        if d is None:
            hi += n
            continue
        e = d if v['effect'] == v['alt'] else n - d
        lo, hi = lo + e, hi + e
    a, b = (next(o for o in t['outcomes'] if k >= o['min']) for k in (lo, hi))
    return a if a is b else None


def diplotypes(t: dict[str, Any], dos: Sequence[int | None],
               phase: Sequence[tuple[int, ...] | None] | None = None) -> dict[tuple[str, str], float]:
    """{(haplotype on copy 0, on copy 1): probability} consistent with alt dosages (None = no call) and, where
    known, per-site phase (paternal, maternal). Weighted by haplotype priors; empty if nothing fits."""
    return dict(_diplotypes(t['key'], tuple(dos), tuple(phase) if phase else None))


@functools.cache
def _diplotypes(key: str, dos: tuple[int | None, ...],
                phase: tuple[tuple[int, ...] | None, ...] | None) -> tuple[tuple[tuple[str, str], float], ...]:
    out = {}
    for a, ha in BY_KEY[key]['haplotypes'].items():
        for b, hb in BY_KEY[key]['haplotypes'].items():
            if all((d is None or x + y == d) and (not phase or phase[i] is None or (x, y) == phase[i])
                   for i, (x, y, d) in enumerate(zip(ha['alleles'], hb['alleles'], dos))):
                out[(a, b)] = ha['prior'] * hb['prior']
    s = sum(out.values())
    return tuple((k, w / s) for k, w in out.items()) if s else ()


def phenotypes(t: dict[str, Any], dips: dict[tuple[str, str], float]) -> dict[str | None, float]:
    """{value: probability} over diplotypes; None collects pairs without a known phenotype."""
    probs = {}
    for (a, b), w in dips.items():
        v = t['pairs'].get('+'.join(sorted((t['haplotypes'][a]['class'], t['haplotypes'][b]['class']))))
        probs[v] = probs.get(v, 0) + w
    return probs


def predict(dosages: Mapping[core.Site, int | None], sex: str | None = None) -> dict[str, dict[str, Any]]:
    """Genotype-level trait values for one (simulated) person. dosages: {site: alt copies or None}. No I/O."""
    out = {}
    for t in TRAITS:
        dos = [dosages.get(site(v)) for v in t['variants']]
        if t['model'] == 'count':
            o = count(t, dos, sex)
            out[t['key']] = {'label': t['label'], 'value': o and o['value'], 'probabilities': None}
            continue
        probs = phenotypes(t, diplotypes(t, dos)) if any(d is not None for d in dos) else {}
        known = {k: round(p, 4) for k, p in probs.items() if k is not None and p >= 0.001}
        top = max(known, key=known.__getitem__) if known else None
        out[t['key']] = {'label': t['label'], 'value': top if top and known[top] >= 0.95 else None, 'probabilities':
                         known if known and (len(known) > 1 or known[cast(str, top)] < 0.9999) else None}
    return out


def phase_hint(phases: Mapping[core.Site, tuple[int, int] | Literal['het'] | None]) -> dict[core.Site, tuple[int, int]]:
    """For couple.phase on a parent without a trio: {site: (copy 0, copy 1)} for haplotype-trait sites it left
    'het', taken from the most likely diplotype, so simulated gametes carry whole haplotypes (PAV, B, ...).
    phases: {site: (a0, a1) | 'het' | None (no call or site not requested)}; never raises on partial input."""
    # ponytail: one fixed (most likely) diplotype per parent; a parent with genuinely ambiguous phase would need a
    # per-child draw in couple.simulate.
    out = {}
    for t in TRAITS:
        if t['model'] != 'haplotype':
            continue
        ss = [site(v) for v in t['variants']]
        got = [phases.get(s) for s in ss]
        if 'het' not in got:
            continue
        dips = diplotypes(t, [None if p is None else 1 if p == 'het' else sum(p) for p in got],
                          [None if p is None or p == 'het' else tuple(p) for p in got])
        if dips:
            a, b = max(dips, key=dips.__getitem__)
            out.update({s: (x, y) for s, p, x, y in zip(ss, got, t['haplotypes'][a]['alleles'],
                                                        t['haplotypes'][b]['alleles']) if p == 'het'})
    return out


# ------------------------------------------------------------------ one genome

def run(g: core.Genome, family: bool = True) -> dict[str, Any]:
    """family=False: the result without the parents' genomes (no phasing by transmission, no family check)."""
    sites = list(dict.fromkeys(SITES + [site(v) for v in PANEL['variants']]))
    calls = g.genotypes(sites)
    trio = _trio(g) if family else None
    pcalls = [core.Genome(p).genotypes(SITES) for p in trio] if trio else None
    phase = _phase(g, pcalls) if pcalls else None
    items = [_item(t, g, calls, phase) for t in SPEC['traits']]
    by = {i['key']: i for i in items}
    abo, rhd = by['abo'], by['rhd']
    blood = {'display': f"{abo['value'] or 'not determined'} (RhD {rhd['value'] or 'not assessed'})",
             'evidence': abo['evidence'],
             'abo': {k: abo.get(k) for k in ('value', 'diplotype', 'basis', 'confidence', 'result')},
             'rhd': {k: rhd.get(k) for k in ('value', 'assessed', 'result')}}
    strong = [i['value'] for i in items if i['evidence'] == 'strong' and i['value'] and i['key'] not in ('abo', 'rhd')]
    weak = sum(i['evidence'] == 'weak' for i in items)
    called = {(x['chrom'], x['pos']): x for i in items for x in i.get('genotypes', [])}
    cert = sum(x['call'] == 'certified' for x in called.values())
    phased = ', phased with both parents' if abo['basis'].startswith('phased') else ''
    out = {
        'summary': f"Blood group {abo['value'] or 'not determined'} (inferred from DNA{phased}); "
                   f"RhD {rhd['value'] or 'not assessed'}. "
                   f"Strong-evidence results: {', '.join(strong)}; plus {weak} weak 'for fun' associations "
                   f"({cert} of {len(called)} trait positions confidently called).",
        'items': items, 'blood_group': blood,
        'advanced': {'pigmentation': {'label': PANEL['label'], 'note': PANEL['note'], 'sources': PANEL['sources'],
                                      'genotypes': [_genotype(v, calls[site(v)]) for v in PANEL['variants']]},
                     'rhd': rhd.pop('advanced', None)},
        'limitations': [
            'Trait results describe tendencies: most traits also depend on other genes, environment and chance.',
            'Only the listed variants are read; other variants in these genes are not interpreted here (the health '
            'and carrier reports cover disease variants).',
            'Blood group is inferred from DNA and must never be used for transfusion; RhD is reported only when a '
            'whole-gene RHD deletion is called, and other blood-group systems are not assessed.',
            'Population frequencies come from gnomAD v4.1, whose Middle Eastern group is small (about 150 genomes '
            'and 3,000 exomes) and does not represent every Levantine community.',
            'A "low quality" call (low depth, failed filter) can be wrong; results built on one are marked medium '
            'confidence.'],
        'sources': [{'name': 'gnomAD v4.1 (allele frequencies, CC0)', 'url': SPEC['frequencies']['url']},
                    {'name': 'Ensembl GRCh38 variant coordinates', 'url': 'https://www.ensembl.org/Homo_sapiens/'},
                    {'name': 'NHGRI-EBI GWAS Catalog (effect-allele cross-check)',
                     'url': 'https://www.ebi.ac.uk/gwas/'}],
    }
    if trio and pcalls:
        out['family_check'] = family_check(calls, phase, trio, pcalls)
    return out


def _trio(g: core.Genome) -> tuple[str, str] | None:
    """(father id, mother id) when both of g's parents are imported, else None."""
    from . import couple
    trio = couple.trio_of(g.id)
    return trio if trio and all((core.GENOMES / p / 'meta.json').exists() for p in trio) else None


def _phase(g: core.Genome, pc: list[dict[core.Site, core.Call]]) -> dict[core.Site, tuple[int, int] | None]:
    """{site: (paternal, maternal) alt alleles or None} for haplotype-trait sites; pc = both parents' calls."""
    from . import couple
    sites = [site(v) for t in TRAITS if t['model'] == 'haplotype' for v in t['variants']]
    return _trusted(couple.phase(g, sites), pc)


def _trusted(ph: Mapping[core.Site, tuple[int, int] | Literal['het'] | None],
             pc: Sequence[Mapping[core.Site, core.Call]]) -> dict[core.Site, tuple[int, int] | None]:
    """Keep couple.phase's (paternal, maternal) alleles at a heterozygous site only if both parents' calls there are
    certified and could have transmitted them; anything else (a low-quality or Mendelian-inconsistent parental call,
    both parents heterozygous, a no-call) counts as unphased (None)."""
    return {s: p if isinstance(p, tuple) and (p[0] == p[1] or all(_certified(c[s]) and x in _can(c[s]['dosage'])
                                                                  for c, x in zip(pc, p))) else None
            for s, p in ph.items()}


def _genotype(v: dict[str, Any], c: Mapping[str, Any]) -> dict[str, Any]:
    """A curated variant as called in this genome, with its certification state."""
    st, d, n = c['state'], c['dosage'], c['ploidy']
    ok, good = st in ('ref', 'alt'), _certified(c)
    tags = core.difficult(v['chrom'], v['pos'], v['pos'] + len(v['ref']) - 1)
    flags = (['paralogous / low-mappability region'] if 'lowmap_segdup' in tags else []) + \
            (['repeat / homopolymer region'] if 'repeat' in tags else [])
    eff = v.get('effect')
    return {**{k: v[k] for k in ('rsid', 'gene', 'name', 'note', 'chrom', 'pos', 'ref', 'alt') if k in v},
            'effect_allele': eff, 'genotype': '/'.join([v['ref']] * (n - d) + [v['alt']] * d) if ok else None,
            'effect_copies': (d if eff == v['alt'] else n - d) if ok and eff else None, 'dosage': d if ok else None,
            'call': 'certified' if good else 'low quality' if ok else 'other allele' if st == 'other' else 'no call',
            'other_allele': c.get('other'), 'dp': c.get('dp'), 'gq': c.get('gq'), 'filter': c.get('filter'),
            'flags': flags, 'freq': v.get('freq')}


def _item(t: dict[str, Any], g: core.Genome, calls: dict[core.Site, core.Call],
          phase: dict[core.Site, tuple[int, int] | None] | None) -> dict[str, Any]:
    out = {k: t[k] for k in ('key', 'label', 'category', 'evidence')}
    extra = {'about': t['about'], 'population': t.get('population'), 'limitations': t.get('limitations', []),
             'sources': t['sources']}
    if t['model'] == 'rhd':
        return {**out, **_rhd(g, t), **extra}
    gts = [_genotype(v, calls[site(v)]) for v in t['variants']]
    # another allele at a curated position: our ALT is surely absent, but the REF copies are unknown
    dos = [x['dosage'] if x['call'] in ('certified', 'low quality') else
           0 if x['call'] == 'other allele' and (t['model'] == 'haplotype' or v['effect'] == v['alt']) else None
           for v, x in zip(t['variants'], gts)]
    missing = [f"{x['rsid']} ({'no call' if x['call'] == 'no call' else 'unexpected allele ' + x['other_allele']})"
               for x, d in zip(gts, dos) if d is None]
    odd = ''.join(f" A different allele from the curated one was found at {x['rsid']} ({x['other_allele']}); its "
                  'effect is not known.' for x, d in zip(gts, dos) if x['call'] == 'other allele' and d is not None)
    shaky = any(x['call'] != 'certified' or 'paralogous / low-mappability region' in x['flags'] for x in gts)
    if t['model'] == 'count':
        o = count(t, dos, g.sex)
        out.update(assessed=o is not None, value=o and o['value'], evidence=(o or {}).get('evidence', t['evidence']),
                   basis='genotype', probabilities=None, confidence=None if not o else 'medium' if shaky else 'high',
                   result=o['text'] + odd if o else f"Not determined: {', '.join(missing)}; without "
                   f"{'it' if len(missing) == 1 else 'them'} the result could go either way.")
    else:
        out.update(_haplotype_item(t, dos, [phase.get(site(v)) for v in t['variants']] if phase else None,
                                   missing, shaky))
        if out['value']:
            out['result'] += odd
    return {**out, 'genotypes': gts, **extra}


def _haplotype_item(t: dict[str, Any], dos: Sequence[int | None], ph: Sequence[tuple[int, int] | None] | None,
                    missing: list[str], shaky: bool) -> dict[str, Any]:
    dips = diplotypes(t, dos, ph)
    het = [i for i, d in enumerate(dos) if d == 1]
    phased = bool(ph) and bool(het) and all(ph[i] is not None for i in het)
    basis = ('phased with both parents' if phased else 'genotype' if len(het) <= 1
             else 'unphased genotype, common haplotypes assumed')
    order = list(t['haplotypes'])
    merged = {}
    for (a, b), w in dips.items():
        k = (a, b) if phased else tuple(sorted((a, b), key=order.index))
        merged[k] = merged.get(k, 0) + w
    probs = {k: round(p, 4) for k, p in phenotypes(t, dips).items() if k is not None}
    top = max(probs, key=probs.__getitem__) if probs else None
    value = top if top and probs[top] >= 0.95 else None
    best = max(merged, key=merged.__getitem__) if merged and value else None
    haps = t['haplotypes']
    names = [{'name': h, 'note': haps[h]['note'], 'from': src} for h, src in
             zip(best or (), ('father', 'mother') if phased else (None, None))]
    unread = f"Not determined: {', '.join(missing)}." if missing else 'Not determined.'
    if not dips:
        text = f"{unread} The variants that were read do not match any known haplotype combination (a rare allele or " \
               'a calling error).'
    elif value is None:
        text = (f"{unread} Filling the gap with population frequencies only: " if missing else
                'Not determined: these genotypes fit more than one combination of the known haplotypes. Weighted by '
                'population haplotype frequencies: ') + \
            ', '.join(f'{k} {p:.0%}' for k, p in sorted(probs.items(), key=lambda kv: -kv[1])) + '.'
    else:
        assert best  # a value comes with its most likely diplotype
        text = next(o['text'] for o in t['outcomes'] if o['value'] == value)
        alleles = ' and '.join(f"{n['name']} ({n['note']})" + (f" from your {n['from']}" if n['from'] else '')
                               for n in names)
        if phased:
            text += f" Phased with your parents' genomes: {alleles}."
        elif len(het) <= 1:
            text += f" Your alleles: {alleles}" + (f' (most likely combination, {merged[best]:.0%}).'
                                                  if merged[best] < 0.99 else '.')
        else:
            why = ("Your parents' genomes could not settle which of these variants sit together on one chromosome"
                   if ph else "Your parents are not in Mendel, so which of these variants sit together on one "
                   "chromosome was not observed")
            how = (f"{'/'.join(best)} is the only combination of the common haplotypes that fits" if len(merged) == 1
                   else f"assuming the common haplotypes, {'/'.join(best)} has probability {merged[best]:.2%}")
            text += f' {why}; {how}.'
        if missing:
            text += f" Not read: {', '.join(missing)}; " + (
                'the result holds either way.' if probs[value] >= 0.9999
                else f'allowing for that, this result is {probs[value]:.1%} likely.')
    conf = (None if value is None else  # a value comes with its most likely diplotype, best
            'medium' if shaky or (not phased and merged[cast(tuple[str, ...], best)] < 0.99) else 'high')
    return {'assessed': value is not None, 'value': value, 'basis': basis, 'result': text, 'confidence': conf,
            'diplotype': '/'.join(best) if best else None, 'haplotypes': names,
            'probabilities': probs if len(probs) > 1 else None}


def _rhd(g: core.Genome, t: dict[str, Any]) -> dict[str, Any]:
    """'not assessed' unless a clean PASS deletion covering >= 80% of RHD is called (SV or CNV)."""
    r = t['region']
    span, region = r['end'] - r['start'] + 1, f"{r['chrom']}:{r['start']}-{r['end']}"
    lost, records = 0, 0
    for path, fmt in ((g.sv, '%POS\t%INFO/END\t%FILTER\t%INFO/SVTYPE\t[%GT]\n'),
                      (g.cnv, '%POS\t%INFO/END\t%FILTER\t%ALT\t[%CN]\n')):
        try:  # other providers' files may lack these tags: then there is simply no evidence
            rows = [ln.split('\t') for ln in core.lines(['bcftools', 'query', '-r', region, '-f', fmt, path])]
        except (RuntimeError, FileNotFoundError):
            continue
        for pos, end, flt, kind, gt in rows:
            records += path == g.sv
            if flt != 'PASS' or end == '.':
                continue
            pos, end = int(pos), int(end)
            cover = min(end, r['end']) - max(pos, r['start']) + 1
            if cover < 0.8 * span or end - pos > 1_000_000:
                continue
            if path == g.sv and kind == 'DEL':
                lost = max(lost, 2 if gt in ('1/1', '1|1') else 1)
            elif path == g.cnv and gt not in ('.', '') and int(gt) < 2:
                lost = max(lost, 2 - int(gt))
    from . import variants
    cov = variants.cds_coverage(g, ['RHD']).get('RHD', {})
    adv = {'sv_records': records, 'cds_certified_fraction': cov.get('certified_fraction'),
           'paralog_fraction': cov.get('paralog_fraction'),
           'note': 'Reads align across most RHD coding bases, but all of RHD is paralogous with RHCE (GIAB), so read '
                   'depth there is not used to call RhD.'}
    if lost == 2:
        return {'assessed': True, 'value': 'RhD-negative likely', 'confidence': 'medium', 'advanced': adv,
                'result': 'A deletion of RHD on both chromosomes was called, the usual cause of RhD-negative blood. '
                          'Short-read deletion calls in this region can be wrong; confirm with a blood test.'}
    if lost == 1:
        return {'assessed': True, 'value': 'RhD-positive likely (one RHD copy deleted)', 'confidence': 'medium',
                'advanced': adv,
                'result': 'One copy of RHD appears deleted: you are most likely RhD-positive but can pass the '
                          'RhD-negative deletion to a child. Confirm with a blood test.'}
    note = (f' {records} structural-variant records overlap RHD here (such as breakends joining RHD and RHCE, '
            'typical of mis-mapping between these near-identical genes); none is a clean whole-gene deletion.'
            if records else '')
    return {'assessed': False, 'value': None, 'confidence': None, 'result': t['not_assessed'] + note, 'advanced': adv}


def family_check(calls: dict[core.Site, core.Call], phase: dict[core.Site, tuple[int, int] | None] | None,
                 trio: tuple[str, str], pc: list[dict[core.Site, core.Call]]) -> dict[str, Any]:
    """Mendelian consistency of the trait genotypes and ABO alleles with both parents (trio children only).
    trio = (father id, mother id); pc = their calls at SITES."""
    rsid = {site(v): v['rsid'] for t in TRAITS for v in t['variants']}
    n, bad = 0, []
    for s in SITES:
        cs = (calls[s], pc[0][s], pc[1][s])
        if s[0] not in core.AUTOSOMES or any(c['state'] not in ('ref', 'alt') for c in cs):
            continue
        n += 1
        if not any(x + y == cs[0]['dosage'] for x in _can(cs[1]['dosage']) for y in _can(cs[2]['dosage'])):
            bad.append(rsid[s])
    t = BY_KEY['abo']
    dose = lambda cl: [cl[site(v)]['dosage'] if cl[site(v)]['state'] in ('ref', 'alt') else None for v in t['variants']]
    kid = diplotypes(t, dose(calls), [phase.get(site(v)) for v in t['variants']] if phase else None)
    fh, mh = ({h for pair in diplotypes(t, dose(c)) for h in pair} for c in pc)
    ok = [(a, b) for a, b in kid if a in fh and b in mh]
    return {'father': trio[0], 'mother': trio[1], 'sites': n, 'inconsistent': bad, 'abo_consistent': bool(ok),
            'abo': '/'.join(ok[0]) if ok else None}


def kb_step(db: sqlite3.Connection) -> None:
    """traits_catalog + traits_variants: searchable trait definitions (by label, gene, rsID or position)."""
    db.executescript('''
      DROP TABLE IF EXISTS traits_catalog;
      CREATE TABLE traits_catalog(key TEXT PRIMARY KEY, label TEXT, category TEXT, evidence TEXT, about TEXT);
      DROP TABLE IF EXISTS traits_variants;
      CREATE TABLE traits_variants(trait TEXT, rsid TEXT, gene TEXT, chrom TEXT, pos INT, ref TEXT, alt TEXT,
                                   effect TEXT, name TEXT);
      CREATE INDEX traits_variants_rsid ON traits_variants(rsid);
      CREATE INDEX traits_variants_pos ON traits_variants(chrom, pos);''')
    db.executemany('INSERT INTO traits_catalog VALUES (?,?,?,?,?)',
                   [(t['key'], t['label'], t['category'], t['evidence'], t['about']) for t in SPEC['traits']])
    rows = [(t['key'], v) for t in SPEC['traits'] for v in t.get('variants', [])] + \
           [(PANEL['key'], v) for v in PANEL['variants']]
    db.executemany('INSERT INTO traits_variants VALUES (?,?,?,?,?,?,?,?,?)',
                   [(k, v['rsid'], v['gene'], v['chrom'], v['pos'], v['ref'], v['alt'], v.get('effect'), v.get('name'))
                    for k, v in rows])


# ------------------------------------------------------------------ self-check

if __name__ == '__main__':
    import time
    fails = []

    def check(cond: object, msg: str) -> None:
        print(('PASS ' if cond else 'FAIL ') + msg)
        if not cond:
            fails.append(msg)

    # 1) curated definitions: REF on the reference, indels left-aligned, outcome tables complete
    allv = [v for t in SPEC['traits'] for v in t.get('variants', [])] + PANEL['variants']
    bad = [v['rsid'] for v in allv if core.refseq(v['chrom'], v['pos'], v['pos'] + len(v['ref']) - 1) != v['ref']]
    check(not bad, f'{len(allv)} curated variants match the GRCh38 reference {bad or ""}')
    indels = [v for v in allv if len(v['ref']) != len(v['alt'])]
    check(all(v['ref'][0] == v['alt'][0] and (v['alt'][1:] or v['ref'][1:])[-1] != v['ref'][0] for v in indels),
          f'{len(indels)} indels are VCF-anchored and left-aligned')
    check(all(t['category'] in ('appearance', 'nutrition', 'metabolism', 'senses', 'blood', 'fitness', 'other')
              and t['evidence'] in ('strong', 'moderate', 'weak') and t['sources'] for t in SPEC['traits']),
          'every trait has a valid category, evidence grade and sources')
    check(all(t['outcomes'][-1]['min'] == 0 for t in TRAITS if t['model'] == 'count') and
          all({o['value'] for o in t['outcomes']} == set(t['pairs'].values())
              for t in TRAITS if t['model'] == 'haplotype'),
          'outcome tables cover every count total and haplotype pair')

    # 2) synthetic genotypes through predict()
    def dosages(**kw: int | None) -> dict[core.Site, int | None]:
        d: dict[core.Site, int | None] = {s: 0 for s in SITES}
        d.update({site(v): x for v in allv if v['rsid'] in kw for x in [kw[v['rsid']]]})
        return d

    base = dict(rs1229984=2, rs8176719=1)  # common Arg48 homozygote; one functional ABO copy
    P = lambda **kw: predict(dosages(**{**base, **kw}), 'male')
    check(P()['lactase']['value'] == 'likely lactase non-persistent',
          'lactase: no persistence allele -> non-persistent')
    check(P(rs41380347=1)['lactase']['value'] == 'likely lactase persistent', 'lactase: one -13915*G -> persistent')
    check(P(rs4988235=None)['lactase']['value'] is None, 'lactase: a no-call with no allele found -> undetermined')
    check(P(rs4988235=None, rs145946881=1)['lactase']['value'] == 'likely lactase persistent',
          'lactase: allele found despite a no-call -> persistent')
    check(P(rs1229984=0)['alcohol_metabolism']['value'].startswith('fast') and
          P(rs1229984=2)['alcohol_metabolism']['value'] == 'typical ADH1B', 'ADH1B: effect allele on the REF strand')
    check(P(rs17822931=2)['earwax']['value'].startswith('dry') and P(rs17822931=1)['earwax']['value'] == 'wet earwax',
          'ABCC11: recessive dry earwax')
    check(P(rs1805007=1, rs1805008=1)['red_hair']['value'] == 'red hair likely' and
          P(rs11547464=1)['red_hair']['value'].startswith('one'), 'MC1R: two R alleles -> red hair; one -> carrier')
    abo = lambda **kw: P(**kw)['abo']['value']
    check(abo(rs8176719=1, rs41302905=1) == 'O', 'ABO: one intact copy carrying c.802A (O2) + c.261delG -> O')
    check(abo() == 'A' and abo(rs8176719=0) == 'O' and abo(rs8176746=1, rs8176747=1) == 'B' and
          abo(rs8176719=2, rs8176746=1, rs8176747=1) == 'AB', 'ABO: A, O, B, AB from counts')
    check(abo(rs8176719=0, rs8176746=1, rs8176747=1) is None, 'ABO: B markers on a deleted copy -> undetermined')
    t = BY_KEY['abo']
    d = diplotypes(t, [1, 0, 0, 1, 0, 0], [(1, 0), (0, 0), (0, 0), (1, 0), (0, 0), (0, 0)])
    check(list(d) == [('O2', 'O1')], 'ABO: trio phase -> O2 paternal / O1 maternal')
    tas = lambda a, b, c: P(rs713598=a, rs1726866=b, rs10246939=c)['bitter_taste']
    check(tas(2, 0, 2)['value'] == 'strong taster' and tas(0, 2, 0)['value'] == 'non-taster' and
          tas(1, 1, 1)['value'] == 'taster', 'TAS2R38: PAV/PAV, AVI/AVI, triple-het -> PAV/AVI')
    fut = lambda a, b: P(rs601338=a, rs1047781=b)['secretor']['value']
    check(fut(2, 0) == 'non-secretor' and fut(1, 0) == 'secretor' and fut(1, 1) == 'weak secretor' and
          fut(0, 2) == 'weak secretor', 'FUT2: se428/se428 non-secretor, Se385 weak')
    check(set(P()) == {t['key'] for t in TRAITS} and all(set(r) == {'label', 'value', 'probabilities'}
                                                       for r in P().values()), 'predict() returns the documented shape')
    tas_sites = [site(v) for v in BY_KEY['bitter_taste']['variants']]
    hint = phase_hint({**{s: (0, 0) for s in SITES}, **{s: 'het' for s in tas_sites}})
    check([hint[s] for s in tas_sites] in ([(1, 0), (0, 1), (1, 0)], [(0, 1), (1, 0), (0, 1)]),
          'phase_hint: unphased triple-het TAS2R38 -> PAV on one copy, AVI on the other')
    hint = phase_hint({tas_sites[0]: None, tas_sites[1]: 'het', tas_sites[2]: 'het'})
    check(phase_hint({}) == {} and set(hint) == set(tas_sites[1:]) and all(sum(hint[s]) == 1 for s in hint),
          'phase_hint: tolerates absent sites and no-calls (phases the remaining heterozygous sites)')
    s0, ref0 = tas_sites[0], {'state': 'ref', 'dosage': 0, 'filter': 'PASS', 'dp': 30}
    alt2 = {'state': 'alt', 'dosage': 2, 'filter': 'PASS', 'dp': 30, 'gq': 99}
    tr = lambda f, m: _trusted({s0: (1, 0)}, [{s0: f}, {s0: m}])[s0]
    check(tr(alt2, ref0) == (1, 0) and tr(alt2, {**ref0, 'filter': 'FAIL'}) is None and tr(ref0, ref0) is None,
          'trio phase is kept only where both parental calls are certified and Mendelian')
    t0 = time.time()
    for i in range(2000):
        predict(dosages(rs713598=i % 3, rs8176719=i % 3), 'female')
    check(time.time() - t0 < 2, f'2000 predict() calls in {time.time() - t0:.2f}s')

    # 3) RhD: only a clean PASS whole-gene deletion call is reported (synthetic SV / CNV files)
    import tempfile
    gs = {g.id: g for g in core.genomes()}
    if gs:
        r = BY_KEY['rhd']['region']
        hdr = ''.join(f'##{x}\n' for x in (
            'fileformat=VCFv4.2', 'contig=<ID=1,length=248956422>', 'INFO=<ID=END,Number=1,Type=Integer,Description="">',
            'INFO=<ID=SVTYPE,Number=1,Type=String,Description="">', 'FORMAT=<ID=GT,Number=1,Type=String,Description="">',
            'FORMAT=<ID=CN,Number=1,Type=Integer,Description="">')) + '#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS\n'
        got = []
        with tempfile.TemporaryDirectory() as tmp:
            for i, (attr, flt, call) in enumerate((('sv', 'PASS', '1/1:0'), ('sv', 'PASS', '0/1:1'),
                                                   ('sv', 'MinQUAL', '1/1:0'), ('cnv', 'PASS', '0/1:1'))):
                p = Path(tmp) / f'{i}.vcf'
                p.write_text(hdr + f"1\t{r['start'] - 5000}\tx\tN\t<DEL>\t99\t{flt}\tEND={r['end'] + 5000};SVTYPE=DEL\t"
                                   f"GT:CN\t{call}\n")
                core.run(['bgzip', '-f', p])
                core.run(['tabix', '-f', '-p', 'vcf', f'{p}.gz'])
                fake = type('G', (core.Genome,), {attr: property(lambda s, q=Path(f'{p}.gz'): q)})(next(iter(gs)))
                got.append(_rhd(fake, BY_KEY['rhd'])['value'])
        check(got == ['RhD-negative likely', 'RhD-positive likely (one RHD copy deleted)', None,
                      'RhD-positive likely (one RHD copy deleted)'],
              f'RhD: synthetic SV 1/1, SV 0/1, failed SV, CNV CN=1 -> {got}')

    # 4) real data: every person, every trait position; predict() agrees with run(); family consistency
    res = {}
    for gid, g in gs.items():
        t0 = time.time()
        res[gid] = r = run(g)
        nc = [x['rsid'] for i in r['items'] for x in i.get('genotypes', []) if x['call'] in ('no call', 'other allele')]
        check(all(i['assessed'] or i['key'] == 'rhd' for i in r['items']),
              f"{gid}: {sum(i['assessed'] for i in r['items'])} traits assessed, blood group "
              f"{r['blood_group']['display']}, uncalled {nc} ({time.time() - t0:.1f}s)")
        pv = predict({s: c['dosage'] if c['state'] in ('ref', 'alt') else None for s, c in g.genotypes(SITES).items()},
                     g.sex)
        diff = [i['key'] for i in r['items'] if i['key'] in pv and i.get('basis') != 'phased with both parents' and
                not any(x['call'] == 'other allele' for x in i['genotypes']) and pv[i['key']]['value'] != i['value']]
        check(not diff, f"{gid}: predict() on the real genotypes agrees with the report {diff or ''}")
    famj = json.loads((core.DATA / 'family' / 'family.json').read_text()) if (
        core.DATA / 'family' / 'family.json').exists() else {}
    for tr in famj.get('trios', []):
        fc = res.get(tr['child'], {}).get('family_check')
        if not fc:
            continue
        check(not fc['inconsistent'], f"{tr['child']}: Mendelian at {fc['sites']} trait positions with "
                                      f"{fc['father']} x {fc['mother']} {fc['inconsistent'] or ''}")
        check(fc['abo_consistent'], f"{tr['child']}: ABO alleles {fc['abo']} come one from each parent "
                                    f"({res[tr['father']]['blood_group']['abo']['value']} x "
                                    f"{res[tr['mother']]['blood_group']['abo']['value']} -> "
                                    f"{res[tr['child']]['blood_group']['abo']['value']})")
    # couple simulator (couple.simulate + phase_hint + predict) vs Mendelian expectation from the parents' diplotypes
    from . import couple
    sex = {gid: g.sex for gid, g in gs.items()}
    for p in famj.get('pairs', []):
        if p.get('relationship') != 'unrelated' or {sex.get(p['a']), sex.get(p['b'])} != {'male', 'female'}:
            continue
        f, m = (p['a'], p['b']) if sex[p['a']] == 'male' else (p['b'], p['a'])
        sim = {x['key']: x['outcomes'] for x in couple._traits(lambda ss: couple.simulate(gs[f], gs[m], ss, n=1000))}
        gaps = {}
        for key in ('abo', 'bitter_taste', 'secretor'):
            t, (df, dm) = BY_KEY[key], (next(i for i in res[x]['items'] if i['key'] == key)['diplotype'] for x in (f, m))
            if not (df and dm):
                continue
            exp = {}
            for a in df.split('/'):
                for b in dm.split('/'):
                    v = t['pairs']['+'.join(sorted((t['haplotypes'][a]['class'], t['haplotypes'][b]['class'])))]
                    exp[v] = exp.get(v, 0) + 0.25
            gaps[key] = max(abs(exp.get(v, 0) - sim[key].get(v, 0)) for v in set(exp) | set(sim[key]))
        check(gaps and max(gaps.values()) < 0.06, f"couple simulator {f} x {m}: ABO / TAS2R38 / FUT2 outcomes within "
                                                  f"{max(gaps.values(), default=0):.3f} of Mendelian expectation")
    assert not fails, f'{len(fails)} check(s) failed'
