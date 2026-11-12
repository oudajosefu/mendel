"""Core: paths, external tools, the genome registry and genotype lookup.

Everything personal lives under DATA, everything downloadable under RES.
Source files (e.g. an external drive) are only ever opened for reading.
"""
import bisect
import functools
import json
import os
import shutil
import subprocess
import tempfile
from array import array
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict

Site = tuple[str, int, str, str]  # (chrom, pos, ref, alt) on GRCh38: Ensembl names, normalised
Cmd = Sequence[str | os.PathLike[str]]  # a command line; run() and lines() take paths as they are


class Call(TypedDict):
    """A genotype from Genome.genotypes()."""
    dosage: int | None  # copies of alt (0..ploidy); None when not called
    ploidy: int
    state: Literal['alt', 'ref', 'other', 'nocall']
    dp: NotRequired[int | None]
    gq: NotRequired[int | None]
    filter: NotRequired[str]
    gt: NotRequired[str]
    other: NotRequired[str]  # the ALT seen instead, e.g. 'A>G'

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get('MENDEL_DATA', ROOT / 'data'))
RES = Path(os.environ.get('MENDEL_RESOURCES', ROOT / 'resources'))
GENOMES = DATA / 'genomes'
SETTINGS = DATA / 'settings.json'  # the app's own settings; Ask AI keeps its keys apart, in data/ai/settings.json
REF = RES / 'ref' / 'GRCh38.fa.gz'
GFF = RES / 'ensembl' / 'Homo_sapiens.GRCh38.116.gff3.gz'
KB = RES / 'kb.sqlite'

AUTOSOMES = [str(i) for i in range(1, 23)]
REF_BLOCK = 'ALT="." || ALT="<*>" || ALT="<NON_REF>"'  # gVCF reference records (bcftools, GATK/DRAGEN styles)
CHROMS = AUTOSOMES + ['X', 'Y', 'MT']
# GRCh38 pseudo-autosomal regions (1-based, inclusive)
PAR = {'X': [(10001, 2781479), (155701383, 156030895)],
       'Y': [(10001, 2781479), (56887903, 57217415)]}


def in_par(chrom: str, pos: int) -> bool:
    return any(a <= pos <= b for a, b in PAR.get(chrom, ()))


def settings() -> dict[str, Any]:
    """The app's local settings ({} until one is saved)."""
    try:
        s = json.loads(SETTINGS.read_text())
    except (OSError, ValueError):
        return {}
    return s if isinstance(s, dict) else {}


def save_setting(key: str, value: Any) -> None:
    s = settings() | {key: value}
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix('.tmp')
    tmp.write_text(json.dumps(s, indent=1))
    tmp.replace(SETTINGS)


def run(cmd: Cmd, stdin: str | None = None, capture: bool = True) -> str:
    """Run a command list; raise with stderr on failure; return stdout text."""
    p = subprocess.run([str(c) for c in cmd], input=stdin, capture_output=capture, text=True)
    if p.returncode:
        raise RuntimeError(f"{' '.join(map(str, cmd))} failed:\n{(p.stderr or '')[-2000:]}")
    return p.stdout


def lines(cmd: Cmd) -> Iterator[str]:
    """Stream stdout lines of a command (no trailing newline); stderr is kept for the error message."""
    with tempfile.TemporaryFile() as err:
        with subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, text=True,
                              stderr=err, bufsize=1 << 20) as p:
            assert p.stdout  # stdout=PIPE
            for line in p.stdout:
                yield line.rstrip('\n')
        if p.returncode not in (0, None, -13):  # -13: SIGPIPE when caller stops early
            err.seek(0)
            tail = err.read().decode(errors='replace').strip().splitlines()[-5:]
            raise RuntimeError(f"{cmd[0]} exited {p.returncode}: {' | '.join(tail)}")


def refseq(chrom: str, start: int, end: int | None = None) -> str:
    """Reference bases (1-based, inclusive), e.g. to validate curated variant definitions."""
    out = run(['samtools', 'faidx', REF, f'{chrom}:{start}-{end or start}'])
    return ''.join(out.splitlines()[1:]).upper()


@functools.cache
def _giab(tag: str, chrom: str) -> 'tuple[array[int], array[int]]':  # quoted: array[int] needs Python 3.12 at runtime
    starts, ends = array('l'), array('l')
    f = RES / 'giab' / f'{tag}.bed.gz'
    if f.exists():
        for ln in lines(['tabix', f, chrom]):
            _, a, b = ln.split('\t')[:3]
            starts.append(int(a))
            ends.append(int(b))
    return starts, ends


def difficult(chrom: str, pos: int, end: int | None = None) -> list[str]:
    """GIAB v3.6 difficult-region tags overlapping [pos, end] (1-based): subset of
    'lowmap_segdup' (paralogs, low mappability), 'repeat' (tandem repeats/homopolymers), 'difficult' (any)."""
    end = end or pos
    tags: list[str] = []
    for tag in ('lowmap_segdup', 'repeat', 'difficult'):
        starts, ends = _giab(tag, chrom)
        i = bisect.bisect_right(starts, end - 1) - 1  # BED is 0-based half-open
        if i >= 0 and ends[i] >= pos:
            tags.append(tag)
    return tags


def need(tool: str) -> None:
    if not shutil.which(tool):
        raise SystemExit(f'Missing required tool: {tool} (macOS: brew install bcftools samtools htslib)')


class Genome:
    """A person's imported genome: data/genomes/<id>/ with meta.json + VCFs + results/."""

    def __init__(self, gid: str) -> None:
        self.id = gid
        self.dir = GENOMES / gid
        self.meta: dict[str, Any] = json.loads((self.dir / 'meta.json').read_text())

    # paths
    @property
    def gvcf(self) -> Path: return self.dir / 'input.vcf.gz'        # original calls incl. reference blocks
    @property
    def variants(self) -> Path: return self.dir / 'variants.vcf.gz'  # normalised, annotated, alt-only
    @property
    def sv(self) -> Path: return self.dir / 'sv.vcf.gz'
    @property
    def cnv(self) -> Path: return self.dir / 'cnv.vcf.gz'
    @property
    def name(self) -> str: return self.meta.get('name', self.id)
    @property
    def sex(self) -> str | None: return self.meta.get('sex', {}).get('call')  # 'male' | 'female' | None

    def save(self) -> None:
        (self.dir / 'meta.json').write_text(json.dumps(self.meta, indent=1))

    def result(self, key: str) -> Any:
        p = self.dir / 'results' / f'{key}.json'
        return json.loads(p.read_text()) if p.exists() else None

    def save_result(self, key: str, obj: Any) -> None:
        p = self.dir / 'results' / f'{key}.json'
        p.parent.mkdir(exist_ok=True)
        tmp = p.with_suffix('.tmp')
        tmp.write_text(json.dumps(obj, separators=(',', ':')))
        tmp.replace(p)

    def ploidy(self, chrom: str, pos: int) -> int:
        if chrom == 'MT':
            return 1
        if chrom in ('X', 'Y') and self.sex == 'male' and not in_par(chrom, pos):
            return 1
        if chrom == 'Y' and self.sex == 'female':
            return 0
        return 2

    def genotypes(self, sites: Iterable[Site], min_dp: int = 0) -> dict[Site, Call]:
        """Genotype lookup that treats gVCF reference blocks as real hom-ref calls.

        sites: iterable of (chrom, pos, ref, alt) on GRCh38 (Ensembl names, normalised).
        Returns {site: call} where call = {'dosage': copies of alt (0..ploidy) or None,
        'ploidy', 'state': 'alt'|'ref'|'other'|'nocall', 'dp', 'gq', 'filter'}.
        Male non-PAR X/Y calls are re-coded as haploid whatever the file says.
        """
        sites = sorted(set(sites), key=lambda s: (CHROMS.index(s[0]) if s[0] in CHROMS else 99, s[1]))
        out: dict[Site, Call] = {s: {'dosage': None, 'ploidy': self.ploidy(s[0], s[1]), 'state': 'nocall'} for s in sites}
        if not sites:
            return out
        with tempfile.NamedTemporaryFile('w', suffix='.tsv', delete=False) as t:
            for c, p in sorted({(s[0], s[1]) for s in sites}, key=lambda x: (CHROMS.index(x[0]) if x[0] in CHROMS else 99, x[1])):
                t.write(f'{c}\t{p}\n')
        try:
            want: dict[tuple[str, int], list[Site]] = {}
            for s in sites:
                want.setdefault((s[0], s[1]), []).append(s)
            # 1) exact allele matches in the normalised variant file
            fmt = '%CHROM\t%POS\t%REF\t%ALT\t%FILTER\t[%GT]\t[%DP]\t[%GQ]\n'
            for ln in lines(['bcftools', 'query', '-R', t.name, '-f', fmt, self.variants]):
                c, p, r, a, flt, gt, dp, gq = ln.split('\t')
                p = int(p)
                for s in want.get((c, p), ()):
                    ploidy = out[s]['ploidy']
                    alleles = gt.replace('|', '/').split('/')
                    n_alt = sum(x == '1' for x in alleles)
                    if (r, a) == (s[2], s[3]):
                        dosage = min(n_alt, ploidy) if ploidy else 0
                        out[s] = {'dosage': dosage, 'ploidy': ploidy, 'state': 'alt' if dosage else 'ref',
                                  'dp': _int(dp), 'gq': _int(gq), 'filter': flt, 'gt': gt}
                    elif out[s]['state'] == 'nocall':
                        out[s] = {'dosage': 0, 'ploidy': ploidy, 'state': 'other', 'dp': _int(dp),
                                  'gq': _int(gq), 'filter': flt, 'other': f'{r}>{a}'}
            # 2) reference blocks (records with ALT '.') covering the remaining sites
            todo: dict[str, list[int]] = {}
            for s in sites:
                if out[s]['state'] == 'nocall':
                    todo.setdefault(s[0], []).append(s[1])
            todo = {c: sorted(set(v)) for c, v in todo.items()}
            if todo:
                fmt = f'%CHROM\t%POS\t%INFO/END\t%FILTER\t[%GT]\t[%DP]\t{block_depth(self.gvcf)}\n'
                for ln in lines(['bcftools', 'query', '-R', t.name, '-i', REF_BLOCK, '-f', fmt, self.gvcf]):
                    c, p, end, flt, gt, dp, mindp = ln.split('\t')
                    p, end = int(p), (int(end) if end != '.' else int(p))
                    if '0' not in gt or flt not in ('PASS', '.'):  # './.' = not called; failed blocks certify nothing
                        continue
                    depth = _int(mindp) if mindp != '.' else _int(dp)
                    if min_dp and (depth is None or depth < min_dp):  # unknown depth certifies nothing
                        continue
                    pos = todo.get(c, [])
                    for q in pos[bisect.bisect_left(pos, p):bisect.bisect_right(pos, end)]:
                        for s in want[(c, q)]:
                            if out[s]['state'] == 'nocall':
                                out[s] = {'dosage': 0, 'ploidy': out[s]['ploidy'], 'state': 'ref',
                                          'dp': depth, 'filter': flt}
        finally:
            os.unlink(t.name)
        return out


@functools.cache
def block_depth(path: Path) -> str:
    """bcftools query snippet for a gVCF block's minimum depth (providers name it differently)."""
    hdr = run(['bcftools', 'view', '-h', path])
    return '%INFO/MinDP' if 'ID=MinDP,' in hdr else '[%MIN_DP]' if 'ID=MIN_DP,' in hdr else '[%DP]'


def _int(x: str) -> int | None:
    try:
        return int(x)
    except ValueError:
        return None


def genomes() -> list[Genome]:
    """All imported genomes, oldest first."""
    if not GENOMES.exists():
        return []
    gs = [Genome(p.name) for p in GENOMES.iterdir() if (p / 'meta.json').exists()]
    return sorted(gs, key=lambda g: g.meta.get('created', ''))


def find(name_or_id: str) -> Genome:
    for g in genomes():
        if name_or_id in (g.id, g.name) or name_or_id.lower() == g.name.lower():
            return g
    raise KeyError(f'No genome named {name_or_id!r}')
