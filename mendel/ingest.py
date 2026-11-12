"""Import a genome: copy the source files (read-only), normalise, annotate, sex-check, QC.

Sources are only ever read. All writes go to data/genomes/<id>/.
"""
import datetime
import gzip
import re
import shutil
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any, BinaryIO

from .core import CHROMS, GENOMES, GFF, REF, RES, Cmd, Genome, block_depth, lines, need, run

CLINVAR = RES / 'clinvar' / 'clinvar.norm.vcf.gz'
CLINVAR_COLS = 'INFO/CLNSIG,INFO/CLNREVSTAT,INFO/CLNDN,INFO/CLNSIGCONF,INFO/CLNVID,INFO/GENEINFO,INFO/CLNVC,INFO/ONC'
LEN_CHR1 = {248956422: 'GRCh38', 249250621: 'GRCh37'}


def slug(name: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'genome'


def header(path: str | Path, limit: int = 50000) -> list[str]:
    """Header lines of a (b)gzipped or plain VCF."""
    op = gzip.open if _is_gz(path) else open
    out = []
    with op(path, 'rt', errors='replace') as f:
        for i, ln in enumerate(f):
            if not ln.startswith('#') or i > limit:
                break
            out.append(ln.rstrip('\n'))
    return out


def _is_gz(path: str | Path) -> bool:
    with open(path, 'rb') as f:
        return f.read(2) == b'\x1f\x8b'


def _is_bgzf(path: str | Path) -> bool:
    with open(path, 'rb') as f:
        h = f.read(16)
    return h[:4] == b'\x1f\x8b\x08\x04' and h[12:14] == b'BC'


def sniff(path: str | Path) -> dict[str, Any]:
    """Classify a genomic file by content, never by trusting the name alone."""
    p = Path(path)
    name = p.name.lower()
    if re.search(r'\.(fq|fastq)(\.gz)?$', name):
        return {'kind': 'fastq'}
    if name.endswith('.txt') or name.endswith('.csv'):
        op = gzip.open if _is_gz(p) else open
        with op(p, 'rt', errors='replace') as f:
            head = f.read(4000).lower()
        return {'kind': 'chip' if 'rsid' in head else 'unknown'}
    if not re.search(r'\.vcf(\.gz|\.bgz)?$', name):
        return {'kind': 'unknown'}
    hdr = header(p)
    text = '\n'.join(hdr)
    samples = hdr[-1].split('\t')[9:] if hdr and hdr[-1].startswith('#CHROM') else []
    m = re.search(r'##contig=<ID=(chr)?1,length=(\d+)', text)
    build = LEN_CHR1.get(int(m.group(2))) if m else ('GRCh38' if 'GRCh38' in text else 'GRCh37' if 'GRCh37' in text or 'hg19' in text else None)
    kind = ('sv' if 'SVTYPE' in text and ('Manta' in text or 'MATEID' in text) else
            'cnv' if 'Canvas' in text or 'ID=CN0' in text or 'CNVLEN' in text else 'small')
    return {'kind': kind, 'build': build, 'chr_prefix': bool(re.search(r'##contig=<ID=chr', text)),
            'gvcf': 'MinDP' in text or '<NON_REF>' in text or 'END,Number=1' in text,
            'samples': samples, 'caller': _caller(hdr)}


def _caller(hdr: list[str]) -> str | None:
    for ln in hdr:
        if ln.startswith('##bcftools_callVersion='):
            return 'bcftools call ' + ln.split('=', 1)[1].split('+')[0]
    for key in ('##DRAGEN', '##GATKCommandLine', '##DeepVariant', '##source='):
        for ln in hdr:
            if ln.startswith(key) and 'Sequencing.com' not in ln:
                return ln[2:].split('=', 1)[-1][:60] if key == '##source=' else key[2:]
    return None


def scan_folder(folder: str | Path) -> dict[str, Any]:
    """Find the usable files in a provider download folder (e.g. Sequencing.com)."""
    found: dict[str, Any] = {'small': None, 'sv': None, 'cnv': None, 'chip': None, 'fastq': []}
    for p in sorted(Path(folder).iterdir()):
        if p.name.startswith('.') or not p.is_file():
            continue
        k = sniff(p)['kind']
        if k == 'fastq':
            found['fastq'].append(str(p))
        elif k in found and not found[k]:
            found[k] = str(p)
    return found


def _copy_vcf(src: str | Path, dst: Path, chr_prefix: bool) -> None:
    """Read-only copy of src into dst as bgzipped VCF with Ensembl contig names, indexed."""
    if chr_prefix:
        ren = dst.with_suffix('.chrnames')
        ren.write_text(''.join(f'chr{c}\t{c}\n' for c in CHROMS[:-1]) + 'chrM\tMT\n')
        run(['bcftools', 'annotate', '--rename-chrs', ren, '-Oz', '-o', dst, src])
        ren.unlink()
    elif _is_bgzf(src):
        shutil.copyfile(src, dst)
    else:
        op = gzip.open if _is_gz(src) else open
        with op(src, 'rb') as fi, open(dst, 'wb') as fo:
            run_bgzip(fi, fo)
    run(['tabix', '-f', '-p', 'vcf', dst])


def run_bgzip(fi: BinaryIO | gzip.GzipFile, fo: BinaryIO) -> None:
    import subprocess
    p = subprocess.Popen(['bgzip', '-c'], stdin=subprocess.PIPE, stdout=fo)
    assert p.stdin  # stdin=PIPE
    shutil.copyfileobj(fi, p.stdin, 1 << 20)
    p.stdin.close()
    if p.wait():
        raise RuntimeError('bgzip failed')


def import_genome(name: str, vcf: str | Path, sv: str | None = None, cnv: str | None = None, chip: str | None = None,
                  fastq: Iterable[str] = (), progress: Callable[[str], object] = print) -> Genome:
    """Create data/genomes/<id>/ from a person's files. Returns the Genome."""
    for t in ('bcftools', 'tabix', 'bgzip'):
        need(t)
    if not REF.exists() or not GFF.exists():
        raise SystemExit('Reference data missing: run `python -m mendel setup` first.')
    info = sniff(vcf)
    if info['kind'] != 'small':
        raise ValueError(f'{vcf} does not look like a small-variant VCF ({info["kind"]})')
    if info['build'] != 'GRCh38':
        raise ValueError(f'Only GRCh38 VCFs are supported for now (found {info["build"] or "unknown build"}).')
    if len(info['samples']) != 1:
        raise ValueError(f'Expected a single-sample VCF, found {len(info["samples"])} samples.')

    gid = slug(name)
    d = GENOMES / gid
    if d.exists():
        raise FileExistsError(f'A genome with id {gid!r} already exists.')
    d.mkdir(parents=True)
    meta = {'name': name, 'id': gid, 'created': datetime.datetime.now().isoformat(timespec='seconds'),
            'build': 'GRCh38', 'status': 'importing', 'source': {'vcf': str(vcf), 'sv': sv, 'cnv': cnv,
            'chip': chip, 'fastq': list(fastq)}, 'sample': info['samples'][0], 'caller': info['caller'],
            'gvcf': info['gvcf']}
    (d / 'meta.json').write_text('{}')
    g = Genome.__new__(Genome)
    g.id, g.dir, g.meta = gid, d, meta
    g.save()

    def step(msg: str) -> None:
        g.meta['status'] = f'importing: {msg}'
        g.save()
        progress(f'[{name}] {msg}')

    step('copying calls')
    _copy_vcf(vcf, g.gvcf, info['chr_prefix'])
    for src, dst in ((sv, g.sv), (cnv, g.cnv)):
        if src:
            _copy_vcf(src, dst, sniff(src)['chr_prefix'])

    step('checking sex chromosomes')
    g.meta['sex'] = infer_sex(g)
    g.save()

    step('normalising and annotating variants')
    normalise(g)

    step('quality metrics')
    g.meta['qc'] = qc(g)
    g.meta['status'] = 'ready'
    g.save()
    progress(f'[{name}] imported as {gid}')
    return g


def normalise(g: Genome) -> None:
    """Alt-only, left-aligned, biallelic, consequence- and ClinVar-annotated variant file."""
    tmp = g.dir / 'csq.tmp.bcf'
    steps = [['bcftools', 'view', '-r', ','.join(CHROMS), '-i', 'GT="alt"', '-Ou', g.gvcf],
             ['bcftools', 'norm', '-m', '-any', '-f', REF, '-c', 'w', '-Ou', '-'],
             ['bcftools', 'view', '-i', 'GT="alt" && ALT!="*" && ALT!="<*>"', '-Ou', '-'],
             ['bcftools', 'csq', '-f', REF, '-g', GFF, '--local-csq', '-s', '-', '-Ob', '-o', tmp, '--write-index=csi', '-']]
    errs = pipeline(steps, g.dir)
    # annotate needs an indexed input when the annotation source is a VCF, hence the temporary BCF
    if CLINVAR.exists():
        run(['bcftools', 'annotate', '-a', CLINVAR, '-c', CLINVAR_COLS, '--pair-logic', 'exact',
             '-Oz', '-o', g.variants, '--write-index=tbi', tmp])
    else:
        run(['bcftools', 'view', '-Oz', '-o', g.variants, '--write-index=tbi', tmp])
    tmp.unlink()
    Path(str(tmp) + '.csi').unlink()
    g.meta['normalise'] = {'ref_mismatch_warnings': errs[1].count('REF_MISMATCH'), 'clinvar': CLINVAR.exists()}


def pipeline(steps: Sequence[Cmd], workdir: Path) -> list[str]:
    """Run commands connected by pipes; stderr goes to files so chatty tools cannot deadlock."""
    import subprocess
    import tempfile
    procs, files, prev = [], [], None
    for i, cmd in enumerate(steps):
        err = tempfile.TemporaryFile(dir=workdir)
        last = i == len(steps) - 1
        p = subprocess.Popen([str(c) for c in cmd], stdin=prev, stdout=None if last else subprocess.PIPE, stderr=err)
        if prev:
            prev.close()
        prev = p.stdout
        procs.append(p)
        files.append(err)
    out, failed = [], []
    for cmd, p, err in zip(steps, procs, files):
        p.wait()
        err.seek(0)
        out.append(err.read().decode(errors='replace'))
        err.close()
        if p.returncode:
            failed.append(f'{" ".join(map(str, cmd[:2]))} (exit {p.returncode}): {out[-1][-800:]}')
    if failed:
        raise RuntimeError('pipeline failed:\n' + '\n'.join(failed))
    return out


def infer_sex(g: Genome) -> dict[str, Any]:
    """Sex from the data itself: X heterozygosity (or haploid coding) and Y calls."""
    het = hom = hap = 0
    for gt in lines(['bcftools', 'query', '-r', 'X:2781480-155701382', '-i', 'GT="alt" && FILTER="PASS"',
                     '-f', '[%GT]\n', g.gvcf]):
        a = gt.replace('|', '/').split('/')
        if len(a) == 1:
            hap += 1
        elif a[0] != a[1]:
            het += 1
        else:
            hom += 1
    y = sum(1 for _ in lines(['bcftools', 'query', '-r', 'Y:2781480-56887902', '-i', 'GT="alt" && FILTER="PASS"',
                              '-f', '%POS\n', g.gvcf]))
    dip = het + hom
    ratio = het / dip if dip else 0.0
    x_says = 'male' if hap > dip or ratio < 0.2 else 'female' if ratio > 0.4 else None
    y_says = 'male' if y > 500 else 'female' if y < 50 else None
    call = x_says if x_says == y_says or not y_says else y_says if not x_says else None
    notes = []
    if call == 'male' and dip > hap:
        notes.append('The file codes the male X chromosome as diploid; it is treated as haploid outside the PARs.')
    if x_says and y_says and x_says != y_says:
        notes.append('X and Y evidence disagree (possible sex-chromosome variation or sample issue).')
    return {'call': call, 'x_het_ratio': round(ratio, 3), 'x_haploid_calls': hap, 'x_diploid_calls': dip,
            'y_variant_calls': y, 'notes': notes}


def qc(g: Genome) -> dict[str, Any]:
    """Variant counts, Ti/Tv, het/hom, and how much of the genome was confidently called."""
    s = {}
    for ln in lines(['bcftools', 'stats', '-s', '-', '-f', 'PASS', '-r', ','.join(CHROMS[:22]), g.variants]):
        f = ln.split('\t')
        if f[0] == 'SN':
            key = f[2].rstrip(':')
            if key in ('number of SNPs', 'number of indels', 'number of records'):
                s[key.replace('number of ', '')] = int(f[3])
        elif f[0] == 'TSTV':
            s['ts_tv'] = float(f[4])
        elif f[0] == 'PSC':
            s['hom_alt'], s['het'] = int(f[4]), int(f[5])
    if s.get('hom_alt'):
        s['het_hom_ratio'] = round(s['het'] / s['hom_alt'], 2)
    called = good = 0
    fmt = f'%POS\t%INFO/END\t%FILTER\t[%GT]\t[%DP]\t{block_depth(g.gvcf)}\n'
    for ln in lines(['bcftools', 'query', '-r', ','.join(CHROMS[:22]), '-f', fmt, g.gvcf]):
        pos, end, flt, gt, dp, mindp = ln.split('\t')
        if gt.startswith('.') or flt not in ('PASS', '.'):  # failed records are not confidently called
            continue
        n = (int(end) - int(pos) + 1) if end != '.' else 1
        called += n
        d = mindp if mindp != '.' else dp
        if d not in ('.', '') and int(d) >= 10:
            good += n
    dps = sorted(int(x) for x in lines(['bcftools', 'query', '-r', '20', '-i', 'TYPE="snp" && FILTER="PASS"',
                                        '-f', '[%DP]\n', g.variants]) if x.isdigit())
    if dps:
        s['median_depth'] = dps[len(dps) // 2]  # depth at called SNVs on chr20, a typical autosome
    autosomal = sum(nonN_lengths()[c] for c in CHROMS[:22])
    s['called_fraction'] = round(min(called / autosomal, 1), 4)
    s['depth10_fraction'] = round(min(good / autosomal, 1), 4)
    return s


def nonN_lengths() -> dict[str, int]:
    """Per-chromosome count of non-N reference bases (computed once, cached next to the FASTA)."""
    import json
    cache = REF.parent / 'nonN.json'
    if not cache.exists():
        counts, chrom = {}, None
        with gzip.open(REF, 'rb') as f:
            for ln in f:
                if ln[:1] == b'>':
                    chrom = ln[1:].split()[0].decode()
                    counts[chrom] = 0
                else:
                    ln = ln.rstrip()
                    counts[chrom] += len(ln) - ln.count(b'N') - ln.count(b'n')
        cache.write_text(json.dumps({c: counts[c] for c in CHROMS if c in counts}))
    return json.loads(cache.read_text())


def import_folder(folder: str | Path, name: str, progress: Callable[[str], object] = print) -> Genome:
    """Import a provider folder (e.g. a Sequencing.com download) without modifying it."""
    f = scan_folder(folder)
    if not f['small']:
        raise ValueError(f'No small-variant VCF found in {folder}')
    return import_genome(name, f['small'], f['sv'], f['cnv'], f['chip'], f['fastq'], progress)

