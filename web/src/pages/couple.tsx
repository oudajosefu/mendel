// The couple planner: what a child of two people could inherit, the child simulator (off by default), and polygenic
// tendencies the viewer chooses (search, or Ask AI in the floating panel), each with an interactive chart.
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode, RefObject } from 'react';
import { aiAgreed, planConsents } from '../access.tsx';
import { AiOpts, Thread, aiChoice, newTurn, streamAnswer } from '../ai.tsx';
import { Chip } from '../chromosomes.tsx';
import { md } from '../md.ts';
import { S, aiWhere, api, consented, emit, personName, post, readyGenomes, refreshGenomes, store, toast, useApp, useLoad } from '../store.ts';
import type { Genome, Json } from '../store.ts';
import { AskLink, Badge, Evidence, Ext, Gate, IconArray, Limitations, Loaded } from '../ui.tsx';
import type { PageProps } from '../ui.tsx';
import { Phi, PhiInv, asList, cap, clip, num, oneIn, ord, pct, pctOf, share, str } from '../util.ts';

export function CouplePage({ q }: PageProps) {
  useApp();
  const run = !!q.get('run'), ok = consented('couple'), fa = useRef<HTMLSelectElement>(null), mo = useRef<HTMLSelectElement>(null);
  const s = useLoad(async () => {
    await refreshGenomes();
    const ready = readyGenomes(), males = ready.filter(g => g.sex?.call === 'male'), females = ready.filter(g => g.sex?.call === 'female');
    const kin: Record<string, number> = {};
    try { (await api('/family')).pairs.forEach((x: Json) => { kin[[x.a, x.b].sort().join()] = x.kinship; }); } catch { /* not compared yet */ }
    const related = (x: string, y: string) => (kin[[x, y].sort().join()] ?? 0) > 0.177;  // first-degree relatives
    const pair = males.flatMap(m => females.map(f => [m.id, f.id])).find(([m, f]) => !related(m, f)) || [males[0]?.id, females[0]?.id];
    return { males, females, a: q.get('a') || pair[0], b: q.get('b') || pair[1] };
  }, []);
  const r = useLoad(async () => {
    if (!run || !ok || !s.data) return null;
    const { a, b } = s.data;
    const [c, st, sim] = await Promise.all([api(`/couple?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`),
      api('/ai/status').catch(() => null), api('/couple/simulator').catch(() => null)]);
    S.aiStatus = st || S.aiStatus;
    S.sim = sim;
    emit();
    return c;
  }, [ok, s.data]);
  const pick = (id: string, ref: RefObject<HTMLSelectElement | null>, list: Genome[], value: string | undefined) => <select id={id} ref={ref} defaultValue={value}>{list.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}</select>;
  return <>
    <h1>Couple planner</h1>
    <p className="lead">What could a child of these two people inherit? Mendel combines both genomes gene by gene and works out the
      Mendelian chances for the variants that could be detected — single-gene conditions, traits, lineages and the spread of
      polygenic tendencies among their possible children.</p>
    <Loaded s={s}>{({ males, females, a, b }) => <Gate k="couple">
      <div className="card"><div className="row"><label htmlFor="cp-a">Father</label>{pick('cp-a', fa, males, a)}<label htmlFor="cp-b">Mother</label>{pick('cp-b', mo, females, b)}
        <button type="button" className="btn" onClick={() => { location.hash = `#/couple?a=${fa.current!.value}&b=${mo.current!.value}&run=1`; }}>Compare</button></div>
        <p className="muted" style={{ marginTop: 8 }}>The first comparison takes up to a minute.</p></div>
      {run && (r.error ? <div className="callout bad">{r.error.message}</div> : r.data ? <CoupleResults c={r.data} /> : <p className="muted">Loading…</p>)}
    </Gate>}</Loaded>
  </>;
}

function CoupleResults({ c }: { c: Json }) {
  const [f, m] = c.partners, conds = c.conditions || [], traits = c.traits || [], lin = c.lineages || {};
  return <>
    <div className="callout">{c.summary}</div>{c.background && <div className="callout warn">{c.background}</div>}
    <p><AskLink who={[f.id, m.id]} q={`What should ${f.name} and ${m.name} know about what their children could inherit?`} label="Ask AI about this couple" /></p>
    <h2>Single-gene conditions</h2>
    {conds.length ? conds.map((r: Json, i: number) => <Condition key={i} r={r} f={f} m={m} />)
      : <div className="card callout good">Neither partner carries a detectable variant in the same recessive gene, and no dominant or X-linked findings were seen — among genes that could be assessed.</div>}
    {(lin.maternal || lin.paternal) && <><h2>Lineages</h2><div className="card">
      {lin.maternal && <p>Every child inherits the mother's mitochondrial lineage: <b>{lin.maternal}</b>.</p>}
      {lin.paternal && <p>Sons inherit the father's Y-chromosome lineage: <b>{lin.paternal}</b>.</p>}</div></>}
    {traits.length > 0 && <><h2>Traits a child might have</h2><p className="muted">Mendelian chances for one child, from every combination of the variants the two parents can pass on.</p>
      <div className="grid">{traits.map((t: Json, i: number) => <div key={i} className="card"><h3>{t.label}</h3><Dist outcomes={t.outcomes} /></div>)}</div></>}
    <SimBox c={c} />
    {(c.scores || []).length > 0 && <><h2>Polygenic tendencies</h2>
      <p className="muted">These spreads describe all the children these two people could have and cannot predict any one child. They must not be used to choose between embryos: ACMG (2024) and ESHG (2022) advise against polygenic embryo screening.</p>
      {/* drawn again when an opt-in changes, so tendencies behind one are worked out with it */}
      <Gate k="prs" nested><TendencySection key={S.rev} c={c} /></Gate></>}
    {/* the check against the couple's real children reveals parentage, so it needs the family-comparison consent; no
        gate here, as a gate shown only for some couples would itself tell that their children were found */}
    {!consented('family') ? <p className="footnote">When a couple's children are also in Mendel, the model is checked against them once you agree to family comparisons on the <a href="#/family">Family</a> page.</p>
      : c.validation && <ValidationCard v={c.validation} />}
    <Limitations r={c} />
  </>;
}

function Condition({ r, f, m }: { r: Json; f: Json; m: Json }) {
  const kind = r.pattern === 'both carriers' || r.pattern === 'dominant' ? 'bad' : r.pattern === 'x-linked' ? 'warn' : r.pattern === 'consanguinity' ? 'warn' : 'info';
  const risk = r.pattern === 'x-linked' ? `sons ${oneIn(r.affected_children?.sons)} · daughters carriers ${oneIn(r.carriers_children?.daughters)}`
    : r.risk ? `${r.risk_kind ? r.risk_kind + ' ' : ''}${oneIn(r.risk)}` : 'reduced, but not zero';
  const title = r.gene ? (r.condition || r.gene) : r.pattern === 'shared ancestry' ? 'Shared ancestry' : 'Related partners';
  return <div className={`card finding ${kind}`}><h3>{title} {r.gene && <><small className="muted">{r.gene}</small> <Badge kind={kind}>{r.pattern}</Badge></>}</h3>
    {r.gene && <p><b>Chance for each pregnancy:</b> {risk}</p>}
    {r.pattern === 'x-linked' && r.affected_children?.sons ? <IconArray p={r.affected_children.sons} label="sons affected" />
      : r.risk >= 0.01 ? <IconArray p={r.risk} label={r.risk_kind === 'roughly' ? 'pregnancies affected (a rough estimate)' : 'pregnancies affected'} /> : null}
    <p className="muted">{r.basis}</p>
    {r.gene && <p className="small muted">See <i>{r.gene}</i> on its chromosome in <Chip target={`gene:${r.gene}`} label={f.name} genome={f.id} name={r.gene} />{' '}
      <Chip target={`gene:${r.gene}`} label={m.name} genome={m.id} name={r.gene} /></p>}
    {r.confidence && <small className="muted">{r.confidence}</small>}{r.kinship != null && <small className="adv muted">Kinship {r.kinship}</small>}</div>;
}

const Dist = ({ outcomes }: { outcomes?: Json | null }) => Object.entries(outcomes || {}).map(([k, v], i) => <div key={k} style={{ margin: '6px 0' }}>
  <div className="row" style={{ justifyContent: 'space-between' }}><span>{k}</span><b>{pct(v)}</b></div>
  <div className="bar"><span style={{ width: pct(v), background: `var(--c${(i % 10) + 1})` }} /></div></div>);

function ValidationCard({ v }: { v: Json }) {
  const ok = (x: boolean) => <Badge kind={x ? 'good' : 'warn'}>{x ? 'consistent' : 'check'}</Badge>, x = v.sibling_ibd;
  const sides = ['paternal', 'maternal'].filter(side => v[`${side}_crossovers`]);
  // the children's own polygenic positions stay behind the polygenic-score consent
  const sc = consented('prs') ? v.scores || [] : [];
  return <><h2>Checking the model against real children</h2><div className="card">
    <p className="muted">This couple already has children in Mendel, so the model can be tested: do the real siblings look like the children it predicts?</p>
    <div className="scroll"><table><thead><tr><th>Check</th><th>Observed</th><th>Expected</th><th></th></tr></thead><tbody>
      {x && <tr><td>DNA shared by the siblings</td><td>{pct(x.observed, 1)}</td><td>{pct(x.expected, 1)} ± {pct(x.sd, 1)}</td><td>{ok(Math.abs(x.z) < 2)}</td></tr>}
      {sides.map(side => {
        const y = v[`${side}_crossovers`];
        return <tr key={side}><td>Crossovers in the {side === 'paternal' ? "father's sperm" : "mother's eggs"} (both children)</td><td>{y.observed}</td>
          <td>{y.expected} (90%: {y.range90[0]}–{y.range90[1]})</td><td>{ok(y.observed >= y.range90[0] - 2 && y.observed <= y.range90[1] + 2)}</td></tr>;
      })}</tbody></table></div>
    {sc.length > 0 && <details><summary>Where each real child falls among all children these parents could have (polygenic scores)</summary>
      <p className="muted">If the model is calibrated these percentiles look like random draws between 0% and 100%.</p>
      <div className="scroll"><table><thead><tr><th>Score</th><th>Child</th><th>Percentile</th></tr></thead><tbody>
        {sc.map((s: Json, i: number) => <tr key={i}><td>{s.trait || s.id}</td><td>{personName(s.child)}</td><td>{pct(s.percentile_among_possible_siblings ?? s.percentile_among_simulated_siblings)}</td></tr>)}
      </tbody></table></div></details>}</div></>;
}

// ------------------------------------------------------------------ the child simulator (off by default)
// Two in-force US patents claim generating "virtual progeny" (docs/RESEARCH.md §5.8), so the simulator stays off until
// the viewer has read this notice and turned it on. The planner's numbers never come from it.

// one simulated child's chromosomes side by side: the copy from the father (left) and the one from the mother (right),
// each stretch shaded by which of that parent's own two copies it came from (a light tint reads in both themes)
const SHADES: Record<string, [string, string]> = { father: ['var(--c3)', 'color-mix(in srgb, var(--c3) 35%, #fff)'], mother: ['var(--c2)', 'color-mix(in srgb, var(--c2) 35%, #fff)'] };

function SimBox({ c }: { c: Json }) {
  const [notice, setNotice] = useState(false), [kids, setKids] = useState<Json | null>(null);
  const box = useRef<HTMLDivElement>(null), focus = useRef<string | null>(null), seed = useRef(1), seq = useRef(0);
  const [f, m] = c.partners, on = !!S.sim?.on;
  const load = async (sd: number) => {
    const my = ++seq.current;
    seed.current = sd;
    setKids(null);
    let r;
    try { r = await api(`/couple/examples?a=${encodeURIComponent(f.id)}&b=${encodeURIComponent(m.id)}&seed=${sd}`); } catch (err) { r = { error: (err as Error).message }; }
    if (my === seq.current) setKids(r);  // else a newer draw (or another couple) took over
  };
  useEffect(() => { if (on) load(1); else seq.current++; }, [on, f.id, m.id]);  // eslint-disable-line react-hooks/exhaustive-deps
  useLayoutEffect(() => { if (focus.current) { box.current?.querySelector<HTMLElement>(focus.current)?.focus(); focus.current = null; } });
  if (!S.sim) return null;
  const show = (v: boolean) => { setNotice(v); focus.current = v ? 'h3' : 'a'; };
  const set = async (v: boolean) => {
    try { S.sim = await post<Json>('/couple/simulator', { on: v }); } catch (err) { return toast((err as Error).message); }
    setNotice(false);
    focus.current = S.sim.on ? 'h2' : 'a';
    emit();
    toast(`Child simulator ${S.sim.on ? 'on' : 'off'}`);
  };
  const link = (text: string, fn: () => void) => <a href="#" onClick={e => { e.preventDefault(); fn(); }}>{text}</a>;
  const key = (fill: string, text: string) => <span><i style={{ background: fill }} />{text}</span>;
  return <div ref={box}>{notice ? <div className="card consent"><h3 tabIndex={-1}>Turn on the child simulator?</h3>
    <p>The simulator makes up a few example children of these two people. For each one it picks a random half of each parent’s DNA, cut at random crossover points as in real eggs and sperm, and shows the traits that child’s DNA would give.</p>
    <p><b>Two US patents.</b> US 11,545,235 and US 10,658,068, owned by Ancestry.com DNA LLC, are in force and claim generating “virtual progeny” (simulated children) from two parents’ genomes. Mendel cannot tell you whether running a simulator like this one on your own computer falls under them.</p>
    <p><b>Your decision.</b> Turning the simulator on is your own decision, and this notice is not legal advice. If it matters to you, ask a patent lawyer first.</p>
    <p><b>Nothing is lost by leaving it off.</b> The planner’s exact mode already gives the same probabilities for everything it shows. The simulator only adds examples, and they are not predictions.</p>
    <div className="row"><button type="button" className="btn" onClick={() => set(true)}>I understand — turn it on</button><button type="button" className="btn ghost" onClick={() => show(false)}>Cancel</button></div></div>
    : !on ? <p className="muted small"><b>Child simulator:</b> off. It can show a few simulated example children of these two people. {link('Turn it on…', () => show(true))}</p>
    : <>
      <h2 tabIndex={-1}>Simulated example children <Badge kind="warn">examples, not predictions</Badge></h2>
      <p className="muted">Children these two people could have, made up by the simulator. Each received a random half of each parent’s DNA: the chromosomes show which of each parent’s two copies every stretch came from (a change of shade is a crossover), and the list shows the traits that child’s DNA would give. A real child would be another, different draw. The chances above are exact and do not depend on these examples.</p>
      <div className="legend">{key(SHADES.father[0], `${f.name}’s first copy`)}{key(SHADES.father[1], `${f.name}’s second copy`)}{key(SHADES.mother[0], `${m.name}’s first copy`)}{key(SHADES.mother[1], `${m.name}’s second copy`)}{key('var(--faint)', 'Y chromosome (sons)')}</div>
      <div className="grid sim-kids">{!kids ? <p className="muted"><span className="spin" /> Simulating example children…</p> : kids.error ? <p className="muted">{kids.error}</p>
        : kids.children.map((k: Json, i: number) => <ExampleChild key={i} k={k} i={i} f={f} m={m} />)}</div>
      <div className="row"><button type="button" className="btn ghost" onClick={() => load(seed.current + 1)}>Show other examples</button></div>
      <p className="footnote">{S.sim.forced ? 'The simulator is on because Mendel was started with MENDEL_SIMULATE=1.' : link('Turn the child simulator off', () => set(false))}</p>
    </>}</div>;
}

function ExampleChild({ k, i, f, m }: { k: Json; i: number; f: Json; m: Json }) {
  const crossovers = (side: string) => k.chromosomes.reduce((n: number, c: Json) => n + Math.max(0, (c[side] || []).length - 1), 0);
  const value = (t: Json) => t.value || (t.probabilities ? Object.entries<number>(t.probabilities).sort((x, y) => y[1] - x[1]).map(([v, p]) => `${v} (${pct(p)})`).join(' or ') : 'not determined');
  return <div className="card"><h3>Example {i + 1}: a simulated {k.sex === 'male' ? 'son' : 'daughter'}</h3>
    <Karyotype k={k} i={i} f={f} m={m} />
    <p className="muted small">{crossovers('father')} crossovers in the sperm from {f.name}, {crossovers('mother')} in the egg from {m.name}.</p>
    <dl className="kv">{k.traits.map((t: Json, j: number) => <Fragment key={j}><dt>{t.label.replace(/\s*\([^)]*\)$/, '')}</dt><dd>{value(t)}</dd></Fragment>)}</dl></div>;
}

function Karyotype({ k, i, f, m }: { k: Json; i: number; f: Json; m: Json }) {
  const H = 110, col = 16, y = (bp: number) => 4 + bp / 249e6 * H, mb = (bp: number) => (bp / 1e6).toFixed(1);
  return <div className="svgwrap"><svg viewBox={`0 0 ${8 + k.chromosomes.length * col} ${H + 24}`} width="100%" role="img"
    aria-label={`Simulated example ${i + 1}: which of each parent’s two copies every stretch of its chromosomes came from`}>
    {k.chromosomes.map((c: Json, j: number) => {
      const x = 4 + j * col;
      return <Fragment key={j}>
        {[[c.father, 'father', 0, f], [c.mother, 'mother', 6, m]].map(([st, side, dx, p]) => !st
          ? <rect key={side} x={x + dx} y="4" width="5" height={(y(57.2e6) - 4).toFixed(1)} fill="var(--faint)"><title>{`Y chromosome from ${f.name}`}</title></rect>
          : <Fragment key={side}>{st.map(([a, b, copy]: number[], n: number) => <rect key={n} x={x + dx} y={y(a).toFixed(1)} width="5" height={(y(b) - y(a)).toFixed(1)} style={{ fill: SHADES[side][copy] }}>
            <title>{`Chromosome ${c.chrom}, ${mb(a)}–${mb(b)} Mb: ${p.name}’s ${copy ? 'second' : 'first'} copy`}</title></rect>)}
            <rect x={x + dx} y="4" width="5" height={(y(c.length) - 4).toFixed(1)} fill="none" stroke={SHADES[side][0]} strokeWidth=".6" /></Fragment>)}
        <text x={x + 5.5} y={H + 18} textAnchor="middle">{c.chrom === 'X' && !c.father ? 'XY' : c.chrom}</text></Fragment>;
    })}
  </svg></div>;
}

// ------------------------------------------------------------------ polygenic tendencies
// The viewer chooses the traits (search, or Ask AI in the floating panel); the list is kept per couple in this browser.
// Each card says in plain words where the couple's possible children would fall, with an interactive chart.

const REF: Record<string, string> = { mid: 'people of Middle Eastern ancestry', nfe: 'people of European ancestry', study: 'the people in the study it comes from' };
const zOf = (s: Json): [number, number] => [s.mean ?? s.child_z.p50, s.sd ?? (s.child_z.p95 - s.child_z.p5) / 3.29];
const whoOf = (s: Json) => s.applies_to === 'female' ? 'daughters' : s.applies_to === 'male' ? 'sons' : 'children';
const listKey = (key: string) => `tendencies:${key}`;
// a trait on the page: from the standard list, the search (needs: the opt-in it waits for) or the AI (by: 'ai', why:
// its explanation, unverified: the links in it that nothing retrieved)
interface Chosen { id: string; label: string; needs?: string; by?: string; why?: string; unverified?: string[] }
type Tend = NonNullable<typeof S.tend>;  // the couple's tendencies on screen: {key, c, rows, fresh}
// the traits on the page for a couple (tend: {key, c}): the standard list until the viewer changes it
function chosen(tend: Tend): Chosen[] {
  try { const x = JSON.parse(store.get(listKey(tend.key)) ?? 'null'); if (Array.isArray(x)) return x; } catch { /* the standard list */ }
  return (tend.c.scores || []).map((s: Json) => ({ id: s.id, label: s.trait }));
}
const saveChosen = (tend: Tend, list: Chosen[]) => store.set(listKey(tend.key), JSON.stringify(list));

// a trait the AI added (a 'planner' event): kept with the couple's list, drawn at once when that couple is on screen
function plannerAdd(key: string, item: Json) {
  let list: Chosen[] = [];
  try { list = JSON.parse(store.get(listKey(key)) ?? 'null') || []; } catch { /* none kept yet */ }
  const i = list.findIndex(x => x.id === item.id), e = { ...list[i], id: item.id, label: item.trait, by: 'ai', why: item.why, unverified: item.unverified };
  if (i >= 0) list[i] = e; else list.push(e);
  store.set(listKey(key), JSON.stringify(list));
  if (S.tend?.key === key) { S.tend.rows[item.id] = item; S.tend.fresh.add(item.id); }
  emit();
}

function TendencySection({ c }: { c: Json }) {
  const [f, m] = c.partners, key = `${f.id}+${m.id}`;
  // rows: each trait's spread, by id (the curated scores come with the couple's report); fresh: just added by the AI
  const [tend] = useState<Tend>(() => ({ key, c, rows: Object.fromEntries((c.scores || []).map((s: Json) => [s.id, s])), fresh: new Set() }));
  const asked = useRef(new Set<string>()), scrollTo = useRef<string | null>(null), list = chosen(tend);
  useLayoutEffect(() => {  // the panel's conversation is about one couple
    if (S.plan.key !== key) { S.plan.running?.abort(); S.plan = { turns: [], running: null, key, open: false, draft: '' }; emit('plan'); }
  }, [key]);
  useEffect(() => { S.tend = tend; return () => { if (S.tend === tend) S.tend = null; }; }, [tend]);
  useEffect(() => {  // work out the cards not yet drawn (behind an opt-in: once it is given)
    for (const e of list) {
      if (tend.rows[e.id] || (e.needs && !consented(e.needs)) || asked.current.has(e.id)) continue;
      asked.current.add(e.id);
      api(`/couple/tendency?a=${encodeURIComponent(f.id)}&b=${encodeURIComponent(m.id)}&trait=${encodeURIComponent(e.id)}&unlocked=${['health', 'apoe'].filter(consented).join(',')}`)
        .catch(err => ({ error: err.message })).then(r => { asked.current.delete(e.id); tend.rows[e.id] = r; emit(); });
    }
  });
  useLayoutEffect(() => {
    if (!scrollTo.current) return;
    document.querySelector(`.tendency[data-tid="${CSS.escape(scrollTo.current)}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    scrollTo.current = null;
  });
  const add = (e: Chosen) => {
    scrollTo.current = e.id;
    if (!list.some(x => x.id === e.id)) saveChosen(tend, [...list, e]);
    emit();
  };
  const remove = (id: string) => { saveChosen(tend, list.filter(x => x.id !== id)); emit(); };
  return <>
    <details className="card t-help" open={store.get('tend:help') !== 'closed'} onToggle={e => store.set('tend:help', e.currentTarget.open ? 'open' : 'closed')}>
      <summary>New to this? How to read polygenic tendencies</summary><TendencyHelp /></details>
    <div className="card tpick"><TraitSearch list={list} add={add} /></div>
    <div id="tendencies">{list.map(e => <TendencyCard key={e.id} e={e} s={tend.rows[e.id]} c={c} fresh={tend.fresh.has(e.id)} remove={() => remove(e.id)} />)}</div>
    <p className="footnote"><a href="#" onClick={ev => { ev.preventDefault(); store.del(listKey(key)); emit(); }}>Show the standard list again</a></p>
    <PlannerPanel c={c} tend={tend} />
  </>;
}

const TendencyHelp = () => <div className="t-help-body">
  <p><b>Polygenic</b> means “many genes”. Height, migraine, type 2 diabetes and most other common traits are shaped by thousands of small genetic differences, together with lifestyle, environment and chance. A <b>polygenic score</b> adds up the small differences a person carries into one number.</p>
  <p><b>Why a range, not one answer?</b> Every child receives a random half of each parent's DNA, so brothers and sisters get different mixes. Mendel works out exactly how all the possible mixes spread out. On each chart the <b className="t-c1">coloured curve</b> is all the children these two people could have, and the <b>dashed curve</b> is everyone in the comparison group.</p>
  <p><b>Percentiles.</b> The 70th percentile means a higher score than 70 out of 100 people in the comparison group; the 50th is the middle. Children usually land near the average of their two parents, spread out on both sides of it.</p>
  <p><b>A tendency, not a forecast.</b> These scores capture only part of what genes do, and genes are only part of the story: most children in the top 10% for a condition never develop it, and many in the bottom half do. A measured value (such as a cholesterol test), family history and lifestyle usually say more.</p>
  <p><b>Try it:</b> drag the slider under a chart to move the orange line, and see how many of their children would land in the top 1%, 10% or 25%, compared with everyone else.</p></div>;

function TraitSearch({ list, add }: { list: Chosen[]; add: (e: Chosen) => void }) {
  const [text, setText] = useState(''), [res, setRes] = useState<Json | null>(null), timer = useRef<number>(undefined), seq = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  const search = async (q: string) => {
    const my = ++seq.current;
    let r;
    try { r = await api(`/couple/traits?q=${encodeURIComponent(q.trim())}`); } catch (e) { setRes({ error: (e as Error).message }); return; }
    if (my === seq.current) setRes(r);
  };
  const pick = (h: Json) => { add({ id: h.id, label: h.label, ...(h.needs ? { needs: h.needs } : {}) }); setText(''); setRes(null); };
  const have = new Set(list.map(x => x.id));
  return <>
    <label className="k" htmlFor="tp-q">Add a trait or condition</label>
    <input id="tp-q" type="search" autoComplete="off" spellCheck="false" aria-controls="tp-results" aria-describedby="tp-tip" value={text}
      placeholder="Search, e.g. migraine, asthma, height, acne, or a gene such as FTO" onFocus={() => { if (!res) search(text); }}
      onChange={e => { const v = e.target.value; setText(v); clearTimeout(timer.current); timer.current = setTimeout(() => search(v), 250); }}
      onKeyDown={e => {
        if (e.key === 'Escape') { setText(''); setRes(null); }
        if (e.key === 'Enter') { e.preventDefault(); if (res?.results?.length) pick(res.results[0]); }
      }} />
    <div id="tp-results" className="tp-results">{res && (res.error ? <p className="muted">{res.error}</p> : <>
      {res.results.length ? res.results.map((h: Json) => <button key={h.id} type="button" className="hit" onClick={() => pick(h)}>
        <b>{h.label}</b> {h.kind === 'curated' && <Badge kind="good">curated score</Badge>}{' '}
        {h.needs && <Badge kind="warn">{h.needs === 'apoe' ? 'needs the APOE opt-in' : 'needs the health opt-in'}</Badge>} {have.has(h.id) && <Badge>on the page</Badge>}
        <br /><small className="muted">{h.note || ''}</small></button>)
        : <p className="muted">No trait with usable genetic data matches. Try another word, or ask the AI.</p>}
      {res.note && <p className="muted small">{res.note}</p>}</>)}</div>
    <p className="muted small" id="tp-tip">Or press <b>✦ Ask AI</b> (bottom right) to have the AI research which traits fit a question and add them here.</p>
  </>;
}

function TendencyCard({ e, s, c, fresh, remove }: { e: Chosen; s?: Json; c: Json; fresh: boolean; remove: () => void }) {
  const [top, setTop] = useState(10);  // the slider: the top share of the comparison group
  const title = s?.trait || e.label || e.id, need = s?.locked || e.needs;
  const head = (extra?: ReactNode) => <div className="t-head"><h3>{title} {extra}</h3>
    <button type="button" className="t-x" onClick={remove} aria-label={`Remove ${title}`} title="Remove from this page">×</button></div>;
  const card = (body: ReactNode) => <div className={`card tendency${fresh ? ' t-new' : ''}`} data-tid={e.id}>{body}</div>;
  if (need && (s?.locked || !consented(need))) return card(<>{head()}<Gate k={need} nested /></>);
  if (!s) return card(<>{head()}<p className="muted"><span className="spin" /> Working out the spread among their possible children…</p></>);
  if (s.error) return card(<>{head()}<p className="muted">{s.error}</p></>);
  const [zm, zs] = zOf(s), who = whoOf(s), r = s.child_risk, [f, m] = c.partners;
  const a = Math.abs(zm), level = a < 0.2 ? 'about average' : `${a < 0.5 ? 'slightly ' : a >= 1 ? 'well ' : ''}${zm > 0 ? 'above' : 'below'} average`;
  const ref = REF[s.reference] || 'the comparison group', sid = `t-r-${e.id.replace(/\W/g, '_')}`, bad = asList(e.unverified);
  const shown = [f, m].every(p => store.get(`consent:${p.id}:prs`) === '1');
  return card(<>
    {head(<>{s.kind === 'gwas' ? <Badge kind="info">built from a GWAS study</Badge> : <Badge kind="good">curated polygenic score</Badge>}
      {e.by === 'ai' && <Badge kind="info">✦ added by AI</Badge>}{who !== 'children' && <Badge>{who} only</Badge>}</>)}
    <p className="t-lead">Their {who === 'children' ? 'children’s' : who + '’'} genetic tendency would most likely be <b>{level}</b> compared with {ref}.</p>
    <p>Half of their possible {who} would fall between the <b>{pctOf(zm - 0.674 * zs)}</b> and <b>{pctOf(zm + 0.674 * zs)}</b> percentile, and 9 in 10 between the {pctOf(zm - 1.645 * zs)} and {pctOf(zm + 1.645 * zs)}.</p>
    <div className="t-chart"><TendencyChart s={s} zm={zm} zs={zs} top={top} c={c} /></div>
    <div className="t-slider"><label htmlFor={sid}>Chance of being in the top <output>{top}</output>%</label>
      <input id={sid} type="range" min="50" max="99" step="1" value={100 - top} onChange={ev => setTop(100 - +ev.target.value)} aria-valuetext={`top ${top}%`} /></div>
    <p className="t-answer" aria-live="polite"><TendencyAnswer s={s} zm={zm} zs={zs} top={top} /></p>
    {r && <><p><b>What it could mean for health:</b> on average <b>{share(r.average_pct)}</b> of their {who} would develop {r.outcome}{r.horizon ? ` (${r.horizon})` : ''}, compared
      with {share(r.baseline_pct)} {who === 'children' ? 'people' : who === 'daughters' ? 'women' : 'men'} in general. For the {who} at the low and high ends of the range it would be
      about {num(r.range_pct[0])} and {num(r.range_pct[1])} in 100.</p>
      <IconArray p={r.average_pct / 100} label={`of their ${who} on average`} color="var(--c2)" /></>}
    {e.why && <div className="t-ai"><b>✦ Why the AI added this</b><div className="answer" dangerouslySetInnerHTML={{ __html: md(e.why) }} />
      {bad.length > 0 && <p className="small">Not retrieved while researching, so check before relying on {bad.length === 1 ? 'it' : 'them'}:{' '}
        {bad.map((u, k) => <span key={k}>{k > 0 && ', '}<Ext href={u}>{clip(u, 60)}</Ext></span>)}</p>}</div>}
    <details><summary>What this score measures</summary><p>{s.about || ''}</p>
      <p className="muted">Most of the differences between people in {title} come from things this score cannot see: other genes, rare variants, environment and chance. Treat it as one small piece of the picture.</p></details>
    <details><summary>Where these numbers come from</summary>
      <p>{s.source?.url ? <Ext href={s.source.url}>{s.source.name}</Ext> : s.source?.name || s.id} {s.evidence && <Evidence e={s.evidence} />}</p>
      <p className="muted">{(s.sites || 0).toLocaleString()} variants were read confidently in both genomes{s.coverage != null ? ` (${pct(s.coverage)} of the score's variation)` : ''}. Compared with {ref}.
        {!shown && ' Each parent\'s own position appears on the chart once their own polygenic scores have been opened on their Polygenic scores page.'}</p>
      {asList(s.caveats).length > 0 && <ul>{asList(s.caveats).map((x, k) => <li key={k} className="muted">{str(x)}</li>)}</ul>}
      <p className="muted adv">Children's z against the reference: mean {zm.toFixed(2)}, SD {zs.toFixed(2)}; {s.method || ''}</p></details>
  </>);
}

// the population (dashed) and the couple's possible children (coloured), percentiles on the axis, the children above the
// slider's line shaded, and each parent's own score when both have opened their polygenic scores
function TendencyChart({ s, zm, zs, top, c }: { s: Json; zm: number; zs: number; top: number; c: Json }) {
  const [f, m] = c.partners, pz = s.parents_z || {}, who = whoOf(s);
  const parents = [f, m].every(p => store.get(`consent:${p.id}:prs`) === '1' && pz[p.id] != null) ? [[f.name, pz[f.id]], [m.name, pz[m.id]]] : [];
  const W = 480, base = 124, top0 = 16, H = base + 24 + parents.length * 17;
  const x = (z: number) => 24 + (Math.max(-3.5, Math.min(3.5, z)) + 3.5) / 7 * (W - 48);
  const pdf = (z: number, mu: number, sd: number) => Math.exp(-0.5 * ((z - mu) / sd) ** 2) / (sd * 2.5066283);
  const peak = 1.04 * Math.max(pdf(0, 0, 1), pdf(zm, zm, zs)), y = (d: number) => (base - d / peak * (base - top0)).toFixed(1);
  const curve = (mu: number, sd: number, a = -3.5) => { let p = ''; for (let z = a; z < 3.5; z += 0.05) p += `${p ? 'L' : 'M'}${x(z).toFixed(1)},${y(pdf(z, mu, sd))}`; return `${p}L${x(3.5)},${y(pdf(3.5, mu, sd))}`; };
  const zT = PhiInv(1 - top / 100), xT = +x(zT).toFixed(1), right = xT > W - 90;
  return <><div className="svgwrap"><svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img"
    aria-label={`Their possible ${who} (coloured curve) compared with everyone in the comparison group (dashed curve); the middle child is at the ${pctOf(zm)} percentile`}>
    <path d={`${curve(zm, zs)}L${x(3.5)},${base}L${x(-3.5)},${base}Z`} fill="var(--c1)" fillOpacity=".16" stroke="var(--c1)" strokeWidth="2" />
    <path d={`${curve(zm, zs, zT)}L${x(3.5)},${base}L${xT},${base}Z`} fill="var(--c1)" fillOpacity=".45" />
    <path d={curve(0, 1)} fill="none" stroke="var(--faint)" strokeWidth="1.6" strokeDasharray="5 4" />
    <line x1="24" y1={base} x2={W - 24} y2={base} stroke="var(--border)" />
    {[[1, -2.326], [10, -1.282], [25, -0.674], [50, 0], [75, 0.674], [90, 1.282], [99, 2.326]].map(([p, z]) => <Fragment key={p}>
      <line x1={x(z)} y1={base} x2={x(z)} y2={base + 4} stroke="var(--faint)" /><text x={x(z)} y={base + 16} textAnchor="middle">{ord(p)}</text></Fragment>)}
    <line x1={xT} y1={top0 - 6} x2={xT} y2={base} stroke="var(--c2)" strokeWidth="2" strokeDasharray="4 3" />
    <text x={right ? xT - 6 : xT + 6} y={top0 + 4} textAnchor={right ? 'end' : undefined} style={{ fill: 'var(--c2)', fontWeight: 600 }}>{`top ${top}%`}</text>
    {parents.map(([name, z], i) => {
      const px = x(z);
      return <Fragment key={i}><path d={`M${px},${base - 1}l-5,-9h10z`} fill="var(--c3)" />
        <text x={px} y={base + 36 + i * 17} textAnchor={px < 80 ? 'start' : px > W - 80 ? 'end' : 'middle'} style={{ fill: 'var(--c3)', fontWeight: 600 }}>{`${name} (${pctOf(z)})`}</text></Fragment>;
    })}
  </svg></div>
  <div className="legend"><span><i className="t-c1bg" />their possible {who}</span><span><i className="dash" />everyone in the comparison group</span>
    {parents.length > 0 && <span><i className="t-c3bg" />each parent’s own score</span>}</div></>;
}

function TendencyAnswer({ s, zm, zs, top }: { s: Json; zm: number; zs: number; top: number }) {
  const zT = PhiInv(1 - top / 100), above = 100 * (1 - Phi((zT - zm) / zs)), mdl = s.child_risk?.model, who = whoOf(s);
  return <><b>{cap(share(above))}</b> of their {who} would be in the top {top}% of {REF[s.reference] || 'the comparison group'}, compared with {top} in 100 of everyone in that group.
    {mdl && ` A ${who.replace(/ren$|s$/, '')} right at that line (the ${ord(100 - top)} percentile) would have ${share(100 / (1 + Math.exp(-(mdl.intercept + mdl.log_or_per_sd * zT))))} chance of developing ${s.child_risk.outcome}${s.child_risk.horizon ? ` (${s.child_risk.horizon})` : ''}.`}</>;
}

// ------------------------------------------------------------------ the floating Ask AI panel
// The AI researches the request and adds tendencies to the page (planner mode, mendel/ai.py).

const EXAMPLES = ['Heart and metabolic health', 'Allergies, asthma and eczema', 'Eye, hair and skin pigmentation', 'Common conditions in Middle Eastern populations'];

function planRun(question: string, tend: Tend) {
  const { key, c } = tend, who = c.partners.map((p: Json) => p.id);
  if (!aiAgreed(who, () => planRun(question, tend))) return;  // both partners' agreement, asked in the Access menu
  saveChosen(tend, chosen(tend));  // what the AI adds goes after what the page shows now
  const prev = S.plan.turns.filter(t => t.answer && t.status === 'done' && t.where === aiWhere()).slice(-3);
  const body = { question, provider: S.aiStatus!.provider, ...aiChoice(), ...planConsents(who, key), planner: true, shown: chosen(tend).map(x => x.id),
    history: prev.map(t => ({ q: t.q.slice(0, 2000), a: t.answer.slice(0, 8000) })) };
  S.plan.draft = '';
  streamAnswer('plan', { ...newTurn(question, who), key, consents: () => planConsents(who, key), onPlanner: item => plannerAdd(key, item) }, body);
}

function PlannerPanel({ c, tend }: { c: Json; tend: Tend }) {
  useApp('plan');
  const panel = useRef<HTMLElement>(null), opener = useRef<HTMLButtonElement>(null), box = useRef<HTMLTextAreaElement>(null), form = useRef<HTMLFormElement>(null), focus = useRef<HTMLElement>(null);
  useLayoutEffect(() => { if (focus.current) { focus.current.focus(); focus.current = null; } });
  const plan = S.plan;
  if (plan.key !== tend.key) return null;  // another couple's conversation, until it is reset
  const [f, m] = c.partners, st = S.aiStatus, pv = st?.providers?.[st.provider] || {};
  const show = (on: boolean) => { plan.open = on; focus.current = on ? box.current || panel.current : opener.current; emit('plan'); };
  const draft = (v: string) => { plan.draft = v; emit('plan'); };
  return <>
    <button type="button" className="btn fab" ref={opener} aria-haspopup="dialog" aria-controls="plan" hidden={plan.open} onClick={() => show(true)}>✦ Ask AI</button>
    <aside className="ai-panel" id="plan" ref={panel} role="dialog" aria-labelledby="plan-title" tabIndex={-1} hidden={!plan.open} onKeyDown={e => { if (e.key === 'Escape') show(false); }}>
      <div className="pa-head"><h2 id="plan-title">✦ Ask AI to add traits</h2><button type="button" className="t-x" aria-label="Close" onClick={() => show(false)}>×</button></div>
      <div className="pa-body">
        <p className="muted small">Say what you would like to know about {f.name} and {m.name}'s possible children. The AI researches both genomes and the scientific literature, then adds the polygenic tendencies it finds well supported to this page, each with an explanation. Mendel computes every number itself.</p>
        {!st ? <div className="callout bad">Ask AI cannot be reached.</div>
          : !pv.ready && <div className="callout warn"><b>Set up an AI provider first.</b> {pv.problem || ''} <a href="#/ask">Open Ask AI</a> and choose AI settings.</div>}
        <Thread conv="plan" />
        {st && <form className="ask" ref={form} onSubmit={e => { e.preventDefault(); if (!plan.running && plan.draft.trim()) planRun(plan.draft.trim(), tend); }}>
          <label className="k" htmlFor="plan-q">What would you like to know?</label>
          <textarea id="plan-q" ref={box} rows={3} maxLength={4000} placeholder="e.g. Heart and metabolic health, or allergies and asthma" value={plan.draft}
            onChange={e => draft(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) form.current!.requestSubmit(); }} />
          <div className="pill-tabs">{EXAMPLES.map(x => <a key={x} href="#" onClick={e => { e.preventDefault(); draft(x); box.current!.focus(); }}>{x}</a>)}</div>
          <AiOpts id="plan" />
          <div className="row"><button className="btn" disabled={!pv.ready || !!plan.running}>Research and add</button>
            <button type="button" className="btn ghost" hidden={!plan.turns.length || !!plan.running} onClick={() => { plan.turns = []; emit('plan'); box.current!.focus(); }}>New conversation</button></div>
        </form>}
        <p className="footnote">Only what the AI looks up in {f.name}'s and {m.name}'s results is sent, to the AI provider you set up; sections you have not unlocked stay withheld. AI explanations can be wrong.</p>
      </div></aside>
  </>;
}
