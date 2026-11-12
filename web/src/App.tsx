// The shell: top bar, Access menu, sections, the page for the current #/ address, toasts, chart tooltips and the
// chromosome view's quick look.
import { useEffect, useLayoutEffect, useRef } from 'react';
import type { ComponentType } from 'react';
import { Access, AccessButton } from './access.tsx';
import { Tip } from './figures.tsx';
import { S, MODULES, boot, choosePerson, person, setAdvanced, useApp } from './store.ts';
import { Boundary, GlossCard, glossary } from './ui.tsx';
import type { PageProps } from './ui.tsx';
import { QuickLook } from './viewer.tsx';
import { AboutPage, AddPage, Home } from './pages/home.tsx';
import { DataPage, ModulePage, Overview } from './pages/person.tsx';
import { FamilyPage } from './pages/family.tsx';
import { CouplePage } from './pages/couple.tsx';
import { ConditionPage, ExplorePage, GenePage } from './pages/explorer.tsx';
import { ChromosomesPage } from './pages/chromosomes.tsx';
import { AskPage } from './pages/ask.tsx';

// #/ addresses (the part before any ?query) and their pages, which get the address's decoded parts (args) and its query (q)
const ROUTES: [RegExp, ComponentType<PageProps>][] = [
  [/^#?\/?$/, Home],
  [/^#\/add$/, AddPage],
  [/^#\/about$/, AboutPage],
  [/^#\/p\/([\w-]+)$/, Overview],
  [/^#\/p\/([\w-]+)\/data$/, DataPage],
  [/^#\/p\/([\w-]+)\/(\w+)$/, ModulePage],
  [/^#\/family$/, FamilyPage],
  [/^#\/couple$/, CouplePage],
  [/^#\/explore$/, ExplorePage],
  [/^#\/gene\/(.+)$/, GenePage],
  [/^#\/condition\/(.+)$/, ConditionPage],
  [/^#\/chromosomes$/, ChromosomesPage],
  [/^#\/(?:chromosomes|region)\/(.+)$/, ChromosomesPage],  // #/region: links from before the chromosome view
  [/^#\/ask$/, AskPage],
];
const decode = (x: string): string => { try { return decodeURIComponent(x); } catch { return x; } };

function Page() {
  const h = S.hash, i = h.indexOf('?'), path = i < 0 ? h : h.slice(0, i), q = new URLSearchParams(i < 0 ? '' : h.slice(i + 1));
  for (const [rx, P] of ROUTES) {
    const m = path.match(rx);
    if (m) return <Boundary key={h}><P args={m.slice(1).map(decode)} q={q} /></Boundary>;
  }
  return <div className="empty">Page not found. <a href="#/">Go home</a></div>;
}

function Nav() {
  const p = person(), h = S.hash, cur = /^#\/(gene|condition)\//.test(h) ? '#/explore' : /^#\/(chromosomes|region)\b/.test(h) ? '#/chromosomes' : h;
  const link = (href: string, label: string) => {
    const on = cur === href || (href !== '#/' && cur.startsWith(href + '?'));
    return <a key={href} href={href} className={on ? 'on' : undefined} aria-current={on ? 'page' : undefined}>{label}</a>;
  };
  return <nav className="side" id="nav" aria-label="Sections">
    <div className="group">Overview</div>{link('#/', 'Home')}
    {p && <><div className="group">{p.name}</div>{link(`#/p/${p.id}`, 'Summary')}
      {MODULES.map(([k, label]) => link(`#/p/${p.id}/${k}`, label))}{link(`#/p/${p.id}/data`, 'Data & quality')}</>}
    <div className="group">Explore</div>{link('#/ask', 'Ask AI')}{link('#/explore', 'Genome explorer')}{link('#/chromosomes', 'Chromosomes')}{link('#/family', 'Family')}{link('#/couple', 'Couple planner')}
    <div className="group">Mendel</div>{link('#/add', 'Add a genome')}{link('#/about', 'Privacy & sources')}
  </nav>;
}

export default function App() {
  useApp();
  const main = useRef<HTMLElement>(null);
  useEffect(() => { document.body.classList.toggle('advanced', S.advanced); glossary(!S.advanced); }, [S.advanced]);
  useEffect(() => { boot(); }, []);
  // a new page starts at the top, and the keyboard and screen readers move to it, unless the page focused a field
  // itself or the focus is on the header's person or in the Access menu
  useLayoutEffect(() => {
    window.scrollTo(0, 0);
    const a = document.activeElement, m = main.current!;
    if (!m.contains(a) && a?.id !== 'person' && !document.getElementById('access')!.contains(a)) m.focus({ preventScroll: true });
  }, [S.hash]);
  useEffect(() => {  // the tab's title follows the page's heading
    const m = main.current!, o = new MutationObserver(() => {
      const h1 = m.querySelector('h1'), t = (h1 ? h1.textContent!.replace(/\s+/g, ' ').trim() + ' · ' : '') + 'Mendel';
      if (document.title !== t) document.title = t;
    });
    o.observe(m, { childList: true, subtree: true, characterData: true });
    return () => o.disconnect();
  }, []);
  const p = person();
  return <>
    <header className="top">
      <a className="brand" href="#/" aria-label="Mendel home">
        <svg viewBox="0 0 32 32" aria-hidden="true"><circle cx="11" cy="16" r="7" fill="var(--c1)" /><circle cx="21" cy="16" r="7" fill="var(--c2)" fillOpacity=".85" /></svg>
        Mendel
      </a>
      <select id="person" aria-label="Choose a person" value={p?.id || ''} onChange={e => choosePerson(e.target.value)}>
        {S.genomes.length ? S.genomes.map(g => <option key={g.id} value={g.id}>{g.name}{g.status !== 'ready' ? ` (${g.status})` : ''}</option>)
          : <option value="">No genomes yet</option>}
      </select>
      <span className="spacer" />
      <AccessButton />
      <label className="switch" title="Show technical details for genetics professionals">
        <input type="checkbox" id="advanced" checked={S.advanced} onChange={e => setAdvanced(e.target.checked)} /> Advanced view</label>
      <span className="local" title="All analysis runs on this computer. Genomes are never uploaded anywhere.">● Private · runs locally</span>
    </header>
    <Access />
    <div className="shell">
      <Nav />
      <main id="main" tabIndex={-1} ref={main}>
        {S.bootError ? <div className="callout bad">Cannot reach the Mendel server: {S.bootError}</div> : S.booted && <Page />}
      </main>
    </div>
    {S.toasts.map(t => <div key={t.id} className="toast">{t.msg}</div>)}
    <Tip />
    <GlossCard />
    <QuickLook />
  </>;
}
