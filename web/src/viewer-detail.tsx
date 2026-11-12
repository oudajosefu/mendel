// What the chromosome viewer (viewer.tsx) says in words about the stretch on screen: the card that explains what was
// clicked, the caption and key for the current depth, the agreement that unlocks a hidden section, the variants as a
// table with the limits and sources, and the DNA letters with the person's own letters under the reference. Simple
// words by default; the Advanced view adds coordinates, both strands and call details.
import { Fragment, memo } from 'react';
import type { CSSProperties, KeyboardEvent, MouseEvent, ReactNode } from 'react';
import { DETAIL, KNOWN, MODULE, clamp, letters, n0, sizeOf } from './chromosomes.tsx';
import { S, nameOf, store } from './store.ts';
import type { Json } from './store.ts';
import { AskLink, Confidence, Ext, GATES, Join, VariantTable } from './ui.tsx';
import { clip } from './util.ts';
import type { Sel, View } from './viewer.tsx';

export const SIZES = [60, 120, 300, 600, 1200, 3000, 6000];  // the DNA letters shown at once
export const IMPACT: Record<string, [colour: string, words: string]> = { lof: ['var(--bad)', 'likely stops the protein from being made properly'], protein: ['var(--c2)', 'changes the protein'],
  silent: ['var(--c5)', 'in the coding part, protein unchanged'], other: ['var(--faint)', 'outside the coding parts'] };
const AA: Record<string, [short: string, name: string]> = { A: ['Ala', 'alanine'], R: ['Arg', 'arginine'], N: ['Asn', 'asparagine'], D: ['Asp', 'aspartate'], C: ['Cys', 'cysteine'],
  Q: ['Gln', 'glutamine'], E: ['Glu', 'glutamate'], G: ['Gly', 'glycine'], H: ['His', 'histidine'], I: ['Ile', 'isoleucine'],
  L: ['Leu', 'leucine'], K: ['Lys', 'lysine'], M: ['Met', 'methionine'], F: ['Phe', 'phenylalanine'], P: ['Pro', 'proline'],
  S: ['Ser', 'serine'], T: ['Thr', 'threonine'], W: ['Trp', 'tryptophan'], Y: ['Tyr', 'tyrosine'], V: ['Val', 'valine'],
  '*': ['Stop', 'a stop signal'], X: ['?', 'unknown'] };
const AA3 = Object.fromEntries(Object.values(AA).concat([['Ter', 'a stop signal']]));
export const COMP: Record<string, string> = { A: 'T', C: 'G', G: 'C', T: 'A', N: 'N' };
// what a change does, in plain words (the first that matches the consequence bcftools csq gives)
const EFFECT: [RegExp, string][] = [
  [/stop_gained/, 'It puts a stop signal part-way through the gene, so the protein would be cut short.'],
  [/frameshift/, 'It shifts how the rest of the gene is read (a frameshift), which usually changes the protein from here on.'],
  [/splice_(donor|acceptor)/, 'It sits at a splice site, where the pieces of the gene are joined, and may change how they are joined.'],
  [/start_lost/, 'It changes the signal where the protein starts.'],
  [/stop_lost/, 'It removes the normal stop signal, so the protein would run on.'],
  [/missense/, 'It swaps one building block (amino acid) of the protein for another.'],
  [/inframe_deletion/, 'It removes one or more building blocks (amino acids) from the protein and leaves the rest as it is.'],
  [/inframe_insertion/, 'It adds one or more building blocks (amino acids) to the protein and leaves the rest as it is.'],
  [/inframe/, 'It changes a few building blocks (amino acids) of the protein and leaves the rest as it is.'],
  [/synonymous|stop_retained/, 'It changes a DNA letter but not the protein (a “silent” change).'],
  [/splice_region/, 'It lies close to a splice site, where the pieces of the gene are joined. Most such changes have no effect.'],
  [/_utr/, 'It is in a part of the gene that is copied into a message but not turned into protein. Most such changes have no known effect.'],
  [/non_coding/, 'It is in a gene that does not code for a protein.'],
  [/intron/, 'It is in an intron: a stretch inside the gene that is cut out before the protein is made. Most such changes have no known effect.'],
  [/./, 'It lies between genes. Most such changes have no known effect.'],
];
const WORDS = [['Chromosome', 'one very long DNA molecule, wound up with proteins. Most human cells have 46: 23 from each parent.'],
  ['Band', 'a stripe that shows when a chromosome is stained. Bands are numbered outwards from the centromere on the short arm (p) and the long arm (q), so 7q31.2 is chromosome 7, long arm, region 3, band 1, sub-band 2.'],
  ['Centromere', 'the pinched part of a chromosome, which divides it into its short and long arm.'],
  ['Gene', 'a stretch of DNA with the instructions for making something the body needs, most often a protein. People have about 20,000 protein-coding genes.'],
  ['Exon and intron', 'an exon is a part of a gene that is kept in the message the cell uses; an intron is a part between exons that is copied, then cut out.'],
  ['Base (letter)', 'one letter of DNA: A, C, G or T. Across the two strands of DNA, A always pairs with T and C with G.'],
  ['Codon and amino acid', 'a codon is three DNA letters that tell the cell to add one amino acid, a building block of a protein, or to stop.'],
  ['Variant', 'a place where a person’s DNA differs from the reference sequence. Most variants have no effect on health.'],
  ['Reference genome', 'a standard example sequence that everyone’s DNA is compared against. It was pieced together from several people and is nobody’s “normal” genome.'],
  ['Copy', 'you inherit one copy of each chromosome from each parent. Where the two copies carry different letters you are heterozygous; where they carry the same, homozygous.'],
  ['Sister chromatids', 'the two identical halves of a chromosome that has been copied before a cell divides. They carry the same DNA.'],
  ['Read', 'the sequencing machine reads each stretch of DNA many times. More reads at a place give more confidence in the letters reported there.']];

// ------------------------------------------------------------------ naming what is on screen

// what each copy of the chromosome on screen is called: by the parent it came from where that is known
export function copyNames(v: View): string[] {
  const n = v.info?.copies ? v.info.copies[v.chrom!] : 2, p = v.info?.parents, male = S.genomes.find(g => g.id === v.gid)?.sex?.call === 'male';
  if (v.chrom === 'MT') return ['from the mother'];
  if (n === 1) return [v.chrom === 'Y' ? 'from the father' : male ? 'from the mother' : 'the one copy'];
  if (n === 0) return ['reference'];
  return p ? [`from ${nameOf(p.father)}`, `from ${nameOf(p.mother)}`].map(x => clip(x, 16)) : ['copy 1', 'copy 2'];
}
export const keyOf = (s: Sel): string => s.kind === 'gene' ? `g${s.obj.symbol}` : s.kind === 'variant' ? `v${s.obj.pos}${s.obj.ref}${s.obj.alt}` : s.kind === 'mark' ? `m${s.obj.module}${s.obj.label}${s.obj.start}`
  : s.kind === 'known' ? `c${s.obj.vid}` : s.kind === 'gwas' ? `w${s.obj.pos}${s.obj.trait}` : s.kind === 'pos' ? `p${s.obj.pos}` : s.kind === 'sv' ? `s${s.obj.start}${s.obj.type}` : `h${s.obj.label}`;
const zyg = (x: Json, names: string[]) => x.zygosity === 'hom' ? 'on both copies' : x.zygosity === 'hemi' ? 'on the single copy' : x.copy != null ? `on the copy ${names[x.copy]}` : 'on one of the two copies';
const plural = (n: number, one: string, many: string) => n === 1 ? one : many;
const change = (x: Json) => x.kind === 'snv' ? `${x.ref} → ${x.alt}` : x.kind === 'del' ? `${x.ref.length - 1} ${plural(x.ref.length - 1, 'letter', 'letters')} missing`
  : x.kind === 'ins' ? `${x.alt.length - 1} ${plural(x.alt.length - 1, 'letter', 'letters')} added` : `${clip(x.ref, 8)} → ${clip(x.alt, 8)}`;
export const variantTip = (x: Json, names: string[]): string => `${x.gene ? x.gene + ' ' : ''}${x.hgvs_p || ''} ${change(x)} ${zyg(x, names)}${x.clinvar ? ` · ClinVar: ${x.clinvar.sig}` : ''}${x.rsid ? ` · ${x.rsid}` : ''}`.replace(/\s+/g, ' ').trim();
const stateAt = (reads: [number, number, string, number | null][] | null | undefined, p: number) => (reads || []).find(([a, b]) => a <= p && b >= p)?.[2] ?? null;
// the opt-ins that hide something in the stretch on screen (the window that was fetched is wider): a gene linked to
// hereditary cancer or neurodegeneration within reach of it, or the APOE locus
export const lockedNow = (v: View): string[] => { const d = v.data; return !d || !d.shown ? [] : d.locked.filter((k: string) => k === 'health' ? d.genes.some((g: Json) => g.sensitive && g.start - 2000 <= v.end && g.end + 2000 >= v.start) : v.chrom === '19' && v.start < 45e6 && v.end > 44.8e6); };
const Base = ({ ch }: { ch: string }) => <b className={`cv-b cv-n${ch}`}>{ch}</b>;
const Mono = ({ children }: { children?: ReactNode }) => <span className="mono">{children}</span>;

// ------------------------------------------------------------------ the card that explains what was clicked

export function Detail({ v }: { v: View }) {
  const d = v.data!, s = v.sel, simple = !S.advanced, who = nameOf(v.gid), names = copyNames(v);
  const look = (p: number, label = 'Show the DNA letters here') => <button type="button" className="btn ghost small" onClick={() => v.openLetters(p, null, true)}>{label}</button>;
  const fit = (a: number, b: number, label: string) => <button type="button" className="btn ghost small" onClick={() => v.glide(Math.max(1, a), Math.min(v.len, b))}>{label}</button>;
  const ask = (q: string, label: string) => <AskLink who={v.gid} q={q} label={label} />;
  const mineHere = (a: number, b: number) => (v.marks || []).filter(m => m.chrom === v.chrom && m.start <= b && m.end >= a);
  const related = (ms: Json[]) => ms.length > 0 && <div className="cv-rel"><b>In {who}'s results</b><ul>{ms.slice(0, 8).map((m, i) => <li key={i}><span className="cv-dot" style={{ background: MODULE[m.module][1] }} />
    <a href={`#/p/${v.gid}/${MODULE[m.module][2]}`}>{MODULE[m.module][0]}</a>: {m.label}{m.detail && <span className="muted"> — {m.detail}</span>}</li>)}</ul></div>;
  const stars = (n?: number | null) => '★'.repeat(n || 0);
  let h;
  if (!s) {
    const at = (p: number) => v.cs!.bands.find((x: [number, number, string, string]) => x[0] <= p && x[1] >= p)?.[2], b1 = at(Math.round(v.start)), b2 = at(Math.round(v.end));
    h = <><h3>{v.chrom === 'MT' ? 'Mitochondrial DNA' : `Chromosome ${v.chrom}`}{b1 && v.span() < v.len && <> <small className="muted">{b1}{b2 !== b1 ? `–${b2}` : ''}</small></>}</h3>
      <p>{summaryNow(v)}</p><div className="row cv-actions">{look(Math.round((v.start + v.end) / 2), 'Show the DNA letters at the centre')}</div>
      <p className="muted small">Click a gene, a variant or a marker to read about it.</p></>;
  } else if (s.kind === 'variant') {
    const x = s.obj, cl = x.clinvar, eff = EFFECT.find(([rx]) => rx.test(x.consequence || 'intergenic'))![1], gw: Json[] = d.known ? d.known.gwas.filter((k: Json) => k.pos >= x.pos && k.pos <= x.end) : [];
    const m = (x.hgvs_p || '').match(/^p\.([A-Z][a-z]{2})(\d+)([A-Z][a-z]{2})$/), nd = x.ref.length - 1, ni = x.alt.length - 1;
    const what = x.kind === 'snv' ? <>the reference has <Base ch={x.ref} /> and {who} has <Base ch={x.alt} /></>
      : x.kind === 'del' ? <>{nd} {plural(nd, 'letter', 'letters')} of the reference (<Mono>{clip(x.ref.slice(1), 24)}</Mono>) {plural(nd, 'is', 'are')} missing</>
      : x.kind === 'ins' ? <>{ni} extra {plural(ni, 'letter', 'letters')} (<Mono>{clip(x.alt.slice(1), 24)}</Mono>) {plural(ni, 'is', 'are')} added</>
      : <>the reference has <Mono>{clip(x.ref, 20)}</Mono> and {who} has <Mono>{clip(x.alt, 20)}</Mono></>;
    const rows = [['Locus (GRCh38)', <Mono>{x.chrom}:{x.pos} {clip(x.ref, 30)}&gt;{clip(x.alt, 30)}</Mono>], ['rsID', x.rsid && <Ext href={`https://www.ncbi.nlm.nih.gov/snp/${x.rsid}`}>{x.rsid}</Ext>],
      ['Zygosity', x.zygosity + (x.copy != null ? ` · ${x.copy ? 'maternal' : 'paternal'} copy (by transmission)` : '')], ['Consequence', (x.consequence || '').replace(/&/g, ', ')], ['Protein', x.hgvs_p],
      ['Transcript', x.transcript], ['DP / GQ / QUAL', [x.dp, x.gq, x.qual].map(z => z ?? '—').join(' / ')], ['AD', x.ad?.join(', ')], ['FILTER', x.filter], ['ClinVar review', cl?.review]];
    h = <><h3>{x.kind === 'snv' ? 'A one-letter difference' : x.kind === 'del' ? 'Missing letters (a deletion)' : x.kind === 'ins' ? 'Extra letters (an insertion)' : 'A change of several letters'}
      {x.gene && <> in <i>{x.gene}</i></>} <Confidence c={x.confidence} /></h3>
      <p>At <Mono>{x.chrom}:{n0(x.pos)}</Mono>, {what}, {zyg(x, names)}{x.zygosity === 'het' && x.copy == null && d.copies.n === 2 && <span className="muted"> (which one is not known)</span>}.</p>
      <p>{eff}{m && ` Here: ${AA3[m[1]] || m[1]} at position ${m[2]} becomes ${AA3[m[3]] || m[3]}.`}</p>
      {cl ? <p>ClinVar, a public archive of how laboratories classify variants, lists it as <Ext href={cl.url}>{cl.sig}</Ext> {stars(cl.stars)}{cl.conditions && <span className="muted"> for {clip(cl.conditions, 140)}</span>}.
        {cl.plp && ' A classification is not a diagnosis: it needs confirming in a clinical laboratory.'}</p>
        : <p className="muted">No disease-related classification in ClinVar. Most variants are harmless differences between people.</p>}
      {gw.length > 0 && <p>Large studies link this position to: <Join items={gw.slice(0, 3).map(k => <b>{k.trait}</b>)} by=", " />. Each link is a small statistical effect across many people, not a prediction for one person.</p>}
      {(cl?.plp || gw.length > 0) && <p className="callout small"><b>What this does not mean.</b> It is not a diagnosis, and it does not give {who}’s overall chance of anything: other variants, the rest of life and chance all matter, and sequencing can be wrong.</p>}
      {x.flags?.length ? <p className="muted">How it was read: {x.flags.join('; ')}{x.dp != null && ` (${x.dp} reads)`}.</p> : x.dp != null && <p className="muted">Read {x.dp} times.</p>}
      {related(mineHere(x.pos, x.end))}
      {!simple && <dl className="kv">{rows.filter(r => r[1] != null && r[1] !== '').map(([k, val]) => <Fragment key={k}><dt>{k}</dt><dd>{val}</dd></Fragment>)}</dl>}
      <div className="row cv-actions">{look(x.pos)}{x.gene && <a className="btn ghost small" href={`#/gene/${encodeURIComponent(x.gene)}?genome=${encodeURIComponent(v.gid)}`}>Open the {x.gene} page</a>}
        {ask(`What is known about the variant ${x.rsid || `${x.chrom}:${x.pos} ${x.ref}>${x.alt}`}${x.gene ? ` in ${x.gene}` : ''}${x.hgvs_p ? ` (${x.hgvs_p})` : ''}, and what does it mean that ${who} carries it ${zyg(x, ['copy 1', 'copy 2'])}?`, 'Ask AI about this variant')}</div></>;
  } else if (s.kind === 'gene') {
    const g = s.obj, info = v.geneInfo?.sym === g.symbol ? v.geneInfo?.r : null, locked = g.sensitive && d.locked.includes('health'), size = g.end - g.start + 1;
    const conds: Json[] = info ? (info.conditions || []).filter((c: Json) => c.rank <= 3).slice(0, 6) : [], mine: Json[] | null = d.shown ? d.items.filter((x: Json) => x.gene === g.symbol) : null;
    const sum = info?.gene.summary ? clip(info.gene.summary.split('\n')[0], simple ? 330 : 700) : '', biotype = g.biotype.replace(/_/g, ' '), pad = Math.round(size / 12) + 200;
    h = <><h3><i>{g.symbol}</i> <small className="muted">{g.name || ''}</small></h3>
      <p>{simple ? `A gene is a stretch of DNA that holds the instructions for one of the body's working parts, usually a protein. This one is ${n0(size)} letters long and is read ${g.strand === '-' ? 'from right to left' : 'from left to right'}${
        g.cds ? `; only its thick blocks (${g.cds.length} coding pieces, called exons) are turned into protein` : g.biotype !== 'protein_coding' ? `; it does not code for a protein (${biotype})` : ''}.`
        : <><Mono>{v.chrom}:{n0(g.start)}–{n0(g.end)}</Mono> · {sizeOf(size)} · {g.strand === '-' ? 'reverse' : 'forward'} strand · {biotype}{g.transcript && ` · ${g.transcript} (${g.exons ? `${g.exons.length} exons` : 'exons at higher zoom'})`}</>}</p>
      {sum && <p>{sum}{info?.gene.summary_source && <span className="muted small"> ({info.gene.summary_source})</span>}</p>}
      {conds.length > 0 && <p><b>Linked conditions</b>: <Join items={conds.map(c => <a href={`#/condition/${encodeURIComponent(c.id)}?genome=${encodeURIComponent(v.gid)}`}>{c.name}</a>)} /></p>}
      {locked ? <p className="callout warn small">{who}'s variants in {g.symbol} stay hidden until health findings are unlocked (below).</p>
        : mine && <p>{mine.length ? <>{who} has <b>{mine.length}</b> {plural(mine.length, 'variant', 'variants')} {d.shown === 'notable' ? 'that change the protein or are classified in ClinVar' : 'in the part of it in view'}
          {d.shown === 'all' && `, ${mine.filter(x => x.impact === 'lof' || x.impact === 'protein').length} of them protein-changing`}.</>
          : `No ${d.shown === 'notable' ? 'protein-changing or ClinVar-classified ' : ''}variant of ${who}'s in the part of it in view.`} Most variants are harmless.</p>}
      {related(mineHere(g.start, g.end).filter(m => !m.gene || m.gene === g.symbol))}
      <div className="row cv-actions">{fit(g.start - pad, g.end + pad, 'Fit the gene')}
        {g.cds && look(g.strand === '-' ? g.cds[g.cds.length - 1][1] - Math.min(v.size, 60) / 2 + 3 : g.cds[0][0] + Math.min(v.size, 60) / 2 - 3, 'Letters where the protein starts')}
        <a className="btn ghost small" href={`#/gene/${encodeURIComponent(g.symbol)}?genome=${encodeURIComponent(v.gid)}`}>Open the gene page</a>
        {ask(`What does the gene ${g.symbol} do, and does ${who}'s DNA show anything notable in it?`, 'Ask AI about this gene')}</div></>;
  } else if (s.kind === 'mark') {
    const m = s.obj, [name, colour, page] = MODULE[m.module];
    h = <><h3><span className="cv-dot" style={{ background: colour }} /> {m.label}</h3><p>{name}: {m.kind}{m.detail && ` — ${m.detail}`}{m.gene && <> · <i>{m.gene}</i></>}.</p>
      <p className="muted small">This marker shows where a result from {who}'s {name} page sits on the chromosome. The page itself explains what it means.</p>
      <div className="row cv-actions"><a className="btn small" href={`#/p/${v.gid}/${page}`}>Open {name}</a>{fit(m.start - 300, m.end + 300, 'Zoom to it')}{m.end - m.start < 2000 && look(Math.round((m.start + m.end) / 2))}</div></>;
  } else if (s.kind === 'gwas') {
    const k = s.obj;
    h = <><h3>A position studied for: {k.trait}</h3>
      <p>A genome-wide association study{k.author && ` (${k.author} ${k.year || ''})`} found that people with <b className="mono">{k.risk_allele || '?'}</b> at <Mono>{v.chrom}:{n0(k.pos)}</Mono>{k.rsid && ` (${k.rsid})`} differ
        slightly, on average, in <b>{k.trait}</b>{k.or_beta != null && ` (effect ${k.or_beta}${k.ci ? ` ${k.ci}` : ''}, p = ${(+k.p_value).toExponential(1)})`}.</p>
      <p>{k.risk_count != null ? <>{who} has <b>{k.risk_count}</b> {plural(k.risk_count, 'copy', 'copies')} of that allele{k.genotype && <> (letters here: <Mono>{k.genotype}</Mono>)</>}.</>
        : `${who}'s count of that allele could not be worked out${k.note ? `: ${k.note}` : ''}.`}{k.risk_count != null && k.note && <span className="muted"> {k.note}.</span>}</p>
      <p className="muted small">One such variant has a small effect and does not predict anything for one person; most studies are of people of European ancestry.
        {k.n > 1 && ` ${k.n} associations are recorded at this position${k.traits?.length > 1 ? `: ${k.traits.join('; ')}` : ''}.`}</p>
      <div className="row cv-actions">{look(k.pos)}{k.url && <a className="btn ghost small" href={k.url} target="_blank" rel="noopener">GWAS Catalog</a>}
        {ask(`What is known about ${k.rsid || `${v.chrom}:${k.pos}`} and ${k.trait}, and what does ${who}'s genotype there mean?`, 'Ask AI about this')}</div></>;
  } else if (s.kind === 'known') {
    const k = s.obj, st = stateAt(d.reads, k.pos);
    h = <><h3>A variant ClinVar lists as {k.sig.toLowerCase()} {stars(k.stars)}</h3>
      <p><Mono>{v.chrom}:{n0(k.pos)} {clip(k.ref, 20)}&gt;{clip(k.alt, 20)}</Mono>{k.gene && <> in <i>{k.gene}</i></>}{k.conditions && `, for ${clip(k.conditions, 200)}`}.</p>
      <p>{k.carried ? <><b>{who} carries it.</b> This needs confirming in a clinical laboratory before it means anything for health.</>
        : st === 'ref' || st === 'var' ? <>{who} does <b>not</b> carry it: this position was read confidently.</> : <>Whether {who} carries it is <b>not assessed</b>: this position was not read confidently.</>}</p>
      <div className="row cv-actions">{look(k.pos)}<a className="btn ghost small" href={k.url} target="_blank" rel="noopener">ClinVar record</a></div></>;
  } else if (s.kind === 'sv') {
    const k = s.obj;
    h = <><h3>{k.caller} {k.type} call</h3><p><Mono>{k.chrom}:{n0(k.start)}–{n0(k.end)}</Mono> · {sizeOf(k.end - k.start + 1)}{k.cn != null && ` · copy number ${k.cn}`} · {k.gt || ''} · {k.filter}</p>
      <p className="muted small">Structural calls from short reads have imprecise ends and many false positives; they are shown for orientation only.</p></>;
  } else if (s.kind === 'hl') {
    const x = s.obj;
    h = <><h3>{x.label}</h3><p>{x.tip || 'What you came here to see.'} <Mono>{x.chrom}:{n0(x.start)}{x.end > x.start && `–${n0(x.end)}`}</Mono></p>
      <div className="row cv-actions">{fit(x.start - 300, x.end + 300, 'Zoom to it')}{x.end - x.start < 2000 && look(Math.round((x.start + x.end) / 2))}</div></>;
  } else h = <Position v={v} p={s.obj.pos} />;
  return <div className="card cv-card">{s && <button type="button" className="t-x cv-unsel" aria-label="Clear the selection" onClick={() => v.select(null)}>×</button>}{h}</div>;
}

// the server's sentence is for the window it sent; this one is for what is on screen
function summaryNow(v: View): string {
  const d = v.data!, a = Math.round(v.start), b = Math.round(v.end), genes: Json[] = d.genes.filter((g: Json) => g.start <= b && g.end >= a && g.biotype === 'protein_coding'), who = nameOf(v.gid);
  const s = `${n0(b - a + 1)} letters of ${v.chrom === 'MT' ? 'the mitochondrial DNA' : `chromosome ${v.chrom}`} are in view, with ${genes.length
    ? `${genes.length} protein-coding ${plural(genes.length, 'gene', 'genes')}${genes.length <= 5 ? ` (${genes.map(g => g.symbol).join(', ')})` : ''}` : 'no protein-coding gene'}.`;
  if (d.copies.n === 0) return `${s} ${who} has no Y chromosome.`;
  if (d.shown !== 'all') return s;
  const it: Json[] = d.items.filter((x: Json) => x.pos <= b && x.end >= a);
  return `${s} ${who} differs from the reference at ${it.length} ${plural(it.length, 'place', 'places')} here${lockedNow(v).length ? ' (not counting what is locked)' : ''}${
    it.length ? `; ${it.filter(x => x.impact === 'lof' || x.impact === 'protein').length} of them change a protein` : ''}.`;
}

// one DNA letter: where it is in a gene, the codon it belongs to, and what this person has there
function Position({ v, p }: { v: View; p: number }) {
  const L = v.lets?.region && v.lets.region.start <= p && v.lets.region.end >= p ? v.lets : null, simple = !S.advanced, who = nameOf(v.gid);
  if (!L) return <><h3>Position {v.chrom}:{n0(p)}</h3><p className="muted">Loading the letters…</p></>;
  const ref = L.sequence[p - L.region.start], st = stateAt(L.reads, p), inside = (g: Json) => g.start <= p && g.end >= p, has = (xs: [number, number][] | null | undefined) => (xs || []).some(([a, b]) => a <= p && b >= p);
  const g = L.genes.find((x: Json) => inside(x) && x.biotype === 'protein_coding') || L.genes.find(inside), sym = g && <i>{g.symbol}</i>;
  let cod = null;
  for (const c of L.codons || []) for (const it of c.items) if (it[2].includes(p)) cod = it;
  const here: Json[] = L.items.filter((x: Json) => x.pos <= p && x.end >= p), gw: Json[] = L.known ? L.known.gwas.filter((k: Json) => k.pos === p) : [], cl: Json[] = L.known ? L.known.clinvar.filter((k: Json) => k.pos === p) : [], n = L.copies.n;
  const pick = (kind: Sel['kind'], obj: Json) => (e: MouseEvent) => { e.preventDefault(); v.select({ kind, obj }, true); };
  return <><h3>Position <Mono>{v.chrom}:{n0(p)}</Mono></h3>
    <p>The reference letter here is <Base ch={ref} />, {!g ? 'between genes' : has(g.cds) ? <>in a coding part (exon) of {sym}</> : has(g.exons) ? <>in a part of {sym} that is copied but not turned into protein</>
      : <>in an intron of {sym}, a stretch that is cut out before the protein is made</>}.
      {cod && ` It is letter ${cod[2].indexOf(p) + 1} of codon ${cod[0]}, which stands for ${AA[cod[1]]?.[1] || cod[1]}${simple ? ' (a codon is three letters that stand for one building block of the protein)' : ` (${AA[cod[1]]?.[0] || cod[1]})`}.`}</p>
    <p>{n === 0 ? `${who} has no Y chromosome.` : here.length ? <>{who} has a variant here: <Join items={here.map(x => <a href="#" onClick={pick('variant', x)}>{change(x)}</a>)} by=", " />.</>
      : st === 'ref' ? `${who} has the same letter${n === 2 ? ' on both copies' : ''}: this position was read confidently.`
      : st === 'low' ? <>No difference was called for {who}, but this position was <b>not read confidently</b>, so one cannot be ruled out.</>
      : L.locked.length ? `What ${who} has here is hidden until the locked section is unlocked.` : <>This position was <b>not read</b> in {who}'s data.</>}</p>
    {gw.length > 0 && <p>Large studies link this position to <Join items={gw.map(k => <><a href="#" onClick={pick('gwas', k)}><b>{k.trait}</b></a>
      {k.risk_count != null && ` (${who}: ${k.risk_count} of the “${k.risk_allele}” allele)`}</>)} by=", " />.</p>}
    {cl.length > 0 && !simple && <p>ClinVar records here: <Join items={cl.map(k => <><Ext href={k.url}>{clip(k.ref, 6)}&gt;{clip(k.alt, 6)} {k.sig}</Ext>{k.carried && ' (carried)'}</>)} by="; " />.</p>}</>;
}

// ------------------------------------------------------------------ what is on the screen, in words

// a caption for the current depth, how many copies there are, and the key to the marks
export function Help({ v }: { v: View }) {
  const sp = v.span(), d = v.data, simple = !S.advanced, n = d ? d.copies.n : 2, p = v.info?.parents, who = nameOf(v.gid), bands = v.cs!.bands;
  const cap = v.chrom === 'MT' ? 'Mitochondrial DNA is a small loop of 16,569 letters that sits outside the chromosomes, in the parts of the cell that turn food into energy. Every cell holds many copies of it, and it is inherited from the mother. A variant here can be in only some of those copies, which these files do not measure.'
    : sp > KNOWN ? `You are looking at ${sp >= v.len ? 'the whole of' : 'a large part of'} chromosome ${v.chrom}: one very long DNA molecule of ${letters(v.len)}, ${n === 0 ? `which ${who} does not have (only males do)` : 'found in nearly every cell of the body'}. The striped bar is its map. The stripes are landmarks that appear when chromosomes are stained, and they give every place an address such as ${bands.length ? v.chrom + bands[Math.min(3, bands.length - 1)][2] : ''}. The grey hills show how crowded with genes each part is.`
    : sp > DETAIL ? 'Each line is a gene: a stretch of DNA that holds the instructions for making something the body needs, most often a protein. The blocks on it are its exons, the pieces that are kept and used; the thin line between them (introns) is cut out. The arrow by its name shows the direction it is read. Genes are drawn to scale, which is why some look tiny.'
    : sp > 250 ? 'Now single differences show. Each mark in the variants track is a variant: a place where this genome differs from the reference genome, a standard example sequence that scientists compare everyone’s DNA against. The reference is not a “normal” or healthy genome, and a difference from it is not an error: everyone has 4 to 5 million of them, and most have no known effect.'
    : 'This close, each coloured block is one DNA letter (a base): A, C, G or T. In the coding parts of a gene, three letters in a row (a codon) stand for one building block of a protein.';
  const key = (cls: string, bg: string, text: string) => <span key={text}><i className={cls || undefined} style={bg ? { background: bg } : undefined} />{text}</span>;
  return <details className="card cv-card" open={store.get('cv:help') !== 'closed'} onToggle={e => store.set('cv:help', e.currentTarget.open ? 'open' : 'closed')}><summary>What am I looking at?</summary>
    {simple ? <><p>{cap}</p>
      {v.chrom !== 'MT' && n === 2 && <p><b>Two copies.</b> {who} has two copies of chromosome {v.chrom}, one inherited from each parent. They are almost identical; the variants track has a lane for each. A mark across both lanes is on both
        copies; a short mark in the middle is on one copy, and which one is not known{p ? ' unless a parent’s genome settles it' : '. If both parents are in Mendel and family comparisons are unlocked, Mendel can tell which copy came from which parent'}.</p>}
      {v.chrom !== 'MT' && n === 1 && <p><b>One copy.</b> {v.chrom === 'Y' ? `The Y chromosome is passed from father to son, so ${who} has a single copy.`
        : `A male has one X chromosome, inherited from his mother, so ${who} has a single copy of this stretch${d?.copies.par.length ? ' (except in the small region it shares with the Y)' : ''}.`}</p>}
      <details className="cv-words"><summary>Words used here</summary><dl>{WORDS.map(([k, t]) => <Fragment key={k}><dt>{k}</dt><dd>{t}</dd></Fragment>)}</dl></details></>
      : <p className="muted small">GRCh38, 1-based. Variants: PASS and non-PASS small-variant calls from the normalised VCF with bcftools csq consequences on MANE Select; reference state from gVCF blocks.
        {p ? ' Phase: by transmission from both parents (copy 1 paternal, copy 2 maternal).' : ' Heterozygous calls are unphased.'}</p>}
    {v.twin && <p><b>Sister chromatids.</b> Before a cell divides it copies every chromosome. The copy stays attached at the centromere, which gives the X shape seen under a microscope. The two halves are sister chromatids: identical
      duplicates of the same copy, so either one shows the same DNA. (Most of the time a chromosome is a single thread.)</p>}
    <div className="legend cv-legend">
      {simple ? [key('', 'var(--c3)', 'a difference from the reference'), key('', 'var(--c4)', 'classified in ClinVar as disease-causing')]
        : [...Object.entries(IMPACT).map(([k, [c]]) => key('', c, k === 'lof' ? 'pLoF' : k === 'protein' ? 'protein-altering' : k === 'silent' ? 'synonymous' : 'non-coding / other')), key('', 'var(--bad)', 'ClinVar P/LP')]}
      {key('cv-k-head', '', simple ? 'a dot on top: it changes a protein, or is classified in ClinVar' : '● protein-altering or ClinVar P/LP')}
      {n === 2 && key('cv-k-unk', '', simple ? 'on one copy, which one unknown' : 'het, unphased')}
      {key('cv-r-ref cv-k-read', '', 'read confidently')}{key('cv-r-low cv-k-read', '', 'read, not confidently')}{key('cv-k-none', '', 'not read')}</div></details>;
}

// What is hidden here, with the agreement that unlocks it. It is asked here and not in the top bar's Access menu, which
// the quick look (a modal dialog) puts out of reach.
export function GateNotice({ v }: { v: View }) {
  const locked = lockedNow(v), who = nameOf(v.gid);
  if (v.gate && locked.includes(v.gate)) {
    const [title, text] = GATES[v.gate];
    return <div className="card consent"><h3>{title}</h3><p>{text}</p><p className="muted">You are about to see {who}’s results. {who} should have agreed to this.</p>
      <div className="row"><button type="button" className="btn" autoFocus onClick={() => v.grant(v.gate)}>I understand — show me</button>
        <button type="button" className="btn ghost" onClick={() => v.grant(null)}>Not now</button></div></div>;
  }
  const text: Record<string, string> = { health: 'Variants in genes linked to hereditary cancer or neurological conditions are hidden in this stretch', apoe: 'Variants at the APOE locus are hidden in this stretch' };
  return locked.map(k => <p key={k} className="callout warn small">🔒 {text[k]} (whether or not there are any).{' '}
    <button type="button" className="linkish" onClick={() => v.ask(k)}>Unlock {k === 'health' ? 'health findings' : 'APOE'} for {who}…</button></p>);
}

// the variants in view as a table (what the drawing shows, for a screen reader or a spreadsheet), the limits, the sources
export function More({ v }: { v: View }) {
  const d = v.data!, a = Math.round(v.start), b = Math.round(v.end), it = d.shown ? d.items.filter((x: Json) => x.pos <= v.end && x.end >= v.start) : [], c = v.chrom === 'MT' ? 'M' : v.chrom;
  return <>
    {d.shown && <details className="card cv-card"><summary>The variants in view, as a table ({it.length}{d.shown === 'notable' && ', protein-changing or ClinVar-classified only'})</summary>
      <VariantTable vs={it.slice(0, 400)} />{it.length > 400 && <p className="muted small">The first 400 are listed: zoom in to see the rest.</p>}</details>}
    <details className="card cv-card"><summary>Limitations & sources</summary><ul>{(d.limitations || []).map((l: string, i: number) => <li key={i}>{l}</li>)}</ul>
      <p className="muted">Sources: <Join items={(d.sources || []).map((s: Json) => s.url ? <><Ext href={s.url}>{s.name}</Ext>{s.version ? ` ${s.version}` : ''}</> : s.name)} /></p>
      <p className="muted small">Open this stretch elsewhere (this tells that site which region you looked at): <Ext href={`https://genome.ucsc.edu/cgi-bin/hgTracks?db=hg38&position=chr${c}%3A${a}-${b}`}>UCSC</Ext>
        {' · '}<Ext href={`https://www.ensembl.org/Homo_sapiens/Location/View?r=${v.chrom}%3A${a}-${b}`}>Ensembl</Ext>{' · '}<Ext href={`https://gnomad.broadinstitute.org/region/${c}-${a}-${b}?dataset=gnomad_r4`}>gnomAD</Ext></p></details></>;
}

// ------------------------------------------------------------------ the DNA letters

// the arrow keys that walk along the letters (LettersPanel)
const DIR: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1 };

// A window of DNA letters: the reference, the amino acids its codons stand for, and under it the person's own letters on
// each copy, greyed where they match and coloured where they differ. A heterozygous variant whose copy is unknown is a
// boxed pair of letters across both rows.
export function LettersPanel({ v }: { v: View }) {
  const { a, b } = v.seq!, L = v.lets, simple = !S.advanced, names = copyNames(v), who = nameOf(v.gid), flip = v.flip && !simple;
  const copySeq = () => {
    const s = flip ? [...L!.sequence].reverse().map(c => COMP[c] || 'N').join('') : L!.sequence;
    navigator.clipboard?.writeText(`>${v.chrom}:${L!.region.start}-${L!.region.end}${flip ? ' (reverse strand)' : ''} GRCh38\n${s.replace(/(.{60})/g, '$1\n')}`).then(() => v.say('Sequence copied.'), () => v.say('The browser did not allow copying.'));
  };
  const head = <div className="cv-lhead"><h3>DNA letters <small className="muted mono">{v.chrom}:{n0(a)}–{n0(b)}</small></h3>
    <label className="small">Show <select aria-label="How many letters to show" value={v.size} onChange={e => v.resize(+e.target.value)}>{SIZES.map(s => <option key={s} value={s}>{n0(s)}</option>)}</select> letters</label>
    <div className="cv-zoom" role="group" aria-label="Move the letters"><button type="button" aria-label="Earlier letters" title="Earlier letters" onClick={() => v.shift(-1)}>◀</button>
      <button type="button" aria-label="Later letters" title="Later letters" onClick={() => v.shift(1)}>▶</button></div>
    {!simple && <><label className="check small"><input type="checkbox" checked={v.flip} onChange={e => { v.flip = e.target.checked; v.draw(); }} /> Reverse strand</label>
      {L?.sequence && <button type="button" className="btn ghost small" onClick={copySeq}>Copy sequence</button>}</>}
    <span className="spacer" /><button type="button" className="t-x" aria-label="Close the letters" onClick={v.closeLetters}>×</button></div>;
  if (!L) return <div className="card cv-card">{head}<p className="muted"><span className="spin" /> Reading the letters…</p></div>;
  if (L.error) return <div className="card cv-card">{head}<p className="callout bad">{L.error}</p></div>;
  const seq = L.sequence, s0 = L.region.start, N = seq.length, n = L.copies.n, two = n === 2;
  // per position: the part of a gene it is in, how it was read, and the codon it belongs to
  const part: string[] = new Array(N).fill(''), read: string[] = new Array(N).fill(''), cod: (Codon | null)[] = new Array(N).fill(null), rep: boolean[] = new Array(N).fill(false);
  const paint = <T,>(arr: T[], x0: number, x1: number, val: T, only?: (x: T) => boolean) => { for (let i = Math.max(0, x0 - s0); i <= Math.min(N - 1, x1 - s0); i++) if (!only || only(arr[i])) arr[i] = val; };
  for (const g of L.genes) paint(part, g.start, g.end, 'intron', x => !x);
  for (const g of L.genes) for (const [x0, x1] of g.exons || []) paint(part, x0, x1, 'utr', x => x !== 'cds');
  for (const g of L.genes) for (const [x0, x1] of g.cds || []) paint(part, x0, x1, 'cds');
  for (const [x0, x1, st] of L.reads || []) paint(read, x0, x1, st);
  for (const [x0, x1] of L.difficult?.repeat || []) paint(rep, x0, x1, true);
  for (const c of L.codons || []) for (const it of c.items) it[2].forEach((p: number, j: number) => { if (p >= s0 && p < s0 + N) cod[p - s0] = { n: it[0], aa: it[1], j, gene: c.gene, strand: c.strand }; });
  // the person's letters: for each copy, what replaces the reference at each position
  const alle = [new Map<number, Allele>(), new Map<number, Allele>()], unk = new Map<number, Allele>(), ins = new Map<number, Json>();
  const put = (x: Json, i: number, val: Allele) => {
    if (x.zygosity !== 'het' || !two) { alle[0].set(i, val); alle[1].set(i, val); } else if (x.copy != null) alle[x.copy].set(i, val); else unk.set(i, val);
  };
  for (const x of L.items) {
    if (x.kind === 'snv') put(x, x.pos - s0, { x, ch: x.alt });
    else if (x.kind === 'del') for (let p = x.pos + 1; p <= x.end; p++) put(x, p - s0, { x, ch: '–' });
    else if (x.kind === 'ins') ins.set(x.pos - s0, x);
    else for (let p = x.pos; p <= x.end; p++) put(x, p - s0, { x, ch: x.ref.length === x.alt.length ? x.alt[p - x.pos] : '*' });
  }
  const gw = new Map<number, Json>((L.known?.gwas || []).map((k: Json) => [k.pos - s0, k])), cl = new Map<number, Json>((L.known?.clinvar || []).filter((k: Json) => !simple || k.carried).map((k: Json) => [k.pos - s0, k]));
  const cell = simple ? 17 : 13, gut = 92, per = clamp(Math.floor(Math.max(200, v.W - gut - 44) / cell / 10) * 10, 20, 120);
  const sel = v.sel && ['pos', 'variant', 'gwas', 'known'].includes(v.sel.kind) ? v.sel.obj : null, lines: ReactNode[] = [];
  for (let o = 0; o < N; o += per) {
    const m = Math.min(per, N - o), p0 = s0 + (flip ? N - o - m : o), p1 = p0 + m - 1;  // the positions on this line
    lines.push(<Line key={o} L={L} o={o} m={m} v={v} flip={flip} simple={simple} names={names} who={who} cell={cell} gut={gut} per={per} rev={L} tgt={v.seq!.target}
      maps={{ part, read, cod, rep, alle, unk, ins, gw, cl }} sel={sel && sel.pos <= p1 && (sel.end || sel.pos) >= p0 ? sel : null} copy={v.copy} />);
  }
  const partsHere = new Set(part), hasUnk = unk.size > 0 || [...ins.values()].some(x => x.zygosity === 'het' && two && x.copy == null);
  const key = (cls: string, text: string) => <span key={cls}><i className={`cv-key ${cls}`} />{text}</span>;
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {  // the arrow keys walk along the letters
    const dir = DIR[e.key];
    if (!dir) return;
    e.preventDefault();
    const cur = v.sel?.obj?.pos || Math.round((a + b) / 2);
    v.select({ kind: 'pos', obj: { pos: clamp(cur + dir * (flip ? -1 : 1) * (e.shiftKey ? 10 : 1), a, b) } }, true);
    e.currentTarget.focus();
  };
  return <div className="card cv-card">{head}
    {simple && <p className="small">Each letter is one DNA base. The <b>reference</b> row is the standard example sequence; the rows under it are {who}’s own {two ? 'two copies' : 'copy'}, greyed where {two ? 'they match' : 'it matches'} the
      reference and <b>coloured where {two ? 'they differ' : 'it differs'}</b>.{hasUnk && ' A boxed pair of letters means the two copies differ there, and which copy has which letter is not known.'}
      {L.codons?.length > 0 && ' In coding parts, every three letters stand for one building block of the protein, named in the Protein row.'}</p>}
    {L.locked.length > 0 && <p className="callout warn small">🔒 {who}’s letters here are hidden where they need a locked section: only the reference is certain.</p>}
    <div className="cv-seq" tabIndex={0} role="group" aria-label={`DNA letters ${v.chrom} ${a} to ${b}. Arrow keys move along them.`} onKeyDown={onKey}>{lines}</div>
    <div className="legend cv-legend">{partsHere.has('cds') && key('p-cds', simple ? 'coding part of a gene (exon)' : 'CDS')}{partsHere.has('utr') && key('p-utr', simple ? 'copied, but not turned into protein' : 'UTR / non-coding exon')}
      {partsHere.has('intron') && key('p-intron', simple ? 'inside a gene, cut out (intron)' : 'intron')}{partsHere.has('') && key('p-none', 'between genes')}
      {n > 0 && <>{key('k-same', simple ? 'same as the reference' : '· identical to reference')}{key('k-diff', 'differs')}{hasUnk && key('k-unk', simple ? 'on one copy, which one unknown' : 'het, unphased')}{key('k-low', 'not read confidently')}</>}</div></div>;
}

// what LettersPanel works out for each position of its window, by its index there: the part of a gene it is in, how it
// was read, its codon, whether it is in a repeat, the person's letter on each copy (alle) or on a copy not known (unk),
// an insertion after it, and the GWAS and ClinVar records there
interface Codon { n: number; aa: string; j: number; gene: string; strand: string }
interface Allele { x: Json; ch: string }
interface Maps {
  part: string[]; read: string[]; cod: (Codon | null)[]; rep: boolean[]; alle: Map<number, Allele>[]; unk: Map<number, Allele>; ins: Map<number, Json>;
  gw: Map<number, Json>; cl: Map<number, Json>;
}
// a line: o, m: where it starts in the window and how many letters it has; rev: the letters it is drawn from
interface LineProps {
  L: Json; o: number; m: number; v: View; flip: boolean; simple: boolean; names: string[]; who: string; cell: number; gut: number; per: number;
  maps: Maps; sel: Json | null; copy: number | null; tgt?: Json | null; rev: Json;
}

// one line of letters; drawn again only when what it shows changes (a window can hold 6,000 of them)
const Line = memo(function Line({ L, o, m, v, flip, simple, names, who, cell, gut, per, maps, sel, copy, tgt }: LineProps) {
  const { part, read, cod, rep, alle, unk, ins, gw, cl } = maps, seq = L.sequence, s0 = L.region.start, N = seq.length, n = L.copies.n, two = n === 2;
  const idx = Array.from({ length: m }, (_, k) => flip ? N - 1 - (o + k) : o + k), col = (k: number) => ({ gridColumn: k + 2 });
  const show = (ch: string) => flip && COMP[ch] ? COMP[ch] : ch, base = (i: number) => flip ? COMP[seq[i]] || 'N' : seq[i];
  const pickV = (x: Json) => () => v.select({ kind: 'variant', obj: x }, true);
  const row = (label: string, cells: ReactNode, cls: string) => <div className={`cv-row ${cls}`}><span className="cv-rlab">{label}</span>{cells}</div>;
  // the way a line's protein is read: a gene on the reverse strand reads right to left (left to right once flipped)
  const first = idx.map(i => cod[i]).find(Boolean), arrow = !first ? '' : (first.strand === '-') !== flip ? '←' : '→';
  const insMark = (i: number, c: number) => {
    const x = ins.get(i), loose = x && x.zygosity === 'het' && two && x.copy == null;
    return x && (x.zygosity !== 'het' || !two || x.copy === c || (loose && c === 0))
      ? <i className={`cv-ins${loose ? ' unk' : ''}`} data-tip={`${x.alt.length - 1} extra letter(s) after this one: ${clip(x.alt.slice(1), 30)}`} onClick={e => { e.stopPropagation(); pickV(x)(); }}>+</i> : null;
  };
  const copyRow = (c: number) => idx.map((i, k) => {
    const a1 = alle[c].get(i), u = unk.get(i), b = base(i), mark = insMark(i, c);
    if (a1) return <button key={k} type="button" className={`cv-l cv-a cv-n${show(a1.ch)}${a1.ch === '–' ? ' gap' : ''}`} style={col(k)} tabIndex={-1} data-tip={variantTip(a1.x, names)} onClick={pickV(a1.x)}>{show(a1.ch)}{mark}</button>;
    if (u) return c === 0 && <button key={k} type="button" className="cv-l cv-a cv-u" style={col(k)} tabIndex={-1} data-tip={variantTip(u.x, names)} onClick={pickV(u.x)}>
      <span className={`cv-n${b}`}>{b}</span><span className={`cv-n${show(u.ch)}${u.ch === '–' ? ' gap' : ''}`}>{show(u.ch)}</span>{mark}</button>;
    return read[i] ? <span key={k} className={`cv-s${read[i] === 'low' ? ' low' : ''}`} style={col(k)}>{simple ? b : '·'}{mark}</span>
      : <span key={k} className="cv-s none" style={col(k)} data-tip="Not read here">{mark || '?'}</span>;
  });
  const hasAa = idx.some(i => cod[i]), hasKnown = idx.some(i => gw.has(i) || cl.has(i));
  return <div className={`cv-line${simple ? ' simple' : ''}`} style={{ '--n': m, '--cell': `${cell}px`, '--gut': `${gut}px` } as CSSProperties}>
    {row('', idx.map((i, k) => (s0 + i) % 10 === 0 && <span key={k} className="cv-pos" style={col(k)}>{(s0 + i) % 20 === 0 || per <= 40 ? n0(s0 + i) : '·'}</span>), 'cv-ruler')}
    {hasAa && row(`Protein ${arrow}`, idx.map((i, k) => {
      const c = cod[i];
      return c && <span key={k} className={`cv-aa${c.n % 2 ? '' : ' alt'}${c.aa === '*' ? ' stop' : c.aa === 'M' && c.n === 1 ? ' start' : ''}${c.j === 1 ? ' mid' : ''}`} style={col(k)}
        data-tip={`${c.gene} codon ${c.n}: ${AA[c.aa]?.[1] || 'unknown'}`}>{c.j === 1 && <b>{simple ? AA[c.aa]?.[0] || '?' : c.aa}</b>}</span>;
    }), 'cv-aas')}
    {row(simple ? 'Reference' : `Ref ${flip ? '3′←5′' : '5′→3′'}`, idx.map((i, k) => {
      const ch = base(i), p = s0 + i, on = sel && sel.pos <= p && (sel.end || sel.pos) >= p, hit = tgt && tgt.start <= p && tgt.end >= p;
      return <button key={k} type="button" className={`cv-l cv-n${ch} p-${part[i] || 'none'}${on ? ' on' : ''}${hit ? ' tg' : ''}${rep[i] && !simple ? ' rep' : ''}`} style={col(k)} tabIndex={-1} aria-label={`${p}: ${ch}`}
        onClick={() => v.select({ kind: 'pos', obj: { pos: p } }, true)}>{ch}</button>;
    }), 'cv-ref')}
    {!simple && row(flip ? '5′→3′' : '3′←5′', idx.map((i, k) => <span key={k} className="cv-c" style={col(k)}>{flip ? seq[i] : COMP[seq[i]] || 'N'}</span>), 'cv-comp')}
    {n === 0 ? null : two ? <div className={`cv-pair${idx.some(i => unk.has(i)) ? ' has-u' : ''}`}>{row(names[0], copyRow(0), `cv-cp${copy === 0 ? ' on' : ''}`)}{row(names[1], copyRow(1), `cv-cp${copy === 1 ? ' on' : ''}`)}</div>
      : row(who, copyRow(0), 'cv-cp')}
    {hasKnown && row('Known here', idx.map((i, k) => {
      const g = gw.get(i), c = cl.get(i);
      return (g || c) && <button key={k} type="button" className={`cv-kn${c ? ' cl' : ''}`} style={col(k)} tabIndex={-1} data-tip={g ? `Studied for ${g.trait}` : `ClinVar: ${c!.sig}`}
        onClick={() => v.select(g ? { kind: 'gwas', obj: g } : { kind: 'known', obj: c! }, true)}>{c ? '▲' : '◆'}</button>;
    }), 'cv-known')}</div>;
}, (a, b) => a.rev === b.rev && a.sel === b.sel && a.tgt === b.tgt && a.flip === b.flip && a.simple === b.simple && a.per === b.per && a.copy === b.copy && a.names.join() === b.names.join());
