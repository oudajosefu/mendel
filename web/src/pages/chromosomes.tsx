// The Chromosomes page: a person's genome laid out as its chromosomes, with where their results sit (#/chromosomes), and
// one chromosome or a stretch of it in the viewer (#/chromosomes/<a chromosome, band, gene, rsID or chrom:start-end>).
import type { FormEvent } from 'react';
import { Chip, Karyogram, MODULE, openChromosome, unlocked, useChromosomes } from '../chromosomes.tsx';
import { api, person, readyGenomes, useApp, useGenome, useLoad } from '../store.ts';
import type { Genome, Json } from '../store.ts';
import { Loaded } from '../ui.tsx';
import type { PageProps } from '../ui.tsx';
import { clip } from '../util.ts';
import { Viewer } from '../viewer.tsx';

const LOCKED: Record<string, string> = { health: 'health findings', apoe: 'APOE', roh: 'homozygosity' };

export function ChromosomesPage({ args: [loc], q }: PageProps) {
  useApp();
  // the address's genome, else the header's person (a remembered person may have been deleted since)
  const gid = useGenome(q), ready = readyGenomes(), g = ready.find(x => x.id === gid) || ready.find(x => x.id === person()?.id) || ready[0];
  if (!g) return <><h1>Chromosomes</h1><div className="empty">Add a genome to see its chromosomes. <a href="#/add">Add a genome</a></div></>;
  if (loc) return <><h1>Chromosome view <small className="muted">— {g.name}</small></h1><Viewer genome={g.id} target={loc} /></>;
  return <Karyotype g={g} />;
}

function Karyotype({ g }: { g: Genome }) {
  const cs = useChromosomes(), gates = unlocked(g.id).join(',');  // results behind an opt-in are marked only once it is unlocked
  const s = useLoad(() => api<Json>(`/chromosomes/marks?genome=${encodeURIComponent(g.id)}&unlocked=${gates}`), [g.id, gates]);
  const find = (e: FormEvent<HTMLFormElement>) => { e.preventDefault(); const t = (new FormData(e.currentTarget).get('q') as string).trim(); if (t) openChromosome(t, { genome: g.id }); };
  return <>
    <h1>Chromosomes <small className="muted">— {g.name}</small></h1>
    <p className="lead">{g.name}’s genome, laid out as its chromosomes. Choose one to zoom in: to an arm, a band, a gene, and all the way down to the DNA letters, with {g.name}’s own variants marked.</p>
    <form className="search" role="search" onSubmit={find}>
      <input type="search" name="q" autoComplete="off" spellCheck={false} placeholder="Jump to a gene, rsID, band or position, e.g. CFTR, rs4988235, 7q31.2, 7:117,559,590" aria-label="Jump to a gene, rsID, band or position" />
      <button className="btn">Go</button></form>
    <Loaded s={s}>{info => cs ? <Marked g={g} cs={cs} info={info} /> : <p className="muted">Loading…</p>}</Loaded>
  </>;
}

function Marked({ g, cs, info }: { g: Genome; cs: Record<string, Json>; info: Json }) {
  const tip = (m: Json) => `${MODULE[m.module][0]} · ${m.label}${m.detail ? ` — ${m.detail}` : ''}`, at = (m: Json) => `${m.chrom}:${m.start}-${m.end}`;
  const pinned: Json[] = info.items.filter((m: Json) => m.pin && m.module !== 'roh'), runs: Json[] = info.items.filter((m: Json) => m.module === 'roh');
  const used = [...new Set<string>(info.items.filter((m: Json) => m.pin).map((m: Json) => m.module))], sex = g.sex?.call, by: Record<string, Json[]> = {};
  for (const m of pinned) (by[m.chrom] ||= []).push(m);
  return <>
    <div className="card" style={{ marginTop: 14 }}>
      <Karyogram cs={cs} copies={info.copies} nav genome={g.id} label={`${g.name}'s chromosomes`}
        pins={pinned.map(m => ({ chrom: m.chrom, start: m.start, end: m.end, label: m.label, color: MODULE[m.module][1], tip: tip(m), target: at(m) }))}
        spans={runs.map(m => ({ chrom: m.chrom, start: m.start, end: m.end, tip: `${m.label}: ${m.detail}`, target: `${m.chrom}:${Math.max(1, m.start - 2e5)}-${m.end + 2e5}` }))} />
      <div className="legend">{used.map(k => <span key={k}><i style={{ background: MODULE[k][1] }} />{MODULE[k][0]}</span>)}
        {runs.length > 0 && <span><i className="cv-k-roh" />both copies identical (a run of homozygosity)</span>}</div>
      <p className="muted small" style={{ marginTop: 8 }}>{g.name} has 22 pairs of chromosomes, one of each pair inherited from each parent, plus {sex === 'male' ? 'one X and one Y'
        : sex === 'female' ? 'two X chromosomes (and no Y)' : 'the sex chromosomes'}, and the small mitochondrial DNA (MT), inherited from the mother. The stripes are staining bands, used as landmarks. Dots mark where {g.name}’s results sit.
        {info.locked.length > 0 && ` Results from sections you have not unlocked (${info.locked.map((k: string) => LOCKED[k]).join(', ')}) are not shown, whether or not there are any.`}</p></div>
    <h2>Where {g.name}’s results sit</h2>
    {pinned.length ? <div className="card cv-where-list">{Object.entries(by).map(([c, ms]) => <div className="cv-wl" key={c}>
      <a className="cv-wl-c" href={`#/chromosomes/${c}?genome=${encodeURIComponent(g.id)}`}>{c === 'MT' ? 'MT' : `Chr ${c}`}</a>
      <div>{ms.map((m, i) => <Chip key={i} target={at(m)} label={clip(m.label, 44)} genome={g.id} name={m.label} tip={tip(m)} dot={MODULE[m.module][1]} />)}</div></div>)}</div>
      : <p className="muted">Nothing to pin yet.</p>}
    <p className="footnote">Positions are on the GRCh38 reference genome. The pictures are maps, not photographs: real chromosomes are far longer and thinner than they can be drawn.</p>
  </>;
}
