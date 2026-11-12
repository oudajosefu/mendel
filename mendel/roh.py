"""Runs of homozygosity (ROH) and the genomic inbreeding coefficient F_ROH.

Method (bcftools roh rather than a home-made het-density HMM: published, validated and allele-frequency aware;
with a constant frequency it called more short runs on the test genomes): each person is genotyped at a fixed panel of
common biallelic SNPs (1000 Genomes GRCh38, global MAF >= 5%, outside GIAB difficult regions, REF checked against
our reference). roh ignores gVCF reference blocks (no ALT allele), so hom-ref is written out explicitly at panel
sites covered by a PASS reference record called 0/0 with depth >= 8; het / hom-alt need a PASS call; anything else
(failed low-quality reference calls, no-calls, other alleles, bases inside deletions) is missing, so uncovered
sequence is "not assessed" rather than homozygous. `bcftools roh -G30` (GT only: the newer gVCFs carry no PL) with
1000 Genomes allele frequencies and its default per-bp transition rates segments the genome; runs are split where no
panel site was called for > 300 kb. F_ROH = total length of runs >= 1.5 Mb / callable autosomal length (sequence
spanned by called panel sites, gaps > 300 kb excluded); below 2,000 Mb callable (exome, low coverage, partial file;
a 30x genome gives ~2,626 Mb) the genome is reported as not assessed. The male non-PAR X, written as diploid, is a
built-in positive control (near-complete coverage by long runs; a female X is the negative control).

Result keys (besides limitations/sources): `summary` (counts only, names no relationship, so it is safe to show
before the sensitive-content opt-in); `interpretation` (str, sensitive: F_ROH, band text, long runs, the parents'
expected value, carrier-gene count, notes); `segments` [{chrom, start, end, length_mb, n_sites, quality}]
autosomal runs >= 1 Mb (quality = mean bcftools posterior phred); `size_classes` {"1-2"|"2-5"|"5-10"|">10":
{n, mb}}; `total_mb` (runs >= 1 Mb); `froh`; `froh_mb` (runs >= 1.5 Mb); `callable_mb`; `band` {key: low|modest|
moderate|elevated|high|very_high|extreme, label, relationship, expected, text}; `expected` {f, father, mother,
basis} when both parents are imported (a child's expected F is the parents' kinship from data/family) else null;
`carrier_genes` {panel, in_roh, symbols}: carrier-panel genes overlapping runs >= 1 Mb (null without a carrier
result); `x_control` {covered_fraction, runs, longest_mb} for males with called X sites else null; `panel`
{sites_called, hom_ref, het, hom_alt}; `notes` [str]; `sensitive` (always true); `evidence` ('moderate', or 'not
assessed') with `evidence_basis`; `items` = [{id: "froh", title, froh, band, evidence, sensitive, limitations}].
When not assessed, froh, froh_mb, total_mb, band, interpretation and carrier_genes are null and segments is empty.
"""
import bisect
import contextlib
import json
import shlex
import sqlite3
import subprocess
import tempfile
from array import array
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import IO, Any

from . import core

KG = ('https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000_genomes_project/release/'
      '20190312_biallelic_SNV_and_INDEL/ALL.wgs.shapeit2_integrated_snvindels_v2a.GRCh38.27022019.sites.vcf.gz')
DBSNP = 'https://ftp.ncbi.nih.gov/snp/organisms/human_9606_b151_GRCh38p7/VCF/common_all_20180418.vcf.gz'
PANEL = core.RES / 'roh' / 'panel.tsv.gz'
MAF = 0.05
MIN_DP = 8          # depth that certifies a reference block (the provider's own PASS threshold)
# A run never bridges this much sequence without a called panel site (~600 expected): such stretches are masked
# or uncovered, i.e. not assessed. 300 kb gave the fewest runs contradicted by the parents' genotypes (see report).
GAP = 300_000
MIN_LEN, FROH_LEN = 1_000_000, 1_500_000
MIN_CALLABLE = 2_000_000_000  # less callable sequence than this: exome, low coverage or partial file -> not assessed
NONPAR_X = f'X:{core.PAR["X"][0][1] + 1}-{core.PAR["X"][1][0] - 1}'
GT = {0: '0/0', 1: '0/1', 2: '1/1'}
EVIDENCE = 'strong for the long runs themselves; moderate for what they imply about the parents'
# Autosomes: native GRCh38 1000 Genomes calls (AF). That release has no non-PAR X, so the male X control uses
# dbSNP's common SNPs with 1000 Genomes frequencies (CAF), read as one remote region.
# ponytail: global 1000 Genomes frequencies (no Middle Eastern samples); fine for runs >= 1.5 Mb, which rest on the
# absence of heterozygotes. Upgrade: gnomAD v4 / HGDP Middle Eastern frequencies for the same panel sites.
SELECT = {'AF': ['-t', ','.join(core.AUTOSOMES), '-i', f'VT="SNP" && AF>={MAF} && AF<={1 - MAF}'],
          'CAF': ['-r', NONPAR_X, '-v', 'snps', '-m2', '-M2']}

# Band edges are the geometric means between the expected F of neighbouring parental relationships. Realised F for
# one relationship spreads widely across neighbouring bands (Mendelian sampling of a few long segments), so the
# texts say "typical of", never that the parents are related in a given way.
BANDS = [  # (upper bound, key, label, relationship, expected F, text)
    (0.0055, 'low', 'Low', 'not closely related', None,
     'Typical of people whose parents are not closely related.'),
    (0.011, 'modest', 'Modest', 'second cousins once removed or more distant, or population background', 1 / 128,
     'Typical of distant parental relatedness (second cousins once removed, 1/128 = 0.008, or further) or of the '
     'higher background common in many communities, including many Middle Eastern ones.'),
    (0.022, 'moderate', 'Moderate', 'second cousins', 1 / 64,
     'Typical of children of second cousins (1/64 = 0.016), or of a high population background.'),
    (0.044, 'elevated', 'Elevated', 'first cousins once removed', 1 / 32,
     'Typical of children of first cousins once removed (1/32 = 0.031) or of second cousins related through more '
     'than one line; in many communities it also occurs without any known shared ancestor.'),
    (0.088, 'high', 'High', 'first cousins', 1 / 16,
     'Typical of children of first cousins (1/16 = 0.0625).'),
    (0.177, 'very_high', 'Very high', 'double first cousins or uncle-niece', 1 / 8,
     'Typical of children of closer relatives such as double first cousins or uncle and niece (1/8).'),
    (1.01, 'extreme', 'Extremely high', 'first-degree relatives', 1 / 4,
     'Typical of children of first-degree relatives (1/4), or of uniparental disomy when it is concentrated on one '
     'chromosome. A clinical genetics consultation is advised.'),
]
SOURCES = [
    {'name': 'BCFtools/RoH (Narasimhan et al. 2016, Bioinformatics 32:1749)', 'version': 'bcftools 1.25',
     'url': 'https://samtools.github.io/bcftools/howtos/roh-calling.html'},
    {'name': '1000 Genomes Project phase 3 called on GRCh38 (Lowy-Gallego et al. 2019): SNP panel and allele '
             'frequencies', 'version': '2019-02-27', 'url': KG},
    {'name': 'dbSNP common SNPs with 1000 Genomes frequencies (male X quality control only)', 'version': 'b151',
     'url': DBSNP},
    {'name': 'GIAB genome stratifications v3.6 (difficult regions)', 'version': 'v3.6',
     'url': 'https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/release/genome-stratifications/v3.6/'},
    {'name': 'F_ROH >= 1.5 Mb (McQuillan et al. 2008, Am J Hum Genet 83:359; Joshi et al. 2015, Nature 523:459)',
     'url': 'https://doi.org/10.1016/j.ajhg.2008.08.007'},
    {'name': 'Greater Middle East Variome (Scott et al. 2016, Nat Genet 48:1071): high background autozygosity',
     'url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC5019950/'},
]


def kb_step(db: sqlite3.Connection) -> None:
    """Build resources/roh/panel.tsv.gz (CHROM POS REF ALT AF, tabix-indexed): common biallelic SNPs, one record
    per position, REF matching our reference, outside GIAB difficult regions. Downloads the 1000 Genomes sites file
    (~1 GB, deleted afterwards) and reads one ~70 MB remote region of dbSNP; keeps ~30 MB. Adds no KB tables."""
    if PANEL.exists():
        return
    from . import kb
    PANEL.parent.mkdir(parents=True, exist_ok=True)
    kg = kb.fetch(KG, PANEL.parent / 'kg.sites.vcf.gz')
    tmp = PANEL.with_name('panel.tmp.gz')
    stats = {'sites': 0, 'ambiguous': 0, 'difficult': 0}
    with tempfile.TemporaryDirectory() as wd, open(tmp, 'wb') as fo, \
            subprocess.Popen(['bgzip', '-c'], stdin=subprocess.PIPE, stdout=fo, text=True) as bg:
        assert bg.stdin  # stdin=PIPE
        for src, tag in ((kg, 'AF'), (DBSNP, 'CAF')):  # (htslib saves remote indexes in the working directory)
            cmd = (f'cd {shlex.quote(wd)} && set -o pipefail; bcftools view {shlex.join(SELECT[tag])} -Ou {shlex.quote(str(src))} | '
                   f'bcftools norm -c x -f {shlex.quote(str(core.REF))} -Ou - | bcftools query -f "%CHROM\\t%POS\\t%REF\\t%ALT\\t%{tag}\\n" -')
            prev = None
            for ln in core.lines(['bash', '-c', cmd]):
                c, p, r, a, f = ln.split('\t')
                if prev and prev[:2] == [c, p]:  # several records at one position: drop them all
                    prev[4] = None
                    continue
                if prev:
                    _emit(bg.stdin, prev, stats)
                if tag == 'CAF':  # "ref,alt" frequencies
                    f = f.split(',')[1] if f.count(',') == 1 else '.'
                prev = [c, p, r, a, None if f == '.' else float(f)]
            if prev:
                _emit(bg.stdin, prev, stats)
        bg.stdin.close()
    if bg.returncode:
        raise RuntimeError('bgzip failed')
    core.run(['tabix', '-f', '-s1', '-b2', '-e2', tmp])
    Path(str(tmp) + '.tbi').replace(str(PANEL) + '.tbi')
    tmp.replace(PANEL)
    kg.unlink()
    PANEL.with_suffix('.json').write_text(json.dumps({'sources': [KG, DBSNP], 'maf': MAF, **stats}))


def _emit(out: IO[str], row: list[Any], stats: dict[str, int]) -> None:
    c, p, r, a, f = row
    if f is None:
        stats['ambiguous'] += 1
    elif MAF <= f <= 1 - MAF:
        if core.difficult(c, int(p)):
            stats['difficult'] += 1
        else:
            out.write(f'{c}\t{p}\t{r}\t{a}\t{f}\n')
            stats['sites'] += 1


def _genotype(args: tuple[Path, str, str, Path]) -> tuple[str, str, Sequence[int], list[int]]:
    """Panel genotypes of one chromosome (or region) from a gVCF -> (chrom, VCF text, called positions, counts).

    A variant record decides the panel sites it touches and a reference block never overrides it; failed or
    no-call records (including low-quality 0/0 reference calls, which hide some heterozygotes), other alleles and
    bases inside deletions stay unknown. Haploid calls (male X) become homozygous diploid genotypes.
    """
    gvcf, chrom, region, panel = args
    pos, ref, alt, af = array('l'), [], [], []
    for ln in core.lines(['tabix', panel, region]):
        _, p, r, a, f = ln.split('\t')
        pos.append(int(p))
        ref.append(r)
        alt.append(a)
        af.append(f)
    n = len(pos)
    code = bytearray(b'\x09' * n)  # 0 hom-ref, 1 het, 2 hom-alt, 9 unknown
    fixed = bytearray(n)
    fmt = f'%POS\t%INFO/END\t%REF\t%ALT\t%FILTER\t[%GT]\t[%DP]\t{core.block_depth(gvcf)}\n'
    for ln in core.lines(['bcftools', 'query', '-r', region, '-f', fmt, gvcf]):
        p, end, r, a, flt, gt, dp, mdp = ln.split('\t')
        p = int(p)
        if a == '.':
            d = mdp if mdp not in ('.', '') else dp
            if gt not in ('0/0', '0|0', '0') or flt not in ('PASS', '.') or d in ('.', '') or int(d) < MIN_DP:
                continue
            e = int(end) if end != '.' else p + len(r) - 1
            for i in range(bisect.bisect_left(pos, p), bisect.bisect_right(pos, e)):
                if not fixed[i]:
                    code[i] = 0
            continue
        for i in range(bisect.bisect_left(pos, p + 1), bisect.bisect_right(pos, p + len(r) - 1)):
            fixed[i], code[i] = 1, 9  # inside a deletion
        i = bisect.bisect_left(pos, p)
        if i == n or pos[i] != p or len(r) != 1:
            continue
        alleles = gt.replace('|', '/').split('/')
        alts = a.split(',')
        bases = None if '.' in alleles else [r if x == '0' else alts[int(x) - 1] for x in alleles]
        if bases and any(len(b) != 1 for b in bases):
            continue  # insertion: the anchor base itself is unchanged
        fixed[i] = 1
        if not bases or flt != 'PASS' or r != ref[i]:
            code[i] = 9
        elif len(set(bases)) > 1:
            code[i] = 1
        else:
            code[i] = 2 if bases[0] == alt[i] else 0 if bases[0] == r else 9
    called, text, counts = array('l'), [], [0, 0, 0]
    for i, k in enumerate(code):
        if k != 9:
            called.append(pos[i])
            counts[k] += 1
            text.append(f'{chrom}\t{pos[i]}\t.\t{ref[i]}\t{alt[i]}\t.\t.\tAF={af[i]}\tGT\t{GT[k]}\n')
    return chrom, ''.join(text), called, counts


def runs(gvcf: Path, regions: dict[str, str],
         panel: Path = PANEL) -> tuple[list[list[Any]], dict[str, Sequence[int]], list[int]]:
    """bcftools roh on panel genotypes. regions: {chrom: region}. Returns (runs, called, counts) where runs are
    tidied [chrom, start, end, n_sites, quality] and called = {chrom: sorted called positions}."""
    called, counts = {}, [0, 0, 0]
    with tempfile.TemporaryDirectory() as tmp, ProcessPoolExecutor() as ex, open(Path(tmp) / 'err', 'w+') as err:
        out = Path(tmp) / 'roh.txt'
        # ponytail: default per-bp transition rates, no genetic map; run edges ignore recombination hot/cold spots.
        # Upgrade: -m with the HapMap GRCh38 map in resources/maps plus -M scaling, re-validated on the trio.
        p = subprocess.Popen(['bcftools', 'roh', '-G30', '--AF-tag', 'AF', '-O', 'r', '-o', out, '-'],
                             stdin=subprocess.PIPE, stderr=err, text=True)
        assert p.stdin  # stdin=PIPE
        try:
            p.stdin.write('##fileformat=VCFv4.2\n' + ''.join(f'##contig=<ID={c}>\n' for c in regions) +
                          '##INFO=<ID=AF,Number=A,Type=Float,Description="1000 Genomes allele frequency">\n'
                          '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
                          '#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSAMPLE\n')
            for chrom, text, pos, n in ex.map(_genotype, [(gvcf, c, r, panel) for c, r in regions.items()]):
                p.stdin.write(text)
                called[chrom] = pos
                counts = [a + b for a, b in zip(counts, n)]
        except BrokenPipeError:  # roh stopped early; its stderr says why
            pass
        finally:
            with contextlib.suppress(BrokenPipeError):
                p.stdin.close()
        if p.wait():
            err.seek(0)
            raise RuntimeError(f'bcftools roh failed: {err.read()[-500:]}')
        raw = [ln.split('\t') for ln in out.read_text().splitlines() if ln.startswith('RG')]
    return tidy([(c, int(a), int(b), float(q)) for _, _, c, a, b, _, _, q in raw], called), called, counts


def tidy(raw: Iterable[tuple[str, int, int, float]], called: Mapping[str, Sequence[int]]) -> list[list[Any]]:
    """Split runs where no panel site was called for more than GAP (not assessed there).
    raw: [(chrom, start, end, quality)] -> [[chrom, start, end, n_sites, quality]]."""
    out = []
    for c, a, b, q in raw:
        cp = called[c]
        i, j = bisect.bisect_left(cp, a), bisect.bisect_right(cp, b)
        s = i
        for k in range(i + 1, j + 1):
            if k == j or cp[k] - cp[k - 1] > GAP:
                out.append([c, cp[s], cp[k - 1], k - s, q])
                s = k
    return out


def callable_length(called: Mapping[str, Sequence[int]]) -> int:
    """Sequence spanned by called panel sites, gaps > GAP excluded."""
    return sum(d for cp in called.values() for d in (b - a for a, b in zip(cp, cp[1:])) if d <= GAP)


def x_coverage(rs: list[list[Any]], called: Mapping[str, Sequence[int]]) -> float:
    """Share of the callable X covered by runs >= 1 Mb: ~1 for a single (male) X, well below 1 for two copies."""
    return round(sum(b - a + 1 for c, a, b, n, q in rs if c == 'X' and b - a + 1 >= MIN_LEN) /
                 max(1, callable_length({'X': called['X']})), 3)


def band(froh: float) -> dict[str, Any]:
    _, key, label, rel, exp, text = next(b for b in BANDS if froh < b[0])
    return {'key': key, 'label': label, 'relationship': rel, 'expected': exp and round(exp, 4), 'text': text}


def size_classes(segs: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    out = {k: {'n': 0, 'mb': 0.0} for k in ('1-2', '2-5', '5-10', '>10')}
    for s in segs:
        mb = s['length_mb']
        k = '1-2' if mb < 2 else '2-5' if mb < 5 else '5-10' if mb < 10 else '>10'
        out[k]['n'] += 1
        out[k]['mb'] = round(out[k]['mb'] + mb, 2)
    return out


def expected_f(g: core.Genome) -> dict[str, Any] | None:
    """A child's expected F is the kinship of its parents (family module's KING-robust estimate)."""
    p = core.DATA / 'family' / 'family.json'
    if not p.exists():
        return None
    fam = json.loads(p.read_text())
    for t in fam.get('trios', []):
        if t['child'] == g.id:
            kin = next((r['kinship'] for r in fam.get('pairs', []) if {r['a'], r['b']} == {t['father'], t['mother']}), None)
            if kin is not None:
                return {'f': kin, 'father': t['father'], 'mother': t['mother'],
                        'basis': "Expected F of a child equals the kinship of its parents (KING-robust from both "
                                 "parents' genomes; small values include shared population background)."}
    return None


def carrier_genes(g: core.Genome, segs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Carrier-panel genes (the carrier module's `genes`, keyed by symbol; a list of {symbol} also works)
    overlapping runs >= 1 Mb, where both copies are identical: a recessive variant there would be homozygous."""
    genes = (g.result('carrier') or {}).get('genes') or {}
    syms = [s for s in (genes if isinstance(genes, dict) else
                        [x.get('symbol') or x.get('gene') for x in genes if isinstance(x, dict)]) if s]
    if not syms:
        return None
    from . import variants
    rows = variants.gene_rows(syms)
    hit = sorted(sym for sym, r in rows.items()
                 if any(s['chrom'] == r['chrom'] and s['start'] <= r['end'] and r['start'] <= s['end'] for s in segs))
    return {'panel': len(syms), 'in_roh': len(hit), 'symbols': hit}


def run(g: core.Genome, panel: Path = PANEL) -> dict[str, Any]:
    if not Path(panel).exists():
        raise RuntimeError('ROH SNP panel missing: run `python -m mendel setup`.')
    regions = {c: c for c in core.AUTOSOMES}
    if g.sex == 'male':
        regions['X'] = NONPAR_X
    rs, called, counts = runs(g.gvcf, regions, panel)
    auto = [r for r in rs if r[0] != 'X']
    segs = [{'chrom': c, 'start': a, 'end': b, 'length_mb': round((b - a + 1) / 1e6, 3), 'n_sites': n,
             'quality': round(q, 1)} for c, a, b, n, q in auto if b - a + 1 >= MIN_LEN]
    callable_bp = callable_length({c: v for c, v in called.items() if c != 'X'})
    froh_bp = sum(b - a + 1 for c, a, b, n, q in auto if b - a + 1 >= FROH_LEN)
    froh = froh_bp / callable_bp if callable_bp else 0.0
    bd, exp, total = band(froh), expected_f(g), round(sum(s['length_mb'] for s in segs), 1)
    x = None
    if called.get('X'):
        xr = [b - a + 1 for c, a, b, n, q in rs if c == 'X' and b - a + 1 >= MIN_LEN]
        x = {'covered_fraction': x_coverage(rs, called), 'runs': len(xr),
             'longest_mb': round(max(xr, default=0) / 1e6, 1)}
    notes = []
    per_chrom = {}
    for s in segs:
        if s['length_mb'] * 1e6 >= FROH_LEN:
            per_chrom[s['chrom']] = per_chrom.get(s['chrom'], 0) + s['length_mb']
    top = max(per_chrom.items(), key=lambda kv: kv[1], default=None)
    if top and top[1] >= 10 and top[1] * 1e6 >= 0.6 * froh_bp:
        notes.append(f'Most of the homozygosity is on chromosome {top[0]} ({top[1]:.1f} Mb). Usually this is shared '
                     'ancestry; rarely both copies of a chromosome segment come from one parent (uniparental disomy), '
                     'which matters mainly for imprinted chromosomes (6, 7, 11, 14, 15, 20).')
    if x and x['covered_fraction'] < 0.9:
        notes.append(f"Quality check failed: only {x['covered_fraction']:.0%} of the single male X chromosome came out "
                     'homozygous (expected ~100%); treat these results with caution.')
    big = sum(1 for s in segs if s['length_mb'] >= 10)
    # The summary is shown before the sensitive-content opt-in, so it gives counts only; the relationship reading
    # goes to `interpretation`.
    summary = (f'{len(segs)} run{"s" if len(segs) != 1 else ""} of homozygosity of 1 Mb or more ({total} Mb in total). '
               'The share of the genome in long identical stretches (F_ROH) is reported separately as sensitive information.')
    # Never name a parental relationship: that is private information about the parents, and one child's F_ROH
    # cannot establish it (siblings of the same parents differ widely).
    if exp:
        interp = [f"F_ROH = {froh:.3f}. The parents' own genomes predict about {exp['f']:.3f}; brothers and sisters vary "
                  'widely around this, so this number cannot tell how the parents are related. Long identical stretches '
                  'are common in many communities; their medical relevance is for recessive conditions.']
    else:
        interp = [f'F_ROH = {froh:.3f} ({bd["label"].lower()}). {bd["text"]} Values for any one parental relationship '
                  'vary widely and overlap with neighbouring ones.']
    if big:
        interp.append(f'{big} run{"s are" if big > 1 else " is"} longer than 10 Mb.')
    cg = carrier_genes(g, segs)
    if cg and cg['in_roh']:
        interp.append(f"{cg['in_roh']} of the {cg['panel']} carrier-screening genes lie inside these runs, where both "
                      'copies are identical, so a recessive variant there would be present twice; the carrier results '
                      'cover those genes.')
    limitations = [
        'F_ROH measures how much of the genome carries two identical copies inherited from a shared ancestor. It '
        'suggests, but cannot prove, how closely the parents are related: values scatter widely around the '
        'expectation for any relationship (even between full siblings) and include population background.',
        'Runs shorter than 1.5 Mb are left out of F_ROH because they mostly reflect distant population history.',
        'Allele frequencies come from 1000 Genomes, which has no Middle Eastern population; long runs rest on the '
        'absence of heterozygous sites and are robust to this (European/South Asian frequencies instead changed '
        'F_ROH by less than 0.001 in testing), short runs less so.',
        'GIAB difficult regions (segmental duplications, low mappability, repeats) are masked and stretches over '
        '300 kb without a confident call are not assessed, so runs crossing them are split. Run edges are uncertain '
        'by tens of kilobases, and a large deletion inherited from one parent can look like a run.',
    ]
    if g.sex == 'male':
        limitations.append('Only autosomes are reported; the single male X chromosome serves as a quality control.')
    if counts[0] < 0.1 * sum(counts):
        limitations.append('This file has (almost) no reference calls, so runs rest on variant calls alone and '
                           'unsequenced stretches cannot be told apart from homozygous ones; treat them with caution.')
    out = {
        'summary': summary, 'interpretation': ' '.join(interp + notes),
        'items': [{'id': 'froh', 'title': 'Runs of homozygosity', 'froh': round(froh, 4), 'band': bd,
                   'evidence': 'moderate', 'sensitive': True, 'limitations': limitations[:2]}],
        'segments': segs, 'size_classes': size_classes(segs), 'total_mb': total, 'froh': round(froh, 4),
        'froh_mb': round(froh_bp / 1e6, 1), 'callable_mb': round(callable_bp / 1e6, 1), 'band': bd,
        'expected': exp, 'carrier_genes': cg, 'x_control': x,
        'panel': {'sites_called': sum(counts), 'hom_ref': counts[0], 'het': counts[1], 'hom_alt': counts[2]},
        'notes': notes, 'sensitive': True, 'evidence': 'moderate', 'evidence_basis': EVIDENCE,
        'limitations': limitations, 'sources': SOURCES,
    }
    if callable_bp < MIN_CALLABLE:  # e.g. an exome or a partial file: no "low" verdict from missing data
        out.update(summary=f'Runs of homozygosity were not assessed: confident genotypes span only {callable_bp / 1e6:.0f} '
                           'Mb of the autosomes (a whole genome gives about 2,600 Mb), too little to measure them.',
                   interpretation=None, segments=[], size_classes=size_classes([]), total_mb=None, froh=None,
                   froh_mb=None, band=None, carrier_genes=None, notes=[], evidence='not assessed',
                   items=[{**out['items'][0], 'froh': None, 'band': None, 'evidence': 'not assessed'}])
    return out


def _selfcheck() -> bool:
    """python3 -m mendel.roh: synthetic checks, then sanity and family checks on the imported genomes."""
    global MIN_CALLABLE
    import random
    ok = True

    def check(name: str, cond: bool, detail: object = '') -> None:
        nonlocal ok
        ok &= bool(cond)
        print(f"{'PASS' if cond else 'FAIL'} {name}{' (' + str(detail) + ')' if detail != '' else ''}")

    check('bands: 1/64, 1/16, 0.001, 0.3', [band(x)['relationship'] for x in (1 / 64, 1 / 16, 0.001, 0.3)] ==
          ['second cousins', 'first cousins', 'not closely related', 'first-degree relatives'])
    sc = size_classes([{'length_mb': x} for x in (1.2, 1.9, 2.0, 7.5, 12.0)])
    check('size classes', [v['n'] for v in sc.values()] == [2, 1, 1, 1], sc)
    called = {'1': array('l', [*range(1_000, 3_000_000, 500), *range(3_200_000, 5_000_000, 500),
                               *range(5_400_000, 9_000_000, 500)])}
    t = tidy([('1', 1_000, 8_000_000, 90.0)], called)
    check('a run is split at an unassessed 400 kb gap but not at a 200 kb one', [r[1:4] for r in t] ==
          [[1_000, 4_999_500, 9598], [5_400_000, 8_000_000, 5201]], t)

    hdr = ['##fileformat=VCFv4.2', *(f'##contig=<ID={c}>' for c in '123'),
           '##INFO=<ID=END,Number=1,Type=Integer,Description="End">',
           *(f'##FORMAT=<ID={k},Number=1,Type={t},Description="{k}">' for k, t in
             (('GT', 'String'), ('DP', 'Integer'), ('MIN_DP', 'Integer'))),
           '#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS']
    block = lambda c, a, b, gt='0/0', d=20, flt='PASS': f'{c}\t{a}\t.\tA\t.\t.\t{flt}\tEND={b}\tGT:DP:MIN_DP\t{gt}:{d}:{d}'
    var = lambda c, p, gt, alt='G', flt='PASS', ref='A': f'{c}\t{p}\t.\t{ref}\t{alt}\t50\t{flt}\t.\tGT:DP:MIN_DP\t{gt}:30:.'
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)

        def write(name: str, rows: list[str], panel_rows: Iterable[tuple[int, int, float]]) -> tuple[Path, Path]:
            (tmp / f'{name}.vcf').write_text('\n'.join(hdr + rows) + '\n')
            (tmp / f'{name}.tsv').write_text(''.join(f'{c}\t{p}\tA\tG\t{f}\n' for c, p, f in panel_rows))
            core.run(['bgzip', '-f', tmp / f'{name}.vcf'])
            core.run(['tabix', '-f', '-p', 'vcf', tmp / f'{name}.vcf.gz'])
            core.run(['bgzip', '-f', tmp / f'{name}.tsv'])
            core.run(['tabix', '-f', '-s1', '-b2', '-e2', tmp / f'{name}.tsv.gz'])
            return tmp / f'{name}.vcf.gz', tmp / f'{name}.tsv.gz'

        # one case per panel site: block depth, PASS/FAIL, other allele, no-call, deletion, multi-allelic, haploid,
        # failed (low-quality) reference call
        rows = [block(1, 1, 150), block(1, 151, 250, d=5), var(1, 300, '0/1'), block(1, 300, 300),
                var(1, 400, '1/1'), var(1, 500, '0/1', flt='FAIL'), var(1, 600, '1/1', alt='T'),
                block(1, 601, 750, './.', 3), var(1, 799, '0/1', alt='A', ref='AAA'), block(1, 800, 850),
                var(1, 900, '1/2', alt='G,T'), var(1, 1000, '1'), block(1, 1051, 1150, '0', 15),
                block(1, 1200, 1200, flt='FAIL')]
        gvcf, panel = write('cases', rows, [(1, p, 0.3) for p in range(100, 1300, 100)])
        _, text, pos, counts = _genotype((gvcf, '1', '1', panel))
        got = {int(ln.split('\t')[1]): ln.split('\t')[-1] for ln in text.splitlines()}
        want = {100: '0/0', 300: '0/1', 400: '1/1', 900: '0/1', 1000: '1/1', 1100: '0/0'}
        check('gVCF genotyping edge cases', got == want, got)

        # simulated chromosome 2 with a 6 Mb autozygous run; chromosome 3 coded haploid (like a male X)
        rng, rows, prow = random.Random(7), [], []
        for c in (2, 3):
            p = last = 0
            while p < 20_000_000:
                p += rng.randint(300, 900)
                f = round(rng.uniform(0.05, 0.95), 2)
                prow.append((c, p, f))
                k = 2 * (rng.random() < f) if c == 3 or 8e6 <= p < 14e6 else (rng.random() < f) + (rng.random() < f)
                if k:
                    rows += [block(c, last + 1, p - 1, '0' if c == 3 else '0/0'),
                             var(c, p, '1' if c == 3 else GT[k])]
                    last = p
            rows.append(block(c, last + 1, p, '0' if c == 3 else '0/0'))
        gvcf, panel = write('input', rows, prow)
        rs, called, _ = runs(gvcf, {'2': '2', '3': '3'}, panel=panel)
        r2 = [r for r in rs if r[0] == '2' and r[2] - r[1] + 1 >= MIN_LEN]
        check('simulated 6 Mb run recovered within 20 kb',
              len(r2) == 1 and abs(r2[0][1] - 8e6) < 2e4 and abs(r2[0][2] - 14e6) < 2e4, [r[1:3] for r in r2])
        r3 = [r for r in rs if r[0] == '3']
        cov = sum(r[2] - r[1] + 1 for r in r3) / callable_length({'3': called['3']})
        check('haploid chromosome comes out as one run', len(r3) == 1 and cov > 0.99, f'{len(r3)} run(s), {cov:.3f}')

        # end to end on the simulated genome (two 20 Mb chromosomes): not assessed rather than "low"; with the
        # callable floor lifted, the extreme reading stays out of the summary that is shown before the opt-in
        g = core.Genome.__new__(core.Genome)
        g.id, g.dir, g.meta = 'selfcheck', tmp, {}
        r = run(g, panel)
        check('a partial genome is reported as not assessed', r['froh'] is None and r['band'] is None and
              not r['segments'] and 'not assessed' in r['summary'], r['summary'])
        floor, MIN_CALLABLE = MIN_CALLABLE, 0
        try:
            r = run(g, panel)
        finally:
            MIN_CALLABLE = floor
        check('summary names no relationship; interpretation does', r['band']['key'] == 'extreme' and
              'first-degree' in r['interpretation'] and not any(w in r['summary'] for w in ('cousin', 'relative')),
              f"F={r['froh']}")

    if not PANEL.exists():
        print('SKIP real-data checks: panel missing (python -m mendel setup)')
        return ok
    rows = [ln.split('\t') for r in ('1:50000000-50100000', '12:60000000-60100000', '22:40000000-40100000',
                                      'X:60000000-60300000') for ln in list(core.lines(['tabix', PANEL, r]))[:15]]
    bad = [r[:3] for r in rows if core.refseq(r[0], int(r[1])) != r[2]]
    check(f'panel REF alleles match the reference ({len(rows)} sampled sites)', len(rows) >= 40 and not bad, bad)
    gs = {g.id: g for g in core.genomes()}
    res = {gid: g.result('roh') for gid, g in gs.items()}
    for gid, r in res.items():
        if not r or 'error' in r:
            print(f'SKIP {gid}: no roh result')
            continue
        if r.get('froh') is None:
            check(f'{gid}: assessed', False, r['summary'])
            continue
        check(f'{gid}: F_ROH in range, interpretation kept out of the summary', 0 <= r['froh'] < 0.25 and
              r.get('interpretation') and 'F_ROH =' not in r['summary'], r['froh'])
        check(f'{gid}: callable length', 2400 < r['callable_mb'] < 2900, r['callable_mb'])
        if gs[gid].sex == 'male':
            check(f'{gid}: male X (positive control) is covered by long runs', r['x_control']['covered_fraction'] > 0.9,
                  r['x_control'])
        e = r.get('expected')
        if e:
            check(f"{gid}: F_ROH {r['froh']:.3f} within 0.03 of parents' kinship {e['f']:.3f}", abs(r['froh'] - e['f']) < 0.03)
            ibs0 = _parents_ibs0(r['segments'], e['father'], e['mother'])
            if ibs0:
                check(f"{gid}: parents share a haplotype inside the child's runs (parents' IBS0 inside "
                      f'{ibs0[0]:.4f} vs outside {ibs0[1]:.4f})', ibs0[0] < 0.2 * ibs0[1])
    female = next((g for g in gs.values() if g.sex == 'female'), None)
    if female:
        cov = x_coverage(*runs(female.gvcf, {'X': NONPAR_X})[:2])
        check(f'{female.id}: female X (negative control) is mostly not in runs >= 1 Mb', cov < 0.5, cov)
    print('ALL PASS' if ok else 'SOME CHECKS FAILED')
    return ok


def _parents_ibs0(segs: list[dict[str, Any]], father: str, mother: str) -> tuple[float, float] | None:
    """Opposite-homozygote (IBS0) rate between the parents inside vs outside a child's runs >= 1.5 Mb, from the
    family module's genotype matrix. Autozygous runs copy one ancestral haplotype that both parents carry, so
    IBS0 between the parents must (nearly) vanish there."""
    import gzip
    m, ids = core.DATA / 'family' / 'snps.tsv.gz', core.DATA / 'family' / 'snps.tsv.ids'
    order = ids.read_text().split(',') if ids.exists() and m.exists() else []
    if father not in order or mother not in order:
        return None
    f, mo = order.index(father), order.index(mother)
    by = {}
    for s in segs:
        if s['length_mb'] * 1e6 >= FROH_LEN:
            by.setdefault(s['chrom'], []).append((s['start'], s['end']))
    n = [[0, 0], [0, 0]]  # inside/outside x sites/IBS0
    with gzip.open(m, 'rt') as fh:
        for ln in fh:
            c, p, _, _, d = ln.rstrip('\n').split('\t')
            a, b = d[f], d[mo]
            if a == '9' or b == '9' or c not in core.AUTOSOMES:
                continue
            k = 0 if any(s <= int(p) <= e for s, e in by.get(c, ())) else 1
            n[k][0] += 1
            n[k][1] += abs(int(a) - int(b)) == 2
    return n[0][1] / max(1, n[0][0]), n[1][1] / max(1, n[1][0])


if __name__ == '__main__':
    raise SystemExit(0 if _selfcheck() else 1)
