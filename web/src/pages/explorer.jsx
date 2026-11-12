// The genome explorer: search, and a gene's, condition's or region's page with the person's own variants there.
import { useState } from 'react';
import { S, api, apoeLocus, apoeTrait, consented, needs, person, personName, useApp, useGenome, useLoad } from '../store.js';
import { AskLink, Badge, Ext, Gate, Join, Loaded, VariantTable } from '../ui.jsx';
import { asList, pct } from '../util.js';

const EXAMPLES = ['cystic fibrosis', 'thalassemia', 'familial mediterranean fever', 'breast cancer', 'lactose intolerance', 'hearing loss'];

export function ExplorePage({ q }) {
  useApp();
  const query = q.get('q') || '', [text, setText] = useState(query);
  const s = useLoad(() => query ? api(`/search?q=${encodeURIComponent(query)}`) : null, [query]);
  const g = S.person || '';
  const href = h => h.kind === 'gene' ? `#/gene/${encodeURIComponent(h.key)}?genome=${g}`
    : h.kind === 'condition' || h.kind === 'trait' ? `#/condition/${encodeURIComponent(h.key)}?genome=${g}`
    : h.kind === 'variant' || h.kind === 'region' ? `#/region/${h.chrom}:${Math.max(1, (h.start || 0) - (h.kind === 'variant' ? 50 : 0))}-${(h.end || h.start || 0) + (h.kind === 'variant' ? 50 : 0)}?genome=${g}` : '#/explore';
  return <>
    <h1>Genome explorer</h1>
    <p className="lead">Search a condition, gene, trait or variant. You'll see what science links to it and what {person()?.name || 'this person'}'s genome contains there.</p>
    <form className="search" role="search" onSubmit={e => { e.preventDefault(); location.hash = `#/explore?q=${encodeURIComponent(text)}`; }}>
      <input type="search" id="ex-q" value={text} onChange={e => setText(e.target.value)} autoFocus
        placeholder="e.g. breast cancer, CFTR, lactose, rs4988235" aria-label="Search conditions, genes, traits or variants" />
      <button className="btn">Search</button></form>
    <div className="pill-tabs" style={{ marginTop: 12 }}>{EXAMPLES.map(x => <a key={x} href={`#/explore?q=${encodeURIComponent(x)}`} className={x === query ? 'on' : undefined}>{x}</a>)}</div>
    {query && (s.error ? <div className="callout bad">{s.error.message}</div> : !('data' in s) ? <p className="muted">Loading…</p>
      : s.data.length ? <div className="card">{s.data.map((h, i) => <a key={i} className="hit" href={href(h)}><Badge>{h.kind}</Badge> <b>{h.label}</b><br /><small className="muted">{h.snippet || ''}</small></a>)}</div>
      : <div className="empty">No matches. Try a gene symbol (e.g. CFTR), a condition (e.g. "thalassemia") or an rsID.</div>)}
  </>;
}

const links = l => <Join items={Object.entries(l || {}).map(([k, u]) => <Ext href={u}>{k}</Ext>)} />;
const Gencc = ({ cls, rank }) => cls ? <Badge kind={rank != null && rank <= 2 ? 'good' : rank === 3 ? 'info' : rank != null && rank >= 7 ? 'bad' : 'warn'}>{cls}</Badge> : null;
const coding = v => /missense|stop|frameshift|splice_(donor|acceptor)|inframe|start_lost/.test(v.consequence || '');
const Summary = ({ info, fallback }) => <p className="lead">{info.summary || fallback || ''}
  {info.summary_url && <> <Ext href={info.summary_url}>{info.summary_source || 'source'}</Ext></>}</p>;

export function GenePage({ args: [sym], q }) {
  useApp();
  const gid = useGenome(q);
  const s = useLoad(() => api(`/gene/${encodeURIComponent(sym)}?genome=${encodeURIComponent(gid)}`), [sym, gid]);
  return <Loaded s={s}>{g => <Gene g={g} sym={sym} gid={gid} />}</Loaded>;
}

function Gene({ g, sym, gid }) {
  const info = g.gene || {}, symbol = info.symbol || sym;
  // each variant follows its own gene's flag (a neighbouring cancer gene's variants stay behind the health opt-in)
  const mine = asList(g.items).filter(v => !needs(v.sensitive, apoeLocus(v.chrom, v.pos)));
  // a long structural call can cover a sensitive gene; loss-of-heterozygosity calls are runs of homozygosity
  const svs = asList(g.structural).filter(sv => !needs(sv.sensitive, apoeLocus(sv.chrom, sv.start, sv.end)) && (sv.type !== 'LOH' || consented('roh')));
  const hidden = needs(g.sensitive, apoeLocus(info.chrom, info.start, info.end));  // the consent still missing, if any
  const notable = mine.filter(v => v.clinvar?.plp || coding(v)), conds = asList(g.conditions), cc = g.clinvar?.counts || {}, cov = g.coverage || {};
  return <>
    <h1>{symbol} <small className="muted">{info.name || ''}</small></h1>
    {gid && <p><AskLink who={gid} q={`What does ${symbol} do, and does ${personName(gid)}'s DNA show anything notable in it?`} label="Ask AI about this gene" /></p>}
    <Summary info={info} fallback={hidden || needs(g.neighbours_sensitive) ? '' : g.summary} />
    <GeneTrack g={g} vs={hidden ? [] : mine} />
    <div className="grid">
      <div className="card"><h3>Linked conditions</h3>{conds.length ? <ul>{conds.map((c, i) => <li key={i}><a href={`#/condition/${encodeURIComponent(c.id)}?genome=${encodeURIComponent(gid)}`}>{c.name}</a>{' '}
        <Gencc cls={c.gencc} rank={c.rank} /> {c.moi && <small className="muted">{c.moi}</small>}</li>)}</ul> : <p className="muted">No curated gene–condition links.</p>}
        <p className="muted">Evidence from GenCC curators (Definitive/Strong/Moderate are well established).</p></div>
      <div className="card"><h3>In {personName(gid)}</h3>
        {hidden ? <Gate k={hidden} nested /> : <>
          <p>{mine.length} variant(s) in or near this gene; <b>{notable.length}</b> change the protein or are classified in ClinVar.</p>
          {cov.certified_fraction != null && <p className="muted">Coding sequence confidently read: {pct(cov.certified_fraction, 1)}
            {cov.paralog_fraction > 0.2 && <> <Badge kind="warn">duplicated region — limited accuracy</Badge></>}</p>}</>}
        <p className="muted">ClinVar lists {cc.plp ?? 0} pathogenic/likely pathogenic variants in this gene ({cc.plp_2stars ?? 0} with 2+ stars).</p></div></div>
    {!hidden && <><h2>Variants in {symbol}</h2>
      <p className="muted">Most variants are common and harmless. Protein-changing and ClinVar-classified variants are listed; the advanced view shows every variant.</p>
      <VariantTable vs={notable} /><div className="adv"><h2>All variants in the region</h2><VariantTable vs={mine} /></div>
      {svs.length > 0 && <div className="adv"><h2>Structural-variant calls overlapping the gene</h2><pre className="mono">{JSON.stringify(svs, null, 1)}</pre></div>}</>}
    {asList(g.gwas?.items).length > 0 && !needs(g.gwas.sensitive) && <><h2>Associations from genome-wide studies</h2><GwasTable rows={g.gwas.items} /></>}
    <div className="adv"><h2>Known ClinVar variants (top)</h2>
      <VariantTable vs={asList(g.clinvar?.top).map(v => ({ ...v, clinvar: { url: v.url, sig: v.sig, stars: v.stars, conditions: v.conditions }, zygosity: v.carried ? 'carried' : '' }))}
        cols={hidden ? ['locus', 'clinvar'] : ['locus', 'clinvar', 'zygosity']} /></div>
    <p className="footnote">Read more: {links(g.links)}</p>
  </>;
}

function GeneTrack({ g, vs }) {
  const t = g.transcript;
  if (!t || !asList(t.exons).length) return null;
  const start = t.start, end = t.end, W = 900, x = p => 10 + ((p - start) / Math.max(1, end - start)) * (W - 20);
  return <div className="card"><div className="svgwrap"><svg viewBox={`0 0 ${W} 72`} width="100%" role="img" aria-label="Gene structure with variants">
    <line x1="10" y1="50" x2={W - 10} y2="50" stroke="var(--faint)" />
    {t.exons.map(([a, b], i) => <rect key={`e${i}`} x={x(a)} y="44" width={Math.max(1.5, x(b) - x(a))} height="12" fill="var(--c1)" fillOpacity=".45" />)}
    {asList(t.cds).map(([a, b], i) => <rect key={`c${i}`} x={x(a)} y="40" width={Math.max(1.5, x(b) - x(a))} height="20" fill="var(--c1)" />)}
    {vs.filter(v => v.pos >= start && v.pos <= end).map((v, i) => {
      const plp = v.clinvar?.plp, col = plp ? 'var(--bad)' : coding(v) ? 'var(--c2)' : 'var(--faint)';
      // other variants are drawn for the Advanced view only (by CSS, so toggling it needs no re-render)
      return <g key={i} className={plp || coding(v) ? undefined : 'adv'}><line x1={x(v.pos)} y1="38" x2={x(v.pos)} y2={plp ? 8 : 18} stroke={col} />
        <circle cx={x(v.pos)} cy={plp ? 8 : 18} r="4" fill={col}><title>{`${v.hgvs_p || v.consequence} ${v.chrom}:${v.pos} ${v.ref}>${v.alt} (${v.zygosity})`}</title></circle></g>;
    })}
    <text x="10" y="70">{`${g.gene?.chrom || ''}:${(start / 1e6).toFixed(3)} Mb`}</text>
    <text x={W - 10} y="70" textAnchor="end">{`${(end / 1e6).toFixed(3)} Mb · ${t.strand === '-' ? '← reverse strand' : 'forward strand →'}`}</text></svg></div>
    <div className="legend"><span><i style={{ background: 'var(--c1)' }} />exons (coding part taller) — {t.id || ''}</span><span><i style={{ background: 'var(--c2)' }} />protein-changing variant</span>
      <span><i style={{ background: 'var(--bad)' }} />ClinVar pathogenic/likely pathogenic</span></div></div>;
}

function GwasTable({ rows }) {
  // copies at the APOE locus (e.g. rs429358/rs7412 under any lipid trait) or for dementia traits need the APOE opt-in
  const masked = r => needs(false, apoeLocus(r.chrom, r.pos) || apoeTrait(r.trait || r.efo_label));
  return <><div className="scroll"><table><thead><tr><th>Trait</th><th>Variant</th><th>Risk allele</th><th>Your copies</th><th>Effect</th><th>p-value</th><th>Study</th></tr></thead><tbody>
    {asList(rows).slice(0, 200).map((r, i) => <tr key={i}><td>{r.trait || r.efo_label}</td><td className="mono">{r.litvar ? <Ext href={r.litvar}>{r.rsid}</Ext> : r.rsid}</td><td className="mono">{r.risk_allele}</td>
      <td>{masked(r) ? <small className="muted">hidden (APOE opt-in)</small> : <>{r.risk_count ?? '—'}{r.note && <> <small className="muted">{r.note}</small></>}</>}</td>
      <td>{r.or_beta ?? ''}</td><td>{r.p_value ?? ''}</td>
      <td>{r.url && <Ext href={r.url}>{(r.author || 'study') + (r.year ? ' ' + r.year : '')}</Ext>}</td></tr>)}</tbody></table></div>
    <p className="muted">Each association is a small statistical effect found in large studies; one variant rarely matters much on its own.</p></>;
}

const STATUS = { variant_noted: ['variant noted', 'warn'], not_found: ['nothing found', 'good'], partly_assessed: ['partly assessed', 'warn'], not_assessed: ['not assessed', ''], not_scanned: ['not scanned', ''] };

export function ConditionPage({ args: [cid], q }) {
  useApp();
  const gid = useGenome(q);
  const s = useLoad(() => api(`/condition/${encodeURIComponent(cid)}?genome=${encodeURIComponent(gid)}`), [cid, gid]);
  return <Loaded s={s}>{c => {
    const info = c.condition || {}, who = personName(gid);
    const hidden = needs(info.sensitive, apoeTrait(info.name));  // the consent still missing, if any
    // each gene and variant also follows its own flag: a non-sensitive condition can list sensitive genes (e.g. BRCA2).
    // The gate depends only on these public flags, so its presence reveals nothing about the person.
    const lockOf = x => hidden || needs(x.sensitive, x.symbol === 'APOE');
    const genes = asList(c.genes), lock = hidden || genes.map(lockOf).find(Boolean);
    const items = asList(c.items).filter(v => !needs(v.sensitive, apoeLocus(v.chrom, v.pos)));
    return <>
      <h1>{info.name || cid}</h1>
      {gid && <p><AskLink who={gid} q={`Does ${who}'s DNA show anything relevant to ${info.name || cid}?`} /></p>}
      <Summary info={info} fallback={lock ? '' : c.summary} />
      {info.inheritance && <p><Join items={asList(info.inheritance).map(i => <Badge kind="info">{i}</Badge>)} by=" " /></p>}
      {asList(info.synonyms).length > 0 && <p className="muted adv">Also known as: {asList(info.synonyms).slice(0, 12).join('; ')}</p>}
      <h2>Genes linked to this condition</h2>
      {genes.length ? <div className="scroll"><table><thead><tr><th>Gene</th><th>Evidence (GenCC)</th><th>Inheritance</th><th>{who}</th></tr></thead><tbody>
        {genes.map((x, i) => <tr key={i}><td><a href={`#/gene/${x.symbol}?genome=${encodeURIComponent(gid)}`}>{x.symbol}</a> <small className="muted">{x.name || ''}</small></td>
          <td>{x.gencc ? <Gencc cls={x.gencc} rank={x.rank} /> : <span className="muted">—</span>}</td><td>{x.moi || ''}</td>
          <td>{lockOf(x) ? <small className="muted">hidden</small> : x.status ? <Badge kind={(STATUS[x.status] || [x.status, ''])[1]}>{(STATUS[x.status] || [x.status])[0]}</Badge> : ''}</td></tr>)}
      </tbody></table></div> : <p className="muted">No curated genes; see genome-wide associations below.</p>}
      <h2>What {who} has in these genes</h2>
      {lock ? <><Gate k={lock} nested />{!hidden && items.length > 0 && <VariantTable vs={items} />}</> : <VariantTable vs={items} />}
      {asList(c.gwas?.items).length > 0 && !hidden && <><h2>Genome-wide association signals</h2><GwasTable rows={c.gwas.items} /></>}
      <p className="footnote">Read more: {links(c.links)}</p>
    </>;
  }}</Loaded>;
}

export function RegionPage({ args: [loc], q }) {
  useApp();
  const gid = useGenome(q), m = loc.match(/^(\w+):(\d+)-(\d+)$/), health = consented('health');
  const s = useLoad(async () => {
    if (!m) return null;
    const r = await api(`/region?genome=${encodeURIComponent(gid)}&chrom=${m[1]}&start=${m[2]}&end=${m[3]}`);
    // gene sensitivity is not in this response: look it up per gene (public, no genome), treating a window with many
    // genes as sensitive. While anything could be hidden, the variant count (in the summary) is withheld and the gate
    // shown whatever was found, so neither reveals what the person carries.
    const syms = asList(r.genes).map(g => g.symbol);
    const sens = !health && syms.length > 0 && (syms.length > 8
      || (await Promise.all(syms.map(x => api(`/gene/${encodeURIComponent(x)}`).then(g => g.sensitive, () => true)))).some(Boolean));
    return { r, sens };
  }, [loc, gid, health]);
  if (!m) return <div className="empty">Use a region like 7:117480000-117670000.</div>;
  return <Loaded s={s}>{({ r, sens }) => {
    const lock = needs(sens, apoeLocus(m[1], +m[2], +m[3])), items = asList(r.items).filter(v => !needs(v.sensitive, apoeLocus(v.chrom, v.pos)));
    return <>
      <h1>Region {loc}</h1>{!lock && <p className="lead">{r.summary || ''}</p>}
      <p>{asList(r.genes).length ? <Join items={r.genes.map(g => <a href={`#/gene/${g.symbol}?genome=${encodeURIComponent(gid)}`}>{g.symbol}</a>)} /> : <span className="muted">No genes here.</span>}</p>
      {lock ? <><Gate k={lock} nested />{items.length > 0 && <VariantTable vs={items} />}</> : <VariantTable vs={items} />}
    </>;
  }}</Loaded>;
}
