"""Ancestry: supervised admixture proportions against present-day regional reference clusters.

Reference panel. Allen Ancient DNA Resource (AADR) v66.p1, Human Origins `compatibility_HO` SNP set
(Harvard Dataverse doi:10.7910/DVN/FFIDCW, CC0-1.0). Only PRESENT-DAY individuals are used (annotation
`Date mean in BP` == 0); ancient samples, non-human rows, AADR outlier/QC/duplicate labels
(`Ignore_*`, `_outlier`, `-o*`, `-QCremove`, `-Dup`, `-Discovery`, `-Relative`) and recently
cross-regional admixed panels are excluded, and individuals present several times (`.HO` / `.DG`) are
collapsed to one representation per `Individual ID`. The remaining individuals are pooled into 16
geographic clusters; the exact label membership, the inclusion rule and every exclusion with its reason
live in `mendel/data/ancestry_clusters.json`. Group labels are AADR's own sampling labels: they are
never shown to the user, and nothing in the result is keyed by religion, ethnicity or nationality.

Method. AADR ships hg19 coordinates, so each SNP is lifted to GRCh38 with the UCSC
`hg19ToHg38.over.chain.gz` chain, parsed here (no external liftover tool): a SNP is kept only when it
maps to a unique position on the same autosome. REF/ALT and strand are then resolved against
`resources/ref/GRCh38.fa.gz`. A/T and C/G SNPs are refused, and for every other SNP the two recorded
alleles and their two complements are four distinct bases, so the reference base settles both the
strand and which allele is REF - but by the same token that lookup can never fail, and it is an
orientation decision rather than a check on the position (see `_sites`). The liftover is instead
verified independently in the self-check, against rsID positions in the knowledge base that did not
come from the chain file. Allele counts per cluster are computed by reading only the byte ranges of
the needed individuals out of the transposed `.geno` file, which is then discarded - the kept artefact
is `resources/ancestry/panel.tsv.gz`, whose header also records, per cluster, which countries the
reference individuals were recorded from, so the user-facing descriptions stay auditable. Sites are
thinned to the most informative SNP (cluster-frequency Fst) per 50 kb window.

A person is genotyped with `Genome.genotypes(..., min_dp=8)` on certified calls only (PASS variant
calls and covered gVCF reference blocks); no-calls are dropped and never imputed. Cluster proportions
come from an EM fit of the standard admixture likelihood - allele i of the person is drawn from cluster
k with probability q_k, so g_i ~ Binomial(2, sum_k q_k f_ki) - with a 0.5 pseudocount on the reference
allele counts. Confidence intervals are 5th/95th percentiles over 50 block-bootstrap replicates that
resample 5 Mb blocks of the genome with replacement. Components below 1% are pooled into
"other / unresolved".

Result keys (results/ancestry.json), besides summary / limitations / sources:
  components: [{cluster, proportion, ci_low, ci_high, description}] - proportions sum to 1 including
              the final "other / unresolved" row; `description` names the countries the reference
              samples were collected in. Also exposed as `items`.
  pca:        {axes: {x, y, note}, reference: [{cluster, x, y}], person: {x, y}} - 2-D PCA of the
              cluster allele-frequency profiles over the SNPs this person had called, with the person
              projected onto the same axes. None when too few sites were called.
  panel:      {name, version, licence, url, build, n_snps (used for this person), n_snps_panel,
              clusters: [{cluster, n_individuals}]}
  calls:      {sites, called, call_rate, blocks, orientation_r} - panel sites offered, certified calls
              used, the number of 5 Mb bootstrap blocks they fall in, and the correlation between the
              person's own allele frequencies and the panel's worldwide mean (a guard against a panel
              built the wrong way round; it should be strongly positive).
  fit:        {rounds, bootstrap_rounds_max, replicates, loglik_per_site, seconds}

`python3 -m mendel.ancestry` self-checks: it rebuilds nothing, re-verifies the liftover against rsID
positions the chain file did not supply, audits every user-facing cluster description against the
countries its reference individuals were actually recorded from, simulates genomes from known cluster
mixtures and checks the EM recovers them, re-checks the panel's allele orientation on the saved
results, and reports child-versus-parent-average consistency across the imported family.
"""
import bisect
import csv
import gzip
import hashlib
import http.client
import itertools
import json
import math
import random
import re
import sqlite3
import tempfile
import time
import urllib.request
from collections.abc import Callable, Iterable
from operator import itemgetter, mul
from pathlib import Path
from typing import Any

from . import core, kb

DIR = core.RES / 'ancestry'
PANEL = DIR / 'panel.tsv.gz'
SRC = DIR / 'src'
DEFS = Path(__file__).parent / 'data' / 'ancestry_clusters.json'

DATAVERSE = 'https://dataverse.harvard.edu/api/access/datafile/'
# AADR v66.p1 compatibility_HO: same 27,594 individuals and annotations as the full HO panel
# (identical .ind/.anno md5s) at 276,725 of its 584,131 SNPs, for less than half the download.
AADR = {'ind': (13994523, 'a14985ffae6dd33a00f4fd5bfefe58c5'),
        'snp': (13994524, '900b317b81b249593b20b2fe15dcbf70'),
        'anno': (13994525, '548b011b4adbcd46f0ff66b957c59c3f')}
AADR_GENO = 13994522
AADR_DOI = 'https://doi.org/10.7910/DVN/FFIDCW'
AADR_VERSION = 'v66.p1 (Dataverse version 14.0, 2026-06-08)'
CHAIN_URL = 'https://hgdownload.soe.ucsc.edu/goldenPath/hg19/liftOver/hg19ToHg38.over.chain.gz'

WINDOW = 50_000          # thinning: keep the most informative SNP per 50 kb
BLOCK = 5_000_000        # block bootstrap unit
REPLICATES = 50
MIN_DP = 8               # certified reference blocks, as elsewhere in Mendel
PSEUDO = 0.5             # pseudocount on each allele of each cluster's counts
MIN_REPORT = 0.01        # components below this are pooled as "other / unresolved"
MIN_SITES = 5_000
OTHER = 'other / unresolved'
COMPLEMENT = str.maketrans('ACGT', 'TGCA')
Chain = dict[str, tuple[list[int], list[int], list[int], list[str], list[int], int]]  # see _chain()


# ------------------------------------------------------------------ reference panel

UA = {'User-Agent': 'Mendel/1.0 (local-first personal genome app)'}


def _open(url: str, extra: dict[str, str] | None = None) -> http.client.HTTPResponse:
    """urlopen with a User-Agent: Harvard Dataverse answers 403 without one."""
    return urllib.request.urlopen(urllib.request.Request(url, headers={**UA, **(extra or {})}),
                                  timeout=600)


def _fetch(url: str, dest: str | Path) -> Path:
    """kb.fetch, but with the User-Agent Dataverse insists on: cached, atomic download."""
    dest = Path(dest)
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + '.part')
    print(f'downloading {url}')
    with _open(url) as r, open(tmp, 'wb') as f:
        while chunk := r.read(1 << 22):
            f.write(chunk)
    tmp.replace(dest)
    return dest


def _src(name: str) -> Path:
    """Download one small AADR metadata file (md5-checked) into resources/ancestry/src/."""
    fid, md5 = AADR[name]
    dest = _fetch(DATAVERSE + str(fid), SRC / f'compatibility_HO.{name}')
    h = hashlib.md5()
    with open(dest, 'rb') as f:
        while chunk := f.read(1 << 22):
            h.update(chunk)
    if h.hexdigest() != md5:
        dest.unlink()
        raise RuntimeError(f'AADR {name}: md5 {h.hexdigest()} != {md5}')
    return dest


def _defs() -> dict[str, Any]:
    return json.loads(DEFS.read_text())


def _label_cluster(defs: dict[str, Any]) -> tuple[dict[str, str], dict[str, str], re.Pattern[str]]:
    """{AADR group label: cluster}, {label: exclusion reason} and the outlier-suffix pattern."""
    table = {L: c['cluster'] for c in defs['clusters'] for L in c['aadr_labels']}
    excl = {L: e['reason'] for e in defs['excluded'] for L in e['aadr_labels']}
    return table, excl, re.compile(defs['excluded_by_pattern']['pattern'])


def _members() -> tuple[list[tuple[int, str]], list[str], dict[str, int], dict[str, dict[str, int]], int]:
    """Reference individuals to use: [(row index in .geno, cluster)], counts, and sampling places.

    Present-day only, QC/outlier labels and cross-regionally admixed panels dropped, one row per
    `Individual ID` (the one with the most SNPs hit), pooled into the clusters of ancestry_clusters.json.
    `places` is {cluster: {AADR political entity: individuals}} and is carried into the panel metadata so
    the user-facing cluster descriptions can be audited afterwards without the annotation file.
    """
    defs = _defs()
    table, excl, outlier = _label_cluster(defs)
    split = re.compile(r'[-_]\d+$')          # AADR family splits: Yakut_1-1, Cypriot-2, Mixtec_1

    def cluster(label: str) -> str | None:
        for _ in range(3):                   # the base label, then up to two split suffixes removed
            if label in table:
                return table[label]
            if label in excl or outlier.search(label):
                return None
            stripped = split.sub('', label)
            if stripped == label:
                return None
            label = stripped
        return None

    rows = [ln.split() for ln in _src('ind').read_text().splitlines()]
    meta = {}
    with open(_src('anno'), encoding='utf8', errors='replace') as f:
        r = csv.reader(f, delimiter='\t')
        next(r)
        for a in r:
            if a:
                meta[a[0]] = a
    best = {}
    for i, (gid, _sex, label) in enumerate(rows):
        a = meta.get(gid)
        if a is None or a[21] == 'Reference Genome' or a[16] == '..':
            continue
        try:
            if float(a[10]) != 0:            # Date mean in BP: 0 == present-day
                continue
        except ValueError:
            continue
        c = cluster(label)
        if c is None:
            continue
        try:
            n = int(a[29].replace(',', ''))  # SNPs hit on the compatibility_HO set
        except ValueError:
            n = -1
        key = a[2]                           # Individual ID: .HO and .DG share it
        if key not in best or n > best[key][2]:
            best[key] = (i, c, n, a[16])     # a[16] = Political Entity
    members = sorted((i, c) for i, c, _n, _e in best.values())
    counts, places = {}, {}
    for _i, c, _n, entity in best.values():
        counts[c] = counts.get(c, 0) + 1
        p = places.setdefault(c, {})
        p[entity] = p.get(entity, 0) + 1
    order = [c['cluster'] for c in defs['clusters']]
    return members, order, counts, places, len(rows)


def _chain() -> Chain:
    """Parse the UCSC hg19->GRCh38 chain into per-autosome blocks sorted by hg19 start.

    Returns {chrom: ([t_start], [size], [q_start], [strand], [q_size], max_size)}. Only blocks that
    stay on the same primary autosome are kept; alt/random contigs and cross-chromosome chains are
    dropped, and positions covered by more than one block are rejected at lookup time.
    """
    path = _fetch(CHAIN_URL, SRC / 'hg19ToHg38.over.chain.gz')
    out = {}
    t_pos = q_pos = 0
    keep = False
    chrom = strand = None
    q_size = 0
    with gzip.open(path, 'rt') as f:
        for ln in f:
            p = ln.split()
            if not p:
                continue
            if p[0] == 'chain':
                _, _score, t_name, _t_size, _t_strand, t_start, _t_end, q_name, qs, q_strand, q_start, _q_end = p[:12]
                chrom = t_name[3:] if t_name.startswith('chr') else t_name
                keep = chrom in core.AUTOSOMES and q_name == t_name
                strand, q_size = q_strand, int(qs)
                t_pos, q_pos = int(t_start), int(q_start)
                continue
            size = int(p[0])
            if keep and size:
                b = out.setdefault(chrom, ([], [], [], [], [], [0]))
                b[0].append(t_pos)
                b[1].append(size)
                b[2].append(q_pos)
                b[3].append(strand)
                b[4].append(q_size)
                b[5][0] = max(b[5][0], size)
            if len(p) >= 3:
                t_pos += size + int(p[1])
                q_pos += size + int(p[2])
    for chrom, b in out.items():
        order = sorted(range(len(b[0])), key=b[0].__getitem__)
        pick = itemgetter(*order)
        out[chrom] = tuple(list(pick(x)) for x in b[:5]) + (b[5][0],)
    return out


def _lift(chain: Chain, chrom: str, pos: int) -> tuple[int, str] | None:
    """hg19 1-based position -> (GRCh38 position, strand) or None when absent or ambiguous."""
    b = chain.get(chrom)
    if not b:
        return None
    starts, sizes, qstarts, strands, qsizes, longest = b
    p0 = pos - 1
    hit = None
    i = bisect.bisect_right(starts, p0) - 1
    while i >= 0 and starts[i] > p0 - longest:
        if starts[i] <= p0 < starts[i] + sizes[i]:
            q0 = qstarts[i] + (p0 - starts[i])
            got = (qsizes[i] - q0, '-') if strands[i] == '-' else (q0 + 1, '+')
            if hit is not None and hit != got:
                return None                  # two chains disagree: drop the SNP
            hit = got
        i -= 1
    return hit


def _ref_bases(sites: Iterable[tuple[str, int]]) -> dict[tuple[str, int], str]:
    """Reference base at many (chrom, pos) in one samtools pass (the batched form of core.refseq)."""
    out = {}
    with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as t:
        for c, p in sites:
            t.write(f'{c}:{p}-{p}\n')
    try:
        key = None
        for ln in core.lines(['samtools', 'faidx', core.REF, '-r', t.name]):
            if ln.startswith('>'):           # '>1:12345-12345'; samtools skips regions it rejects
                chrom, _, span = ln[1:].partition(':')
                key = (chrom, int(span.split('-')[0]))
            elif key:
                out[key] = ln.strip().upper()
    finally:
        Path(t.name).unlink()
    return out


def _sites(chain: Chain) -> tuple[list[tuple[int, str, int, str, str, str, bool]], dict[str, int], dict[str, int]]:
    """Panel SNPs lifted to GRCh38, with REF/ALT and strand resolved against the reference.

    Returns ([(snp row index, chrom, pos, ref, alt, rsid, swap)], dropped, resolved) where `swap` is
    True when the AADR genotype code (copies of .snp allele 1) counts the GRCh38 ALT rather than the
    REF allele.

    What the reference lookup can and cannot do. For a SNP that is not A/T or C/G, the two .snp
    alleles and their two complements are four *distinct* bases, i.e. all of A/C/G/T - so the
    reference base always matches exactly one of them and tells us unambiguously both the strand and
    which allele is REF. The flip side is that this lookup can never reject a SNP: it is an
    orientation decision, not a position check, and a SNP lifted to the wrong place would still be
    "verified" here. `resolved` therefore records how the orientation came out (how many needed the
    REF/ALT swap, how many needed the strand flip), and the liftover itself is checked independently
    in the self-check against rsID positions held in the knowledge base.
    """
    raw, drop = [], {'non-autosomal': 0, 'no unique liftover': 0, 'ambiguous (A/T or C/G)': 0}
    flipped = 0
    for i, ln in enumerate(_src('snp').read_text().splitlines()):
        rsid, chrom, _cm, pos, a1, a2 = ln.split()
        if chrom not in core.AUTOSOMES:
            drop['non-autosomal'] += 1
            continue
        if a1 + a2 in ('AT', 'TA', 'CG', 'GC'):
            drop['ambiguous (A/T or C/G)'] += 1   # HO has none by design; refuse them anyway
            continue
        lifted = _lift(chain, chrom, int(pos))
        if lifted is None:
            drop['no unique liftover'] += 1
            continue
        p38, strand = lifted
        if strand == '-':
            a1, a2 = a1.translate(COMPLEMENT), a2.translate(COMPLEMENT)
            flipped += 1
        raw.append((i, chrom, p38, a1, a2, rsid))
    bases = _ref_bases([(r[1], r[2]) for r in raw])
    sites = []
    drop['reference base not A/C/G/T'] = 0
    resolved = {'as recorded': 0, 'ref/alt swapped': 0, 'strand flipped': 0,
                'strand flipped and ref/alt swapped': 0, 'reverse-strand liftover blocks': flipped}
    for i, chrom, pos, a1, a2, rsid in raw:
        b = bases.get((chrom, pos), '')
        if b == a1:
            sites.append((i, chrom, pos, a1, a2, rsid, False))
            resolved['as recorded'] += 1
        elif b == a2:                        # REF and ALT swapped between builds
            sites.append((i, chrom, pos, a2, a1, rsid, True))
            resolved['ref/alt swapped'] += 1
        else:
            flip = (a1.translate(COMPLEMENT), a2.translate(COMPLEMENT))
            if b == flip[0]:
                sites.append((i, chrom, pos, flip[0], flip[1], rsid, False))
                resolved['strand flipped'] += 1
            elif b == flip[1]:
                sites.append((i, chrom, pos, flip[1], flip[0], rsid, True))
                resolved['strand flipped and ref/alt swapped'] += 1
            else:                            # only an N (or other non-base) can land here
                drop['reference base not A/C/G/T'] += 1
    sites.sort(key=lambda s: (core.AUTOSOMES.index(s[1]), s[2]))
    return sites, drop, resolved


def _geno_header() -> tuple[int, int, int]:
    """(n_individuals, n_snps, record length) from the first bytes of the transposed .geno file."""
    with _open(DATAVERSE + str(AADR_GENO), {'Range': 'bytes=0-47'}) as resp:
        head = resp.read(48)
    if not head.startswith(b'TGENO'):
        raise RuntimeError(f'AADR .geno is not in transposed packed format: {head[:16]!r}')
    nind, nsnp = (int(x) for x in head[5:].split(None, 2)[:2])
    return nind, nsnp, max(48, -(-nsnp // 4))


def _ranges(members: list[tuple[int, str]], rlen: int, gap: int = 64) -> list[tuple[int, int, int, int]]:
    """Byte ranges covering the wanted individual records, coalescing runs separated by <= gap rows."""
    idx = [i for i, _c in members]
    spans, start, prev = [], idx[0], idx[0]
    for x in idx[1:]:
        if x - prev <= gap + 1:
            prev = x
            continue
        spans.append((start, prev))
        start = prev = x
    spans.append((start, prev))
    return [(a, b, 48 + a * rlen, 48 + (b + 1) * rlen - 1) for a, b in spans]


EXPAND = [bytes(((b >> 6) & 3, (b >> 4) & 3, (b >> 2) & 3, b & 3)) for b in range(256)]
DOSE = (0, 1, 2, 0)      # copies of .snp allele 1; 3 = missing
CALLED = (2, 2, 2, 0)


def _counts(sites: list[tuple[int, str, int, str, str, str, bool]], members: list[tuple[int, str]], order: list[str],
            log: Callable[[str], None] = print) -> dict[str, tuple[list[int], list[int]]]:
    """Per-cluster allele counts at `sites`, read from byte ranges of the AADR .geno file.

    Returns {cluster: ([alt copies], [called alleles])} in GRCh38 ALT orientation. Only the records of
    the wanted individuals are transferred; nothing from the .geno file is kept afterwards.
    """
    nind, nsnp, rlen = _geno_header()
    if (nind, nsnp) != (len(_src('ind').read_text().splitlines()),
                        len(_src('snp').read_text().splitlines())):
        raise RuntimeError('AADR .geno dimensions disagree with the .ind/.snp files')
    pick = itemgetter(*[s[0] for s in sites])
    swap = [s[6] for s in sites]
    n = len(sites)
    acc = {c: ([0] * n, [0] * n, [0]) for c in order}     # alt copies, exceptions, whole-record base
    want = dict(members)
    spans = _ranges(members, rlen)
    log(f'ancestry: reading {sum(b - a + 1 for a, b, _, _ in spans)} records '
        f'({sum(hi - lo + 1 for _, _, lo, hi in spans) / 1e6:.0f} MB) in {len(spans)} ranges')
    done = 0
    for a, _b, lo, hi in spans:
        with _open(DATAVERSE + str(AADR_GENO), {'Range': f'bytes={lo}-{hi}'}) as resp:
            with tempfile.TemporaryFile() as tmp:                 # span to disk, then row by row
                while chunk := resp.read(1 << 22):
                    tmp.write(chunk)
                rows = tmp.seek(0, 2) // rlen
                for row in range(a, a + rows):
                    tmp.seek((row - a) * rlen)
                    c = want.get(row)
                    if c is None:
                        continue
                    sel = pick(b''.join(map(EXPAND.__getitem__, tmp.read(rlen))))
                    alt, exc, base = acc[c]
                    if 3 in sel:                                  # rare: patch the missing sites up
                        acc[c] = ([x + DOSE[g] for x, g in zip(alt, sel)],
                                  [e + CALLED[g] for e, g in zip(exc, sel)], base)
                    else:
                        acc[c] = ([x + g for x, g in zip(alt, sel)], exc, base)
                        base[0] += 2
                    done += 1
                    if done % 1000 == 0:
                        log(f'ancestry:   {done}/{len(members)} individuals')
    if done != len(members):                 # a short/truncated range response would otherwise
        raise RuntimeError(f'AADR .geno: read {done} of {len(members)} wanted individual records; '
                           f'the panel would silently claim more reference people than it holds')
    out = {}
    for c, (a1, exc, base) in acc.items():
        total = [base[0] + e for e in exc]
        # `swap` means .snp allele 1 is the GRCh38 ALT, so its count is already the ALT count;
        # otherwise allele 1 is the REF and the ALT count is what is left of the called alleles.
        out[c] = ([x if s else t - x for x, t, s in zip(a1, total, swap)], total)
    return out


def _fst(freqs: list[float], k: int) -> float:
    """Nei's G_ST across clusters at one site, weighting every cluster equally."""
    bar = sum(freqs) / k
    if bar <= 0 or bar >= 1:
        return 0.0
    return sum((f - bar) ** 2 for f in freqs) / (k * bar * (1 - bar))


def build_panel(log: Callable[[str], None] = print) -> dict[str, Any]:
    """Download what is needed from AADR, compute cluster allele frequencies, write the panel, clean up.

    Peak extra disk is the ~0.6 GB of .geno records actually needed plus the ~35 MB of metadata; the
    .geno bytes live in a temporary file that is removed as each range finishes.
    """
    if PANEL.exists():
        return panel()[0]
    t0 = time.time()
    DIR.mkdir(parents=True, exist_ok=True)
    members, order, counts, places, n_rows = _members()
    log(f'ancestry: {len(members)} present-day reference individuals of {n_rows} AADR rows, '
        f'{len(order)} clusters')
    sites, drop, resolved = _sites(_chain())
    log(f'ancestry: {len(sites)} SNPs lifted to GRCh38; dropped {drop}; orientation {resolved}')
    counted = _counts(sites, members, order, log)

    rows = []
    for j, (_i, chrom, pos, ref, alt, rsid, _swap) in enumerate(sites):
        cells, freqs, ok = [], [], True
        for c in order:
            alt_n, tot_n = counted[c][0][j], counted[c][1][j]
            if tot_n < counts[c]:            # < 50% of the cluster called: unusable site
                ok = False
                break
            cells.append(f'{alt_n},{tot_n}')
            freqs.append((alt_n + PSEUDO) / (tot_n + 2 * PSEUDO))
        if not ok:
            continue
        bar = sum(freqs) / len(freqs)
        if min(bar, 1 - bar) < 0.02:         # near-fixed worldwide: carries no cluster information
            continue
        rows.append((chrom, pos, ref, alt, rsid, _fst(freqs, len(order)), cells))

    kept, best = [], {}
    for r in rows:                           # most informative SNP per 50 kb window
        key = (r[0], r[1] // WINDOW)
        if key not in best or r[5] > best[key][5]:
            best[key] = r
    kept = sorted(best.values(), key=lambda r: (core.AUTOSOMES.index(r[0]), r[1]))
    log(f'ancestry: {len(kept)} SNPs kept of {len(rows)} usable ({WINDOW // 1000} kb thinning)')

    meta = {'name': 'AADR Human Origins (compatibility_HO), present-day individuals',
            'version': AADR_VERSION, 'licence': 'CC0 1.0', 'url': AADR_DOI,
            'build': 'GRCh38 (lifted from hg19 with UCSC hg19ToHg38.over.chain.gz)',
            'n_snps': len(kept), 'thinning_bp': WINDOW, 'pseudocount': PSEUDO,
            'clusters': [{'cluster': c, 'n_individuals': counts[c],
                          'places': dict(sorted(places[c].items(), key=lambda kv: -kv[1]))}
                         for c in order],
            'dropped_snps': drop, 'orientation': resolved, 'built': time.strftime('%Y-%m-%d'),
            'seconds': round(time.time() - t0, 1)}
    tmp = PANEL.with_suffix('.part')
    with gzip.open(tmp, 'wt') as f:
        f.write('#panel ' + json.dumps(meta) + '\n')
        f.write('#chrom\tpos\tref\talt\trsid\tfst\t' + '\t'.join(order) + '\n')
        for chrom, pos, ref, alt, rsid, fst, cells in kept:
            f.write(f'{chrom}\t{pos}\t{ref}\t{alt}\t{rsid}\t{fst:.4f}\t' + '\t'.join(cells) + '\n')
    tmp.replace(PANEL)
    for p in SRC.glob('compatibility_HO.*'):
        p.unlink()                           # raw AADR genotype metadata is not kept
    log(f'ancestry: panel written to {PANEL} ({PANEL.stat().st_size / 1e6:.1f} MB) '
        f'in {meta["seconds"]:.0f}s')
    return meta


_PANEL = None


def panel() -> tuple[dict[str, Any], list[core.Site], dict[str, list[float]]]:
    """(meta, sites, freqs) from resources/ancestry/panel.tsv.gz, building it on first use.

    sites: [(chrom, pos, ref, alt)] sorted; freqs: per cluster a list of ALT frequencies, same order.
    """
    global _PANEL
    if _PANEL is not None:
        return _PANEL
    if not PANEL.exists():
        build_panel()
    sites, order, freqs, meta = [], None, None, None
    with gzip.open(PANEL, 'rt') as f:
        for ln in f:
            if ln.startswith('#panel '):
                meta = json.loads(ln[7:])
                continue
            if ln.startswith('#'):
                order = ln.rstrip('\n').split('\t')[6:]
                freqs = {c: [] for c in order}
                continue
            p = ln.rstrip('\n').split('\t')
            sites.append((p[0], int(p[1]), p[2], p[3]))
            assert order is not None and freqs is not None  # the '#chrom' header line comes first
            for c, cell in zip(order, p[6:]):
                a, t = cell.split(',')
                freqs[c].append((int(a) + PSEUDO) / (int(t) + 2 * PSEUDO))
    assert meta is not None and freqs is not None  # build_panel() writes both header lines
    _PANEL = (meta, sites, freqs)
    return _PANEL


# ------------------------------------------------------------------ admixture model

def _mix(q: list[float], freq: list[list[float]], n: int) -> list[float]:
    """The person's implied allele frequency at every site: p_i = sum_k q_k f_ki."""
    p = [0.0] * n
    for qk, fk in zip(q, freq):
        if qk:
            p = [a + qk * b for a, b in zip(p, fk)]
    return [1e-9 if x < 1e-9 else 1 - 1e-9 if x > 1 - 1e-9 else x for x in p]


def _step(q: list[float], freq: list[list[float]], dose: list[float], two: list[float], weights: list[float] | None,
          p: list[float]) -> list[float]:
    """One EM map q -> q'. Monotone in the likelihood.

    q_k' is proportional to q_k * sum_i w_i [g_i f_ki/p_i + (2-g_i)(1-f_ki)/(1-p_i)], which rearranges
    to one dot product per cluster: sum_i (a_i - b_i) f_ki + sum_i b_i.
    """
    if weights is None:
        a = [g / x for g, x in zip(dose, p)]
        b = [g / (1 - x) for g, x in zip(two, p)]
    else:
        a = [w * g / x for w, g, x in zip(weights, dose, p)]
        b = [w * g / (1 - x) for w, g, x in zip(weights, two, p)]
    c = [x - y for x, y in zip(a, b)]
    tail = sum(b)
    s = [qk * (sum(map(mul, c, fk)) + tail) if qk else 0.0 for qk, fk in zip(q, freq)]
    norm = sum(s) or 1.0
    return [x / norm for x in s]


def _loglik(p: list[float], dose: list[float], two: list[float], weights: list[float] | None) -> float:
    if weights is None:
        return sum(g * math.log(x) + t * math.log(1 - x) for g, t, x in zip(dose, two, p))
    return sum(w * (g * math.log(x) + t * math.log(1 - x))
               for w, g, t, x in zip(weights, dose, two, p))


def _simplex(q: list[float]) -> list[float] | None:
    """Clip an extrapolated point back onto the probability simplex, or None if it collapsed."""
    q = [x if x > 0 else 0.0 for x in q]
    s = sum(q)
    return [x / s for x in q] if s > 0 else None


def _em(dose: list[float], freq: list[list[float]], weights: list[float] | None = None,
        start: list[float] | None = None, iters: int = 200, tol: float = 1e-7) -> tuple[list[float], int, float]:
    """Fit cluster proportions by SQUAREM-accelerated EM; returns (q, iterations, loglik/site).

    dose: the person's ALT dosages (0/1/2) at N sites. freq: K lists of N cluster ALT frequencies.
    weights: per-site multiplicities for the block bootstrap, else None. start: initial proportions.

    Plain EM is monotone here but crawls: the likelihood is nearly flat between neighbouring clusters,
    and a pure-source genome was still drifting towards its answer after 600 iterations. Each round
    below therefore takes two EM steps and extrapolates along them (SQUAREM-3), backing the step length
    off towards a plain double EM step whenever the extrapolation does not improve the likelihood - so
    it is never worse than EM and in practice converges in tens of rounds instead of tens of thousands.
    """
    n = len(dose)
    # Everything below walks dose and the frequency rows together with zip, which would silently
    # truncate to the shorter of the two and fit a genome against the wrong sites - the same kind of
    # quietly plausible wrong answer as a panel built the wrong way round. Refuse it instead.
    if any(len(f) != n for f in freq):
        raise ValueError(f'{len(dose)} dosages but cluster frequency rows of '
                         f'{sorted({len(f) for f in freq})} sites')
    two = [2 - g for g in dose]
    q = list(start) if start else [1.0 / len(freq)] * len(freq)
    p = _mix(q, freq, n)
    ll = _loglik(p, dose, two, weights)
    it = 0
    for it in range(1, iters + 1):
        q1 = _step(q, freq, dose, two, weights, p)
        p1 = _mix(q1, freq, n)
        q2 = _step(q1, freq, dose, two, weights, p1)
        p2 = _mix(q2, freq, n)
        best, best_p, best_ll = q2, p2, _loglik(p2, dose, two, weights)
        r = [b - a for a, b in zip(q, q1)]
        v = [c - 2 * b + a for a, b, c in zip(q, q1, q2)]
        vn = math.sqrt(sum(x * x for x in v))
        if vn > 1e-14:
            alpha = min(-math.sqrt(sum(x * x for x in r)) / vn, -1.0)
            for _try in range(8):         # bounded: halving alpha only approaches -1 asymptotically
                if alpha >= -1.0:
                    break
                cand = _simplex([a - 2 * alpha * b + alpha * alpha * c for a, b, c in zip(q, r, v)])
                if cand is not None:
                    cp = _mix(cand, freq, n)
                    cll = _loglik(cp, dose, two, weights)
                    if cll > best_ll:
                        best, best_p, best_ll = cand, cp, cll
                        break
                alpha = (alpha - 1) / 2   # back off towards the plain double EM step
        shift = max(abs(x - y) for x, y in zip(best, q))
        q, p, gain = best, best_p, best_ll - ll
        ll = best_ll
        if shift < tol or (it > 2 and gain < 1e-7):
            break
    q = [0.0 if x < 1e-6 else x for x in q]   # ponytail: shares below 1e-6 are reported as absent
    q = _simplex(q) or [1.0 / len(freq)] * len(freq)
    p = _mix(q, freq, n)
    ll = _loglik(p, dose, two, weights)
    return q, it, ll / n


def _fit(dose: list[float], freq: list[list[float]]) -> tuple[list[float], int, float, list[int]]:
    """Point estimate over every cluster: (proportions, rounds, loglik/site, clusters worth a CI).

    A loose first pass over all 16 clusters finds the handful that carry any share, then a tight pass
    refits just those from that starting point. Zero is a fixed point of the EM map, so a cluster the
    loose pass has already driven to ~0 would not come back.
    """
    rough, it1, _ll = _em(dose, freq, iters=60, tol=1e-4)
    # ponytail: a cluster under 0.1% after the loose pass is taken as absent rather than refitted.
    active = [i for i, v in enumerate(rough) if v >= 1e-3] or list(range(len(freq)))
    q, it2, ll = _em(dose, [freq[i] for i in active],
                     start=[rough[i] for i in active], iters=300, tol=1e-8)
    full = [0.0] * len(freq)
    for i, v in zip(active, q):
        full[i] = v
    return full, it1 + it2, ll, [i for i in active if full[i] >= 0.002]


def _pearson(a: list[float], b: list[float]) -> float:
    """Correlation between the person's own allele frequencies and the panel's worldwide mean.

    This is the one check that catches a panel built the wrong way round: if the table counted the
    reference allele while `Genome.genotypes` counts the ALT, every frequency would be 1 - f and the
    correlation would come out strongly negative. A synthetic test cannot see that, because simulating
    from an inverted panel inverts the simulated genotypes too.
    """
    n = len(a)
    if n < 2:
        return 0.0
    ma, mb = sum(a) / n, sum(b) / n
    da, db = [x - ma for x in a], [x - mb for x in b]
    va, vb = sum(x * x for x in da), sum(x * x for x in db)
    return sum(map(mul, da, db)) / math.sqrt(va * vb) if va > 0 and vb > 0 else 0.0


def _blocks(sites: Iterable[core.Site]) -> tuple[list[int], int]:
    """Block id per site and the ordered list of distinct 5 Mb blocks."""
    ids, index = [], {}
    for chrom, pos, _r, _a in sites:
        key = (chrom, pos // BLOCK)
        ids.append(index.setdefault(key, len(index)))
    return ids, len(index)


def _bootstrap(dose: list[float], freq: list[list[float]], sites: Iterable[core.Site], active: list[int],
               point: list[float], seed: int = 20261103) -> tuple[dict[int, tuple[float, float]], int, list[int]]:
    """5th/95th percentiles of each proportion over REPLICATES block-bootstrap replicates.

    Each replicate resamples the 5 Mb blocks of the genome with replacement - which is what makes the
    interval honest about linkage, since neighbouring sites are not independent - and refits from the
    point estimate.

    Only the clusters carrying a non-negligible share are refitted, which in principle makes the
    intervals conditional on the rest being exactly zero. Measured on this panel it does not: refitting
    all 16 clusters per replicate (from a floored start, so zero is not an absorbing state) left no
    excluded cluster above 0.0000 at its 95th percentile and moved the reported widths by less than the
    Monte-Carlo noise of the replicate count, for 16x the running time. With ~48,000 sites the excluded
    clusters are excluded on strong evidence, so the restriction is kept.
    """
    ids, n_blocks = _blocks(sites)
    sub = [freq[i] for i in active]
    start = [point[i] for i in active]
    rng = random.Random(seed)
    draws, rounds = [[] for _ in active], []
    for _ in range(REPLICATES):
        counts = [0] * n_blocks
        for _b in range(n_blocks):
            counts[rng.randrange(n_blocks)] += 1
        # A block drawn zero times contributes nothing to the likelihood or to the EM step, so the
        # replicate drops its sites outright rather than carrying 0.0 weights through every dot
        # product. About 1/e of the blocks are missed each time, so this is ~35% less work for
        # bit-identical results.
        pick = [j for j, b in enumerate(ids) if counts[b]]
        w = [float(counts[ids[j]]) for j in pick]
        ds = [dose[j] for j in pick]
        fs = [[f[j] for j in pick] for f in sub]
        q, it, _ll = _em(ds, fs, weights=w, start=start, iters=30, tol=1e-4)
        rounds.append(it)
        for j, v in enumerate(q):
            draws[j].append(v)
    out = {}
    for j, i in enumerate(active):
        d = sorted(draws[j])
        lo = d[max(0, int(math.floor(0.05 * (REPLICATES - 1))))]
        hi = d[min(REPLICATES - 1, int(math.ceil(0.95 * (REPLICATES - 1))))]
        out[i] = (lo, hi)
    return out, n_blocks, rounds


def _jacobi(a: list[list[float]], sweeps: int = 100) -> tuple[list[float], list[list[float]]]:
    """Eigenvalues and eigenvectors of a small symmetric matrix (cyclic Jacobi rotations)."""
    n = len(a)
    a = [row[:] for row in a]
    v = [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    for _ in range(sweeps):
        off = sum(a[i][j] ** 2 for i in range(n) for j in range(i + 1, n))
        if off < 1e-20:
            break
        for p in range(n - 1):
            for q in range(p + 1, n):
                if abs(a[p][q]) < 1e-18:
                    continue
                theta = (a[q][q] - a[p][p]) / (2 * a[p][q])
                t = (1 if theta >= 0 else -1) / (abs(theta) + math.sqrt(theta * theta + 1))
                c = 1 / math.sqrt(t * t + 1)
                s = t * c
                for i in range(n):
                    aip, aiq = a[i][p], a[i][q]
                    a[i][p], a[i][q] = c * aip - s * aiq, s * aip + c * aiq
                for i in range(n):
                    api, aqi = a[p][i], a[q][i]
                    a[p][i], a[q][i] = c * api - s * aqi, s * api + c * aqi
                for i in range(n):
                    vip, viq = v[i][p], v[i][q]
                    v[i][p], v[i][q] = c * vip - s * viq, s * vip + c * viq
    return [a[i][i] for i in range(n)], v


def _pca(dose: list[float], freq: dict[str, list[float]], order: list[str]) -> dict[str, Any]:
    """2-D PCA of the cluster frequency profiles with the person projected onto the same axes."""
    n = len(dose)
    mean = [sum(col) / len(order) for col in zip(*[freq[c] for c in order])]
    scale = [1 / math.sqrt(m * (1 - m)) if 0 < m < 1 else 0.0 for m in mean]
    x = [[(f - m) * s for f, m, s in zip(freq[c], mean, scale)] for c in order]
    gram = [[0.0] * len(order) for _ in order]
    for i in range(len(order)):
        for j in range(i, len(order)):
            gram[i][j] = gram[j][i] = sum(map(mul, x[i], x[j]))
    vals, vecs = _jacobi(gram)
    rank = sorted(range(len(order)), key=lambda i: -vals[i])[:2]
    axes, ref = [], [{'cluster': c, 'x': 0.0, 'y': 0.0} for c in order]
    person = {}
    centred = [(g / 2 - m) * s for g, m, s in zip(dose, mean, scale)]
    for axis, i in zip('xy', rank):
        lam = max(vals[i], 1e-12)
        u = [vecs[r][i] for r in range(len(order))]
        root = math.sqrt(lam)
        for r, row in enumerate(ref):
            row[axis] = round(root * u[r], 4)
        load = [sum(u[r] * x[r][j] for r in range(len(order))) / root for j in range(n)]
        person[axis] = round(sum(map(mul, centred, load)), 4)
        axes.append(round(lam / sum(max(v, 0) for v in vals), 4))
    return {'axes': {'x': f'PC1 ({axes[0] * 100:.0f}% of between-cluster variance)',
                     'y': f'PC2 ({axes[1] * 100:.0f}%)',
                     'note': 'Reference points are cluster average profiles; the person is a single '
                             'genome projected onto the same axes, so it sits closer to the centre '
                             'than the reference points do.'},
            'reference': ref, 'person': person}


# ------------------------------------------------------------------ knowledge base

def kb_step(db: sqlite3.Connection) -> None:
    """Build the reference panel and record the clusters in ancestry_clusters (no genotypes)."""
    meta = build_panel()
    db.executescript('''
      DROP TABLE IF EXISTS ancestry_clusters;
      CREATE TABLE ancestry_clusters(cluster TEXT PRIMARY KEY, description TEXT, n_individuals INT);''')
    desc = {c['cluster']: c['description'] for c in _defs()['clusters']}
    db.executemany('INSERT INTO ancestry_clusters VALUES (?,?,?)',
                   [(c['cluster'], desc.get(c['cluster'], ''), c['n_individuals'])
                    for c in meta['clusters']])


# ------------------------------------------------------------------ per-genome run

LIMITATIONS = [
    'These are estimates of genetic similarity to present-day reference groups, not statements of '
    'identity, ethnicity, nationality or religion, and not a record of where any particular ancestor '
    'lived.',
    'Neighbouring clusters share deep history. The Levant, the Arabian Peninsula, '
    'Mesopotamia & Iran and Anatolia & Caucasus have exchanged ancestry for millennia, so the split '
    'of a total between them is far less certain than the total itself.',
    'The Levantine reference samples are few (a little over 150 individuals across the whole region) '
    'and there are no present-day Arab Iraqi samples in this panel at all, so Mesopotamia is '
    'represented only by northern groups.',
    'The Human Origins array was designed on mostly European discovery panels, so the SNPs carry more '
    'information about European population structure than about Middle Eastern or African structure.',
    'The model is forced to describe a genome as a mixture of these 16 present-day clusters. It cannot '
    'report an ancestry that is absent from the panel, and it has no ancient source populations, so it '
    'says nothing about which historical migrations produced the result.',
    'Results are not suitable for verifying family history, for confirming the origin of an individual '
    'ancestor, or for any legal, immigration or community-membership purpose.',
    'Only autosomes are used. The X chromosome, mitochondrial DNA and the Y chromosome are not part of '
    'this estimate (see the maternal and paternal lineage report for those).',
]


def run(g: core.Genome) -> dict[str, Any]:
    t0 = time.time()
    meta, sites, freqs = panel()
    order = [c['cluster'] for c in meta['clusters']]
    calls = g.genotypes(sites, min_dp=MIN_DP)
    used, dose = [], []
    for s in sites:
        c = calls[s]
        if c['state'] in ('alt', 'ref') and c['dosage'] is not None and c['ploidy'] == 2:
            used.append(s)
            dose.append(float(c['dosage']))
    n = len(used)
    desc = {c['cluster']: c['description'] for c in _defs()['clusters']}
    world = [sum(col) / len(order) for col in zip(*[freqs[c] for c in order])]
    panel_meta = {k: meta[k] for k in ('name', 'version', 'licence', 'url', 'build')}
    # only the cluster name and its size are user-facing; the panel's record of which countries each
    # cluster's samples came from stays in resources/ancestry/panel.tsv.gz for auditing.
    panel_meta.update(n_snps=n, n_snps_panel=meta['n_snps'],
                      clusters=[{'cluster': c['cluster'], 'n_individuals': c['n_individuals']}
                                for c in meta['clusters']])
    if n < MIN_SITES:
        return {'summary': f'Not assessed: only {n} of {meta["n_snps"]} panel sites had a certified '
                           f'call in this file, too few for an ancestry estimate.',
                'components': [], 'items': [], 'pca': None, 'panel': panel_meta,
                'calls': {'sites': meta['n_snps'], 'called': n,
                          'call_rate': round(n / meta['n_snps'], 4), 'blocks': 0,
                          'orientation_r': None},
                'fit': None, 'limitations': LIMITATIONS, 'sources': _sources()}
    keep = {s: True for s in used}
    freq = [[f for s, f in zip(sites, freqs[c]) if s in keep] for c in order]
    orient = _pearson([g / 2 for g in dose], [f for s, f in zip(sites, world) if s in keep])

    q, iters, ll, active = _fit(dose, freq)
    ci, n_blocks, boot_rounds = _bootstrap(dose, freq, used, active, q)

    comps, rest = [], 0.0
    for i, v in enumerate(q):
        if v < MIN_REPORT:
            rest += v
            continue
        lo, hi = ci.get(i, (v, v))
        comps.append({'cluster': order[i], 'proportion': round(v, 4),
                      'ci_low': round(min(lo, v), 4), 'ci_high': round(max(hi, v), 4),
                      'description': desc.get(order[i], '')})
    comps.sort(key=lambda c: -c['proportion'])
    if rest >= 0.0005:
        comps.append({'cluster': OTHER, 'proportion': round(rest, 4), 'ci_low': 0.0,
                      'ci_high': round(rest, 4),
                      'description': 'Clusters each estimated below 1%, pooled together.'})
    return {'summary': _summary(comps, n),
            'components': comps, 'items': comps,
            'pca': _pca(dose, {c: f for c, f in zip(order, freq)}, order),
            'panel': panel_meta,
            'calls': {'sites': meta['n_snps'], 'called': n,
                      'call_rate': round(n / meta['n_snps'], 4), 'blocks': n_blocks,
                      'orientation_r': round(orient, 4)},
            'fit': {'rounds': iters, 'bootstrap_rounds_max': max(boot_rounds, default=0),
                    'replicates': REPLICATES, 'loglik_per_site': round(ll, 4),
                    'seconds': round(time.time() - t0, 1)},
            'limitations': LIMITATIONS, 'sources': _sources()}


def _summary(comps: list[dict[str, Any]], n: int) -> str:
    real = [c for c in comps if c['cluster'] != OTHER]
    if not real:
        return 'No single reference cluster reached 1% of this genome.'
    head = real[0]
    parts = [f'{c["cluster"]} {c["proportion"] * 100:.0f}%' for c in real[:4]]
    tail = ', '.join(parts[:-1]) + (' and ' + parts[-1] if len(parts) > 1 else '')
    return (f'Across {n:,} ancestry-informative SNPs this genome is most similar to the '
            f'{head["cluster"]} reference cluster ({head["proportion"] * 100:.0f}%, '
            f'{head["ci_low"] * 100:.0f}-{head["ci_high"] * 100:.0f}% interval). '
            f'The fitted mixture is {tail}. These are similarities to present-day reference groups, '
            f'not a statement of identity or ancestry of particular relatives.')


def _sources() -> list[dict[str, str]]:
    meta = panel()[0]
    return [{'name': 'Allen Ancient DNA Resource (AADR), Human Origins present-day individuals',
             'version': meta['version'], 'url': AADR_DOI},
            {'name': 'UCSC hg19 to hg38 liftOver chain', 'version': 'hg19ToHg38.over.chain.gz',
             'url': CHAIN_URL},
            {'name': 'GRCh38 reference genome (Ensembl)', 'version': 'GRCh38',
             'url': 'https://ftp.ensembl.org/pub/current_fasta/homo_sapiens/dna/'}]


# ------------------------------------------------------------------ self-check

# Region phrases a cluster description may use instead of naming the country AADR recorded, so the
# provenance audit below does not flag wording that is already accurate.
PLACE_WORDS = {'Russia': ('Russia', 'North Caucasus'), 'USA': ('United States', 'Hawaii'),
               'Israel': ('Israel', 'Negev'), 'Republic of Korea': ('Korea',),
               'Federated States of Micronesia': ('Micronesia',),
               'Estonia': ('Estonia', 'Baltic'), 'Lithuania': ('Lithuania', 'Baltic'),
               'Bosnia-Herzegovina': ('Bosnia', 'western Balkans'),
               'Croatia': ('Croatia', 'western Balkans'),
               'Montenegro': ('Montenegro', 'western Balkans'),
               'Serbia': ('Serbia', 'western Balkans'),
               'North Macedonia': ('North Macedonia', 'western Balkans')}


def _audit_places(meta: dict[str, Any], defs: dict[str, Any], log: Callable[[str], None] = print) -> int:
    """Check every cluster description against the places AADR actually recorded for its samples.

    The descriptions are the only provenance a user sees, so a country that contributes reference
    individuals but is not named (or named but absent) is a reporting bug, not a wording preference.
    """
    desc = {c['cluster']: c['description'] for c in defs['clusters']}
    bad = 0
    for c in meta['clusters']:
        places = c.get('places')
        if not places:
            log(f'   {c["cluster"]}: panel predates the provenance record, cannot audit')
            continue
        text = desc.get(c['cluster'], '')
        missing = [p for p in places
                   if not any(w.lower() in text.lower() for w in PLACE_WORDS.get(p, (p,)))]
        bad += len(missing)
        mark = '' if not missing else '  <- not named in the description: ' + ', '.join(missing)
        log(f'   {c["cluster"]:26s} {len(places):2d} places, '
            f'{max(places, key=places.get)} largest{mark}')
    log(f'   {"all cluster descriptions name every country represented" if not bad else str(bad) + " unnamed places"}')
    return bad


def _audit_liftover(log: Callable[[str], None] = print) -> int | None:
    """Independently re-check the hg19 -> GRCh38 liftover against rsID positions in the KB.

    The build's reference-base lookup fixes strand and REF/ALT but cannot reject a mislifted SNP (see
    `_sites`), so the liftover needs a source of GRCh38 positions that did not come from the chain
    file. The GWAS Catalog and ClinVar rsID tables in resources/kb.sqlite are exactly that.
    """
    _meta, sites, _freqs = panel()
    rs = {}
    with gzip.open(PANEL, 'rt') as f:
        for ln in f:
            if not ln.startswith('#'):
                p = ln.split('\t', 5)
                rs[p[4]] = (p[0], int(p[1]))
    try:
        db = kb.connect()
        rows = list(db.execute('SELECT DISTINCT rsid, chrom, pos FROM explorer_gwas '
                               'WHERE rsid IS NOT NULL')) + \
               list(db.execute('SELECT DISTINCT rsid, chrom, pos FROM explorer_clinvar_rs '
                               'WHERE rsid IS NOT NULL'))
        db.close()
    except Exception as e:
        log(f'   skipped: {e}')
        return None
    ok, bad = 0, []
    for rsid, chrom, pos in rows:
        got = rs.get(f'rs{rsid}')
        if got is None:
            continue
        if got == (chrom, pos):
            ok += 1
        else:
            bad.append((f'rs{rsid}', got, (chrom, pos)))
    log(f'   {ok} of {ok + len(bad)} panel rsIDs sit where an independent GRCh38 source puts them'
        f'{" - OK" if not bad else ""}')
    for b in bad[:5]:
        log(f'      {b[0]}: panel {b[1][0]}:{b[1][1]}, reference {b[2][0]}:{b[2][1]}')
    return len(bad)


def _simulate(freq: list[list[float]], q: list[float], n_sites: int, rng: random.Random) -> list[float]:
    """Genotypes drawn from a known mixture of cluster frequencies."""
    dose = []
    for j in range(n_sites):
        p = sum(qk * freq[k][j] for k, qk in enumerate(q) if qk)
        dose.append(float((rng.random() < p) + (rng.random() < p)))
    return dose


def _selfcheck() -> float:
    meta, sites, freqs = panel()
    order = [c['cluster'] for c in meta['clusters']]
    freq = [freqs[c] for c in order]
    n = len(sites)
    print(f'panel: {n} SNPs, {len(order)} clusters, built {meta["built"]}, '
          f'{sum(c["n_individuals"] for c in meta["clusters"])} reference individuals')
    for c in meta['clusters']:
        flag = '  <- below the 30-individual target' if c['n_individuals'] < 30 else ''
        print(f'   {c["n_individuals"]:5d}  {c["cluster"]}{flag}')
    if meta.get('orientation'):
        print(f'   SNP orientation at build time: {meta["orientation"]}')

    print('\nliftover, re-checked against GRCh38 positions the chain file did not provide')
    _audit_liftover()

    print('\nprovenance: does each cluster description name the countries it draws samples from?')
    _audit_places(meta, _defs())

    print('\nsynthetic recovery (EM vs the mixture the genotypes were drawn from)')
    rng = random.Random(7)
    # The last two mixtures are the ones that matter for a Middle Eastern genome and the ones the
    # limitations warn about: clusters that share deep history, where the total is far better
    # determined than the split. Without them the reported worst-case error only reflects mixtures
    # separated at continental scale, which this method finds easy.
    truths = [{'Levant': 1.0},
              {'Levant': 0.5, 'Western & Northern Europe': 0.5},
              {'Levant': 0.7, 'East & Southeast Asia': 0.3},
              {'Levant': 0.6, 'Arabian Peninsula': 0.25, 'West & Central Africa': 0.15},
              {'Southern Europe': 0.4, 'Anatolia & Caucasus': 0.3, 'South Asia': 0.2,
               'Americas': 0.1},
              {'Levant': 0.5, 'Mesopotamia & Iran': 0.5},
              {'Levant': 0.4, 'Arabian Peninsula': 0.3, 'Anatolia & Caucasus': 0.3}]
    worst = 0.0
    for truth in truths:
        q0 = [truth.get(c, 0.0) for c in order]
        dose = _simulate(freq, q0, n, rng)
        t = time.time()
        q, rounds, _ll, _active = _fit(dose, freq)      # the same path run() uses
        err = max(abs(a - b) for a, b in zip(q, q0))
        mean = sum(abs(a - b) for a, b in zip(q, q0)) / len(q0)
        worst = max(worst, err)
        shown = ', '.join(f'{c}={v:.0%}' for c, v in truth.items())
        print(f'   max abs error {err:.4f}, mean {mean:.4f}  ({rounds} rounds, {time.time() - t:.0f}s)'
              f'  truth: {shown}')
    print(f'   worst synthetic error across {len(truths)} mixtures: {worst:.4f} '
          f'({"OK" if worst <= 0.15 else "above the 0.15 tolerance"})')

    print('\npanel orientation and fit quality, from the saved results')
    for g in core.genomes():
        r = g.result('ancestry')
        if not r or not r.get('fit'):
            print(f'   {g.id:8s} no result yet, run the analysis first')
            continue
        orient = r['calls'].get('orientation_r', 0)
        flag = 'OK' if orient > 0.3 else 'FAIL - panel may count the wrong allele'
        print(f'   {g.id:8s} orientation r={orient:+.3f} {flag}; '
              f'loglik/site {r["fit"]["loglik_per_site"]:.4f}, '
              f'{r["calls"]["called"]} calls, {r["fit"]["seconds"]:.0f}s')

    print('\nfamily consistency (each child vs the average of its two parents)')
    try:
        fam = json.loads((core.DATA / 'family' / 'family.json').read_text())
    except Exception as e:
        print(f'   skipped: {e}')
        fam = None
    if fam:
        for trio in fam.get('trios', []):
            rows = {}
            for key in ('child', 'father', 'mother'):
                r = core.Genome(trio[key]).result('ancestry')
                if not r or not r.get('components'):
                    rows = None
                    break
                rows[key] = {c['cluster']: c['proportion'] for c in r['components']}
            if not rows:
                print(f'   {trio["child"]}: no ancestry result yet, run the analysis first')
                continue
            clusters = set(itertools.chain(*(d.keys() for d in rows.values())))
            diffs = {c: abs(rows['child'].get(c, 0)
                            - (rows['father'].get(c, 0) + rows['mother'].get(c, 0)) / 2)
                     for c in clusters}
            top = max(diffs.items(), key=lambda kv: kv[1])
            print(f'   {trio["child"]:8s} vs mean({trio["father"]}, {trio["mother"]}): '
                  f'max abs difference {top[1]:.4f} ({top[0]}), '
                  f'mean {sum(diffs.values()) / len(diffs):.4f}')
    return worst


if __name__ == '__main__':
    _selfcheck()
