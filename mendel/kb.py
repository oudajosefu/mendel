"""Knowledge base: download public reference data once and build resources/kb.sqlite.

Nothing personal is ever sent anywhere: downloads are generic files, identical for every user.
"""
import gzip
import re
import shutil
import sqlite3
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Container
from pathlib import Path

from .core import CHROMS, GFF, KB, REF, RES, run

ENSEMBL = 'https://ftp.ensembl.org/pub/current_fasta/homo_sapiens/dna/Homo_sapiens.GRCh38.dna.primary_assembly.fa.gz'
GFF_URL = 'https://ftp.ensembl.org/pub/release-116/gff3/homo_sapiens/Homo_sapiens.GRCh38.116.gff3.gz'
CLINVAR_URL = 'https://ftp.ncbi.nlm.nih.gov/pub/clinvar/vcf_GRCh38/clinvar.vcf.gz'

STARS = {'practice_guideline': 4, 'reviewed_by_expert_panel': 3,
         'criteria_provided,_multiple_submitters,_no_conflicts': 2,
         'criteria_provided,_conflicting_classifications': 1, 'criteria_provided,_conflicting_interpretations': 1,
         'criteria_provided,_single_submitter': 1}


def stars(revstat: str | None) -> int:
    return STARS.get((revstat or '').strip(), 0)


def fetch(url: str, dest: str | Path) -> Path:
    """Download url to dest atomically (skips if present)."""
    dest = Path(dest)
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + '.part')
    print(f'downloading {url}')
    for attempt in range(5):  # slow mirrors stall: retry, resuming from what we have
        have = tmp.stat().st_size if tmp.exists() else 0
        headers = {'User-Agent': 'Mendel/1.0 (open-source local genome app)'}  # some hosts (Dataverse) 403 without one
        if have:
            headers['Range'] = f'bytes={have}-'
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as r, open(tmp, 'ab' if have and r.status == 206 else 'wb') as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            break
        except (OSError, urllib.error.URLError) as e:
            if attempt == 4:
                if shutil.which('curl'):  # some Python builds lack the system CA store; curl has it
                    run(['curl', '-fsSL', '--retry', '3', '-C', '-', '-o', tmp, url])
                    break
                raise
            print(f'  retrying after {e}')
    tmp.replace(dest)
    return dest


def setup_reference() -> None:
    if REF.exists() and Path(str(REF) + '.fai').exists():
        return
    raw = fetch(ENSEMBL, REF.parent / 'primary_assembly.fa.gz')
    with subprocess.Popen(['bgzip', '-@4', '-c'], stdin=subprocess.PIPE, stdout=open(REF, 'wb')) as p, gzip.open(raw) as f:
        assert p.stdin  # stdin=PIPE
        while chunk := f.read(1 << 22):
            p.stdin.write(chunk)
        p.stdin.close()
    raw.unlink()
    run(['samtools', 'faidx', REF])


def setup_clinvar() -> Path:
    """ClinVar GRCh38 VCF, normalised against our reference, with INFO/CLNVID = VariationID."""
    out = RES / 'clinvar' / 'clinvar.norm.vcf.gz'
    if out.exists():
        return out
    src = fetch(CLINVAR_URL, RES / 'clinvar' / 'clinvar.vcf.gz')
    tagged = RES / 'clinvar' / 'clinvar.tagged.vcf.gz'
    with gzip.open(src, 'rt') as fi, subprocess.Popen(['bgzip', '-c'], stdin=subprocess.PIPE, stdout=open(tagged, 'wb'), text=True) as p:
        assert p.stdin  # stdin=PIPE
        for ln in fi:
            if ln.startswith('#CHROM'):
                p.stdin.write('##INFO=<ID=CLNVID,Number=1,Type=Integer,Description="ClinVar VariationID">\n')
            elif not ln.startswith('#'):
                f = ln.rstrip('\n').split('\t', 8)
                f[7] = f'{f[7]};CLNVID={f[2]}'
                ln = '\t'.join(f) + '\n'
            p.stdin.write(ln)
        p.stdin.close()
    run(['tabix', '-f', '-p', 'vcf', tagged])
    from .ingest import pipeline
    pipeline([['bcftools', 'view', '-r', ','.join(CHROMS), tagged, '-Ou'],
              ['bcftools', 'norm', '-m', '-any', '-f', REF, '-c', 'w', '-Oz', '-o', out, '--write-index=tbi', '-']], out.parent)
    tagged.unlink()
    Path(str(tagged) + '.tbi').unlink()
    return out


def build_genes(db: sqlite3.Connection) -> None:
    """Genes, MANE Select transcripts and their exon/CDS structure from the Ensembl GFF3."""
    db.executescript('''
      DROP TABLE IF EXISTS genes;
      CREATE TABLE genes(id TEXT PRIMARY KEY, symbol TEXT, name TEXT, chrom TEXT, start INT, end INT,
                         strand TEXT, biotype TEXT, hgnc TEXT, mane TEXT);
      CREATE INDEX genes_symbol ON genes(symbol COLLATE NOCASE);
      CREATE INDEX genes_pos ON genes(chrom, start, end);
      DROP TABLE IF EXISTS exons;
      CREATE TABLE exons(transcript TEXT, chrom TEXT, start INT, end INT, kind TEXT);
      CREATE INDEX exons_tx ON exons(transcript);''')
    genes, mane, mane_tx, canon, parts = {}, {}, set(), {}, []
    with gzip.open(GFF, 'rt') as f:
        for ln in f:
            if ln.startswith('#'):
                continue
            c = ln.rstrip('\n').split('\t')
            if len(c) < 9 or c[0] not in CHROMS:
                continue
            a = dict(kv.split('=', 1) for kv in c[8].split(';') if '=' in kv)
            if c[2] in ('gene', 'ncRNA_gene', 'pseudogene') and a.get('ID', '').startswith('gene:'):
                desc = urllib.parse.unquote(a.get('description', ''))
                hg = re.search(r'HGNC:(\d+)', desc)
                genes[a['ID'][5:]] = [a['ID'][5:], a.get('Name') or a['ID'][5:], re.sub(r'\s*\[Source:.*\]$', '', desc),
                                      c[0], int(c[3]), int(c[4]), c[6], a.get('biotype'), hg and hg.group(1), None]
            elif a.get('Parent', '').startswith('gene:') and ('MANE_Select' in a.get('tag', '') or 'Ensembl_canonical' in a.get('tag', '')):
                tx = a['ID'].split(':', 1)[1]
                (mane if 'MANE_Select' in a['tag'] else canon)[a['Parent'][5:]] = tx
                mane_tx.add(tx)
            elif c[2] in ('exon', 'CDS') and a.get('Parent', '')[11:] in mane_tx:  # exons follow their transcript
                parts.append((a['Parent'][11:], c[0], int(c[3]), int(c[4]), c[2]))
    for gid, t in {**canon, **mane}.items():  # MANE Select, else Ensembl canonical (e.g. SLC37A4)
        if gid in genes and (gid in mane or genes[gid][7] == 'protein_coding'):
            genes[gid][9] = t
    keep = {r[9] for r in genes.values() if r[9]}
    parts = [x for x in parts if x[0] in keep]
    db.executemany('INSERT INTO genes VALUES (?,?,?,?,?,?,?,?,?,?)', genes.values())
    db.executemany('INSERT INTO exons VALUES (?,?,?,?,?)', parts)


def build_clinvar_table(db: sqlite3.Connection, vcf: Path) -> None:
    """Clinically interesting ClinVar records (not benign/VUS) for the explorer and reports."""
    db.executescript('''
      DROP TABLE IF EXISTS clinvar;
      CREATE TABLE clinvar(vid INT, chrom TEXT, pos INT, ref TEXT, alt TEXT, gene TEXT, sig TEXT,
                           stars INT, conditions TEXT, type TEXT);
      CREATE INDEX clinvar_gene ON clinvar(gene);
      CREATE INDEX clinvar_pos ON clinvar(chrom, pos);''')
    fmt = '%CHROM\t%POS\t%REF\t%ALT\t%INFO/CLNVID\t%INFO/GENEINFO\t%INFO/CLNSIG\t%INFO/CLNREVSTAT\t%INFO/CLNDN\t%INFO/CLNVC\n'
    keep = re.compile(r'athogenic|risk|drug_response|protective|association|Conflicting', re.I)
    rows = []
    for ln in run(['bcftools', 'query', '-f', fmt, vcf]).splitlines():
        c, p, r, a, vid, gi, sig, rev, dn, vc = ln.split('\t')
        if not keep.search(sig):
            continue
        gene = gi.split(':')[0] if gi != '.' else None
        rows.append((int(vid), c, int(p), r, a, gene, sig, stars(rev), dn.replace('_', ' ').replace('|', '; '), vc))
    db.executemany('INSERT INTO clinvar VALUES (?,?,?,?,?,?,?,?,?,?)', rows)


GIAB = 'https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/release/genome-stratifications/v3.6/GRCh38@all/'
GIAB_SETS = {'lowmap_segdup': 'Union/GRCh38_alllowmapandsegdupregions.bed.gz',
             'repeat': 'LowComplexity/GRCh38_AllTandemRepeatsandHomopolymers_slop5.bed.gz',
             'difficult': 'Union/GRCh38_alldifficultregions.bed.gz'}


def setup_giab() -> None:
    """GIAB v3.6 difficult-region stratifications, renamed to Ensembl contigs, one tabix-indexed BED per tag."""
    for tag, rel in GIAB_SETS.items():
        out = RES / 'giab' / f'{tag}.bed.gz'
        if out.exists():
            continue
        src = fetch(GIAB + rel, RES / 'giab' / Path(rel).name)
        with gzip.open(src, 'rt') as fi, subprocess.Popen(['bgzip', '-c'], stdin=subprocess.PIPE, stdout=open(out, 'wb'), text=True) as p:
            assert p.stdin  # stdin=PIPE
            for ln in fi:
                if ln.startswith('chr'):
                    p.stdin.write(ln[3:].replace('M\t', 'MT\t', 1) if ln.startswith('chrM\t') else ln[3:])
            p.stdin.close()
        run(['tabix', '-f', '-p', 'bed', out])
        src.unlink()


PHARMCAT = 'https://github.com/PharmGKB/PharmCAT/releases/download/v3.4.0/pharmcat-3.4.0-all.jar'


def setup_pharmcat_data() -> None:
    """CPIC/DPWG allele definitions, phenotype maps and guidance shipped inside the PharmCAT 3.4.0 release
    (MPL-2.0). The archive is only unzipped for its JSON data; PharmCAT itself is never run."""
    import zipfile
    out = RES / 'pgx'
    if (out / 'prescribing_guidance.json').exists():
        return
    jar = fetch(PHARMCAT, RES / 'tools' / 'pharmcat.jar')
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(jar) as z:
        for name in z.namelist():
            if name.endswith('.json') and ('/definition/alleles/' in name or '/phenotype/' in name or
                                           name.endswith(('prescribing_guidance.json', 'messages.json', 'exemptions.json'))):
                (out / Path(name).name).write_bytes(z.read(name))
    jar.unlink()


def setup(steps: Container[str] | None = None) -> None:
    """Download and build everything needed (idempotent)."""
    RES.mkdir(parents=True, exist_ok=True)
    setup_reference()
    fetch(GFF_URL, GFF)
    setup_giab()
    setup_pharmcat_data()
    vcf = setup_clinvar()
    from .ingest import nonN_lengths
    nonN_lengths()
    db = sqlite3.connect(KB, timeout=120)
    build_genes(db)
    build_clinvar_table(db, vcf)
    db.commit()
    for name, fn in EXTRA_STEPS:
        if steps is None or name in steps:
            print(f'kb: {name}')
            fn(db)
            db.commit()
    db.close()


EXTRA_STEPS: list[tuple[str, Callable[[sqlite3.Connection], object]]] = []  # (name, fn(db)) registered by feature modules


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(KB, check_same_thread=False, timeout=120)
    db.row_factory = sqlite3.Row
    return db
