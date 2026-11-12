// Ask AI's conversations, shared by the Ask page ('ask') and the couple planner's panel ('plan'). An AI the user set up
// (their own Claude API key, or any OpenAI-compatible provider) looks evidence up through Mendel's tools; only what it
// looks up is sent, only for the people the viewer included (each with an AI consent), and sections the viewer has not
// unlocked stay withheld (enforced by the server, mendel/ai.py). A question streams in as NDJSON events, kept on the
// turn object; each turn shows what the AI checked, its answer with figures, where the genes and variants it names are on
// the chromosomes, and its sources.
import { memo, useLayoutEffect, useRef } from 'react';
import type { MouseEvent, ToggleEvent } from 'react';
import { aiAgreed, askConsents } from './access.tsx';
import type { Unlock } from './access.tsx';
import { AnswerMap, resolvePlaces } from './chromosomes.tsx';
import { Figure } from './figures.tsx';
import { NOTE, md, mdBlocks } from './md.ts';
import { linkAnswer } from './places.ts';
import type { Locus } from './places.ts';
import { S, aiWhere, emit, post, readyGenomes, store, toast, useApp } from './store.ts';
import type { Json } from './store.ts';
import { Badge, Boundary, Ext } from './ui.tsx';
import { clip } from './util.ts';

// a conversation (S.ask or S.plan), which is also the channel its turns repaint on
type Conv = 'ask' | 'plan';
// A question and its answer as the stream fills it in (onEvent). who: the genomes asked about, joined by commas; where:
// the provider asked (aiWhere); live: the text coming in; draft: the answer before the review; cites: url -> numbered
// citation; rev: bumped at each repaint; ui: the sections the reader opened or closed; job: the server's id for the
// question, to go on with it. Its steps, sources, figures, usage (spent) and summary (meta) come from the server's
// events and stay JSON. The page that asks adds the mode, the couple (key), the unlocks it was asked with (needs), the
// consents it goes on with, and what a 'planner' event does.
export interface AskTurn {
  q: string; who: string; where: string; steps: Json[]; live: string; answer: string; draft: string; reads: Json[];
  cites: Map<string, Json>; searched: number; status: 'running' | 'done' | 'error' | 'stopped' | 'refused'; meta: Json; rev: number;
  error?: string | null; job?: string | null; stop?: string | null; spent?: Json; unverified?: string[] | null; figs?: Json[];
  loci?: Locus[]; added?: string[]; ui?: Record<string, boolean>;
  mode?: string; key?: string; needs?: Unlock[]; consents: () => Json; onPlanner?: (item: Json) => void;
}

export const newTurn = (q: string, who: string[]): Omit<AskTurn, 'consents'> => ({ q, who: who.join(), where: aiWhere(), steps: [], live: '', answer: '', draft: '', reads: [], cites: new Map(),
  searched: 0, status: 'running', meta: {}, rev: 0 });

// the depth and model the pickers show (saved in this browser), shared by the Ask page and the couple planner's panel
export function aiChoice(): { depth: string; model: string | undefined } {
  const st = S.aiStatus!, pv = st.providers[st.provider] || {}, models = pv.models || [];
  const d = store.get('ai:depth'), want = store.get(`ai:model:${st.provider}`) || pv.default_model;
  return { depth: st.depths.some((x: Json) => x.id === d) ? d : st.default_depth, model: models.some((m: Json) => m.id === want) ? want : models[0]?.id };
}
export function AiOpts({ id }: { id: string }) {
  useApp();
  const st = S.aiStatus!, pv = st.providers[st.provider] || {}, models = pv.models || [], { depth, model } = aiChoice();
  const d = st.depths.find((x: Json) => x.id === depth) || st.depths[0], m = models.find((x: Json) => x.id === model);
  return <>
    <div className="row ask-opts"><span className="k">Depth</span>
      <div className="seg" role="radiogroup" aria-label="Depth">{st.depths.map((x: Json) => <label key={x.id} title={x.note}>
        <input type="radio" name={`${id}-depth`} value={x.id} checked={x.id === depth} onChange={() => { store.set('ai:depth', x.id); emit(); }} /><span>{x.label}</span></label>)}</div>
      {models.length > 0 && <><label className="k" htmlFor={`${id}-model`}>Model</label>
        <select id={`${id}-model`} value={model} onChange={e => { store.set(`ai:model:${st.provider}`, e.target.value); emit(); }}>
          {models.map((x: Json) => <option key={x.id} value={x.id}>{x.label}</option>)}</select></>}</div>
    <p className="muted">{d.note}. {pv.priced ? `Stops at about $${d.cap} of API credit.` : `Up to ${d.tools} genome look-ups.`}{m?.note ? ` ${m.label}: ${m.note}.` : ''}</p>
  </>;
}

// ------------------------------------------------------------------ streaming

// streams one answer into a conversation (S.ask or S.plan); the turn's own Stop button aborts it
export async function streamAnswer(conv: Conv, t: AskTurn, body: Json): Promise<void> {
  const c = S[conv];
  let i = c.turns.indexOf(t);  // a turn that goes on (body.resume) streams into its own card
  if (i < 0) {
    i = c.turns.push(t) - 1;
    requestAnimationFrame(() => {  // drawn by now: into view, clear of the sticky top bar however it wraps
      const el = document.getElementById(`${conv}-turn-${i}`);
      if (el && conv === 'ask') el.style.scrollMarginTop = `${document.querySelector<HTMLElement>('.top')!.offsetHeight + 16}px`;
      el?.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    });
  }
  Object.assign(t, { status: 'running', error: null });
  const ctrl = c.running = new AbortController();
  let frame = 0;
  const paint = () => { frame = 0; t.rev++; emit(conv); };
  paint();
  try {
    const r = await fetch('/api/ai/ask', { method: 'POST', signal: ctrl.signal, headers: { 'X-Mendel': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!r.ok) { let m = r.statusText; try { m = (await r.json()).error || m; } catch { /* not JSON */ } if (r.status === 404) t.job = null; throw new Error(m); }
    const reader = r.body!.getReader(), dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let n;
      while ((n = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, n), e = line.trim() && JSON.parse(line);
        buf = buf.slice(n + 1);
        if (!e) continue;
        onEvent(t, e);
        if (e.type === 'job' && conv === 'ask') save(c as typeof S.ask);  // the question has started
      }
      if (!frame) frame = requestAnimationFrame(paint);
    }
    if (t.status === 'running') { t.status = t.answer ? 'done' : 'error'; if (!t.answer) t.error = 'The answer stopped unexpectedly.'; }
  } catch (e: any) {
    ctrl.abort();  // a broken stream is closed too, so Mendel stops the question at its next step, ready to go on
    t.status = e.name === 'AbortError' ? 'stopped' : 'error';
    // TypeError: the browser lost the stream (Safari: "Error in input stream", Chrome: "network error")
    if (e.name !== 'AbortError') t.error = e.name === 'TypeError' ? `The connection to Mendel was lost (${e.message}).` : e.message;
    if (!t.answer && t.live) { t.answer = t.live; t.live = ''; }
  }
  c.running = null;
  cancelAnimationFrame(frame);
  paint();
  if (await resolvePlaces(t)) paint();  // the genes and variants the answer names beyond what the AI looked up
  if (conv === 'ask') save(c as typeof S.ask);
}

// ------------------------------------------------------------------ saved conversations

// The Ask page's conversation is saved on this computer (data/ai/conversations, mendel/ai.py) when a question has
// started and again when its answer has ended, and opened again from the page's list (#/ask?c=<id>) to read, to go on
// with or to show someone. Each question keeps the unlocks it was asked with (needs): a saved conversation opens only
// where all of them are unlocked, as its answers may tell of any of them.
async function save(c: typeof S.ask): Promise<void> {
  c.id ||= crypto.randomUUID();
  const needs = new Map(c.turns.flatMap(t => t.needs || []).map(u => [u.join(), u]));
  const turns = c.turns.map(t => ({ ...t, live: '', answer: t.answer || t.live, status: t.status === 'running' ? 'stopped' : t.status, cites: [...t.cites.values()] }));
  try {
    await post(`/ai/conversations/${c.id}`, { who: [...new Set(c.turns.flatMap(t => t.who.split(',')))], needs: [...needs.values()], turns });
    emit('saved');
  } catch (e) { toast(`The conversation could not be saved: ${(e as Error).message}`); }
}

// a saved conversation (GET /api/ai/conversations/<id>) on the Ask page, in place of the one there (which stops, saved
// where it stopped)
export function openConversation(c: Json): void {
  S.ask.running?.abort();
  S.ask = { id: c.id, who: c.who.filter((id: string) => readyGenomes().some(g => g.id === id)), running: null, draft: '',
    turns: c.turns.map((t: Json) => ({ ...t, rev: 0, cites: new Map((t.cites || []).map((x: Json) => [x.url, x])), consents: () => askConsents(t.who.split(',')) })) };
  emit('ask');
  emit();
}

function onEvent(t: AskTurn, e: Json) {
  const last = () => t.steps[t.steps.length - 1];
  switch (e.type) {
    case 'text': t.live += e.text; break;
    case 'note_start': t.steps.push({ kind: 'note', text: '' }); break;
    case 'note': if (last()?.kind !== 'note') t.steps.push({ kind: 'note', text: '' }); last().text += e.text; break;
    case 'tool': t.steps.push({ kind: 'tool', text: e.label }); break;
    case 'tool_done': {
      const s = [...t.steps].reverse().find(x => x.kind === 'tool' && !x.done);
      if (s) Object.assign(s, { done: true, error: e.error, detail: e.summary });
      for (const p of e.papers || []) if (p.read && p.url && !t.reads.some(y => y.url === p.url)) t.reads.push(p);
      break;
    }
    case 'web': t.steps.push({ kind: 'web', done: true, text: e.name === 'web_search' ? `Searched the web for “${e.input?.query || ''}”`
      : e.name === 'web_fetch' ? `Read ${e.input?.url || 'a web page'}` : 'Filtered the search results' }); break;
    case 'sources':
      if (e.kind === 'search') t.searched += e.items.length;
      else for (const x of e.items) if (!t.reads.some(y => y.url === x.url)) t.reads.push(x);
      break;
    case 'cite':
      for (const x of e.refs) if (!t.cites.has(x.url)) t.cites.set(x.url, { n: t.cites.size + 1, ...x });
      t.live += e.refs.map((x: Json) => ` [${t.cites.get(x.url)!.n}](${x.url})`).join('');
      break;
    case 'turn':
      if (e.kind === 'final') { t.answer = t.live; t.stop = e.stop; }
      else if (t.live.trim()) t.steps.push({ kind: 'note', text: t.live.trim() });
      t.live = '';
      break;
    case 'phase':
      if (e.phase === 'review') { t.draft = t.answer; t.answer = ''; t.steps.push({ kind: 'phase', text: 'Reviewing the draft: re-checking every claim against the evidence and the sources' }); }
      else t.steps.push({ kind: 'phase', text: e.reason || 'The review pass was skipped.' });
      break;
    case 'refusal': t.status = 'refused'; t.error = e.reason; break;
    case 'error': t.status = 'error'; t.error = e.reason; break;
    case 'usage': t.spent = e; break;
    case 'unverified': t.unverified = e.links; break;
    case 'planner': t.onPlanner?.(e.item); (t.added ||= []).push(e.item.trait); break;  // a trait added to the couple planner
    case 'figure': (t.figs ||= []).push({ n: e.n, ...e.figure }); break;
    case 'loci': {  // where the genes and variants of a look-up are, for the links and the map of the answer
      const have = new Set((t.loci ||= []).map(x => x.label));
      for (const x of e.items) if (!have.has(x.label)) { have.add(x.label); t.loci.push(x); }
      break;
    }
    case 'job':  // this question's id, to go on with it if it stops; going on, it writes its answer anew
      t.job = e.id;
      if (e.resumed) {
        Object.assign(t, { answer: '', live: '', stop: null, unverified: null });
        t.steps.push({ kind: 'phase', text: 'Went on from where it stopped, with everything it had found' });
      }
      break;
    case 'done': t.meta = e; if (t.status === 'running') t.status = 'done'; break;
  }
}

// go on with a question that stopped (an error, a lost connection, Stop): Mendel kept its transcript for an hour
function resumeAnswer(conv: Conv, i: number) {
  const c = S[conv], t = c?.turns[i];
  if (!t?.job || c.running || !aiAgreed(t.who.split(','), () => resumeAnswer(conv, i))) return;
  streamAnswer(conv, t, { resume: t.job, provider: S.aiStatus?.provider, ...t.consents() });
}

const FIG_MARK = /^[ \t]*\{\{figure (\d+)\}\}[ \t]*$/gm;
// copy an answer as formatted text for notes, emails or documents, with its Markdown as the plain text (without the
// explanations of its numbers, which are for the page)
function copyAnswer(answer: string) {
  const done = () => toast('Answer copied'), failed = () => toast('Could not copy the answer'), a = answer.replace(NOTE, '$1');
  const html = md(a.replace(FIG_MARK, '')).replace(/\{\{figure (\d+)\}\}/g, 'Figure $1'), blob = (s: string, type: string) => new Blob([s], { type });
  try {  // created and written in the click itself: Safari allows the clipboard only there
    (window.ClipboardItem ? navigator.clipboard.write([new ClipboardItem({ 'text/html': blob(html, 'text/html'), 'text/plain': blob(a, 'text/plain') })])
      : navigator.clipboard.writeText(a)).then(done, failed);
  } catch { failed(); }
}

// ------------------------------------------------------------------ the conversation on screen

// a {{figure N}} inside a sentence becomes a link that scrolls to the figure (not a #hash: that is the page's route)
const figureRefs = (html: string, conv: Conv, i: number) => html.replace(/\{\{figure (\d+)\}\}/g, (_m, n) => `<a href="#" data-fig-ref="fig-${conv}-${i}-${n}">Figure ${n}</a>`);
const toFigure = (e: MouseEvent<HTMLDivElement>) => {
  const a = (e.target as Element).closest<HTMLElement>('[data-fig-ref]');
  if (a) { e.preventDefault(); document.getElementById(a.dataset.figRef!)?.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
};
// a run of an answer: its HTML, or a figure it places between two runs
type Run = { html: string; fig?: undefined } | { fig: Json; html?: undefined };
// the answer as runs of Markdown and the figures it places on lines of their own ({{figure N}}); ids: those placed
function placeFigures(src: string, figs: Json[], conv: Conv, i: number) {
  const ids = new Set<number>(), chunks: Run[] = [];
  let html = '';
  for (const b of mdBlocks(String(src || '').replace(FIG_MARK, '\n\n{{figure $1}}\n\n'))) {
    const n = b.match(/^<p>\{\{figure (\d+)\}\}<\/p>$/)?.[1], f = n && figs.find(x => x.n === +n);
    if (n && (!f || ids.has(f.n))) continue;  // not drawn (yet), or placed already
    if (!f) { html += b; continue; }
    if (html) chunks.push({ html: figureRefs(html, conv, i) });
    html = '';
    ids.add(f.n);
    chunks.push({ fig: f });
  }
  if (html) chunks.push({ html: figureRefs(html, conv, i) });
  return { chunks, ids };
}
// while it streams, the cursor sits at the end of the text: inside the last paragraph, item or code block
const caret = (h: string) => h.replace(/(?:<\/(?:p|li|ul|ol|h[34]|blockquote|code|pre)>)*$/, '<span class="caret" aria-hidden="true"></span>$&');
const Caret = () => <span className="caret" aria-hidden="true" />;

export function Thread({ conv }: { conv: Conv }) {
  useApp(conv);
  return <div id={`${conv}-thread`}>{S[conv].turns.map((t, i) => <Turn key={i} t={t} i={i} conv={conv} rev={t.rev} st={S.aiStatus} />)}</div>;
}

// one question and its answer; it re-renders when the stream repaints it (rev)
const Turn = memo(function Turn({ t, i, conv, st }: { t: AskTurn; i: number; conv: Conv; rev: number; st: Json | null }) {
  const log = useRef<HTMLOListElement>(null), tail = useRef(true), drawn = useRef<Record<string, boolean>>({});
  // the steps log keeps following the newest step, unless the reader scrolled back in it
  useLayoutEffect(() => { if (log.current && tail.current) log.current.scrollTop = log.current.scrollHeight; });
  // sections the reader opened or closed stay that way (a toggle event that only follows what was drawn is not theirs)
  const open = (k: string, dflt: boolean) => (drawn.current[k] = (t.ui && k in t.ui) ? t.ui[k] : dflt);
  const keep = (k: string) => (e: ToggleEvent<HTMLDetailsElement>) => { if (e.currentTarget.open !== drawn.current[k]) (t.ui ||= {})[k] = e.currentTarget.open; };
  const icon = (s: Json) => s.kind === 'tool' ? (!s.done ? <span className="spin" /> : s.error ? '!' : '✓') : s.kind === 'web' ? '↗' : s.kind === 'phase' ? '↻' : '·';
  const tools = t.steps.filter(s => s.kind === 'tool').length, web = t.steps.filter(s => s.kind === 'web').length;
  const running = t.status === 'running', body = t.answer || t.live, streaming = !t.answer;
  const { chunks, ids } = placeFigures(body, t.figs || [], conv, i), rest = (t.figs || []).filter(f => !ids.has(f.n));
  const m = t.meta || {}, u = m.usage || {}, pv = st?.providers?.[m.provider] || {};
  const cost = m.usage ? [(pv.models || []).find((x: Json) => x.id === m.model)?.label || m.model, (st?.depths || []).find((d: Json) => d.id === m.depth)?.label,
    `${Math.floor(m.seconds / 60)}:${String(m.seconds % 60).padStart(2, '0')} min`, `${m.tools} genome look-up${m.tools === 1 ? '' : 's'}`,
    u.searches ? `${u.searches} web search${u.searches === 1 ? '' : 'es'}` : '',
    m.priced ? `≈ $${(u.cost || 0).toFixed(2)}` : `${((u.input || 0) + (u.cache_read || 0) + (u.cache_write || 0)).toLocaleString()} tokens in, ${(u.output || 0).toLocaleString()} out`,
    m.fallback ? 'answered by a fallback model after a refusal' : ''].filter(Boolean).join(' · ') : '';
  // sources: the answer's own links, Claude's search citations, and the pages and papers it read
  const linked = [...(t.answer || '').matchAll(/\[([^\]]+)\]\((https?:\/\/(?:[^\s()]|\([^\s()]*\))+)\)/g)].filter(x => !/^\d+$/.test(x[1])).map(x => ({ title: x[1], url: x[2] }));
  const refs = [...new Map([...linked, ...t.cites.values(), ...t.reads].map(x => [x.url, x])).values()].filter(x => /^https?:\/\//i.test(x.url));
  const un = t.unverified || [], one = un.length === 1, copy = t.answer && !running;
  const fig = (f: Json) => <Figure key={f.n} f={f} id={`fig-${conv}-${i}-${f.n}`} />;
  // the first mention of each gene and variant opens it on its chromosome; the map lists the same places (said). They
  // are extras: a fault in them leaves the answer as it is
  const said = new Set<string>(), who = t.who.split(',')[0], link = (h: string) => { try { return linkAnswer(h, t.loci, who, said); } catch { return h; } };
  const runs: Run[] = chunks.map(c => c.fig ? c : { html: link(c.html) });
  return <div className="card ask-turn" id={`${conv}-turn-${i}`}>
    <div className="ask-q">{t.q}</div>
    {t.mode === 'exploratory' && <p className="small"><Badge kind="warn">✦ Exploratory: hypotheses beyond the literature, tested on the genomes</Badge></p>}
    {t.steps.length ? <details className="steps" open={open('steps', running)} onToggle={keep('steps')}>
      <summary>{running ? <><span className="spin" /> Working</> : 'What the AI checked'} · {tools} genome look-up{tools === 1 ? '' : 's'}{web ? ` · ${web} web step${web === 1 ? '' : 's'}` : ''}{running && t.spent?.priced ? ` · ≈ $${t.spent.cost.toFixed(2)} so far` : ''}</summary>
      <ol ref={log} onScroll={e => { const l = e.currentTarget; tail.current = l.scrollTop + l.clientHeight > l.scrollHeight - 12; }}>
        {t.steps.filter(s => s.text).map((s, k) => <li key={k} className={`${s.kind}${s.error ? ' err' : ''}`}><span className="ico">{icon(s)}</span>
          <span>{s.kind === 'note' ? clip(s.text, 400) : s.text}{s.detail && <small className="muted"> — {clip(s.detail, 180)}</small>}</span></li>)}</ol></details>
      : running ? <p className="muted"><span className="spin" /> Thinking…</p> : null}
    {t.draft && <details open={open('draft', false)} onToggle={keep('draft')}><summary>Draft before the review</summary>
      <div className="answer" onClick={toFigure} dangerouslySetInnerHTML={{ __html: figureRefs(md(t.draft), conv, i) }} /></details>}
    {!!t.added?.length && <p className="callout good small">Added to the planner: {t.added.join(', ')}</p>}
    {body && <div className="answer" onClick={toFigure}>
      {runs.map((c, k) => c.fig ? fig(c.fig) : <div key={`h${k}`} className="md" dangerouslySetInnerHTML={{ __html: streaming && k === runs.length - 1 ? caret(c.html) : c.html }} />)}
      {streaming && (!runs.length || runs.at(-1)!.fig) && <Caret />}</div>}
    {t.answer && !running && <Boundary quiet><AnswerMap loci={t.loci} said={said} who={who} open={open('map', true)} onToggle={keep('map')} /></Boundary>}
    {rest.length > 0 && <div className="figs">{body && <h3>{ids.size ? 'More figures' : 'Figures'}</h3>}{rest.map(fig)}</div>}
    {running && <div className="row turn-foot"><button type="button" className="btn ghost small" onClick={() => S[conv].running?.abort()}>Stop</button></div>}
    {t.stop === 'max_tokens' && <div className="callout warn">The answer reached the length limit and may be cut off.</div>}
    {t.stop === 'turn_limit' && <div className="callout warn">The AI used all its steps for this depth before finishing; the answer may be incomplete.</div>}
    {t.error && <div className={`callout ${t.status === 'refused' ? 'warn' : 'bad'}`}>{t.error}</div>}
    {t.status === 'stopped' && <div className="callout warn">Stopped.</div>}
    {t.job && (t.status === 'error' || t.status === 'stopped') && <div className="row resume">
      <button type="button" className="btn small" onClick={() => resumeAnswer(conv, i)}>Continue where it stopped</button>
      <span className="muted small">It keeps everything it found and checked so far, and the rest of its budget.</span></div>}
    {un.length > 0 && <div className="callout warn">{one ? 'This link was' : 'These links were'} not retrieved while writing the answer, so the AI may have cited {one ? 'it' : 'them'} from memory.
      Check before relying on {one ? 'it' : 'them'}: {un.map((x, k) => <span key={k}>{k > 0 && ', '}<Ext href={x}>{clip(x, 70)}</Ext></span>)}</div>}
    {refs.length > 0 && <details open={open('refs', false)} onToggle={keep('refs')}><summary>Sources the AI cited or read ({refs.length})</summary>
      <ol className="refs">{refs.map(x => <li key={x.url}><Ext href={x.url}>{x.title || x.url}</Ext></li>)}</ol></details>}
    {(copy || cost) && <div className="row turn-foot">{copy && <button type="button" className="btn ghost small" onClick={() => copyAnswer(t.answer)}>Copy answer</button>}
      <span className="muted small">{cost}</span></div>}
    {t.status === 'done' && <p className="footnote">{t.mode === 'exploratory' ? 'An exploratory answer: its hypotheses go beyond established science, and tests on one genome or one family have little power. Treat them as ideas to check, not findings. ' : ''}
      AI answers can be wrong. Check the evidence above, and confirm anything health-related with a clinician or genetic counsellor.</p>}
  </div>;
});
