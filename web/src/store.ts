// Mendel's state outside React: the genomes, the person in the header, the opt-ins (kept in this browser) and Ask AI's
// conversations, which go on while another page is shown. A component that reads it calls useApp() and re-renders on
// emit(); a streaming answer repaints on its conversation's own channel ('ask', 'plan'), so the rest stays still.
import { useEffect, useState, useSyncExternalStore } from 'react';
import type { DependencyList } from 'react';
import type { AskTurn } from './ai.tsx';

// JSON from the API, typed as loosely as the Python side types it (dict[str, Any]): its shapes are the server's
export type Json = Record<string, any>;
// a genome as /api/genomes lists it (server._summary)
export interface Genome {
  id: string; name: string; status: string; sex: Json | null; qc: Json | null; created: string | null; caller: string | null;
  build: string | null; error: string | null;
}
export interface Conversation { turns: AskTurn[]; running: AbortController | null; draft: string }

// localStorage can throw (a private window, blocked site data)
export const store = {
  get: (k: string): string | null => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k: string, v: string): void => { try { localStorage.setItem(k, v); } catch { /* not saved */ } },
  del: (k: string): void => { try { localStorage.removeItem(k); } catch { /* not saved */ } },
};

export async function api<T = any>(path: string, opts: RequestInit & { headers?: Record<string, string> } = {}): Promise<T> {
  const r = await fetch('/api' + path, { ...opts, headers: { 'X-Mendel': '1', ...(opts.headers || {}) } });
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
export const post = <T = any>(path: string, body: unknown): Promise<T> => api<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export const S: {
  genomes: Genome[]; person: string | null; viewing: string | null; hash: string; booted: boolean; bootError: string | null;
  advanced: boolean; rev: number; aiStatus: Json | null; sim: Json | null; toasts: { id: number; msg: string }[];
  watch: { id: string; g: Genome | undefined; done: boolean } | null;
  accAsk: { items: [string, string][]; done?: () => void; close?: boolean; origin?: string } | null;
  tend: { key: string; c: Json; rows: Record<string, Json>; fresh: Set<string> } | null;
  ask: Conversation & { who: string[] | null; id: string | null }; plan: Conversation & { key: string | null; open: boolean };
} = {
  genomes: [], person: store.get('person'), viewing: null, hash: '#/', booted: false, bootError: null,
  advanced: store.get('advanced') === '1',  // the Advanced view: technical details for genetics professionals
  rev: 0,  // bumped when opt-ins or AI settings change: pages load what depends on them again
  aiStatus: null, sim: null, toasts: [], watch: null,
  accAsk: null,  // unlocks waiting for "I understand" in the Access menu (access.tsx)
  tend: null,  // the couple planner's polygenic tendencies on screen (pages/couple.tsx)
  ask: { turns: [], who: null, running: null, draft: '', id: null },  // the Ask page's conversation (id: where it is saved)
  plan: { turns: [], running: null, key: null, open: false, draft: '' },  // the couple planner's Ask AI panel
};

const subs = new Map<string, Set<() => void>>(), vers = new Map<string, number>();
const subscribe = new Map<string, (f: () => void) => () => void>();
export function emit(ch = 'app'): void {
  vers.set(ch, (vers.get(ch) || 0) + 1);
  for (const f of subs.get(ch) || []) f();
}
export function useApp(ch = 'app'): number {
  if (!subscribe.has(ch)) subscribe.set(ch, f => { if (!subs.has(ch)) subs.set(ch, new Set()); subs.get(ch)!.add(f); return () => subs.get(ch)!.delete(f); });
  return useSyncExternalStore(subscribe.get(ch)!, () => vers.get(ch) || 0);
}
export const reload = (): void => { S.rev++; emit(); };
export function setAdvanced(on: boolean): void { S.advanced = on; store.set('advanced', on ? '1' : '0'); emit(); }

// what a page loads: loaded again when deps change, with the previous result kept on screen meanwhile
export interface Load<T> { data?: T; error?: Error }
export function useLoad<T>(fn: () => T | Promise<T>, deps: DependencyList): Load<T> {
  const [s, set] = useState<Load<T>>({});
  useEffect(() => {
    let live = true;
    Promise.resolve().then(fn).then(data => live && set({ data }), error => live && set({ error }));
    return () => { live = false; };
  }, deps);  // eslint-disable-line react-hooks/exhaustive-deps
  return s;
}

let toastId = 0;
export function toast(msg: string): void {
  const t = { id: ++toastId, msg };
  S.toasts = [...S.toasts, t];
  emit();
  setTimeout(() => { S.toasts = S.toasts.filter(x => x !== t); emit(); }, 3500);
}

// ------------------------------------------------------------------ the page, and the person it is about

// the person (#/p/<id>) or couple (#/couple?a=&b=) on screen, or the explorer's ?genome=, else the header's person
function derive(): void {
  const q = new URLSearchParams(S.hash.split('?')[1] || ''), pm = S.hash.match(/^#\/p\/([\w-]+)/);
  S.viewing = pm ? pm[1] : S.hash.startsWith('#/couple') ? [q.get('a'), q.get('b')].filter(Boolean).join('+') || null
    : q.get('genome') || S.person;
}
function onHash(): void {
  S.hash = location.hash || '#/';
  const pm = S.hash.match(/^#\/p\/([\w-]+)/);
  if (pm && pm[1] !== S.person) { S.person = pm[1]; store.set('person', S.person); }
  derive();
  emit();
}
addEventListener('hashchange', onHash);
onHash();

export function setPerson(id: string): void { S.person = id; store.set('person', id); derive(); emit(); }
// the header's choice: person pages and explorer views (?genome=) follow the chosen person
export function choosePerson(id: string): void {
  const h = location.hash, m = h.match(/^#\/p\/[\w-]+(\/\w+)?$/);
  setPerson(id);
  const next = m ? `#/p/${id}${m[1] || ''}` : h.replace(/([?&]genome=)[\w-]*/, `$1${id}`);
  if (next !== h) location.hash = next;
}
// explorer links carry ?genome=: the header follows the person whose data the page shows
export function useGenome(q: URLSearchParams): string {
  const gid = q.get('genome') || S.person || '';
  useEffect(() => { if (gid !== S.person && S.genomes.some(g => g.id === gid)) setPerson(gid); }, [gid]);
  return gid;
}

export const person = (): Genome | undefined => S.genomes.find(g => g.id === S.person) || S.genomes.find(g => g.status === 'ready') || S.genomes[0];
export const readyGenomes = (): Genome[] => S.genomes.filter(g => g.status === 'ready');
export const nameOf = (id: string): string => S.genomes.find(g => g.id === id)?.name || id;
export const personName = (gid: string): string => S.genomes.find(x => x.id === gid)?.name || 'this genome';
export const viewingName = (): string => (S.viewing || '').split('+').filter(Boolean).map(nameOf).join(' and ');
export async function refreshGenomes(): Promise<void> { S.genomes = await api('/genomes'); emit(); }

export async function boot(): Promise<void> {
  try { await refreshGenomes(); S.booted = true; } catch (e) { S.bootError = (e as Error).message; }
  emit();
  api('/ai/status').then(s => { S.aiStatus ||= s; emit(); }, () => {});  // Ask AI's consent is per provider
}

export const MODULES: [key: string, label: string, about: string][] = [
  ['health', 'Health findings', 'Medically actionable genes (ACMG list) and opt-in risk alleles'],
  ['carrier', 'Carrier status', 'Recessive conditions you could pass on'],
  ['pgx', 'Medications', 'How your genes may affect drug response'],
  ['traits', 'Traits', 'Appearance, taste, metabolism, blood group'],
  ['ancestry', 'Ancestry', 'Where your DNA is most similar to today'],
  ['haplogroups', 'Lineages', 'Maternal and paternal haplogroups'],
  ['prs', 'Polygenic scores', 'Educational multi-gene risk estimates (opt-in)'],
  ['roh', 'Homozygosity', 'Runs of homozygosity and parental relatedness'],
];

// ------------------------------------------------------------------ consent

// Consent is per person (or per couple): agreeing to see one relative's results never unlocks another's.
// Comparisons across the family are one shared decision.
export const consentKey = (k: string): string => `consent:${['family', 'couple'].includes(k) ? 'all' : S.viewing || 'all'}:${k}`;
export const consented = (k: string): boolean => store.get(consentKey(k)) === '1';
export const grant = (k: string): void => { store.set(consentKey(k), '1'); reload(); };
export const revoke = (k: string): void => { store.del(consentKey(k)); reload(); };
// APOE has its own opt-in: its locus (incl. TOMM40/APOC1 variants that tag e4) and Alzheimer/dementia associations
export const apoeLocus = (chrom: string | number, a: number, b = a): boolean => String(chrom).replace(/^chr/i, '') === '19' && a < 45.0e6 && b > 44.8e6;
export const apoeTrait = (s: string | null | undefined): boolean => /alzheimer|dementia/i.test(s || '');
// the consent still missing before a person's data may be shown here (null: none)
export const needs = (sensitive: boolean, apoe = false): string | null => sensitive && !consented('health') ? 'health' : apoe && !consented('apoe') ? 'apoe' : null;
export const GATED: Record<string, string> = { health: 'health', prs: 'prs', roh: 'roh' };  // module -> consent
// before consent nothing from an opted-out section shows, not even its own summary
export const summaryHidden = (k: string): boolean => !!GATED[k] && !consented(GATED[k]);

// Ask AI: per provider, as agreeing to send someone's results to a model on this computer is not agreeing to a cloud one
export const AI_GATES = ['health', 'apoe', 'prs', 'roh'];
export const aiWhere = (): string => { const st = S.aiStatus || {}, p = st.provider || 'anthropic'; return p === 'openai' ? `${p}@${st.providers?.openai?.base_url || ''}` : p; };
export const aiConsent = (id: string): boolean => store.get(`consent:${id}:ai:${aiWhere()}`) === '1';
