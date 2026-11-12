// Ask AI (bring your own provider): the conversation, the conversations saved before, the question form, and the AI
// settings.
import { useEffect, useRef, useState } from 'react';
import type { MouseEvent } from 'react';
import { aiAgreed, askConsents, askUnlock, stillLocked, unlockName, unlocksOf } from '../access.tsx';
import type { Unlock } from '../access.tsx';
import { AiOpts, Thread, aiChoice, newTurn, openConversation, streamAnswer } from '../ai.tsx';
import { S, aiWhere, api, emit, nameOf, person, post, readyGenomes, refreshGenomes, reload, store, toast, useApp, useLoad } from '../store.ts';
import type { Json } from '../store.ts';
import { Loaded } from '../ui.tsx';
import type { PageProps } from '../ui.tsx';

const EXAMPLES = ['What do my carrier results mean for having children?', 'Do I have variants linked to lactose intolerance?',
  'Which common medications could my genes affect?', 'Would our children more likely have brown or blue eyes?'];
// the exploratory mode (mendel/ai.py EXPLORE): hypotheses beyond the literature, tested with Mendel's statistics, with charts
const MODES: Record<string, [label: string, note: string, examples: string[]]> = {
  evidence: ['Evidence-based', 'Answers come from the genomes and the published literature, with sources.', EXAMPLES],
  exploratory: ['✦ Exploratory', 'The AI may also propose hypotheses that go beyond the published literature, reasoning from biology, genetics and population genetics, then tests them statistically on the genomes and shows its work in interactive charts. Treat its answers as ideas to investigate, not findings. Thorough or Expert depth gives it room to test.',
    ['What in my DNA could explain a tendency to migraine? Propose and test hypotheses.', 'Is my load of LDL cholesterol risk alleles unusual, and why might it be?',
      'Could my variants point to faster or slower caffeine metabolism? Test the idea.']],
};
const modeOf = (): string => Object.hasOwn(MODES, store.get('ai:mode') ?? '') ? store.get('ai:mode')! : 'evidence';

function askRun(question: string) {
  const who = S.ask.who || [];
  if (!who.length) return toast('Choose the genomes the AI may use');
  if (!aiAgreed(who, () => askRun(question))) return;  // e.g. people a link preselected: agreed in the Access menu, then asked
  // earlier answers go along only to the same provider, about the same people
  const prev = S.ask.turns.filter(t => t.answer && t.status === 'done' && t.who === who.join() && t.where === aiWhere()).slice(-3);
  const consents = askConsents(who), body = { question, ...consents, provider: S.aiStatus!.provider, ...aiChoice(), mode: modeOf(),
    history: prev.map(t => ({ q: t.q.slice(0, 2000), a: t.answer.slice(0, 8000) })) };
  S.ask.draft = '';
  streamAnswer('ask', { ...newTurn(question, who), mode: body.mode, needs: unlocksOf(consents), consents: () => askConsents(who) }, body);
}

// The conversations saved on this computer, newest first: each opens on this page (#/ask?c=<id>), to read, to go on
// with or to show someone. One whose questions used a section locked in this browser shows no title.
function Saved({ open }: { open: boolean }) {
  const v = useApp('saved'), [sure, setSure] = useState<string | null>(null), s = useLoad(() => api<Json[]>('/ai/conversations'), [v]);
  const remove = async (id: string) => {
    try {
      await api(`/ai/conversations/${id}`, { method: 'DELETE' });
      if (S.ask.id === id) {  // gone from the page too
        S.ask = { ...S.ask, turns: [], id: null };
        if (location.hash.includes(id)) location.hash = '#/ask'; else emit('ask');
      }
      emit('saved');
    } catch (e) { toast((e as Error).message); }
  };
  if (!s.data?.length) return null;
  return <details className="card saved" open={open}><summary>Saved conversations ({s.data.length})</summary>
    <ul className="saved-list">{s.data.map(c => {
      const names = (c.who || []).map(nameOf).join(' and '), here = c.id === S.ask.id;
      return <li key={c.id}><a href={`#/ask?c=${c.id}`}>{stillLocked(c.needs || []).length ? `🔒 A conversation about ${names}, locked in this browser` : c.title}</a>
        <span className="muted small"> · {names} · {c.questions} question{c.questions === 1 ? '' : 's'} · {new Date(c.updated).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}{here ? ' · open now' : ''}</span>
        {sure === c.id ? <> <span className="small">Delete it for good?</span><button type="button" className="linkish" onClick={() => remove(c.id)}>Delete</button>
          <button type="button" className="linkish" onClick={() => setSure(null)}>Keep</button></>
          : !(here && S.ask.running) && <button type="button" className="linkish" onClick={() => setSure(c.id)}>Delete</button>}</li>;
    })}</ul>
    <p className="muted small">Saved on this computer as you ask, with what the AI checked and its sources. Asking in one goes on with it.</p></details>;
}

export function AskPage({ q }: PageProps) {
  useApp();
  useApp('ask');
  const [settings, setSettings] = useState(0), box = useRef<HTMLTextAreaElement>(null), form = useRef<HTMLFormElement>(null), first = useRef(true), question = q.get('q') || '';
  const saved = q.get('c');
  const s = useLoad(async () => {
    await refreshGenomes();
    S.aiStatus = await api('/ai/status');  // loaded again after a change in the AI settings
    let locked: Unlock[] = [];
    if (saved && saved !== S.ask.id) {  // a saved conversation, opened where everything its questions used is unlocked
      const c = await api(`/ai/conversations/${encodeURIComponent(saved)}`).catch(() => null);
      if (!c) toast('That conversation is no longer saved');
      else if (!(locked = stillLocked(c.needs || [])).length) openConversation(c);
    } else if (first.current) {  // the people and question of an "Ask AI about this" link, or the person in the header
      const want = q.get('who') ? q.get('who')!.split(',') : S.ask.who || [person()?.id];
      S.ask.who = want.filter((id): id is string => readyGenomes().some(g => g.id === id));
      if (question) S.ask.draft = question;
    }
    first.current = false;
    emit();
    return locked;
  }, [S.rev]);
  if (s.error) return <><h1>Ask AI</h1><div className="callout bad">{s.error.message}</div></>;
  return <Loaded s={s}>{locked => {
    const st = S.aiStatus!, pv = st.providers[st.provider] || {}, ask = S.ask, mode = modeOf(), [, note, examples] = MODES[mode];
    const openSettings = (e: MouseEvent<HTMLAnchorElement>) => { e.preventDefault(); setSettings(n => n + 1); };  // drawn afresh each time, and scrolled to
    const draft = (v: string) => { ask.draft = v; emit('ask'); };
    const fresh = () => {  // a new conversation; the one on screen stays saved
      S.ask = { ...ask, turns: [], id: null };
      if (saved) location.hash = '#/ask';  // not to open the saved one again
      else { emit('ask'); box.current!.focus(); }
    };
    const pickWho = (id: string, on: boolean) => {
      if (on && !aiAgreed([id], () => pickWho(id, true))) return;
      S.ask.who = on ? [...new Set([...(S.ask.who || []), id])] : (S.ask.who || []).filter(x => x !== id);
      emit();
    };
    return <>
      <h1>Ask AI</h1>
      <p className="lead">Ask what a finding means, whether someone's DNA points to a trait, or what a couple's children could
        inherit. The AI looks the evidence up in the genomes you choose and in the scientific literature, and shows you what it checked.</p>
      {!pv.ready && <div className="callout warn"><b>Set up an AI provider first.</b> {pv.problem || ''} <a href="#" onClick={openSettings}>Open AI settings</a></div>}
      <Saved open={!ask.turns.length && !locked.length} />
      {locked.length > 0 && <div className="callout warn">This saved conversation used sections that are locked in this browser: {locked.map(unlockName).join('; ')}.
        It opens once they are unlocked here. <button type="button" className="btn small" onClick={() => askUnlock(locked, { close: true })}>Unlock and open it</button></div>}
      <Thread conv="ask" />
      <div className="card ask"><form id="ask-form" ref={form} onSubmit={e => { e.preventDefault(); if (!ask.running && ask.draft.trim()) askRun(ask.draft.trim()); }}>
        <label className="k" htmlFor="ask-q">Your question</label>
        <textarea id="ask-q" ref={box} rows={3} maxLength={4000} placeholder="e.g. Do I carry anything that affects how I process caffeine?" autoFocus={!!question}
          value={ask.draft} onChange={e => draft(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) form.current!.requestSubmit(); }} />
        <div className="pill-tabs">{examples.map(x => <a key={x} href="#" onClick={e => { e.preventDefault(); draft(x); box.current!.focus(); }}>{x}</a>)}</div>
        <div className="row ask-opts"><span className="k">Mode</span><div className="seg" role="radiogroup" aria-label="Mode">{Object.entries(MODES).map(([id, [label]]) =>
          <label key={id}><input type="radio" name="ask-mode" value={id} checked={id === mode} onChange={() => { store.set('ai:mode', id); emit(); }} /><span>{label}</span></label>)}</div></div>
        <p className={mode === 'evidence' ? 'muted small' : 'callout warn small'}>{note}</p>
        <fieldset className="ask-who"><legend>Genomes the AI may use <button type="button" className="linkish" popoverTarget="access">See what is withheld</button></legend>
          {readyGenomes().length ? readyGenomes().map(g => <label key={g.id} className="check">
            <input type="checkbox" value={g.id} checked={(S.ask.who || []).includes(g.id)} onChange={e => pickWho(g.id, e.target.checked)} /> {g.name}</label>)
            : <span className="muted">No genomes yet.</span>}
        </fieldset>
        <AiOpts id="ask" />
        <div className="row"><button className="btn" disabled={!pv.ready || !!ask.running}>Ask</button>
          <button type="button" className="btn ghost" hidden={!ask.turns.length || !!ask.running} onClick={fresh}>New conversation</button>
          <span className="spacer" /><span className="muted small">{pv.label || ''}</span> <a href="#" onClick={openSettings}>AI settings</a></div>
      </form></div>
      {settings > 0 && <AiSettings key={settings} close={() => setSettings(0)} />}
      <p className="footnote">How this works: your question, and the parts of the chosen genomes' results that the AI looks up (for
        example the variants in one gene), are sent to the AI provider you set up, under your own account and its terms. Genome
        files never leave this computer, and sections you have not unlocked in Mendel are withheld from the AI too. Literature
        searches send only search terms (people's names are removed) to Europe PMC; Claude's web searches run on Anthropic's
        servers. AI answers can be wrong and are not medical advice.</p>
    </>;
  }}</Loaded>;
}

function AiSettings({ close }: { close: () => void }) {
  const st = S.aiStatus!, a = st.providers.anthropic || {}, o = st.providers.openai || {};
  const [prov, setProv] = useState<string>(st.provider), [msg, setMsg] = useState(''), [base, setBase] = useState<string>(o.base_url || '');
  const [models, setModels] = useState<string>((o.models || []).map((m: Json) => m.id).join(', ')), [offered, setOffered] = useState<string[] | null>(null);
  const key = useRef<HTMLInputElement>(null), okey = useRef<HTMLInputElement>(null), card = useRef<HTMLDivElement>(null);
  useEffect(() => { card.current!.scrollIntoView({ behavior: 'smooth', block: 'start' }); }, []);
  const keyLine = (k: Json | undefined) => k?.source ? `Using a key ${k.source === 'environment' ? 'from the environment' : k.source === 'token' ? 'token from the environment' : 'saved in Mendel'}${k.hint ? ` (${k.hint})` : ''}.` : 'No key yet.';
  const save = async (body: Json) => {
    try { const r = await post('/ai/settings', body); toast(r.note || 'Saved'); close(); reload(); } catch (e) { setMsg((e as Error).message); }
  };
  const forget = async (p: string) => {
    if (!confirm('Remove this provider\'s saved settings and key from Mendel?')) return;
    try { await api(`/ai/settings?provider=${p}`, { method: 'DELETE' }); toast('Removed'); close(); reload(); } catch (e) { setMsg((e as Error).message); }
  };
  const list = async () => {
    try { setOffered((await post('/ai/models', { provider: 'openai', base_url: base.trim() })).models.slice(0, 60)); } catch (e) { setMsg((e as Error).message); }
  };
  const addModel = (id: string) => { const cur = models.split(',').map(x => x.trim()).filter(Boolean); if (!cur.includes(id)) setModels([...cur, id].join(', ')); };
  return <div className="card" ref={card}>
    <h2 style={{ marginTop: 0 }}>AI settings</h2>
    <p className="muted">Bring your own AI. Mendel works with your own Claude API key, or with any OpenAI-compatible provider: OpenAI,
      Google Gemini, Mistral, OpenRouter, Groq, or a model running on this computer with Ollama or LM Studio. Keys are kept in
      Mendel's data folder on this computer (readable only by you) and sent only to that provider.</p>
    <div className="seg" role="radiogroup" aria-label="Provider">{Object.entries<Json>(st.providers).map(([id, x]) => <label key={id}>
      <input type="radio" name="ai-prov" value={id} checked={id === prov} onChange={() => { setProv(id); if (x.ready) save({ provider: id }); }} />
      <span>{x.label}{x.ready ? ' ✓' : ''}</span></label>)}</div>
    <form className="ai-form" hidden={prov !== 'anthropic'} onSubmit={e => { e.preventDefault(); if (key.current) save({ provider: 'anthropic', key: key.current.value.trim() }); }}>
      <p>Claude by Anthropic, with web search for the literature, effort levels and progress notes. {a.missing ? '' : keyLine(a.key)}</p>
      {a.missing ? <div className="callout warn">{a.problem}</div> : <>
        <label className="k" htmlFor="ai-key">Anthropic API key</label>
        <div className="row"><input type="password" id="ai-key" ref={key} autoComplete="off" spellCheck="false" placeholder="sk-ant-…" style={{ flex: 1, minWidth: 240 }} />
          <button className="btn">Save and use Claude</button>
          {a.key?.source === 'saved' && <button type="button" className="btn ghost" onClick={() => forget('anthropic')}>Remove saved key</button>}</div>
        <p className="muted small">Create a key in the Claude Console (API keys). Usage is billed to that API account; the Ask page shows the cost of each answer.</p></>}
    </form>
    <form className="ai-form" hidden={prov !== 'openai'} onSubmit={e => { e.preventDefault(); save({ provider: 'openai', base_url: base.trim(), key: okey.current!.value.trim(), models }); }}>
      <p>Any provider that offers the OpenAI-compatible chat API with tool calling. {o.base_url ? keyLine(o.key) : ''}</p>
      <div className="row"><label className="k" htmlFor="ai-preset">Provider</label>
        <select id="ai-preset" defaultValue="" onChange={e => { if (e.target.value) setBase(e.target.value); }}><option value="">Choose…</option>
          {(o.presets || []).map((x: Json) => <option key={x.base_url} value={x.base_url}>{x.label}</option>)}</select></div>
      <label className="k" htmlFor="ai-base">API address</label>
      <input id="ai-base" type="text" value={base} onChange={e => setBase(e.target.value)} placeholder="https://api.openai.com/v1" style={{ width: '100%' }} />
      <label className="k" htmlFor="ai-okey">API key <span className="muted">(not needed for Ollama or LM Studio)</span></label>
      <input id="ai-okey" type="password" ref={okey} autoComplete="off" spellCheck="false" placeholder={o.key?.hint ? `saved ${o.key.hint} (leave empty to keep)` : ''} style={{ width: '100%' }} />
      <label className="k" htmlFor="ai-models">Models <span className="muted">(comma-separated model ids; the first is the default)</span></label>
      <div className="row"><input id="ai-models" type="text" value={models} onChange={e => setModels(e.target.value)} style={{ flex: 1, minWidth: 240 }} />
        <button type="button" className="btn ghost" onClick={list}>List the provider's models</button></div>
      <div className="pill-tabs">{offered && (offered.length ? offered.map(x => <a key={x} href="#" onClick={e => { e.preventDefault(); addModel(x); }}>{x}</a>)
        : <span className="muted">The provider listed no models.</span>)}</div>
      <p className="muted small">The model must support tool (function) calling. Literature comes from Mendel's own Europe PMC search; prices vary by provider, so answers show tokens instead of dollars.</p>
      <div className="row"><button className="btn">Save and use this provider</button>
        {o.base_url && <button type="button" className="btn ghost" onClick={() => forget('openai')}>Forget this provider</button>}</div>
    </form>
    <p className="muted">{msg}</p></div>;
}
