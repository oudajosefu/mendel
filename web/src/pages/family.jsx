// Family: how the people in Mendel are related, parents and children, and what siblings inherited in common.
import { Fragment } from 'react';
import { api, useApp, useLoad } from '../store.js';
import { Badge, Gate, Loaded } from '../ui.jsx';
import { pct } from '../util.js';
import { CHROM_MB } from './person.jsx';

export function FamilyPage() {
  useApp();
  const s = useLoad(() => api('/family').then(f => ({ f }), e => ({ e })), []);
  return <Loaded s={s}>{({ f, e }) => e ? <><h1>Family</h1><div className="empty">{e.message}</div></> : <>
    <h1>Family</h1><p className="lead">How the people in Mendel are related — measured directly from their DNA.</p>
    <Gate k="family"><FamilyView f={f} /></Gate>
  </>}</Loaded>;
}

function FamilyView({ f }) {
  const name = id => f.genomes.find(g => g.id === id)?.name || id, ids = f.genomes.map(g => g.id);
  const pair = (a, b) => f.pairs.find(p => (p.a === a && p.b === b) || (p.a === b && p.b === a));
  const kind = rel => rel === 'parent-child' || rel === 'full siblings' ? 'good' : rel === 'unrelated' ? '' : 'info';
  const trios = f.trios || [];
  return <>
    <div className="card"><h3>Who is related to whom</h3>
      <div className="scroll"><table><thead><tr><th />{ids.map(i => <th key={i}>{name(i)}</th>)}</tr></thead><tbody>
        {ids.map(a => <tr key={a}><th>{name(a)}</th>{ids.map(b => {
          if (a === b) return <td key={b} className="muted">—</td>;
          const p = pair(a, b);
          return <td key={b}><Badge kind={kind(p.relationship)}>{p.relationship}</Badge><span className="adv"><br /><small className="mono">φ={p.kinship} · IBS0={p.ibs0}</small></span></td>;
        })}</tr>)}</tbody></table></div>
      <p className="muted" style={{ marginTop: 8 }}>Parent–child pairs share exactly half their DNA and never have opposite homozygous genotypes; full siblings share about half on average.</p></div>
    {trios.length > 0 && <div className="card"><h3>Parents and children</h3><ul>
      {trios.map((t, i) => <li key={i}><b>{name(t.child)}</b> is the child of <b>{name(t.father)}</b> and <b>{name(t.mother)}</b>{' '}
        — {pct(1 - t.error_rate, 1)} of {t.sites.toLocaleString()} genotypes fit Mendel's laws <small className="muted">(the rest are sequencing errors, mostly in hard-to-read regions)</small></li>)}</ul></div>}
    {(f.siblings || []).map((s, i) => <SiblingMap key={i} s={s} name={name} />)}
  </>;
}

function SiblingMap({ s, name }) {
  const W = 760, rowH = 26, left = 34, x = mb => left + (mb / 250) * (W - left - 10);
  return <div className="card"><h3>What {name(s.a)} and {name(s.b)} inherited in common</h3>
    <p className="muted">Each bar is a chromosome. The top half shows where both siblings received the <b>same copy from their father</b> ({name(s.father)}), the bottom half the same copy from their mother ({name(s.mother)}). Gaps are places they received different copies.</p>
    <div className="svgwrap"><svg viewBox={`0 0 ${W} ${22 * rowH + 10}`} width="100%" role="img" aria-label="Sibling inheritance map">
      {Array.from({ length: 22 }, (_, i) => {
        const c = String(i + 1), y = 8 + i * rowH;
        return <Fragment key={c}><text x={left - 6} y={y + 13} textAnchor="end">{c}</text>
          <rect x={x(0)} y={y} width={x(CHROM_MB[c]) - x(0)} height={rowH - 8} rx="4" fill="var(--surface-2)" />
          {[['paternal', 0], ['maternal', (rowH - 8) / 2]].flatMap(([side, dy]) => (s[side]?.segments || []).filter(g => g.chrom === c).map((seg, k) =>
            <rect key={`${side}${k}`} x={x(seg.start / 1e6)} y={y + dy} width={Math.max(1, x(seg.end / 1e6) - x(seg.start / 1e6))} height={(rowH - 8) / 2}
              fill={seg.shared ? (side === 'paternal' ? 'var(--c3)' : 'var(--c2)') : 'transparent'}>
              <title>{`${side} copy ${seg.shared ? 'shared' : 'different'}: ${(seg.start / 1e6).toFixed(1)}–${(seg.end / 1e6).toFixed(1)} Mb`}</title></rect>))}
        </Fragment>;
      })}
    </svg></div>
    <div className="legend"><span><i style={{ background: 'var(--c3)' }} />same copy from father — {pct(s.paternal?.shared_fraction)}</span>
      <span><i style={{ background: 'var(--c2)' }} />same copy from mother — {pct(s.maternal?.shared_fraction)}</span></div>
    <p className="muted" style={{ marginTop: 8 }}>Siblings share about 50% from each parent on average. Each change along a bar marks a crossover in one of the two children's eggs or sperm — here {s.paternal?.switches} on the paternal side and {s.maternal?.switches} on the maternal side.</p></div>;
}
