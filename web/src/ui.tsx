// Building blocks the pages share: badges, consent gates, variant tables, the 100-icon risk array, and the glossary's
// marks and card. A variant or gene they list carries a small button (Chip) that opens it in the chromosome view.
import { Component, Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Chip, site } from './chromosomes.tsx';
import { TERMS, termsIn, wikiUrl } from './glossary.ts';
import { S, consented, grant, revoke, viewingName } from './store.ts';
import type { Json, Load } from './store.ts';
import { asList, cap, clip, pct, str } from './util.ts';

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

// ------------------------------------------------------------------ the glossary on the page

// The words come from Mendel's pages and from the server's results alike, so the marks are added after React has drawn
// the page, outside React: a text node React drew is cut short before its first term, and the marks and the rest of its
// text follow it. React only ever writes, moves or removes its own nodes, so when it changes or removes one of them, the
// MutationObserver takes the marks away again (before the page is painted) and marks the new text.

// each mark's first mention counts within the innermost of these; marks go only inside main and the Access menu
const SCOPE = '.card, .callout, details, .md, figure, main, #access';
// never inside controls, code, drawings, the page title, an AI explanation or a mark
const SKIP = 'a, button, label, summary, select, option, textarea, input, code, pre, kbd, svg, h1, .mono, .gl, [data-no-gloss]';
const split = new Map<Text, ChildNode[]>();  // a text node React drew, cut short before its first mark -> what follows it
const whole = new WeakMap<Text, string>();  // that node's text as React drew it
let mo: MutationObserver | null = null;

function restore(t: Text, keep = false): void {  // keep: React has just written the node's new text
  for (const n of split.get(t)!) n.remove();
  if (!keep) t.data = whole.get(t)!;
  split.delete(t);
}

function wrap(t: Text, hits: [number, number, number][]): void {
  const s = t.data, after: ChildNode[] = [];
  hits.forEach(([at, n, k], i) => {
    const b = document.createElement('button');
    Object.assign(b, { type: 'button', className: 'gl', textContent: s.slice(at, at + n) });
    b.dataset.glK = String(k);
    after.push(b, new Text(s.slice(at + n, hits[i + 1]?.[0] ?? s.length)));
  });
  whole.set(t, s);
  t.data = s.slice(0, hits[0][0]);
  t.after(...after);
  split.set(t, after);
}

// mark the first mention of each term in a scope and in the scopes inside it, afresh
function mark(scope: Element): void {
  for (const [t] of split) if (!t.isConnected) split.delete(t); else if (scope.contains(t)) restore(t);
  const seen = new Map<Element, Set<number>>(), seenIn = (n: Node) => {
    const sc = n.parentElement!.closest(SCOPE)!;
    if (!seen.has(sc)) seen.set(sc, new Set());
    return seen.get(sc)!;
  };
  for (const el of scope.querySelectorAll('.gl')) {  // what an AI answer explains itself counts as explained
    const s = seenIn(el);
    for (const [, , k] of termsIn(el.textContent || '')) s.add(k);
  }
  const walk = document.createTreeWalker(scope, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, { acceptNode: n => n.nodeType === Node.TEXT_NODE
    ? NodeFilter.FILTER_ACCEPT : (n as Element).matches(SKIP) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_SKIP });
  const todo: [Text, [number, number, number][]][] = [];
  for (let t: Node | null; (t = walk.nextNode());) {
    const s = seenIn(t), hits = termsIn((t as Text).data).filter(([, , k]) => !s.has(k) && s.add(k));
    if (hits.length) todo.push([t as Text, hits]);
  }
  for (const [t, hits] of todo) wrap(t, hits);  // after the walk, which the new nodes would otherwise join
}

// one Tab stop per term on the page and in the Access menu, its first mark: a page of many cards would otherwise have
// hundreds (pointing at or tapping any mark still shows its card)
function tabStops(): void {
  for (const root of document.querySelectorAll('main, #access')) {
    const seen = new Set<string>();
    for (const b of root.querySelectorAll<HTMLElement>('.gl[data-gl-k]')) {
      b.tabIndex = seen.has(b.dataset.glK!) ? -1 : 0;
      seen.add(b.dataset.glK!);
    }
  }
}

// marks on (the simple view) or off (the Advanced view)
export function glossary(on: boolean): void {
  mo ||= new MutationObserver(recs => {
    const scopes = new Set<Element>();
    for (const r of recs) {
      if (r.type === 'characterData' && split.has(r.target as Text)) restore(r.target as Text, true);
      for (const n of r.removedNodes) if (split.has(n as Text)) restore(n as Text);
      const sc = (r.target instanceof Element ? r.target : r.target.parentElement)?.closest(SCOPE);
      if (sc?.closest('main, #access') && !sc.closest(SKIP)) scopes.add(sc);  // not a card that is a link
    }
    for (const sc of scopes) if (![...scopes].some(o => o !== sc && o.contains(sc))) mark(sc);  // the outermost do the rest
    if (scopes.size) tabStops();
    mo!.takeRecords();  // the marks' own changes
  });
  if (on) {
    mo.observe(document.body, { childList: true, characterData: true, subtree: true });
    for (const root of document.querySelectorAll('main, #access')) mark(root);
    tabStops();
  } else {
    mo.disconnect();
    for (const [t] of split) restore(t);
  }
  mo.takeRecords();
}

// What a mark explains: a glossary term in general (data-gl-k), or a number or term of an Ask AI answer where it stands
// (data-gl), with the Wikipedia article the AI named (data-gl-wiki) or else the glossary's for a term in it.
function explained(el: HTMLElement): { text: string; ai: boolean; wiki: [title: string, url: string] | null } {
  const ai = el.dataset.glK == null, k = ai ? termsIn(el.textContent || '')[0]?.[2] : +el.dataset.glK!, w = el.dataset.glWiki;
  const wiki: [string, string] | null = w ? [w, `https://en.wikipedia.org/wiki/Special:Search?search=${encodeURIComponent(w)}&go=Go`]
    : k == null ? null : [TERMS[k][2].split('#')[0], wikiUrl(TERMS[k][2])];
  return { text: ai ? el.dataset.gl || '' : TERMS[k!][1], ai, wiki };
}

// The card a mark (.gl, glossary.ts) shows: on hover, on keyboard focus, or kept open by a click or tap until a click
// elsewhere. Opened from the keyboard, it takes the focus to its Wikipedia link; Tab from there goes on from the mark,
// and Esc closes it.
export function GlossCard() {
  const card = useRef<HTMLDivElement>(null), [el, setEl] = useState<HTMLElement | null>(null);
  useEffect(() => {
    const c = card.current!;
    let cur: HTMLElement | null = null, kept = false, quiet = false, timer = 0;
    const show = (t: HTMLElement) => {
      clearTimeout(timer);
      if (t === cur) return;
      cur?.removeAttribute('aria-describedby');
      t.setAttribute('aria-describedby', 'gl-card');
      cur = t; kept = false; setEl(t);
    };
    const hide = () => { clearTimeout(timer); cur?.removeAttribute('aria-describedby'); cur = null; kept = false; setEl(null); };
    const after = (ms: number, f: () => void) => { clearTimeout(timer); timer = setTimeout(f, ms); };
    const markOf = (e: Event) => (e.target as Element).closest?.<HTMLElement>('.gl') || null;
    const inCard = (n: EventTarget | null) => n instanceof Node && c.contains(n);
    const over = (e: PointerEvent) => {
      if (e.pointerType === 'touch') return;  // a tap is a click
      const t = markOf(e);
      if (t) after(cur ? 0 : 150, () => show(t));
      else if (inCard(e.target)) clearTimeout(timer);
      else if (cur && !kept) after(250, hide);
    };
    const focus = (e: FocusEvent) => { const t = markOf(e); if (t && !quiet) show(t); else if (cur && !kept && !inCard(e.target)) hide(); };
    const down = (e: PointerEvent) => { if (cur && kept && !markOf(e) && !inCard(e.target)) hide(); };
    const click = (e: MouseEvent) => {
      const t = markOf(e);
      if (!t) return;
      if (t === cur && kept && e.detail) return hide();  // a second click closes it
      show(t);
      kept = true;
      if (!e.detail) setTimeout(() => c.querySelector('a')?.focus());  // from the keyboard: on to its link
    };
    const key = (e: KeyboardEvent) => {
      const t = cur, back = inCard(document.activeElement);
      if (!t || (e.key !== 'Escape' && !(e.key === 'Tab' && back))) return;
      hide();
      if (!back) return;
      quiet = true; t.focus(); quiet = false;  // Tab goes on from the mark; Shift+Tab stops on it
      if (e.key !== 'Tab' || e.shiftKey) e.preventDefault();
    };
    const scroll = (e: Event) => { if (cur && !inCard(document.activeElement) && (e.target === document || (e.target as Node).contains?.(cur))) hide(); };
    const on: [string, EventListener][] = [['pointerover', over as EventListener], ['focusin', focus as EventListener], ['pointerdown', down as EventListener],
      ['click', click as EventListener], ['keydown', key as EventListener]];
    for (const [k, f] of on) document.addEventListener(k, f);
    document.addEventListener('scroll', scroll, { capture: true, passive: true });
    return () => {
      for (const [k, f] of on) document.removeEventListener(k, f);
      document.removeEventListener('scroll', scroll, { capture: true });
      clearTimeout(timer);
    };
  }, []);
  useLayoutEffect(() => {  // in the top layer (over the Access menu too), under the mark or else above it
    const c = card.current!, open = c.matches(':popover-open');
    if (!el) { if (open) c.hidePopover(); return; }
    if (!open) c.showPopover();
    const r = el.getClientRects()[0] || el.getBoundingClientRect(), w = c.offsetWidth, h = c.offsetHeight;
    c.style.left = `${Math.max(8, Math.min(r.left, innerWidth - w - 8))}px`;
    c.style.top = `${r.bottom + 6 + h > innerHeight - 8 ? Math.max(8, r.top - h - 6) : r.bottom + 6}px`;
  }, [el]);
  const x = el && explained(el), name = el?.textContent || '';
  return <div ref={card} id="gl-card" className="gl-card" popover="manual" role="tooltip">
    {x && <><b>{name === name.toLowerCase() ? cap(name) : name}</b>{x.ai && <span className="muted"> · in this answer</span>}<p>{x.text}</p>
      {x.wiki && <a href={x.wiki[1]} target="_blank" rel="noopener">Wikipedia: {x.wiki[0]} ↗</a>}</>}</div>;
}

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
