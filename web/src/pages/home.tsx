// Home, adding a genome, and privacy & sources.
import { useEffect, useRef, useState } from 'react';
import { S, emit, post, refreshGenomes, toast, useApp, useLoad } from '../store.ts';
import type { Json } from '../store.ts';
import { Ext, Loaded } from '../ui.tsx';
import { pct } from '../util.ts';

export function Home() {
  useApp();
  const s = useLoad(refreshGenomes, []);
  return <Loaded s={s}>{() => !S.genomes.length ? <>
    <h1>Your genome, privately.</h1>
    <p className="lead">Mendel turns whole-genome sequencing files into clear, evidence-graded insights — health, carrier status,
      medications, traits, ancestry and family — entirely on this computer. Nothing is uploaded anywhere.</p>
    <a className="btn" href="#/add">Add your first genome</a>
  </> : <>
    <h1>Genomes on this computer</h1>
    <p className="lead">Choose a person to see their report, or compare people in the family and couple views.</p>
    <div className="grid">
      {S.genomes.map(g => <a key={g.id} className="card tile" href={`#/p/${g.id}`}>
        <div className="k">{g.sex?.call || 'unknown sex'} · {g.caller || ''}</div>
        <div className="v">{g.name}</div>
        <div className="muted">{g.status === 'ready' ? `${(g.qc?.SNPs / 1e6 || 0).toFixed(2)}M SNVs · ${pct(g.qc?.called_fraction, 1)} of genome called` : g.status}</div>
      </a>)}
      <a className="card tile" href="#/add"><div className="k">New</div><div className="v">+ Add a genome</div><div className="muted">Upload a VCF or point to a folder</div></a>
    </div>
    <h2>Explore together</h2>
    <div className="grid">
      <a className="card tile" href="#/family"><div className="k">Family</div><div className="v">Relatives & inheritance</div><div className="muted">Verify relationships, see which chromosomes siblings share</div></a>
      <a className="card tile" href="#/couple"><div className="k">Couple planner</div><div className="v">What could our child inherit?</div><div className="muted">Shared carrier risks, traits, lineages and polygenic spread — exact probabilities</div></a>
      <a className="card tile" href="#/ask"><div className="k">Ask AI</div><div className="v">Ask about your DNA</div><div className="muted">What a finding means, traits, what children could inherit — answered from the genomes and the literature, with your own AI</div></a>
      <a className="card tile" href="#/explore"><div className="k">Genome explorer</div><div className="v">Search a condition or gene</div><div className="muted">See the genes involved and your own variants there</div></a>
      <a className="card tile" href="#/chromosomes"><div className="k">Chromosomes</div><div className="v">Zoom into your DNA</div><div className="muted">From a chromosome to a gene to the DNA letters, with your own variants and where your results sit</div></a>
    </div>
  </>}</Loaded>;
}

// follows a new genome's import and analysis (S.watch, shown on this page), then opens it
function watch(id: string): void {
  const tick = async () => {
    await refreshGenomes();
    const g = S.genomes.find(x => x.id === id), done = !!g && (g.status === 'ready' || g.status === 'failed');
    S.watch = { id, g, done };
    emit();
    if (!done) return setTimeout(tick, 3000);
    if (g.status === 'ready') location.hash = `#/p/${id}`;
  };
  tick();
}

export function AddPage() {
  useApp();
  const [progress, setProgress] = useState(0);
  const upName = useRef<HTMLInputElement>(null), upFile = useRef<HTMLInputElement>(null);
  const impName = useRef<HTMLInputElement>(null), impPath = useRef<HTMLInputElement>(null);
  useEffect(() => () => { if (S.watch?.done) S.watch = null; }, []);  // a finished import is not shown on the next visit
  const upload = () => {
    const f = upFile.current!.files![0], name = upName.current!.value.trim();
    if (!f || !name) return toast('Choose a file and enter a name');
    const x = new XMLHttpRequest();  // not fetch(): it reports the upload's progress
    x.open('POST', `/api/upload?name=${encodeURIComponent(name)}&filename=${encodeURIComponent(f.name)}`);
    x.setRequestHeader('X-Mendel', '1');
    x.upload.onprogress = e => setProgress(e.loaded / e.total);
    x.onload = () => { let j: Json = {}; try { j = JSON.parse(x.responseText); } catch { /* not JSON */ } if (x.status === 200) watch(j.started); else toast(j.error || `Upload failed (HTTP ${x.status})`); };
    x.onerror = () => toast('Upload failed: the server stopped it (name already used, not enough disk space, or not a VCF file).');
    x.send(f);
  };
  const importPath = async () => {
    try { watch((await post('/import', { path: impPath.current!.value.trim(), name: impName.current!.value.trim() })).started); } catch (e) { toast((e as Error).message); }
  };
  const w = S.watch;
  return <>
    <h1>Add a genome</h1>
    <p className="lead">Mendel reads GRCh38 VCF or gVCF files (for example the <code>snp-indel.genome.vcf.gz</code> from Sequencing.com).
      Files stay on this computer; original files are only ever read, never changed.</p>
    <div className="card"><h3>Upload a file</h3>
      <div className="row"><input type="text" ref={upName} placeholder="Person's name" aria-label="Person's name" />
        <input type="file" ref={upFile} accept=".vcf,.gz,.bgz" aria-label="VCF or gVCF file" />
        <button type="button" className="btn" onClick={upload}>Upload & analyse</button></div>
      <div className="progress" style={{ marginTop: 12 }}><span style={{ width: pct(progress) }} /></div></div>
    <div className="card"><h3>Import from a folder</h3>
      <p className="muted">Point to a provider download folder (e.g. on an external drive). Mendel finds the small-variant VCF, SV and CNV files and copies them; raw FASTQ files are left where they are.</p>
      <div className="row"><input type="text" ref={impName} placeholder="Person's name" aria-label="Person's name" />
        <input type="text" ref={impPath} placeholder="/Volumes/Drive/Sequencing/Name" aria-label="Folder or file path" style={{ flex: 1, minWidth: 'min(320px,100%)' }} />
        <button type="button" className="btn" onClick={importPath}>Import</button></div></div>
    {w && <div className="callout">{w.g?.name || w.id}: {w.g?.status || 'starting'}{w.g?.error ? ' — ' + w.g.error : ''}</div>}
  </>;
}

export const AboutPage = () => <>
  <h1>Privacy, limits & sources</h1>
  <div className="card"><h3>Your data stays here</h3><p>Mendel runs entirely on this computer. Genomes are never uploaded, there is no account and no telemetry.
    Reference databases are downloaded once as whole files that are identical for everyone, so nothing about you is revealed by downloading them.
    Literature links open public pages only when you click them.</p></div>
  <div className="card"><h3>Ask AI (optional)</h3><p>Ask AI is off until you set up an AI provider of your own (a Claude API key, or any
    OpenAI-compatible service, including a model running on this computer). When you ask a question, the parts of the chosen
    genomes' results that the AI looks up are sent to that provider under your account and its terms; genome files never are,
    and sections you have not unlocked stay withheld. Literature searches send only search terms to Europe PMC.</p></div>
  <div className="card"><h3>What Mendel is — and is not</h3><p>Mendel is educational software, not a medical device and not a diagnostic test.
    Sequencing data contains errors; any health-relevant result must be confirmed by an accredited clinical laboratory before it informs a decision.
    A genetic counsellor can help you interpret results (in the US and Canada: <Ext href="https://findageneticcounselor.nsgc.org/">findageneticcounselor.nsgc.org</Ext>; elsewhere, ask your doctor for a referral to a clinical genetics service).</p>
    <p>Do not start, stop or change any medication because of a result here without talking to your clinician.</p></div>
  <div className="card"><h3>Main knowledge sources</h3><ul>
    <li>ClinVar (NCBI) — variant classifications, public domain</li><li>ACMG Secondary Findings v3.3 and ACMG 2021 carrier screening recommendations</li>
    <li>CPIC / DPWG guidance via PharmCAT 3.4 data (MPL-2.0)</li><li>GenCC (CC0), MONDO (CC BY 4.0), MedlinePlus Genetics (public domain)</li>
    <li>GWAS Catalog (EMBL-EBI), PGS Catalog scores (per-score licences)</li><li>gnomAD allele frequencies (CC0), GIAB genome stratifications (NIST)</li>
    <li>Ensembl 116 genes & GRCh38 reference, HapMap genetic map, Allen Ancient DNA Resource (CC0), PhyloTree</li></ul></div>
</>;
