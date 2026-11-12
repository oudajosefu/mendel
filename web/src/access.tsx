// The Access menu in the top bar: what is unlocked for each genome, between genomes and for couples, and so what Ask AI
// may read. A locked section is hidden on the pages and withheld from the AI (mendel/ai.py enforces the same consents on
// the server). Unlocking asks, in this menu, for the same agreement as the section's own gate: never a browser dialog,
// as embedded browsers (the desktop app's among them) dismiss window.confirm() at once. S.accAsk = {items: [[id,
// section]], done, close, origin}: unlocks waiting for "I understand"; done runs once they are granted; close: the menu
// opened just to ask; origin: the control to go back to.
import { useLayoutEffect, useRef } from 'react';
import type { ChangeEvent } from 'react';
import { S, AI_GATES, aiConsent, aiWhere, emit, nameOf, person, readyGenomes, reload, store, useApp } from './store.ts';
import type { Json } from './store.ts';
import { Badge, GATES } from './ui.tsx';

// an unlock: a genome (a couple's two joined by '+', or 'all' for the shared ones) and a section
export type Unlock = [id: string, section: string];
const ACCESS: [key: string, label: string][] = [['ai', 'Ask AI'], ['health', 'Health findings'], ['apoe', 'APOE'], ['prs', 'Polygenic scores'], ['roh', 'Homozygosity']];
const SHARED: [key: string, label: string][] = [['family', 'Family comparisons'], ['couple', 'Couple planner']];
const COUPLE_ACCESS = ACCESS.slice(1, 4);  // what the couple planner unlocks for two partners together
const LABEL = Object.fromEntries([...ACCESS, ...SHARED]);
export const bothOrders = (id: string): string[] => { const [a, b] = id.split('+'); return [`${a}+${b}`, `${b}+${a}`]; };
const accOn = (id: string, k: string) => k === 'ai' ? aiConsent(id) : (id.includes('+') ? bothOrders(id) : [id]).some(x => store.get(`consent:${x}:${k}`) === '1');
const askWho = () => (S.ask.who || [person()?.id]).filter((id): id is string => S.genomes.some(g => g.id === id && g.status === 'ready'));
const grantKey = (id: string, k: string) => k === 'ai' ? `consent:${id}:ai:${aiWhere()}` : `consent:${id}:${k}`;
// everything the menu lists that is still locked (what Accept all unlocks)
const accLocked = (): Unlock[] => [...readyGenomes().flatMap(g => ACCESS.map(([k]): Unlock => [g.id, k])), ...SHARED.map(([k]): Unlock => ['all', k]),
  ...accCouples(askWho()).flatMap(id => COUPLE_ACCESS.map(([k]): Unlock => [id, k]))].filter(([id, k]) => !accOn(id, k));

// couples worth listing: the two genomes Ask AI uses, the couple on screen, and any couple with something unlocked;
// keyed father+mother, as the couple planner keys them
function accCouples(who: string[]): string[] {
  const out = new Set<string>(), male = (id: string) => S.genomes.find(g => g.id === id)?.sex?.call === 'male';
  const add = (a: string, b: string) => { if (a !== b && [a, b].every(x => S.genomes.some(g => g.id === x))) out.add(male(b) && !male(a) ? `${b}+${a}` : `${a}+${b}`); };
  if (who.length === 2) add(...(who as [string, string]));
  if (S.viewing?.includes('+')) add(...(S.viewing.split('+') as [string, string]));
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const m = localStorage.key(i)!.match(/^consent:([\w-]+)\+([\w-]+):(?:health|apoe|prs)$/);
      if (m && store.get(m[0]) === '1') add(m[1], m[2]);
    }
  } catch { /* no storage: nothing unlocked */ }
  return [...out];
}

// what Ask AI cannot read for the genomes it is set to use: [label, the people it is locked for ([] = shared)]
const withheld = (who: string[]) => [...ACCESS.map(([k, l]): [string, string[]] => [l, who.filter(id => !accOn(id, k)).map(nameOf)]).filter(([, p]) => p.length),
  ...(who.length ? SHARED.filter(([k]) => !accOn('all', k)).map(([, l]): [string, string[]] => [l, []]) : [])];
const lockedCount = (missing: [string, string[]][]) => missing.reduce((s, [, p]) => s + (p.length || 1), 0);

// the people and unlocks a question is asked with (built again when it goes on: Mendel checks nothing was locked since)
const aiPeople = (who: string[]) => Object.fromEntries(who.map(id => [id, [...(aiConsent(id) ? ['ai'] : []), ...AI_GATES.filter(k => store.get(`consent:${id}:${k}`) === '1')]]));
export const askConsents = (who: string[]): Json => ({ people: aiPeople(who), family: store.get('consent:all:family') === '1', couple: store.get('consent:all:couple') === '1',
  couple_prs: who.length === 2 && bothOrders(who.join('+')).some(k => store.get(`consent:${k}:prs`) === '1') });
export const planConsents = (who: string[], key: string): Json => ({ people: aiPeople(who), family: store.get('consent:all:family') === '1', couple: true,
  couple_gates: ['prs', 'health', 'apoe'].filter(k => bothOrders(key).some(x => store.get(`consent:${x}:${k}`) === '1')) });

// What a question asked with these consents may have read, as unlocks (Ask AI's own agreement aside): a saved
// conversation opens only where all of them are unlocked (stillLocked).
export const unlocksOf = (c: Json): Unlock[] => [...Object.entries<string[]>(c.people || {}).flatMap(([id, ks]) => ks.filter(k => k !== 'ai').map((k): Unlock => [id, k])),
  ...SHARED.filter(([k]) => c[k]).map(([k]): Unlock => ['all', k]), ...(c.couple_prs ? [[Object.keys(c.people).join('+'), 'prs'] as Unlock] : [])];
export const stillLocked = (us: Unlock[]): Unlock[] => us.filter(([id, k]) => !accOn(id, k));
export const unlockName = ([id, k]: Unlock): string => `${LABEL[k]}${id === 'all' ? '' : ` (${id.split('+').map(nameOf).join(' and ')})`}`;

export function askUnlock(items: Unlock[], opts: { done?: () => void; close?: boolean; origin?: string } = {}): void {
  const el = document.getElementById('access')!;
  S.accAsk = { items, ...opts };
  if (!el.matches(':popover-open')) el.showPopover();
  emit();
}
// Ask AI may use these genomes once each has agreed (per provider); otherwise ask in the menu and go on with done
export function aiAgreed(ids: string[], done: () => void): boolean {
  const missing = ids.filter(id => !aiConsent(id));
  if (missing.length) askUnlock(missing.map(id => [id, 'ai']), { done, close: true });
  return !missing.length;
}

export function AccessButton() {
  useApp();
  const n = lockedCount(withheld(askWho()));
  return <button type="button" className="access-btn" id="access-btn" popoverTarget="access" title="See and change what is unlocked, and what Ask AI may read"
    aria-label={`Access: ${n ? `${n} locked for Ask AI` : 'nothing locked for Ask AI'}`}>
    <span aria-hidden="true">{n ? '🔒' : '🔓'}</span> Access{n > 0 && <> <b>{n} locked</b></>}</button>;
}

export function Access() {
  useApp();
  const ref = useRef<HTMLDivElement>(null), back = useRef<string | null>(null);
  useLayoutEffect(() => { if (S.accAsk) ref.current!.querySelector<HTMLElement>('[data-acc-yes]')?.focus(); }, [S.accAsk]);
  useLayoutEffect(() => {  // after an agreement the keyboard goes back to the control it was asked from
    if (back.current == null) return;
    (ref.current!.querySelector<HTMLElement>(back.current) || ref.current!.querySelector<HTMLElement>('[data-acc]'))?.focus();
    back.current = null;
  });
  const answer = (yes: boolean) => {
    const ask = S.accAsk!;
    S.accAsk = null;
    if (yes) for (const [id, k] of ask.items) store.set(grantKey(id, k), '1');
    if (ask.close) ref.current!.hidePopover();
    else back.current = ask.origin || '';
    if (!yes || ask.items.every(([, k]) => k === 'ai')) emit(); else reload();  // Ask AI's agreement changes no page
    if (yes) ask.done?.();
  };
  const change = (id: string, k: string) => (e: ChangeEvent<HTMLInputElement>) => {
    if (e.target.checked) return askUnlock([[id, k]], { origin: `[data-acc="${k}"][data-id="${CSS.escape(id)}"]` });
    for (const x of id.includes('+') ? bothOrders(id) : [id]) store.del(grantKey(x, k));  // locking needs no agreement
    if (k === 'ai' && S.ask.who) S.ask.who = S.ask.who.filter(x => x !== id);
    reload();  // the page shows or hides the section
  };

  const who = askWho(), pv = S.aiStatus?.providers?.[S.aiStatus.provider], missing = withheld(who), n = lockedCount(missing);
  const couples = accCouples(who), pair = who.length === 2 ? bothOrders(who.join('+')) : [], locked = accLocked();
  // highlighted: locked and read by Ask AI's next question (of a couple's unlocks, the Ask page sends only 'prs')
  const row = (id: string, title: string, gates: [string, string][], used: boolean) => <div className="acc-row" key={id}>
    {title && <div className="acc-who"><b>{title}</b>{used && id !== 'all' && <> <Badge kind="info">✦ used by Ask AI</Badge></>}</div>}
    <div className="acc-gates">{gates.map(([k, l]) =>
      <label key={k} className={`acc-gate${used && !accOn(id, k) && (k === 'prs' || !id.includes('+')) ? ' off' : ''}`}>
        <input type="checkbox" data-acc={k} data-id={id} checked={accOn(id, k)} onChange={change(id, k)} aria-label={title ? `${title}: ${l}` : l} />
        {' '}{l}{k === 'ai' && pv && <> <small className="muted">({pv.label})</small></>}</label>)}</div></div>;
  const names = who.map(nameOf).join(' and ');
  return <div id="access" className="access" popover="auto" role="dialog" aria-labelledby="access-title" ref={ref}
    onToggle={e => { if (e.newState === 'closed') S.accAsk = null; /* a request left unanswered is dropped */ emit(); }}>
    <div className="acc-head"><h2 id="access-title">Access</h2>
      <button type="button" className="t-x" popoverTarget="access" popoverTargetAction="hide" aria-label="Close">×</button></div>
    {S.accAsk ? <Agreement items={S.accAsk.items} answer={answer} /> : <>
      <p className="muted small">What Mendel shows, and what Ask AI may read. A locked section stays hidden on the pages and is withheld from the AI. Saved in this browser; changes apply from the next question.</p>
      {locked.length > 0 && <div className="row acc-all">
        <button type="button" className="btn small" data-acc-all onClick={() => askUnlock(accLocked(), { origin: '[data-acc-all]' })}>Accept all</button>
        <span className="muted small">Unlock all {locked.length} locked sections below, after one agreement.</span></div>}
      {who.length > 0 && <div className={`callout ${n ? 'warn' : 'good'} small`}>{n
        ? <><b>Withheld from Ask AI</b> for {names}: {missing.map(([l, p]) => l + (p.length && who.length > 1 ? ` (${p.join(', ')})` : '')).join('; ')}.</>
        : `Nothing is locked for ${names}: Ask AI may read whatever it looks up in ${who.length > 1 ? 'their' : 'these'} results.`}</div>}
      <h3>Each genome</h3>
      {readyGenomes().length ? [...readyGenomes()].sort((a, b) => +who.includes(b.id) - +who.includes(a.id)).map(g => row(g.id, g.name, ACCESS, who.includes(g.id)))
        : <p className="muted small">No genomes yet.</p>}
      <h3>Between genomes</h3>{row('all', '', SHARED, who.length > 0)}
      {couples.length > 0 && <><h3>Couples</h3><p className="muted small">Opened on the couple planner for two partners together.</p>
        {couples.map(id => row(id, id.split('+').map(nameOf).join(' + '), COUPLE_ACCESS, pair.includes(id)))}</>}
      <p className="muted small">Agreeing to Ask AI is per AI provider. Choose which genomes it uses on the <a href="#/ask">Ask AI</a> page.</p>
    </>}
  </div>;
}

// the agreement for unlocks [[id, section]]: each section's own notice, whose results it opens, and that Ask AI may read them
function Agreement({ items, answer }: { items: Unlock[]; answer: (yes: boolean) => void }) {
  const pv = S.aiStatus?.providers?.[S.aiStatus?.provider];
  const whose = (id: string) => id === 'all' ? '' : id.includes('+') ? `${id.split('+').map(nameOf).join(' and ')} together` : nameOf(id);
  const notice = (k: string) => k === 'ai' ? ['Ask AI', `To answer, Mendel sends the parts of these results that the AI looks up (for example the variants in one gene) to ${pv?.label || 'your AI provider'}. Sections that stay locked are withheld from it.`] : GATES[k];
  const [[id1, k1]] = items, people = [...new Set(items.flatMap(([id]) => id === 'all' ? [] : id.split('+')))].map(nameOf);
  const title = items.length > 1 ? `Unlock all ${items.length} of these?` : k1 === 'ai' ? `Let Ask AI use ${whose(id1)}’s results?`
    : `Unlock ${LABEL[k1].toLowerCase()}${whose(id1) ? ` for ${whose(id1)}` : ''}?`;
  return <div className="acc-agree" role="group" aria-labelledby="acc-ask-title"><h3 id="acc-ask-title">{title}</h3>
    {[...new Set(items.map(([, k]) => k))].map(k => {
      const [name, text] = notice(k), w = [...new Set(items.filter(([, x]) => x === k).map(([id]) => whose(id)).filter(Boolean))];
      return <div className="acc-agree-item" key={k}><b>{name}</b>{w.length > 0 && <> <span className="muted">· {w.join(', ')}</span></>}<p>{text}</p></div>;
    })}
    <p className="small">{people.length ? `${new Intl.ListFormat('en').format(people)} should have agreed to this. ` : 'Everyone whose genome is compared should have agreed to this. '}
      Unlocked sections show on Mendel's pages, and Ask AI may read them. You can lock any of them again here.</p>
    <div className="row"><button type="button" className="btn" data-acc-yes onClick={() => answer(true)}>I understand — unlock{items.length > 1 ? ' all' : ''}</button>
      <button type="button" className="btn ghost" onClick={() => answer(false)}>Cancel</button></div></div>;
}
