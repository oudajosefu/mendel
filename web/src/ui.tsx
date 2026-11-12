// Building blocks the pages share: badges, consent gates, variant tables, the 100-icon risk array. A variant or gene
// they list carries a small button (Chip) that opens it in the chromosome view.
import { Component, Fragment } from 'react';
import type { ReactNode } from 'react';
import { Chip, site } from './chromosomes.tsx';
import { S, consented, grant, revoke, viewingName } from './store.ts';
import type { Json, Load } from './store.ts';
import { asList, clip, pct, str } from './util.ts';

// what a page gets (App.tsx): its #/ address's decoded parts, and its ?query
export interface PageProps { args: string[]; q: URLSearchParams }

export const Badge = ({ kind = '', children }: { kind?: string; children?: ReactNode }) => <span className={`badge ${kind}`}>{children}</span>;
const EVIDENCE: Record<string, string> = { strong: 'good', moderate: 'warn', weak: '', high: 'good', medium: 'warn', low: 'bad' };
const CONFIDENCE: Record<string, string> = { high: 'good', medium: 'warn', low: 'bad' };
export function Evidence({ e }: { e?: string | null }) {
  if (!e) return null;
  const k = EVIDENCE[String(e).toLowerCase()] ?? '';
  return <Badge kind={k}>{`${e} evidence`.replace('evidence evidence', 'evidence')}</Badge>;
}
export const Confidence = ({ c }: { c?: string | null }) => c ? <Badge kind={CONFIDENCE[c] || ''}>{c} confidence</Badge> : null;
// a link to a public page, opened in a new tab
export const Ext = ({ href, children }: { href: string; children?: ReactNode }) => <a href={href} target="_blank" rel="noopener">{children}</a>;
export const Join = ({ items, by = ' · ' }: { items: ReactNode[]; by?: ReactNode }) => items.map((x, i) => <Fragment key={i}>{i > 0 && by}{x}</Fragment>);

// 100-icon array: absolute risk with a fixed denominator (risk-communication best practice)
export function IconArray({ p, label = 'affected', color = 'var(--bad)' }: { p?: number | null; label?: string; color?: string }) {
  const n = Math.round((p || 0) * 100);
  // the other icons are outlined: a surface-2 fill was nearly invisible on cards, hiding the denominator
  return <div className="row" style={{ gap: 14, alignItems: 'center' }}>
    <svg viewBox="0 0 240 60" width="240" height="60" role="img" aria-label={`${n} in 100 ${label}`}>
      {Array.from({ length: 100 }, (_, i) => <circle key={i} cx={6 + (i % 20) * 12} cy={6 + Math.floor(i / 20) * 12} r="4.5"
        {...(i < n ? { fill: color } : { fill: 'none', stroke: 'var(--faint)' })} />)}
    </svg>
    <span><b>{n} in 100</b> {label}</span></div>;
}

// ------------------------------------------------------------------ consent gates

export const GATES: Record<string, [title: string, text: string]> = {
  health: ['Medically actionable findings', 'This section can reveal genetic variants linked to serious conditions such as hereditary cancers or heart disease. A finding here is not a diagnosis: every result must be confirmed by a clinical laboratory, and a genetic counsellor can help you understand it. Results can also have implications for your blood relatives.'],
  apoe: ['APOE and Alzheimer disease risk', 'This includes your APOE genotype, which is associated with Alzheimer’s disease risk. There is no treatment that prevents Alzheimer’s based on this result, and many people prefer not to know. You can come back to this later.'],
  prs: ['Polygenic scores', 'This section includes estimates for breast, prostate and colorectal cancer, heart disease, diabetes and Alzheimer disease. Polygenic scores add up thousands of small genetic effects: they describe tendencies, not destinies, are less accurate for people of Middle Eastern ancestry than for Europeans, and must never be used to make medical decisions on their own.'],
  roh: ['Long identical stretches of DNA', 'Long stretches where both copies of a chromosome are identical can suggest whether this person’s parents are related to each other — private information about the parents too. They are common in many communities and matter mainly for recessive conditions.'],
  family: ['Comparing family members', 'Comparing genomes measures how related people are. It can reveal unexpected facts such as adoption, donor conception or misattributed parentage. Make sure everyone whose genome is compared agreed to it.'],
  couple: ['Planning a family together', 'This compares two people’s genomes to estimate what a child could inherit. It shows each partner’s carrier results that matter for a pregnancy to both partners, and whether you appear to be related. Both partners should agree before you run it. Results are probabilities, cannot cover every condition, and are not a substitute for clinical carrier screening and genetic counselling.'],
};

// children show once the viewer agreed to see them. nested: a gate inside a page whose other content stays readable
// ("Not now" would leave that page)
export function Gate({ k, nested = false, children }: { k: string; nested?: boolean; children?: ReactNode }) {
  if (consented(k)) return children;
  const [title, text] = GATES[k], H = nested ? 'h3' : 'h2', who = ['family', 'couple'].includes(k) ? '' : viewingName();
  return <div className="card consent"><H>{title}</H><p>{text}</p>
    {who && <p className="muted">You are about to see {who}’s results. {who} should have agreed to this.</p>}
    <div className="row"><button type="button" className="btn" onClick={() => grant(k)}>I understand — show me</button>
      {!nested && <a className="btn ghost" href="#/">Not now</a>}</div></div>;
}
export const RevokeLink = ({ k }: { k: string }) => consented(k)
  ? <p className="footnote"><a href="#" onClick={e => { e.preventDefault(); revoke(k); }}>Hide these results again</a></p> : null;

export const AskLink = ({ who, q, label = 'Ask AI about this' }: { who: string | string[]; q: string; label?: string }) =>
  <a className="btn ghost small ask-link" href={`#/ask?who=${encodeURIComponent([who].flat().join(','))}&q=${encodeURIComponent(q)}`}>✦ {label}</a>;

// ------------------------------------------------------------------ results

export function Limitations({ r }: { r: Json }) {
  const lim: (string | Json)[] = r.limitations || [], src: (string | Json)[] = r.sources || [];
  if (!lim.length && !src.length) return null;
  return <div className="card"><details><summary>Limitations & sources</summary>
    {lim.length > 0 && <ul>{lim.map((l, i) => <li key={i}>{typeof l === 'string' ? l : l.text || JSON.stringify(l)}</li>)}</ul>}
    {src.length > 0 && <p className="muted">Sources: <Join items={src.map(s => typeof s === 'string' ? s
      : s.url ? <><Ext href={s.url}>{s.name || s.url}</Ext>{s.version ? ' ' + s.version : ''}</> : str(s.name))} /></p>}
  </details></div>;
}

export function VariantLine({ v }: { v?: Json | null }) {
  if (!v) return null;
  return <><span className="mono">{v.gene ? v.gene + ' ' : ''}{v.hgvs_p || ''}</span>{' '}
    <span className="muted mono">{`${v.chrom}:${(+v.pos).toLocaleString()} ${v.ref}>${v.alt}`}{v.rsid ? ' · ' + v.rsid : ''}</span>{' '}
    <Chip target={site(v)} name={v.rsid || v.hgvs_p || `${v.chrom}:${v.pos}`} /></>;
}

export function VariantTable({ vs, cols = ['gene', 'hgvs_p', 'consequence', 'zygosity', 'clinvar', 'confidence', 'locus'] }: { vs?: Json[] | null; cols?: string[] }) {
  if (!vs?.length) return <p className="muted">None.</p>;
  const cell = (v: Json, c: string): ReactNode => {
    if (c === 'locus') return <><span className="mono">{`${v.chrom}:${v.pos} ${clip(String(v.ref), 24)}>${clip(String(v.alt), 24)}`}</span>{' '}
      <Chip target={site(v)} name={v.rsid || v.hgvs_p || `${v.chrom}:${v.pos}`} />
      {v.rsid && <><br /><Ext href={`https://www.ncbi.nlm.nih.gov/snp/${v.rsid}`}>{v.rsid}</Ext></>}</>;
    if (c === 'clinvar') return v.clinvar ? <><Ext href={v.clinvar.url}>{v.clinvar.sig}</Ext> {'★'.repeat(v.clinvar.stars || 0)}<br />
      <small>{clip(v.clinvar.conditions || '', 90)}</small></> : <span className="muted">—</span>;
    if (c === 'confidence') return <><Confidence c={v.confidence} />{(v.flags || []).length > 0 && <><br /><small className="muted">{v.flags.join('; ')}</small></>}</>;
    if (c === 'gene') return v.gene ? <a href={`#/gene/${v.gene}?genome=${S.person}`}>{v.gene}</a> : '—';
    return str(v[c] ?? '—');
  };
  return <div className="scroll"><table><thead><tr>{cols.map(c => <th key={c}>{c.replace('_', ' ')}</th>)}</tr></thead>
    <tbody>{vs.map((v, i) => <tr key={i}>{cols.map(c => <td key={c}>{cell(v, c)}</td>)}</tr>)}</tbody></table></div>;
}

// extra: [[column heading, row => cell]]
export function CoverageTable({ cov, extra = [] }: { cov?: Json[] | Json | null; extra?: [string, (r: Json) => ReactNode][] }) {
  const rows = Array.isArray(cov) ? cov : Object.entries(cov || {}).map(([gene, c]) => ({ gene, ...c }));
  if (!rows.length) return null;
  const part = rows.filter(r => r.status ? /partial|not.assess|not_assess/i.test(r.status)
    : (r.certified_fraction ?? 1) < 0.95 || (r.paralog_fraction ?? 0) > 0.2);
  return <details><summary>Which genes could be checked ({rows.length - part.length} fully, {part.length} partly or not at all)</summary>
    <div className="scroll"><table><thead><tr><th>Gene</th><th>Coding sequence read</th><th>In duplicated region</th>{extra.map(([h]) => <th key={h}>{h}</th>)}</tr></thead><tbody>
      {rows.map((r, i) => <tr key={i}><td>{r.gene || r.symbol} <Chip target={`gene:${r.gene || r.symbol}`} name={r.gene || r.symbol} /></td><td>{pct(r.certified_fraction ?? r.coverage?.certified_fraction, 1)}</td>
        <td>{pct(r.paralog_fraction ?? r.coverage?.paralog_fraction)}</td>{extra.map(([h, f]) => <td key={h}>{f(r)}</td>)}</tr>)}
    </tbody></table></div></details>;
}

export const listItems = (xs: unknown): ReactNode[] => asList(xs).map((x, i) => <li key={i}>{str(x)}</li>);

// ------------------------------------------------------------------ loading and errors

const Failed = ({ e }: { e: Error }) => <div className="card"><h3>Something went wrong</h3><p className="muted">{e.message}</p></div>;
// s from useLoad(): Loading… until it has loaded, then children(data)
export function Loaded<T>({ s, children }: { s: Load<T>; children: (data: T) => ReactNode }) {
  if (s.error) return <Failed e={s.error} />;
  return 'data' in s ? children(s.data as T) : <p className="muted">Loading…</p>;
}
export class Boundary extends Component<{ children?: ReactNode; quiet?: boolean }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  // quiet: an extra that fails is left out, instead of the page saying that something went wrong
  render() { return !this.state.error ? this.props.children : this.props.quiet ? null : <Failed e={this.state.error} />; }
}
