"""Polygenic scores (opt-in, educational): gVCF-aware scoring against an analytic, ancestry-aware reference.

Each score in data/prs_scores.json comes from its PGS Catalog GRCh38 harmonised file (md5-checked), is checked
against the reference genome and normalised like variants.vcf.gz (kb tables prs_scores, prs_sites), and gets
allele frequencies from gnomAD v4.1 genomes (byte-range reads at the published positions only). A genome is scored
on certified calls only (PASS or unfiltered variant calls and reference blocks, depth >= 8); no-calls are dropped,
never imputed, and the reference mean/SD are computed over the same called sites under Hardy-Weinberg, the SD
widened by the score's linkage-disequilibrium factor (curated `ld` in prs_scores.json, measured with ld_inflation()
in 1000 Genomes European and South Asian founders). Result keys: `summary`; `sensitive` (true); `reference`
{group: 'mid' (gnomAD Middle Eastern) or 'nfe' (non-Finnish European), whichever fits the genotypes better,
llr_mid_vs_nfe, sites, fit_z (genotype log-likelihood vs its expectation under that group: ~0 for a member, about
-7 between MID and NFE), poor_fit (fit_z < -15: ancestry outside both groups; the summary and every item warn)};
`scores` (also `items`), one per score: id, name, trait, kind ('disease'|'quantitative'), applies_to (a sex or
null), applicable, assessed (false when under 75% of the score's population variance was called: z, pct, band and
risk are then null), n_variants (published), n_used (usable sites), n_called, coverage (share of the published sum
of squared weights that was called), coverage_var (share of the score's reference-population variance that was
called; variants rare in the reference count little), raw, z_mid, pct_mid, z_nfe, pct_nfe, z_mid_se (uncertainty
of z_mid from the small gnomAD sample), z_missing_sd (spread from uncalled sites), ld_var_ratio (the LD factor
applied to the reference variance), group (the z behind the band), band (label: 'much lower than average' ...
'much higher than average' for diseases, 'typical' / 'higher|lower than most people' for quantitative traits, null
when the score targets the other sex or was not assessed), risk (diseases: {risk_pct, range_pct, baseline_pct,
relative, horizon}, else null), interpretation (one plain sentence), or_per_sd, or_range (spread of published
per-SD effects, used for range_pct), or_source, baseline_risk ({male, female, horizon, source, url}), evidence
('moderate'|'limited'), licence, citation, doi, url, harmonised (PGS Catalog HmPOS date), dropped (published sites
not used, by reason), caveats, sensitive; `limitations`; `sources`. Not diagnostic. The couple module can use
load(), score_dosages(), reference() and zscore() (which keeps the reference on the same non-missing sites) for the
same sites, weights and reference.
"""
import functools
import gzip
import hashlib
import http.client
import json
import math
import os
import re
import sqlite3
import statistics
import struct
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zlib
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

from . import core, kb

CATALOG = Path(__file__).parent / 'data' / 'prs_scores.json'
DIR = core.RES / 'prs'
PGS = 'https://ftp.ebi.ac.uk/pub/databases/spot/pgs/scores/{0}/ScoringFiles/Harmonized/{0}_hmPOS_GRCh38.txt.gz'
GNOMAD = ('https://storage.googleapis.com/gcp-public-data--gnomad/release/4.1/vcf/genomes/'
          'gnomad.genomes.v4.1.sites.chr{}.vcf.bgz')
GROUPS = {'mid': 'Middle Eastern', 'nfe': 'non-Finnish European'}
CHROMS = core.AUTOSOMES + ['X']
MIN_DP = 8     # certified reference block (the provider's own PASS depth)
MIN_AN = 100   # gnomAD alleles required per group
MIN_COVERAGE = 0.75  # share of a score's population variance that must be called, else 'not assessed'
COMP = str.maketrans('ACGT', 'TGCA')
BGZF = bytes.fromhex('1f8b08040000000000ff060042430200')  # BGZF block header (htslib)
INFO = {k: re.compile(rb'(?:^|;)' + k.encode() + rb'=([^;]*)') for k in ('AF', 'AF_mid', 'AN_mid', 'AF_nfe', 'AN_nfe')}
RISK_LABELS = ((0.5, 'much lower than average'), (0.8, 'lower than average'), (1.25, 'about average'),
               (2.0, 'higher than average'), (math.inf, 'much higher than average'))
Row = tuple[str, int | None, str, list[str], float, float | None]  # a scoring-file row, see _parse()
Table = dict[core.Site, tuple[bool, float, dict[str, float], dict[str, int]]]  # a score's sites, see _table()


@functools.cache
def catalog() -> dict[str, Any]:
    return json.loads(CATALOG.read_text())


# ---------- knowledge base: download, harmonise, population frequencies ----------

def kb_step(db: sqlite3.Connection) -> None:
    """Download and check every score, harmonise it to our reference, attach gnomAD frequencies."""
    built = []
    for s in catalog()['scores']:
        hm_date, rows = _parse(_download(s['id']))
        sites, dropped, flips = _harmonise(s['id'], rows)
        built.append((s['id'], len(rows), sum(r[4] ** 2 for r in rows), sites, dropped, hm_date))
        print(f"kb: prs {s['id']} ({s['trait']}): {len(sites)}/{len(rows)} sites usable; dropped {dict(dropped)}; "
              f"{flips} strand-flipped")
    db.executescript('''
      DROP TABLE IF EXISTS prs_scores;
      CREATE TABLE prs_scores(id TEXT PRIMARY KEY, n_variants INT, sum_w2 REAL, n_used INT, dropped TEXT, hm_date TEXT);
      DROP TABLE IF EXISTS prs_sites;
      CREATE TABLE prs_sites(score TEXT, chrom TEXT, pos INT, ref TEXT, alt TEXT, effect_is_alt INT, weight REAL,
                             af_mid REAL, an_mid INT, af_nfe REAL, an_nfe INT);
      CREATE INDEX prs_sites_score ON prs_sites(score);''')
    for sid, n, w2, sites, dropped, hm_date in built:
        db.execute('INSERT INTO prs_scores VALUES (?,?,?,?,?,?)', (sid, n, w2, len(sites), json.dumps(dropped), hm_date))
        db.executemany('INSERT INTO prs_sites VALUES (?,?,?,?,?,?,?,?,?,?,?)', [(sid, *x) for x in sites])


def _download(sid: str) -> Path:
    """GRCh38 harmonised scoring file, verified against the catalogue's md5."""
    url = PGS.format(sid)
    path = kb.fetch(url, DIR / url.rsplit('/', 1)[1])
    md5 = kb.fetch(url + '.md5', DIR / (path.name + '.md5'))
    if hashlib.md5(path.read_bytes()).hexdigest() != md5.read_text().split()[0]:
        path.unlink()
        md5.unlink()  # either may be stale (the catalogue re-harmonises files): fetch both again next time
        raise RuntimeError(f'md5 mismatch for {url}')
    return path


def _parse(path: Path) -> tuple[str | None, list[Row]]:
    """(HmPOS date, rows) with rows = (chrom, pos, effect, [other alleles], weight, effect allele frequency)."""
    hdr, rows, hm_date = None, [], None
    with gzip.open(path, 'rt') as f:
        for ln in f:
            if ln.startswith('#'):
                if ln.startswith('#HmPOS_date='):
                    hm_date = ln.strip().split('=', 1)[1]
                elif ln.startswith('#weight_type=') and re.search(r'=\s*(OR|HR)\s*$', ln):
                    raise ValueError(f'{path.name}: ratio weights need a log transform')
                continue
            x = ln.rstrip('\n').split('\t')
            if hdr is None:
                hdr = x
                continue
            r = dict(zip(hdr, x))
            other = r.get('other_allele') or r.get('hm_inferOtherAllele') or ''
            eaf = r.get('allelefrequency_effect') or r.get('allelefrequency_effect_European') or ''
            rows.append((r['hm_chr'], int(r['hm_pos']) if r['hm_pos'] else None, r['effect_allele'].upper(),
                         [o for o in other.upper().split('/') if o], float(r['effect_weight']),
                         float(eaf) if eaf else None))
    return hm_date, rows


def _harmonise(sid: str, rows: Sequence[Row]) -> tuple[list[tuple[str, int, str, str, int, float, float, int, float, int]],
                                                       Counter[str], int]:
    """(usable sites (chrom, pos, ref, alt, effect_is_alt, weight, af_mid, an_mid, af_nfe, an_nfe), drop counts,
    number of non-palindromic SNVs read on the reverse strand).

    Each row's reference-consistent readings are normalised, looked up in gnomAD, and one is kept: the reading
    whose European frequency matches the file's effect-allele frequency when the file has one (resolves strand
    for palindromic SNVs and insertion-vs-deletion for repeat indels), else the forward-strand, most common one.
    A reading more than 0.2 away from the file's frequency is dropped (e.g. one allele of a multi-allelic repeat).
    """
    cands = _candidates(rows)
    flat = {f'{i}_{k}': c for i, cs in cands.items() for k, c in enumerate(cs)}
    norm = _normalise(flat)
    freq = _gnomad(sid, {(c, p) for c, p, *_ in norm.values()})
    has_eaf = any(r[5] is not None for r in rows)
    out, dropped, seen, picked = [], Counter(), set(), []
    p_eff = lambda o: o[3][4] if o[1] else 1 - o[3][4]  # effect-allele frequency in gnomAD NFE
    for i, (c, p, ea, oas, w, eaf) in enumerate(rows):
        opts = [(norm[f'{i}_{k}'], x[4], x[5]) for k, x in enumerate(cands.get(i, ())) if f'{i}_{k}' in norm]
        found = [(s, e, fl, freq[s]) for s, e, fl in opts if s in freq]
        ok = [o for o in found if o[3][0] == 'PASS' and min(o[3][3], o[3][5]) >= MIN_AN]
        if not ok:
            dropped['chromosome' if c not in CHROMS or not p else 'reference mismatch' if not opts else
                    'not in gnomAD' if not found else 'gnomAD filter or low AN'] += 1
            continue
        pal = len(ea) == 1 and len(oas) == 1 and oas[0] == ea.translate(COMP)
        if eaf is not None and len(ok) > 1 and not (pal and abs(eaf - 0.5) <= 0.1):
            best = min(ok, key=lambda o: abs(p_eff(o) - eaf))
        else:
            best = max([o for o in ok if not o[2]] or ok, key=lambda o: o[3][1])
        if eaf is not None and abs(p_eff(best) - eaf) > 0.2:
            dropped['allele frequency mismatch'] += 1
            continue
        picked.append((best, pal, w))
    flips = sum(1 for (s, e, fl, f), pal, w in picked if fl and not pal)
    drop_pal = not has_eaf and flips > 0.01 * sum(1 for x in picked if not x[1])
    for (s, e, fl, f), pal, w in picked:
        reason = ('palindromic, strand unknown' if pal and drop_pal else 'duplicate' if s in seen else
                  'paralogous region' if 'lowmap_segdup' in core.difficult(s[0], s[1], s[1] + len(s[2]) - 1) else None)
        if reason:
            dropped[reason] += 1
            continue
        seen.add(s)
        out.append((*s, int(e), w, f[2], f[3], f[4], f[5]))
    return out, dropped, flips


def _candidates(rows: Sequence[Row]) -> dict[int, list[tuple[str, int, str, str, bool, bool]]]:
    """{row: [(chrom, pos, ref, alt, effect_is_alt, complemented)]} readings consistent with the reference.

    SNVs: forward strand first, else complemented; palindromic SNVs also get the complemented reading when the
    file has an effect-allele frequency. Indels: anchored at hm_pos or hm_pos - 1 (Ensembl places them after
    the VCF anchor base); both insertion and deletion readings are kept when the reference allows both.
    """
    span = {i: (max(1, r[1] - 1), r[1] + max(map(len, [r[2], *r[3]])))
            for i, r in enumerate(rows) if r[0] in CHROMS and r[1]}
    seqs = _refseqs({(rows[i][0], a, b) for i, (a, b) in span.items()})
    out = {}
    for i, (a, b) in span.items():
        c, p, ea, oas, w, eaf = rows[i]
        assert p is not None  # span holds only rows with a position
        seq = seqs[f'{c}:{a}-{b}']
        if len(ea) == 1 and all(len(o) == 1 for o in oas):
            pal = len(oas) == 1 and oas[0] == ea.translate(COMP)
            out[i] = _snv(c, p, seq[p - a], ea, oas, both=pal and eaf is not None)
        else:
            alleles = [ea, *oas]
            out[i] = [(c, q, r, x, x == ea, False) for q in (p, p - 1) for r in alleles if seq[q - a:].startswith(r)
                      for x in alleles if x != r and x[0] == r[0]]
    return out


def _snv(c: str, p: int, ref: str, ea: str, oas: list[str],
         both: bool = False) -> list[tuple[str, int, str, str, bool, bool]]:
    out = []
    for flip in (False, True):
        e, os_ = (ea.translate(COMP), [o.translate(COMP) for o in oas]) if flip else (ea, oas)
        if e == ref:
            out += [(c, p, ref, x, False, flip) for x in (os_ or 'ACGT') if x != ref]
        elif ref in os_ or not os_:
            out.append((c, p, ref, e, True, flip))
        if out and not both:
            break
    return out


def _refseqs(regions: Iterable[tuple[str, int, int]]) -> dict[str, str]:
    """Reference bases for many (chrom, start, end) regions in one samtools call, keyed 'chrom:start-end'."""
    with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as t:
        t.write(''.join(f'{c}:{a}-{b}\n' for c, a, b in regions))
    out, cur = {}, None
    try:
        for ln in core.lines(['samtools', 'faidx', core.REF, '-r', t.name]):
            if ln.startswith('>'):
                cur = out.setdefault(ln[1:], [])
            else:
                assert cur is not None  # faidx output starts with a '>' header
                cur.append(ln.upper())
    finally:
        os.unlink(t.name)
    return {k: ''.join(v) for k, v in out.items()}


def _normalise(sites: Mapping[str, tuple[str, int, str, str, *tuple[Any, ...]]]) -> dict[str, core.Site]:
    """{key: (chrom, pos, ref, alt)} left-aligned and trimmed by bcftools norm, as in ingest; REF mismatches drop."""
    with tempfile.NamedTemporaryFile('w', suffix='.vcf', delete=False) as t:
        t.write('##fileformat=VCFv4.2\n' + ''.join(f'##contig=<ID={c}>\n' for c in core.CHROMS) +
                '#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n')
        for key, (c, p, r, a, *_) in sorted(sites.items(), key=lambda kv: (core.CHROMS.index(kv[1][0]), kv[1][1])):
            t.write(f'{c}\t{p}\t{key}\t{r}\t{a}\t.\t.\t.\n')
    try:
        out = {}
        for ln in core.lines(['bcftools', 'norm', '-f', core.REF, '-c', 'x', t.name]):
            if not ln.startswith('#'):
                c, p, key, r, a = ln.split('\t')[:5]
                out[key] = (c, int(p), r, a)
    finally:
        os.unlink(t.name)
    return out


def _gnomad(sid: str, positions: set[tuple[str, int]]) -> dict[core.Site, tuple[str, float, float, int, float, int]]:
    """{(chrom, pos, ref, alt): (filter, AF, AF_mid, AN_mid, AF_nfe, AN_nfe)} at the given positions, cached in
    resources/prs/<id>.af.tsv.gz. Only the published score's positions are requested, never a genome's."""
    cache = DIR / f'{sid}.af.tsv.gz'
    recs = []
    if cache.exists():
        with gzip.open(cache, 'rt') as f:
            recs = [ln.rstrip('\n').split('\t') for ln in f]
    need = sorted(positions - {(r[0], int(r[1])) for r in recs}, key=lambda x: (CHROMS.index(x[0]), x[1]))
    if need:
        print(f'prs: gnomAD v4.1 frequencies for {sid}: {len(need)} positions')
        for (c, p), found in _remote_records(need).items():
            recs += found or [[c, str(p), '.', '.', '.', '.', '.', '.', '.', '.']]
        tmp = cache.with_name(cache.name + '.part')
        with gzip.open(tmp, 'wt') as f:
            f.writelines('\t'.join(r) + '\n' for r in recs)
        tmp.replace(cache)
    num = lambda x, t: t(x) if x not in ('.', '') else 0
    return {(c, int(p), r, a): (flt, num(af, float), num(afm, float), num(anm, int), num(afn, float), num(ann, int))
            for c, p, r, a, flt, af, afm, anm, afn, ann in recs if a != '.'}


def _record(c: str, ln: bytes) -> list[str]:
    f = ln.split(b'\t', 8)
    vals = [m.group(1).decode() if (m := rx.search(f[7])) else '.' for rx in INFO.values()]
    return [c, f[1].decode(), f[3].decode(), f[4].decode(), f[6].decode(), *vals]


# ---------- remote BGZF lookups ----------
# ponytail: htslib region queries (bcftools query -R <url>) start at the 16 kb tabix bin, which in gnomAD genome
# VCFs (~9 KB per record) means ~1.75 MB of compressed data per site; bisecting BGZF blocks inside the bin needs
# ~180 KB. Ceiling: one request per probe (~5 per site); upgrade path: a local slim frequency archive.

_tls = threading.local()


def _remote_records(positions: list[tuple[str, int]], threads: int = 12) -> dict[tuple[str, int], list[list[str]]]:
    """{(chrom, pos): [record fields of each gnomAD genome VCF line with POS == pos]}."""
    idx, out = {}, {}
    for c in sorted({c for c, _ in positions}, key=CHROMS.index):
        with urllib.request.urlopen(GNOMAD.format(c) + '.tbi', timeout=120) as r:
            idx[c] = _linear_index(r.read())
    one = lambda cp: [_record(cp[0], ln) for ln in _at(GNOMAD.format(cp[0]), idx[cp[0]], cp[1])]
    with ThreadPoolExecutor(threads) as ex:
        for i, (cp, recs) in enumerate(zip(positions, ex.map(one, positions)), 1):
            out[cp] = recs
            if i % 2000 == 0:
                print(f'prs: {i}/{len(positions)} positions', flush=True)
    return out


def _linear_index(tbi: bytes) -> tuple[int, ...]:
    """Linear index (virtual offsets per 16 kb window) of the single contig in a .tbi."""
    d = gzip.decompress(tbi)
    assert d[:4] == b'TBI\x01' and struct.unpack_from('<i', d, 4)[0] == 1, 'expected a one-contig tabix index'
    o = 36 + struct.unpack_from('<i', d, 32)[0]
    n_bin, = struct.unpack_from('<i', d, o)
    o += 4
    for _ in range(n_bin):
        o += 8 + 16 * struct.unpack_from('<i', d, o + 4)[0]
    n, = struct.unpack_from('<i', d, o)
    return struct.unpack_from(f'<{n}Q', d, o + 4)


def _get(url: str, start: int, n: int) -> bytes:
    """Bytes [start, start + n) of a local or remote file (per-thread keep-alive HTTPS)."""
    if not url.startswith('https://'):
        with open(url, 'rb') as f:
            f.seek(start)
            return f.read(n)
    u = urllib.parse.urlsplit(url)
    for attempt in range(6):
        conn = getattr(_tls, u.netloc, None) or http.client.HTTPSConnection(u.netloc, timeout=90)
        setattr(_tls, u.netloc, conn)  # one keep-alive connection per thread and host
        try:
            conn.request('GET', u.path, headers={'Range': f'bytes={start}-{start + n - 1}'})
            r = conn.getresponse()
            if r.status == 416:  # past the end of the file
                r.read()
                return b''
            if r.status != 206:
                raise OSError(f'HTTP {r.status} for {url}')
            return r.read()
        except (OSError, http.client.HTTPException):
            conn.close()
            setattr(_tls, u.netloc, None)
            if attempt == 5:
                raise
            time.sleep(2 ** attempt)
    raise AssertionError('unreachable')  # the last attempt returns or re-raises


def _lines(url: str, off: int, skip: int | None = None, chunk: int = 1 << 16) -> Iterator[bytes]:
    """Complete lines from the first BGZF block at or after compressed offset `off`. The partial first line is
    dropped, unless `skip` gives the line start inside that block (from a tabix virtual offset)."""
    rest, drop = b'', skip is None
    while True:
        buf = _get(url, off, chunk)
        i = start = buf.find(BGZF)
        if i < 0:
            return
        while i + 18 <= len(buf):
            end = i + int.from_bytes(buf[i + 16:i + 18], 'little') + 1
            if end > len(buf):
                break
            rest += zlib.decompress(buf[i + 18:end - 8], -15)
            i = end
        if i == start:  # block longer than the buffer, or the end of the file
            if len(buf) < chunk:
                return
            chunk *= 2
            continue
        off += i
        if skip:
            rest, skip = rest[skip:], 0
        *done, rest = rest.split(b'\n')
        if done:  # a record longer than the blocks read so far is still partial: keep dropping it
            yield from done[drop:]
            drop = 0


def _at(url: str, ioff: Sequence[int], pos: int) -> list[bytes]:
    """VCF lines with POS == pos: interpolate/bisect on compressed offsets inside pos's tabix window."""
    w = (pos - 1) >> 14
    if w >= len(ioff):
        return []
    lo, skip = ioff[w] >> 16, ioff[w] & 0xFFFF
    hi = next((x >> 16 for x in ioff[w + 1:] if x >> 16 > lo), lo + (1 << 26))
    lp, hp = w << 14, (w + 1) << 14
    while hi - lo > 1 << 16:
        mid = lo + int((hi - lo) * min(0.9, max(0.1, (pos - lp) / max(1, hp - lp))))
        p = next((int(ln.split(b'\t', 2)[1]) for ln in _lines(url, mid, chunk=1 << 15)), math.inf)
        if p < pos:
            lo, skip, lp = mid, None, p
        else:
            hi, hp = mid, min(p, hp)
    out = []
    for ln in _lines(url, lo, skip):
        p = int(ln.split(b'\t', 2)[1])
        if p > pos:
            break
        if p == pos:
            out.append(ln)
    return out


# ---------- linkage disequilibrium: how far the independent-sites SD understates the real one ----------

KG = ('https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000G_2504_high_coverage/working/'
      '20220422_3202_phased_SNV_INDEL_SV/1kGP_high_coverage_Illumina.chr{}.filtered.SNV_INDEL_SV_phased_panel.vcf.gz')
KG_PED = ('https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000G_2504_high_coverage/'
          '20130606_g1k_3202_samples_ped_population.txt')
LD_POPS = ('CEU', 'GBR', 'FIN', 'IBS', 'TSI', 'GIH', 'PJL', 'BEB', 'STU', 'ITU')  # EUR + SAS: LD closest to MID


def _blocks(table: Iterable[core.Site]) -> list[list[core.Site]]:
    """Autosomal sites grouped into LD blocks (consecutive sites less than 1 Mb apart)."""
    out = []
    for s in sorted((s for s in table if s[0] in core.AUTOSOMES), key=lambda s: (int(s[0]), s[1])):
        if not out or out[-1][-1][0] != s[0] or s[1] - out[-1][-1][1] > 1_000_000:
            out.append([])
        out[-1].append(s)
    return out


def ld_inflation(sid: str, max_blocks: int = 50, threads: int = 12) -> dict[str, float]:
    """Real / independent-sites variance of a score, from phased 1000 Genomes 30x genotypes of unrelated EUR and SAS
    founders (there is no public Middle Eastern genotype panel): 1 + (share of the analytic MID variance in blocks of
    2+ sites) x (within-block covariance / within-block variance, averaged over populations), over up to max_blocks
    evenly spaced multi-site blocks. Only the published score's positions are requested. Returns {'ratio', 'se'
    (block jackknife), 'blocks', 'sites'}: the maintenance tool behind the curated `ld` values in prs_scores.json
    (slow: EBI takes seconds per range request, about 0.5 sites/s; ~230 KB read per site, nothing stored)."""
    t = _table(sid)
    var = lambda b: sum(2 * t[s][2]['mid'] * (1 - t[s][2]['mid']) * t[s][1] ** 2 for s in b)
    blocks = _blocks(t)
    multi = [b for b in blocks if len(b) > 1]
    if not multi:
        return {'ratio': 1.0, 'se': 0.0, 'blocks': 0, 'sites': 0}
    share = sum(map(var, multi)) / sum(map(var, blocks))
    pick = multi[::math.ceil(len(multi) / max_blocks)]
    ped = (ln.split() for ln in kb.fetch(KG_PED, DIR / 'kg_samples.txt').read_text().splitlines()[1:])
    pop = {f[1]: f[5] for f in ped if f[2] == f[3] == '0' and f[5] in LD_POPS}
    head = next(ln for ln in _lines(KG.format(pick[0][0][0]), 0, 0) if ln.startswith(b'#CHROM')).decode().split('\t')
    cols = [[i for i, x in enumerate(head[9:]) if pop.get(x) == p] for p in LD_POPS]
    idx = {}
    for c in {b[0][0] for b in pick}:
        with urllib.request.urlopen(KG.format(c) + '.tbi', timeout=120) as r:
            idx[c] = _linear_index(r.read())

    def alt_counts(s: core.Site) -> list[int] | None:
        for ln in _at(KG.format(s[0]), idx[s[0]], s[1]):
            f = ln.split(b'\t')
            if (f[3].decode(), f[4].decode()) == s[2:]:
                return [g.count(b'1') for g in f[9:]]

    sites = [s for b in pick for s in b]
    with ThreadPoolExecutor(threads) as ex:
        gt = dict(zip(sites, ex.map(alt_counts, sites)))
    parts = []  # per block, per population: (covariance part, independent-sites part) of the block's variance
    for b in pick:
        xs = [(cast(list[int], gt[s]), t[s][1] if t[s][0] else -t[s][1]) for s in b if gt[s]]  # filtered: never None
        row = []
        for ix in cols:
            total = [sum(w * d[i] for d, w in xs) for i in ix]
            indep = sum(w * w * statistics.pvariance([d[i] for i in ix]) for d, w in xs)
            row.append((statistics.pvariance(total) - indep if xs else 0.0, indep))
        parts.append(row)
    ratio = lambda keep: 1 + share * statistics.mean(sum(parts[j][k][0] for j in keep) /
                                                     max(1e-12, sum(parts[j][k][1] for j in keep)) for k in range(len(cols)))
    n = len(parts)
    jack = [ratio([j for j in range(n) if j != i]) for i in range(n)]
    se = math.sqrt((n - 1) / n * sum((x - statistics.mean(jack)) ** 2 for x in jack)) if n > 1 else 0.0
    return {'ratio': round(ratio(range(n)), 3), 'se': round(se, 3), 'blocks': n, 'sites': sum(map(bool, gt.values()))}


# ---------- scoring (also used by the couple module) ----------

@functools.cache
def _table(sid: str) -> Table:
    """site -> (effect_is_alt, weight, {group: ALT frequency}, {group: allele number})."""
    rows = kb.connect().execute('SELECT * FROM prs_sites WHERE score=?', (sid,)).fetchall()
    if not rows:
        raise LookupError(f'{sid}: no sites in the knowledge base (run `python -m mendel setup`)')
    return {(r['chrom'], r['pos'], r['ref'], r['alt']): (bool(r['effect_is_alt']), r['weight'],
            {'mid': r['af_mid'], 'nfe': r['af_nfe']}, {'mid': r['an_mid'], 'nfe': r['an_nfe']}) for r in rows}


@functools.cache
def _meta(sid: str) -> dict[str, Any]:
    r = kb.connect().execute('SELECT * FROM prs_scores WHERE id=?', (sid,)).fetchone()
    return {**dict(r), 'dropped': json.loads(r['dropped'])}


def load(score_id: str) -> list[tuple[core.Site, bool, float]]:
    """[(site, effect_is_alt, weight)]: GRCh38 normalised sites (chrom, pos, ref, alt) of a score."""
    return [(s, e, w) for s, (e, w, _, _) in _table(score_id).items()]


def score_dosages(score_id: str, dosages: Mapping[core.Site, int | None],
                  ploidy: Callable[[str, int], int] | None = None) -> float:
    """Raw score from {site: copies of the ALT allele}; None or absent sites are skipped.
    ploidy(chrom, pos) gives copies per site (default 2; pass Genome.ploidy for X in men)."""
    return _raw(_table(score_id), dosages, ploidy)


def reference(score_id: str, sites: Iterable[core.Site] | None = None, ploidy: Callable[[str, int], int] | None = None,
              group: str = 'mid') -> dict[str, Any]:
    """{'group', 'mean', 'sd', 'se', 'ld'} of the score in a gnomAD group ('mid' or 'nfe') under Hardy-Weinberg, with
    the SD widened by the score's linkage-disequilibrium variance factor `ld`, over `sites` (default all; use the
    sites you scored); se = uncertainty of the mean from the finite gnomAD sample. Linked sites are also inherited
    together, so a Mendelian-sampling variance computed site by site should be multiplied by `ld` as well."""
    ld = _ld(score_id)
    m, sd, se = _stats(_table(score_id), sites, ploidy, ld)[group]
    return {'group': group, 'mean': m, 'sd': sd, 'se': se, 'ld': ld}


def _ld(sid: str) -> float:
    """Variance inflation from correlated sites (curated `ld.ratio` in prs_scores.json, from ld_inflation())."""
    return next((s.get('ld') or {} for s in catalog()['scores'] if s['id'] == sid), {}).get('ratio', 1.0)


def zscore(score_id: str, dosages: Mapping[core.Site, int | None], ploidy: Callable[[str, int], int] | None = None,
           group: str = 'mid') -> float:
    """z of {site: copies of the ALT allele} against the analytic reference over the same (non-None) sites."""
    table = _table(score_id)
    ref = reference(score_id, [s for s, d in dosages.items() if d is not None and s in table], ploidy, group)
    return (score_dosages(score_id, dosages, ploidy) - ref['mean']) / ref['sd']


def _raw(table: Table, dosages: Mapping[core.Site, int | None],
         ploidy: Callable[[str, int], int] | None = None) -> float:
    # ponytail: men's non-PAR X sites count 0/1 copies (true allele count); scores fitted with 0/2 coding are
    # under-weighted there (3 prostate sites). Upgrade path: a per-score X coding field in prs_scores.json.
    raw = 0.0
    for s, d in dosages.items():
        if d is not None and s in table:
            e, w = table[s][:2]
            raw += w * (d if e else (ploidy(s[0], s[1]) if ploidy else 2) - d)
    return raw


def _stats(table: Table, sites: Iterable[core.Site] | None = None, ploidy: Callable[[str, int], int] | None = None,
           ld: float = 1.0) -> dict[str, tuple[float, float, float]]:
    # ponytail: analytic Hardy-Weinberg reference from gnomAD frequencies; correlated sites are handled by one
    # variance-inflation factor per score measured in 1000 Genomes EUR+SAS (ld_inflation), not in Middle Eastern
    # genomes, and substructure is ignored. Upgrade path: score a genotype panel with Middle Eastern samples
    # (HGDP+1kGP) and normalise on its PCs, as pgsc_calc's Z_norm2 does.
    out = {}
    for grp in GROUPS:
        m = v = se = 0.0
        for s in (table if sites is None else sites):
            e, w, af, an = table[s]
            k = ploidy(s[0], s[1]) if ploidy else 2
            p = af[grp] if e else 1 - af[grp]
            m += k * p * w
            v += k * p * (1 - p) * w * w
            se += (k * w) ** 2 * p * (1 - p) / max(an[grp], 1)
        out[grp] = (m, math.sqrt(v * ld), math.sqrt(se * ld))
    return out


def _certified(call: Mapping[str, Any], effect_is_alt: bool) -> int | None:
    """ALT dosage of a certified call, else None: PASS (or unfiltered '.') variant calls and reference blocks, both
    with depth >= MIN_DP when a depth is given (the same rule for both, so missingness does not depend on the
    genotype); a different allele at the site counts as 0 copies only when the effect allele is ALT."""
    dp = call.get('dp')
    if call.get('filter') not in ('PASS', '.') or (dp is not None and dp < MIN_DP):
        return None
    if call['state'] in ('alt', 'ref'):
        return call['dosage']
    return 0 if call['state'] == 'other' and effect_is_alt else None


def risk(z: float, odds_ratio: float, baseline: float) -> float:
    """Absolute risk at score z: logistic in z with the given OR per SD, calibrated so that the population
    average (z ~ N(0, 1)) equals the baseline risk."""
    b, lo, hi = math.log(odds_ratio), -30.0, 30.0
    for _ in range(80):
        a = (lo + hi) / 2
        mean = sum(wt / (1 + math.exp(-(a + b * x))) for x, wt in _GRID)
        lo, hi = (a, hi) if mean < baseline else (lo, a)
    return 1 / (1 + math.exp(-(a + b * z)))


_GRID = [(i / 20, statistics.NormalDist().pdf(i / 20) / 20) for i in range(-160, 161)]


def run(g: core.Genome) -> dict[str, Any]:
    tables = {s['id']: _table(s['id']) for s in catalog()['scores']}
    calls = g.genotypes({x for t in tables.values() for x in t}, min_dp=MIN_DP) if g.meta.get('gvcf') else {}
    states = Counter(c['state'] for c in calls.values())
    if not calls or states['ref'] < 0.1 * (len(calls) - states['nocall']):
        # no (recognised) reference blocks: the called sites would be enriched for ALT alleles
        return {'summary': 'Polygenic scores were not assessed: they need a gVCF with reference blocks to tell a '
                           'confident "no variant" from "not covered".', 'sensitive': True, 'scores': [], 'items': [],
                'limitations': LIMITATIONS, 'sources': SOURCES}
    group, llr, n, fit_z = _closest_group(g, tables, calls)
    # ponytail: a genome fitting neither group (e.g. African or East Asian ancestry) is only warned about, at a
    # threshold twice as far as the MID-vs-NFE distance; upgrade path: more gnomAD groups or PCA-based ancestry.
    misfit = fit_z is not None and fit_z < -15
    scores = [_score(g, s, tables[s['id']], calls, group) for s in catalog()['scores']]
    for x in scores if misfit else ():
        x['caveats'].append('Your genotypes fit neither reference group well: this percentile may reflect ancestry '
                            'more than risk.')
    bands = {x['trait']: x['band'] for x in scores if x['kind'] == 'disease' and x['risk']}
    high = [t for t, b in bands.items() if b.endswith('higher than average')]  # the same labels the items show
    low = [t for t, b in bands.items() if b.endswith('lower than average')]
    skipped = [x['trait'] for x in scores if not x['assessed']]
    cov = statistics.median(x['coverage'] for x in scores)
    summary = (f"{len(scores) - len(skipped)} polygenic scores (educational, not diagnostic), compared with gnomAD "
               f"{GROUPS[group]} genomes. " +
               ('Your genotypes fit neither the Middle Eastern nor the European reference well, so percentiles and '
                'bands may be shifted by ancestry alone. ' if misfit else '') +
               (f"Above-average polygenic risk: {', '.join(high)}. " if high else
                'No disease score is clearly above average. ' if bands else '') +
               (f"Below average: {', '.join(low)}. " if low else '') +
               (f"Not assessed (too few confident calls): {', '.join(skipped)}. " if skipped else '') +
               f"Median coverage {cov:.0%}. These scores shift risk modestly; age, lifestyle and family history "
               'usually matter more.')
    return {'summary': summary, 'sensitive': True,
            'reference': {'group': group, 'llr_mid_vs_nfe': llr, 'sites': n, 'fit_z': fit_z, 'poor_fit': misfit},
            'scores': scores, 'items': scores, 'limitations': LIMITATIONS, 'sources': SOURCES}


def _closest_group(g: core.Genome, tables: dict[str, Table],
                   calls: Mapping[core.Site, Mapping[str, Any]]) -> tuple[str, float, int, float | None]:
    """(gnomAD group with the higher genotype likelihood (HWE) over all called score sites, log-likelihood ratio
    MID vs NFE, sites, fit z: observed vs expected autosomal genotype log-likelihood under that group, ~0 for a
    member of it, about -7 for a Middle Eastern genome against European frequencies or the reverse)."""
    ll, fit, seen = dict.fromkeys(GROUPS, 0.0), {grp: [0.0, 0.0] for grp in GROUPS}, set()
    for t in tables.values():
        for s, (e, w, af, an) in t.items():
            d = _certified(calls[s], True)
            if d is None or s in seen:
                continue
            seen.add(s)
            k = g.ploidy(s[0], s[1])
            for grp in GROUPS:
                p = min(max(af[grp], 0.5 / an[grp]), 1 - 0.5 / an[grp])
                ll[grp] += d * math.log(p) + (k - d) * math.log(1 - p)
                if s[0] in core.AUTOSOMES:  # genotype log-likelihood minus its HWE expectation, and its variance
                    probs = ((1 - p) ** 2, 2 * p * (1 - p), p * p)
                    lg = [math.log(x) for x in probs]
                    m = sum(a * b for a, b in zip(probs, lg))
                    fit[grp][0] += lg[d] - m
                    fit[grp][1] += sum(a * b * b for a, b in zip(probs, lg)) - m * m
    best = max(GROUPS, key=ll.__getitem__)
    fit_z = round(fit[best][0] / math.sqrt(fit[best][1]), 1) if fit[best][1] else None
    return best, round(ll['mid'] - ll['nfe'], 1), len(seen), fit_z


def _score(g: core.Genome, s: dict[str, Any], table: Table, calls: Mapping[core.Site, Mapping[str, Any]],
           group: str) -> dict[str, Any]:
    """One score's result item."""
    dos = {x: d for x, (e, *_) in table.items() if (d := _certified(calls[x], e)) is not None}
    meta, ld = _meta(s['id']), _ld(s['id'])
    raw = _raw(table, dos, g.ploidy)
    ref = _stats(table, dos, g.ploidy, ld)
    missing = _stats(table, [x for x in table if x not in dos], g.ploidy, ld)[group][1]
    coverage = sum(table[x][1] ** 2 for x in dos) / meta['sum_w2']
    called = ref[group][1] ** 2
    coverage_var = called / (called + missing ** 2) if called else 0.0  # share of the population variance called
    assessed = coverage_var >= MIN_COVERAGE
    z = {grp: (raw - m) / sd if assessed and sd else None for grp, (m, sd, se) in ref.items()}
    pct = {grp: None if v is None else round(100 * statistics.NormalDist().cdf(v), 1) for grp, v in z.items()}
    z_se = ref['mid'][2] / ref['mid'][1] if z['mid'] is not None else None
    z_missing = missing / ref[group][1] if assessed else None
    applicable = s['sex'] is None or g.sex in (None, s['sex'])
    outcome = s.get('outcome') or s['trait'].lower()
    band = rsk = None
    if not assessed:
        text = (f"Not assessed: only {coverage_var:.0%} of this score's population variation was confidently called "
                "in this genome.")
    elif s['kind'] == 'quantitative':  # assessed, so z[group] is a number (its SD is positive)
        band = 'higher than most people' if cast(float, z[group]) > 1 else \
            'lower than most people' if cast(float, z[group]) < -1 else 'typical'
        text = (f"Your genetic score for {outcome} is higher than about {pct[group]:.0f}% of the "
                f"{GROUPS[group]} reference. A tendency only; it does not predict your measured value.")
    elif applicable:
        assert z_missing is not None  # assessed
        base = s['baseline'].get(g.sex) or statistics.mean(v for k, v in s['baseline'].items() if k in ('male', 'female'))
        point = 100 * risk(cast(float, z[group]), s['or_per_sd'], base)
        # plausible range: either reference group, uncalled sites, the small MID sample, and the spread of published
        # per-SD effects (risk is monotonic in z and in the OR, so the corners bound it)
        zz = [v for v in z.values() if v is not None]
        zs = (min(zz) - z_missing - 2 * (z_se or 0), max(zz) + z_missing + 2 * (z_se or 0))
        corners = [100 * risk(x, o, base) for x in zs for o in s['or_range']]
        band = next(lbl for t, lbl in RISK_LABELS if point / 100 / base < t)
        rsk = {'risk_pct': round(point, 1), 'range_pct': [round(min(corners), 1), round(max(corners), 1)],
               'baseline_pct': round(100 * base, 1), 'relative': round(point / 100 / base, 2),
               'horizon': s['baseline']['horizon']}
        who = {'male': 'men', 'female': 'women'}.get(g.sex, 'people')
        f = lambda x: f'{x:.1f}' if x < 10 else f'{x:.0f}'
        text = (f"About {f(point)} in 100 {who} with a score like this develop {outcome} "
                f"({s['baseline']['horizon']}), compared with about {f(100 * base)} in 100 overall; plausible range "
                f"{f(min(corners))}-{f(max(corners))}. An educational estimate, not a diagnosis.")
    else:
        text = f"Not applicable: this score was developed for {s['sex']}s."
    caveats = list(s['caveats'])
    if assessed and coverage_var < 0.9:
        caveats.append(f'Only {coverage_var:.0%} of the score\'s population variation could be assessed in this genome.')
    elif assessed and coverage < 0.9:
        caveats.append(f'{1 - coverage:.0%} of the score weight was not assessed, mostly in variants that are rare in '
                       'the reference populations.')
    if ld > 1.05:
        caveats.append(f'Its variants are partly correlated, so the score varies about {math.sqrt(ld) - 1:.0%} more '
                       'than an independent-variants model predicts; the reference spread includes this correction '
                       '(estimated in European and South Asian genomes).')
    if not applicable:
        caveats.append(f"Developed for {s['sex']}s; shown for completeness (for example, for children's risk).")
    if z_se is not None:
        caveats.append(f"Middle Eastern reference: about {round(statistics.median(a['mid'] for *_, a in table.values()) / 2)}"
                       f" gnomAD genomes, so its mean is uncertain by about ±{z_se:.2f} SD.")
    r3 = lambda x: None if x is None else round(x, 3)
    return {'id': s['id'], 'name': s['name'], 'trait': s['trait'], 'kind': s['kind'], 'applies_to': s['sex'],
            'applicable': applicable, 'assessed': assessed, 'n_variants': meta['n_variants'], 'n_used': meta['n_used'],
            'n_called': len(dos), 'coverage': round(coverage, 4), 'coverage_var': round(coverage_var, 4),
            'raw': round(raw, 6), **{k: v for grp in GROUPS for k, v in ((f'z_{grp}', r3(z[grp])), (f'pct_{grp}', pct[grp]))},
            'z_mid_se': r3(z_se), 'z_missing_sd': r3(z_missing), 'ld_var_ratio': ld, 'group': group,
            'band': band, 'risk': rsk, 'interpretation': text, 'or_per_sd': s.get('or_per_sd'),
            'or_range': s.get('or_range'), 'or_source': s.get('or_source'), 'baseline_risk': s.get('baseline'),
            'evidence': s['evidence'], 'licence': LICENCE, 'citation': s['citation'], 'doi': s['doi'],
            'url': f"https://www.pgscatalog.org/score/{s['id']}/", 'harmonised': meta['hm_date'],
            'dropped': meta['dropped'], 'caveats': caveats, 'sensitive': True}


LICENCE = ('PGS Catalog terms: cite the publication and follow any author restrictions (none stated for these '
           'scores); EBI Terms of Use.')
LIMITATIONS = [
    'Polygenic scores are probabilistic: most people with a high score never develop the condition, and many '
    'with a low score do. They are educational, not diagnostic, and say nothing about single-gene conditions.',
    'Almost all scores were developed in people of mainly European ancestry; accuracy is lower and less certain '
    'in Middle Eastern and other populations, and no score has been validated in Levantine cohorts.',
    'The reference distribution is analytic (Hardy-Weinberg) from gnomAD v4.1 allele frequencies; its spread is '
    'corrected for correlated variants with a factor measured in European and South Asian 1000 Genomes samples, '
    'not in Middle Eastern ones, and the Middle Eastern group has only about 150 genomes.',
    'Risk bands combine a published odds ratio per SD with US lifetime risks; they ignore age, family history, '
    'lifestyle and measured risk factors, and local rates differ.',
    'Sites that were not confidently called are dropped, not imputed, and sites in paralogous regions are '
    'excluded; coverage shows how much of each score was assessed. Men carry one copy of X-chromosome sites.',
]
SOURCES = [
    {'name': 'PGS Catalog (harmonised GRCh38 scoring files)', 'version': 'downloaded 2026-11-03',
     'url': 'https://www.pgscatalog.org', 'citation': 'Lambert SA et al. Nat Genet 2024;56:1989-1994'},
    {'name': 'gnomAD v4.1 genomes (allele frequencies; CC0)', 'version': '4.1',
     'url': 'https://gnomad.broadinstitute.org'},
    {'name': '1000 Genomes 30x phased panel (NYGC; linkage-disequilibrium factors)', 'version': '2022-04-22',
     'url': 'https://www.internationalgenome.org/data-portal/data-collection/30x-grch38',
     'citation': 'Byrska-Bishop M et al. Cell 2022;185:3426-3440'},
]


# ---------- family sanity check ----------

def family_check(fam: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Children vs mid-parent for every score, on autosomal sites certified in the whole trio.

    diff_sd = (child - mid-parent) / population SD (expected spread sqrt(1/2)); mendel_z divides by the
    Mendelian-sampling SD implied by the parents' heterozygous sites (expected ~N(0, 1)); both SDs include the
    score's linkage-disequilibrium factor (linked sites are transmitted together)."""
    fam = fam or json.loads((core.DATA / 'family' / 'family.json').read_text())
    tables = {s['id']: _table(s['id']) for s in catalog()['scores']}
    sites = {x for t in tables.values() for x in t if x[0] in core.AUTOSOMES}
    calls, out = {}, []
    for t in fam['trios']:
        ids = (t['child'], t['father'], t['mother'])
        for gid in ids:
            if gid not in calls:
                calls[gid] = core.Genome(gid).genotypes(sites, min_dp=MIN_DP)
        for s in catalog()['scores']:
            rows = []
            for x, (e, w, af, an) in tables[s['id']].items():
                d = [_certified(calls[gid][x], e) for gid in ids] if x in sites else [None]
                if None not in d:
                    rows.append((w if e else -w, cast(list[int], d), af['mid'] if e else 1 - af['mid']))
            out.append({'child': ids[0], 'father': ids[1], 'mother': ids[2], 'score': s['id'], 'trait': s['trait'],
                        'sites': len(rows), **_trio(rows, _ld(s['id']))})
    return out


def _trio(rows: Sequence[tuple[float, Sequence[int], float]], ld: float = 1.0) -> dict[str, Any]:
    """rows of (weight on ALT dosage, [child, father, mother] ALT dosages, effect allele frequency)."""
    delta = sum(w * (c - (f + m) / 2) for w, (c, f, m), p in rows)
    ms = ld * sum(w * w * ((f == 1) + (m == 1)) / 4 for w, (c, f, m), p in rows)
    sd = math.sqrt(ld * sum(2 * p * (1 - p) * w * w for w, d, p in rows))
    err = sum(c not in {a + b for a in _ALLELES[f] for b in _ALLELES[m]} for w, (c, f, m), p in rows)
    return {'diff_sd': round(delta / sd, 3), 'mendel_z': round(delta / math.sqrt(ms), 3) if ms else None,
            'mendel_errors': err}


_ALLELES = {0: (0,), 1: (0, 1), 2: (1,)}


# ---------- self-check: python3 -m mendel.prs ----------

def _selfcheck() -> bool:
    import random
    import subprocess
    results = []

    def check(name: str, fn: Callable[[], str | None]) -> None:
        try:
            detail = fn()
            results.append(True)
            print(f'PASS {name}' + (f': {detail}' if detail else ''))
        except Exception as e:  # report and continue
            results.append(False)
            print(f'FAIL {name}: {type(e).__name__}: {e}')

    def orientation() -> None:
        assert core.refseq('1', 1000079) == 'A'  # rs3128113 A>G (GRCh38)
        assert _snv('1', 1000079, 'A', 'A', ['G']) == [('1', 1000079, 'A', 'G', False, False)]
        assert _snv('1', 1000079, 'A', 'G', ['A']) == [('1', 1000079, 'A', 'G', True, False)]
        assert _snv('1', 1000079, 'A', 'T', ['C']) == [('1', 1000079, 'A', 'G', False, True)]
        assert _snv('1', 1000079, 'A', 'C', ['T']) == [('1', 1000079, 'A', 'G', True, True)]
        assert _snv('1', 1000079, 'A', 'C', ['G']) == []
        assert _snv('1', 1000079, 'A', 'A', ['T'], both=True) == [('1', 1000079, 'A', 'T', False, False),
                                                                  ('1', 1000079, 'A', 'T', True, True)]
        assert {x[3] for x in _snv('1', 1000079, 'A', 'A', [])} == {'C', 'G', 'T'}

    def indel_normalisation() -> None:
        assert core.refseq('1', 109655507, 109655513) == 'CAAAAAA'  # PGS000004 C/CAAA in an A6 run
        cands = _candidates([('1', 109655507, 'C', ['CAAA'], 0.1, None)])[0]
        assert {(r, a, e) for c, p, r, a, e, f in cands} == {('C', 'CAAA', False), ('CAAA', 'C', True)}
        n = _normalise({'shifted': ('1', 109655510, 'A', 'AAAA'), 'bad': ('1', 109655510, 'G', 'GA')})
        assert n == {'shifted': ('1', 109655507, 'C', 'CAAA')}, n

    def bgzf_reader() -> str:
        d = Path(tempfile.mkdtemp())
        try:
            rnd = random.Random(7)
            pos = sorted(rnd.sample(range(1, 3_000_000), 60000))
            with open(d / 't.vcf', 'w') as f:
                f.write('##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n')
                for i, p in enumerate(pos):
                    for a in 'CG' if p % 7 == 0 else 'C':  # every 997th record spans several BGZF blocks
                        pad = ''.join(rnd.choices('ACGT', k=rnd.randrange(150000, 250000))) if i % 997 == 0 else \
                            'x' * rnd.randrange(40, 400)
                        f.write(f"chr1\t{p}\t.\tA\t{a}\t.\tPASS\tAF={p % 97 / 100};pad={pad}\n")
            subprocess.run(['bgzip', '-f', d / 't.vcf'], check=True)
            subprocess.run(['tabix', '-p', 'vcf', d / 't.vcf.gz'], check=True)
            path = str(d / 't.vcf.gz')
            ioff = _linear_index((d / 't.vcf.gz.tbi').read_bytes())
            probe = (rnd.sample(pos, 40) + [p + 1 for p in rnd.sample(pos, 10) if p + 1 not in pos] + [pos[0], pos[-1]]
                     + [pos[i + k] for i in rnd.sample(range(0, 59000, 997), 8) for k in (0, 1)])
            for p in probe:
                want = subprocess.run(['tabix', path, f'chr1:{p}-{p}'], capture_output=True, text=True).stdout
                want = [ln for ln in want.splitlines() if ln.split('\t')[1] == str(p)]
                got = [ln.decode() for ln in _at(path, ioff, p)]
                assert got == want, (p, [x[:60] for x in got], [x[:60] for x in want])
            size = os.path.getsize(path)  # reading from any byte offset yields only complete records
            for off in rnd.sample(range(size - 1000), 40):
                ln = next(_lines(path, off, chunk=1 << 15), b'chr1\t')
                assert ln.startswith(b'chr1\t') and ln.count(b'\t') == 7, (off, ln[:60])
            assert next(_lines(path, 0, 0)) == b'##fileformat=VCFv4.2'  # header read (ld_inflation)
            return f'{len(probe)} positions match tabix; 40 random offsets yield whole records, also inside long ones'
        finally:
            for f in d.iterdir():
                f.unlink()
            d.rmdir()

    def toy_scoring() -> None:
        t = {('1', 10, 'A', 'G'): (True, 0.5, {'mid': 0.2, 'nfe': 0.4}, {'mid': 300, 'nfe': 60000}),
             ('2', 20, 'C', 'T'): (False, -1.0, {'mid': 0.5, 'nfe': 0.1}, {'mid': 300, 'nfe': 60000}),
             ('X', 30, 'G', 'A'): (True, 2.0, {'mid': 0.3, 'nfe': 0.3}, {'mid': 300, 'nfe': 60000})}
        male = lambda c, p: 1 if c == 'X' else 2
        d = {('1', 10, 'A', 'G'): 2, ('2', 20, 'C', 'T'): 1, ('X', 30, 'G', 'A'): 1}
        assert abs(_raw(t, d, male) - (0.5 * 2 - 1.0 * (2 - 1) + 2.0 * 1)) < 1e-12
        st = _stats(t, None, male)
        assert abs(st['mid'][0] - (2 * 0.2 * 0.5 + 2 * 0.5 * -1.0 + 1 * 0.3 * 2.0)) < 1e-12
        assert abs(st['mid'][1] ** 2 - (2 * .2 * .8 * .25 + 2 * .5 * .5 * 1 + .3 * .7 * 4)) < 1e-12
        assert _certified({'state': 'alt', 'filter': 'PASS', 'dosage': 1, 'dp': 30}, False) == 1
        assert _certified({'state': 'alt', 'filter': 'PASS', 'dosage': 1, 'dp': 5}, True) is None
        assert _certified({'state': 'other', 'filter': 'PASS', 'dosage': 0, 'dp': 30}, True) == 0
        assert _certified({'state': 'other', 'filter': 'PASS', 'dosage': 0, 'dp': 30}, False) is None
        assert _certified({'state': 'ref', 'filter': 'FAIL', 'dosage': 0, 'dp': 30}, True) is None
        assert _certified({'state': 'nocall', 'dosage': None}, True) is None
        assert _certified({'state': 'ref', 'filter': '.', 'dosage': 0, 'dp': 12}, True) == 0  # unfiltered gVCFs
        assert _certified({'state': 'alt', 'filter': 'PASS', 'dosage': 2, 'dp': None}, True) == 2  # no depth field
        assert _certified({'state': 'ref', 'filter': 'PASS', 'dosage': 0, 'dp': 0}, True) is None
        assert abs(_stats(t, None, male, 1.5)['mid'][1] ** 2 - 1.5 * st['mid'][1] ** 2) < 1e-12  # LD factor

    def edge_cases() -> str:
        class Stub:  # a genome with nothing called, and a man with one X site
            sex, ploidy = 'male', staticmethod(lambda c, p: 1 if c == 'X' else 2)
        s = next(x for x in catalog()['scores'] if x['id'] == 'PGS000662')
        t = _table(s['id'])
        item = _score(cast(core.Genome, Stub()), s, t, {x: {'state': 'nocall', 'dosage': None} for x in t}, 'mid')
        assert not item['assessed'] and item['z_mid'] is None and item['band'] is None and item['risk'] is None, item
        assert item['interpretation'].startswith('Not assessed'), item['interpretation']
        ok = {x: {'state': 'ref', 'dosage': 0, 'filter': 'PASS', 'dp': 30} for x in t}
        item = _score(cast(core.Genome, Stub()), s, t, ok, 'mid')
        assert item['assessed'] and item['risk'] and item['band'], item
        x_sites = [x for x in t if x[0] == 'X']
        hom_ref = sum(w for x in x_sites for e, w, *_ in [t[x]] if not e)  # men carry 1 copy of each X allele
        assert abs(score_dosages(s['id'], {x: 0 for x in x_sites}, Stub.ploidy) - hom_ref) < 1e-12
        tables, rnd, fits = {x['id']: _table(x['id']) for x in catalog()['scores']}, random.Random(4), []
        sites = {x: v for tb in tables.values() for x, v in tb.items() if x[0] != 'X'}
        for flip in (False, True):  # a Middle Eastern-like genome, and one from 'mirror' frequencies
            sim = {x: (rnd.random() < abs(flip - af['mid'])) + (rnd.random() < abs(flip - af['mid']))
                   for x, (e, w, af, an) in sites.items()}
            calls = {x: {'state': 'alt' if sim.get(x) else 'ref', 'dosage': sim.get(x), 'filter': 'PASS', 'dp': 30}
                     for tb in tables.values() for x in tb}
            fits.append(_closest_group(cast(core.Genome, Stub()), {k: {x: v for x, v in tb.items() if x in sites}
                                                                  for k, tb in tables.items()}, calls))
        assert fits[0][0] == 'mid' and abs(fits[0][3]) < 3 and fits[1][3] < -15, fits

        class NoBlocks(Stub):  # a gVCF whose reference blocks are missing or not recognised: only ALT calls
            meta = {'gvcf': True}

            def genotypes(self, sites: Iterable[core.Site], min_dp: int = 0) -> dict[core.Site, dict[str, Any]]:
                return {x: {'state': 'alt', 'dosage': 1, 'filter': 'PASS', 'dp': 30} for x in sites}
        assert run(cast(core.Genome, NoBlocks()))['scores'] == [] and \
            run(cast(core.Genome, type('VCF', (Stub,), {'meta': {}})()))['scores'] == []
        return (f"empty genome -> not assessed; {len(x_sites)} X sites scored as one copy in men; ancestry fit z "
                f"{fits[0][3]} (simulated MID) vs {fits[1][3]} (mismatched); no blocks -> not assessed")

    def simulated_population() -> str:
        t = _table('PGS000868')
        rnd = random.Random(3)
        st = _stats(t)['mid']
        zs = []
        for _ in range(2000):
            d = {s: (rnd.random() < af['mid']) + (rnd.random() < af['mid']) for s, (e, w, af, an) in t.items()}
            zs.append((_raw(t, d) - st[0]) / st[1])
        m, sd = statistics.mean(zs), statistics.stdev(zs)
        assert abs(m) < 0.08 and 0.93 < sd < 1.07, (m, sd)
        return f'HWE simulation z mean {m:+.3f}, sd {sd:.3f}'

    def simulated_trios() -> str:
        t = list(_table('PGS000004').values())
        rnd = random.Random(5)
        zs = []
        for _ in range(1500):
            rows = []
            for e, w, af, an in t:
                p = af['mid']
                f = [rnd.random() < p, rnd.random() < p]
                m = [rnd.random() < p, rnd.random() < p]
                rows.append((w if e else -w, (rnd.choice(f) + rnd.choice(m), sum(f), sum(m)), p if e else 1 - p))
            zs.append(_trio(rows)['mendel_z'])
        m, sd = statistics.mean(zs), statistics.stdev(zs)
        assert abs(m) < 0.08 and 0.93 < sd < 1.07, (m, sd)
        return f'child - mid-parent: mendel_z mean {m:+.3f}, sd {sd:.3f}'

    def risk_band() -> str:
        for odds, base in ((1.61, 0.13), (2.04, 0.132), (1.21, 0.2)):
            avg = sum(wt * risk(x, odds, base) for x, wt in _GRID)
            assert abs(avg - base) < 1e-4, (odds, base, avg)
            assert risk(-1, odds, base) < risk(0, odds, base) < base < risk(1, odds, base)
        return f'top 5% (z=1.645) breast: {100 * risk(1.645, 1.61, 0.13):.1f}% vs 13.0% average'

    def kb_sites() -> str:
        rows = []
        for s in catalog()['scores']:
            m = _meta(s['id'])
            assert m['n_variants'] == s['variants'], (s['id'], m['n_variants'])
            assert m['n_used'] >= 0.85 * m['n_variants'], (s['id'], m['n_used'], m['dropped'])
            rows.append(f"{s['id']} {m['n_used']}/{m['n_variants']}")
        sample = random.Random(1).sample([x for s in catalog()['scores'] for x in _table(s['id'])], 150)
        for c, p, r, a in sample:
            assert core.refseq(c, p, p + len(r) - 1) == r, (c, p, r)
        sites = load('PGS000868')  # the couple-module API
        ref = reference('PGS000868')
        assert set(ref) == {'group', 'mean', 'sd', 'se', 'ld'} and ref['sd'] > 0
        hom_ref = {s: 0 for s, e, w in sites}
        assert abs(score_dosages('PGS000868', hom_ref) - sum(2 * w for s, e, w in sites if not e)) < 1e-9
        part = {s: (None if i % 3 == 0 else 1) for i, (s, e, w) in enumerate(sites)}
        called = [s for s, d in part.items() if d is not None]
        r = reference('PGS000868', called)
        assert abs(zscore('PGS000868', part) - (score_dosages('PGS000868', part) - r['mean']) / r['sd']) < 1e-9
        lds = {s['id']: s.get('ld') for s in catalog()['scores']}
        assert all(v and v['ratio'] >= 1 - 3 * v['se'] for v in lds.values()), lds
        dense = 'PGS003866'
        assert abs(reference(dense)['sd'] - _stats(_table(dense))['mid'][1] * math.sqrt(lds[dense]['ratio'])) < 1e-12
        return ('; '.join(rows) + '; 150 random REF alleles match the reference; API shapes ok; LD variance factors ' +
                ', '.join(f"{k} {v['ratio']:.2f}" for k, v in lds.items()))

    def frequencies_agree() -> str:
        out = []
        for sid in ('PGS000004', 'PGS000115', 'PGS000662', 'PGS002280'):
            hm, rows = _parse(DIR / Path(PGS.format(sid)).name)
            eaf = {}
            for c, p, ea, oas, w, f in rows:
                if f is not None:
                    eaf.setdefault((c, p), []).append((ea, f))
            xs, ys = [], []
            for (c, p, r, a), (e, w, af, an) in _table(sid).items():
                for ea, f in eaf.get((c, p), eaf.get((c, p + 1), [])):
                    xs.append(f)
                    ys.append(af['nfe'] if e else 1 - af['nfe'])
            r = statistics.correlation(xs, ys)
            assert r > 0.9, (sid, r)
            out.append(f'{sid} r={r:.3f} (n={len(xs)})')
        return 'file vs gnomAD NFE effect-allele frequency: ' + ', '.join(out)

    def genome_results() -> str:
        out = []
        for g in core.genomes():
            res = g.result('prs')
            assert res and 'error' not in res, (g.id, res and res.get('error'))
            for x in res['scores']:
                assert x['assessed'] and x['coverage_var'] >= 0.85 and x['coverage'] >= 0.6, (g.id, x['id'], x['coverage_var'])
                assert abs(x['z_mid']) < 5 and abs(x['z_nfe']) < 5, (g.id, x['id'], x['z_mid'], x['z_nfe'])
                assert x['sensitive'] and x['evidence'] in ('moderate', 'limited') and x['interpretation']
                assert (x['band'] is None) == (not x['applicable'])
                assert (x['risk'] is None) == (x['kind'] != 'disease' or not x['applicable'])
                if x['risk']:
                    lo, hi = x['risk']['range_pct']
                    assert lo <= x['risk']['risk_pct'] <= hi, (g.id, x['id'], x['risk'])
                    named = x['trait'] in res['summary'].split('Not assessed')[0]  # summary lists exactly the
                    assert named == (x['band'] != 'about average'), (g.id, x['trait'], x['band'])  # non-average bands
            out.append(f"{g.id} {res['reference']['group']} cov {min(x['coverage'] for x in res['scores']):.2f}-"
                       f"{max(x['coverage'] for x in res['scores']):.2f}")
        assert out, 'no analysed genomes'
        return '; '.join(out)

    def family() -> str:
        rows = family_check()
        if not rows:
            return 'skipped: no trio among the imported genomes'
        sites = sum(r['sites'] for r in rows)
        errors = sum(r['mendel_errors'] for r in rows)
        zs = [r['mendel_z'] for r in rows if r['mendel_z'] is not None]
        assert errors / sites < 0.02, (errors, sites)
        assert all(abs(z) < 4 for z in zs), zs
        chi = statistics.mean(z * z for z in zs)
        assert 0.3 < chi < 2.5, chi
        for r in rows:
            print(f"     {r['child']:8s} {r['trait'][:28]:28s} sites {r['sites']:6d}  child-midparent "
                  f"{r['diff_sd']:+.2f} SD  mendel_z {r['mendel_z']:+.2f}")
        return (f'{len(rows)} child x score pairs, Mendelian errors {errors}/{sites} ({errors / sites:.2%}), '
                f'mean mendel_z^2 {chi:.2f} (expected ~1)')

    for name, fn in (('SNV orientation and strand flips', orientation),
                     ('indel candidates and left-alignment', indel_normalisation),
                     ('remote BGZF reader vs tabix (local file)', bgzf_reader),
                     ('toy scoring and certification', toy_scoring),
                     ('edge cases: nothing called, male X', edge_cases),
                     ('analytic reference vs simulated population', simulated_population),
                     ('Mendelian sampling vs simulated trios', simulated_trios),
                     ('risk band calibration', risk_band),
                     ('knowledge base sites', kb_sites),
                     ('allele frequencies agree with score files', frequencies_agree),
                     ('per-genome results', genome_results),
                     ('family: children vs mid-parent', family)):
        check(name, fn)
    print(f"{'PASS' if all(results) else 'FAIL'} prs self-check: {sum(results)}/{len(results)}")
    return all(results)


if __name__ == '__main__':
    raise SystemExit(0 if _selfcheck() else 1)
