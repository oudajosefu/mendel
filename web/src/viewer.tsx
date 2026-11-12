// The chromosome viewer: one person's chromosome from end to end down to its DNA letters, with the genes, the person's
// own variants on each copy, how well each part was read and what ClinVar and the GWAS Catalog record there. It is the
// Chromosomes page for one chromosome (pages/chromosomes.tsx) and the quick look that opens over any page from a gene or
// variant (QuickLook, a dialog). viewer-detail.tsx holds what it says in words.
import { Fragment, memo, useEffect, useId, useReducer, useRef, useState } from 'react';
import type { FormEventHandler, KeyboardEventHandler, MouseEventHandler, PointerEvent, PointerEventHandler, ReactNode, RefObject } from 'react';
import { Bar, DETAIL, Hatch, KNOWN, LETTERS, MODULE, chromosomes, clamp, closeChromosome, letters, locate, n0, openChromosome, quick, sizeOf, tipProps, unlocked } from './chromosomes.tsx';
import { Tip } from './figures.tsx';
import { S, api, nameOf, person, readyGenomes, reload, setAdvanced, store, toast, useApp } from './store.ts';
import type { Json } from './store.ts';
import { clip } from './util.ts';
import { Detail, GateNotice, Help, IMPACT, LettersPanel, More, SIZES, copyNames, keyOf, variantTip } from './viewer-detail.tsx';

const LIMIT = [LETTERS, DETAIL, KNOWN, Infinity], MIN_SPAN = 40;
const level = (span: number) => LIMIT.findIndex(l => span <= l);
// the named depths: the whole chromosome, a neighbourhood, one gene, the letters
const LEVELS: [plain: string, short: string, span: number][] = [['Whole chromosome', 'Chromosome', Infinity], ['Neighbourhood', '2 Mb', 2e6], ['Gene', '50 kb', 5e4], ['DNA letters', 'Bases', 100]];
const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
// the next frame, or 150 ms on if the browser gives none (a page in the background gets no animation frames)
const frame = (fn: (t: number) => void) => { let ran = false; const run = () => { if (!ran) { ran = true; fn(performance.now()); } }; requestAnimationFrame(run); setTimeout(run, 150); };

// what the viewer has selected, to say what it is (Detail in viewer-detail.tsx): a gene, a variant, a mark of a result,
// a ClinVar record (known), a GWAS association, a structural call (sv), a place it was asked to show (hl) or a position
export interface Sel { kind: 'gene' | 'variant' | 'mark' | 'known' | 'gwas' | 'sv' | 'hl' | 'pos'; obj: Json }
// a place the viewer was asked to show, marked in its tracks (temp: one that goTo found, replaced by the next)
interface Highlight { chrom: string; start: number; end: number; label: string; gene?: string; tip?: string; temp?: boolean }
// what a mark in the tracks stands for, by the letter of its data-s (pick)
const KIND: Record<string, Sel['kind']> = { g: 'gene', v: 'variant', m: 'mark', c: 'known', w: 'gwas', s: 'sv', h: 'hl' };
// what controller() keeps. View: that and what moves it, as the parts that draw a viewer get it (viewer-detail.tsx)
interface ViewState {
  gid: string; host: 'page' | 'dialog'; chrom: string | null; cs: Json | null; start: number; end: number; len: number; W: number;
  data: Json | null; info: Json | null; marks: Json[] | null; sel: Sel | null; copy: number | null; tid: number; twin: boolean;
  seq: { a: number; b: number; target?: Json | null } | null; lets: Json | null; hl: Highlight[]; size: number; flip: boolean;
  gate: string | null; status: string; busy: boolean; geneInfo: { sym: string; r: Json } | null; rev: number; dead: boolean;
}
export type View = ReturnType<typeof controller>;

// One viewer's state and what moves it. Like the store, it lives outside React: a drag or a glide changes the view many
// times a second, and paint() draws it. draw(true) is a light draw, of the parts that follow the view; the words and the
// letters (drawn when v.rev changes) catch up once it rests.
function controller(gid: string, host: 'page' | 'dialog', paint: () => void) {
  const v: ViewState = { gid, host, chrom: null, cs: null, start: 1, end: 1, len: 1, W: 900, data: null, info: null, marks: null, sel: null, copy: null, tid: 0, twin: false,
    seq: null, lets: null, hl: [], size: SIZES.includes(Number(store.get('cv:letters'))) ? Number(store.get('cv:letters')) : 120, flip: false, gate: null, status: '', busy: false,
    geneInfo: null, rev: 0, dead: false };
  let seqNo = 0, letNo = 0, glideNo = 0, timer = 0, urlTimer = 0, raf = 0, asking: string | null = null, pending: (() => void) | null = null, geneAsked: string | null = null, settled = true;
  const span = () => v.end - v.start + 1, gates = () => unlocked(v.gid).join(',');
  const draw = (light?: boolean) => { if (v.dead) return; if (!light) v.rev++; paint(); };
  const say = (t: string) => { v.status = t || ''; draw(); };
  const viewUrl = (a: number, b: number) => `/chromosomes/view?genome=${encodeURIComponent(v.gid)}&chrom=${v.chrom}&start=${a}&end=${b}&unlocked=${gates()}`;

  async function loadPerson() {
    try { v.info = await api<Json>(`/chromosomes/marks?genome=${encodeURIComponent(v.gid)}&unlocked=${gates()}`); }
    catch (e) { v.info = { items: [], copies: {}, locked: [] }; v.status = (e as Error).message; }
    v.marks = v.info.items;
  }
  // the window around the view, at the depth of detail its width allows; asked for again only once the view leaves it
  function load(now?: boolean) {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const d = v.data, lv = level(span()), key = `${v.gid}|${v.chrom}|${gates()}`;
      if (v.dead || (d && d.key === key && d.level === lv && (lv === 3 || (d.region.start <= Math.max(1, v.start) && d.region.end >= Math.min(v.len, v.end))))) return;
      const pad = lv === 3 ? v.len : Math.floor(Math.min(span(), (LIMIT[lv] - span()) / 2));
      const url = viewUrl(Math.max(1, Math.floor(v.start - pad)), Math.min(v.len, Math.ceil(v.end + pad)));
      if (url === asking) return;  // already on its way
      const my = ++seqNo;
      asking = url; v.busy = true; draw(true);
      try {
        const r = await api(url);
        if (my !== seqNo) return;
        v.data = Object.assign(r, { key, level: lv });
        if (pending) { const f = pending; pending = null; f(); }
        draw();
      } catch (e) { if (my === seqNo) say((e as Error).message); }
      finally { if (my === seqNo) { asking = null; v.busy = false; draw(true); } }
    }, now ? 0 : 140);
  }
  async function loadLetters() {
    const my = ++letNo;
    try {
      const r = await api(viewUrl(v.seq!.a, v.seq!.b));
      if (my !== letNo || !v.seq) return;
      v.lets = r;
      const t = v.seq.target;
      if (t && !v.sel) {  // arrived at a place: say at once what is there (the person's variant, else the position itself)
        const x = r.items.find((x: Json) => x.pos <= t.end && x.end >= t.start);
        v.sel = x ? { kind: 'variant', obj: x } : { kind: 'pos', obj: { pos: Math.round((t.start + t.end) / 2) } };
      }
    } catch (e) { if (my !== letNo) return; v.lets = { error: (e as Error).message }; }
    draw();
  }

  // ---- moving about
  const pageHref = () => `#/chromosomes/${v.chrom}:${Math.round(v.start)}-${Math.round(v.end)}?genome=${encodeURIComponent(v.gid)}`;
  function setView(a: number, b: number, live?: boolean) {
    const s = clamp(b - a + 1, Math.min(MIN_SPAN, v.len), v.len);
    a = clamp(a, 1, v.len - s + 1);
    [v.start, v.end] = [a, a + s - 1];
    settled = !live;
    if (!raf) { raf = 1; frame(() => { raf = 0; draw(!settled); }); }
    load(!live);
    // the address follows the view, so a reload or a shared link comes back to it (replaced: no page is opened)
    if (host === 'page') { clearTimeout(urlTimer); urlTimer = setTimeout(() => { if (!v.dead) history.replaceState(null, '', pageHref()); }, 300); }
  }
  function glide(a: number, b: number) {  // an eased move, so the eye can follow where the view went
    if (reduced()) return setView(a, b);
    const a0 = v.start, b0 = v.end, t0 = performance.now(), my = ++glideNo;
    const step = (t: number) => {
      if (my !== glideNo || v.dead) return;  // a newer move took over
      const k = Math.min(1, (t - t0) / 260), e = 1 - (1 - k) ** 3;
      // zooming is felt in ratios: the span is eased geometrically
      const s0 = b0 - a0 + 1, s1 = b - a + 1, s = s0 * (s1 / s0) ** e, m = (a0 + b0) / 2 + ((a + b) / 2 - (a0 + b0) / 2) * e;
      setView(m - s / 2, m + s / 2 - 1, k < 1);
      if (k < 1) frame(step);
    };
    frame(step);
  }
  const zoom = (factor: number, at = (v.start + v.end) / 2, smooth = true) => {
    const s = clamp(span() * factor, Math.min(MIN_SPAN, v.len), v.len), a = at - (at - v.start) * (s / span());
    (smooth ? glide : setView)(a, a + s - 1);
  };
  function toLevel(i: number) {
    const m = (v.start + v.end) / 2, s = i === 3 ? Math.max(MIN_SPAN, Math.floor(v.W / 10)) : Math.min(v.len, LEVELS[i][2]);  // letters need 10 px each
    const g = i === 2 && v.data ? v.data.genes.filter((g: Json) => g.start <= m && g.end >= m && g.biotype === 'protein_coding').sort((a: Json, b: Json) => (a.end - a.start) - (b.end - b.start))[0] : null;
    if (g) { const pad = Math.max(300, (g.end - g.start) / 10); return glide(g.start - pad, g.end + pad); }  // the gene under the centre
    glide(m - s / 2, m + s / 2 - 1);
    if (i !== 3 || v.seq) return;
    const o = v.sel?.obj;  // asked for the letters: their window opens too, and what was selected stays if it is there
    openLetters(m, null, !!o && (o.start ?? o.pos) <= m && (o.end ?? o.pos) >= m);
  }
  async function go(c: string, a?: number, b?: number, opt: { focus?: Json; jump?: boolean } = {}) {  // another chromosome or window; opt.focus: what to select once it is drawn
    const cs = await chromosomes();
    if (v.dead) return;
    if (!cs[c]) return say(`There is no chromosome ${c}.`);
    const fresh = c !== v.chrom;
    v.chrom = c; v.cs = cs[c]; v.len = cs[c].length;
    if (fresh) {
      v.data = null; v.sel = null; v.seq = v.lets = null; v.copy = null;
      const mid = Math.floor(v.len / 2);
      api(`/chromosomes/view?genome=${encodeURIComponent(v.gid)}&chrom=${c}&start=${mid}&end=${mid + 50}`).catch(() => {});  // warms the server's tables for this chromosome
    }
    if (!v.info) await loadPerson();
    if (opt.focus) pending = () => focusOn(opt.focus!);
    v.status = '';
    if (fresh || opt.jump) { setView(a ?? 1, b ?? v.len); draw(); } else glide(a ?? 1, b ?? v.len);
    load(true);
  }
  // a place found for a target, as something to point at (a gene, a band and a chromosome are shown by the view itself)
  const pinned = (r: Json) => r.kind !== 'gene' && r.kind !== 'chromosome' && r.kind !== 'band';
  async function goTo(text: string) {  // the location box, a crumb, or a button that names a place
    try {
      text = text.replace(/^gene:/, '');
      if (text.includes(':')) text = text.replace(/(\d+(?:\.\d+)?)\s*([kKmM])b?\b/g, (_m, n, u) => String(Math.round(n * (u.toLowerCase() === 'k' ? 1e3 : 1e6))));
      const r = await locate(text, v.gid);
      v.hl = v.hl.filter(h => !h.temp);
      if (pinned(r) && !v.hl.some(h => h.label === r.label)) v.hl.push({ chrom: r.chrom, start: r.start, end: r.end, label: r.label, temp: true });
      await go(r.chrom, r.frame[0], r.frame[1], { focus: r });
    } catch (e) { say((e as Error).message); }
  }
  function focusOn(r: Json) {  // select what a located target is: the gene, or the person's variant (else the position) there
    const d = v.data;
    if (!d) return;
    if (r.kind === 'gene') { const g = d.genes.find((x: Json) => x.symbol === r.label); if (g) select({ kind: 'gene', obj: g }); return; }
    if (r.kind === 'variant' || r.kind === 'position' || (r.kind === 'region' && r.end - r.start < 60)) openLetters((r.start + r.end) / 2, r);
  }

  // ---- selecting, and the letters
  function select(sel: Sel | null, keep?: boolean) {
    v.sel = sel;
    if (sel?.kind === 'gene' && v.geneInfo?.sym !== sel.obj.symbol && geneAsked !== sel.obj.symbol) {  // what the gene does and its conditions: asked for once
      const sym = geneAsked = sel.obj.symbol;
      api(`/gene/${encodeURIComponent(sym)}`).then(r => { v.geneInfo = { sym, r }; draw(); }, () => { geneAsked = null; });
    }
    if (sel && !keep && ['variant', 'pos', 'known', 'gwas'].includes(sel.kind)) {
      const p = sel.obj.pos;
      if (!v.seq || p < v.seq.a + 3 || p > v.seq.b - 3) return openLetters(p + ((sel.obj.end || p) - p) / 2, null, true);
    }
    draw();
  }
  function openLetters(center: number, target?: Json | null, keepSel?: boolean) {
    const n = Math.min(v.size, v.len), a = clamp(Math.round(center - n / 2), 1, v.len - n + 1);
    v.seq = { a, b: a + n - 1, target };
    if (!keepSel) v.sel = null;
    if (v.lets?.region?.start !== a || v.lets.region.end !== a + n - 1) v.lets = null;
    draw();
    loadLetters();
  }
  function again() {  // the same view for another person, or with another section unlocked
    v.info = null; v.data = null; v.sel = null; v.lets = null;
    loadPerson().then(() => { draw(); load(true); if (v.seq) loadLetters(); });
  }

  return Object.assign(v, { span, draw, say, load, setView, glide, zoom, toLevel, pageHref, goTo, select, openLetters,
    levelNow: () => span() >= v.len * 0.8 ? 0 : span() > 3e5 ? 1 : span() > 1500 ? 2 : 3,
    hold: () => { glideNo++; },  // a hand on the view stops a move under way
    pan: (dir: number) => { const sh = dir * span() * 0.4; glide(v.start + sh, v.end + sh); },
    pick(ref: string) {  // what a mark in the tracks stands for (data-s: its kind and its place in the data)
      const [k, i] = ref.split(':'), d = v.data;
      const obj = ({ g: d?.genes, v: d?.items, m: v.marks, c: d?.known?.clinvar, w: d?.known?.gwas, s: d?.structural, h: v.hl } as Record<string, Json[] | null | undefined>)[k]?.[+i];
      if (obj) select({ kind: KIND[k], obj });
    },
    follow(copy: number | null, tid = 0) { v.copy = copy; v.tid = tid; draw(); },
    setPerson(id: string) { v.gid = id; if (host === 'page' && v.chrom) location.hash = pageHref(); else again(); },
    resize(n: number) { v.size = n; store.set('cv:letters', String(n)); openLetters((v.seq!.a + v.seq!.b) / 2, v.seq!.target, true); },
    shift: (dir: number) => openLetters((v.seq!.a + v.seq!.b) / 2 + dir * Math.max(10, Math.round(v.size * 0.8)), null, true),
    closeLetters() { letNo++; v.seq = v.lets = null; if (v.sel?.kind === 'pos') v.sel = null; draw(); },
    ask(k: string) { v.gate = k; draw(); },  // the agreement for a locked section, asked in the viewer
    grant(k: string | null) {  // its answer (none: not now). The Access menu and the pages follow.
      v.gate = null;
      if (k) { store.set(`consent:${k === 'family' ? 'all' : v.gid}:${k}`, '1'); again(); reload(); }
      draw();
    },
    // open at a chromosome, a stretch of one, or a place to find (a gene, an rsID, a band, a position)
    async open(target?: string, label?: string) {
      let cs;
      try { cs = await chromosomes(); await loadPerson(); } catch (e) { return say((e as Error).message); }
      const m = /^(\w+):(\d+)-(\d+)$/.exec(target || '');
      if (m && cs[m[1]] && +m[3] - +m[2] >= 60) return go(m[1], +m[2], +m[3], { jump: true });
      if (!target || cs[target]) return go(target || '1', 1, cs[target || '1'].length, { jump: true });
      try {
        const r = await locate(target.replace(/^gene:/, ''), v.gid);
        if (pinned(r) && !v.hl.some(h => h.chrom === r.chrom && h.start <= r.end && h.end >= r.start)) v.hl.push({ chrom: r.chrom, start: r.start, end: r.end, label: label || r.label, gene: r.gene });
        await go(r.chrom, r.frame[0], r.frame[1], { jump: true, focus: r });
      } catch (e) { await go('1', 1, cs['1'].length, { jump: true }); say(`${target}: ${(e as Error).message}`); }
    },
  });
}

// what follows the view is drawn on every frame of a move; the rest only when `rev` changes
const Still = memo(({ children }: { rev: string; children: () => ReactNode }) => children(), (a, b) => a.rev === b.rev);

// a hand on the tracks: one pointer dragging from x (band: to pick a stretch), or two pinching around mid; s, e: the view
// it began on
interface Drag { s: number; e: number; x?: number; band?: boolean; moved?: boolean; pinch?: number; mid?: number }

// genome: whose; target: where to open (see Chip); label: what the target is called; host: 'page' or 'dialog' (onClose)
export function Viewer({ genome, target, label, host = 'page', onClose }: { genome: string; target?: string; label?: string; host?: 'page' | 'dialog'; onClose?: () => void }) {
  useApp();  // the genomes, the opt-ins and the Advanced view
  const [, paint] = useReducer(n => n + 1, 0), id = useId();
  const [v] = useState(() => controller(genome, host, paint));
  const tracks = useRef<HTMLDivElement>(null), band = useRef<SVGRectElement>(null), ptrs = useRef(new Map<number, number>()), drag = useRef<Drag | null>(null);
  useEffect(() => { v.dead = false; v.open(target, label); return () => { v.dead = true; }; }, [v]);  // eslint-disable-line react-hooks/exhaustive-deps
  const posAt = (cx: number) => v.start + (cx - tracks.current!.getBoundingClientRect().left) / v.W * v.span();
  useEffect(() => {
    const el = tracks.current!, fit = () => { const w = Math.max(300, el.clientWidth); if (el.clientWidth && Math.abs(w - v.W) > 4) { v.W = w; v.draw(); } };
    fit();  // now, as well as when it changes: an observer reports only when the browser next draws, which a tab in the background rarely does
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    // Ctrl or ⌘ with the wheel (and a trackpad pinch) zooms, a sideways scroll moves; a plain wheel scrolls the page
    const wheel = (e: WheelEvent) => {
      if (!v.chrom) return;
      if (e.ctrlKey || e.metaKey) { e.preventDefault(); v.zoom(Math.exp(clamp(e.deltaY, -60, 60) * 0.012), posAt(e.clientX), false); }
      else if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) { e.preventDefault(); const sh = e.deltaX / v.W * v.span(); v.setView(v.start + sh, v.end + sh, true); }
    };
    el.addEventListener('wheel', wheel, { passive: false });  // React's own wheel listener cannot prevent the page's scroll
    return () => { ro.disconnect(); el.removeEventListener('wheel', wheel); };
  }, [v]);  // eslint-disable-line react-hooks/exhaustive-deps

  // the tracks: drag to move, Shift+drag to pick a stretch, two fingers to pinch, a click to read about a mark
  const down: PointerEventHandler<HTMLDivElement> = e => {
    if (e.button || !v.chrom) return;
    v.hold();
    const p = ptrs.current;
    p.set(e.pointerId, e.clientX);
    if (p.size === 2) { const [x1, x2] = [...p.values()]; drag.current = { pinch: Math.abs(x1 - x2) || 1, s: v.start, e: v.end, mid: posAt((x1 + x2) / 2) }; return; }
    drag.current = { x: e.clientX, s: v.start, e: v.end, band: e.shiftKey, moved: false };
  };
  const move: PointerEventHandler<HTMLDivElement> = e => {
    const d = drag.current, p = ptrs.current, el = e.currentTarget;
    if (!d || !p.has(e.pointerId)) return;
    p.set(e.pointerId, e.clientX);
    if (d.pinch) {
      if (p.size < 2) return;
      const [x1, x2] = [...p.values()], s = clamp((d.e - d.s + 1) * d.pinch / (Math.abs(x1 - x2) || 1), Math.min(MIN_SPAN, v.len), v.len), a = d.mid! - (d.mid! - d.s) * s / (d.e - d.s + 1);
      return v.setView(a, a + s - 1, true);
    }
    const dx = e.clientX - d.x!;
    if (!d.moved && Math.abs(dx) > 4) { d.moved = true; el.setPointerCapture(e.pointerId); el.classList.add('dragging'); }
    if (!d.moved) return;
    if (d.band) {  // the stretch being picked
      const b = band.current;
      if (b) { b.style.display = ''; b.setAttribute('x', String(Math.min(d.x!, e.clientX) - el.getBoundingClientRect().left)); b.setAttribute('width', String(Math.abs(dx))); }
      return;
    }
    const sh = -dx / v.W * (d.e - d.s + 1);
    v.setView(d.s + sh, d.e + sh, true);
  };
  const up: PointerEventHandler<HTMLDivElement> = e => {
    const d = drag.current, el = e.currentTarget;
    ptrs.current.delete(e.pointerId);
    drag.current = null;
    el.classList.remove('dragging');
    if (band.current) band.current.style.display = 'none';
    if (!d || d.pinch || !v.chrom) return v.chrom && v.load(true);
    if (d.moved) {
      if (d.band) { const p1 = d.s + (d.x! - el.getBoundingClientRect().left) / v.W * (d.e - d.s + 1), p2 = posAt(e.clientX); if (Math.abs(p2 - p1) >= MIN_SPAN / 2) v.glide(Math.min(p1, p2), Math.max(p1, p2)); }
      return v.load(true);
    }
    const f = document.elementFromPoint(e.clientX, e.clientY)?.closest<SVGElement>('[data-s]');  // a click
    if (f && el.contains(f)) return v.pick(f.dataset.s!);
    if (e.type === 'pointerup' && !(e.target as Element).closest?.('[data-zoom]') && v.span() <= LETTERS) v.openLetters(Math.round(posAt(e.clientX)));  // a click on a letter opens the letters there
  };
  const key: KeyboardEventHandler<HTMLDivElement> = e => {
    if (!v.chrom) return;
    const f = (e.target as Element).closest<SVGElement>('[data-s]'), k = e.key;
    if (f && (k === 'Enter' || k === ' ')) { e.preventDefault(); return v.pick(f.dataset.s!); }
    const step = v.span() * (e.shiftKey ? 0.8 : 0.2);
    if (k === 'ArrowLeft' || k === 'ArrowRight') { e.preventDefault(); const sh = k === 'ArrowLeft' ? -step : step; v.glide(v.start + sh, v.end + sh); }
    else if (k === '+' || k === '=') { e.preventDefault(); v.zoom(1 / 2); }
    else if (k === '-' || k === '_') { e.preventDefault(); v.zoom(2); }
    else if (k === 'Home') { e.preventDefault(); v.glide(1, v.len); }
  };
  const click: MouseEventHandler<HTMLDivElement> = e => {
    const b = (e.target as Element).closest<HTMLElement | SVGElement>('[data-cv]');  // a place named inside the viewer moves this view (it is no second look)
    if (b) { e.preventDefault(); e.stopPropagation(); return v.goTo(b.dataset.cv!); }
    if (host === 'dialog' && (e.target as Element).closest('a[href^="#/"]')) onClose?.();  // a link to a page: that page takes over
  };
  const go: FormEventHandler<HTMLFormElement> = e => { e.preventDefault(); const t = (new FormData(e.currentTarget).get('q') as string).trim(); if (t) v.goTo(t); };
  const pro = S.advanced, lv = v.chrom ? v.levelNow() : -1, people = readyGenomes();
  return <div className={`cv${v.busy ? ' cv-busy' : ''}`} onClick={click}>
    <div className="cv-bar">
      <label className="cv-who"><span className="k">Genome</span> <select aria-label="Whose genome" value={v.gid} onChange={e => v.setPerson(e.target.value)}>
        {people.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}</select></label>
      <form className="cv-go" role="search" onSubmit={go}><input type="search" name="q" autoComplete="off" spellCheck={false} placeholder="Gene, rsID, band or position" aria-label="Go to a gene, an rsID, a band or a position" />
        <button className="btn small">Go</button></form>
      <div className="cv-zoom" role="group" aria-label="Move and zoom">
        <button type="button" aria-label="Move left" title="Move left (←)" onClick={() => v.pan(-1)}>◀</button><button type="button" aria-label="Move right" title="Move right (→)" onClick={() => v.pan(1)}>▶</button>
        <button type="button" aria-label="Zoom out" title="Zoom out (−)" onClick={() => v.zoom(2)}>−</button><button type="button" aria-label="Zoom in" title="Zoom in (+)" onClick={() => v.zoom(1 / 2)}>+</button></div>
      <div className="cv-zoom cv-levels" role="group" aria-label="Jump to a level of detail">{LEVELS.map(([plain, short], i) => <button key={i} type="button" aria-pressed={i === lv} onClick={() => v.toLevel(i)}
        title={i === 3 ? 'Zoom in until the DNA letters can be read' : i ? `Show about ${short} around the centre` : 'Show the whole chromosome (Home)'}>{pro ? short : plain}</button>)}</div>
      <div className="seg" role="radiogroup" aria-label="How much detail">{[['simple', 'Simple'], ['pro', 'Professional']].map(([k, l]) => <label key={k}>
        <input type="radio" name={`cv-mode-${id}`} value={k} checked={(k === 'pro') === pro} onChange={() => setAdvanced(k === 'pro')} /><span>{l}</span></label>)}</div>
      <span className="spacer" />
      {host === 'dialog' && <><a className="btn ghost small" href={v.chrom ? v.pageHref() : '#/chromosomes'}>Open as a page</a><button type="button" className="t-x" aria-label="Close" onClick={onClose}>×</button></>}
    </div>
    {v.chrom && <Crumbs v={v} />}
    <div className="cv-over">{v.chrom && <Overview v={v} />}</div>
    <p className="cv-status muted small" role="status" aria-live="polite">{v.status}</p>
    <div className="cv-tracks" ref={tracks} tabIndex={0} role="group" aria-label="This stretch of the chromosome. Drag or use the arrow keys to move, plus and minus to zoom."
      onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up} onKeyDown={key} onDoubleClick={e => { if (v.chrom && !(e.target as Element).closest('[data-s]')) v.zoom(1 / 3, posAt(e.clientX)); }}>
      {v.chrom && <Tracks v={v} band={band} />}</div>
    <p className="cv-keys muted small">Drag to move · <kbd>+</kbd> <kbd>−</kbd> or pinch to zoom · double-click to zoom in · <kbd>Shift</kbd>+drag to zoom to a stretch · click anything to read about it</p>
    {v.chrom && <GateNotice v={v} />}
    <Still rev={`${v.rev}|${pro}|${S.rev}`}>{() => <>
      <div className="cv-cols"><div className="cv-detail">{v.data && <Detail v={v} />}</div><div className="cv-help">{v.chrom && <Help v={v} />}</div></div>
      <div className="cv-letters">{v.seq && <LettersPanel v={v} />}</div>
      {v.data && <More v={v} />}</>}</Still>
  </div>;
}

// where the view is: all chromosomes › this one › its bands › the one gene in view, and how much of it is on screen
function Crumbs({ v }: { v: View }) {
  const d = v.data, a = Math.round(v.start), b = Math.round(v.end), pro = S.advanced, sp = b - a + 1, whole = a <= 1 && b >= v.len;
  const bandAt = (p: number) => v.cs!.bands.find((x: [number, number, string, string]) => x[0] <= p && x[1] >= p)?.[2], b1 = bandAt(a), b2 = bandAt(b);
  const genes = d ? d.genes.filter((g: Json) => g.start <= b && g.end >= a && g.biotype === 'protein_coding') : [], one = genes.length === 1 && sp < 3 * (genes[0].end - genes[0].start + 1) ? genes[0] : null;
  const crumb = (text: string, target: string, cur: boolean) => cur ? <b aria-current="true">{text}</b> : <a href="#" onClick={e => { e.preventDefault(); v.goTo(target); }}>{text}</a>;
  const far = (mm: number) => mm < 10 ? `${n0(mm)} mm` : mm < 1e3 ? `${+(mm / 10).toPrecision(2)} cm` : mm < 1e6 ? `${+(mm / 1e3).toPrecision(2)} m` : `${n0(+(mm / 1e6).toPrecision(2))} km`;
  return <div className="cv-crumbs">
    <nav aria-label="Where you are"><a href={`#/chromosomes?genome=${encodeURIComponent(v.gid)}`}>All chromosomes</a> › {crumb(`Chromosome ${v.chrom}`, v.chrom!, whole)}
      {!whole && b1 && <> › {crumb(b1 === b2 ? `band ${b1}` : `bands ${b1} to ${b2}`, b1 === b2 ? `${v.chrom}${b1}` : `${v.chrom}:${a}-${b}`, !one && b1 !== b2)}</>}
      {one && <> › <b aria-current="true">{one.symbol}</b></>}</nav>
    <span className="cv-where"><span className="mono">{v.chrom}:{n0(a)}{pro ? '-' : '–'}{n0(b)}</span> · {pro ? sizeOf(sp) : `${letters(sp)}${whole ? '' : ` of this chromosome’s ${letters(v.len)}`}`}</span>
    {!pro && <span className="cv-scale muted small">If each letter were 1 mm wide, this view would be {far(sp)} across{!whole && ` and the whole chromosome ${far(v.len)}`}.</span>}
  </div>;
}

// The whole chromosome, once per copy this person has: the map to steer by. The box is the stretch shown below: drag it
// to move, drag elsewhere to pick a stretch, click a copy to follow it. Shown as copied chromosomes, each copy is two
// sister chromatids joined at the centromere, which are identical duplicates of it.
function Overview({ v }: { v: View }) {
  const od = useRef<{ x: number; p: number; onBox: boolean; s: number; e: number; moved: boolean } | null>(null);
  const c = v.cs!, n = v.info?.copies ? v.info.copies[v.chrom!] : 2, shown = v.chrom === 'MT' ? 1 : n == null ? 2 : Math.max(1, n), who = nameOf(v.gid);
  const G = v.W >= 620 ? 104 : 0, W = v.W, L = W - G - 8, k = L / v.len, twin = v.twin && n !== 0 && v.chrom !== 'MT', pro = S.advanced;
  const RISE = 9;  // how far the tips of two sister chromatids stand apart from their centromere line
  const thick = twin ? 7 : 13, per = twin ? 2 * thick + 2 * RISE + 4 : thick, gap = 9, top = 20, y1 = top + shown * per + (shown - 1) * gap, H = y1 + 22;
  const names = copyNames(v), cen = c.centromere ? (c.centromere[0] + c.centromere[1]) / 2 : null, cx = cen == null ? null : G + cen * k;
  const rows: ReactNode[] = [], flags: ReactNode[] = [], lane: number[] = [];
  for (let i = 0; i < shown; i++) {
    const y = top + i * (per + gap), on = v.copy === i && shown > 1;
    if (twin) {
      for (let t = 0; t < 2; t++) {
        // each arm leans away from its sister: the upper chromatid's tips rise, the lower one's fall
        const yy = y + RISE + 2 + t * (thick + 0.5), mid = yy + thick / 2, tilt = (t ? -1 : 1) * Math.atan(RISE / Math.max(cx! - G, G + L - cx!, 1)) * 180 / Math.PI;
        const arm = (range: [number, number], sign: number) => <g transform={`translate(${cx} ${mid}) skewY(${sign * tilt}) translate(${-cx!} ${-mid})`}><Bar c={c} at={G} across={yy} len={L} thick={thick} range={range} /></g>;
        rows.push(<g key={`c${i}.${t}`} className={`cv-copy${on && v.tid === t ? ' on' : ''}`} data-copy={i} data-tid={t}>
          {cen == null ? <Bar c={c} at={G} across={yy} len={L} thick={thick} /> : <>{arm([0, cen], 1)}{arm([cen, c.length], -1)}</>}</g>);
      }
      if (cx != null) rows.push(<circle key={`k${i}`} cx={cx} cy={y + RISE + 2 + thick + 0.25} r="3.4" className="cv-kin" />);
    } else rows.push(<g key={`c${i}`} className={`cv-copy${on ? ' on' : ''}${n === 0 ? ' cv-absent' : ''}`} data-copy={i}>
      {v.chrom === 'MT' ? <rect x={G} y={y} width={L} height={thick} rx={thick / 2} className="cv-mt" /> : <Bar c={c} at={G} across={y} len={L} thick={thick} />}</g>);
    if (G) rows.push(<text key={`n${i}`} x={G - 8} y={y + per / 2 + 4} textAnchor="end" className={`cv-copy-name${on ? ' on' : ''}`}>{names[i] || ''}</text>);
    if (shown > 1) rows.push(<rect key={`h${i}`} x={G} y={y - 3} width={L} height={per + 6} fill="transparent" className="cv-copy-hit" data-copy={i}><title>{`${names[i] || `Copy ${i + 1}`}: click to follow this copy`}</title></rect>);
  }
  let last = -99;  // band names where they fit
  const bandNames = c.bands.map(([a, b, name, stain]: [number, number, string, string]) => {
    const x = G + ((a + b) / 2) * k, w = name.length * 5.4;
    if (stain === 'acen' || (b - a) * k <= w + 2 || x - w / 2 <= last + 4) return null;
    last = x + w / 2;
    return <text key={name} x={x.toFixed(1)} y={top - 6} textAnchor="middle" className="cv-band-name">{name}</text>;
  });
  for (const m of [...(v.marks || []).filter(m => m.pin && m.chrom === v.chrom && m.module !== 'roh' && m.module !== 'haplogroups'), ...v.hl.filter(h => h.chrom === v.chrom)] as Json[]) {
    const x = G + (m.start + m.end) / 2 * k;
    if (lane.some(l => Math.abs(l - x) < 3)) continue;
    lane.push(x);
    flags.push(<path key={flags.length} d={`M${x.toFixed(1)},${top - 1}l-3.2,-5.5h6.4z`} style={{ fill: m.module ? MODULE[m.module][1] : 'var(--accent)' }} className="cv-flag"><title>{m.label}</title></path>);
  }
  const bx = G + (v.start - 1) * k, bw = Math.max(4, v.span() * k);
  const at = (e: PointerEvent<SVGSVGElement>, svg: SVGSVGElement) => { const r = svg.getBoundingClientRect(), x = e.clientX - r.left; return [x, (x - G) / k]; };
  const down: PointerEventHandler<SVGSVGElement> = e => {
    if (e.button) return;
    v.hold();
    const [x, p] = at(e, e.currentTarget);
    od.current = { x, p, onBox: !!(e.target as Element).closest('.cv-box') && v.span() < v.len, s: v.start, e: v.end, moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const move: PointerEventHandler<SVGSVGElement> = e => {
    const d = od.current;
    if (!d) return;
    const [x, p] = at(e, e.currentTarget);
    if (Math.abs(x - d.x) > 3) d.moved = true;
    if (!d.moved) return;
    if (d.onBox) v.setView(d.s + p - d.p, d.e + p - d.p, true);
    else { const a = clamp(Math.min(d.p, p), 1, v.len), b = clamp(Math.max(d.p, p), 1, v.len); if (b - a >= MIN_SPAN) v.setView(a, b, true); }
  };
  const up: PointerEventHandler<SVGSVGElement> = e => {
    const d = od.current;
    od.current = null;
    if (!d) return;
    if (d.moved) return v.load(true);
    const hit = document.elementsFromPoint(e.clientX, e.clientY).map(x => x.closest<SVGElement>('[data-copy]')).find(Boolean);
    if (hit && !d.onBox && shown > 1) v.follow(+hit.dataset.copy!, +(hit.dataset.tid || 0));
    if (d.onBox || d.p < 1 || d.p > v.len) return;
    const s = v.span() >= v.len ? Math.min(v.len, 5e6) : v.span();
    v.glide(d.p - s / 2, d.p + s / 2 - 1);
  };
  return <>
    <svg className="cv-over-svg" width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="group" onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
      aria-label={`Chromosome ${v.chrom}${shown > 1 ? ', both copies' : ''}; the box marks ${v.chrom}:${n0(v.start)} to ${n0(v.end)}`}>
      {rows}{bandNames}
      {c.bands.length > 0 && cx != null && !pro && <><text x={G + 2} y={y1 + 15} className="cv-arm">← short arm (p)</text><text x={G + L - 2} y={y1 + 15} textAnchor="end" className="cv-arm">long arm (q) →</text>
        <text x={cx} y={y1 + 15} textAnchor="middle" className="cv-arm">centromere</text></>}
      {flags}
      {(v.marks || []).filter(m => m.module === 'roh' && m.chrom === v.chrom).map((m, i) => <rect key={i} className="cv-roh" x={(G + m.start * k).toFixed(1)} y={top - 2} width={Math.max(1.5, (m.end - m.start) * k).toFixed(1)} height={y1 - top + 4}>
        <title>{`${m.label}: ${m.detail}`}</title></rect>)}
      <rect className="cv-box" x={bx.toFixed(1)} y={top - 5} width={bw.toFixed(1)} height={y1 - top + 10} rx="3"><title>The stretch shown below: drag to move it</title></rect>
    </svg>
    <div className="cv-over-tools">{n === 0 && <span className="muted small">{who} has no Y chromosome: only the reference is shown.</span>}
      {v.chrom !== 'MT' && n !== 0 && <button type="button" className="linkish" aria-pressed={twin} onClick={() => { v.twin = !v.twin; v.draw(); }}>{twin ? 'Show single chromosomes' : 'Show as copied chromosomes (sister chromatids)'}</button>}
      {shown > 1 && v.copy != null && <span className="small">Following <b>{names[v.copy]}</b>{twin && <>, chromatid {v.tid + 1} <span className="muted">(its sister is an identical duplicate)</span></>} ·{' '}
        <button type="button" className="linkish" onClick={() => v.follow(null)}>show both alike</button></span>}</div></>;
}

// The stretch in view, one track under another: a ruler, the reference letters once they are wide enough, the genes,
// where Mendel's results sit, the person's variants on each copy, how well each part was read, and what is known here.
// A mark is found again by data-s (its kind and its place in the data).
function Tracks({ v, band }: { v: View; band: RefObject<SVGRectElement | null> }) {
  const d = v.data, W = v.W, s0 = v.start, e0 = v.end, sp = v.span(), ppb = W / sp, simple = !S.advanced, who = nameOf(v.gid), n = d ? d.copies.n : 2;
  const X = (p: number) => (p - s0) / sp * W, vis = (a: number, b: number) => b >= s0 && a <= e0, parts: ReactNode[] = [];
  const add = (el: ReactNode) => { parts.push(<Fragment key={parts.length}>{el}</Fragment>); };
  let y = 0;
  const title = (t: string, note: string) => {
    const below = note && (t.length * 7.4 + note.length * 5.6 + 12 > W);  // a narrow screen: the note goes under the title, and both are cut to fit
    add(<text x="0" y={y + 10} className="cv-tt">{clip(t, Math.max(8, Math.floor(W / 7.4)))}{note && !below && <tspan className="cv-tn" dx="8">{note}</tspan>}</text>);
    if (below) add(<text x="0" y={y + 23} className="cv-tn">{clip(note, Math.floor(W / 5.6))}</text>);
    y += below ? 28 : 15;
  };
  const selKey = v.sel ? keyOf(v.sel) : null, isSel = (kind: Sel['kind'], obj: Json) => selKey === keyOf({ kind, obj });

  // ruler
  const room = clamp(Math.floor(W / 110), 2, 9), mag = 10 ** Math.floor(Math.log10(sp / room)), step = Math.max(1, [1, 2, 5, 10].map(m => m * mag).find(t => sp / t <= room)!);
  const unit: [number, string] = step >= 1e6 ? [1e6, ' Mb'] : step >= 1e3 ? [1e3, ' kb'] : [1, ''];
  for (let t = Math.ceil(s0 / step) * step; t <= e0; t += step) {
    const x = X(t).toFixed(1);
    add(<><line x1={x} x2={x} y1={y + 14} y2={y + 20} className="cv-tick" /><text x={x} y={y + 10} textAnchor="middle" className="cv-rl">{unit[0] === 1 ? n0(t) : +(t / unit[0]).toFixed(3) + unit[1]}</text></>);
  }
  add(<line x1="0" x2={W} y1={y + 20} y2={y + 20} className="cv-tick" />);
  y += 28;
  const yTop = y;

  if (!d) { add(<text x={W / 2} y={y + 30} textAnchor="middle" className="cv-rl">Loading…</text>); y += 50; }
  else {
    // reference letters, once they are wide enough to tell apart
    if (d.sequence && ppb >= 1.5) {
      const a = Math.max(d.region.start, Math.floor(s0)), b = Math.min(d.region.end, Math.ceil(e0)), big = ppb >= 9;
      for (let p = a; p <= b; p++) {
        const ch = d.sequence[p - d.region.start];
        add(<><rect x={X(p).toFixed(2)} y={y} width={Math.max(1, ppb - (ppb > 5 ? 1 : 0)).toFixed(2)} height={big ? 15 : 7} className={`cv-n cv-n${ch}`} />
          {big && <text x={(X(p) + ppb / 2).toFixed(1)} y={y + 11.5} textAnchor="middle" className="cv-nl">{ch}</text>}</>);
      }
      y += big ? 21 : 13;
    }
    // genes
    const genes = d.genes.filter((g: Json) => vis(g.start, g.end)), wide = genes.length > (d.level === 3 ? 60 : 220);
    title(simple ? 'Genes' : 'Genes (MANE Select transcripts, Ensembl)', !genes.length ? 'none in this stretch' : wide ? `${genes.length} protein-coding genes: zoom in to tell them apart` : '');
    if (wide) {  // too many to draw one by one: how crowded each part is, and the genes that carry a result
      const bins = new Array(Math.ceil(W / 4)).fill(0);
      for (const g of genes) for (let i = Math.max(0, Math.floor(X(g.start) / 4)); i <= Math.min(bins.length - 1, Math.floor(X(g.end) / 4)); i++) bins[i]++;
      const mx = Math.max(1, ...bins);
      bins.forEach((c, i) => { if (c) add(<rect x={i * 4} y={(y + 22 - 20 * c / mx).toFixed(1)} width="3.4" height={(20 * c / mx).toFixed(1)} className="cv-dens" />); });
      y += 26;
      const named = new Set([...(v.marks || []).filter(m => m.pin && m.gene && m.chrom === v.chrom).map(m => m.gene), ...v.hl.map(h => h.gene || h.label)]);
      let last = -1e9;
      for (const g of genes) {
        const x = X((g.start + g.end) / 2);
        if (!named.has(g.symbol) || x <= last + g.symbol.length * 6.6 + 8) continue;
        last = x;
        add(<g data-s={`g:${d.genes.indexOf(g)}`} className="cv-f"><line x1={x.toFixed(1)} x2={x.toFixed(1)} y1={y - 4} y2={y + 3} className="cv-tick" /><text x={x.toFixed(1)} y={y + 13} textAnchor="middle" className="cv-gl">{g.symbol}</text></g>);
      }
      y += 20;
    } else {
      const rows: number[] = [], max = simple ? 4 : 7, placed: [Json, number, number, number, number, number][] = [];
      let skipped = 0;
      for (const g of [...genes].sort((a, b) => +(b.biotype === 'protein_coding') - +(a.biotype === 'protein_coding') || a.start - b.start)) {
        if (simple && g.biotype !== 'protein_coding' && genes.length > 12) { skipped++; continue; }
        const x1 = Math.max(-4, X(g.start)), x2 = Math.min(W + 4, X(g.end + 1)), lw = (g.symbol.length + 2) * 6.6, lx = clamp(x1, 0, W - lw);
        let r = rows.findIndex(end => end + 10 < Math.min(x1, lx));
        if (r < 0) { if (rows.length >= max) { skipped++; continue; } r = rows.length; rows.push(0); }
        rows[r] = Math.max(x2, lx + lw);
        placed.push([g, r, x1, x2, lx, lw]);
      }
      for (const [g, r, x1, x2, lx, lw] of placed) {
        const yy = y + r * 30, mid = yy + 20, coding = g.biotype === 'protein_coding', drawn = g.exons && ppb * (g.end - g.start) > 24;
        const block = (cls: string, h: number) => ([a, b]: [number, number], i: number) => vis(a, b) && <rect key={cls + i} x={X(a).toFixed(1)} y={mid - h / 2} width={Math.max(1, (b - a + 1) * ppb).toFixed(1)} height={h} className={cls} />;
        add(<g data-s={`g:${d.genes.indexOf(g)}`} className={`cv-f cv-gene${coding ? '' : ' nc'}${isSel('gene', g) ? ' on' : ''}`} role="button"
          {...tipProps(`${g.symbol}: ${g.name || g.biotype}${coding ? '' : ` (${g.biotype.replace(/_/g, ' ')})`}. Read ${g.strand === '-' ? 'right to left' : 'left to right'}.`, placed.length <= 40)}>
          <rect x={Math.min(x1, lx).toFixed(1)} y={yy + 1} width={(Math.max(x2, lx + lw) - Math.min(x1, lx)).toFixed(1)} height="28" className="cv-hit" />
          <line x1={x1.toFixed(1)} x2={x2.toFixed(1)} y1={mid} y2={mid} className="cv-gline" />
          {drawn ? <>{g.exons.map(block('cv-exon', 7))}{(g.cds || []).map(block('cv-cds', 14))}</>
            : <rect x={x1.toFixed(1)} y={mid - 5} width={Math.max(2, x2 - x1).toFixed(1)} height="10" rx="2" className={coding ? 'cv-cds' : 'cv-exon'} />}
          <text x={lx.toFixed(1)} y={yy + 10} className="cv-gl">{`${g.strand === '-' ? '‹ ' : ''}${g.symbol}${g.strand === '-' ? '' : ' ›'}${g.sensitive && d.locked.includes('health') ? ' 🔒' : ''}`}</text></g>);
      }
      y += Math.max(1, rows.length) * 30 + 4;
      if (skipped) { add(<text x="0" y={y + 6} className="cv-tn">{`+ ${skipped} more ${simple ? 'genes (mostly ones that do not code for a protein)' : 'genes'}: zoom in${simple ? ', or choose Professional' : ''}`}</text>); y += 14; }
    }
    // what Mendel found here
    const marks = (v.marks || []).filter(m => m.chrom === v.chrom && vis(m.start, m.end) && m.module !== 'roh' && (m.pin || d.level < 3)), hl = v.hl.filter(h => h.chrom === v.chrom && vis(h.start, h.end));
    if (marks.length || hl.length) {
      title(simple ? 'What Mendel found here' : 'Mendel results', '');
      const rows: number[] = [];
      const pin = (x: number, text: string, color: string, props: { 'data-s': string } & ReturnType<typeof tipProps>, cls: string) => {
        const lw = Math.min(200, Math.min(27, text.length) * 6.9 + 24), lx = clamp(x - 6, 0, W - lw);
        let r = rows.findIndex(end => end + 6 < lx);
        if (r < 0) { if (rows.length >= 4) return; r = rows.length; rows.push(0); }
        rows[r] = lx + lw;
        const yy = y + r * 19;
        add(<g className={`cv-f cv-mark ${cls}`} role="button" {...props}><rect x={lx.toFixed(1)} y={yy} width={lw.toFixed(1)} height="17" rx="8.5" className="cv-hit cv-pill" />
          <circle cx={(lx + 8.5).toFixed(1)} cy={yy + 8.5} r="4" style={{ fill: color }} /><text x={(lx + 16).toFixed(1)} y={yy + 12.5} className="cv-ml">{clip(text, 27)}</text>
          <line x1={x.toFixed(1)} x2={x.toFixed(1)} y1={yy + 17} y2={y + 80} className="cv-drop" style={{ stroke: color }} /></g>);
      };
      for (const h of hl) pin(X((h.start + h.end) / 2 + 0.5), h.label, 'var(--accent)', { 'data-s': `h:${v.hl.indexOf(h)}`, ...tipProps(h.tip || `${h.label}: what you came here to see`, true) }, 'hl');
      for (const m of marks) if (m.pin || marks.length < 40) pin(X((Math.max(m.start, s0) + Math.min(m.end, e0)) / 2 + 0.5), m.pin ? m.label : `${m.gene}: ${MODULE[m.module][0].toLowerCase()}`, MODULE[m.module][1],
        { 'data-s': `m:${v.marks!.indexOf(m)}`, ...tipProps(`${MODULE[m.module][0]} · ${m.label}${m.detail ? ` — ${m.detail}` : ''}`, marks.length <= 30) }, isSel('mark', m) ? 'on' : '');
      y += Math.max(1, rows.length) * 19 + 6;
    }
    // the person's variants
    if (n === 0) { title(`${who}'s variants`, 'no Y chromosome'); y += 6; }
    else if (d.level !== level(sp) && d.shown == null) { title(`${who}'s variants`, 'loading…'); y += 30; }
    else if (d.shown == null) {
      title(`${who}'s variants`, 'zoom in to see them');
      const zoomIn = () => { const m = (v.start + v.end) / 2; v.glide(m - KNOWN / 2, m + KNOWN / 2 - 1); };
      add(<g data-zoom className="cv-f" role="button" tabIndex={0} onClick={zoomIn} onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); zoomIn(); } }}>
        <rect x="0" y={y} width={W} height="24" rx="6" className="cv-hint" /><text x={W / 2} y={y + 16} textAnchor="middle" className="cv-rl">{`Variants appear once the stretch in view is ${sizeOf(KNOWN)} or less. Click here to zoom in.`}</text></g>);
      y += 30;
    } else {
      const items = d.items.filter((x: Json) => vis(x.pos, x.end)), two = n === 2, names = copyNames(v), lane = 13, mid = 9, H = two ? 2 * lane + mid : lane + 4;
      title(`${who}'s variants`, d.shown === 'notable' ? `only those that change a protein or are classified in ClinVar${simple ? '' : ` (window > ${sizeOf(DETAIL)})`}: zoom in for all` : `${items.length} in view${two ? '' : ' · one copy'}`);
      if (d.density) {
        const { start, bin, counts } = d.density, mx = Math.max(1, ...counts.filter((c: number | null) => c != null));
        counts.forEach((c: number | null, i: number) => {
          const a = start + i * bin;
          if (!vis(a, a + bin)) return;
          if (c == null) add(<rect x={X(a).toFixed(1)} y={y} width={(bin * ppb).toFixed(1)} height={H} className="cv-locked" />);
          else if (c) add(<rect x={X(a).toFixed(1)} y={(y + H - H * c / mx).toFixed(1)} width={Math.max(1, bin * ppb - 0.5).toFixed(1)} height={(H * c / mx).toFixed(1)} className="cv-dens"><title>{`${c} variants in ${sizeOf(bin)}`}</title></rect>);
        });
      }
      add(two ? <><rect x="0" y={y} width={W} height={lane} className={`cv-lane${v.copy === 0 ? ' on' : ''}`} /><rect x="0" y={y + lane + mid} width={W} height={lane} className={`cv-lane${v.copy === 1 ? ' on' : ''}`} /></>
        : <rect x="0" y={y} width={W} height={H} className="cv-lane" />);
      if (d.locked.includes('health') && d.shown === 'all') for (const g of d.genes.filter((g: Json) => g.sensitive && vis(g.start - 2000, g.end + 2000)))
        add(<rect x={X(g.start - 2000).toFixed(1)} y={y} width={((g.end - g.start + 4001) * ppb).toFixed(1)} height={H} className="cv-locked"><title>{`Variants in ${g.symbol} stay hidden until health findings are unlocked`}</title></rect>);
      for (const m of (v.marks || []).filter(m => m.module === 'roh' && m.chrom === v.chrom && vis(m.start, m.end)))
        add(<rect x={X(m.start).toFixed(1)} y={y - 2} width={((m.end - m.start) * ppb).toFixed(1)} height={H + 4} className="cv-roh"><title>{`${m.label}: ${m.detail}`}</title></rect>);
      const focusable = items.length <= 60;
      for (const x of items) {
        const px = X(x.pos), w = Math.max(1.6, (x.end - x.pos + 1) * ppb), cx = px + Math.min(w, Math.max(ppb, 1.6)) / 2, plp = x.clinvar?.plp;
        const whole = x.zygosity !== 'het' || !two, cp = x.copy, big = x.impact === 'lof' || x.impact === 'protein' || plp;
        // on both copies: across both lanes; on one: in its lane, or astride the two where it is not known which
        const [ya, yb] = whole ? [y, y + H] : cp === 0 ? [y, y + lane] : cp === 1 ? [y + lane + mid, y + H] : [y + lane - 4, y + lane + mid + 4];
        const col = simple ? (plp ? 'var(--c4)' : 'var(--c3)') : plp ? 'var(--bad)' : IMPACT[x.impact][0];
        add(<g data-s={`v:${d.items.indexOf(x)}`} className={`cv-f cv-var${isSel('variant', x) ? ' on' : ''}${v.copy != null && two && !whole && cp != null && cp !== v.copy ? ' dim' : ''}`} role="button" {...tipProps(variantTip(x, names), focusable)}>
          <rect x={(cx - 5).toFixed(1)} y={y - 6} width={Math.max(10, w).toFixed(1)} height={H + 10} className="cv-hit" />
          {x.kind === 'ins' ? <path d={`M${(px + ppb).toFixed(1)},${ya}l-3.5,-5h7zM${(px + ppb).toFixed(1)},${ya}V${yb}`} style={{ stroke: col, fill: col }} className="cv-v" />
            : <rect x={px.toFixed(1)} y={ya} width={w.toFixed(1)} height={yb - ya} style={{ fill: col }} className={`cv-v${x.kind === 'del' ? ' del' : ''}${!whole && cp == null ? ' unk' : ''}`} />}
          {big && <circle cx={cx.toFixed(1)} cy={whole ? y - 1 : ya - 1} r="3.6" style={{ fill: col }} className="cv-vh" />}</g>);
      }
      if (two) add([0, 1].map(i => <Fragment key={i}><rect x="0" y={y + i * (lane + mid) + 1} width={names[i].length * 5.3 + 8} height={lane - 2} rx="3" className="cv-lnb" /><text x="3" y={y + i * (lane + mid) + 10} className="cv-ln">{names[i]}</text></Fragment>));
      y += H + 8;
      // how well each part was read
      if (d.reads) {
        title(simple ? 'How well this stretch was read' : 'Call confidence (PASS call, or reference block with depth ≥ 8)', '');
        for (const [a, b, st, dp] of d.reads) if (vis(a, b)) add(<rect x={X(Math.max(a, s0 - 1)).toFixed(1)} y={y} width={Math.max(0.6, (Math.min(b, e0 + 1) - Math.max(a, s0 - 1) + 1) * ppb).toFixed(1)} height="7" className={`cv-read cv-r-${st}`}>
          <title>{`${st === 'low' ? 'Read, but not confidently' : 'Read confidently'}${dp != null ? `: ${st === 'var' ? '' : 'at least '}${dp} reads` : ''}`}</title></rect>);
        add(<rect x="0" y={y} width={W} height="7" className="cv-read-frame" />);
        y += 13;
      }
      if (d.difficult?.lowmap_segdup.some(([a, b]: [number, number]) => vis(a, b))) {
        title(simple ? 'Hard to read reliably: nearly identical DNA exists elsewhere' : 'GIAB difficult: segmental duplication / low mappability', '');
        for (const [a, b] of d.difficult.lowmap_segdup) if (vis(a, b)) add(<rect x={X(a).toFixed(1)} y={y} width={Math.max(1, (b - a + 1) * ppb).toFixed(1)} height="5" className="cv-diff" />);
        y += 11;
      }
      // what is known about this stretch
      const cl = d.known ? d.known.clinvar.filter((k: Json) => vis(k.pos, k.pos) && (!simple || k.carried)) : [], gw = d.known ? d.known.gwas.filter((k: Json) => vis(k.pos, k.pos)) : [];
      if (gw.length) {
        title(simple ? 'Positions that large studies have linked to a trait' : 'GWAS Catalog associations (p < 5e-8)', simple ? 'each is a small statistical effect, not a prediction' : '');
        for (const k of gw) {
          const x = X(k.pos + 0.5);
          add(<g data-s={`w:${d.known.gwas.indexOf(k)}`} className={`cv-f cv-gw${isSel('gwas', k) ? ' on' : ''}`} role="button"
            {...tipProps(`${k.rsid || ''} ${k.trait}${k.risk_count != null ? ` · ${who}: ${k.risk_count} of the “${k.risk_allele}” allele` : ''}`.trim(), gw.length <= 40)}>
            <rect x={(x - 6).toFixed(1)} y={y - 1} width="12" height="13" className="cv-hit" /><path d={`M${x.toFixed(1)},${y}l4.5,5.5l-4.5,5.5l-4.5,-5.5z`} className={`cv-gwd${k.risk_count ? ' has' : ''}`} /></g>);
        }
        y += 17;
      }
      if (cl.length) {
        title(simple ? 'Classified in ClinVar as disease-causing, and carried' : `ClinVar pathogenic / likely pathogenic records${d.known.clinvar_records > d.known.clinvar.length ? ` (best-reviewed ${d.known.clinvar.length} of ${d.known.clinvar_records})` : ''}`, simple ? '' : 'filled: carried');
        for (const k of cl) {
          const x = X(k.pos + 0.5);
          add(<g data-s={`c:${d.known.clinvar.indexOf(k)}`} className={`cv-f cv-cl${isSel('known', k) ? ' on' : ''}`} role="button"
            {...tipProps(`${k.gene || ''} ${k.ref.length + k.alt.length > 12 ? k.type : `${k.ref}>${k.alt}`} · ${k.sig} ${'★'.repeat(k.stars)}${k.carried ? ' · carried' : ''}`.trim(), cl.length <= 40)}>
            <rect x={(x - 5).toFixed(1)} y={y - 1} width="10" height="12" className="cv-hit" /><path d={`M${x.toFixed(1)},${y}l4,9h-8z`} className={`cv-cld${k.carried ? ' has' : ''}`} /></g>);
        }
        y += 15;
      }
      if (!simple && d.structural?.length) {
        title('Structural and copy-number calls (Manta, Canvas): low confidence', '');
        d.structural.forEach((sv: Json, i: number) => {
          if (vis(sv.start, sv.end)) add(<g data-s={`s:${i}`} className="cv-f" role="button" {...tipProps(`${sv.caller} ${sv.type} ${sv.chrom}:${n0(sv.start)}–${n0(sv.end)} (${sizeOf(sv.end - sv.start + 1)})${sv.cn != null ? ` CN ${sv.cn}` : ''} ${sv.filter}`, true)}>
            <rect x={X(Math.max(sv.start, s0)).toFixed(1)} y={y} width={Math.max(3, (Math.min(sv.end, e0) - Math.max(sv.start, s0)) * ppb).toFixed(1)} height="7" rx="2" className="cv-sv" /></g>);
        });
        y += 13;
      }
    }
  }
  const H = Math.max(60, y + 4), q = v.seq;
  // the stretch whose letters are shown below (unless it is nearly all that is in view)
  const lens = d && q && vis(q.a, q.b) && Math.min(q.b, e0) - Math.max(q.a, s0) < 0.85 * sp;
  return <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="cv-svg" role="group" aria-label={d ? d.summary : 'Loading'}>
    {lens && <rect x={X(q.a).toFixed(1)} y={yTop - 6} width={Math.max(3, (q.b - q.a + 1) * ppb).toFixed(1)} height={y - yTop + 8} rx="3" className="cv-lens"><title>The DNA letters shown below</title></rect>}
    {parts}<rect className="cv-band-sel" ref={band} y="0" height={H} width="0" style={{ display: 'none' }} /></svg>;
}

// ------------------------------------------------------------------ the quick look (a dialog over any page)

// Opens the viewer over the page for anything that names a place: every element with data-cv (see Chip), by a click or,
// in a drawing, by Enter. data-cv-g: whose genome (else the person on screen); data-cv-nav: open it as a page instead.
export function QuickLook() {
  useApp('cv');
  useApp();
  const dlg = useRef<HTMLDialogElement>(null), heading = useRef<HTMLHeadingElement>(null), q = quick.now;
  useEffect(() => {
    const click = (e: MouseEvent) => {
      const b = (e.target as Element).closest?.<HTMLElement | SVGElement>('[data-cv]');
      if (!b) return;
      e.preventDefault();
      const t = b.dataset.cv!, genome = b.dataset.cvG;
      if (b.dataset.cvNav) location.hash = `#/chromosomes/${encodeURIComponent(t)}${genome ? `?genome=${encodeURIComponent(genome)}` : ''}`;
      else openChromosome(t, { genome, label: b.dataset.cvLabel });
    };
    const key = (e: KeyboardEvent) => { const b = (e.target as Element).closest?.('svg [data-cv]'); if (b && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); b.dispatchEvent(new MouseEvent('click', { bubbles: true })); } };
    document.addEventListener('click', click);
    document.addEventListener('keydown', key);
    return () => { document.removeEventListener('click', click); document.removeEventListener('keydown', key); };
  }, []);
  const ready = readyGenomes(), has = (id: string | undefined) => ready.some(g => g.id === id);
  const gid = !q ? null : has(q.genome) ? q.genome : S.viewing && has(S.viewing) ? S.viewing : has(person()?.id) ? person()!.id : ready[0]?.id;
  // The dialog follows quick.now, never the other way round: a browser can deliver a dialog's close event late, after
  // the next look has opened, so that event only reports a close the reader made (Esc), and only while it still holds.
  useEffect(() => {
    const d = dlg.current!;
    if (q && !gid) { closeChromosome(); toast('Add a genome first.'); }
    else if (q && !d.open) { d.showModal(); heading.current!.focus(); }  // the heading, not the first button: a screen reader says what opened
    else if (!q && d.open) d.close();
  }, [q, gid]);
  return <><Hatch />
    <dialog className="cv-dialog" ref={dlg} aria-label="Chromosome view" onClose={() => { if (!dlg.current!.open) closeChromosome(); }}
      onClick={e => { if (e.target === dlg.current) closeChromosome(); /* the backdrop */ }}>
      <h2 className="cv-dialog-title" tabIndex={-1} ref={heading}>Chromosome view</h2>
      <div className="cv-dialog-body">{q && gid && <Viewer key={q.n} genome={gid} target={q.target} label={q.label} host="dialog" onClose={closeChromosome} />}</div>
      <Tip />{/* the page's own tooltip is under a modal dialog */}
    </dialog></>;
}
