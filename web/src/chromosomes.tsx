// The chromosome view's shared parts (mendel/chromosomes.py serves it): the bands, where a gene or variant is, the drawing
// of a chromosome and of the whole karyogram, the small button that opens a place in the quick look, and the map of the
// places an Ask AI answer names. The viewer that zooms from a chromosome down to its DNA letters is in viewer.tsx.
import { Fragment, useEffect, useId, useState } from 'react';
import type { CSSProperties, DetailsHTMLAttributes, Key, ReactNode, SVGProps } from 'react';
import { candidates, targetOf, whereOf } from './places.ts';
import type { Locus } from './places.ts';
import { api, emit, nameOf, store } from './store.ts';
import type { Json } from './store.ts';

export const LETTERS = 12000, DETAIL = 400000, KNOWN = 3000000;  // how much a window carries, as in mendel/chromosomes.py
export const MODULE: Record<string, [label: string, colour: string, page: string]> = {  // where a mark comes from: [label, colour, page]
  health: ['Health findings', 'var(--bad)', 'health'], carrier: ['Carrier status', 'var(--c3)', 'carrier'],
  pgx: ['Medications', 'var(--c8)', 'pgx'], traits: ['Traits', 'var(--c5)', 'traits'],
  roh: ['Homozygosity', 'var(--c7)', 'roh'], haplogroups: ['Lineages', 'var(--c6)', 'haplogroups'],
};
export const CHROMS = [...Array(22).keys()].map(i => String(i + 1)).concat(['X', 'Y', 'MT']);

export const n0 = (x: number): string => Math.round(x).toLocaleString('en-US');
export const sizeOf = (n: number): string => n < 1000 ? `${n0(n)} bp` : n < 1e6 ? `${+(n / 1e3).toFixed(n < 1e4 ? 2 : 1)} kb` : `${+(n / 1e6).toFixed(n < 1e7 ? 2 : 1)} Mb`;
export const letters = (n: number): string => n >= 1e6 ? `${(n / 1e6).toFixed(n < 1e7 ? 1 : 0)} million letters` : `${n0(n)} letters`;
export const clamp = (x: number, a: number, b: number): number => Math.max(a, Math.min(b, x));
// a mark the reader can hover or focus to read about (the page's one tooltip, Tip in figures.tsx)
export const tipProps = (tip: string | null | undefined, focus?: boolean): { 'data-tip'?: string; tabIndex?: number; 'aria-label'?: string } => tip ? { 'data-tip': tip, ...(focus ? { tabIndex: 0, 'aria-label': tip } : {}) } : {};

let ideo: Promise<Record<string, Json>> | null = null, bands: Record<string, Json> | null = null;  // the ideogram: asked for once (ideo), kept once it is here (bands)
export const chromosomes = (): Promise<Record<string, Json>> => ideo ||= api('/chromosomes').then(r => (bands = Object.fromEntries(r.chromosomes.map((c: Json) => [c.name, c]))), e => { ideo = null; throw e; });
export function useChromosomes(): Record<string, Json> | null {
  const [cs, set] = useState(bands);
  useEffect(() => { let live = true; if (!cs) chromosomes().then(x => live && set(x), () => {}); return () => { live = false; }; }, [cs]);
  return cs;
}
const located = new Map<string, Promise<Json>>();  // target -> place (the knowledge base does not change while the page is open)
export function locate(q: string, gid?: string): Promise<Json> {
  const k = `${q}|${/^rs\d+$/i.test(q) ? gid || '' : ''}`;
  if (!located.has(k)) located.set(k, api(`/chromosomes/locate?q=${encodeURIComponent(q)}${gid ? `&genome=${encodeURIComponent(gid)}` : ''}`).catch(e => { located.delete(k); throw e; }));
  return located.get(k)!;
}
// the opt-ins a person's chromosomes are drawn with (the server hides what the others cover)
export const unlocked = (gid: string): string[] => ['health', 'apoe', 'roh'].filter(k => store.get(`consent:${gid}:${k}`) === '1')
  .concat(store.get('consent:all:family') === '1' ? ['family'] : []);

// ------------------------------------------------------------------ drawing a chromosome

// One chromosome (or the stretch `range` of it) as a banded bar along x, or along y when vertical. Its two arms are
// rounded bars that meet at the centromere, which gives the pinched waist; the two centromere bands are drawn as wedges
// pointing at each other. Variable and stalk bands are hatched as well as tinted, so they do not rest on colour alone.
export function Bar({ c, at, across, len, thick, vertical, cls = '', range }: { c: Json; at: number; across: number; len: number; thick: number; vertical?: boolean; cls?: string; range?: [number, number] }) {
  const id = useId(), k = len / c.length, r = thick / 2;
  const [lo, hi] = range || [0, c.length], cen = c.centromere ? (c.centromere[0] + c.centromere[1]) / 2 : null;
  const arms = (cen == null || cen <= lo || cen >= hi ? [[lo, hi]] : [[lo, cen], [cen, hi]]).map(([a, b]) => [a * k, b * k]);
  const rect = (a: number, b: number, key: Key, more?: SVGProps<SVGRectElement>) => vertical ? <rect key={key} x={across} y={(at + a).toFixed(2)} width={thick} height={Math.max(0.3, b - a).toFixed(2)} {...more} />
    : <rect key={key} x={(at + a).toFixed(2)} y={across} width={Math.max(0.3, b - a).toFixed(2)} height={thick} {...more} />;
  const round = ([a, b]: number[], key: Key, more?: SVGProps<SVGRectElement>) => rect(a, b, key, { rx: Math.min(r, (b - a) / 2).toFixed(2), ...more });
  return <>
    <clipPath id={id}>{arms.map((x, i) => round(x, i))}</clipPath>
    <g clipPath={`url(#${id})`} className={`cv-bands ${cls}`}>
      {rect(lo * k, hi * k, 'bg', { className: 'cv-gneg' })}
      {c.bands.map(([a, b, name, stain]: [number, number, string, string], i: number) => {
        if (stain === 'gneg' || b < lo || a > hi) return null;
        if (stain !== 'acen') return <Fragment key={i}>{rect((a - 1) * k, b * k, 'b', { className: `cv-${stain}` })}
          {(stain === 'gvar' || stain === 'stalk') && rect((a - 1) * k, b * k, 'h', { fill: 'url(#cv-hatch)' })}</Fragment>;
        const x0 = at + (a - 1) * k, x1 = at + b * k, m = across + r;  // a wedge from the arm's full width down to the middle of the centromere
        const pts = name.startsWith('p') ? [[x0, across], [x1, m], [x0, across + thick]] : [[x1, across], [x0, m], [x1, across + thick]];
        return <polygon key={i} className="cv-acen" points={pts.map(([x, y]) => vertical ? `${y.toFixed(1)},${x.toFixed(1)}` : `${x.toFixed(1)},${y.toFixed(1)}`).join(' ')} />;
      })}
    </g>
    {arms.map((x, i) => round(x, `o${i}`, { className: 'cv-outline' }))}
  </>;
}
// the hatching of variable and stalk bands: one pattern for the page (drawn once, by QuickLook)
export const Hatch = () => <svg width="0" height="0" style={{ position: 'absolute' }} aria-hidden="true"><defs>
  <pattern id="cv-hatch" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="4" className="cv-hatch-line" /></pattern></defs></svg>;

const middle = (c: Json): number => c.centromere ? (c.centromere[0] + c.centromere[1]) / 2 : 0;
const ROWS = [CHROMS.slice(0, 12), CHROMS.slice(12)];

// what the karyogram marks: a pin beside a chromosome, and a shaded stretch of one (target: what a click opens, see Chip)
export interface Pin { chrom: string; start: number; end: number; label?: string; tip?: string; color?: string; target: string; big?: boolean }
export interface Span { chrom: string; start: number; end: number; tip?: string; target: string }

// The karyogram: every chromosome, drawn as many times as this person has it (copies; none given: once), the
// centromeres of a row on one line. pins: [{chrom, start, end, label, tip, color, target, big}] beside the chromosome;
// spans: shaded stretches (both copies identical). Chromosomes, pins and spans open on a click: in the quick look, or as
// a page when nav is set.
export function Karyogram({ cs, copies, pins = [], spans = [], compact, nav, genome, label }: {
  cs: Record<string, Json>; copies?: Record<string, number | null>; pins?: Pin[]; spans?: Span[]; compact?: boolean; nav?: boolean; genome?: string; label?: string;
}) {
  const col = compact ? 40 : 62, thick = compact ? 6 : 9, gap = compact ? 3 : 4, scale = (compact ? 104 : 210) / 249e6, W = 13 * col + 8;
  const to = { 'data-cv-g': genome || undefined, 'data-cv-nav': nav ? 1 : undefined };
  const out: ReactNode[] = [];
  let y0 = 6;
  for (const row of ROWS) {
    const up = Math.max(...row.map(n => middle(cs[n]) * scale)), down = Math.max(...row.map(n => (cs[n].length - middle(cs[n])) * scale));
    row.forEach((name, i) => {
      const c = cs[name], n = copies ? copies[name] : 1, shown = name === 'MT' || n == null ? 1 : Math.max(1, n);
      const cx = 4 + col * i + col / 2 - (compact ? 5 : 8), top = y0 + up - middle(c) * scale, len = Math.max(4, c.length * scale);
      const w = shown * thick + (shown - 1) * gap, x = cx - w / 2, title = name === 'MT' ? 'Mitochondrial DNA' : `Chromosome ${name}`;
      const mine = pins.filter(p => p.chrom === name), stack: [number, number][] = [];
      out.push(<g key={name} className={`cv-chr${n === 0 ? ' cv-none' : ''}`}>
        <g data-cv={name} data-cv-label={title} {...to} role="link" tabIndex={0} aria-label={`${title}${n === 0 ? ' (not in this genome)' : ''}: open it`} className="cv-chr-hit">
          <rect x={cx - col / 2 + 6} y={y0} width={col - 14} height={(up + down + 18).toFixed(1)} fill="transparent" />
          {name === 'MT' ? <circle cx={cx} cy={y0 + up - 8} r="6.5" className="cv-mt"><title>Mitochondrial DNA: a small loop of 16,569 letters, not drawn to scale</title></circle>
            : Array.from({ length: shown }, (_, k) => <Bar key={k} c={c} at={top} across={x + k * (thick + gap)} len={len} thick={thick} vertical cls={n === 0 ? 'cv-absent' : ''} />)}
          <text x={cx} y={(y0 + up + down + 14).toFixed(1)} textAnchor="middle" className="cv-chr-name">{name}</text></g>
        {spans.filter(p => p.chrom === name).map((p, k) => <rect key={`s${k}`} className="cv-roh" x={x - 1.5} y={(top + p.start * scale).toFixed(1)} width={w + 3}
          height={Math.max(1.5, (p.end - p.start) * scale).toFixed(1)} {...tipProps(p.tip)} data-cv={p.target} {...to} />)}
        {mine.map((p, k) => {  // pins step sideways where they would sit on top of one another
          const py = name === 'MT' ? y0 + up - 8 : top + (p.start + p.end) / 2 * scale;
          let lane = 0;
          while (stack.some(([yy, l]) => l === lane && Math.abs(yy - py) < 7)) lane++;
          stack.push([py, lane]);
          const px = x + w + 5 + lane * 7.5;
          return <Fragment key={`p${k}`}><line className="cv-pin-stem" x1={x + w} x2={px} y1={py.toFixed(1)} y2={py.toFixed(1)} />
            <circle className="cv-pin" cx={px.toFixed(1)} cy={py.toFixed(1)} r={p.big ? 4.2 : 3.2} style={{ fill: p.color }} {...tipProps(p.tip, mine.length <= 12)} role="button"
              data-cv={p.target} data-cv-label={p.label || ''} {...to} /></Fragment>;
        })}</g>);
    });
    y0 += up + down + 26;
  }
  return <div className="svgwrap"><svg className={`cv-karyo${compact ? ' compact' : ''}`} viewBox={`0 0 ${W} ${y0.toFixed(0)}`} width="100%" role="group" aria-label={label || 'The chromosomes'}>{out}</svg></div>;
}

// ------------------------------------------------------------------ a button that opens the viewer

export const Icon = () => <svg className="cv-ico" viewBox="0 0 12 14" aria-hidden="true">
  <path d="M3.2 1.2c1.9 0 1.9 5.8 0 5.8s-1.9 5.8 0 5.8M8.8 1.2c-1.9 0-1.9 5.8 0 5.8s1.9 5.8 0 5.8" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" /></svg>;

// target: 'gene:CFTR' | 'rs123' | '7:117559590' | '7:117559590-117559593' | '7q31.2' | '7'. A click opens it in the quick
// look (QuickLook in viewer.tsx answers every [data-cv] on the page), for `genome` or else the person on screen. name:
// what it is called in the viewer; dot: a colour for a leading dot instead of the icon.
export function Chip({ target, label, genome, name, tip, plain, dot }: { target?: string | null; label?: string; genome?: string | null; name?: string; tip?: string; plain?: boolean; dot?: string }) {
  if (!target) return null;
  const t = tip || `See ${name || label || target} on its chromosome, down to the DNA letters`;
  return <button type="button" className={`cv-chip${plain ? ' plain' : ''}${dot ? ' dot' : ''}`} style={dot ? { '--dot': dot } as CSSProperties : undefined} data-cv={target} data-cv-g={genome || undefined}
    data-cv-label={name || label || ''} title={t} aria-label={label ? undefined : t}>{!dot && !plain && <Icon />}{label && <span>{label}</span>}</button>;
}
// where a variant from any result is, as a target
export const site = (v: Json | null | undefined): string => v && v.chrom && v.pos ? `${v.chrom}:${v.pos}${v.ref && v.ref.length > 1 ? `-${+v.pos + v.ref.length - 1}` : ''}` : '';

// what the quick look shows: {target, genome, label, n} (n: a new look each time), or null while it is closed
export interface Look { target: string; genome?: string; label?: string; n: number }
export const quick: { now: Look | null; n: number } = { now: null, n: 0 };
export function openChromosome(target: string, o: { genome?: string; label?: string } = {}): void { quick.now = { target, genome: o.genome, label: o.label, n: ++quick.n }; emit('cv'); }
export function closeChromosome(): void { quick.now = null; emit('cv'); }

// ------------------------------------------------------------------ Ask AI: where an answer's genes and variants are

// The places an answer names, as a small map of the chromosomes with a button for each. said: the labels its text links
// (linkAnswer in places.ts), so the map and the links always agree; who: whose genome a place opens for.
export function AnswerMap({ loci, said, who, ...details }: { loci?: Locus[] | null; said: Set<string>; who: string } & DetailsHTMLAttributes<HTMLDetailsElement>) {
  const cs = useChromosomes(), seen = new Set<string>();
  const list = (loci || []).filter(l => said.has(l.label) && !seen.has(l.label) && seen.add(l.label)).sort((a, b) => CHROMS.indexOf(a.chrom) - CHROMS.indexOf(b.chrom) || a.start - b.start);
  if (!list.length || !cs) return null;
  const by: Record<string, Locus[]> = {}, colour = (l: Locus): string => l.kind === 'gene' ? 'var(--accent)' : 'var(--c2)';
  for (const l of list) (by[l.chrom] ||= []).push(l);
  const n = Object.keys(by).length;
  return <details className="cv-amap" {...details}>
    <summary><Icon /> Where this is in the genome <span className="muted">· {list.length} place{list.length === 1 ? '' : 's'} on {n} chromosome{n === 1 ? '' : 's'}</span></summary>
    <Karyogram cs={cs} compact genome={who} label="Where the genes and variants in this answer are"
      pins={list.map(l => ({ chrom: l.chrom, start: l.start, end: l.end, label: l.label, big: true, color: colour(l), tip: whereOf(l), target: targetOf(l) }))} />
    <div className="legend"><span><i style={{ background: 'var(--accent)' }} />gene</span><span><i style={{ background: 'var(--c2)' }} />variant</span></div>
    <div className="cv-where-list">{Object.entries(by).map(([c, ls]) => <div className="cv-wl" key={c}><span className="cv-wl-c">{c === 'MT' ? 'MT' : `Chr ${c}`}</span>
      <div>{ls.map(l => <Chip key={l.label} target={targetOf(l)} label={l.label} genome={who} tip={`${whereOf(l)}. Open it, down to the DNA letters`} />)}</div></div>)}</div>
    <p className="muted small">Click a place to see it on its chromosome, with {who ? nameOf(who) : 'this person'}’s own DNA letters there.</p></details>;
}

// The names an answer (a turn of ai.tsx) adds beyond what the AI looked up, placed by the knowledge base and added to its
// places: true when any were found.
export async function resolvePlaces(t: { answer?: string | null; loci?: Locus[] | null }): Promise<boolean> {
  const names = candidates(t.answer, t.loci);
  if (!names.length) return false;
  try {
    const found = Object.entries<Json>((await api(`/chromosomes/locate?q=${encodeURIComponent(names.join(',') + ',')}`)).items).filter(([, p]) => p.kind === 'gene' || p.kind === 'variant');
    t.loci = [...(t.loci || []), ...found.map(([k, p]) => ({ label: p.kind === 'gene' ? p.label : k, kind: p.kind, chrom: p.chrom, start: p.start, end: p.end, band: p.band }))];
    return found.length > 0;
  } catch { return false; }  // the map is an extra: the answer stands without it
}
