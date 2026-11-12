"""Demo mode: a made-up couple to try Mendel with, so nobody needs a real genome (python3 -m mendel demo).

Needs the reference data (`mendel setup`). Each demo person's genotypes are random draws from public allele
frequencies: 1000 Genomes frequencies at the ROH panel's common SNPs, and a mixture of the ancestry panel's reference
clusters at its sites. Their mitochondria and Y chromosome follow a chosen lineage, and a few well-known ClinVar
variants are added so that every page has something to show: both are cystic fibrosis carriers (CFTR F508del), and one
has a familial hypercholesterolaemia variant in LDLR, an ACMG secondary finding. The genotypes are written as gVCFs
(reference blocks between the calls, as sequencing providers deliver them) and imported and analysed like any genome.

The demo is a couple, not a family: children made from the two would be the meiosis simulation that the couple
planner keeps off by default (see the README), so the checks that compare parents with children need real trios.
"""
import gzip
import random
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

from . import core

SEED = 2026
DP = 32  # every call and block: a clean 30x genome
PEOPLE: list[dict[str, Any]] = [
    {'name': 'Alex Demo', 'sample': 'DEMO_ALEX', 'sex': 'male', 'mt': 'T2b', 'y': 'E-V13',
     'ancestry': {'Southern Europe': 0.6, 'Eastern Europe': 0.25, 'Anatolia & Caucasus': 0.15}},
    {'name': 'Sam Demo', 'sample': 'DEMO_SAM', 'sex': 'female', 'mt': 'H1a',
     'ancestry': {'Western & Northern Europe': 0.7, 'South Asia': 0.3}},
]
KNOWN = [  # (chrom, pos, ref, alt, {name: genotype}); REF is checked against GRCh38 when the demo is written
    ('7', 117559590, 'ATCT', 'A', {'Alex Demo': '0/1', 'Sam Demo': '0/1'}),  # CFTR F508del, ClinVar practice guideline
    ('19', 11102732, 'T', 'G', {'Alex Demo': '0/1'}),  # LDLR, pathogenic (ClinGen expert panel): familial hypercholesterolaemia
]
FORMAT = 'GT:AD:DP:GQ:MIN_DP'


def contig_lines(chrom: str, seq: bytes, calls: dict[int, tuple[str, str, str]],
                 segments: Iterable[tuple[int, int, bool]]) -> Iterator[str]:
    """gVCF records for one contig: the calls {pos: (ref, alt, gt)} and reference blocks over the rest of each segment
    [(start, end, haploid)]. seq is the contig's reference (bytes) for the blocks' REF bases; a call that overlaps the
    one before it (a SNP inside a deletion) is dropped."""
    todo, i = sorted(calls), 0
    for start, end, haploid in segments:
        pos, block = start, '0' if haploid else '0/0'
        while i < len(todo) and todo[i] < start:
            i += 1
        while pos <= end:
            while i < len(todo) and todo[i] < pos:
                i += 1
            nxt = todo[i] if i < len(todo) and todo[i] <= end else end + 1
            if nxt > pos:
                yield f'{chrom}\t{pos}\t.\t{chr(seq[pos - 1])}\t.\t.\tPASS\tEND={nxt - 1}\t{FORMAT}\t{block}:.:{DP}:99:{DP - 2}'
            if nxt > end:
                break
            ref, alt, gt = calls[nxt]
            het = gt == '0/1'  # reads split evenly between the alleles and the strands
            ad, dp4 = (f'{DP // 2},{DP // 2}', ','.join([str(DP // 4)] * 4)) if het else (f'0,{DP}', f'0,0,{DP // 2},{DP // 2}')
            yield f'{chrom}\t{nxt}\t.\t{ref}\t{alt}\t225\tPASS\tDP={DP};DP4={dp4}\t{FORMAT}\t{gt}:{ad}:{DP}:99:.'
            pos, i = nxt + len(ref), i + 1


def _draw(rng: random.Random, freqs: list[float]) -> str | None:
    """A genotype with one allele per ALT frequency in freqs; None when every allele is REF (a reference block)."""
    k = sum(rng.random() < q for q in freqs)
    return None if not k else '1' if len(freqs) == 1 else '1/1' if k == 2 else '0/1'


def _ancestry_panel() -> dict[str, dict[int, tuple[str, str, dict[str, float]]]]:
    """{chrom: {pos: (ref, alt, {cluster: alt frequency})}} from the ancestry panel's per-cluster allele counts."""
    out, names = {}, None
    with gzip.open(core.RES / 'ancestry' / 'panel.tsv.gz', 'rt') as f:
        for ln in f:
            x = ln.rstrip('\n').split('\t')
            if ln.startswith('#chrom'):
                names = x[6:]
            elif not ln.startswith('#'):
                assert names is not None  # the #chrom header line comes first
                counts = [tuple(map(int, c.split(','))) for c in x[6:]]
                out.setdefault(x[0], {})[int(x[1])] = (x[2], x[3], {k: (a + 0.5) / (n + 1) for k, (a, n) in zip(names, counts)})
    return out


def _segments(chrom: str, length: int, sex: str) -> list[tuple[int, int, bool]]:
    if chrom == 'MT':
        return [(1, length, True)]
    if chrom == 'Y':  # a woman has no Y; a man's is written outside the PARs, which GRCh38 masks on Y
        return [(core.PAR['Y'][0][1] + 1, core.PAR['Y'][1][0] - 1, True)] if sex == 'male' else []
    if chrom == 'X' and sex == 'male':
        (a1, b1), (a2, b2) = core.PAR['X']
        return [(1, b1, False), (b1 + 1, a2 - 1, True), (a2, length, False)]
    return [(1, length, False)]


def _y_calls(hg: str) -> dict[int, tuple[str, str, str]]:
    """{pos: (ref, alt, '1')} for a man of Y haplogroup hg: derived alleles along his lineage, ancestral elsewhere,
    written only where that differs from the GRCh38 Y (itself an R1b man's)."""
    from . import haplogroups
    nodes, markers, _ = haplogroups._y()
    parent = {n['id']: n['parent'] for n in nodes}
    path, n = set(), hg
    while n:
        path.add(n)
        n = parent[n]
    out = {}
    for node, _, pos, ref, alt, derived in markers:
        allele = derived if node in path else (alt if derived == ref else ref)
        if allele != ref:
            out.setdefault(pos, (ref, alt, '1'))
    return out


def _mt_calls(hg: str, seq: bytes) -> dict[int, tuple[str, str, str]]:
    from . import haplogroups
    return {p: (chr(seq[p - 1]), b, '1') for (p, b) in haplogroups.expected_polys(hg)
            if isinstance(p, int) and b in ('A', 'C', 'G', 'T') and chr(seq[p - 1]) not in (b, 'N')}


def _reference(chrom: str) -> bytes:
    out = subprocess.run(['samtools', 'faidx', core.REF, chrom], capture_output=True, check=True).stdout
    return out[out.index(b'\n') + 1:].replace(b'\n', b'').upper()


def write(folder: str | Path, people: list[dict[str, Any]] = PEOPLE,
          progress: Callable[[str], object] = print) -> dict[str, Path]:
    """Write each person's gVCF into folder; returns {name: path}."""
    rng = random.Random(SEED)
    lengths = dict(ln.split('\t')[:2] for ln in Path(f'{core.REF}.fai').read_text().splitlines())
    anc = _ancestry_panel()
    paths, files, outs = {}, {}, {}
    for p in people:
        paths[p['name']] = Path(folder) / f"{p['sample'].lower()}.g.vcf.gz"
        files[p['name']] = open(paths[p['name']], 'wb')
        outs[p['name']] = subprocess.Popen(['bgzip', '-c'], stdin=subprocess.PIPE, stdout=files[p['name']], text=True)
        header = ['##fileformat=VCFv4.2', '##source=Mendel demo genome (synthetic: not a real person)',
                  '##reference=GRCh38', '##FILTER=<ID=PASS,Description="All filters passed">',
                  *(f'##contig=<ID={c},length={lengths[c]}>' for c in core.CHROMS),
                  '##INFO=<ID=END,Number=1,Type=Integer,Description="End position of a reference block">',
                  '##INFO=<ID=DP,Number=1,Type=Integer,Description="Read depth">',
                  '##INFO=<ID=DP4,Number=4,Type=Integer,Description="Reads: ref-forward, ref-reverse, alt-forward, alt-reverse">',
                  '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">',
                  '##FORMAT=<ID=AD,Number=R,Type=Integer,Description="Read depth per allele">',
                  '##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Read depth">',
                  '##FORMAT=<ID=GQ,Number=1,Type=Integer,Description="Genotype quality">',
                  '##FORMAT=<ID=MIN_DP,Number=1,Type=Integer,Description="Minimum depth in a reference block">',
                  '\t'.join(['#CHROM', 'POS', 'ID', 'REF', 'ALT', 'QUAL', 'FILTER', 'INFO', 'FORMAT', p['sample']])]
        outs[p['name']].stdin.write('\n'.join(header) + '\n')
    for chrom in core.CHROMS:
        progress(f'[demo] chromosome {chrom}')
        seq, length = _reference(chrom), int(lengths[chrom])
        calls = {p['name']: {} for p in people}
        sites = {}  # pos -> (ref, alt, {cluster: frequency} or a population frequency)
        if chrom in core.AUTOSOMES or chrom == 'X':
            for ln in core.lines(['tabix', core.RES / 'roh' / 'panel.tsv.gz', chrom]):
                _, pos, ref, alt, af = ln.split('\t')
                sites[int(pos)] = (ref, alt, float(af))
            for pos, site in anc.get(chrom, {}).items():  # at the ancestry panel's sites, its clusters' frequencies
                if sites.get(pos, site)[:2] == site[:2]:
                    sites[pos] = site
        for pos in sorted(sites):
            ref, alt, f = sites[pos]
            if chr(seq[pos - 1]) != ref:
                continue
            for p in people:
                n = 1 if chrom == 'X' and p['sex'] == 'male' and not core.in_par('X', pos) else 2
                freqs = [f] * n if not isinstance(f, dict) else \
                    [f[c] for c in rng.choices(list(p['ancestry']), list(p['ancestry'].values()), k=n)]
                gt = _draw(rng, freqs)
                if gt:
                    calls[p['name']][pos] = (ref, alt, gt)
        for p in people:
            if chrom == 'MT':
                calls[p['name']] = _mt_calls(p['mt'], seq)
            elif chrom == 'Y' and p['sex'] == 'male':
                calls[p['name']] = _y_calls(p['y'])
        for c, pos, ref, alt, gts in KNOWN:
            if c == chrom:
                if seq[pos - 1:pos - 1 + len(ref)].decode() != ref:
                    raise ValueError(f'{c}:{pos} {ref}>{alt} does not match the GRCh38 reference')
                for name, gt in gts.items():
                    if name in calls:
                        mine = calls[name]
                        for q in range(pos, pos + len(ref)):  # no other call inside a known variant
                            mine.pop(q, None)
                        mine[pos] = (ref, alt, gt)
        for p in people:
            w = outs[p['name']].stdin
            for line in contig_lines(chrom, seq, calls[p['name']], _segments(chrom, length, p['sex'])):
                w.write(line + '\n')
    for name, proc in outs.items():
        proc.stdin.close()
        failed = proc.wait()
        files[name].close()
        if failed:
            raise RuntimeError(f'bgzip failed for {name}')
    return paths


def run(progress: Callable[[str], None] = print) -> None:
    """Import and analyse the demo couple (those not imported yet)."""
    from . import analyze, ingest
    for tool in ('bcftools', 'tabix', 'bgzip', 'samtools'):
        core.need(tool)
    if not core.REF.exists() or not (core.RES / 'roh' / 'panel.tsv.gz').exists():
        raise SystemExit('Reference data missing: run `python3 -m mendel setup` first.')
    have = {g.name for g in core.genomes()}
    todo = [p for p in PEOPLE if p['name'] not in have]
    if not todo:
        return progress('The demo couple is already imported. Delete them in the web app to start again.')
    core.GENOMES.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=core.DATA, prefix='.demo-') as tmp:
        paths = write(tmp, todo, progress)
        gs = [ingest.import_genome(p['name'], paths[p['name']], progress=progress) for p in todo]
    for g in gs:
        analyze.run_all(g)
    analyze.run_family()
    progress('Demo couple ready: python3 -m mendel serve')
