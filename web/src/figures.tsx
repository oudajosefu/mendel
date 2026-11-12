// Ask AI's figures (exploratory mode): charts from Mendel's statistical tests (by: 'mendel', mendel/stats.py) or drawn
// by the AI from its look-ups (by: 'ai'). Hover or focus a mark to read its value, click a legend entry to hide a series
// (the axes rescale), open Data for every number. An answer places a figure with a {{figure N}} line (ai.tsx).
import { Fragment, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { Json } from './store.ts';
import { Badge } from './ui.tsx';
import { clip, pct, str } from './util.ts';

// a series as the charts draw it: the figure's own, with its place in f.series (its colour, and what the legend hides)
type Series = Json & { i: number; points: Json[] };
type Coord = number | string;  // where on the chart: a number, or the text toFixed() made of it
interface Margins { l: number; r: number; t: number; b: number }

const figOff = new Map<string, Set<number>>();  // figure id -> its hidden series, kept while the answer streams and the figure moves into it
const SC = (i: number) => ['var(--accent)', 'var(--c3)', 'var(--c4)', 'var(--c5)', 'var(--c6)', 'var(--c8)'][i % 6];  // --c2: highlights
const fmt = (v: number | null | undefined, percent?: boolean) => v == null || !isFinite(v) ? '—' : percent ? pct(v, 1)
  : Math.abs(v) >= 1e5 || (v && Math.abs(v) < 1e-3) ? v.toExponential(2) : String(+(+v).toPrecision(4));

function ticks(lo: number, hi: number, log?: boolean) {
  if (log && hi / lo >= 4) return [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500].filter(v => v >= lo && v <= hi);
  if (!(hi > lo)) { const d = Math.abs(lo) || 1; lo -= d / 2; hi += d / 2; }
  const raw = (hi - lo) / 5, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map(x => x * mag).find(s => s >= raw * 0.999)!;
  const out: number[] = [];
  for (let v = Math.floor(lo / step + 1e-9) * step; v <= hi + step * 0.999; v += step) out.push(+v.toPrecision(12));
  return out;
}
const lin = (lo: number, hi: number, a: number, b: number, log?: boolean) => log ? (v: number) => a + (Math.log(v) - Math.log(lo)) / (Math.log(hi) - Math.log(lo) || 1) * (b - a)
  : (v: number) => a + (v - lo) / (hi - lo || 1) * (b - a);
const extent = (vs: (number | null | undefined)[]) => { const f = vs.filter((v): v is number => v != null && isFinite(v)); return f.length ? [Math.min(...f), Math.max(...f)] : [0, 1]; };
// a mark the reader can hover or focus (focusable while the chart has few marks; Data lists every value)
const mark = (tip: string, focus: boolean) => ({ 'data-tip': tip, ...(focus ? { tabIndex: 0, 'aria-label': tip } : {}) });
const RefLine = ({ r, x1, y1, x2, y2, tx, ty, anchor }: { r: Json; x1: Coord; y1: Coord; x2: Coord; y2: Coord; tx: Coord; ty: Coord; anchor: 'start' | 'middle' | 'end' }) => <>
  <line x1={x1} y1={y1} x2={x2} y2={y2} stroke="var(--c2)" strokeWidth="1.5" strokeDasharray="5 4" />
  <text x={tx} y={ty} textAnchor={anchor} style={{ fill: 'var(--c2)', fontWeight: 600 }}>{r.label || fmt(r.value)}</text></>;
const BOLD = { fill: 'var(--text)', fontWeight: 600 };

const tickText = (v: number, yt: number[], percent?: boolean) => percent ? pct(v, yt[1] - yt[0] < 0.01 ? 1 : 0) : fmt(v);
// room on the left for the value axis' tick labels and its title
const left = (f: Json, yt: number[]) => Math.max(44, 14 + 6.8 * Math.max(...yt.map(v => tickText(v, yt, f.percent).length)) + (f.y_label ? 16 : 0));
// the value axis on the left, with light gridlines
const Axes = ({ f, yt, y, m, W, H }: { f: Json; yt: number[]; y: (v: number) => number; m: Margins; W: number; H: number }) => <>
  {yt.map((v, k) => <Fragment key={k}><line x1={m.l} x2={W - m.r} y1={y(v).toFixed(1)} y2={y(v).toFixed(1)} stroke="var(--border)" />
    <text x={m.l - 6} y={(y(v) + 4).toFixed(1)} textAnchor="end">{tickText(v, yt, f.percent)}</text></Fragment>)}
  {f.y_label && <text transform={`translate(13 ${(m.t + H - m.b) / 2}) rotate(-90)`} textAnchor="middle">{f.y_label}</text>}
  {f.x_label && <text x={(m.l + W - m.r) / 2} y={H - 6} textAnchor="middle">{f.x_label}</text>}</>;

function barChart(f: Json, series: Series[], W: number, H: number) {
  const cats = [...new Set(series.flatMap(s => s.points.map(p => p.x)))], refs: Json[] = (f.refs || []).filter((r: Json) => r.axis === 'y');
  let [lo, hi] = extent(series.flatMap(s => s.points.flatMap(p => [p.y, p.lo, p.hi])).concat(refs.map(r => r.value), [0]));
  const yt = ticks(lo, hi), m = { l: left(f, yt), r: 14, t: 16 } as Margins, band = (W - m.l - m.r) / cats.length;
  const every = Math.ceil(cats.length / 30), rot = cats.some(c => clip(String(c), 16).length * 6.8 > band * every - 6);
  m.b = (rot ? 100 : 30) + (f.x_label ? 18 : 0);
  lo = Math.min(lo, yt[0]); hi = Math.max(hi, yt.at(-1)!);
  const y = lin(lo, hi, H - m.b, m.t), bw = Math.min(44, band * 0.8 / series.length), focus = cats.length * series.length <= 80;
  const out = [<Axes key="axes" f={f} yt={yt} y={y} m={m} W={W} H={H} />];
  series.forEach((sr, j) => sr.points.forEach((p, k) => {
    const i = cats.indexOf(p.x), x = m.l + band * i + (band - bw * series.length) / 2 + bw * j, top = Math.min(y(p.y), y(0));
    const tip = `${series.length > 1 ? sr.name + ' · ' : ''}${p.x}: ${fmt(p.y, f.percent)}${p.lo != null ? ` (95% CI ${fmt(p.lo, f.percent)} to ${fmt(p.hi, f.percent)})` : ''}${p.label ? ` · ${p.label}` : ''}`;
    out.push(<rect key={`b${j}.${k}`} x={x.toFixed(1)} y={top.toFixed(1)} width={Math.max(1, bw - 2).toFixed(1)} height={Math.max(0.8, Math.abs(y(p.y) - y(0))).toFixed(1)}
      rx="2" fill={p.hl ? 'var(--c2)' : SC(sr.i)} {...(p.obs ? { stroke: 'var(--text)', strokeWidth: 1.5 } : {})} {...mark(tip, focus)} />);
    if (p.lo != null) {
      const cx = (x + bw / 2 - 1).toFixed(1);
      out.push(<path key={`e${j}.${k}`} d={`M${cx},${y(p.lo).toFixed(1)}V${y(p.hi).toFixed(1)}M${+cx - 4},${y(p.lo).toFixed(1)}h8M${+cx - 4},${y(p.hi).toFixed(1)}h8`}
        stroke="var(--text)" strokeWidth="1.3" fill="none" />);
    }
    if (p.obs) out.push(<text key={`o${j}.${k}`} x={(x + bw / 2).toFixed(1)} y={(top - 5).toFixed(1)} textAnchor="middle" style={BOLD}>observed</text>);
  }));
  out.push(<line key="zero" x1={m.l} x2={W - m.r} y1={y(0).toFixed(1)} y2={y(0).toFixed(1)} stroke="var(--faint)" />);
  cats.forEach((c, i) => {
    if (i % every) return;
    const x = (m.l + band * (i + 0.5)).toFixed(1), yy = H - m.b + 14;
    out.push(rot ? <text key={`c${i}`} transform={`translate(${x} ${yy}) rotate(-45)`} textAnchor="end">{clip(String(c), 18)}</text>
      : <text key={`c${i}`} x={x} y={yy} textAnchor="middle">{clip(String(c), 16)}</text>);
  });
  refs.forEach((r, k) => out.push(<RefLine key={`r${k}`} r={r} x1={m.l} y1={y(r.value).toFixed(1)} x2={W - m.r} y2={y(r.value).toFixed(1)} tx={W - m.r} ty={(y(r.value) - 5).toFixed(1)} anchor="end" />));
  return out;
}

function xyChart(f: Json, series: Series[], W: number, H: number) {
  const pts = series.flatMap(s => s.points.filter(p => p.y != null));
  const rx: Json[] = (f.refs || []).filter((r: Json) => r.axis === 'x'), ry: Json[] = (f.refs || []).filter((r: Json) => r.axis === 'y');
  const curve = series.some(s => s.style === 'line' || s.style === 'area');
  let [x0, x1] = extent(pts.map(p => p.x).concat(rx.map(r => r.value))), [y0, y1] = extent(pts.map(p => p.y).concat(ry.map(r => r.value), curve ? [0] : []));
  const xt = ticks(x0, x1), yt = ticks(y0, y1), m = { l: left(f, yt), r: 16, t: 22, b: 30 + (f.x_label ? 18 : 0) };
  [x0, x1, y0, y1] = [Math.min(x0, xt[0]), Math.max(x1, xt.at(-1)!), Math.min(y0, yt[0]), Math.max(y1, yt.at(-1)!)];
  const x = lin(x0, x1, m.l, W - m.r), y = lin(y0, y1, H - m.b, m.t), focus = pts.length <= 80;
  const out = [<Axes key="axes" f={f} yt={yt} y={y} m={m} W={W} H={H} />];
  xt.forEach((v, k) => out.push(<Fragment key={`x${k}`}><line x1={x(v).toFixed(1)} x2={x(v).toFixed(1)} y1={H - m.b} y2={H - m.b + 4} stroke="var(--faint)" />
    <text x={x(v).toFixed(1)} y={H - m.b + 16} textAnchor="middle">{fmt(v)}</text></Fragment>));
  out.push(<line key="axis" x1={m.l} x2={W - m.r} y1={H - m.b} y2={H - m.b} stroke="var(--faint)" />);
  series.forEach((sr, j) => {
    const col = SC(sr.i), tipOf = (p: Json) => `${series.length > 1 ? sr.name + ' · ' : ''}${p.label ? p.label + ': ' : ''}x ${fmt(p.x)}, y ${fmt(p.y)}`;
    if ((sr.style || 'points') === 'points') {
      sr.points.forEach((p, k) => { if (p.y != null) out.push(<circle key={`p${j}.${k}`} cx={x(p.x).toFixed(1)} cy={y(p.y).toFixed(1)} r="4.5" fill={col} fillOpacity=".8" stroke="var(--surface)" {...mark(tipOf(p), focus)} />); });
      return;
    }
    // a line (or a shaded area) through the points, broken where y is missing
    const runs: Json[][] = [[]];
    for (const p of sr.points) { if (p.y == null) { if (runs.at(-1)!.length) runs.push([]); } else runs.at(-1)!.push(p); }
    runs.filter(r => r.length).forEach((r, k) => {
      const d = r.map((p, n) => `${n ? 'L' : 'M'}${x(p.x).toFixed(1)},${y(p.y).toFixed(1)}`).join('');
      out.push(sr.style === 'area'
        ? <path key={`l${j}.${k}`} d={`${d}L${x(r.at(-1)!.x).toFixed(1)},${y(Math.max(y0, 0)).toFixed(1)}L${x(r[0].x).toFixed(1)},${y(Math.max(y0, 0)).toFixed(1)}Z`} fill="var(--c2)" fillOpacity=".35" stroke="none" />
        : <path key={`l${j}.${k}`} d={d} fill="none" stroke={col} strokeWidth="2.2" />);
    });
    const step = Math.max(1, Math.ceil(sr.points.length / 60));  // hover targets along the curve
    if (sr.style !== 'area') sr.points.forEach((p, k) => { if (p.y != null && !(k % step)) out.push(<circle key={`h${j}.${k}`} cx={x(p.x).toFixed(1)} cy={y(p.y).toFixed(1)} r="6" fill="transparent" {...mark(tipOf(p), false)} />); });
  });
  rx.forEach((r, k) => {
    const xx = x(r.value), right = xx > (m.l + W - m.r) / 2;
    out.push(<RefLine key={`rx${k}`} r={r} x1={xx.toFixed(1)} y1={m.t - 4} x2={xx.toFixed(1)} y2={H - m.b} tx={(xx + (right ? -6 : 6)).toFixed(1)} ty={m.t + 6} anchor={right ? 'end' : 'start'} />);
  });
  ry.forEach((r, k) => out.push(<RefLine key={`ry${k}`} r={r} x1={m.l} y1={y(r.value).toFixed(1)} x2={W - m.r} y2={y(r.value).toFixed(1)} tx={W - m.r} ty={(y(r.value) - 5).toFixed(1)} anchor="end" />));
  return out;
}

function stripChart(f: Json, series: Series[], W: number, H: number) {  // each value as a dot per group, with the group's centre (and its 95% CI)
  const refs: Json[] = (f.refs || []).filter((r: Json) => r.axis === 'y');
  let [lo, hi] = extent(series.flatMap(s => s.points.map(p => p.y).concat([s.lo, s.hi])).concat(refs.map(r => r.value)));
  const yt = ticks(lo, hi), m = { l: left(f, yt), r: 14, t: 16, b: 34 };
  lo = Math.min(lo, yt[0]); hi = Math.max(hi, yt.at(-1)!);
  const y = lin(lo, hi, H - m.b, m.t), band = (W - m.l - m.r) / series.length, focus = series.reduce((n, s) => n + s.points.length, 0) <= 80;
  const out = [<Axes key="axes" f={f} yt={yt} y={y} m={m} W={W} H={H} />];
  series.forEach((sr, j) => {
    const cx = m.l + band * (j + 0.5), col = SC(sr.i), half = Math.min(50, band * 0.35);
    sr.points.forEach((p, k) => {
      const jx = cx + (((k * 0.618034) % 1) - 0.5) * Math.min(80, band * 0.5);
      out.push(<circle key={`p${j}.${k}`} cx={jx.toFixed(1)} cy={y(p.y).toFixed(1)} r="4.5" fill={col} fillOpacity=".7" stroke="var(--surface)" {...mark(`${sr.name}: ${fmt(p.y)}`, focus)} />);
    });
    if (sr.lo != null && sr.hi != null) out.push(<path key={`ci${j}`} d={`M${cx.toFixed(1)},${y(sr.lo).toFixed(1)}V${y(sr.hi).toFixed(1)}`} stroke="var(--text)" strokeWidth="1.5" />);
    if (sr.center != null) out.push(<path key={`m${j}`} d={`M${(cx - half).toFixed(1)},${y(sr.center).toFixed(1)}H${(cx + half).toFixed(1)}`} stroke="var(--text)" strokeWidth="3"
      {...mark(`${sr.name}: ${sr.center_label || 'centre'} ${fmt(sr.center)}${sr.lo != null ? ` (95% CI ${fmt(sr.lo)} to ${fmt(sr.hi)})` : ''}`, true)} />);
    out.push(<text key={`n${j}`} x={cx.toFixed(1)} y={H - m.b + 16} textAnchor="middle">{`${clip(sr.name, 24)} (n = ${sr.points.length})`}</text>);
  });
  refs.forEach((r, k) => out.push(<RefLine key={`r${k}`} r={r} x1={m.l} y1={y(r.value).toFixed(1)} x2={W - m.r} y2={y(r.value).toFixed(1)} tx={W - m.r} ty={(y(r.value) - 5).toFixed(1)} anchor="end" />));
  return out;
}

function forestChart(f: Json, series: Series[], W: number): [ReactNode[], number] {  // one row per estimate with its 95% CI, the value axis across
  const rows: Json[] = series.flatMap(s => s.points.map(p => ({ ...p, sr: s }))), refs: Json[] = f.refs || [], log = f.log;
  const m = { l: 160, r: 18, t: refs.length ? 24 : 10, b: 40 }, H = m.t + rows.length * 24 + m.b;
  let [lo, hi] = extent(rows.flatMap(p => [p.y, p.lo, p.hi]).concat(refs.map(r => r.value)));
  if (log) [lo, hi] = [Math.max(lo, 1e-6) / 1.1, hi * 1.1];
  const xt = ticks(lo, hi, log).filter(v => !log || v > 0);
  if (!log || hi / lo < 4) { lo = Math.min(lo, xt[0]); hi = Math.max(hi, xt.at(-1)!); }
  const x = lin(lo, hi, m.l, W - m.r, log), focus = rows.length <= 80;
  const out = xt.map((v, k) => <Fragment key={`x${k}`}><line x1={x(v).toFixed(1)} x2={x(v).toFixed(1)} y1={m.t} y2={H - m.b} stroke="var(--border)" />
    <text x={x(v).toFixed(1)} y={H - m.b + 16} textAnchor="middle">{fmt(v)}</text></Fragment>);
  if (f.y_label || f.x_label) out.push(<text key="label" x={(m.l + W - m.r) / 2} y={H - 6} textAnchor="middle">{f.y_label || f.x_label}</text>);
  refs.forEach((r, k) => out.push(<RefLine key={`r${k}`} r={r} x1={x(r.value).toFixed(1)} y1={m.t - 4} x2={x(r.value).toFixed(1)} y2={H - m.b} tx={x(r.value).toFixed(1)} ty={m.t - 8} anchor="middle" />));
  rows.forEach((p, k) => {
    const cy = m.t + 12 + k * 24, col = SC(p.sr.i), tip = `${p.x}: ${fmt(p.y)}${p.lo != null ? ` (95% CI ${fmt(p.lo)} to ${fmt(p.hi)})` : ''}${p.label ? ` · ${p.label}` : ''}`;
    out.push(<text key={`t${k}`} x={m.l - 8} y={cy + 4} textAnchor="end">{clip(String(p.x), 26)}</text>);
    if (p.lo != null && p.hi != null) out.push(<line key={`ci${k}`} x1={x(Math.max(lo, p.lo)).toFixed(1)} x2={x(Math.min(hi, p.hi)).toFixed(1)} y1={cy} y2={cy} stroke={col} strokeWidth="2" />);
    out.push(<rect key={`m${k}`} x={(x(p.y) - 5).toFixed(1)} y={cy - 5} width="10" height="10" fill={col} {...mark(tip, focus)} />);
  });
  return [out, H];
}

const CHARTS: Record<string, (f: Json, series: Series[], W: number, H: number) => ReactNode> = { bar: barChart, xy: xyChart, strip: stripChart };
export function Figure({ f, id }: { f: Json; id: string }) {
  const [off, setOff] = useState<Set<number>>(() => figOff.get(id) || new Set());
  const toggle = (i: number) => { const o = new Set(off); if (!o.delete(i)) o.add(i); figOff.set(id, o); setOff(o); };
  const series: Series[] = f.series.map((s: Json, i: number) => ({ ...s, i })).filter((s: Series) => !off.has(s.i)), W = 520;
  let svg: ReactNode = null, H = 270;
  if (series.length && f.kind === 'forest') [svg, H] = forestChart(f, series, W);
  else if (series.length) svg = (CHARTS[f.kind] || (() => null))(f, series, W, H);
  const hl = f.series.some((s: Json) => s.points.some((p: Json) => p.hl)) || f.series.some((s: Json) => s.style === 'area');
  const cols = f.kind === 'strip' ? ['Group', 'Value'] : f.kind === 'forest' ? ['Row', 'Estimate'] : [f.kind === 'bar' ? 'Category' : f.x_label || 'x', f.y_label || 'y'];
  const many = f.series.length > 1, ci = f.series.some((s: Json) => s.points.some((p: Json) => p.lo != null) || s.lo != null), notes = f.series.some((s: Json) => s.points.some((p: Json) => p.label));
  const rows: ReactNode[][] = f.series.filter((s: Json) => s.style !== 'area').flatMap((s: Json) => [
    ...s.points.filter((p: Json) => p.y != null).map((p: Json) => [many ? s.name : '', f.kind === 'strip' ? s.name : p.x, fmt(p.y, f.percent), p.lo != null ? `${fmt(p.lo, f.percent)} to ${fmt(p.hi, f.percent)}` : '', p.label || '']),
    ...(f.kind === 'strip' && s.center != null ? [['', `${s.name}: ${s.center_label || 'centre'}`, fmt(s.center), s.lo != null ? `${fmt(s.lo)} to ${fmt(s.hi)}` : '', '']] : [])]);
  return <figure className="fig" id={id}>
    <figcaption><b>Figure {f.n}.</b> {f.title} <Badge kind={f.by === 'mendel' ? 'good' : 'info'}>{f.by === 'mendel' ? 'computed by Mendel' : 'drawn by the AI from its look-ups'}</Badge></figcaption>
    {f.hypothesis && <p className="fig-h">Hypothesis tested: {f.hypothesis}</p>}
    {series.length ? <div className="svgwrap"><svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label={f.title}>{svg}</svg></div>
      : <p className="muted small">Every series is hidden: choose one below to show it.</p>}
    {(many || (hl && f.hl_label)) && <div className="legend fig-keys">
      {many && f.series.map((s: Json, i: number) => <button key={i} type="button" aria-pressed={!off.has(i)} title="Show or hide this series" onClick={() => toggle(i)}>
        <i style={s.style === 'area' ? { background: 'var(--c2)', opacity: 0.5 } : { background: SC(i) }} />{s.name}</button>)}
      {hl && f.hl_label && <span><i style={{ background: 'var(--c2)' }} />{f.hl_label}</span>}</div>}
    {f.caption && <p className="muted small">{f.caption}</p>}
    <details className="fig-data"><summary>Data</summary><div className="scroll"><table>
      <thead><tr>{many && <th>Series</th>}<th>{cols[0]}</th><th>{cols[1]}</th>{ci && <th>95% CI</th>}{notes && <th>Note</th>}</tr></thead>
      <tbody>{rows.map((r, k) => <tr key={k}>{many && <td>{r[0]}</td>}<td>{str(r[1])}</td><td>{r[2]}</td>{ci && <td>{r[3]}</td>}{notes && <td>{r[4]}</td>}</tr>)}</tbody>
    </table></div></details></figure>;
}

// one tooltip for every chart mark ([data-tip]), on hover and on keyboard focus
export function Tip() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const tip = ref.current!, hide = () => { tip.hidden = true; };
    const show = (el: HTMLElement | SVGElement, x: number, y: number) => {
      tip.textContent = el.dataset.tip!;
      tip.hidden = false;
      const r = tip.getBoundingClientRect();
      tip.style.left = `${Math.max(8, Math.min(x + 12, innerWidth - r.width - 8))}px`;
      tip.style.top = `${y - r.height - 12 < 8 ? y + 18 : y - r.height - 12}px`;
    };
    const move = (e: PointerEvent) => { const el = (e.target as Element).closest?.<HTMLElement | SVGElement>('[data-tip]'); if (el) show(el, e.clientX, e.clientY); else hide(); };
    const focus = (e: FocusEvent) => { const el = (e.target as Element).closest?.<HTMLElement | SVGElement>('[data-tip]'); if (el) { const r = el.getBoundingClientRect(); show(el, r.left + r.width / 2, r.top); } else hide(); };
    document.addEventListener('pointermove', move);
    document.addEventListener('focusin', focus);
    document.addEventListener('focusout', hide);
    addEventListener('scroll', hide, { passive: true });
    return () => {
      document.removeEventListener('pointermove', move);
      document.removeEventListener('focusin', focus);
      document.removeEventListener('focusout', hide);
      removeEventListener('scroll', hide);
    };
  }, []);
  return <div className="tip" ref={ref} hidden />;
}
