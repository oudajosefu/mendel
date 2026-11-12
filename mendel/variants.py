"""Shared variant helpers: read annotated calls, pick the MANE consequence, gate ClinVar, flag quality,
and measure how much of a gene's coding sequence was confidently called."""
import bisect
import functools
import os
import re
import tempfile
from collections.abc import Collection, Iterable, Sequence
from pathlib import Path
from typing import Any

from . import core, kb

FIELDS = ['chrom', 'pos', 'rsid', 'ref', 'alt', 'qual', 'filter', 'dp4', 'bcsq', 'clnsig', 'clnrevstat', 'clndn', 'clnvid',
          'geneinfo', 'clnsigconf', 'gt', 'dp', 'ad', 'gq']
FMT = ('%CHROM\t%POS\t%ID\t%REF\t%ALT\t%QUAL\t%FILTER\t%INFO/DP4\t%INFO/BCSQ\t%INFO/CLNSIG\t%INFO/CLNREVSTAT\t%INFO/CLNDN\t'
       '%INFO/CLNVID\t%INFO/GENEINFO\t%INFO/CLNSIGCONF[\t%GT\t%DP\t%AD\t%GQ]\n')
AA = dict(A='Ala', R='Arg', N='Asn', D='Asp', C='Cys', Q='Gln', E='Glu', G='Gly', H='His', I='Ile', L='Leu',
          K='Lys', M='Met', F='Phe', P='Pro', S='Ser', T='Thr', W='Trp', Y='Tyr', V='Val', X='Ter', B='Asx', Z='Glx')
LOF = ('stop_gained', 'frameshift', 'splice_donor', 'splice_acceptor', 'start_lost', 'stop_lost')


@functools.cache
def mane() -> dict[str, str]:
    """gene symbol -> MANE Select transcript id."""
    db = kb.connect()
    return {r['symbol']: r['mane'] for r in db.execute('SELECT symbol, mane FROM genes WHERE mane IS NOT NULL')}


def gene_rows(symbols: Collection[str]) -> dict[str, dict[str, Any]]:
    db = kb.connect()
    q = (f"SELECT * FROM genes WHERE symbol IN ({','.join('?' * len(symbols))}) AND biotype='protein_coding' "
         "ORDER BY chrom = 'Y' DESC")  # pseudo-autosomal genes: the X copy (read last) wins
    return {r['symbol']: dict(r) for r in db.execute(q, list(symbols))}


def query(g: core.Genome, regions: Iterable[tuple[str, int, int]] | None = None, include: str | None = None,
          pad: int = 0) -> list[dict[str, Any]]:
    """Annotated variants of genome g as dicts (see docs/ARCHITECTURE.md variant shape).

    regions: list of (chrom, start, end) or None for the whole file; include: bcftools -i expression.
    """
    cmd: list[str | Path] = ['bcftools', 'query', '-f', FMT]
    if include:
        cmd += ['-i', include]
    tmp = None
    if regions:
        tmp = tempfile.NamedTemporaryFile('w', suffix='.bed', delete=False)
        for c, s, e in sorted(regions, key=lambda r: (core.CHROMS.index(r[0]) if r[0] in core.CHROMS else 99, r[1])):
            tmp.write(f'{c}\t{max(0, s - 1 - pad)}\t{e + pad}\n')
        tmp.close()
        cmd += ['-R', tmp.name]
    cmd.append(g.variants)
    out, seen = [], set()
    try:
        for ln in core.lines(cmd):
            v = dict(zip(FIELDS, ln.split('\t')))
            key = (v['chrom'], v['pos'], v['ref'], v['alt'])
            if key in seen:  # overlapping regions can report a record twice
                continue
            seen.add(key)
            out.append(shape(g, v))
    finally:
        if tmp:
            os.unlink(tmp.name)
    return out


def shape(g: core.Genome, v: dict[str, str]) -> dict[str, Any]:
    """Raw query fields -> shared variant dict."""
    pos = int(v['pos'])
    ploidy = g.ploidy(v['chrom'], pos)
    alleles = v['gt'].replace('|', '/').split('/')
    n_alt = sum(a == '1' for a in alleles)
    zyg = 'hemi' if ploidy == 1 else 'hom' if n_alt >= 2 else 'het'
    csq = consequence(v['bcsq'])
    out: dict[str, Any] = {'chrom': v['chrom'], 'pos': pos, 'ref': v['ref'], 'alt': v['alt'],
           'rsid': v['rsid'] if v['rsid'].startswith('rs') else None, 'zygosity': zyg, 'filter': v['filter'],
           'qual': _float(v['qual']), 'dp4': [_int(x) for x in v['dp4'].split(',')] if v['dp4'] not in ('.', '') else None,
           'dp': _int(v['dp']), 'gq': _int(v['gq']), 'ad': [_int(x) for x in v['ad'].split(',')] if v['ad'] != '.' else None,
           **csq, 'clinvar': clinvar(v)}
    out['flags'], out['confidence'] = quality(out)
    if ploidy == 1 and len(alleles) == 2 and alleles[0] != alleles[1]:  # e.g. a male X written as diploid
        out['flags'].append('heterozygous call on a single-copy chromosome')
        out['confidence'] = 'low'
    return out


def consequence(bcsq: str) -> dict[str, Any]:
    """Pick the MANE Select (else first protein-coding) consequence from INFO/BCSQ."""
    if bcsq in ('.', ''):
        return {'gene': None, 'consequence': 'intergenic', 'transcript': None, 'hgvs_p': None}
    best: dict[str, Any] | None = None
    for item in bcsq.split(','):
        f = item.lstrip('@').split('|')
        if len(f) < 2:
            continue
        rec: dict[str, Any] = {'consequence': f[0], 'gene': f[1], 'transcript': f[2] if len(f) > 2 else None,
                               'biotype': f[3] if len(f) > 3 else None, 'aa': f[5] if len(f) > 5 else None}
        if rec['transcript'] and mane().get(rec['gene']) == rec['transcript']:
            best = rec
            break
        if best is None or (best.get('biotype') != 'protein_coding' and rec['biotype'] == 'protein_coding'):
            best = rec
    if best is None:  # only '@<pos>' items, which point to the record holding a joint consequence
        return consequence('.')
    return {'gene': best['gene'], 'consequence': best['consequence'], 'transcript': best['transcript'],
            'hgvs_p': protein(best['aa'], best['consequence'])}


def protein(aa: str | None, csq: str) -> str | None:
    """bcftools '64T>64I' / '149P' / '123K..129*' -> p.Thr64Ile / p.Pro149= / raw for complex changes."""
    if not aa:
        return None
    m = re.fullmatch(r'(\d+)([A-Z*])>(\d+)([A-Z*])', aa)
    if m and m.group(1) == m.group(3):
        a, b = (AA.get(x, 'Ter') if x != '*' else 'Ter' for x in (m.group(2), m.group(4)))
        return f'p.{a}{m.group(1)}{b}'
    m = re.fullmatch(r'(\d+)([A-Z*])', aa)
    if m and csq.startswith('synonymous'):
        return f'p.{AA.get(m.group(2), "Ter")}{m.group(1)}='
    m = re.match(r'(\d+)([A-Z*])', aa)
    if m and 'frameshift' in csq:
        return f'p.({AA.get(m.group(2), "Ter")}{m.group(1)}fs)'
    return f'p.({aa if len(aa) <= 30 else aa[:28] + "…"})'


def clinvar(v: dict[str, str]) -> dict[str, Any] | None:
    if v['clnsig'] in ('.', ''):
        return None
    terms = set(re.split(r'[|/,]', v['clnsig'].replace(',_', ',')))
    conflicting = any(t.startswith('Conflicting') for t in terms)
    plp = not conflicting and bool(terms & {'Pathogenic', 'Likely_pathogenic'})
    return {'vid': _int(v['clnvid']), 'sig': v['clnsig'].replace('_', ' '), 'stars': kb.stars(v['clnrevstat']),
            'review': v['clnrevstat'].replace('_', ' '), 'conditions': v['clndn'].replace('_', ' ').replace('|', '; '),
            'plp': plp, 'conflicting': conflicting, 'low_penetrance': 'low_penetrance' in v['clnsig'],
            'genes': [x.split(':')[0] for x in v['geneinfo'].split('|')] if v['geneinfo'] not in ('.', '') else [],
            'conflict_detail': v['clnsigconf'].replace('_', ' ') if v['clnsigconf'] not in ('.', '') else None,
            'risk_factor': 'risk' in v['clnsig'], 'url': f"https://www.ncbi.nlm.nih.gov/clinvar/variation/{v['clnvid']}/"}


def tier(var: dict[str, Any]) -> str | None:
    """Consumer gating of a ClinVar P/LP call: 'finding' (>=2 stars), 'possible' (1 star), else None."""
    c = var.get('clinvar')
    if not c or not c['plp']:
        return None
    return 'finding' if c['stars'] >= 2 else 'possible' if c['stars'] == 1 else None


def quality(v: dict[str, Any]) -> tuple[list[str], str]:
    flags = []
    if v['filter'] != 'PASS':
        flags.append(f"filter {v['filter']}")
    if v['dp'] is not None and v['dp'] < 15:
        flags.append('low depth')
    if v['gq'] is not None and v['gq'] < 30:
        flags.append('low genotype quality')
    if v.get('qual') is not None and v['qual'] < 30:
        flags.append('low call quality')
    d4 = v.get('dp4')
    strand_bias = bool(d4 and None not in d4 and d4[2] + d4[3] >= 5 and 0 in (d4[2], d4[3]))
    if strand_bias:
        flags.append('all variant reads on one strand')
    ad = v.get('ad')
    if v['zygosity'] == 'het' and ad and len(ad) > 1 and None not in ad and sum(ad):
        ab = ad[1] / sum(ad)
        if not 0.25 <= ab <= 0.75:
            flags.append(f'allele balance {ab:.2f}')
    tags = core.difficult(v['chrom'], v['pos'], v['pos'] + len(v['ref']) - 1)
    indel = len(v['ref']) != len(v['alt'])
    if 'lowmap_segdup' in tags:
        flags.append('paralogous / low-mappability region')
    if indel and 'repeat' in tags:
        flags.append('indel in repeat or homopolymer')
    elif 'repeat' in tags:
        flags.append('repeat region')
    low = (v['filter'] != 'PASS' or (v['dp'] or 0) < 8 or 'lowmap_segdup' in tags or (indel and 'repeat' in tags)
           or strand_bias or (v.get('qual') or 99) < 20)
    return flags, 'low' if low else 'medium' if flags else 'high'


def cds_coverage(g: core.Genome, symbols: Collection[str], min_dp: int = 8, pad: int = 2) -> dict[str, dict[str, Any]]:
    """Per gene: share of MANE coding bases (+/- pad) confidently called (variant PASS, or reference block
    with depth >= min_dp, the provider's own PASS threshold)."""
    db = kb.connect()
    rows = gene_rows(symbols)
    ivs = {}
    for sym, r in rows.items():
        if not r['mane']:
            continue
        ivs[sym] = [(x['chrom'], x['start'] - pad, x['end'] + pad) for x in
                    db.execute("SELECT chrom, start, end FROM exons WHERE transcript=? AND kind='CDS'", (r['mane'],))]
    regions = [iv for v in ivs.values() for iv in v]
    covered = {}  # chrom -> sorted list of certified (start, end)
    if regions:
        tmp = tempfile.NamedTemporaryFile('w', suffix='.bed', delete=False)
        for c, s, e in sorted(regions, key=lambda r: (core.CHROMS.index(r[0]), r[1])):
            tmp.write(f'{c}\t{s - 1}\t{e}\n')
        tmp.close()
        fmt = f'%CHROM\t%POS\t%INFO/END\t%REF\t%ALT\t%FILTER\t[%GT]\t[%DP]\t{core.block_depth(g.gvcf)}\n'
        try:
            for ln in core.lines(['bcftools', 'query', '-R', tmp.name, '-f', fmt, g.gvcf]):
                c, p, end, ref, alt, flt, gt, dp, mdp = ln.split('\t')
                p = int(p)
                if gt.startswith('.'):
                    continue
                d = mdp if mdp not in ('.', '') else dp
                if alt in ('.', '<*>', '<NON_REF>'):
                    if d in ('.', '') or int(d) < min_dp or flt not in ('PASS', '.'):
                        continue
                    e = int(end) if end != '.' else p + len(ref) - 1
                elif flt == 'PASS':
                    e = p + len(ref) - 1
                else:
                    continue
                covered.setdefault(c, []).append((p, e))
        finally:
            os.unlink(tmp.name)
    for c in covered:
        covered[c].sort()
    out = {}
    for sym in symbols:
        if sym not in ivs:
            out[sym] = {'cds_bp': 0, 'certified_fraction': None, 'paralog_fraction': None}
            continue
        total = cert = para = 0
        for c, s, e in ivs[sym]:
            total += e - s + 1
            cert += _overlap(covered.get(c, []), s, e)
            starts, ends = core._giab('lowmap_segdup', c)
            para += _overlap_arrays(starts, ends, s, e)
        out[sym] = {'cds_bp': total, 'certified_fraction': round(cert / total, 4) if total else None,
                    'paralog_fraction': round(para / total, 4) if total else None}
    return out


def _overlap(ivs: list[tuple[int, int]], s: int, e: int) -> int:
    """Bases of [s, e] covered by a sorted list of possibly overlapping (start, end) intervals."""
    n, cur = 0, s
    i = max(0, bisect.bisect_right(ivs, (s, float('inf'))) - 64)
    for a, b in ivs[i:]:
        if a > e:
            break
        if b < cur:
            continue
        lo = max(a, cur)
        if lo <= e:
            n += min(b, e) - lo + 1
            cur = min(b, e) + 1
    return n


def _overlap_arrays(starts: Sequence[int], ends: Sequence[int], s: int, e: int) -> int:
    """Overlap of [s, e] (1-based) with merged 0-based half-open BED intervals."""
    n = 0
    i = max(0, bisect.bisect_right(starts, s - 1) - 1)
    while i < len(starts) and starts[i] < e:
        n += max(0, min(ends[i], e) - max(starts[i] + 1, s) + 1)
        i += 1
    return n


def _int(x: str) -> int | None:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def _float(x: str) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None
