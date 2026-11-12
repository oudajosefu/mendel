"""Chromosome view: one person's genome as chromosomes, from the karyotype down to the DNA letters.

Not a per-genome module (nothing is saved): every answer is read on request from the cytogenetic bands bundled in
data/cytobands.json, the knowledge base, the reference and the person's own files. Positions are GRCh38, 1-based and
inclusive; `unlocked` is the comma-separated list of opt-ins the viewer gave for this person (health, apoe, roh, family),
and whatever needs one that is missing is left out here, before it reaches the page.

GET /api/chromosomes -> {chromosomes: [{name, length, centromere: [start, end] | None, bands: [[start, end, band,
  stain]]}], par, sources}: the ideogram, the same for everyone.
GET /api/chromosomes/marks?genome=&unlocked= -> {sex, copies: {chrom: 0 | 1 | 2 | None}, parents, items, locked}: where
  the person's results sit. A mark is {module, kind, label, detail, gene, chrom, start, end, pin}: pin marks are worth a
  pin on the karyotype (findings, risk alleles, traits, medication genes with guidance, long identical stretches, the two
  lineages); the others give context once their region is in view (the genes a panel screened, the other pharmacogenes).
GET /api/chromosomes/view?genome=&chrom=&start=&end=&unlocked= -> one window, in the explorer's envelope {summary,
  items, limitations, sources}: items are the person's variants in the shared variant shape plus tier, evidence,
  notable, end, kind (snv | ins | del | mnv), impact (lof | protein | silent | other) and, when it is known, copy (0: the
  chromosome from the father, 1: the one from the mother). It adds region {chrom, start, end, length, band, band_end,
  detail}, copies {n, kind, par, phased, parents}, genes [{symbol, name, start, end, strand, biotype, sensitive,
  transcript, exons, cds}], marks, shown (all | notable | None: the window is too wide to list variants),
  variant_count, density {start, bin, counts}, reads [[start, end, state, depth]] (state ref: confidently reference,
  var: a PASS variant, low: read but not confidently; a stretch without an entry has no record), difficult
  {lowmap_segdup, repeat}, known {clinvar, gwas}, structural, sequence, codons [{gene, strand, items: [[number, amino
  acid, [the codon's three positions in reading order]]]}] and locked (the opt-ins that could hide something in this
  window, from public facts only). How much a window carries follows its width (LETTERS, DETAIL, KNOWN, CODING).
GET /api/chromosomes/locate?q=&genome= -> where a gene, rsID, band, chromosome or position is: {kind, label, chrom,
  start, end, frame: [start, end] (a window that shows it in context), gene}; q may hold several, separated by commas
  (then {items, unknown}).
"""
import bisect
import functools
import itertools
import json
import re
import sqlite3
from collections.abc import Callable, Collection, Iterable, Mapping
from pathlib import Path
from typing import Any, cast

from . import core, kb, variants
from .server import Handler, route

BANDS = Path(__file__).parent / 'data' / 'cytobands.json'
GATES = frozenset(('health', 'apoe', 'roh', 'family'))
LETTERS = 12_000  # windows up to this many bases carry the reference letters and the codons of the genes' transcripts,
DETAIL = 400_000  # ... every variant, how well each stretch was read and the difficult regions,
KNOWN = 3_000_000  # ... exon structures, the notable variants, ClinVar's pathogenic records, GWAS sites and SV calls,
CODING = 5_000_000  # ... and every named gene; wider windows list protein-coding genes only
MAX_PHASED = 2000  # heterozygous variants traced to a parent in one window
MAX_KNOWN = 600  # ClinVar records and GWAS sites listed in one window
MIN_DP = 8  # the depth that certifies a reference block, as everywhere in Mendel
PAD = 2000  # a gene's variants reach this far past its ends, as on the gene page
APOE = ('19', 44_800_000, 45_000_000)  # the locus behind the APOE opt-in, as in the UI and Ask AI
BAND_RX = re.compile(r'(?:chr)?(\d{1,2}|X|Y)([pq])((?:\d[\d.]*)?)', re.I)
CHROM_RX = re.compile(r'(?:chr(?:omosome)?\s*)?(\d{1,2}|X|Y|MT?)', re.I)
SITE_RX = re.compile(r'(?:chr)?(\d{1,2}|X|Y|MT?):(\d+):[ACGT]+:[ACGT]+', re.I)  # Ask AI's chrom:pos:ref:alt
PROTEIN = ('missense', 'inframe', 'start_lost', 'stop_lost', 'stop_gained', 'frameshift', 'splice_donor', 'splice_acceptor')
NOTABLE = ' || '.join(['INFO/CLNSIG~"athogenic"', 'INFO/CLNSIG~"risk"', 'INFO/CLNSIG~"drug_response"'] +
                      [f'INFO/BCSQ~"{c}"' for c in PROTEIN])  # bcftools regex: no alternation
BASES = 'TCAG'
CODE = dict(zip((''.join(c) for c in itertools.product(BASES, repeat=3)),
                'FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG'))  # the standard genetic code
MITO = CODE | {'AGA': '*', 'AGG': '*', 'ATA': 'M', 'TGA': 'W'}  # the vertebrate mitochondrial code (NCBI table 2)
COMP = str.maketrans('ACGTN', 'TGCAN')
LIMITS = {
    'small': 'Only small variants are shown as letters: single-letter changes and short insertions and deletions. Large '
             'deletions and duplications, rearrangements and repeat expansions are not reliably detected from these files.',
    'reference': 'The reference (GRCh38) is one representative human sequence, not a "normal" or healthy genome: a '
                 'difference from it is a variant, and most variants are harmless.',
    'reads': f'A stretch counts as confidently read where it has a PASS variant call or a reference block with at least '
             f'{MIN_DP} reads. Elsewhere a difference from the reference cannot be ruled out.',
    'copies': 'Which of the two copies of a chromosome carries a variant is known only where a parent\'s genome settles '
              'it (both parents in Mendel, family comparisons unlocked). Otherwise a variant present on one copy is '
              'shown without saying which.',
    'wide': 'A window wider than {:,} letters lists only protein-changing and ClinVar-classified variants; zoom in to see '
            'every variant.',
}


# ---------------------------------------------------------------- the ideogram (the same for everyone)

@functools.cache
def ideogram() -> dict[str, list[list[Any]]]:
    """{chrom: [[start, end, band, stain]]} for chromosomes 1-22, X and Y."""
    return json.loads(BANDS.read_text())['bands']


@functools.cache
def lengths() -> dict[str, int]:
    return {c: b[-1][1] for c, b in ideogram().items()} | {'MT': 16569}


@functools.cache
def _starts(chrom: str) -> list[int]:
    return [b[0] for b in ideogram()[chrom]]


def band(chrom: str, pos: int) -> str | None:
    """The cytogenetic band at a position, e.g. 'q31.2' (None on the mitochondrial chromosome)."""
    if chrom not in ideogram():
        return None
    return ideogram()[chrom][max(0, bisect.bisect_right(_starts(chrom), pos) - 1)][2]


def chromosomes() -> list[dict[str, Any]]:
    out = []
    for c in core.CHROMS:
        b = ideogram().get(c, [])
        cen = [x for x in b if x[3] == 'acen']
        out.append({'name': c, 'length': lengths()[c], 'bands': b,
                    'centromere': [cen[0][0], cen[-1][1]] if cen else None})
    return out


def _source() -> dict[str, Any]:
    return {k: v for k, v in json.loads(BANDS.read_text())['source'].items() if k in ('name', 'url', 'licence')}


def _apoe(chrom: str, start: int, end: int) -> bool:
    return chrom == APOE[0] and start < APOE[2] and end > APOE[1]


def _gates(unlocked: str | Iterable[str]) -> frozenset[str]:
    return frozenset((unlocked or '').split(',')) & GATES if isinstance(unlocked, str) else frozenset(unlocked) & GATES


# ---------------------------------------------------------------- where something is

def locate(q: str, g: core.Genome | None = None) -> dict[str, Any]:
    """Where a chromosome ('chr7', 'X'), band ('7q31.2', '20p11', '1p'), position or region ('7:117,559,590'), rsID or
    gene symbol is. With a genome, an rsID that no knowledge-base table has is looked for in that person's variants."""
    from . import explorer
    q = ' '.join((q or '').split())
    if not q or len(q) > 100:
        raise ValueError('give a gene, an rsID, a band such as 7q31.2 or a position such as 7:117,559,590')
    m = CHROM_RX.fullmatch(q)
    if m:
        try:
            c = explorer._chrom(m.group(1))
            return _place('chromosome', f'chromosome {c}', c, 1, lengths()[c])
        except ValueError:
            pass
    m = BAND_RX.fullmatch(q)
    if m and m.group(1).upper() in ideogram():
        c, arm = m.group(1).upper(), m.group(2).lower()
        hit = [b for b in ideogram()[c] if b[2].startswith(arm + m.group(3))]
        if not hit:
            raise KeyError(f'chromosome {c} has no band {arm}{m.group(3)}')
        name = hit[0][2] if len(hit) == 1 else arm + m.group(3) if m.group(3) else f"{'short' if arm == 'p' else 'long'} arm"
        return _place('band', f'{c}{name}' if name[0] in 'pq' else f'chromosome {c}, {name}', c, hit[0][0], hit[-1][1])
    reg = explorer._parse_region(SITE_RX.sub(r'\1:\2', q))
    if reg:
        c, s, e = reg
        if s > lengths()[c]:
            raise KeyError(f'chromosome {c} ends at {lengths()[c]:,}')
        e = min(e, lengths()[c])
        return _place('position' if s == e else 'region', f'{c}:{s:,}' + (f'-{e:,}' if e > s else ''), c, s, e,
                      _gene_frame(c, s, e) if e - s < 50 else None)
    db = kb.connect()
    m = re.fullmatch(r'rs(\d+)', q, re.I)
    if m:
        c, s, e = _rsid(db, int(m.group(1)), g)
        return _place('variant', f'rs{m.group(1)}', c, s, e, _gene_frame(c, s, e))
    r = explorer._gene_row(db, q)  # KeyError: unknown gene
    return _place('gene', r['symbol'], r['chrom'], r['start'], r['end'], gene=r['symbol'])


def _place(kind: str, label: str, c: str, s: int, e: int, frame: tuple[int, int, str | None] | None = None,
           gene: str | None = None) -> dict[str, Any]:
    """A located thing with the window that shows it in context: itself with a margin, or its gene."""
    n = lengths()[c]
    if frame is None:
        pad = 0 if kind == 'chromosome' else max(60, (e - s + 1) // 8)
        frame = (max(1, s - pad), min(n, e + pad), gene)
    return {'kind': kind, 'label': label, 'chrom': c, 'start': s, 'end': e, 'frame': [frame[0], frame[1]],
            'gene': frame[2], 'band': band(c, s)}


def _gene_frame(c: str, s: int, e: int) -> tuple[int, int, str | None]:
    """The window for a single site: the gene it lies in (protein-coding first), else 5,000 letters around it."""
    r = kb.connect().execute('''SELECT symbol, start, end FROM genes WHERE chrom = ? AND start <= ? AND end >= ? AND
                                symbol NOT LIKE 'ENSG%' ORDER BY biotype != 'protein_coding', mane IS NULL, end - start
                                LIMIT 1''', (c, e, s)).fetchone()
    n = lengths()[c]
    if r is None:
        return max(1, s - 2500), min(n, e + 2500), None
    pad = max(500, (r['end'] - r['start']) // 10)
    return max(1, r['start'] - pad), min(n, r['end'] + pad), r['symbol']


def _rsid(db: sqlite3.Connection, rs: int, g: core.Genome | None = None) -> tuple[str, int, int]:
    """(chrom, start, end) of an rsID: ClinVar, the GWAS Catalog, Mendel's trait and medication sites, else the person's
    own variant file."""
    from . import explorer
    hit = explorer._rsid_hits(db, rs)
    if hit:
        return hit[0]['chrom'], hit[0]['start'], hit[0]['end']
    for table in ('traits_variants', 'pgx_sites'):
        try:
            r = db.execute(f'SELECT chrom, pos FROM {table} WHERE rsid = ? LIMIT 1', (f'rs{rs}',)).fetchone()
        except sqlite3.OperationalError:  # a knowledge base built without this module
            r = None
        if r:
            return r['chrom'], r['pos'], r['pos']
    if g is not None:  # ponytail: a scan of the whole file (seconds); an rsID index if this is ever slow
        for ln in core.lines(['bcftools', 'query', '-i', f'ID="rs{rs}"', '-f', '%CHROM\t%POS\t%REF\n', g.variants]):
            c, p, ref = ln.split('\t')
            if c in core.CHROMS:
                return c, int(p), int(p) + len(ref) - 1
    raise KeyError(f'rs{rs} is not among the ClinVar, GWAS Catalog or curated variants in Mendel'
                   + ('' if g is None else ", nor in this person's variants"))


def locate_many(qs: Iterable[str], g: core.Genome | None = None) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """locate() for several terms: ({term: place}, [the terms nothing was found for])."""
    found, unknown = {}, []
    for q in dict.fromkeys(x.strip() for x in qs if x.strip()):
        try:
            found[q] = locate(q, g)
        except (KeyError, ValueError):
            unknown.append(q)
    return found, unknown


# ---------------------------------------------------------------- where a person's results sit

def copies(g: core.Genome) -> dict[str, int | None]:
    """{chrom: how many copies of it this person has}: 2, 1 (a male's X and Y; the mitochondrial chromosome, present in
    many identical copies), 0 (a female's Y) or None (X and Y while the genetic sex is unknown)."""
    mid = lambda c: lengths()[c] // 2  # noqa: E731  (outside the pseudo-autosomal regions)
    return {c: None if c in ('X', 'Y') and g.sex is None else g.ploidy(c, mid(c)) for c in core.CHROMS}


def marks(g: core.Genome, unlocked: str | Iterable[str] = ()) -> list[dict[str, Any]]:
    """Where this person's results sit, for the sections the viewer unlocked (see the module docstring)."""
    stamp = tuple(sorted((p.name, p.stat().st_mtime_ns) for p in (g.dir / 'results').glob('*.json')))
    return [dict(m) for m in _marks(g.id, stamp, _gates(unlocked))]


@functools.lru_cache(maxsize=64)
def _marks(gid: str, stamp: tuple[tuple[str, int], ...], gates: frozenset[str]) -> list[dict[str, Any]]:
    # stamp: the result files as they are now, so a re-analysis is picked up
    g, out, by_gene = core.Genome(gid), [], []

    def add(module: str, kind: str, label: str, detail: str | None, needs: Iterable[str] = (), pin: bool = True,
            gene: str | None = None, chrom: str | None = None, start: Any = None, end: Any = None) -> None:
        m = {'module': module, 'kind': kind, 'label': label, 'detail': detail, 'gene': gene, 'pin': pin}
        if chrom is None:
            by_gene.append((m, set(needs)))
        elif chrom in core.CHROMS and set(needs) | ({'apoe'} if _apoe(chrom, start, end or start) else set()) <= gates:
            out.append(m | {'chrom': chrom, 'start': start, 'end': end or start})

    def site(v: dict[str, Any]) -> dict[str, Any]:
        return {'chrom': str(v.get('chrom')), 'start': v.get('pos'), 'end': (v.get('pos') or 0) + len(v.get('ref') or 'N') - 1}

    def what(v: dict[str, Any]) -> str:
        return ' '.join(str(x) for x in (v.get('gene'), v.get('hgvs_p') or v.get('rsid'), _zyg(v.get('zygosity'))) if x)

    r = g.result('health') or {}
    for kind, items in (('finding', r.get('items')), ('possible finding', r.get('possible'))):
        for it in items or []:
            for v in _list(it.get('variants') or it.get('variant')):
                if isinstance(v.get('pos'), int):
                    add('health', kind, it.get('condition') or it.get('label') or it.get('gene'), what(v), {'health'},
                        gene=v.get('gene') or it.get('gene'), **site(v))
    for a in r.get('risk_alleles') or []:
        for s in a.get('sites') or []:
            if isinstance(s.get('pos'), int):
                add('health', 'risk allele', a.get('name') or a.get('id'), ' '.join(filter(None, [s.get('rsid'), s.get('label')])),
                    {'health'} | ({'apoe'} if a.get('sensitive') else set()), gene=a.get('gene'), **site(s))
    for sym, x in (r.get('coverage') or {}).items():
        if isinstance(x, dict):
            add('health', 'screened gene', 'Health findings: a medically actionable gene (ACMG list)', x.get('status'),
                {'health'}, pin=False, gene=sym)
    r = g.result('carrier') or {}
    for it in r.get('items') or []:
        if isinstance(it.get('pos'), int):
            add('carrier', 'carrier', it.get('condition') or it.get('gene'), what(it),
                {'health'} if it.get('sensitive') else (), gene=it.get('gene'), **site(it))
    for it in r.get('possibly_affected') or []:
        for v in _list(it.get('variants')):
            if isinstance(v.get('pos'), int):
                add('carrier', 'may affect you', it.get('condition') or it.get('gene'), what(v), {'health'},
                    gene=it.get('gene'), **site(v))
    for sym, x in (r.get('genes') or {}).items():  # the panel: what was screened, never the result
        if isinstance(x, dict):
            add('carrier', 'screened gene', f"Carrier screening: {x.get('condition') or sym}",
                str(x.get('status') or '').replace('_', ' '), pin=False, gene=sym)
    r = g.result('pgx') or {}
    guided = {x.get('gene') for x in r.get('items') or []}
    for x in r.get('genes') or []:
        if x.get('gene') and (x.get('diplotype') or x.get('phenotype')):
            add('pgx', 'medication gene', f"{x['gene']} {x.get('diplotype') or ''}".strip(), x.get('phenotype'),
                {'health'} if x.get('sensitive') else (), pin=x['gene'] in guided, gene=x['gene'])
    r = g.result('traits') or {}
    for it in r.get('items') or []:
        seen = set()
        for v in it.get('genotypes') or []:
            if isinstance(v.get('pos'), int) and (v.get('chrom'), v['pos'] // 1_000_000) not in seen:
                seen.add((v.get('chrom'), v['pos'] // 1_000_000))  # one pin per trait and neighbourhood
                add('traits', 'trait', it.get('label') or it.get('key'), ' · '.join(str(x) for x in (
                    it.get('value'), v.get('rsid'), v.get('genotype')) if x), gene=v.get('gene'), **site(v))
    r = g.result('roh') or {}
    for s in r.get('segments') or []:
        add('roh', 'identical stretch', 'Both copies identical here', f"{s.get('length_mb')} Mb (a run of homozygosity)",
            {'roh'}, chrom=str(s.get('chrom')), start=s.get('start'), end=s.get('end'))
    r = g.result('haplogroups') or {}
    for key, c, label in (('mt', 'MT', 'Maternal line'), ('y', 'Y', 'Paternal line')):
        h = r.get(key) or {}
        if h.get('haplogroup') and (g.ploidy(c, 1000) or c == 'MT'):
            add('haplogroups', 'lineage', f"{label}: haplogroup {h.get('label') or h['haplogroup']}",
                'read from this whole chromosome', chrom=c, start=1, end=lengths()[c])
    where = _gene_spans([m['gene'] for m, _ in by_gene])
    for m, needs in by_gene:  # results keyed by gene: placed on the gene
        for c, s, e in where.get(m['gene'], ()):
            if needs | ({'apoe'} if _apoe(c, s, e) else set()) <= gates:
                out.append(m | {'chrom': c, 'start': s, 'end': e})
    out = [m for m in out if g.ploidy(m['chrom'], m['start']) or m['chrom'] == 'MT']  # nothing on a Y that is not there
    out.sort(key=lambda m: (core.CHROMS.index(m['chrom']), m['start'], not m['pin']))
    return out


def _zyg(z: str | None) -> str | None:
    return {'het': 'one copy', 'hom': 'two copies', 'hemi': 'the single copy'}.get(z, z)


def _list(x: Any) -> list[dict[str, Any]]:
    return x if isinstance(x, list) else [x] if isinstance(x, dict) else []


def _gene_spans(symbols: Collection[str]) -> dict[str, list[tuple[str, int, int]]]:
    """{symbol: [(chrom, start, end)]} from the knowledge base; a pseudo-autosomal gene is on both X and Y."""
    from . import explorer
    out = {}
    if not symbols or not core.KB.exists():  # no knowledge base yet: nothing can be placed by its gene
        return out
    for r in explorer._in(kb.connect(), '''SELECT symbol, chrom, start, end FROM genes WHERE symbol IN ({})
                                           ORDER BY mane IS NULL, biotype != 'protein_coding' ''', list(symbols)):
        if all(c != r['chrom'] for c, *_ in out.get(r['symbol'], ())):
            out.setdefault(r['symbol'], []).append((r['chrom'], r['start'], r['end']))
    return out


def _parents(g: core.Genome, gates: frozenset[str]) -> dict[str, str] | None:
    """{father, mother}: the ids of this person's parents when both are in Mendel and family comparisons are unlocked."""
    if 'family' not in gates:
        return None
    from .couple import trio_of
    t = trio_of(g.id)
    return {'father': t[0], 'mother': t[1]} if t and all((core.GENOMES / p / 'meta.json').exists() for p in t) else None


# ---------------------------------------------------------------- one window

def view(gid: str, chrom: str, start: int | str, end: int | str, unlocked: str | Iterable[str] = ()) -> dict[str, Any]:
    """The tracks of chrom:start-end for one person (see the module docstring)."""
    from . import ai, explorer
    g, c, gates = explorer._genome(gid), explorer._chrom(chrom), _gates(unlocked)
    n = lengths()[c]
    s, e = max(1, int(start)), min(n, int(end))
    if e < s:
        raise ValueError('need 1 <= start <= end, within the chromosome')
    span, db = e - s + 1, kb.connect()
    genes = _genes(db, c, s, e, span)
    near = _genes(db, c, s - PAD, e + PAD, span) if span <= KNOWN else genes  # whose variants reach into the window
    sens = {x['symbol'] for x in near if x['sensitive']}
    locked = sorted((({'health'} if sens else set()) | ({'apoe'} if _apoe(c, s, e) else set())) - gates)
    ploidy = g.ploidy(c, (s + e) // 2)
    out = {'region': {'chrom': c, 'start': s, 'end': e, 'length': n, 'band': band(c, s), 'band_end': band(c, e),
                      'detail': 'letters' if span <= LETTERS else 'variants' if span <= DETAIL else
                      'genes' if span <= KNOWN else 'overview'},
           'copies': {'n': None if c in ('X', 'Y') and g.sex is None else ploidy,
                      'kind': 'mt' if c == 'MT' else c.lower() if c in ('X', 'Y') else 'autosome',
                      'par': [list(p) for p in core.PAR.get(c, ()) if p[0] <= e and p[1] >= s],
                      'phased': False, 'parents': _parents(g, gates)},
           'genes': genes, 'marks': [m for m in marks(g, gates) if m['chrom'] == c and m['start'] <= e and m['end'] >= s],
           'shown': None, 'variant_count': None, 'density': None, 'reads': None, 'difficult': None, 'known': None,
           'structural': None, 'sequence': None, 'codons': None, 'locked': locked}
    items = []
    if span <= KNOWN and ploidy:
        every = span <= DETAIL
        items = [_shape(explorer._annotate(v, False)) for v in
                 variants.query(g, [(c, s, e)], include=None if every else NOTABLE) if _open(v, sens, gates)]
        out['shown'] = 'all' if every else 'notable'
        if every:
            out['variant_count'] = len(items)
            out['reads'] = reads(g, c, s, e)
            out['difficult'] = {'lowmap_segdup': _difficult('lowmap_segdup', c, s, e),
                                'repeat': _difficult('repeat', c, s, e) if span <= LETTERS else None}
            out['copies']['phased'] = _phase(g, c, items, out['copies']['parents'])
        else:
            out['density'] = _density(g, c, s, e, sens, gates)
        out['known'] = _known(g, db, c, s, e, items, sens, gates)
        out['structural'] = [sv for sv in ai._open_sv(db, explorer._structural(g, c, s, e), gates)]
    if span <= LETTERS:
        seq = out['sequence'] = core.refseq(c, s, e)

        def bases(ps: set[int]) -> dict[int, str]:
            # the window's own letters, and the few a codon needs from across an intron or the window's edge
            rest = {(c, p) for p in ps if not s <= p <= e}
            return {p: seq[p - s] for p in ps if s <= p <= e} | \
                ({p: b for (_, p), b in explorer._ref_bases(rest).items()} if rest else {})
        out['codons'] = [x for x in (_gene_codons(gn, bases, s, e, c == 'MT') for gn in genes) if x]
    limits = [LIMITS['small'], LIMITS['reference']] + ([LIMITS['reads'], LIMITS['copies']] if span <= DETAIL else
                                                         [LIMITS['wide'].format(DETAIL)] if span <= KNOWN else [])
    if out['known']:
        limits += [explorer.LIMITS['clinvar'], explorer.LIMITS['gwas']]
    env = explorer._envelope(db, _summary(g, out, items), items, limits, **out)
    env['sources'] = [_source(), {'name': 'GRCh38 reference genome (Ensembl primary assembly)',
                                  'url': 'https://www.ensembl.org/Homo_sapiens/Info/Index'}] + env['sources']
    return env


def _genes(db: sqlite3.Connection, c: str, s: int, e: int, span: int) -> list[dict[str, Any]]:
    """The genes that overlap [s, e]: every named one up to CODING letters, protein-coding ones beyond; exon and coding
    structure of the MANE Select (else canonical) transcript up to KNOWN letters."""
    from . import explorer
    rows = db.execute(f'''SELECT g.symbol, coalesce(i.name, g.name) AS name, g.start, g.end, g.strand, g.biotype, g.mane,
                                 coalesce(i.sensitive, 0) AS sensitive FROM genes g
                          LEFT JOIN explorer_gene_info i ON i.symbol = g.symbol
                          WHERE g.chrom = ? AND g.start <= ? AND g.end >= ? AND g.symbol NOT LIKE 'ENSG%'
                          {"AND g.biotype = 'protein_coding'" if span > CODING else ''}
                          ORDER BY g.start''', (c, e, s)).fetchall()
    out: list[dict[str, Any]] = [{'symbol': r['symbol'], 'name': r['name'], 'start': r['start'], 'end': r['end'],
                                  'strand': r['strand'], 'biotype': r['biotype'], 'sensitive': bool(r['sensitive']),
                                  'transcript': r['mane'], 'exons': None, 'cds': None} for r in rows]
    if span <= KNOWN:
        parts = {}
        for r in explorer._in(db, 'SELECT transcript, start, end, kind FROM exons WHERE transcript IN ({}) ORDER BY start',
                              [x['transcript'] for x in out if x['transcript']]):
            parts.setdefault((r['transcript'], r['kind']), []).append([r['start'], r['end']])
        for x in out:
            x['exons'], x['cds'] = parts.get((x['transcript'], 'exon')), parts.get((x['transcript'], 'CDS'))
    return out


def _open(v: dict[str, Any], sens: set[str], gates: frozenset[str]) -> bool:
    """Whether the viewer may see this variant: one in (or assigned by ClinVar to) a gene linked to hereditary cancer or
    neurodegeneration needs the health opt-in, one at the APOE locus its own (the rules of the gene and region pages)."""
    from .ai import APOE_GENES
    genes = {v.get('gene'), *((v.get('clinvar') or {}).get('genes') or [])}
    if 'health' not in gates and genes & sens:
        return False
    return 'apoe' in gates or not (_apoe(v['chrom'], v['pos'], v['pos'] + len(v['ref']) - 1) or genes & APOE_GENES)


def _shape(v: dict[str, Any]) -> dict[str, Any]:
    """The shared variant dict plus what the tracks draw: its last reference position, its kind and its impact."""
    ref, alt = v['ref'], v['alt']
    v['end'] = v['pos'] + len(ref) - 1
    v['kind'] = kind(ref, alt)
    v['impact'] = impact(v.get('consequence'))
    return v


def kind(ref: str, alt: str) -> str:
    """snv, ins (letters added after the first one), del (letters after the first one removed) or mnv (anything else)."""
    if len(ref) == len(alt) == 1:
        return 'snv'
    if len(ref) == 1 and alt.startswith(ref):
        return 'ins'
    return 'del' if len(alt) == 1 and ref.startswith(alt) else 'mnv'


def impact(consequence: str | None) -> str:
    """lof (predicted loss of function), protein (changes the protein otherwise), silent (coding, same protein) or other."""
    c = (consequence or '').split('&')
    if any(x.lstrip('*') in variants.LOF for x in c):
        return 'lof'
    if any(x.lstrip('*').startswith(PROTEIN) for x in c):
        return 'protein'
    return 'silent' if any(x.lstrip('*') in ('synonymous', 'stop_retained') for x in c) else 'other'


def reads(g: core.Genome, c: str, s: int, e: int) -> list[list[Any]]:
    """How well [s, e] was read, from the person's gVCF: sorted, non-overlapping [[start, end, state, depth]] with state
    'var' (a PASS variant call), 'ref' (a reference block that certifies the reference: PASS, called, depth >= 8) or
    'low' (read, but not confidently); depth is a block's minimum depth. A stretch without an entry has no record."""
    fmt = f'%POS\t%INFO/END\t%REF\t%ALT\t%FILTER\t[%GT]\t[%DP]\t{core.block_depth(g.gvcf)}\n'
    recs = []
    for ln in core.lines(['bcftools', 'query', '-r', f'{c}:{s}-{e}', '-f', fmt, g.gvcf]):
        p, end, ref, alt, flt, gt, dp, mdp = ln.split('\t')
        p, d = int(p), variants._int(mdp if mdp not in ('.', '') else dp)
        if alt in ('.', '<*>', '<NON_REF>'):
            ok = '0' in gt and flt in ('PASS', '.') and d is not None and d >= MIN_DP
            recs.append((p, int(end) if end.isdigit() else p + len(ref) - 1, 'ref' if ok else 'low', d))
        else:
            recs.append((p, p + len(ref) - 1, 'var' if flt == 'PASS' and not gt.startswith('.') else 'low', d))
    return merge(recs, s, e)


def merge(recs: Iterable[tuple[int, int, str, int | None]], s: int, e: int) -> list[list[Any]]:
    """Records (start, end, state, depth) as sorted, non-overlapping intervals within [s, e]: where two overlap the more
    certain state wins (var, then ref, then low), and neighbours in the same state are joined (the lower depth kept)."""
    rank, out = {'low': 0, 'ref': 1, 'var': 2}, []
    for a, b, st, d in sorted(recs):
        a, b = max(a, s), min(b, e)
        while out and a <= b and out[-1][1] >= a:  # overlaps the interval before it
            last = out[-1]
            if rank[st] <= rank[last[2]]:  # the earlier record is at least as certain: it keeps its ground
                a = last[1] + 1
            elif last[1] > b:  # the earlier record goes on past this one
                out[-1:] = ([[last[0], a - 1, *last[2:]]] if last[0] < a else []) + [[a, b, st, d], [b + 1, *last[1:]]]
                a = b + 1
            elif last[0] < a:
                last[1] = a - 1
            else:
                out.pop()
        if a > b:
            continue
        if out and out[-1][2] == st and out[-1][1] == a - 1:
            out[-1][1], out[-1][3] = b, min((x for x in (out[-1][3], d) if x is not None), default=None)
        else:
            out.append([a, b, st, d])
    return out


def _difficult(tag: str, c: str, s: int, e: int) -> list[list[int]]:
    """GIAB difficult stretches (1-based, inclusive) overlapping [s, e]."""
    starts, ends = core._giab(tag, c)
    out, i = [], max(0, bisect.bisect_right(starts, s - 1) - 1)
    while i < len(starts) and starts[i] < e:
        if ends[i] >= s:
            out.append([max(s, starts[i] + 1), min(e, ends[i])])
        i += 1
    return out


def _density(g: core.Genome, c: str, s: int, e: int, sens: set[str], gates: frozenset[str],
             bins: int = 150) -> dict[str, Any]:
    """How many variants each stretch of a wide window holds: {start, bin, counts}. Nothing is counted where the viewer
    has not unlocked the variants (a sensitive gene, the APOE locus), so a count never tells of one."""
    size = max(1, -(-(e - s + 1) // bins))
    counts: list[Any] = [0] * -(-(e - s + 1) // size)
    for ln in core.lines(['bcftools', 'query', '-r', f'{c}:{s}-{e}', '-f', '%POS\n', g.variants]):
        if s <= int(ln) <= e:
            counts[(int(ln) - s) // size] += 1
    hide = [(APOE[1] - PAD, APOE[2] + PAD)] if c == APOE[0] and 'apoe' not in gates else []
    if 'health' not in gates and sens:
        hide += [(r['start'] - PAD, r['end'] + PAD) for r in kb.connect().execute(
            f"SELECT start, end FROM genes WHERE chrom = ? AND symbol IN ({','.join('?' * len(sens))})", [c, *sens])]
    for a, b in hide:
        for i in range(max(0, (a - s) // size), min(len(counts) - 1, (b - s) // size) + 1):
            counts[i] = None
    return {'start': s, 'bin': size, 'counts': counts}


def _phase(g: core.Genome, c: str, items: list[dict[str, Any]], parents: dict[str, str] | None) -> bool:
    """Marks each heterozygous variant with the copy it sits on (copy 0: the chromosome from the father, 1: from the
    mother) where a parent's genotype settles it; True when anything could be traced."""
    het = [v for v in items if v['zygosity'] == 'het']
    if not parents or not het or len(het) > MAX_PHASED:
        return False
    sites = [(c, v['pos'], v['ref'], v['alt']) for v in het]
    f, m = (core.Genome(parents[k]).genotypes(sites, min_dp=MIN_DP) for k in ('father', 'mother'))
    for v, st in zip(het, sites):
        v['copy'] = origin(f[st], m[st])
    return True


def origin(father: Mapping[str, Any], mother: Mapping[str, Any]) -> int | None:
    """The copy (0: paternal, 1: maternal) that carries a child's heterozygous allele, from the parents' calls
    ({dosage, ploidy} as Genome.genotypes returns them), or None when they do not settle it: both could have passed it
    on, the parent it would come from was not read there, or the genotypes do not fit (a sequencing error far more often
    than a new variant)."""
    def passes(call: Mapping[str, Any]) -> tuple[int, ...]:  # how many copies of the allele this parent can hand down
        d, n = call.get('dosage'), call.get('ploidy')
        if d is None or not n:
            return (0, 1)  # not read (or no such chromosome): anything
        return (min(d, 1),) if n == 1 or d != 1 else (0, 1)
    fits = [(a, b) for a in passes(father) for b in passes(mother) if a + b == 1]
    if len(fits) != 1:
        return None
    copy = 0 if fits[0][0] else 1
    return copy if (mother if copy else father).get('dosage') else None  # seen in that parent, not only ruled out in the other


def _known(g: core.Genome, db: sqlite3.Connection, c: str, s: int, e: int, items: list[dict[str, Any]], sens: set[str],
           gates: frozenset[str]) -> dict[str, Any]:
    """What the knowledge base holds in the window: ClinVar's pathogenic and likely pathogenic records (carried: whether
    the person's variants shown here include it) and the GWAS Catalog's sites with the person's count of each risk
    allele, both under the rules of Ask AI's look-ups (ai._open_sites, ai._open_traits)."""
    from . import ai, explorer
    mine = {(v['pos'], v['ref'], v['alt']) for v in items}
    rows = [r for r in db.execute('SELECT * FROM clinvar WHERE chrom = ? AND pos BETWEEN ? AND ?', (c, s, e))
            if explorer._plp(r['sig'])]
    rows = [r for r in rows if _open({'chrom': c, 'pos': r['pos'], 'ref': r['ref'], 'gene': r['gene']}, sens, gates)]
    best = sorted(sorted(rows, key=lambda r: -r['stars'])[:MAX_KNOWN], key=lambda r: r['pos'])
    clinvar = [{'vid': r['vid'], 'pos': r['pos'], 'ref': r['ref'], 'alt': r['alt'], 'gene': r['gene'],
                'sig': r['sig'].replace('_', ' '), 'stars': r['stars'], 'conditions': r['conditions'], 'type': r['type'],
                'carried': (r['pos'], r['ref'], r['alt']) in mine,
                'url': f"https://www.ncbi.nlm.nih.gov/clinvar/variation/{r['vid']}/"}
               for r in ai._open_records([dict(r) for r in best], gates)]
    gw = explorer._gwas_rows(db, 'a.chrom = ? AND a.pos BETWEEN ? AND ?', (c, s, e), sites=MAX_KNOWN)
    sites = ai._open_sites(db, gw['items'], [gates])
    if g.ploidy(c, (s + e) // 2):
        explorer._genotype(g, db, sites)
    keys = ('rsid', 'pos', 'ref', 'gene', 'risk_allele', 'raf', 'p_value', 'or_beta', 'ci', 'trait', 'traits', 'n', 'author',
            'year', 'pmid', 'url', 'genotype', 'risk_count', 'note')
    return {'clinvar': clinvar, 'clinvar_records': len(rows),
            'gwas': sorted(({k: i.get(k) for k in keys} for i in ai._open_traits(sites, gates)),
                           key=lambda i: cast(int, i['pos']))}  # every GWAS site has a position


def _gene_codons(gene: dict[str, Any], bases: Callable[[set[int]], dict[int, str]], s: int, e: int,
                 mito: bool) -> dict[str, Any] | None:
    """The codons of a gene's transcript that touch [s, e], or None when it has no coding sequence there."""
    cds = gene.get('cds')
    if not cds or cds[0][0] > e or cds[-1][1] < s:
        return None
    items = codons(cds, gene['strand'], bases, s, e, mito)
    return {'gene': gene['symbol'], 'strand': gene['strand'], 'transcript': gene['transcript'], 'items': items} if items else None


def codons(cds: list[list[int]], strand: str, bases: Callable[[set[int]], dict[int, str]], s: int, e: int,
           mito: bool = False) -> list[list[Any]]:
    """The codons of a coding sequence that touch [s, e]: [[number, amino acid (one letter, * for stop), [its three
    positions in reading order]]], in reading order. cds: the coding segments [[start, end]] on the forward strand
    (frame 0 at the first coding base); bases(positions) -> {position: forward-strand base}. A codon split by an intron
    keeps its three positions; one cut short at the end of the coding sequence is left out."""
    segs = sorted(cds, reverse=strand == '-')
    ends = list(itertools.accumulate(b - a + 1 for a, b in segs))  # coding letters up to and including each segment

    def at(i: int) -> int:  # the position of coding letter i (0-based, in reading order)
        k = bisect.bisect_right(ends, i)
        off = i - (ends[k - 1] if k else 0)
        return segs[k][1] - off if strand == '-' else segs[k][0] + off

    wanted = set()
    for k, (a, b) in enumerate(segs):
        lo, hi = max(a, s), min(b, e)
        if lo <= hi:
            first = (ends[k - 1] if k else 0) + ((b - hi) if strand == '-' else (lo - a))
            wanted.update(range(first // 3, (first + hi - lo) // 3 + 1))
    wanted = sorted(n for n in wanted if 3 * n + 2 < ends[-1])
    where = {n: [at(3 * n + j) for j in range(3)] for n in wanted}
    seq = bases({p for ps in where.values() for p in ps}) if where else {}
    table, out = MITO if mito else CODE, []
    for n in wanted:
        codon = ''.join(seq.get(p, 'N') for p in where[n]).upper()
        out.append([n + 1, table.get(codon.translate(COMP) if strand == '-' else codon, 'X'), where[n]])
    return out


def _summary(g: core.Genome, out: dict[str, Any], items: list[dict[str, Any]]) -> str:
    r, cp = out['region'], out['copies']
    span = r['end'] - r['start'] + 1
    where = f"Chromosome {r['chrom']}" + (f", band {r['band']}" + (f" to {r['band_end']}" if r['band_end'] != r['band'] else '')
                                           if r['band'] else ' (mitochondrial DNA)')
    s = f"{where}: {r['chrom']}:{r['start']:,}-{r['end']:,} ({span:,} letters). "
    named = [x['symbol'] for x in out['genes'] if x['biotype'] == 'protein_coding']
    s += (f"{len(named)} protein-coding gene(s) overlap this window" + (f": {', '.join(named[:6])}" if 0 < len(named) <= 6 else '') + '. '
          if out['genes'] else 'No annotated gene overlaps this window. ')
    if cp['n'] == 0:
        return s + f'{g.name} has no Y chromosome.'
    if out['locked']:  # a count would tell whether something hidden is there
        return s + "Variants that need a section you have not unlocked are left out."
    if out['shown'] == 'all':
        s += (f'{g.name} has {len(items):,} variant(s) here' if items else f'{g.name} has no variant here') + \
            (f", {sum(v['impact'] in ('lof', 'protein') for v in items)} of them protein-changing." if items else '.')
    elif out['shown'] == 'notable':
        s += f'{len(items)} of the variants here change a protein or are classified in ClinVar; zoom in to see every variant.'
    return s


# ---------------------------------------------------------------- routes

@route('GET', '/api/chromosomes')
def _chromosomes_route(h: Handler, **_: str) -> dict[str, Any]:
    return {'chromosomes': chromosomes(), 'par': {c: [list(p) for p in ps] for c, ps in core.PAR.items()},
            'sources': [_source()]}


@route('GET', '/api/chromosomes/marks')
def _marks_route(h: Handler, genome: str | None = None, unlocked: str = '', **_: str) -> dict[str, Any]:
    from . import explorer
    if not genome:
        raise ValueError('genome is required')
    g, gates = explorer._genome(genome), _gates(unlocked)
    return {'sex': g.sex, 'copies': copies(g), 'parents': _parents(g, gates), 'items': marks(g, gates),
            'locked': sorted({'health', 'apoe', 'roh'} - gates)}


@route('GET', '/api/chromosomes/view')
def _view_route(h: Handler, genome: str | None = None, chrom: str | None = None, start: str | None = None,
                end: str | None = None, unlocked: str = '', **_: str) -> dict[str, Any]:
    if not (genome and chrom and (start or '').isdigit() and (end or '').isdigit()):
        raise ValueError('genome, chrom, start and end are required')
    assert start and end  # digits, as checked above
    return view(genome, chrom, start, end, unlocked)


@route('GET', '/api/chromosomes/locate')
def _locate_route(h: Handler, q: str = '', genome: str | None = None, **_: str) -> dict[str, Any]:
    from . import explorer
    g = explorer._genome(genome) if genome else None
    if ',' not in q:
        return locate(q, g)
    found, unknown = locate_many(q.split(',')[:200])  # many at once (an Ask AI answer's genes): the knowledge base only
    return {'items': found, 'unknown': unknown}


# ---------------------------------------------------------------- self-check: python3 -m mendel.chromosomes

def _check_reference() -> None:
    fai = {ln.split('\t')[0]: int(ln.split('\t')[1]) for ln in open(str(core.REF) + '.fai')}
    assert all(fai[c] == n for c, n in lengths().items()), 'the bands do not end where the reference chromosomes do'
    db = kb.connect()
    for sym, strand, start in (('CFTR', '+', 'MQRSPLEKASVV'), ('HBB', '-', 'MVHLTPEEKSAV'), ('MT-CO1', '+', 'MFADRWLFSTNH')):
        gn = next(x for x in _genes(db, *_span(db, sym), 1) if x['symbol'] == sym)
        s, e = gn['cds'][0][0], gn['cds'][-1][1]
        seq = core.refseq(_span(db, sym)[0], s, e)
        aa = ''.join(x[1] for x in codons(gn['cds'], gn['strand'], lambda ps: {p: seq[p - s] for p in ps}, s, e, sym.startswith('MT-')))
        assert gn['strand'] == strand and aa.startswith(start) and aa.endswith('*') and '*' not in aa[:-1], f'{sym} translation'
    assert locate('ABCC7')['label'] == 'CFTR' and locate('rs113993960')['gene'] == 'CFTR'  # an alias; F508del
    r = locate('7:117559590:ATCT:A')
    assert (r['chrom'], r['start'], r['band'], r['gene']) == ('7', 117559590, 'q31.2', 'CFTR')
    found, unknown = locate_many(['AR', ' PAX1 ', 'NOSUCHGENE', '20p11'])
    assert set(found) == {'AR', 'PAX1', '20p11'} and unknown == ['NOSUCHGENE']


def _span(db: sqlite3.Connection, sym: str) -> tuple[str, int, int]:
    r = db.execute('SELECT chrom, start, end FROM genes WHERE symbol = ? ORDER BY mane IS NULL', (sym,)).fetchone()
    return r['chrom'], r['start'], r['end']


def _check_views() -> None:
    gs = [g for g in core.genomes() if g.meta.get('status') == 'ready']
    assert gs, 'no genomes imported'
    g = gs[0]
    v = view(g.id, '7', 117559500, 117559700, 'health,apoe')  # CFTR exon 11, around F508del
    assert v['region']['detail'] == 'letters' and v['sequence'] == core.refseq('7', 117559500, 117559700)
    cod = v['codons'][0]
    assert cod['gene'] == 'CFTR' and [x[1] for x in cod['items'] if x[0] in (507, 508)] == ['I', 'F'], 'CFTR codons 507-508'
    assert next(x[2] for x in cod['items'] if x[0] == 508) == [117559593, 117559594, 117559595]  # TTT, after ATC
    assert v['reads'] and all(a <= b and st in ('ref', 'var', 'low') for a, b, st, _ in v['reads'])
    assert all(x[1] < y[0] for x, y in zip(v['reads'], v['reads'][1:])), 'read stretches overlap'
    assert any(k['pos'] == 117559590 and k['alt'] == 'A' for k in v['known']['clinvar']), 'F508del among the known records'
    wide = view(g.id, '7', 117287120, 117715971)  # the whole gene: structure, notable variants and a density
    assert wide['shown'] == 'notable' and wide['density'] and wide['reads'] is None and wide['sequence'] is None
    assert next(x for x in wide['genes'] if x['symbol'] == 'CFTR')['exons'] and all('impact' in x for x in wide['items'])
    whole = view(g.id, '7', 1, 10 ** 9)
    assert whole['region']['end'] == lengths()['7'] and whole['shown'] is None and not whole['items']
    assert all(x['biotype'] == 'protein_coding' for x in whole['genes'])
    for gid in [x.id for x in gs]:  # nothing behind a locked section, and no count that tells of it
        b = view(gid, '13', 32300000, 32400000)  # BRCA2 and its neighbours
        assert b['locked'] == ['health'] and not any(x['gene'] == 'BRCA2' for x in b['items']) and 'left out' in b['summary']
        assert not any(k['gene'] == 'BRCA2' for k in b['known']['clinvar']), 'BRCA2 records without health'
        a = view(gid, '19', 44900000, 44910000, 'health')  # APOE
        assert a['locked'] == ['apoe'] and not a['items'] and not a['known']['gwas'], 'the APOE locus without its opt-in'
        d = view(gid, '13', 31500000, 33500000)['density']
        assert None in d['counts'] and any(d['counts']), 'the density must skip BRCA2'
        ms = marks(core.Genome(gid))
        assert not any(m['module'] in ('health', 'roh') for m in ms), 'locked sections among the marks'
        assert not any(_apoe(m['chrom'], m['start'], m['end']) for m in ms), 'a mark at the APOE locus'
        assert len(marks(core.Genome(gid), 'health,apoe,roh')) > len(ms)
    males = [x for x in gs if x.sex == 'male']
    if males:
        x = view(males[0].id, 'X', 67543353, 67730619, 'health')  # AR: one copy, so nothing is heterozygous
        assert x['copies']['n'] == 1 and all(i['zygosity'] == 'hemi' for i in x['items'])
    females = [x for x in gs if x.sex == 'female']
    if females:
        y = view(females[0].id, 'Y', 2786855, 2787699)
        assert y['copies']['n'] == 0 and not y['items'] and 'no Y chromosome' in y['summary']


def _check_phase() -> None:
    """A child's variants traced to a parent must be ones that parent carries (trios from family.json)."""
    f = core.DATA / 'family' / 'family.json'
    trios = json.loads(f.read_text()).get('trios', []) if f.exists() else []
    if not trios:
        return print('     skipped: no trio among the imported genomes (the family analysis finds them)')
    n = ok = 0
    for t in trios:
        assert view(t['child'], '20', 21000000, 21300000)['copies']['parents'] is None, 'parents named without the family opt-in'
        v = view(t['child'], '20', 21000000, 21300000, 'family')
        assert v['copies'] == v['copies'] | {'phased': True, 'parents': {'father': t['father'], 'mother': t['mother']}}
        for x in v['items']:
            if x.get('copy') is not None:
                st = (x['chrom'], x['pos'], x['ref'], x['alt'])
                n += 1
                ok += bool(core.Genome(t['mother' if x['copy'] else 'father']).genotypes([st])[st]['dosage'])
    print(f'     {ok}/{n} traced variants are carried by the parent they were traced to')
    assert n > 50 and ok == n


if __name__ == '__main__':
    import sys
    failed = 0
    for name, fn in (('bands, codons and look-ups against the reference', _check_reference),
                     ('windows and their opt-ins', _check_views), ('parent of origin', _check_phase)):
        try:
            fn()
            print(f'PASS {name}')
        except Exception as e:
            failed += 1
            print(f'FAIL {name}: {type(e).__name__}: {e}')
    sys.exit(1 if failed else 0)
