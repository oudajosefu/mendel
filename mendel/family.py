"""Relatives: kinship, inferred relationships, Mendelian consistency, and inheritance maps.

All genomes are compared on autosomal biallelic SNPs, using gVCF reference blocks so that
"no variant" really means a confident hom-ref call rather than missing data.
"""
import bisect
import gzip
import itertools
import math
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from . import core

MATRIX = core.DATA / 'family' / 'snps.tsv.gz'
MIN_DP = 8
CODES = {(r, a): i for i, (r, a) in enumerate((r, a) for r in 'ACGT' for a in 'ACGT' if r != a)}
BASES = {i: ra for ra, i in CODES.items()}

# KING-robust kinship thresholds (Manichaikul et al. 2010)
DEGREES = [(0.354, 'identical twin or duplicate'), (0.177, 'first degree'), (0.0884, 'second degree'),
           (0.0442, 'third degree'), (-1, 'unrelated')]


def _union_sites(g: core.Genome, chrom: str) -> set[int]:
    """PASS biallelic SNPs of one person on one chromosome, encoded pos*16+allele-code."""
    fmt = '%POS\t%REF\t%ALT\n'
    return {int(p) * 16 + CODES[(r, a)] for p, r, a in (ln.split('\t') for ln in core.lines(
        ['bcftools', 'query', '-r', chrom, '-i', 'TYPE="snp" && FILTER="PASS"', '-f', fmt, g.variants]))
        if (r, a) in CODES}


def _person_calls(args: tuple[Path, str, list[int]]) -> bytes:
    """Dosage (0/1/2, 9 = missing) of one person at the given sites, from the raw gVCF.

    Variant calls must PASS; reference blocks must be called 0/0 with depth >= MIN_DP.
    A variant call always wins over an overlapping reference record.
    """
    gvcf, chrom, sites = args
    pos = [s >> 4 for s in sites]
    code = {s: i for i, s in enumerate(sites)}
    out = bytearray(b'\x09' * len(sites))
    fmt = f'%POS\t%INFO/END\t%REF\t%ALT\t%FILTER\t[%GT]\t[%DP]\t{core.block_depth(gvcf)}\n'
    for ln in core.lines(['bcftools', 'query', '-r', chrom, '-f', fmt, gvcf]):
        p, end, ref, alt, flt, gt, dp, mdp = ln.split('\t')
        p = int(p)
        if alt in ('.', '<*>', '<NON_REF>'):  # reference block: must be called 0/0, PASS and deep enough
            if '0' not in gt or flt not in ('PASS', '.'):
                continue
            d = mdp if mdp not in ('.', '') else dp
            if d in ('.', '') or int(d) < MIN_DP:
                continue
            e = int(end) if end != '.' else p + len(ref) - 1
            for i in range(bisect.bisect_left(pos, p), bisect.bisect_right(pos, e)):
                if out[i] == 9:
                    out[i] = 0
        elif flt == 'PASS' and len(ref) == 1:
            a = gt.replace('|', '/').split('/')
            if '.' in a:
                continue
            for k, al in enumerate(alt.split(','), 1):
                i = code.get(p * 16 + CODES.get((ref, al), 99))
                if i is not None:
                    out[i] = sum(x == str(k) for x in a)  # haploid male X gives 0/1
    return bytes(out)


def matrix(gs: list[core.Genome], chroms: Iterable[str] | None = None) -> Iterator[tuple[str, int, list[int | None]]]:
    """Cached genotype matrix over the union of everyone's PASS SNPs: yields (chrom, pos, [dosage|None])."""
    ids = ','.join(g.id for g in gs)
    stamp = MATRIX.with_suffix('.ids')
    if not (MATRIX.exists() and stamp.exists() and stamp.read_text() == ids):
        MATRIX.parent.mkdir(parents=True, exist_ok=True)
        from concurrent.futures import ProcessPoolExecutor
        tmp = MATRIX.with_suffix('.tmp')
        try:
            with ProcessPoolExecutor() as ex, gzip.open(tmp, 'wt') as out:
                for chrom in core.AUTOSOMES + ['X']:
                    sites = sorted(set().union(*ex.map(_union_sites, gs, [chrom] * len(gs))))
                    cols = list(ex.map(_person_calls, [(g.gvcf, chrom, sites) for g in gs]))
                    for i, s in enumerate(sites):
                        r, a = BASES[s & 15]
                        out.write(f'{chrom}\t{s >> 4}\t{r}\t{a}\t' + ''.join(str(c[i]) for c in cols) + '\n')
            tmp.replace(MATRIX)
        finally:
            tmp.unlink(missing_ok=True)  # never leave a partial genotype matrix of everyone behind
        stamp.write_text(ids)
    want = set(chroms) if chroms else None
    with gzip.open(MATRIX, 'rt') as f:
        for ln in f:
            c, p, r, a, d = ln.rstrip('\n').split('\t')
            if want is None or c in want:
                yield c, int(p), [None if x == '9' else int(x) for x in d]


def _calls(gs: list[core.Genome], chroms: Iterable[str] | None = None) -> Iterator[tuple[str, int, list[int | None]]]:
    yield from matrix(gs, chroms)


def kinship(gs: list[core.Genome]) -> list[dict[str, Any]]:
    """Pairwise KING-robust kinship, IBS0 and relationship class on autosomes."""
    n = len(gs)
    pairs = list(itertools.combinations(range(n), 2))
    hethet = {p: 0 for p in pairs}
    ibs0 = {p: 0 for p in pairs}
    het = {p: [0, 0] for p in pairs}
    both = {p: 0 for p in pairs}
    for chrom, pos, d in _calls(gs, core.AUTOSOMES):
        for p in pairs:
            a, b = d[p[0]], d[p[1]]
            if a is None or b is None:
                continue
            both[p] += 1
            if a == 1:
                het[p][0] += 1
            if b == 1:
                het[p][1] += 1
            if a == 1 and b == 1:
                hethet[p] += 1
            elif abs(a - b) == 2:
                ibs0[p] += 1
    rows: list[dict[str, Any]] = []
    for i, j in pairs:
        p = (i, j)
        phi = (hethet[p] - 2 * ibs0[p]) / max(1, sum(het[p]))
        rows.append({'a': gs[i].id, 'b': gs[j].id, 'kinship': round(phi, 4), 'ibs0': round(ibs0[p] / max(1, both[p]), 5),
                     'sites': both[p], 'degree': next(lbl for t, lbl in DEGREES if phi > t)})
    # first-degree pairs: a parent and child always share an allele (IBS0 ~ genotype-error rate), while
    # full siblings are IBD0 a quarter of the time (IBS0 ~ 0.25 x the unrelated rate)
    unrel = [r['ibs0'] for r in rows if r['degree'] == 'unrelated'] or [0.02]
    base = sorted(unrel)[len(unrel) // 2]
    for r in rows:
        if r['degree'] == 'first degree':
            r['relationship'] = 'parent-child' if r['ibs0'] < 0.1 * base else 'full siblings'
        else:
            r['relationship'] = r['degree']
    return rows


def trios(gs: list[core.Genome], rows: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """(child, father, mother) triples implied by the parent-child pairs and sexes."""
    po = {}
    for r in rows:
        if r['relationship'] == 'parent-child':
            po.setdefault(r['a'], set()).add(r['b'])
            po.setdefault(r['b'], set()).add(r['a'])
    by = {g.id: g for g in gs}
    kin = {(r['a'], r['b']): r for r in rows} | {(r['b'], r['a']): r for r in rows}
    out = []
    for c, rel in po.items():
        for x, y in itertools.combinations(sorted(rel), 2):
            if kin[(x, y)]['kinship'] > 0.177:  # parents may be cousins, but not first-degree relatives
                continue
            sx, sy = by[x].sex, by[y].sex
            if {sx, sy} == {'male', 'female'}:
                f, m = (x, y) if sx == 'male' else (y, x)
                out.append((c, f, m))
    return out


def mendel(gs: list[core.Genome], trio: tuple[str, str, str]) -> dict[str, Any]:
    """Mendelian consistency of a trio on autosomal SNPs (a data-quality check)."""
    ix = {g.id: i for i, g in enumerate(gs)}
    c, f, m = (ix[x] for x in trio)
    n = err = 0
    for chrom, pos, d in _calls(gs, core.AUTOSOMES):
        kc, kf, km = d[c], d[f], d[m]
        if kc is None or kf is None or km is None:
            continue
        n += 1
        possible = {a + b for a in _alleles(kf) for b in _alleles(km)}
        err += kc not in possible
    return {'child': trio[0], 'father': trio[1], 'mother': trio[2], 'sites': n, 'errors': err,
            'error_rate': round(err / max(1, n), 5)}


def _alleles(dosage: int) -> tuple[int, ...]:
    return {0: (0,), 1: (0, 1), 2: (1,)}[dosage]


def inheritance(gs: list[core.Genome], trio_a: tuple[str, str, str], trio_b: tuple[str, str, str], err: float = 0.03,
                rate: float = 3e-8, min_len: int = 1_000_000) -> dict[str, dict[str, Any]]:
    """Where two full siblings inherited the same paternal / maternal chromosome copy.

    At sites where exactly one parent is heterozygous, each child's allele from that parent is known,
    so "same copy" vs "different copy" is observed directly. A two-state HMM (Viterbi; genotype error
    `err`, switch probability `rate` per bp for the two meioses combined) turns the noisy per-site
    observations into segments; segments shorter than `min_len` are merged as implausible.
    Each switch is a crossover in one of the two children's meioses.
    """
    ix = {g.id: i for i, g in enumerate(gs)}
    c1, c2, f, m = ix[trio_a[0]], ix[trio_b[0]], ix[trio_a[1]], ix[trio_a[2]]
    track = {'paternal': {}, 'maternal': {}}
    for chrom, pos, d in _calls(gs, core.AUTOSOMES):
        kf, km, k1, k2 = d[f], d[m], d[c1], d[c2]
        if kf is None or km is None or k1 is None or k2 is None or 'lowmap_segdup' in core.difficult(chrom, pos):
            continue  # paralogous regions (mostly pericentromeric) produce false switches
        for side, het_p, hom_p in (('paternal', kf, km), ('maternal', km, kf)):
            if het_p == 1 and hom_p in (0, 2):
                fixed = hom_p // 2  # allele the homozygous parent always transmits
                a1, a2 = k1 - fixed, k2 - fixed  # allele from the heterozygous parent
                if a1 in (0, 1) and a2 in (0, 1):
                    track[side].setdefault(chrom, []).append((pos, a1 == a2))
    out = {}
    for side, by_chrom in track.items():
        segs = []
        for chrom in core.AUTOSOMES:
            pts = by_chrom.get(chrom, [])
            if len(pts) > 100:
                segs += _merge_short(_viterbi(chrom, pts, err, rate), min_len)
        switches = sum(1 for a, b in zip(segs, segs[1:]) if a['chrom'] == b['chrom'])
        total = sum(x['end'] - x['start'] for x in segs)
        shared = sum(x['end'] - x['start'] for x in segs if x['shared'])
        out[side] = {'segments': segs, 'switches': switches, 'shared_fraction': round(shared / max(1, total), 3),
                     'informative_sites': sum(len(v) for v in by_chrom.values())}
    return out


def _viterbi(chrom: str, pts: list[tuple[int, bool]], err: float, rate: float) -> list[dict[str, Any]]:
    """Most likely shared/not-shared path; returns segments."""
    le, lk = math.log(err), math.log(1 - err)
    score = [0.0, 0.0]  # state 1 = shared, 0 = not shared
    back = []
    prev = pts[0][0]
    for pos, same in pts:
        p = min(0.5, max(1e-12, (pos - prev) * rate))
        stay, move = math.log(1 - p), math.log(p)
        new, ptr = [0.0, 0.0], [0, 0]
        for st in (0, 1):
            a, b = score[st] + stay, score[1 - st] + move
            ptr[st] = st if a >= b else 1 - st
            new[st] = max(a, b) + (lk if (st == 1) == same else le)
        score, prev = new, pos
        back.append(ptr)
    st = 0 if score[0] > score[1] else 1
    path = [0] * len(pts)
    for i in range(len(pts) - 1, -1, -1):
        path[i] = st
        st = back[i][st]
    segs, start = [], 0
    for i in range(1, len(pts) + 1):
        if i == len(pts) or path[i] != path[start]:
            segs.append({'chrom': chrom, 'start': pts[start][0], 'end': pts[i - 1][0], 'shared': bool(path[start]),
                         'sites': i - start})
            start = i
    return segs


def _merge_short(segs: list[dict[str, Any]], min_len: int, min_sites: int = 150) -> list[dict[str, Any]]:
    """Absorb weak segments into their neighbours: shorter than min_len (crossover interference makes
    them implausible) or backed by fewer than min_sites informative sites (e.g. near centromeres, or
    where the transmitting parent is homozygous)."""
    weak = lambda x: x['end'] - x['start'] < min_len or x['sites'] < min_sites
    while len(segs) > 1:
        short = min(range(len(segs)), key=lambda i: (not weak(segs[i]), segs[i]['sites']))
        if not weak(segs[short]):
            break
        s = segs.pop(short)
        if short > 0:
            segs[short - 1]['end'] = max(segs[short - 1]['end'], s['end'])
            segs[short - 1]['sites'] += s['sites']
        else:
            segs[0]['start'] = s['start']
            segs[0]['sites'] += s['sites']
        merged = []
        for x in segs:  # re-join neighbours that now have the same state
            if merged and merged[-1]['shared'] == x['shared']:
                merged[-1]['end'], merged[-1]['sites'] = x['end'], merged[-1]['sites'] + x['sites']
            else:
                merged.append(x)
        segs = merged
    return segs


def run_family(gs: list[core.Genome]) -> dict[str, Any]:
    rows = kinship(gs)
    ts = trios(gs, rows)
    out = {'genomes': [{'id': g.id, 'name': g.name, 'sex': g.sex} for g in gs], 'pairs': rows,
           'trios': [mendel(gs, t) for t in ts]}
    sibs = [(a, b) for a, b in itertools.combinations(ts, 2) if a[1:] == b[1:]]
    out['siblings'] = [{'a': a[0], 'b': b[0], 'father': a[1], 'mother': a[2], **inheritance(gs, a, b)} for a, b in sibs]
    return out
