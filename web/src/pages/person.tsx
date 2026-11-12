// A person's pages: the summary, data & quality, and one page per analysis module (health, carrier, medications…).
import { Fragment } from 'react';
import type { CSSProperties, ComponentType } from 'react';
import { Chip, site } from '../chromosomes.tsx';
import { S, GATED, MODULES, api, apoeLocus, apoeTrait, consented, nameOf, needs, refreshGenomes, summaryHidden, toast, useApp, useLoad } from '../store.ts';
import { AskLink, Badge, Confidence, CoverageTable, Evidence, Ext, Gate, IconArray, Join, Limitations, Loaded, RevokeLink, VariantLine, VariantTable, listItems } from '../ui.tsx';
import { asList, colour, pct, pctile, str } from '../util.ts';
import type { Json } from '../store.ts';
import type { PageProps } from '../ui.tsx';

export function Overview({ args: [id] }: PageProps) {
  useApp();
  const s = useLoad(async () => {
    const g = await api(`/genomes/${id}`);
    return { g, results: await Promise.all(MODULES.map(([k]) => api(`/genomes/${id}/results/${k}`).catch(() => null))) };
  }, [id]);
  return <Loaded s={s}>{({ g, results }) => {
    const qc = g.qc || {}, grade = qcGrade(qc);
    return <>
      <h1>{g.name}</h1>
      <p className="lead">{g.sex?.call ? `Genetic sex: ${g.sex.call}` : ''} · {(qc.SNPs / 1e6 || 0).toFixed(2)}M SNVs and {(qc.indels / 1e3 || 0).toFixed(0)}k indels · {pct(qc.called_fraction, 1)} of the genome confidently called.</p>
      <div className="grid">
        {MODULES.map(([k, label, desc], i) => {
          const r = results[i], text = !r ? 'Not available yet' : r.error ? 'Analysis failed' : summaryHidden(k) ? 'Hidden until you choose to view it' : (r.summary || desc);
          return <a key={k} className="card tile" href={`#/p/${id}/${k}`}><div className="k">{label}</div><div className="muted">{text}</div></a>;
        })}
        <a className="card tile" href={`#/p/${id}/data`}><div className="k">Data & quality</div><div className="muted"><Badge kind={grade.kind}>{grade.label}</Badge> Ti/Tv {qc.ts_tv ?? '—'}</div></a>
        <a className="card tile" href={`#/chromosomes?genome=${id}`}><div className="k">Chromosomes</div><div className="muted">Where these results sit on {g.name}'s chromosomes, down to the DNA letters</div></a>
      </div>
      <p className="footnote">Every result here is computed on this computer from {g.name}'s files. Confirm anything health-related with a clinical test.</p>
    </>;
  }}</Loaded>;
}

function qcGrade(qc: Json) {
  if (!qc || !qc.called_fraction) return { label: 'unknown', kind: '' };
  if (qc.called_fraction > 0.97 && qc.ts_tv > 1.9) return { label: 'good quality', kind: 'good' };
  return { label: 'check quality', kind: 'warn' };
}

export function DataPage({ args: [id] }: PageProps) {
  const s = useLoad(() => api(`/genomes/${id}`), [id]);
  const remove = async () => {
    if (!confirm('Delete this genome and everything derived from it? This cannot be undone.')) return;
    try { await api(`/genomes/${encodeURIComponent(id)}`, { method: 'DELETE' }); toast('Deleted'); await refreshGenomes(); location.hash = '#/'; }
    catch (e) { toast((e as Error).message); }
  };
  return <Loaded s={s}>{g => {
    const qc = g.qc || {}, sx = g.sex || {};
    const rows = [['Variant caller', g.caller], ['Genome build', g.build], ['Sample ID in file', g.sample],
      ['SNVs (PASS, autosomes)', qc.SNPs?.toLocaleString()], ['Indels', qc.indels?.toLocaleString()], ['Ti/Tv ratio', qc.ts_tv],
      ['Median sequencing depth', qc.median_depth ? qc.median_depth + '×' : null], ['Heterozygous / homozygous', qc.het_hom_ratio], ['Genome confidently called', pct(qc.called_fraction, 1)], ['… with depth ≥ 10', pct(qc.depth10_fraction, 1)],
      ['Genetic sex (from the data)', sx.call], ['X heterozygosity', sx.x_het_ratio], ['Y-chromosome variant calls', sx.y_variant_calls],
      ['REF mismatches vs GRCh38', g.normalise?.ref_mismatch_warnings]];
    return <>
      <h1>Data & quality — {g.name}</h1>
      <p className="lead">How good is the underlying data? These checks come from {g.name}'s own files.</p>
      <div className="card"><dl className="kv">{rows.map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{str(v ?? '—')}</dd></Fragment>)}</dl>
        {(sx.notes || []).map((n: string, i: number) => <div key={i} className="callout warn">{n}</div>)}</div>
      <div className="card"><h3>What this data can and cannot show</h3><ul>
        <li>Single-letter changes (SNVs) are called reliably in most of the genome; small insertions/deletions are less reliable, especially in repeats.</li>
        <li>Some medically important genes sit in duplicated regions (e.g. <i>SMN1</i>, <i>HBA1/HBA2</i>, <i>CYP21A2</i>, <i>CYP2D6</i>) and cannot be assessed reliably from these files.</li>
        <li>Repeat expansions (e.g. fragile X, Huntington disease) and most structural changes are not assessed.</li></ul></div>
      <div className="card adv"><h3>Files</h3><pre className="mono">{JSON.stringify(g.source, null, 1)}</pre></div>
      <div className="card"><h3>Delete {g.name}</h3><p className="muted">Removes this person's copied files, every result derived from them and their family and couple comparisons. The original files you imported from are never touched.</p>
        <button type="button" className="btn ghost" style={{ color: 'var(--bad)' }} onClick={remove}>Delete {g.name} from Mendel</button></div>
    </>;
  }}</Loaded>;
}

// ------------------------------------------------------------------ module pages

export function ModulePage({ args: [id, key] }: PageProps) {
  useApp();
  const meta = MODULES.find(m => m[0] === key);
  const s = useLoad<{ r?: Json }>(() => meta ? api(`/genomes/${id}/results/${key}`).then(r => ({ r }), () => ({})) : {}, [id, key]);
  if (!meta) return <div className="empty">Unknown section.</div>;
  const g = S.genomes.find(x => x.id === id) || { name: id };
  return <Loaded s={s}>{({ r }) => {
    if (!r) return <><h1>{meta[1]}</h1><div className="empty">This analysis has not been run for {g.name} yet.</div></>;
    if (r.error) return <><h1>{meta[1]}</h1><div className="callout bad">The analysis failed: {r.error}</div></>;
    const Body = RENDER[key] || Generic, gate = GATED[key], hidden = summaryHidden(key);
    // a sensitive result's own summary and limitations stay behind its consent gate
    return <>
      <h1>{meta[1]} <small className="muted">— {g.name}</small></h1>
      <p className="lead">{hidden ? meta[2] : r.summary || meta[2]}</p>
      {!hidden && <p><AskLink who={id} q={`Explain ${g.name}'s ${meta[1].toLowerCase()} results: what matters most, and what could ${g.name} do with them?`} label="Ask AI about these results" /></p>}
      {gate ? <Gate k={gate}><Body r={r} /><Limitations r={r} /><RevokeLink k={gate} /></Gate> : <><Body r={r} /><Limitations r={r} /></>}
    </>;
  }}</Loaded>;
}

function Generic({ r }: { r: Json }) {
  const items: Json[] = r.items || [];
  if (!items.length) return <div className="card empty">Nothing to report here.</div>;
  return items.map((it, i) => <div key={i} className="card"><h3>{str(it.label || it.gene || it.name || it.key || 'Result')}</h3>
    <p>{str(it.result || it.text || it.summary || '')}</p>
    <details className="adv"><summary>Technical details</summary><pre className="mono">{JSON.stringify(it, null, 1)}</pre></details></div>);
}

const firstVariant = (it: Json): Json | null => it.variant || asList(it.variants)[0] || (it.chrom ? it : null);
const NextSteps = () => <details><summary>What to do next</summary><ol>
  <li>Do not act on this result alone. Ask your doctor for a <b>clinical confirmation test</b> of this specific variant at an accredited (CLIA/CAP or ISO 15189) laboratory.</li>
  <li>Talk to a <b>genetic counsellor</b> (<Ext href="https://findageneticcounselor.nsgc.org/">find one</Ext>) about what it means for you (outside the US and Canada, ask for a referral to a clinical genetics service).</li>
  <li>If confirmed, your <b>blood relatives</b> may want to be tested too — they could carry the same variant.</li></ol></details>;
const Stars = ({ c }: { c: Json }) => <> · ClinVar: <Ext href={c.url}>{c.sig}</Ext> {'★'.repeat(c.stars || 0)}</>;

function FindingCard({ it, kind }: { it: Json; kind: string }) {
  const v = firstVariant(it), vs: Json[] = asList(it.variants).length > 1 ? it.variants : v ? [v] : [];
  const title = it.condition || it.label || it.gene, who = S.viewing && !S.viewing.includes('+') ? S.viewing : null;
  return <div className={`card finding ${kind}`}>
    <h3>{title} <small className="muted">{it.gene || ''}</small>
      {it.inheritance && <Badge kind="info">{it.inheritance}</Badge>}{it.tier === 'possible' && <Badge kind="warn">needs professional review</Badge>}{v && <Confidence c={v.confidence} />}</h3>
    {(it.summary || it.text || it.result) && <p>{it.summary || it.text || it.result}</p>}
    {vs.map((x, i) => <p key={i}><VariantLine v={x} /> · {x.zygosity || ''}{x.clinvar && <Stars c={x.clinvar} />}</p>)}
    {it.meaning && <p>{it.meaning}</p>}
    {(it.action || it.next_step) && <p><b>Next step:</b> {it.action || it.next_step}</p>}
    {typeof it.label === 'string' && it.label && it.label !== it.condition && <p className="muted">{it.label}</p>}
    {(it.notes || it.note) && <p className="muted">{[].concat(it.notes || it.note).join(' ')}</p>}
    {asList(it.limitations).length > 0 && <details><summary>Limitations</summary><ul>{listItems(it.limitations)}</ul></details>}
    {(kind === 'bad' || kind === 'warn') && <NextSteps />}
    {who && <p><AskLink who={who} q={`What does ${nameOf(who)}'s ${title} result${v ? ` (${[v.gene, v.hgvs_p || v.rsid, v.zygosity].filter(Boolean).join(' ')})` : ''} mean for ${nameOf(who)} and their family?`} /></p>}
    <details className="adv"><summary>Technical details</summary><pre className="mono">{JSON.stringify(it, null, 1)}</pre></details></div>;
}

function RiskCard({ a }: { a: Json }) {
  const ar = a.absolute_risk;
  // evidence here is a sentence, not a grade: as a (nowrap) badge it overflowed the page
  return <div className={`card finding ${/increased|higher|elevated/i.test(a.headline || '') ? 'warn' : 'info'}`}>
    <h3>{a.name || a.label || a.id} <small className="muted">{a.gene || ''}</small> <Confidence c={a.confidence} /></h3>
    {a.headline && <p><b>{a.headline}</b></p>}<p>{a.result || a.interpretation || ''}</p>
    {ar && <p className="muted">{typeof ar === 'string' ? ar : Object.entries(ar).map(([k, v]) => `${k}: ${v}`).join(' · ')}</p>}
    {a.action && <p><b>What you can do:</b> {a.action}</p>}
    {a.evidence && <p className="muted"><b>Evidence:</b> {a.evidence}</p>}
    {asList(a.limitations).length > 0 && <details><summary>Limitations</summary><ul>{listItems(a.limitations)}</ul></details>}
    <details className="adv"><summary>Genotype & sources</summary><p className="mono">{typeof a.genotype === 'string' ? a.genotype : JSON.stringify(a.genotype)}</p>
      <Join items={asList(a.sources).map(s => <Ext href={s.url || s}>{str(s.name || s.url || s)}</Ext>)} /></details></div>;
}

function Health({ r }: { r: Json }) {
  const items = asList(r.items), possible = asList(r.possible), risk = asList(r.risk_alleles);
  const other = asList(r.other_clinvar).filter(v => !needs(false, apoeLocus(v.chrom, v.pos)));
  const status = (g: Json): string => g.status || '';
  return <>
    {r.summary_sensitive && <div className="callout">{r.summary_sensitive}</div>}
    {items.length ? <div className="callout bad"><b>{items.length} finding(s) worth discussing with a doctor.</b> These are well-established disease-causing variants in genes where early action can help. They need clinical confirmation.</div>
      : <div className="callout good"><b>No medically actionable variants were found</b> in the ACMG genes that could be assessed. This lowers, but does not remove, the chance of these conditions — see what could not be checked below. If a close relative has had one of these conditions, ask your doctor about clinical testing anyway.</div>}
    {items.map((it, i) => <FindingCard key={i} it={it} kind="bad" />)}
    {possible.length > 0 && <><h2>Possible findings</h2>
      <p className="muted">These need review by a genetics professional before they are taken seriously: for example, only one laboratory has classified the variant, it is unusually common or has low penetrance, or a gene-specific rule could not be checked.</p>
      {possible.map((it, i) => <FindingCard key={i} it={it} kind="warn" />)}</>}
    {risk.length > 0 && <><h2>Risk alleles</h2>{risk.filter(a => !a.sensitive).map((a, i) => <RiskCard key={i} a={a} />)}
      {risk.some(a => a.sensitive) && <Gate k="apoe" nested>{risk.filter(a => a.sensitive).map((a, i) => <RiskCard key={i} a={a} />)}</Gate>}</>}
    <p className="footnote">Carrier screening can also find results that affect your own health; see <a href={`#/p/${S.viewing}/carrier`}>Carrier status</a> → “Results that may affect you directly”.</p>
    <div className="card"><h3>What was checked</h3>
      <CoverageTable cov={r.coverage} extra={[['Result', g => <Badge kind={/not found/.test(status(g)) ? 'good' : /partial|not assessed/.test(status(g)) ? 'warn' : ''}>{status(g)}</Badge>],
        ['Why limited', g => asList(g.reasons).join('; ')]]} /></div>
    {other.length > 0 && <div className="adv"><h2>Other ClinVar pathogenic / likely pathogenic variants (professional view)</h2><VariantTable vs={other} /></div>}
  </>;
}

function Carrier({ r }: { r: Json }) {
  const items = asList(r.items), aff = asList(r.possibly_affected), na = asList(r.not_assessable);
  const genes = Array.isArray(r.genes) ? r.genes : Object.entries<Json>(r.genes || {}).map(([gene, x]) => ({ gene, ...x }));  // {symbol: …}
  const hidden = items.filter(it => it.sensitive);
  return <>
    <div className="callout">{items.length
      ? <><b>You carry {items.length} variant(s) for recessive conditions.</b> This is normal — most people carry a few. Carriers are usually healthy; it matters mainly if a partner carries a variant in the same gene.</>
      : <><b>No carrier variants were found</b> in the genes that could be screened. Carrier screening can never rule out every variant.</>}
      <br /><a href="#/couple">Compare with a partner in the couple planner →</a></div>
    {items.filter(it => !it.sensitive).map((it, i) => <FindingCard key={i} it={it} kind="info" />)}
    {hidden.length > 0 && <Gate k="health" nested>{hidden.map((it, i) => <FindingCard key={i} it={it} kind="info" />)}</Gate>}
    {aff.length > 0 && <><h2>Results that may affect you directly</h2><Gate k="health" nested>{aff.map((it, i) => <FindingCard key={i} it={it} kind="warn" />)}</Gate></>}
    {na.length > 0 && <><h2>Not assessable from these files</h2><div className="card">
      <p className="muted">These conditions need a different kind of test (copy-number, repeat or long-read analysis). Ask for them specifically if you are planning a pregnancy.</p>
      <ul>{na.map((x, i) => <li key={i}><b>{x.condition || x.gene}</b> <small className="muted">{x.gene || ''}</small> — {x.reason || ''}
        {(x.recommended_test || x.test) && <> <span className="muted">Test: {x.recommended_test || x.test}</span></>}</li>)}</ul></div></>}
    {genes.length > 0 && <div className="card"><h3>Genes screened</h3>
      <CoverageTable cov={genes} extra={[['Status', g => <Badge kind={g.status === 'screened' ? 'good' : g.status === 'not_assessable' ? 'bad' : 'warn'}>{(g.status || '').replace('_', ' ')}</Badge>],
        ['Condition', g => g.condition || '']]} /></div>}
    {asList(r.sv_cnv_flags).length > 0 && <div className="adv"><h2>Structural-variant flags (professional view)</h2><pre className="mono">{JSON.stringify(r.sv_cnv_flags, null, 1)}</pre></div>}
  </>;
}

// plainer names for phenotype labels that read badly to lay readers
const MH = (p: string) => /uncertain/i.test(p) ? 'No known malignant hyperthermia variant found (does not rule it out)' : p;
const LAY: Record<string, (p: string) => string> = { RYR1: MH, CACNA1S: MH };
const phenoKind = (p: string | null | undefined) => /poor|deficien|high risk|increased|decreased function|intermediate/i.test(p || '') ? 'warn' : /ultrarapid|rapid/i.test(p || '') ? 'info' : /normal/i.test(p || '') ? 'good' : '';

function Recommendation({ x }: { x: Json }) {
  return <div style={{ margin: '6px 0' }}><b>{x.source}</b>{x.strength && <> <small className="muted">{x.strength}</small></>}: {x.recommendation || ''}
    {x.implications && <details><summary>Why</summary><p className="muted">{[].concat(x.implications).join(' ')}</p></details>}
    {x.url && <> <Ext href={x.url}>guideline</Ext></>}</div>;
}

function DrugCard({ d, miss }: { d: Json; miss: string[] }) {
  const recs = asList(d.recommendations), shown = recs.filter(x => !d.action || x.action), genes = asList(d.genes);
  return <div className={`card ${d.action ? 'finding warn' : ''}`}>
    <h3>{d.drug} <Join items={genes.map(x => <Badge kind="info">{x}</Badge>)} by=" " /> {d.action && <Badge kind="warn">tell your prescriber</Badge>}</h3>
    {d.action && <p>If you are ever prescribed {d.drug}, your prescriber may choose a different dose or medicine because of your {genes.join('/')} result. Do not change anything yourself.</p>}
    {miss.length > 0 && <p className="callout warn">{miss.join(' and ')} {miss.length > 1 ? 'were' : 'was'} not tested. Ask for a clinical {miss.join('/')} test before {d.drug} is prescribed; the guidance below covers only the genes that were tested.</p>}
    <details open={!!d.action}><summary>For your clinician</summary>{(shown.length ? shown : recs).map((x, i) => <Recommendation key={i} x={x} />)}
      {asList(d.notes).map((n, i) => <p key={i} className="muted"><small>{n}</small></p>)}</details></div>;
}

function Pgx({ r }: { r: Json }) {
  const genes = asList(r.genes), drugs = asList(r.drugs), na = asList(r.not_assessed);
  const untested = (d: Json): string[] => na.filter(x => asList(x.drugs).map(y => String(y).toLowerCase()).includes(String(d.drug).toLowerCase())).map(x => x.gene);
  const card = (d: Json, i: number) => <DrugCard key={i} d={d} miss={untested(d)} />;
  const act = drugs.filter(d => d.action), inc = drugs.filter(d => !d.action && untested(d).length), rest = drugs.filter(d => !d.action && !untested(d).length);
  return <>
    <div className="callout warn">Never start, stop or change a medication because of this page. Share it with your doctor or pharmacist.</div>
    <h2>Your pharmacogenes</h2>
    <div className="scroll"><table><thead><tr><th>Gene</th><th>Your result</th><th>What it means</th><th>Confidence</th></tr></thead><tbody>
      {genes.map((g, i) => {
        const miss = asList(g.positions?.missing ?? g.missing_positions ?? g.missing);
        return <tr key={i}><td><b>{g.gene}</b>{g.gene && <> <Chip target={`gene:${g.gene}`} name={g.gene} /></>}</td><td className="mono">{asList(g.diplotype || g.diplotypes).join(' or ')}</td>
          <td>{g.phenotype ? <Badge kind={phenoKind(g.phenotype)}>{LAY[g.gene]?.(g.phenotype) || g.phenotype}</Badge> : <span className="muted">{asList(g.drugs).length ? 'see medicines below' : '—'}</span>}
            {g.activity_score != null && <> <small className="muted">activity {g.activity_score}</small></>}
            {asList(g.notes).map((n, j) => <Fragment key={j}><br /><small className="muted">{n}</small></Fragment>)}</td>
          <td><Confidence c={g.confidence} />{miss.length > 0 && <><br /><small className="muted">{miss.length} position(s) not read</small></>}</td></tr>;
      })}</tbody></table></div>
    {na.length > 0 && <div className="callout">{na.map((x, i) => <Fragment key={i}>{i > 0 && <br />}<b>{str(x.gene || x)}</b>: {x.reason || 'not assessed'}</Fragment>)}</div>}
    {drugs.length > 0 && <><h2>Medicines where your genes matter</h2>
      <p className="muted">Guidance from CPIC and DPWG (expert pharmacogenomics consortia) and FDA drug labels, matched to your results.</p>
      {act.map(card)}
      {inc.length > 0 && <><h3>Incomplete: these medicines also depend on a gene not tested here</h3>{inc.map(card)}</>}
      {rest.length > 0 && <details className="card"><summary>{rest.length} other medicines with guidance where your result means usual prescribing</summary>{rest.map(card)}</details>}</>}
  </>;
}

function Traits({ r }: { r: Json }) {
  const bg = r.blood_group;
  const items = asList(r.items).filter(i => !(bg && ['abo', 'rhd'].includes(i.key)));  // shown in the blood-group card (secretor is not)
  const cats = [...new Set(items.map(i => i.category || 'other'))];
  return <>
    {bg && <div className="card finding info"><h3>Blood group <Evidence e={bg.evidence} /></h3><p><b>{bg.display || ''}</b></p>
      <p>{bg.abo?.result || ''}</p><p className="muted">{bg.rhd?.result || ''}</p></div>}
    {cats.map(c => <Fragment key={c}><h2>{c[0].toUpperCase() + c.slice(1)}</h2><div className="grid">
      {items.filter(i => (i.category || 'other') === c).map((i, k) => <div key={k} className="card"><h3>{i.label} <Evidence e={i.evidence} /></h3>
        <p><b>{i.value || ''}</b></p><p>{i.result || i.text || ''}</p><OnChromosome gts={asList(i.genotypes)} />
        <details className="adv"><summary>Genotypes</summary>{asList(i.genotypes || i.genotype).map((gt, j) =>
          <div key={j} className="mono">{gt.rsid || ''} {gt.genotype || gt.gt || ''} <small className="muted">{gt.call || gt.state || ''}{gt.note ? ' · ' + gt.note : ''}</small></div>)}</details></div>)}
    </div></Fragment>)}
  </>;
}

// where a trait's variants are: one button per gene (or rsID), for the first few
function OnChromosome({ gts }: { gts: Json[] }) {
  const at = [...new Map(gts.filter(gt => gt.chrom && gt.pos).reverse().map((gt): [string, Json] => [gt.gene || gt.rsid, gt])).values()].reverse().slice(0, 4);
  return at.length > 0 && <p className="small muted">On the chromosome: {at.map((gt, i) => <Fragment key={i}>{i > 0 && ' '}
    <Chip target={site(gt)} label={gt.gene || gt.rsid || `${gt.chrom}:${gt.pos}`} name={gt.rsid || gt.gene} /></Fragment>)}</p>;
}

function Haplogroups({ r }: { r: Json }) {
  const card = (title: string, h: Json | null | undefined) => h && <div className="card"><h3>{title}: <span style={{ color: 'var(--accent)' }}>{h.label || h.haplogroup || 'not determined'}</span>{' '}
    {h.quality != null && <Badge kind={h.quality > 0.9 ? 'good' : 'warn'}>quality {(+h.quality).toFixed(2)}</Badge>}</h3>
    <p>{h.lineage || h.text || h.description || ''}</p>
    <details className="adv"><summary>Technical details</summary><pre className="mono">{JSON.stringify(h, null, 1)}</pre></details></div>;
  return <>{card('Maternal line (mitochondrial DNA)', r.mt)}
    {r.y ? card('Paternal line (Y chromosome)', r.y) : <div className="card muted">No Y chromosome — the paternal line can be traced through a father or brother.</div>}</>;
}

function Ancestry({ r }: { r: Json }) {
  const comps = asList(r.components).filter(c => c.proportion > 0.005).sort((a, b) => b.proportion - a.proportion), close = asList(r.closest).slice(0, 8);
  return <>
    <div className="card"><h3>Genetic ancestry estimate</h3>
      <div className="bar" style={{ height: 30 }}>{comps.map((c, i) => <span key={i} title={`${c.cluster} ${pct(c.proportion)}`} style={{ width: pct(c.proportion, 2), background: colour(i) }} />)}</div>
      <div className="legend">{comps.map((c, i) => <span key={i}><i style={{ background: colour(i) }} />{c.cluster} <b>{pct(c.proportion)}</b>
        {c.ci_low != null && <> <small className="muted">({pct(c.ci_low)}–{pct(c.ci_high)})</small></>}</span>)}</div>
      <p className="muted" style={{ marginTop: 10 }}>Estimates show which present-day reference groups your DNA most resembles, not nationality or identity. Ranges are 90% confidence intervals.</p></div>
    {close.length > 0 && <div className="card"><h3>Most similar reference populations</h3><ol>
      {close.map((c, i) => <li key={i}>{c.population} <small className="muted">{c.cluster || ''}{c.n ? ` · ${c.n} reference people` : ''}</small></li>)}</ol></div>}
    {r.pca && <PcaPlot p={r.pca} />}
    {r.panel && <p className="footnote">Reference: {r.panel.name || ''} {r.panel.version || ''} ({r.panel.licence || r.panel.license || ''}) · {r.panel.n_snps || ''} markers</p>}
  </>;
}

function PcaPlot({ p }: { p: Json }) {
  const ref = asList(p.reference);
  if (!ref.length || !p.person) return null;
  const xs = ref.map(r => r.x).concat(p.person.x), ys = ref.map(r => r.y).concat(p.person.y);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const W = 640, H = 420, sx = (x: number) => 30 + (x - x0) / (x1 - x0 || 1) * (W - 60), sy = (y: number) => H - 30 - (y - y0) / (y1 - y0 || 1) * (H - 60);
  const clusters = [...new Set(ref.map(r => r.cluster))], lbl = (r: Json): string => r.population || r.cluster, px = sx(p.person.x), py = sy(p.person.y);
  // labels flip left near the right edge and are nudged off each other where points crowd (dropped only when there
  // is no room: the point keeps its tooltip and legend entry)
  const boxes = [[px - 9, py - 9, px + 9, py + 9]];
  const label = (x: number, y: number, text: string, key: string | number, style?: CSSProperties) => {
    const w = 6.2 * text.length, flip = x + 10 + w > W, bx = flip ? x - 10 - w : x + 10;
    for (const dy of [0, 12, -12, 24, -24]) {
      const b = [bx, y + dy - 9, bx + w, y + dy + 3];
      if (boxes.some(o => b[0] < o[2] && o[0] < b[2] && b[1] < o[3] && o[1] < b[3])) continue;
      boxes.push(b);
      return <text key={key} x={flip ? x - 10 : x + 10} y={y + dy + 4} textAnchor={flip ? 'end' : undefined} style={style}>{text}</text>;
    }
    return null;
  };
  return <div className="card"><h3>Where you sit among reference populations</h3>
    <div className="svgwrap"><svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Your position among the reference populations on the first two principal components">
      {ref.map((r, i) => <circle key={i} cx={sx(r.x)} cy={sy(r.y)} r={ref.length <= 30 ? 6 : 4} fill={colour(clusters.indexOf(r.cluster))} fillOpacity=".8"><title>{lbl(r)}</title></circle>)}
      <circle cx={px} cy={py} r="8" fill="none" stroke="var(--text)" strokeWidth="2.5" />
      {label(px, py - 12, 'You', 'you', { fill: 'var(--text)', fontWeight: 700 })}
      {ref.filter((_, i) => ref.length <= 30 || i % Math.max(1, Math.floor(ref.length / 25)) === 0).map((r, i) => label(sx(r.x), sy(r.y), lbl(r), i))}
    </svg></div>
    <div className="legend">{clusters.map((c, i) => <span key={i}><i style={{ background: colour(i) }} />{c}</span>)}</div></div>;
}

function Prs({ r }: { r: Json }) {
  const scores = asList(r.scores);
  return scores.length ? scores.map((s, i) => <PrsCard key={i} s={s} />) : <div className="empty">No scores computed.</div>;
}

function PrsCard({ s }: { s: Json }) {
  if (apoeTrait(s.trait) && !consented('apoe')) return <div className="card"><h3>{s.trait}</h3><Gate k="apoe" nested /></div>;
  const grp = s.group || 'mid', z = grp === 'nfe' ? s.z_nfe : s.z_mid, p = grp === 'nfe' ? s.pct_nfe : s.pct_mid;  // pct_* are already 0-100
  if (s.applicable === false) return <div className="card"><h3>{s.trait} <small className="muted">{s.id}</small> <Badge>not applicable</Badge></h3>
    <p className="muted">{s.interpretation || 'This score was developed for the other sex.'}</p></div>;
  if (s.assessed === false || z == null) return <div className="card"><h3>{s.trait} <small className="muted">{s.id}</small> <Badge>not assessed</Badge></h3>
    <p className="muted">{s.interpretation || 'Too few of this score’s variants could be read confidently.'}</p></div>;
  const W = 560, H = 120, x = (v: number) => 20 + ((Math.max(-3.5, Math.min(3.5, v)) + 3.5) / 7) * (W - 40);
  let path = '';
  for (let v = -3.5; v <= 3.5; v += 0.1) path += `${path ? 'L' : 'M'}${x(v).toFixed(1)},${(95 - 80 * Math.exp(-v * v / 2)).toFixed(1)}`;
  const br = s.baseline_risk, risk = s.risk;  // baseline_risk values are fractions
  const base = !br ? '' : typeof br !== 'object' ? br : [['male', 'men'], ['female', 'women']].filter(([k]) => typeof br[k] === 'number')
    .map(([k, w]) => `${w} ${pct(br[k])}`).join(', ') + (br.horizon ? ` (${br.horizon})` : '');
  return <div className="card"><h3>{s.trait} <small className="muted">{s.id}</small> {s.band && <Badge kind={/higher|high|top/i.test(s.band) ? 'warn' : ''}>{s.band}</Badge>}</h3>
    <div className="svgwrap"><svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label={`Score position in the reference distribution: ${pctile(p)}`}>
      <path d={path} fill="none" stroke="var(--faint)" strokeWidth="1.5" /><line x1="20" y1="95" x2={W - 20} y2="95" stroke="var(--border)" />
      <line x1={x(z)} y1="10" x2={x(z)} y2="95" stroke="var(--c2)" strokeWidth="2.5" />
      <text x={x(z)} y="112" textAnchor={x(z) > W - 90 ? 'end' : x(z) < 90 ? 'start' : 'middle'} style={{ fill: 'var(--text)' }}>{pctile(p)}</text>
    </svg></div>
    <p>{s.interpretation || ''}</p>
    {risk && risk.risk_pct != null && <IconArray p={risk.risk_pct / 100} color="var(--c2)"
      label={`people with a score like this develop it${risk.horizon ? ` (${risk.horizon})` : ''}; typical: ${Math.round(risk.baseline_pct)} in 100`} />}
    <p className="muted">Compared with {grp === 'nfe' ? 'European' : 'Middle Eastern'} reference genomes. Variants read: {pct(s.coverage)} of the score's weight.{base ? ` Typical risk: ${base}.` : ''}</p>
    <details><summary>Caveats</summary><ul>{asList(s.caveats).map((c, i) => <li key={i} className="muted">{str(c)}</li>)}</ul>
      <p className="muted">{s.citation || ''} · Licence: {s.licence || s.license || ''}</p></details></div>;
}

export const CHROM_MB: Record<string, number> = { 1: 248.9, 2: 242.2, 3: 198.3, 4: 190.2, 5: 181.5, 6: 170.8, 7: 159.3, 8: 145.1, 9: 138.4, 10: 133.8, 11: 135.1, 12: 133.3, 13: 114.4, 14: 107.0, 15: 102.0, 16: 90.3, 17: 83.3, 18: 80.4, 19: 58.6, 20: 64.4, 21: 46.7, 22: 50.8 };

function Roh({ r }: { r: Json }) {
  const segs = asList(r.segments), W = 760, rowH = 18, left = 34, x = (mb: number) => left + (mb / 250) * (W - left - 10);
  return <div className="card"><h3>Runs of homozygosity {r.froh != null && <Badge kind="info">F = {(+r.froh).toFixed(4)}</Badge>}</h3>
    <p>{r.band_text || r.interpretation || r.band || ''}</p>
    <div className="svgwrap"><svg viewBox={`0 0 ${W} ${22 * rowH + 8}`} width="100%" role="img" aria-label="Runs of homozygosity">
      {Array.from({ length: 22 }, (_, j) => {
        const c = j + 1, y = 6 + j * rowH;
        return <Fragment key={c}><text x={left - 6} y={y + 10} textAnchor="end">{c}</text>
          <rect x={x(0)} y={y} width={x(CHROM_MB[c]) - x(0)} height={rowH - 6} rx="3" fill="var(--surface-2)" />
          {segs.filter(s => String(s.chrom) === String(c)).map((s, k) => <rect key={k} x={x(s.start / 1e6)} y={y} width={Math.max(1.5, x(s.end / 1e6) - x(s.start / 1e6))} height={rowH - 6} fill="var(--c3)"
            style={{ cursor: 'pointer' }} data-cv={`${c}:${Math.max(1, s.start - 200000)}-${s.end + 200000}`} data-cv-label="Both copies identical">
            <title>{`${(s.start / 1e6).toFixed(1)}–${(s.end / 1e6).toFixed(1)} Mb: click to see this stretch on the chromosome`}</title></rect>)}</Fragment>;
      })}
    </svg></div>
    <p className="muted">Highlighted stretches are long regions where both chromosome copies are identical, inherited from a shared ancestor on both sides. Everyone has some; long ones are more common when parents share ancestry, which is usual in many communities.
      Click a stretch to see it in the <a href={`#/chromosomes?genome=${S.viewing || ''}`}>chromosome view</a>.</p></div>;
}

const RENDER: Record<string, ComponentType<{ r: Json }>> = { health: Health, carrier: Carrier, pgx: Pgx, traits: Traits, haplogroups: Haplogroups, ancestry: Ancestry, prs: Prs, roh: Roh };
