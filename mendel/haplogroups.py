"""Maternal (mtDNA) and paternal (Y-chromosome) lineages.

mtDNA: HaploGrep 3's classification re-implemented natively - the Kulczynski measure weighted by
PhyloTree's phylogenetic weights, HaploGrep's alignment rules for indels, hotspots carrying no weight - on
PhyloTree Build 17 (rCRS, which is the GRCh38 MT sequence). Positions without a certified call (PASS variant,
or PASS reference block with depth >= MT_MIN_DP) are treated as out of range, as HaploGrep does for partial
sequences.
Y: a greedy walk down the YFull YTree with SNP positions and ancestral/derived alleles from YBrowse. A marker
is called only from a PASS variant or a certified reference block (PASS, depth >= Y_MIN_DP); a missing
variant is never taken as the ancestral state. Markers in the pseudo-autosomal regions, in GIAB
low-mappability/segdup regions, and markers that contradict the GRCh38 reference's own lineage (R-L20) are
not used.

Result keys (results/haplogroups.json), besides summary / limitations / sources:
  items: [{kind: 'mt'|'y', title, haplogroup, label, evidence: 'high'|'medium'|'low'|'not assessed', text,
           lineage: {clade, text, about, sources} | None, limitations}]
  mt: {haplogroup (None if not assessed), quality (HaploGrep's Kulczynski 0-1; 0.5 by construction for the
       rCRS root H2a2a1, which is then graded on its private mutations), evidence, coverage (share of tree
       positions with a certified call; < 0.5 -> not assessed), alternatives [{haplogroup, quality}],
       found [poly], missing [poly] (expected but absent), extra [{poly, kind, af}] where kind is
       'local_private' (a tree mutation from elsewhere) | 'global_private' (not in PhyloTree) | 'hotspot',
       warnings [str] (HaploGrep's quality checks), uncertain [poly] (non-PASS calls, not used),
       not_called [pos] (tree positions without a call), af_mixed [{poly, af}] (alt-read fraction 0.1-0.9:
       a hint only), variants (MT records read), text, lineage (plain-language note) | None,
       lineage_sources [{name, url}], tree}
  y: None unless male, else {haplogroup (YFull id, e.g. 'E-V13'), terminal_snp, major ('E'),
       major_snp ('E-M96'), label ('E-M96 (E) > E-V13'), evidence, derived (path markers derived),
       conflicts [{node, snp, pos, region (GIAB tags)}] (path markers found ancestral), consistency,
       ancestral (markers of the subclades just below the call found ancestral), negative_subclades,
       untested_subclades [node] (sub-branches below the call without any called marker),
       tentative [node] (deeper branches supported by a single marker only),
       off_path_derived, path [[node, derived, ancestral]], formed, formed_ci [lo, hi], tmrca, tmrca_ci
       (YFull estimates with 95% intervals, years before present), markers_called, markers_used, text,
       lineage | None, lineage_sources, tree, positions}
"""
import csv
import functools
import gzip
import io
import json
import re
import sqlite3
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, cast

from . import core, kb, variants

DIR = core.RES / 'haplogroups'
MT_URL = 'https://raw.githubusercontent.com/genepi/phylotree-rcrs-17/17.3/src/'
YFULL_URL = 'https://raw.githubusercontent.com/YFullTeam/YTree/master/'
YBROWSE_URL = 'https://ybrowse.org/gbrowse2/gff/snps_hg38.csv'
LINEAGES = Path(__file__).parent / 'data' / 'haplogroup_lineages.json'
MT_LEN, Y_LEN = 16569, 57227415
MT_MIN_DP, Y_MIN_DP = 8, 6  # Y: haploid at half depth; the older provider files flag Y blocks below 6 (LowDP)
HOT_INDELS = ((303, 315), (515, 524), (3106, 3107), (16182, 16194))  # mtDNA C-tracts, AC repeat, 3107N
CANON = {'E': 'M96', 'L': 'M20', 'H': 'M2939'}  # customary SNP names of major Y clades (when YFull lists them)
BASES = {'A', 'C', 'G', 'T'}


# ------------------------------------------------------------------ knowledge base

def kb_step(db: sqlite3.Connection) -> None:
    """PhyloTree 17 (rCRS) and the YFull YTree with YBrowse GRCh38 positions -> haplogroups_* tables."""
    mt_nodes, weights, rules, hotspots = _mt_source()
    yver, ynodes, ypos, ystamp = _y_source()
    seq = core.refseq('Y', 1, Y_LEN)
    rows, mismatch = [], 0
    for nid, *_, groups in ynodes:
        for grp in groups:
            hits = {ypos[a] for a in grp.split('/') if a in ypos}
            if len(hits) != 1:
                continue
            pos, anc, der = hits.pop()
            ref = seq[pos - 1]
            if anc == der or ref not in (anc, der):  # YBrowse alleles must agree with GRCh38
                mismatch += 1
                continue
            flag = 'par' if core.in_par('Y', pos) else 'lowmap' if 'lowmap_segdup' in core.difficult('Y', pos) else ''
            rows.append([nid, grp, pos, ref, der if ref == anc else anc, der, flag])
    # The GRCh38 Y is itself a sample (R1b, R-L20 lineage): its own path markers must be derived in it.
    score = {}
    for r in rows:
        d, a = score.get(r[0], (0, 0))
        score[r[0]] = (d + 1, a) if r[5] == r[3] else (d, a + 1)
    ref_path = set(walk_y([(n[0], n[1]) for n in ynodes], score))
    for r in rows:
        if r[0] in ref_path and r[5] != r[3]:
            r[6] = 'hg38'
    db.executescript('''
      DROP TABLE IF EXISTS haplogroups_mt;
      CREATE TABLE haplogroups_mt(ord INT PRIMARY KEY, name TEXT, parent TEXT, polys TEXT);
      DROP TABLE IF EXISTS haplogroups_mt_weights;
      CREATE TABLE haplogroups_mt_weights(poly TEXT PRIMARY KEY, weight REAL);
      DROP TABLE IF EXISTS haplogroups_mt_rules;
      CREATE TABLE haplogroups_mt_rules(ord INT PRIMARY KEY, error TEXT, expected TEXT);
      DROP TABLE IF EXISTS haplogroups_y;
      CREATE TABLE haplogroups_y(ord INT PRIMARY KEY, id TEXT UNIQUE, parent TEXT, snp TEXT, formed INT, formed_lo INT,
                                 formed_hi INT, tmrca INT, tmrca_lo INT, tmrca_hi INT);
      DROP TABLE IF EXISTS haplogroups_y_markers;
      CREATE TABLE haplogroups_y_markers(node TEXT, names TEXT, pos INT, ref TEXT, alt TEXT, der TEXT, flag TEXT);
      DROP TABLE IF EXISTS haplogroups_meta;
      CREATE TABLE haplogroups_meta(key TEXT PRIMARY KEY, value TEXT);''')
    db.executemany('INSERT INTO haplogroups_mt VALUES (?,?,?,?)', mt_nodes)
    db.executemany('INSERT INTO haplogroups_mt_weights VALUES (?,?)', weights)
    db.executemany('INSERT INTO haplogroups_mt_rules VALUES (?,?,?)', [(i, e, x) for i, (e, x) in enumerate(rules)])
    db.executemany('INSERT INTO haplogroups_y VALUES (?,?,?,?,?,?,?,?,?,?)',
                   [(i, n, p, _canonical(n, g), *ages) for i, (n, p, ages, g) in enumerate(ynodes)])
    db.executemany('INSERT INTO haplogroups_y_markers VALUES (?,?,?,?,?,?,?)', rows)
    flags = {f: sum(r[6] == f for r in rows) for f in ('', 'lowmap', 'hg38', 'par')}
    meta = {'mt_tree': 'PhyloTree Build 17 (rCRS), haplogrep phylotree-rcrs 17.3', 'mt_hotspots': json.dumps(hotspots),
            'y_tree': f'YFull YTree v{yver}', 'y_positions': f'YBrowse snps_hg38 ({ystamp})',
            'y_stats': json.dumps({'nodes': len(ynodes), 'snp_groups': sum(len(n[-1]) for n in ynodes),
                                   'placed': len(rows), 'allele_mismatch': mismatch, 'usable': flags[''],
                                   'lowmap': flags['lowmap'], 'hg38_conflict': flags['hg38'], 'par': flags['par']})}
    db.executemany('INSERT INTO haplogroups_meta VALUES (?,?)', meta.items())
    print(f"kb: haplogroups mt {len(mt_nodes)} nodes; y {meta['y_stats']}")


def _mt_source() -> tuple[list[tuple[int, str | None, str | None, str]], list[tuple[str, float]], list[tuple[str, str]],
                          list[str]]:
    """PhyloTree XML -> preorder [(ord, name, parent, polys)], weights, alignment rules, hotspots."""
    f = {n: kb.fetch(MT_URL + n, DIR / 'phylotree-rcrs-17.3' / n) for n in ('tree.xml', 'weights.txt', 'rules.csv', 'tree.yaml')}
    nodes = []

    def walk(el: ET.Element, parent: str | None) -> None:
        for h in el.findall('haplogroup'):
            d = h.find('details')
            polys = ' '.join(cast(str, p.text).strip() for p in d.findall('poly')) if d is not None else ''  # <poly> has text
            nodes.append((len(nodes), h.get('name'), parent, polys))
            walk(h, h.get('name'))
    walk(ET.parse(f['tree.xml']).getroot(), None)
    weights = [(p, float(w)) for p, w, *_ in (ln.split('\t') for ln in f['weights.txt'].read_text().splitlines() if ln.strip())]
    rules = {}
    for r in csv.DictReader(f['rules.csv'].read_text().splitlines()):
        rules[r['error'].strip()] = r['expected'].strip()  # a repeated key overrides, as in HaploGrep's HashMap
    block = f['tree.yaml'].read_text().split('hotspots:')[1].split('\ngenes:')[0]
    return nodes, weights, list(rules.items()), re.findall(r'^\s*-\s*"([^"]+)"', block, re.M)


def _y_source() -> tuple[str, list[tuple[str, str | None, list[int | None], list[str]]], dict[str, tuple[int, str, str]],
                         str]:
    """YFull tree as preorder [(id, parent, ages, snp groups)] (paragroup '*' nodes dropped; ages = formed, its
    95% interval, TMRCA, its 95% interval) and YBrowse {snp name: (pos, ancestral, derived)} for the names it uses."""
    ver = kb.fetch(YFULL_URL + 'current_version.txt', DIR / 'yfull' / 'current_version.txt').read_text().strip()
    tree = json.loads(kb.fetch(YFULL_URL + 'current_tree.json', DIR / 'yfull' / 'current_tree.json').read_text())
    nodes = []
    ages = ('formed', 'formedlowage', 'formedhighage', 'tmrca', 'tmrcalowage', 'tmrcahighage')

    def walk(x: dict[str, Any], parent: str | None) -> None:
        for c in x.get('children', []):
            if c['id'].endswith('*'):
                continue
            nodes.append((c['id'], parent, [_int(c.get(k)) for k in ages],
                          [g.strip() for g in c.get('snps', '').split(',') if g.strip()]))
            walk(c, c['id'])
    walk(tree, None)
    names = {a for n in nodes for g in n[-1] for a in g.split('/')}
    pos, stamp = _ybrowse(names)
    return ver, nodes, pos, stamp


def _ybrowse(names: set[str]) -> tuple[dict[str, tuple[int, str, str]], str]:
    """{name: (pos, anc, der)} for YBrowse point SNPs among names (a name listed at two positions is dropped).

    The 450 MB CSV is streamed once and only name/position/alleles are kept (resources/haplogroups/ybrowse_hg38.tsv.gz).
    """
    # ponytail: substitutions only - YBrowse's ~7,600 indel markers are skipped. Upgrade: match them against the
    # normalised indel calls in variants.vcf.gz.
    path = DIR / 'ybrowse_hg38.tsv.gz'
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + '.part')
        print(f'streaming {YBROWSE_URL}')
        with urllib.request.urlopen(YBROWSE_URL, timeout=300) as r, gzip.open(tmp, 'wt') as fo:
            fo.write(f"#{r.headers.get('Last-Modified', '')}\n")
            rows = csv.reader(io.TextIOWrapper(r, encoding='utf-8', errors='replace'))
            for row in rows:
                if len(row) > 11 and row[0] == 'chrY' and row[1] == 'point' and row[10] in BASES and row[11] in BASES:
                    fo.write(f'{row[8]}\t{row[3]}\t{row[10]}\t{row[11]}\n')
        tmp.replace(path)
    out, dup = {}, set()
    with gzip.open(path, 'rt') as f:
        stamp = f.readline()[1:].strip()
        for ln in f:
            name, pos, anc, der = ln.rstrip('\n').split('\t')
            if name in names:
                if name in out and out[name] != (int(pos), anc, der):
                    dup.add(name)
                out[name] = (int(pos), anc, der)
    for n in dup:
        del out[n]
    return out, stamp


def _canonical(nid: str, groups: list[str]) -> str | None:
    """The SNP a node is usually named by: from its id ('E-V13' -> 'V13'; not 'A0-T'), else the customary/lowest
    M or P name."""
    if re.search(r'-\D*\d', nid):
        return nid.split('-', 1)[1]
    names = [a for g in groups for a in g.split('/')]
    if CANON.get(nid) in names:
        return CANON[nid]
    for pre in ('M', 'P'):
        nums = sorted(int(a[1:]) for a in names if re.fullmatch(pre + r'\d+', a))
        if nums:
            return f'{pre}{nums[0]}'
    return names[0] if names else None


def _int(x: Any) -> int | None:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ mtDNA (HaploGrep-style)

@functools.cache
def _mt() -> tuple[list[tuple[str, str | None, list[tuple[str, tuple[int, str], bool]]]], dict[str, float],
                   list[tuple[list[str], list[str]]], set[str], dict[str, str]]:
    db = kb.connect()
    try:
        nodes = [(r['name'], r['parent'], [_poly(p) for p in r['polys'].split()])
                 for r in db.execute('SELECT name, parent, polys FROM haplogroups_mt ORDER BY ord')]
    except Exception:
        raise RuntimeError('haplogroup trees missing: run python3 -m mendel setup') from None
    weights = {r[0]: r[1] for r in db.execute('SELECT poly, weight FROM haplogroups_mt_weights')}
    rules = [(e.split(), x.split()) for e, x in db.execute('SELECT error, expected FROM haplogroups_mt_rules ORDER BY ord')]
    meta = {r[0]: r[1] for r in db.execute('SELECT key, value FROM haplogroups_meta')}
    return nodes, weights, rules, set(json.loads(meta['mt_hotspots'])), meta


def expected_polys(hg: str | None) -> dict[tuple[int, str], str]:
    """A haplogroup's polymorphisms relative to the rCRS, accumulated along the (rCRS-rooted) tree with
    back mutations ('!') removing earlier ones. Returns {key: poly}."""
    nodes = _mt()[0]
    parent = {n: p for n, p, _ in nodes}
    polys = {n: pl for n, _, pl in nodes}
    path = []
    while hg:
        path.append(hg)
        hg = parent[hg]
    exp = {}
    for n in reversed(path):
        for p, key, back in polys[n]:
            if back:
                exp.pop(key, None)
            else:
                exp[key] = p
    return exp


def _poly(s: str) -> tuple[str, tuple[int, str], bool]:
    """PhyloTree notation -> (name, key, back mutation?). Keys compare like HaploGrep: (pos, base) for
    substitutions, (pos, 'd') for deletions, (pos, '.') for any insertion after pos."""
    back = s.endswith('!')
    s = s.rstrip('!')
    if '.' in s:
        return s, (int(s.split('.')[0]), '.'), back
    if s.endswith('d'):
        return s, (int(s[:-1]), 'd'), back
    return s, (int(s[:-1]), s[-1]), back


def to_polys(pos: int, ref: str, alt: str) -> list[str]:
    """A normalised VCF allele -> PhyloTree notation, as HaploGrep's VCF import does."""
    if len(ref) == len(alt):
        return [f'{pos + i}{b}' for i, (a, b) in enumerate(zip(ref, alt)) if a != b]
    if len(ref) > len(alt):
        return [f'{pos + len(alt) + i}d' for i in range(len(ref) - len(alt))]
    return [f"{pos}.1{alt[1:] if len(ref) == 1 else alt[:len(alt) - len(ref)]}"]


def align(polys: Sequence[str]) -> list[str]:
    """HaploGrep's alignment rules: rewrite left-aligned indel calls into PhyloTree's placement, then join
    numbered insertions at one position ('309.1C 309.2C' -> '309.1CC') as HaploGrep's sample parser does."""
    left, out = set(polys), []
    for err, exp in _mt()[2]:
        if all(e in left for e in err):
            out += exp
            left -= set(err)
    out += [p for p in dict.fromkeys(polys) if p in left]
    ins = {}
    for p in out:
        pos, _, rest = p.partition('.')
        if rest[:1].isdigit():
            ins.setdefault(pos, []).append(rest)
    joined = {pos: f"{pos}.1{''.join(r[1:] for r in sorted(rs))}" for pos, rs in ins.items() if len(rs) > 1}
    return list(dict.fromkeys(joined.get(p.partition('.')[0], p) if '.' in p else p for p in out))


def classify_mt(polys: Iterable[str], called: set[int] | None = None, top: int = 5) -> dict[str, Any]:
    """Rank all PhyloTree haplogroups for a sample by HaploGrep's Kulczynski measure.

    polys: aligned sample polymorphisms ('73G', '249d', '315.1C'); called: positions with a certified call
    (None = all). Returns {haplogroup, quality, alternatives, found, missing, extra}.
    """
    nodes, w, _, hot, _ = _mt()
    inr = (lambda p: True) if called is None else called.__contains__
    sample = {_poly(p)[1]: p for p in polys if inr(_poly(p)[1][0])}
    total = sum(w.get(p, 0) for p in sample.values())
    acc, ranked = {None: (0.0, 0.0)}, []
    for i, (name, parent, plist) in enumerate(nodes):
        found, expected = acc[parent]
        for p, key, back in plist:
            if inr(key[0]):
                sign = -1 if back else 1
                expected += sign * w.get(p, 0)
                found += sign * w.get(p, 0) if key in sample else 0
        acc[name] = found, expected
        q = 0.5 * max(found / total if total else 0, 0) + 0.5 * max(found / expected if expected else 1, 0)
        ranked.append((-q, i, name))
    ranked.sort()
    best = ranked[0][2]
    exp = expected_polys(best)
    order = lambda ps: sorted(ps, key=lambda p: _poly(p)[1][0])
    # ponytail: HaploGrep names a fixed list of hotspot strings; any weightless indel in those homopolymer
    # tracts is labelled a hotspot here too (labels only, scores are unchanged).
    hotspot = lambda p, k: p in hot or (k[1] in '.d' and any(a <= k[0] <= b for a, b in HOT_INDELS))
    # a matched insertion carries the tree notation's weight ('573.XC'), so a raw score can pass 1 (as in HaploGrep)
    shown = lambda q: round(min(1.0, -q), 4)
    return {'haplogroup': best, 'quality': shown(ranked[0][0]),
            'alternatives': [{'haplogroup': n, 'quality': shown(q)} for q, _, n in ranked[1:top + 1]],
            'found': order(p for k, p in exp.items() if inr(k[0]) and k in sample),
            'missing': order(p for k, p in exp.items() if inr(k[0]) and k not in sample),
            'extra': [{'poly': p, 'kind': 'local_private' if w.get(p) else 'hotspot' if hotspot(p, _poly(p)[1]) else 'global_private'}
                      for p in order(p for k, p in sample.items() if k not in exp)]}


def mt_sample(g: core.Genome) -> tuple[list[str], set[int], list[str], dict[str, float], int]:
    """A genome's mtDNA as aligned PhyloTree polymorphisms + the positions with a certified call.

    Returns (polys, called positions, uncertain polys (non-PASS), {poly: alt-read fraction}, n variants).
    """
    vs = variants.query(g, [('MT', 1, MT_LEN)])
    raw, uncertain, af, called, bad = [], [], {}, set(), set()
    for v in vs:
        ps = to_polys(v['pos'], v['ref'], v['alt'])
        span = range(v['pos'], v['pos'] + len(v['ref']))
        if v['filter'] != 'PASS':
            uncertain += ps
            bad.update(span)
            continue
        raw += ps
        called.update(span)
        if v.get('ad') and None not in v['ad'] and sum(v['ad']):
            for p in ps:
                af[p] = round(v['ad'][-1] / sum(v['ad']), 3)
    seq = core.refseq('MT', 1, MT_LEN)
    tree_pos = {key[0] for _, _, pl in _mt()[0] for _, key, _ in pl}
    calls = g.genotypes([('MT', p, seq[p - 1], 'N') for p in tree_pos], min_dp=MT_MIN_DP)
    called |= {s[1] for s, c in calls.items() if c['state'] != 'nocall' and c.get('filter') == 'PASS'}
    polys = align(raw)
    for p in polys:  # alignment rules can move an indel; keep its new position in range
        called.add(_poly(p)[1][0])
    return polys, called - bad, uncertain, af, len(vs)


def mt_qc(r: dict[str, Any], cov: float) -> tuple[str, list[str]]:
    """Evidence grade and HaploGrep's quality warnings (thresholds from haplogrep-core's QC rules) for a
    classify_mt() result. The tree is rooted at the rCRS (H2a2a1), which expects no mutations, so its Kulczynski
    score is 0.5 by construction; that branch is graded on its private mutations instead."""
    q, root = r['quality'], not (r['found'] or r['missing'])
    local = [x['poly'] for x in r['extra'] if x['kind'] == 'local_private']
    novel = [x['poly'] for x in r['extra'] if x['kind'] == 'global_private']
    warn = ([f'match quality {q:.2f} is not above 0.9'] if q <= 0.9 and not root else []) + \
        ([f"{len(local)} extra mutations also occur on other branches of the tree ({' '.join(local)}): usually "
          "recurrent mutations, more rarely a branch missing from PhyloTree or mixed DNA"] if len(local) > 1 else []) + \
        ([f"{len(novel)} extra mutations are not in PhyloTree ({' '.join(novel)})"] if len(novel) > 3 else []) + \
        (['half or more of the expected mutations are missing'] if r['missing'] and len(r['missing']) >= len(r['found']) else [])
    if cov < 0.5:
        return 'not assessed', warn
    if cov < 0.9:
        return 'low', warn
    # ponytail: only the root is special-cased; branches a few mutations from the rCRS (H2a2a, H2...) keep
    # HaploGrep's score, which private mutations pull down more there. Upgrade: grade on the RSRS-rooted tree.
    if root:
        return ('high' if len(local) <= 1 else 'medium'), warn
    return ('high' if q >= 0.9 else 'medium' if q >= 0.8 else 'low'), warn


def _mt_result(g: core.Genome) -> dict[str, Any]:
    polys, called, uncertain, af, n = mt_sample(g)
    r = classify_mt(polys, called)
    meta = _mt()[4]
    tree_pos = {key[0] for _, _, pl in _mt()[0] for _, key, _ in pl}
    for x in r['extra']:
        x['af'] = af.get(x['poly'])
    cov = len(tree_pos & called) / len(tree_pos)
    grade, warn = mt_qc(r, cov)
    r.update(evidence=grade, warnings=warn, coverage=round(cov, 4), uncertain=uncertain, not_called=sorted(tree_pos - called),
             variants=n, tree=meta['mt_tree'],
             af_mixed=[{'poly': p, 'af': a} for p, a in af.items() if 0.1 <= a <= 0.9 and '.' not in p and 'd' not in p])
    return r


# ------------------------------------------------------------------ Y chromosome (YFull walk)

@functools.cache
def _y() -> tuple[list[dict[str, Any]], list[tuple[str, str, int, str, str, str]], dict[str, str]]:
    db = kb.connect()
    try:
        nodes = [dict(r) for r in db.execute('SELECT * FROM haplogroups_y ORDER BY ord')]
    except Exception:
        raise RuntimeError('haplogroup trees missing: run python3 -m mendel setup') from None
    markers = db.execute("SELECT node, names, pos, ref, alt, der FROM haplogroups_y_markers WHERE flag=''").fetchall()
    meta = {r[0]: r[1] for r in db.execute('SELECT key, value FROM haplogroups_meta')}
    return nodes, [tuple(m) for m in markers], meta


def walk_y(nodes: Sequence[tuple[str, str | None]], score: dict[str, tuple[int, int]]) -> list[str]:
    """Greedy descent of the Y tree: from the root, step into the child whose subtree holds the most net
    support (derived minus ancestral markers, summed along its best path) while that support is positive.

    nodes: [(id, parent)] in preorder; score: {id: (derived, ancestral)}. Returns the path, root side first.
    """
    kids, best = {}, {}
    for n, p in nodes:
        kids.setdefault(p, []).append(n)
    for n, _ in reversed(nodes):
        d, a = score.get(n, (0, 0))
        best[n] = d - a + max([0] + [best[c] for c in kids.get(n, ())])
    path, cur = [], None
    while kids.get(cur):
        cur = max(kids[cur], key=best.__getitem__)
        if best[cur] <= 0:
            break
        path.append(cur)
    return path


def classify_y(calls: list[tuple[tuple[str, str, int, str, str, str], str]]) -> dict[str, Any] | None:
    """calls: [(marker, 'D'|'A')] with marker = (node, names, pos, ...). Returns the call and its support."""
    nodes, _, _ = _y()
    score, hits = {}, {}
    for m, s in calls:
        d, a = score.get(m[0], (0, 0))
        score[m[0]] = (d + (s == 'D'), a + (s == 'A'))
        hits.setdefault(m[0], []).append((m, s))
    path = walk_y([(n['id'], n['parent']) for n in nodes], score)
    sc = lambda n: score.get(n, (0, 0))
    strong = [i for i, n in enumerate(path) if sc(n)[0] >= 2 and sc(n)[0] > sc(n)[1]]
    weak = [i for i, n in enumerate(path) if sc(n)[0] >= 1 and sc(n)[0] > sc(n)[1]]
    if not weak:
        return None
    t = strong[-1] if strong else weak[-1]
    on = path[:t + 1]
    info = {n['id']: n for n in nodes}
    derived = sum(sc(n)[0] for n in on)
    conflicts = [{'node': n, 'snp': m[1].split('/')[0], 'pos': m[2], 'region': core.difficult('Y', m[2])}
                 for n in on for m, s in hits.get(n, ()) if s == 'A']
    below = [n['id'] for n in nodes if n['parent'] == path[t]]
    major = next((n for n in reversed(on) if '-' not in n), None)
    major_snp = f"{cast(re.Match[str], re.match(r'[A-Z]+', major)).group()}-{info[major]['snp']}" \
        if major and info[major]['snp'] else None  # a major clade id starts with capitals
    term = info[path[t]]
    label = f'{major_snp} ({major})' if major_snp else major or ''
    if path[t] != major:
        label = f'{label} > {path[t]}' if label else path[t]
    ci = lambda lo, hi: [term[lo], term[hi]] if term[lo] is not None and term[hi] is not None else None
    return {'haplogroup': path[t], 'terminal_snp': term['snp'], 'major': major, 'major_snp': major_snp, 'label': label,
            'derived': derived, 'conflicts': conflicts,
            'consistency': round(derived / (derived + len(conflicts)), 4) if derived else None,
            'ancestral': sum(sc(c)[1] for c in below),
            'negative_subclades': sum(1 for c in below if sc(c)[1] > sc(c)[0]),
            'untested_subclades': [c for c in below if c not in score],
            'tentative': [n for n in path[t + 1:] if sc(n)[0] > sc(n)[1]],
            'off_path_derived': sum(d for n, (d, a) in score.items()) - derived - sum(sc(n)[0] for n in path[t + 1:]),
            'path': [[n, *sc(n)] for n in on], 'formed': term['formed'], 'formed_ci': ci('formed_lo', 'formed_hi'),
            'tmrca': term['tmrca'], 'tmrca_ci': ci('tmrca_lo', 'tmrca_hi')}


def y_calls(g: core.Genome) -> list[tuple[tuple[str, str, int, str, str, str], str]]:
    """[(marker, 'D'|'A')] for the usable Y markers with a certified call in genome g: a PASS haploid variant
    call, or a PASS reference block of depth >= Y_MIN_DP (a missing variant is never read as ancestral)."""
    markers = _y()[1]
    calls = g.genotypes([('Y', m[2], m[3], m[4]) for m in markers], min_dp=Y_MIN_DP)
    obs = []
    for m in markers:
        c = calls[('Y', m[2], m[3], m[4])]
        gt = set((c.get('gt') or '').replace('|', '/').split('/'))
        if c.get('filter') != 'PASS' or c['state'] not in ('ref', 'alt') or len(gt) > 1:
            continue  # heterozygous-looking calls on the haploid Y are not trusted
        allele = m[4] if c['state'] == 'alt' else m[3]
        obs.append((m, 'D' if allele == m[5] else 'A'))
    return obs


def _y_result(g: core.Genome) -> dict[str, Any]:
    _, markers, meta = _y()
    obs = y_calls(g)
    r = classify_y(obs)
    if r is None or r['derived'] < 10:
        return {'evidence': 'not assessed', 'markers_called': len(obs), 'markers_used': len(markers), 'tree': meta['y_tree']}
    d, c = r['derived'], r['consistency']
    term_d = r['path'][-1][1]
    r['evidence'] = 'high' if d >= 30 and c >= 0.97 and term_d >= 3 else 'medium' if c >= 0.9 else 'low'
    r.update(markers_called=len(obs), markers_used=len(markers), tree=meta['y_tree'], positions=meta['y_positions'])
    return r


# ------------------------------------------------------------------ result

@functools.cache
def _lineages() -> dict[str, Any]:
    return json.loads(LINEAGES.read_text())


def lineage(kind: str, names: list[str]) -> dict[str, Any] | None:
    """Plain-language note for a haplogroup: mt matches the longest clade key that starts the name (and is not
    followed by a capital, e.g. 'H' fits 'H1a' but not 'HV'); y takes the deepest path node with a note."""
    L = _lineages()
    if kind == 'mt':
        name = names[0]
        ok = lambda k: name.startswith(k) and (len(name) == len(k) or not (name[len(k)].isupper() or name[len(k)] == "'"))
        key = max((k for k in L['mt'] if ok(k)), key=len, default=None)
    else:
        key = next((n for n in reversed(names) if n in L['y']), None)
    if key is None:
        return None
    e = L[kind][key]
    return {'clade': key, 'text': e['text'], 'about': L['about'][kind], 'sources': [L['sources'][s] for s in e['sources']]}


SOURCES = [
    {'name': 'PhyloTree Build 17 (van Oven 2015)', 'url': 'https://doi.org/10.1016/j.fsigss.2015.09.155'},
    {'name': 'phylotree-rcrs-17 v17.3 tree files (Haplogrep project, MIT licence)', 'url': 'https://github.com/genepi/phylotree-rcrs-17'},
    {'name': 'HaploGrep 3 classification method (Schoenherr et al. 2023)', 'url': 'https://doi.org/10.1093/nar/gkad284'},
    {'name': 'HaploGrep 2, Kulczynski measure and phylogenetic weights (Weissensteiner et al. 2016)', 'url': 'https://doi.org/10.1093/nar/gkw233'},
    {'name': 'YFull YTree (CC BY 4.0)', 'url': 'https://github.com/YFullTeam/YTree'},
    {'name': 'YBrowse Y-SNP positions, Thomas Krahn / YSEQ (CC BY-SA)', 'url': 'https://ybrowse.org/'},
    {'name': 'GIAB v3.6 genome stratifications', 'url': 'https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/release/genome-stratifications/v3.6/'}]

LIMITS = [
    'mtDNA and the Y chromosome each follow a single line of descent out of thousands of ancestors; they say '
    'little about overall ancestry, and a haplogroup is shared with many unrelated people.',
    'Where a haplogroup is common today, or was found in ancient remains, does not tell where your own ancestors '
    'lived at any particular time.',
    'Heteroplasmy (a mix of mtDNA types) cannot be assessed: the provider called mtDNA as haploid, so low-level '
    'mixtures are not reported; the alt-read fractions shown are only hints.',
    'PhyloTree Build 17 (2016) is the last full PhyloTree release; later refinements (a forensic update of '
    'PhyloTree 17, and FamilyTreeDNA Mitotree, which is not usable here for licence reasons) are not used, so the '
    'mtDNA name may be less specific than some commercial tests.',
    'Indels in the mtDNA hypervariable C-stretches (309.1C, 315.1C, 523-524del, 16193.1C, ...) are hotspots and '
    'ignored, as in HaploGrep.',
    'Only single-base Y markers that YBrowse places on GRCh38 outside the pseudo-autosomal and low-mappability '
    'regions are used; branches named only by YFull may be missing, so the terminal branch can be less specific '
    'than a YFull analysis.',
    'Short-read sequencing cannot read most repetitive parts of the Y chromosome; Y-STRs (used for genealogical '
    'matching) are not assessed.',
    'Branch ages are YFull estimates in years before present; their 95% intervals are wide and assume a constant '
    'mutation rate.']


def _mt_text(mt: dict[str, Any]) -> str:
    if not mt['haplogroup']:
        return f"Not assessed: only {mt['coverage']:.0%} of the mtDNA tree positions were called."
    n = sum(x['kind'] != 'hotspot' for x in mt['extra'])
    extra = f"{n} mutation{'' if n == 1 else 's'} not part of its definition"
    if not (mt['found'] or mt['missing']):
        return (f"Maternal-line haplogroup {mt['haplogroup']} (PhyloTree 17): the branch of the mtDNA reference sequence "
                f"(rCRS) itself, plus {extra}. HaploGrep's match quality is 0.5 by construction for this branch, so the "
                f"grade rests on those extra mutations instead.")
    return (f"Maternal-line haplogroup {mt['haplogroup']} (PhyloTree 17), match quality {mt['quality']:.2f}: "
            f"{len(mt['found'])} of {len(mt['found']) + len(mt['missing'])} mutations expected for this branch were "
            f"found, plus {extra}.")


def _y_text(y: dict[str, Any]) -> str:
    ci = lambda c: f" (95% interval {c[0]:,}-{c[1]:,})" if c else ''
    s = (f"Paternal-line haplogroup {y['label']} (YFull tree): {y['derived']:,} markers along the path from the root "
         f"carry the derived allele ({len(y['conflicts'])} conflicting).")
    if y['formed']:
        s += f" YFull estimates this branch split off about {y['formed']:,} years ago{ci(y['formed_ci'])}"
        s += (f"; the men YFull has already placed in it share a common ancestor about {y['tmrca']:,} years ago"
              f"{ci(y['tmrca_ci'])}." if y['tmrca'] else '.')
    if y['untested_subclades']:
        k = len(y['untested_subclades'])
        s += f" {k} sub-branch{'es' if k > 1 else ''} below it could not be tested with the available markers."
    if y['tentative']:
        s += f" Deeper branches supported by a single marker only (tentative): {', '.join(y['tentative'])}."
    return s


def run(g: core.Genome) -> dict[str, Any]:
    mt = _mt_result(g)
    y = _y_result(g) if g.sex == 'male' else None
    if mt['evidence'] == 'not assessed':
        mt.update(haplogroup=None, alternatives=[])
    mtl = lineage('mt', [mt['haplogroup']]) if mt['haplogroup'] else None
    mt.update(text=_mt_text(mt), lineage=mtl and mtl['text'], lineage_sources=mtl['sources'] if mtl else [])
    items = [{'kind': 'mt', 'title': 'Maternal line (mitochondrial DNA)', 'haplogroup': mt['haplogroup'],
              'label': mt['haplogroup'], 'evidence': mt['evidence'], 'lineage': mtl, 'text': mt['text'],
              'limitations': [LIMITS[2], LIMITS[3]]}]
    if y and y.get('haplogroup'):
        yl = lineage('y', [p[0] for p in y['path']])
        y.update(text=_y_text(y), lineage=yl and yl['text'], lineage_sources=yl['sources'] if yl else [])
        items.append({'kind': 'y', 'title': 'Paternal line (Y chromosome)', 'haplogroup': y['haplogroup'],
                      'label': y['label'], 'evidence': y['evidence'], 'lineage': yl, 'text': y['text'],
                      'limitations': [LIMITS[5], LIMITS[6], LIMITS[7]]})
    else:
        why = ('Not assessed: there is no Y chromosome in this genome (a father or brother can show the paternal line).'
               if g.sex == 'female' else 'Not assessed: too few Y-chromosome markers could be called.' if y else
               'Not assessed: sex could not be determined from the data.')
        items.append({'kind': 'y', 'title': 'Paternal line (Y chromosome)', 'haplogroup': None, 'label': None,
                      'evidence': 'not assessed', 'lineage': None, 'text': why, 'limitations': []})
    maternal = f"Maternal line {mt['haplogroup']}" + (f" ({mtl['clade']} lineage)" if mtl else '') if mt['haplogroup'] \
        else 'Maternal line not assessed'
    paternal = (f"paternal line {y['label']}." if y and y.get('haplogroup') else
                'paternal line not assessed (no Y chromosome).' if g.sex == 'female' else 'paternal line not assessed.')
    return {'summary': f"{maternal}; {paternal}", 'items': items, 'mt': mt,
            'y': y if y and y.get('haplogroup') else None, 'limitations': LIMITS, 'sources': SOURCES}


# ------------------------------------------------------------------ self-check

def _check() -> bool:
    ok = lambda cond, msg: print(('PASS ' if cond else 'FAIL ') + msg) or cond
    res = []
    seq = core.refseq('MT', 1, MT_LEN)
    res.append(ok(all(seq[p - 1] == b for p, b in {73: 'A', 263: 'A', 2706: 'A', 7028: 'C', 11719: 'G', 14766: 'C', 16519: 'T'}.items()),
                  'GRCh38 MT is the rCRS (7 known rCRS bases)'))
    subs = [key for _, _, pl in _mt()[0] for _, key, _ in pl if key[1] in BASES]
    res.append(ok(all(seq[pos - 1] != base for pos, base in subs),
                  f'all {len(subs)} PhyloTree substitutions differ from the GRCh38 MT base (forward and back mutations)'))
    for hg in ('T2b', 'U3b2', 'N3a', 'L0d1', 'H2a2a1'):
        r = classify_mt(list(expected_polys(hg).values()))
        res.append(ok(r['haplogroup'] == hg and (r['quality'] == 1 or hg == 'H2a2a1'), f'synthetic mtDNA {hg} -> {r["haplogroup"]} ({r["quality"]})'))
    grades = [mt_qc(classify_mt(s), 1.0)[0] for s in ([], ['16519C', '9999T'], ['7424G', '11293G'])]
    res.append(ok(grades == ['high', 'high', 'medium'], f'rCRS-root samples graded on private mutations, not the 0.5 score: {grades}'))
    noisy = [p for p in expected_polys('U3b2').values() if p != '16343G'] + ['16519C', '9999T', '309.1C']
    r = classify_mt(align(noisy))
    res.append(ok(r['haplogroup'] == 'U3b2' and '16343G' in r['missing'] and
                  {x['poly']: x['kind'] for x in r['extra']}.get('9999T') == 'global_private', f'noisy U3b2 -> {r["haplogroup"]} ({r["quality"]})'))
    res.append(ok(align(to_polys(513, 'GCA', 'G')) == ['523d', '524d'] and to_polys(3106, 'CN', 'C') == ['3107d'],
                  'indel notation + alignment rules (513 GCA>G -> 523d 524d)'))
    # samples from HaploGrep's own unit tests (haplogrep-core, Apache-2.0), incl. a control-region-only one
    europe52 = '16129A 16223T 16391A 16519C 73G 152C 199C 204C 207A 239C 250C 263G 309.1C 315.1C 573.1CCCC'
    k1a24 = ('15625A 150T 497T 16093C 1189C 10398G 10550G 11299C 14798C 16224C 16311C 9055A 14167T 3480G 9698C 1811G '
             '11467G 12308G 12372A 73G 11719A 14766T 2706G 7028T 1438G 4769G 750G 8860G 15326G 263G')
    got = (classify_mt(align(europe52.split()), set(range(16024, MT_LEN + 1)) | set(range(1, 577)))['haplogroup'],
           classify_mt(align(k1a24.split()))['haplogroup'])
    res.append(ok(got == ('I3', 'K1a24'), f'HaploGrep test samples Europe52 -> {got[0]} (I3), K1a24 -> {got[1]}'))
    ynodes, markers, meta = _y()
    by = {}
    for m in markers:
        by.setdefault(m[0], []).append(m)
    par = {n['id']: n['parent'] for n in ynodes}
    target, path, n = 'E-V13', set(), 'E-V13'
    while n:
        path.add(n)
        n = par[n]
    calls = [(m, 'D' if m[0] in path else 'A') for m in markers if m[0] in path or par.get(m[0]) in path]
    calls += [(by['R1b'][0], 'D'), (by['E'][0], 'A')]  # one stray derived, one conflict
    r = classify_y(calls)
    assert r is not None  # every marker on E-V13's path is derived
    res.append(ok(r['haplogroup'] == target and r['major_snp'] == 'E-M96' and len(r['conflicts']) == 1,
                  f"synthetic Y {target} -> {r['haplogroup']} ({r['label']}), conflicts {len(r['conflicts'])}"))
    r = classify_y([(m, 'D' if m[5] == m[3] else 'A') for m in markers])  # the GRCh38 Y itself (an R1b man)
    assert r is not None  # the reference is derived along its own path
    res.append(ok(r['major'] == 'R1b', f"GRCh38 reference Y -> {r['label']} (expected R1b)"))
    st = json.loads(meta['y_stats'])
    res.append(ok(st['usable'] > 100000 and st['allele_mismatch'] < 0.001 * st['placed'] and
                  not any(core.in_par('Y', m[2]) or m[3] == m[4] for m in markers),
                  f"Y markers: {st['usable']} usable of {st['snp_groups']} YFull SNP groups; {st['allele_mismatch']} dropped for "
                  f"alleles not matching GRCh38, {st['hg38_conflict']} contradicting the reference's own lineage, {st['par']} "
                  f"pseudo-autosomal, {st['lowmap']} in low-mappability regions ({meta['y_tree']}; {meta['y_positions']})"))
    # real data: uniparental inheritance in the imported family (data/family/family.json trios)
    fam_p = core.DATA / 'family' / 'family.json'
    trios = json.loads(fam_p.read_text()).get('trios', []) if fam_p.exists() else []
    out = {}
    for g in core.genomes():
        out[g.id] = run(g)
        mt, y = out[g.id]['mt'], out[g.id]['y']
        print(f"  {g.id:8s} mt {mt['haplogroup']} q={mt['quality']} ({mt['evidence']})  " +
              (f"y {y['label']} derived={y['derived']} conflicts={len(y['conflicts'])} consistency={y['consistency']} ({y['evidence']})" if y else 'y -'))
    polys = lambda mt: set(mt['found']) | {x['poly'] for x in mt['extra'] if x['kind'] != 'hotspot'}
    for t in trios:
        c, f, m = (out.get(t[k]) for k in ('child', 'father', 'mother'))
        if c and m:
            differ = polys(c['mt']) ^ polys(m['mt'])
            res.append(ok(c['mt']['haplogroup'] == m['mt']['haplogroup'] and not differ,
                          f"{t['child']} shares mother {t['mother']}'s mtDNA {c['mt']['haplogroup']} (q {c['mt']['quality']} / "
                          f"{m['mt']['quality']}; {len(polys(c['mt']))} non-hotspot mutations, {len(differ)} differing)"))
        if c and f and c['y'] and f['y']:
            a, b = ({mk[2:5]: s for mk, s in y_calls(core.Genome(t[k]))} for k in ('child', 'father'))
            both = a.keys() & b.keys()
            diff = sum(a[k] != b[k] for k in both)
            res.append(ok(c['y']['haplogroup'] == f['y']['haplogroup'] and diff <= 0.0005 * len(both),
                          f"{t['child']} shares father {t['father']}'s Y {c['y']['haplogroup']} ({c['y']['derived']} / "
                          f"{f['y']['derived']} derived; {diff} of {len(both)} markers called in both differ)"))
    for gid in sorted(set(out) - {t[k] for t in trios for k in ('child', 'father', 'mother')}):
        print(f"INFO {gid} is outside the trios: mt {out[gid]['mt']['haplogroup']}, y {(out[gid]['y'] or {}).get('haplogroup')} (independent lineages)")
    return all(res)


if __name__ == '__main__':
    assert _check(), 'haplogroups self-check failed'
