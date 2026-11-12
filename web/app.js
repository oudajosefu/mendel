// Mendel UI: a dependency-free single-page app over the local JSON API.
'use strict';

const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const colour = i => i < 10 ? `var(--c${i + 1})` : `hsl(${(i * 47) % 360} 55% 50%)`;
const pct = (x, d = 0) => x == null ? '—' : `${(100 * x).toFixed(d)}%`;
const oneIn = p => !p ? '—' : p >= 0.995 ? 'every child (100%)' : p > 0.5 ? `about ${Math.round(100 * p)} in 100` : p === 0.5 ? '1 in 2 (50%)'
  : `1 in ${Math.round(1 / p)} (${pct(p, p < 0.01 ? 1 : 0)})`;
const main = () => $('#main');
const store = { get: k => { try { return localStorage.getItem(k); } catch { return null; } },
                set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
                del: k => { try { localStorage.removeItem(k); } catch {} } };

async function api(path, opts = {}) {
  const r = await fetch('/api' + path, { ...opts, headers: { 'X-Mendel': '1', ...(opts.headers || {}) } });
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

const state = { genomes: [], person: store.get('person'), viewing: null };
// Consent is per person (or per couple): agreeing to see one relative's results never unlocks another's.
// Comparisons across the family are one shared decision.
const consentKey = k => `consent:${['family', 'couple'].includes(k) ? 'all' : state.viewing || 'all'}:${k}`;
const consented = k => store.get(consentKey(k)) === '1';
const nameOf = id => (state.genomes.find(g => g.id === id) || {}).name || id;
const viewingName = () => (state.viewing || '').split('+').filter(Boolean).map(nameOf).join(' and ');
// APOE has its own opt-in: its locus (incl. TOMM40/APOC1 variants that tag e4) and Alzheimer/dementia associations
const apoeLocus = (chrom, a, b = a) => String(chrom).replace(/^chr/i, '') === '19' && a < 45.0e6 && b > 44.8e6;
const apoeTrait = s => /alzheimer|dementia/i.test(s || '');
// the consent still missing before a person's data may be shown here (null: none)
const needs = (sensitive, apoe) => sensitive && !consented('health') ? 'health' : apoe && !consented('apoe') ? 'apoe' : null;
const GATED = { health: 'health', prs: 'prs', roh: 'roh' };  // module -> consent
// before consent a gated module's own summary is shown only where it is written to be safe (health, unless flagged)
const summaryHidden = (k, r) => !!GATED[k] && !consented(GATED[k]);  // nothing from an opted-out section shows
const ord = n => n + (['th', 'st', 'nd', 'rd'][(n % 100 - 20) % 10] || ['th', 'st', 'nd', 'rd'][n % 100] || 'th');
const pctile = p => p == null ? '—' : p >= 99.5 ? 'above the 99th percentile' : p < 0.5 ? 'below the 1st percentile' : `${ord(Math.round(p))} percentile`;
const clip = (s, n) => s.length > n ? s.slice(0, n - 1) + '…' : s;
const MODULES = [
  ['health', 'Health findings', 'Medically actionable genes (ACMG list) and opt-in risk alleles'],
  ['carrier', 'Carrier status', 'Recessive conditions you could pass on'],
  ['pgx', 'Medications', 'How your genes may affect drug response'],
  ['traits', 'Traits', 'Appearance, taste, metabolism, blood group'],
  ['ancestry', 'Ancestry', 'Where your DNA is most similar to today'],
  ['haplogroups', 'Lineages', 'Maternal and paternal haplogroups'],
  ['prs', 'Polygenic scores', 'Educational multi-gene risk estimates (opt-in)'],
  ['roh', 'Homozygosity', 'Runs of homozygosity and parental relatedness'],
];

function toast(msg) {
  const t = document.createElement('div');
  t.className = 'toast'; t.textContent = msg; document.body.append(t);
  setTimeout(() => t.remove(), 3500);
}

// 100-icon array: absolute risk with a fixed denominator (risk-communication best practice)
function iconArray(p, label = 'affected', color = 'var(--bad)') {
  const n = Math.round((p || 0) * 100);
  let svg = '';
  // the other icons are outlined: a surface-2 fill was nearly invisible on cards, hiding the denominator
  for (let i = 0; i < 100; i++) svg += `<circle cx="${6 + (i % 20) * 12}" cy="${6 + Math.floor(i / 20) * 12}" r="4.5" ${i < n ? `fill="${color}"` : 'fill="none" stroke="var(--faint)"'}/>`;
  return `<div class="row" style="gap:14px;align-items:center"><svg viewBox="0 0 240 60" width="240" height="60" role="img" aria-label="${n} in 100 ${esc(label)}">${svg}</svg>
    <span><b>${n} in 100</b> ${esc(label)}</span></div>`;
}

function badge(text, kind = '') { return `<span class="badge ${kind}">${esc(text)}</span>`; }
function evidence(e) {
  const k = { strong: 'good', moderate: 'warn', weak: '', high: 'good', medium: 'warn', low: 'bad' }[String(e).toLowerCase()] ?? '';
  return e ? badge(`${e} evidence`.replace('evidence evidence', 'evidence'), k) : '';
}
function confidence(c) { return c ? badge(`${c} confidence`, { high: 'good', medium: 'warn', low: 'bad' }[c] || '') : ''; }

// ------------------------------------------------------------------ consent gates

const GATES = {
  health: ['Medically actionable findings', 'This section can reveal genetic variants linked to serious conditions such as hereditary cancers or heart disease. A finding here is not a diagnosis: every result must be confirmed by a clinical laboratory, and a genetic counsellor can help you understand it. Results can also have implications for your blood relatives.'],
  apoe: ['APOE and Alzheimer disease risk', 'This includes your APOE genotype, which is associated with Alzheimer’s disease risk. There is no treatment that prevents Alzheimer’s based on this result, and many people prefer not to know. You can come back to this later.'],
  prs: ['Polygenic scores', 'This section includes estimates for breast, prostate and colorectal cancer, heart disease, diabetes and Alzheimer disease. Polygenic scores add up thousands of small genetic effects: they describe tendencies, not destinies, are less accurate for people of Middle Eastern ancestry than for Europeans, and must never be used to make medical decisions on their own.'],
  roh: ['Long identical stretches of DNA', 'Long stretches where both copies of a chromosome are identical can suggest whether this person’s parents are related to each other — private information about the parents too. They are common in many communities and matter mainly for recessive conditions.'],
  family: ['Comparing family members', 'Comparing genomes measures how related people are. It can reveal unexpected facts such as adoption, donor conception or misattributed parentage. Make sure everyone whose genome is compared agreed to it.'],
  couple: ['Planning a family together', 'This compares two people’s genomes to estimate what a child could inherit. It shows each partner’s carrier results that matter for a pregnancy to both partners, and whether you appear to be related. Both partners should agree before you run it. Results are probabilities, cannot cover every condition, and are not a substitute for clinical carrier screening and genetic counselling.'],
};

// nested: a gate inside a page whose other content stays readable ("Not now" would leave that page)
function gate(key, render, nested = false) {
  if (consented(key)) return render();
  const [title, text] = GATES[key], h = nested ? 'h3' : 'h2', who = ['family', 'couple'].includes(key) ? '' : viewingName();
  return `<div class="card consent"><${h}>${esc(title)}</${h}><p>${esc(text)}</p>
    ${who ? `<p class="muted">You are about to see ${esc(who)}’s results. ${esc(who)} should have agreed to this.</p>` : ''}
    <div class="row"><button class="btn" data-consent="${key}">I understand — show me</button>
    ${nested ? '' : '<a class="btn ghost" href="#/">Not now</a>'}</div></div>`;
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-consent]');
  if (b) { const y = window.scrollY; store.set(consentKey(b.dataset.consent), '1'); route().then(() => window.scrollTo(0, y)); }
  const r = e.target.closest('[data-revoke]');
  if (r) { e.preventDefault(); store.del(consentKey(r.dataset.revoke)); route(); }
});
const revokeLink = k => consented(k) ? `<p class="footnote"><a href="#" data-revoke="${k}">Hide these results again</a></p>` : '';

// ------------------------------------------------------------------ shell

function person() { return state.genomes.find(g => g.id === state.person) || state.genomes.find(g => g.status === 'ready') || state.genomes[0]; }

function renderNav() {
  const p = person(), h = location.hash || '#/';
  const cur = /^#\/(gene|condition|region)\//.test(h) ? '#/explore' : h;
  const link = (href, label) => cur === href || (href !== '#/' && cur.startsWith(href + '?'))
    ? `<a href="${href}" class="on" aria-current="page">${esc(label)}</a>` : `<a href="${href}">${esc(label)}</a>`;
  let html = `<div class="group">Overview</div>${link('#/', 'Home')}`;
  if (p) {
    html += `<div class="group">${esc(p.name)}</div>${link(`#/p/${esc(p.id)}`, 'Summary')}`;
    for (const [k, label] of MODULES) html += link(`#/p/${esc(p.id)}/${k}`, label);
    html += link(`#/p/${esc(p.id)}/data`, 'Data & quality');
  }
  html += `<div class="group">Explore</div>${link('#/ask', 'Ask AI')}${link('#/explore', 'Genome explorer')}${link('#/family', 'Family')}${link('#/couple', 'Couple planner')}`;
  html += `<div class="group">Mendel</div>${link('#/add', 'Add a genome')}${link('#/about', 'Privacy & sources')}`;
  $('#nav').innerHTML = html;
  $('#person').innerHTML = state.genomes.map(g => `<option value="${esc(g.id)}" ${p && g.id === p.id ? 'selected' : ''}>${esc(g.name)}${g.status !== 'ready' ? ' (' + esc(g.status) + ')' : ''}</option>`).join('') || '<option>No genomes yet</option>';
  renderAccess();
}

// ------------------------------------------------------------------ access: every opt-in, from any page (top bar)
// What is unlocked for each genome, between genomes and for couples, and so what Ask AI may read: a locked section is
// hidden on the pages and withheld from the AI (mendel/ai.py enforces the same consents on the server). Unlocking asks,
// in this panel, for the same agreement as the section's own gate: never a browser dialog, as embedded browsers (the
// desktop app's among them) dismiss window.confirm() at once. state.accAsk = {items: [[id, section]], done, close,
// origin}: unlocks waiting for "I understand"; done runs once they are granted; close: the panel opened just to ask.
const ACCESS = [['ai', 'Ask AI'], ['health', 'Health findings'], ['apoe', 'APOE'], ['prs', 'Polygenic scores'], ['roh', 'Homozygosity']];
const SHARED = [['family', 'Family comparisons'], ['couple', 'Couple planner']];
const COUPLE_ACCESS = ACCESS.slice(1, 4);  // what the couple planner unlocks for two partners together
const bothOrders = id => { const [a, b] = id.split('+'); return [`${a}+${b}`, `${b}+${a}`]; };
const accOn = (id, k) => k === 'ai' ? aiConsent(id) : (id.includes('+') ? bothOrders(id) : [id]).some(x => store.get(`consent:${x}:${k}`) === '1');
const askWho = () => (state.ask.who || [person()?.id]).filter(id => state.genomes.some(g => g.id === id && g.status === 'ready'));
const grantKey = (id, k) => k === 'ai' ? `consent:${id}:ai:${aiWhere()}` : `consent:${id}:${k}`;
const LABEL = Object.fromEntries([...ACCESS, ...SHARED]);
// everything the panel lists that is still locked (what Accept all unlocks)
const accLocked = () => [...state.genomes.filter(g => g.status === 'ready').flatMap(g => ACCESS.map(([k]) => [g.id, k])),
  ...SHARED.map(([k]) => ['all', k]), ...accCouples(askWho()).flatMap(id => COUPLE_ACCESS.map(([k]) => [id, k]))].filter(([id, k]) => !accOn(id, k));

// couples worth listing: the two genomes Ask AI uses, the couple on screen, and any couple with something unlocked;
// keyed father+mother, as the couple planner keys them
function accCouples(who) {
  const out = new Set(), male = id => state.genomes.find(g => g.id === id)?.sex?.call === 'male';
  const add = (a, b) => { if (a !== b && [a, b].every(x => state.genomes.some(g => g.id === x))) out.add(male(b) && !male(a) ? `${b}+${a}` : `${a}+${b}`); };
  if (who.length === 2) add(...who);
  if (state.viewing?.includes('+')) add(...state.viewing.split('+'));
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const m = localStorage.key(i).match(/^consent:([\w-]+)\+([\w-]+):(?:health|apoe|prs)$/);
      if (m && store.get(m[0]) === '1') add(m[1], m[2]);
    }
  } catch {}
  return [...out];
}

function renderAccess() {
  const el = $('#access'), btn = $('#access-btn');
  const ready = state.genomes.filter(g => g.status === 'ready'), who = askWho(), pv = state.aiStatus?.providers?.[state.aiStatus.provider];
  // what Ask AI cannot read for the genomes it is set to use: [label, the people it is locked for ([] = shared)]
  const missing = [...ACCESS.map(([k, l]) => [l, who.filter(id => !accOn(id, k)).map(nameOf)]).filter(([, p]) => p.length),
    ...(who.length ? SHARED.filter(([k]) => !accOn('all', k)).map(([, l]) => [l, []]) : [])];
  const n = missing.reduce((s, [, p]) => s + (p.length || 1), 0);
  btn.innerHTML = `<span aria-hidden="true">${n ? '🔒' : '🔓'}</span> Access${n ? ` <b>${n} locked</b>` : ''}`;
  btn.setAttribute('aria-label', `Access: ${n ? `${n} locked for Ask AI` : 'nothing locked for Ask AI'}`);
  // highlighted: locked and read by Ask AI's next question (of a couple's unlocks, the Ask page sends only 'prs')
  const gate = (id, used, who) => ([k, l]) => `<label class="acc-gate${used && !accOn(id, k) && (k === 'prs' || !id.includes('+')) ? ' off' : ''}"><input type="checkbox" data-acc="${k}" data-id="${esc(id)}" ${accOn(id, k) ? 'checked' : ''} aria-label="${esc(who ? `${who}: ${l}` : l)}"> ${esc(l)}${k === 'ai' && pv ? ` <small class="muted">(${esc(pv.label)})</small>` : ''}</label>`;
  const row = (id, title, gates, used) => `<div class="acc-row">${title ? `<div class="acc-who"><b>${esc(title)}</b>${used && id !== 'all' ? ` ${badge('✦ used by Ask AI', 'info')}` : ''}</div>` : ''}
    <div class="acc-gates">${gates.map(gate(id, used, title)).join('')}</div></div>`;
  const couples = accCouples(who), pair = who.length === 2 ? bothOrders(who.join('+')) : [], locked = accLocked();
  // redrawn: the keyboard stays on the same control (found again by its data- attributes)
  const f = el.contains(document.activeElement) ? document.activeElement : null;
  const again = f && [...f.attributes].filter(a => a.name.startsWith('data-')).map(a => `[${a.name}="${CSS.escape(a.value)}"]`).join('');
  const head = `<div class="acc-head"><h2 id="access-title">Access</h2><button type="button" class="t-x" popovertarget="access" popovertargetaction="hide" aria-label="Close">×</button></div>`;
  el.innerHTML = state.accAsk ? head + agreement(state.accAsk.items) : `${head}
    <p class="muted small">What Mendel shows, and what Ask AI may read. A locked section stays hidden on the pages and is withheld from the AI. Saved in this browser; changes apply from the next question.</p>
    ${locked.length ? `<div class="row acc-all"><button type="button" class="btn small" data-acc-all>Accept all</button><span class="muted small">Unlock all ${locked.length} locked sections below, after one agreement.</span></div>` : ''}
    ${who.length ? `<div class="callout ${n ? 'warn' : 'good'} small">${n ? `<b>Withheld from Ask AI</b> for ${esc(who.map(nameOf).join(' and '))}: ${missing.map(([l, p]) => esc(l) + (p.length && who.length > 1 ? ` (${esc(p.join(', '))})` : '')).join('; ')}.` : `Nothing is locked for ${esc(who.map(nameOf).join(' and '))}: Ask AI may read whatever it looks up in ${who.length > 1 ? 'their' : 'these'} results.`}</div>` : ''}
    <h3>Each genome</h3>${[...ready].sort((a, b) => who.includes(b.id) - who.includes(a.id)).map(g => row(g.id, g.name, ACCESS, who.includes(g.id))).join('') || '<p class="muted small">No genomes yet.</p>'}
    <h3>Between genomes</h3>${row('all', '', SHARED, who.length > 0)}
    ${couples.length ? `<h3>Couples</h3><p class="muted small">Opened on the couple planner for two partners together.</p>${couples.map(id => row(id, id.split('+').map(nameOf).join(' + '), COUPLE_ACCESS, pair.includes(id))).join('')}` : ''}
    <p class="muted small">Agreeing to Ask AI is per AI provider. Choose which genomes it uses on the <a href="#/ask">Ask AI</a> page.</p>`;
  if (again) el.querySelector(again)?.focus();
}

// the agreement for unlocks [[id, section]]: each section's own notice, whose results it opens, and that Ask AI may read them
function agreement(items) {
  const pv = state.aiStatus?.providers?.[state.aiStatus?.provider];
  const whose = id => id === 'all' ? '' : id.includes('+') ? `${id.split('+').map(nameOf).join(' and ')} together` : nameOf(id);
  const notice = k => k === 'ai' ? ['Ask AI', `To answer, Mendel sends the parts of these results that the AI looks up (for example the variants in one gene) to ${pv?.label || 'your AI provider'}. Sections that stay locked are withheld from it.`] : GATES[k];
  const [[id1, k1]] = items, people = [...new Set(items.flatMap(([id]) => id === 'all' ? [] : id.split('+')))].map(nameOf);
  const title = items.length > 1 ? `Unlock all ${items.length} of these?` : k1 === 'ai' ? `Let Ask AI use ${whose(id1)}’s results?`
    : `Unlock ${LABEL[k1].toLowerCase()}${whose(id1) ? ` for ${whose(id1)}` : ''}?`;
  const parts = [...new Set(items.map(([, k]) => k))].map(k => {
    const [name, text] = notice(k), w = [...new Set(items.filter(([, x]) => x === k).map(([id]) => whose(id)).filter(Boolean))];
    return `<div class="acc-agree-item"><b>${esc(name)}</b>${w.length ? ` <span class="muted">· ${esc(w.join(', '))}</span>` : ''}<p>${esc(text)}</p></div>`;
  }).join('');
  return `<div class="acc-agree" role="group" aria-labelledby="acc-ask-title"><h3 id="acc-ask-title">${esc(title)}</h3>${parts}
    <p class="small">${people.length ? `${esc(new Intl.ListFormat('en').format(people))} should have agreed to this. ` : 'Everyone whose genome is compared should have agreed to this. '}Unlocked sections show on Mendel's pages, and Ask AI may read them. You can lock any of them again here.</p>
    <div class="row"><button type="button" class="btn" data-acc-yes>I understand — unlock${items.length > 1 ? ' all' : ''}</button><button type="button" class="btn ghost" data-acc-no>Cancel</button></div></div>`;
}
function askUnlock(items, opts = {}) {
  const el = $('#access');
  state.accAsk = { items, ...opts };
  if (!el.matches(':popover-open')) el.showPopover();
  renderAccess();
  el.querySelector('[data-acc-yes]').focus();
}
// the people and unlocks a question is asked with (built again when it goes on: Mendel checks nothing was locked since)
const aiPeople = who => Object.fromEntries(who.map(id => [id, [...(aiConsent(id) ? ['ai'] : []), ...AI_GATES.filter(k => store.get(`consent:${id}:${k}`) === '1')]]));
const askConsents = who => ({ people: aiPeople(who), family: store.get('consent:all:family') === '1', couple: store.get('consent:all:couple') === '1',
  couple_prs: who.length === 2 && bothOrders(who.join('+')).some(k => store.get(`consent:${k}:prs`) === '1') });
const planConsents = (who, key) => ({ people: aiPeople(who), family: store.get('consent:all:family') === '1', couple: true,
  couple_gates: ['prs', 'health', 'apoe'].filter(k => bothOrders(key).some(x => store.get(`consent:${x}:${k}`) === '1')) });
// Ask AI may use these genomes once each has agreed (per provider); otherwise ask in the panel and go on with done
function aiAgreed(ids, done) {
  const missing = ids.filter(id => !aiConsent(id));
  if (missing.length) askUnlock(missing.map(id => [id, 'ai']), { done, close: true });
  return !missing.length;
}
$('#access').addEventListener('change', e => {
  const c = e.target.closest('input[data-acc]');
  if (!c) return;
  const { acc: k, id } = c.dataset;
  if (c.checked) { c.checked = false; return askUnlock([[id, k]], { origin: `[data-acc="${k}"][data-id="${CSS.escape(id)}"]` }); }
  for (const x of id.includes('+') ? bothOrders(id) : [id]) store.del(grantKey(x, k));  // locking needs no agreement
  if (k === 'ai' && state.ask.who) state.ask.who = state.ask.who.filter(x => x !== id);
  const y = window.scrollY;
  route().then(() => window.scrollTo(0, y));  // the page shows or hides the section; route() redraws this panel too
});
$('#access').addEventListener('click', e => {
  const b = e.target.closest('[data-acc-all], [data-acc-yes], [data-acc-no]');
  if (!b) return;
  if (b.matches('[data-acc-all]')) return askUnlock(accLocked(), { origin: '[data-acc-all]' });  // one agreement for all
  const ask = state.accAsk, el = $('#access');
  state.accAsk = null;
  if (b.matches('[data-acc-yes]')) for (const [id, k] of ask.items) store.set(grantKey(id, k), '1');
  if (ask.close) el.hidePopover();
  const back = () => { if (!ask.close) (el.querySelector(ask.origin) || el.querySelector('[data-acc]'))?.focus(); };
  if (b.matches('[data-acc-no]') || ask.items.every(([, k]) => k === 'ai')) {  // Ask AI's agreement changes no page
    renderAccess(); back();
    return b.matches('[data-acc-yes]') && ask.done?.();
  }
  const y = window.scrollY;
  route().then(() => { window.scrollTo(0, y); back(); ask.done?.(); });
});
$('#access').addEventListener('toggle', e => {  // current whenever it opens; a request left unanswered is dropped
  if (e.newState === 'closed') state.accAsk = null;
  else if (state.accAsk) return;
  renderAccess();
});

$('#person').addEventListener('change', e => {
  state.person = e.target.value; store.set('person', state.person);
  const h = location.hash, m = h.match(/^#\/p\/[\w-]+(\/\w+)?$/);
  // person pages and explorer views (?genome=) follow the chosen person
  const next = m ? `#/p/${state.person}${m[1] || ''}` : h.replace(/([?&]genome=)[\w-]*/, `$1${state.person}`);
  if (next !== h) location.hash = next; else route();
});
// explorer links carry ?genome=: the header follows the person whose data the page shows
function genomeParam(qs) {
  const gid = new URLSearchParams(qs || '').get('genome') || state.person || '';
  if (gid !== state.person && state.genomes.some(g => g.id === gid)) { state.person = gid; store.set('person', gid); renderNav(); }
  return gid;
}
const adv = $('#advanced');
adv.checked = store.get('advanced') === '1';
document.body.classList.toggle('advanced', adv.checked);
adv.addEventListener('change', () => { store.set('advanced', adv.checked ? '1' : '0'); document.body.classList.toggle('advanced', adv.checked); });

async function refreshGenomes() { state.genomes = await api('/genomes'); renderNav(); }

const ROUTES = [
  [/^#?\/?$/, home],
  [/^#\/add$/, addPage],
  [/^#\/about$/, aboutPage],
  [/^#\/p\/([\w-]+)$/, overview],
  [/^#\/p\/([\w-]+)\/data$/, dataPage],
  [/^#\/p\/([\w-]+)\/(\w+)$/, modulePage],
  [/^#\/family$/, familyPage],
  [/^#\/couple(?:\?(.*))?$/, couplePage],
  [/^#\/explore(?:\?(.*))?$/, explorePage],
  [/^#\/gene\/([^?]+)(?:\?(.*))?$/, genePage],
  [/^#\/condition\/([^?]+)(?:\?(.*))?$/, conditionPage],
  [/^#\/region\/([^?]+)(?:\?(.*))?$/, regionPage],
  [/^#\/ask(?:\?(.*))?$/, askPage],
];

async function route() {
  const h = location.hash || '#/';
  const q = new URLSearchParams(h.split('?')[1] || '');
  const pm = h.match(/^#\/p\/([\w-]+)/);
  state.viewing = pm ? pm[1] : h.startsWith('#/couple') ? [q.get('a'), q.get('b')].filter(Boolean).join('+') || null
    : q.get('genome') || state.person;
  renderNav();
  for (const [rx, fn] of ROUTES) {
    const m = h.match(rx);
    if (m) {
      main().innerHTML = '<p class="muted">Loading…</p>';
      try {
        main().innerHTML = await fn(...m.slice(1).map(x => x && decodeURIComponent(x)));
        const h1 = main().querySelector('h1');
        document.title = (h1 ? h1.textContent.replace(/\s+/g, ' ').trim() + ' · ' : '') + 'Mendel';
      }
      catch (e) { main().innerHTML = `<div class="card"><h3>Something went wrong</h3><p class="muted">${esc(e.message)}</p></div>`; }
      window.scrollTo(0, 0);
      afterRender();
      // move focus to the new content for keyboard and screen-reader users, unless the page focused a field itself
      const a = document.activeElement;
      if (!main().contains(a) && a !== $('#person') && !$('#access').contains(a)) main().focus({ preventScroll: true });
      return;
    }
  }
  main().innerHTML = '<div class="empty">Page not found. <a href="#/">Go home</a></div>';
}
window.addEventListener('hashchange', route);

// pages can register hooks that run after their HTML is in the DOM
let hooks = [];
function after(fn) { hooks.push(fn); }
function afterRender() { const h = hooks; hooks = []; h.forEach(f => f()); }

// ------------------------------------------------------------------ home + import

async function home() {
  await refreshGenomes();
  if (!state.genomes.length) return `<h1>Your genome, privately.</h1>
    <p class="lead">Mendel turns whole-genome sequencing files into clear, evidence-graded insights — health, carrier status,
    medications, traits, ancestry and family — entirely on this computer. Nothing is uploaded anywhere.</p>
    <a class="btn" href="#/add">Add your first genome</a>`;
  const cards = state.genomes.map(g => `<a class="card tile" href="#/p/${esc(g.id)}">
      <div class="k">${esc(g.sex?.call || 'unknown sex')} · ${esc(g.caller || '')}</div>
      <div class="v">${esc(g.name)}</div>
      <div class="muted">${g.status === 'ready' ? `${(g.qc?.SNPs / 1e6 || 0).toFixed(2)}M SNVs · ${pct(g.qc?.called_fraction, 1)} of genome called` : esc(g.status)}</div>
    </a>`).join('');
  return `<h1>Genomes on this computer</h1>
    <p class="lead">Choose a person to see their report, or compare people in the family and couple views.</p>
    <div class="grid">${cards}<a class="card tile" href="#/add"><div class="k">New</div><div class="v">+ Add a genome</div><div class="muted">Upload a VCF or point to a folder</div></a></div>
    <h2>Explore together</h2>
    <div class="grid">
      <a class="card tile" href="#/family"><div class="k">Family</div><div class="v">Relatives & inheritance</div><div class="muted">Verify relationships, see which chromosomes siblings share</div></a>
      <a class="card tile" href="#/couple"><div class="k">Couple planner</div><div class="v">What could our child inherit?</div><div class="muted">Shared carrier risks, traits, lineages and polygenic spread — exact probabilities</div></a>
      <a class="card tile" href="#/ask"><div class="k">Ask AI</div><div class="v">Ask about your DNA</div><div class="muted">What a finding means, traits, what children could inherit — answered from the genomes and the literature, with your own AI</div></a>
      <a class="card tile" href="#/explore"><div class="k">Genome explorer</div><div class="v">Search a condition or gene</div><div class="muted">See the genes involved and your own variants there</div></a>
    </div>`;
}

function addPage() {
  after(() => {
    $('#up-go').onclick = () => {
      const f = $('#up-file').files[0], name = $('#up-name').value.trim();
      if (!f || !name) return toast('Choose a file and enter a name');
      const x = new XMLHttpRequest();
      x.open('POST', `/api/upload?name=${encodeURIComponent(name)}&filename=${encodeURIComponent(f.name)}`);
      x.setRequestHeader('X-Mendel', '1');
      x.upload.onprogress = e => { $('#up-bar').style.width = pct(e.loaded / e.total); };
      x.onload = () => { let j = {}; try { j = JSON.parse(x.responseText); } catch {} x.status === 200 ? watch(j.started) : toast(j.error || `Upload failed (HTTP ${x.status})`); };
      x.onerror = () => toast('Upload failed: the server stopped it (name already used, not enough disk space, or not a VCF file).');
      x.send(f);
    };
    $('#imp-go').onclick = async () => {
      try {
        const r = await api('/import', { method: 'POST', body: JSON.stringify({ path: $('#imp-path').value.trim(), name: $('#imp-name').value.trim() }) });
        watch(r.started);
      } catch (e) { toast(e.message); }
    };
  });
  return `<h1>Add a genome</h1>
    <p class="lead">Mendel reads GRCh38 VCF or gVCF files (for example the <code>snp-indel.genome.vcf.gz</code> from Sequencing.com).
    Files stay on this computer; original files are only ever read, never changed.</p>
    <div class="card"><h3>Upload a file</h3>
      <div class="row"><input type="text" id="up-name" placeholder="Person's name" aria-label="Person's name"><input type="file" id="up-file" accept=".vcf,.gz,.bgz" aria-label="VCF or gVCF file"><button class="btn" id="up-go">Upload & analyse</button></div>
      <div class="progress" style="margin-top:12px"><span id="up-bar"></span></div></div>
    <div class="card"><h3>Import from a folder</h3>
      <p class="muted">Point to a provider download folder (e.g. on an external drive). Mendel finds the small-variant VCF, SV and CNV files and copies them; raw FASTQ files are left where they are.</p>
      <div class="row"><input type="text" id="imp-name" placeholder="Person's name" aria-label="Person's name"><input type="text" id="imp-path" placeholder="/Volumes/Drive/Sequencing/Name" aria-label="Folder or file path" style="flex:1;min-width:min(320px,100%)"><button class="btn" id="imp-go">Import</button></div></div>
    <div id="watch"></div>`;
}

function watch(id) {
  const tick = async () => {
    await refreshGenomes();
    const g = state.genomes.find(x => x.id === id);
    $('#watch') && ($('#watch').innerHTML = `<div class="callout">${esc(g?.name || id)}: ${esc(g?.status || 'starting')}${g?.error ? ' — ' + esc(g.error) : ''}</div>`);
    if (g && (g.status === 'ready' || g.status === 'failed')) { if (g.status === 'ready') location.hash = `#/p/${esc(id)}`; return; }
    setTimeout(tick, 3000);
  };
  tick();
}

function aboutPage() {
  return `<h1>Privacy, limits & sources</h1>
  <div class="card"><h3>Your data stays here</h3><p>Mendel runs entirely on this computer. Genomes are never uploaded, there is no account and no telemetry.
  Reference databases are downloaded once as whole files that are identical for everyone, so nothing about you is revealed by downloading them.
  Literature links open public pages only when you click them.</p></div>
  <div class="card"><h3>Ask AI (optional)</h3><p>Ask AI is off until you set up an AI provider of your own (a Claude API key, or any
  OpenAI-compatible service, including a model running on this computer). When you ask a question, the parts of the chosen
  genomes' results that the AI looks up are sent to that provider under your account and its terms; genome files never are,
  and sections you have not unlocked stay withheld. Literature searches send only search terms to Europe PMC.</p></div>
  <div class="card"><h3>What Mendel is — and is not</h3><p>Mendel is educational software, not a medical device and not a diagnostic test.
  Sequencing data contains errors; any health-relevant result must be confirmed by an accredited clinical laboratory before it informs a decision.
  A genetic counsellor can help you interpret results (in the US and Canada: <a href="https://findageneticcounselor.nsgc.org/" target="_blank" rel="noopener">findageneticcounselor.nsgc.org</a>; elsewhere, ask your doctor for a referral to a clinical genetics service).</p>
  <p>Do not start, stop or change any medication because of a result here without talking to your clinician.</p></div>
  <div class="card"><h3>Main knowledge sources</h3><ul>
  <li>ClinVar (NCBI) — variant classifications, public domain</li><li>ACMG Secondary Findings v3.3 and ACMG 2021 carrier screening recommendations</li>
  <li>CPIC / DPWG guidance via PharmCAT 3.4 data (MPL-2.0)</li><li>GenCC (CC0), MONDO (CC BY 4.0), MedlinePlus Genetics (public domain)</li>
  <li>GWAS Catalog (EMBL-EBI), PGS Catalog scores (per-score licences)</li><li>gnomAD allele frequencies (CC0), GIAB genome stratifications (NIST)</li>
  <li>Ensembl 116 genes & GRCh38 reference, HapMap genetic map, Allen Ancient DNA Resource (CC0), PhyloTree</li></ul></div>`;
}

// ------------------------------------------------------------------ person overview

async function overview(id) {
  state.person = id; store.set('person', id); renderNav();
  const g = await api(`/genomes/${id}`);
  const tiles = await Promise.all(MODULES.map(async ([k, label, desc]) => {
    let r = null;
    try { r = await api(`/genomes/${id}/results/${k}`); } catch {}
    const text = !r ? 'Not available yet' : r.error ? 'Analysis failed' : summaryHidden(k, r) ? 'Hidden until you choose to view it' : (r.summary || desc);
    return `<a class="card tile" href="#/p/${esc(id)}/${k}"><div class="k">${esc(label)}</div><div class="muted">${esc(text)}</div></a>`;
  }));
  const qc = g.qc || {};
  return `<h1>${esc(g.name)}</h1>
    <p class="lead">${esc(g.sex?.call ? `Genetic sex: ${g.sex.call}` : '')} · ${(qc.SNPs / 1e6 || 0).toFixed(2)}M SNVs and ${(qc.indels / 1e3 || 0).toFixed(0)}k indels ·
    ${pct(qc.called_fraction, 1)} of the genome confidently called.</p>
    <div class="grid">${tiles.join('')}
      <a class="card tile" href="#/p/${esc(id)}/data"><div class="k">Data & quality</div><div class="muted">${badge(qcGrade(qc).label, qcGrade(qc).kind)} Ti/Tv ${qc.ts_tv ?? '—'}</div></a></div>
    <p class="footnote">Every result here is computed on this computer from ${esc(g.name)}'s files. Confirm anything health-related with a clinical test.</p>`;
}

function qcGrade(qc) {
  if (!qc || !qc.called_fraction) return { label: 'unknown', kind: '' };
  if (qc.called_fraction > 0.97 && qc.ts_tv > 1.9) return { label: 'good quality', kind: 'good' };
  return { label: 'check quality', kind: 'warn' };
}

async function dataPage(id) {
  after(() => {
    const b = $('#del-genome');
    if (b) b.onclick = async () => {
      if (!confirm('Delete this genome and everything derived from it? This cannot be undone.')) return;
      try { await api(`/genomes/${encodeURIComponent(id)}`, { method: 'DELETE' }); toast('Deleted'); await refreshGenomes(); location.hash = '#/'; }
      catch (e) { toast(e.message); }
    };
  });
  const g = await api(`/genomes/${id}`);
  const qc = g.qc || {}, sx = g.sex || {};
  const rows = [['Variant caller', g.caller], ['Genome build', g.build], ['Sample ID in file', g.sample],
    ['SNVs (PASS, autosomes)', qc.SNPs?.toLocaleString()], ['Indels', qc.indels?.toLocaleString()], ['Ti/Tv ratio', qc.ts_tv],
    ['Median sequencing depth', qc.median_depth ? qc.median_depth + '×' : null], ['Heterozygous / homozygous', qc.het_hom_ratio], ['Genome confidently called', pct(qc.called_fraction, 1)], ['… with depth ≥ 10', pct(qc.depth10_fraction, 1)],
    ['Genetic sex (from the data)', sx.call], ['X heterozygosity', sx.x_het_ratio], ['Y-chromosome variant calls', sx.y_variant_calls],
    ['REF mismatches vs GRCh38', g.normalise?.ref_mismatch_warnings]];
  return `<h1>Data & quality — ${esc(g.name)}</h1>
    <p class="lead">How good is the underlying data? These checks come from ${esc(g.name)}'s own files.</p>
    <div class="card"><dl class="kv">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v ?? '—')}</dd>`).join('')}</dl>
    ${(sx.notes || []).map(n => `<div class="callout warn">${esc(n)}</div>`).join('')}</div>
    <div class="card"><h3>What this data can and cannot show</h3><ul>
      <li>Single-letter changes (SNVs) are called reliably in most of the genome; small insertions/deletions are less reliable, especially in repeats.</li>
      <li>Some medically important genes sit in duplicated regions (e.g. <i>SMN1</i>, <i>HBA1/HBA2</i>, <i>CYP21A2</i>, <i>CYP2D6</i>) and cannot be assessed reliably from these files.</li>
      <li>Repeat expansions (e.g. fragile X, Huntington disease) and most structural changes are not assessed.</li></ul></div>
    <div class="card adv"><h3>Files</h3><pre class="mono">${esc(JSON.stringify(g.source, null, 1))}</pre></div>
    <div class="card"><h3>Delete ${esc(g.name)}</h3><p class="muted">Removes this person's copied files, every result derived from them and their family and couple comparisons. The original files you imported from are never touched.</p>
      <button class="btn ghost" id="del-genome" style="color:var(--bad)">Delete ${esc(g.name)} from Mendel</button></div>`;
}

// ------------------------------------------------------------------ module pages (generic + specific renderers)

const RENDER = {};  // module key -> (result, genomeId) => html

async function modulePage(id, key) {
  state.person = id; store.set('person', id); renderNav();
  const meta = MODULES.find(m => m[0] === key);
  if (!meta) return '<div class="empty">Unknown section.</div>';
  const g = state.genomes.find(x => x.id === id) || { name: id };
  let r;
  try { r = await api(`/genomes/${id}/results/${key}`); }
  catch { return `<h1>${esc(meta[1])}</h1><div class="empty">This analysis has not been run for ${esc(g.name)} yet.</div>`; }
  if (r.error) return `<h1>${esc(meta[1])}</h1><div class="callout bad">The analysis failed: ${esc(r.error)}</div>`;
  const body = (RENDER[key] || renderGeneric)(r, id, g);
  // a sensitive result's own summary and limitations stay behind its consent gate (health's summary is written to be safe)
  const gateKey = GATED[key], hidden = summaryHidden(key, r);
  const wrap = gateKey ? gate(gateKey, () => body + limitations(r) + revokeLink(gateKey)) : body + limitations(r);
  const ask = hidden ? '' : `<p>${askLink(id, `Explain ${g.name}'s ${meta[1].toLowerCase()} results: what matters most, and what could ${g.name} do with them?`, 'Ask AI about these results')}</p>`;
  return `<h1>${esc(meta[1])} <small class="muted">— ${esc(g.name)}</small></h1><p class="lead">${esc(hidden ? meta[2] : r.summary || meta[2])}</p>${ask}${wrap}`;
}

function limitations(r) {
  const lim = r.limitations || [], src = r.sources || [];
  if (!lim.length && !src.length) return '';
  return `<div class="card"><details ${lim.length ? '' : ''}><summary>Limitations & sources</summary>
    ${lim.length ? `<ul>${lim.map(l => `<li>${esc(typeof l === 'string' ? l : l.text || JSON.stringify(l))}</li>`).join('')}</ul>` : ''}
    ${src.length ? `<p class="muted">Sources: ${src.map(s => typeof s === 'string' ? esc(s) : s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name || s.url)}</a>${s.version ? ' ' + esc(s.version) : ''}` : esc(s.name)).join(' · ')}</p>` : ''}
  </details></div>`;
}

function renderGeneric(r) {
  const items = r.items || [];
  if (!items.length) return '<div class="card empty">Nothing to report here.</div>';
  return items.map(it => `<div class="card"><h3>${esc(it.label || it.gene || it.name || it.key || 'Result')}</h3>
    <p>${esc(it.result || it.text || it.summary || '')}</p>
    <details class="adv"><summary>Technical details</summary><pre class="mono">${esc(JSON.stringify(it, null, 1))}</pre></details></div>`).join('');
}

function variantLine(v) {
  if (!v) return '';
  const loc = `${v.chrom}:${(+v.pos).toLocaleString()} ${v.ref}>${v.alt}`;
  return `<span class="mono">${esc(v.gene ? v.gene + ' ' : '')}${esc(v.hgvs_p || '')}</span> <span class="muted mono">${esc(loc)}${v.rsid ? ' · ' + esc(v.rsid) : ''}</span>`;
}

function variantTable(vs, cols) {
  if (!vs?.length) return '<p class="muted">None.</p>';
  cols = cols || ['gene', 'hgvs_p', 'consequence', 'zygosity', 'clinvar', 'confidence', 'locus'];
  const cell = (v, c) => ({
    locus: `<span class="mono">${esc(v.chrom)}:${esc(v.pos)} ${esc(v.ref)}>${esc(v.alt)}</span>${v.rsid ? `<br><a href="https://www.ncbi.nlm.nih.gov/snp/${esc(v.rsid)}" target="_blank" rel="noopener">${esc(v.rsid)}</a>` : ''}`,
    clinvar: v.clinvar ? `<a href="${esc(v.clinvar.url)}" target="_blank" rel="noopener">${esc(v.clinvar.sig)}</a> ${'★'.repeat(v.clinvar.stars || 0)}<br><small>${esc(clip(v.clinvar.conditions || '', 90))}</small>` : '<span class="muted">—</span>',
    confidence: `${confidence(v.confidence)}${(v.flags || []).length ? `<br><small class="muted">${esc(v.flags.join('; '))}</small>` : ''}`,
    gene: v.gene ? `<a href="#/gene/${esc(v.gene)}?genome=${esc(state.person)}">${esc(v.gene)}</a>` : '—',
  }[c] ?? esc(v[c] ?? '—'));
  return `<div class="scroll"><table><thead><tr>${cols.map(c => `<th>${esc(c.replace('_', ' '))}</th>`).join('')}</tr></thead>
    <tbody>${vs.map(v => `<tr>${cols.map(c => `<td>${cell(v, c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

// ------------------------------------------------------------------ module renderers

const asList = x => Array.isArray(x) ? x : x ? [x] : [];
const firstVariant = it => it.variant || asList(it.variants)[0] || (it.chrom ? it : null);
const NEXT_STEPS = `<details><summary>What to do next</summary><ol>
  <li>Do not act on this result alone. Ask your doctor for a <b>clinical confirmation test</b> of this specific variant at an accredited (CLIA/CAP or ISO 15189) laboratory.</li>
  <li>Talk to a <b>genetic counsellor</b> (<a href="https://findageneticcounselor.nsgc.org/" target="_blank" rel="noopener">find one</a>) about what it means for you (outside the US and Canada, ask for a referral to a clinical genetics service).</li>
  <li>If confirmed, your <b>blood relatives</b> may want to be tested too — they could carry the same variant.</li></ol></details>`;

function findingCard(it, kind) {
  const v = firstVariant(it);
  const vs = asList(it.variants).length > 1 ? it.variants : v ? [v] : [];
  return `<div class="card finding ${kind}"><h3>${esc(it.condition || it.label || it.gene)} <small class="muted">${esc(it.gene || '')}</small>
      ${it.inheritance ? badge(it.inheritance, 'info') : ''} ${it.tier === 'possible' ? badge('needs professional review', 'warn') : ''} ${v ? confidence(v.confidence) : ''}</h3>
    ${it.summary || it.text || it.result ? `<p>${esc(it.summary || it.text || it.result)}</p>` : ''}
    ${vs.map(x => `<p>${variantLine(x)} · ${esc(x.zygosity || '')}${x.clinvar ? ` · ClinVar: <a href="${esc(x.clinvar.url)}" target="_blank" rel="noopener">${esc(x.clinvar.sig)}</a> ${'★'.repeat(x.clinvar.stars || 0)}` : ''}</p>`).join('')}
    ${it.meaning ? `<p>${esc(it.meaning)}</p>` : ''}
    ${it.action || it.next_step ? `<p><b>Next step:</b> ${esc(it.action || it.next_step)}</p>` : ''}
    ${it.label && typeof it.label === 'string' && it.label !== it.condition ? `<p class="muted">${esc(it.label)}</p>` : ''}
    ${(it.notes || it.note) ? `<p class="muted">${esc([].concat(it.notes || it.note).join(' '))}</p>` : ''}
    ${asList(it.limitations).length ? `<details><summary>Limitations</summary><ul>${asList(it.limitations).map(l => `<li>${esc(l)}</li>`).join('')}</ul></details>` : ''}
    ${kind === 'bad' || kind === 'warn' ? NEXT_STEPS : ''}
    ${state.viewing && !state.viewing.includes('+') ? `<p>${askLink(state.viewing, `What does ${nameOf(state.viewing)}'s ${it.condition || it.label || it.gene} result${v ? ` (${[v.gene, v.hgvs_p || v.rsid, v.zygosity].filter(Boolean).join(' ')})` : ''} mean for ${nameOf(state.viewing)} and their family?`)}</p>` : ''}
    <details class="adv"><summary>Technical details</summary><pre class="mono">${esc(JSON.stringify(it, null, 1))}</pre></details></div>`;
}

function coverageTable(cov, extraCols = []) {
  const rows = Array.isArray(cov) ? cov : Object.entries(cov || {}).map(([gene, c]) => ({ gene, ...c }));
  if (!rows.length) return '';
  const part = rows.filter(r => r.status ? /partial|not.assess|not_assess/i.test(r.status)
    : (r.certified_fraction ?? 1) < 0.95 || (r.paralog_fraction ?? 0) > 0.2);
  return `<details><summary>Which genes could be checked (${rows.length - part.length} fully, ${part.length} partly or not at all)</summary>
    <div class="scroll"><table><thead><tr><th>Gene</th><th>Coding sequence read</th><th>In duplicated region</th>${extraCols.map(c => `<th>${esc(c[0])}</th>`).join('')}</tr></thead><tbody>
    ${rows.map(r => `<tr><td>${esc(r.gene || r.symbol)}</td><td>${pct(r.certified_fraction ?? r.coverage?.certified_fraction, 1)}</td><td>${pct(r.paralog_fraction ?? r.coverage?.paralog_fraction)}</td>${extraCols.map(c => `<td>${c[1](r)}</td>`).join('')}</tr>`).join('')}
    </tbody></table></div></details>`;
}

RENDER.health = (r) => {
  const items = asList(r.items), possible = asList(r.possible);
  const head = items.length ? `<div class="callout bad"><b>${items.length} finding(s) worth discussing with a doctor.</b> These are well-established disease-causing variants in genes where early action can help. They need clinical confirmation.</div>`
    : `<div class="callout good"><b>No medically actionable variants were found</b> in the ACMG genes that could be assessed. This lowers, but does not remove, the chance of these conditions — see what could not be checked below. If a close relative has had one of these conditions, ask your doctor about clinical testing anyway.</div>`;
  const risk = asList(r.risk_alleles), other = asList(r.other_clinvar).filter(v => !needs(false, apoeLocus(v.chrom, v.pos)));
  const openRisk = risk.filter(a => !a.sensitive), apoeRisk = risk.filter(a => a.sensitive);
  return (r.summary_sensitive ? `<div class="callout">${esc(r.summary_sensitive)}</div>` : '') + head + items.map(it => findingCard(it, 'bad')).join('')
    + (possible.length ? `<h2>Possible findings</h2><p class="muted">These need review by a genetics professional before they are taken seriously: for example, only one laboratory has classified the variant, it is unusually common or has low penetrance, or a gene-specific rule could not be checked.</p>${possible.map(it => findingCard(it, 'warn')).join('')}` : '')
    + (risk.length ? `<h2>Risk alleles</h2>${openRisk.map(riskCard).join('')}${apoeRisk.length ? gate('apoe', () => apoeRisk.map(riskCard).join(''), true) : ''}` : '')
    + `<p class="footnote">Carrier screening can also find results that affect your own health; see <a href="#/p/${esc(state.viewing)}/carrier">Carrier status</a> → “Results that may affect you directly”.</p>`
    + `<div class="card"><h3>What was checked</h3>${coverageTable(r.coverage, [['Result', g => badge(g.status || '', /not found/.test(g.status || '') ? 'good' : /partial|not assessed/.test(g.status || '') ? 'warn' : '')], ['Why limited', g => esc(asList(g.reasons).join('; '))]])}</div>`
    + (other.length ? `<div class="adv"><h2>Other ClinVar pathogenic / likely pathogenic variants (professional view)</h2>${variantTable(other)}</div>` : '');
};

function riskCard(a) {
  const ar = a.absolute_risk;
  // evidence here is a sentence, not a grade: as a (nowrap) badge it overflowed the page
  return `<div class="card finding ${/increased|higher|elevated/i.test(a.headline || '') ? 'warn' : 'info'}"><h3>${esc(a.name || a.label || a.id)} <small class="muted">${esc(a.gene || '')}</small> ${confidence(a.confidence)}</h3>
    ${a.headline ? `<p><b>${esc(a.headline)}</b></p>` : ''}<p>${esc(a.result || a.interpretation || '')}</p>
    ${ar ? `<p class="muted">${esc(typeof ar === 'string' ? ar : Object.entries(ar).map(([k, v]) => `${k}: ${v}`).join(' · '))}</p>` : ''}
    ${a.action ? `<p><b>What you can do:</b> ${esc(a.action)}</p>` : ''}
    ${a.evidence ? `<p class="muted"><b>Evidence:</b> ${esc(a.evidence)}</p>` : ''}
    ${asList(a.limitations).length ? `<details><summary>Limitations</summary><ul>${asList(a.limitations).map(l => `<li>${esc(l)}</li>`).join('')}</ul></details>` : ''}
    <details class="adv"><summary>Genotype & sources</summary><p class="mono">${esc(typeof a.genotype === 'string' ? a.genotype : JSON.stringify(a.genotype))}</p>
      ${asList(a.sources).map(s => `<a href="${esc(s.url || s)}" target="_blank" rel="noopener">${esc(s.name || s.url || s)}</a>`).join(' · ')}</details></div>`;
}

RENDER.carrier = (r, id) => {
  const items = asList(r.items), aff = asList(r.possibly_affected), na = asList(r.not_assessable);
  const genes = Array.isArray(r.genes) ? r.genes : Object.entries(r.genes || {}).map(([gene, x]) => ({ gene, ...x }));  // {symbol: …}
  const head = `<div class="callout">${items.length ? `<b>You carry ${items.length} variant(s) for recessive conditions.</b> This is normal — most people carry a few. Carriers are usually healthy; it matters mainly if a partner carries a variant in the same gene.` : '<b>No carrier variants were found</b> in the genes that could be screened. Carrier screening can never rule out every variant.'}
    <br><a href="#/couple">Compare with a partner in the couple planner →</a></div>`;
  const open = items.filter(it => !it.sensitive), hidden = items.filter(it => it.sensitive);
  return head + open.map(it => findingCard(it, 'info')).join('')
    + (hidden.length ? gate('health', () => hidden.map(it => findingCard(it, 'info')).join(''), true) : '')
    + (aff.length ? `<h2>Results that may affect you directly</h2>${gate('health', () => aff.map(it => findingCard(it, 'warn')).join(''), true)}` : '')
    + (na.length ? `<h2>Not assessable from these files</h2><div class="card"><p class="muted">These conditions need a different kind of test (copy-number, repeat or long-read analysis). Ask for them specifically if you are planning a pregnancy.</p><ul>
        ${na.map(x => `<li><b>${esc(x.condition || x.gene)}</b> <small class="muted">${esc(x.gene || '')}</small> — ${esc(x.reason || '')}${x.recommended_test || x.test ? ` <span class="muted">Test: ${esc(x.recommended_test || x.test)}</span>` : ''}</li>`).join('')}</ul></div>` : '')
    + (genes.length ? `<div class="card"><h3>Genes screened</h3>${coverageTable(genes, [['Status', g => badge((g.status || '').replace('_', ' '), g.status === 'screened' ? 'good' : g.status === 'not_assessable' ? 'bad' : 'warn')], ['Condition', g => esc(g.condition || '')]])}</div>` : '')
    + (asList(r.sv_cnv_flags).length ? `<div class="adv"><h2>Structural-variant flags (professional view)</h2><pre class="mono">${esc(JSON.stringify(r.sv_cnv_flags, null, 1))}</pre></div>` : '');
};

// plainer names for phenotype labels that read badly to lay readers
const LAY = {
  RYR1: p => /uncertain/i.test(p) ? 'No known malignant hyperthermia variant found (does not rule it out)' : p,
  CACNA1S: p => /uncertain/i.test(p) ? 'No known malignant hyperthermia variant found (does not rule it out)' : p,
};

RENDER.pgx = (r) => {
  const genes = asList(r.genes), drugs = asList(r.drugs);
  const phenoKind = p => /poor|deficien|high risk|increased|decreased function|intermediate/i.test(p || '') ? 'warn' : /ultrarapid|rapid/i.test(p || '') ? 'info' : /normal/i.test(p || '') ? 'good' : '';
  const gtab = `<div class="scroll"><table><thead><tr><th>Gene</th><th>Your result</th><th>What it means</th><th>Confidence</th></tr></thead><tbody>
    ${genes.map(g => { const miss = asList(g.positions?.missing ?? g.missing_positions ?? g.missing); return `<tr><td><b>${esc(g.gene)}</b></td><td class="mono">${esc(asList(g.diplotype || g.diplotypes).join(' or '))}</td>
      <td>${g.phenotype ? badge(LAY[g.gene]?.(g.phenotype) || g.phenotype, phenoKind(g.phenotype)) : `<span class="muted">${asList(g.drugs).length ? 'see medicines below' : '—'}</span>`}${g.activity_score != null ? ` <small class="muted">activity ${esc(g.activity_score)}</small>` : ''}
        ${asList(g.notes).map(n => `<br><small class="muted">${esc(n)}</small>`).join('')}</td>
      <td>${confidence(g.confidence)}${miss.length ? `<br><small class="muted">${miss.length} position(s) not read</small>` : ''}</td></tr>`; }).join('')}</tbody></table></div>`;
  const rec = x => `<div style="margin:6px 0"><b>${esc(x.source)}</b>${x.strength ? ` <small class="muted">${esc(x.strength)}</small>` : ''}: ${esc(x.recommendation || '')}
      ${x.implications ? `<details><summary>Why</summary><p class="muted">${esc([].concat(x.implications).join(' '))}</p></details>` : ''}
      ${x.url ? ` <a href="${esc(x.url)}" target="_blank" rel="noopener">guideline</a>` : ''}</div>`;
  const na = asList(r.not_assessed);
  const untested = d => na.filter(x => asList(x.drugs).map(y => String(y).toLowerCase()).includes(String(d.drug).toLowerCase())).map(x => x.gene);
  const drugCard = d => { const miss = untested(d); return `<div class="card ${d.action ? 'finding warn' : ''}"><h3>${esc(d.drug)} ${asList(d.genes).map(x => badge(x, 'info')).join(' ')} ${d.action ? badge('tell your prescriber', 'warn') : ''}</h3>
      ${d.action ? `<p>If you are ever prescribed ${esc(d.drug)}, your prescriber may choose a different dose or medicine because of your ${esc(asList(d.genes).join('/'))} result. Do not change anything yourself.</p>` : ''}
      ${miss.length ? `<p class="callout warn">${esc(miss.join(' and '))} ${miss.length > 1 ? 'were' : 'was'} not tested. Ask for a clinical ${esc(miss.join('/'))} test before ${esc(d.drug)} is prescribed; the guidance below covers only the genes that were tested.</p>` : ''}
      <details ${d.action ? 'open' : ''}><summary>For your clinician</summary>${asList(d.recommendations).filter(x => !d.action || x.action).map(rec).join('') || asList(d.recommendations).map(rec).join('')}
      ${asList(d.notes).map(n => `<p class="muted"><small>${esc(n)}</small></p>`).join('')}</details></div>`; };
  const act = drugs.filter(d => d.action), inc = drugs.filter(d => !d.action && untested(d).length), rest = drugs.filter(d => !d.action && !untested(d).length);
  const dlist = act.map(drugCard).join('')
    + (inc.length ? `<h3>Incomplete: these medicines also depend on a gene not tested here</h3>${inc.map(drugCard).join('')}` : '')
    + (rest.length ? `<details class="card"><summary>${rest.length} other medicines with guidance where your result means usual prescribing</summary>${rest.map(drugCard).join('')}</details>` : '');
  return `<div class="callout warn">Never start, stop or change a medication because of this page. Share it with your doctor or pharmacist.</div>
    <h2>Your pharmacogenes</h2>${gtab}
    ${na.length ? `<div class="callout">${na.map(x => `<b>${esc(x.gene || x)}</b>: ${esc(x.reason || 'not assessed')}`).join('<br>')}</div>` : ''}
    ${dlist ? `<h2>Medicines where your genes matter</h2><p class="muted">Guidance from CPIC and DPWG (expert pharmacogenomics consortia) and FDA drug labels, matched to your results.</p>${dlist}` : ''}`;
};

RENDER.traits = (r) => {
  const bg = r.blood_group;
  const items = asList(r.items).filter(i => !(bg && ['abo', 'rhd'].includes(i.key)));  // shown in the blood-group card (secretor is not)
  const cats = [...new Set(items.map(i => i.category || 'other'))];
  return (bg ? `<div class="card finding info"><h3>Blood group ${evidence(bg.evidence)}</h3><p><b>${esc(bg.display || '')}</b></p>
      <p>${esc(bg.abo?.result || '')}</p><p class="muted">${esc(bg.rhd?.result || '')}</p></div>` : '')
    + cats.map(c => `<h2>${esc(c[0].toUpperCase() + c.slice(1))}</h2><div class="grid">${items.filter(i => (i.category || 'other') === c).map(i => `<div class="card"><h3>${esc(i.label)} ${evidence(i.evidence)}</h3>
      <p><b>${esc(i.value || '')}</b></p><p>${esc(i.result || i.text || '')}</p>
      <details class="adv"><summary>Genotypes</summary>${asList(i.genotypes || i.genotype).map(gt => `<div class="mono">${esc(gt.rsid || '')} ${esc(gt.genotype || gt.gt || '')} <small class="muted">${esc(gt.call || gt.state || '')}${gt.note ? ' · ' + esc(gt.note) : ''}</small></div>`).join('')}</details></div>`).join('')}</div>`).join('');
};

RENDER.haplogroups = (r) => {
  const card = (title, h) => !h ? '' : `<div class="card"><h3>${esc(title)}: <span style="color:var(--accent)">${esc(h.label || h.haplogroup || 'not determined')}</span> ${h.quality != null ? badge(`quality ${(+h.quality).toFixed(2)}`, h.quality > 0.9 ? 'good' : 'warn') : ''}</h3>
    <p>${esc(h.lineage || h.text || h.description || '')}</p>
    <details class="adv"><summary>Technical details</summary><pre class="mono">${esc(JSON.stringify(h, null, 1))}</pre></details></div>`;
  return card('Maternal line (mitochondrial DNA)', r.mt) + (r.y ? card('Paternal line (Y chromosome)', r.y) : '<div class="card muted">No Y chromosome — the paternal line can be traced through a father or brother.</div>');
};

RENDER.ancestry = (r) => {
  const comps = asList(r.components).filter(c => c.proportion > 0.005).sort((a, b) => b.proportion - a.proportion);
  const bar = `<div class="bar" style="height:30px">${comps.map((c, i) => `<span title="${esc(c.cluster)} ${pct(c.proportion)}" style="width:${pct(c.proportion, 2)};background:${colour(i)}"></span>`).join('')}</div>
    <div class="legend">${comps.map((c, i) => `<span><i style="background:${colour(i)}"></i>${esc(c.cluster)} <b>${pct(c.proportion)}</b>${c.ci_low != null ? ` <small class="muted">(${pct(c.ci_low)}–${pct(c.ci_high)})</small>` : ''}</span>`).join('')}</div>`;
  const close = asList(r.closest).slice(0, 8).map(c => `<li>${esc(c.population)} <small class="muted">${esc(c.cluster || '')}${c.n ? ` · ${c.n} reference people` : ''}</small></li>`).join('');
  return `<div class="card"><h3>Genetic ancestry estimate</h3>${bar}<p class="muted" style="margin-top:10px">Estimates show which present-day reference groups your DNA most resembles, not nationality or identity. Ranges are 90% confidence intervals.</p></div>
    ${close ? `<div class="card"><h3>Most similar reference populations</h3><ol>${close}</ol></div>` : ''}
    ${r.pca ? pcaPlot(r.pca) : ''}
    ${r.panel ? `<p class="footnote">Reference: ${esc(r.panel.name || '')} ${esc(r.panel.version || '')} (${esc(r.panel.licence || r.panel.license || '')}) · ${esc(r.panel.n_snps || '')} markers</p>` : ''}`;
};

function pcaPlot(p) {
  const ref = asList(p.reference); if (!ref.length || !p.person) return '';
  const xs = ref.map(r => r.x).concat(p.person.x), ys = ref.map(r => r.y).concat(p.person.y);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const W = 640, H = 420, sx = x => 30 + (x - x0) / (x1 - x0 || 1) * (W - 60), sy = y => H - 30 - (y - y0) / (y1 - y0 || 1) * (H - 60);
  const clusters = [...new Set(ref.map(r => r.cluster))];
  const lbl = r => r.population || r.cluster, px = sx(p.person.x), py = sy(p.person.y);
  // labels flip left near the right edge and are nudged off each other where points crowd (dropped only when there
  // is no room: the point keeps its tooltip and legend entry)
  const boxes = [[px - 9, py - 9, px + 9, py + 9]];
  const label = (x, y, text, style = '') => {
    const w = 6.2 * text.length, flip = x + 10 + w > W, x0 = flip ? x - 10 - w : x + 10;
    for (const dy of [0, 12, -12, 24, -24]) {
      const b = [x0, y + dy - 9, x0 + w, y + dy + 3];
      if (boxes.some(o => b[0] < o[2] && o[0] < b[2] && b[1] < o[3] && o[1] < b[3])) continue;
      boxes.push(b);
      return `<text x="${flip ? x - 10 : x + 10}" y="${y + dy + 4}"${flip ? ' text-anchor="end"' : ''}${style}>${esc(text)}</text>`;
    }
    return '';
  };
  let svg = ref.map(r => `<circle cx="${sx(r.x)}" cy="${sy(r.y)}" r="${ref.length <= 30 ? 6 : 4}" fill="${colour(clusters.indexOf(r.cluster))}" fill-opacity=".8"><title>${esc(lbl(r))}</title></circle>`).join('');
  svg += `<circle cx="${px}" cy="${py}" r="8" fill="none" stroke="var(--text)" stroke-width="2.5"/>` + label(px, py - 12, 'You', ' style="fill:var(--text);font-weight:700"');
  svg += ref.filter((r, i) => ref.length <= 30 || i % Math.max(1, Math.floor(ref.length / 25)) === 0).map(r => label(sx(r.x), sy(r.y), lbl(r))).join('');
  return `<div class="card"><h3>Where you sit among reference populations</h3><div class="svgwrap"><svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Your position among the reference populations on the first two principal components">${svg}</svg></div>
    <div class="legend">${clusters.map((c, i) => `<span><i style="background:${colour(i)}"></i>${esc(c)}</span>`).join('')}</div></div>`;
}

RENDER.prs = (r) => asList(r.scores).map(s => {
  const grp = s.group || 'mid', z = grp === 'nfe' ? s.z_nfe : s.z_mid, p = grp === 'nfe' ? s.pct_nfe : s.pct_mid;
  const W = 560, H = 120, x = v => 20 + ((Math.max(-3.5, Math.min(3.5, v)) + 3.5) / 7) * (W - 40);
  let path = '';
  for (let v = -3.5; v <= 3.5; v += 0.1) path += `${path ? 'L' : 'M'}${x(v).toFixed(1)},${(95 - 80 * Math.exp(-v * v / 2)).toFixed(1)}`;
  const svg = `<path d="${path}" fill="none" stroke="var(--faint)" stroke-width="1.5"/><line x1="20" y1="95" x2="${W - 20}" y2="95" stroke="var(--border)"/>
    ${z != null ? `<line x1="${x(z)}" y1="10" x2="${x(z)}" y2="95" stroke="var(--c2)" stroke-width="2.5"/><text x="${x(z)}" y="112" text-anchor="${x(z) > W - 90 ? 'end' : x(z) < 90 ? 'start' : 'middle'}" style="fill:var(--text)">${pctile(p)}</text>` : ''}`;
  const br = s.baseline_risk, risk = s.risk;  // pct_* are already 0-100; baseline_risk values are fractions
  const base = !br ? '' : typeof br !== 'object' ? br : [['male', 'men'], ['female', 'women']].filter(([k]) => typeof br[k] === 'number')
    .map(([k, w]) => `${w} ${pct(br[k])}`).join(', ') + (br.horizon ? ` (${br.horizon})` : '');
  if (apoeTrait(s.trait) && !consented('apoe')) return `<div class="card"><h3>${esc(s.trait)}</h3>${gate('apoe', () => '', true)}</div>`;
  if (s.applicable === false) return `<div class="card"><h3>${esc(s.trait)} <small class="muted">${esc(s.id)}</small> ${badge('not applicable')}</h3><p class="muted">${esc(s.interpretation || 'This score was developed for the other sex.')}</p></div>`;
  if (s.assessed === false || z == null) return `<div class="card"><h3>${esc(s.trait)} <small class="muted">${esc(s.id)}</small> ${badge('not assessed')}</h3><p class="muted">${esc(s.interpretation || 'Too few of this score’s variants could be read confidently.')}</p></div>`;
  return `<div class="card"><h3>${esc(s.trait)} <small class="muted">${esc(s.id)}</small> ${s.band ? badge(s.band, /higher|high|top/i.test(s.band) ? 'warn' : '') : s.applicable === false ? badge('not applicable') : ''}</h3>
    <div class="svgwrap"><svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Score position in the reference distribution: ${esc(pctile(p))}">${svg}</svg></div>
    <p>${esc(s.interpretation || '')}</p>
    ${risk && risk.risk_pct != null ? iconArray(risk.risk_pct / 100, `people with a score like this develop it${risk.horizon ? ` (${risk.horizon})` : ''}; typical: ${Math.round(risk.baseline_pct)} in 100`, 'var(--c2)') : ''}
    <p class="muted">Compared with ${grp === 'nfe' ? 'European' : 'Middle Eastern'} reference genomes. Variants read: ${pct(s.coverage)} of the score's weight.${base ? ` Typical risk: ${esc(base)}.` : ''}</p>
    <details><summary>Caveats</summary><ul>${asList(s.caveats).map(c => `<li class="muted">${esc(c)}</li>`).join('')}</ul><p class="muted">${esc(s.citation || '')} · Licence: ${esc(s.licence || s.license || '')}</p></details></div>`;
}).join('') || '<div class="empty">No scores computed.</div>';

RENDER.roh = (r) => {
  const segs = asList(r.segments);
  const W = 760, rowH = 18, left = 34, x = mb => left + (mb / 250) * (W - left - 10);
  const len = { 1: 248.9, 2: 242.2, 3: 198.3, 4: 190.2, 5: 181.5, 6: 170.8, 7: 159.3, 8: 145.1, 9: 138.4, 10: 133.8, 11: 135.1, 12: 133.3, 13: 114.4, 14: 107.0, 15: 102.0, 16: 90.3, 17: 83.3, 18: 80.4, 19: 58.6, 20: 64.4, 21: 46.7, 22: 50.8 };
  let svg = '';
  for (let i = 1; i <= 22; i++) {
    const y = 6 + (i - 1) * rowH;
    svg += `<text x="${left - 6}" y="${y + 10}" text-anchor="end">${i}</text><rect x="${x(0)}" y="${y}" width="${x(len[i]) - x(0)}" height="${rowH - 6}" rx="3" fill="var(--surface-2)"/>`;
    for (const s of segs.filter(s => String(s.chrom) === String(i))) svg += `<rect x="${x(s.start / 1e6)}" y="${y}" width="${Math.max(1.5, x(s.end / 1e6) - x(s.start / 1e6))}" height="${rowH - 6}" fill="var(--c3)"><title>${(s.start / 1e6).toFixed(1)}–${(s.end / 1e6).toFixed(1)} Mb</title></rect>`;
  }
  return `<div class="card"><h3>Runs of homozygosity ${r.froh != null ? badge(`F = ${(+r.froh).toFixed(4)}`, 'info') : ''}</h3>
    <p>${esc(r.band_text || r.interpretation || r.band || '')}</p>
    <div class="svgwrap"><svg viewBox="0 0 ${W} ${22 * rowH + 8}" width="100%" role="img" aria-label="Runs of homozygosity">${svg}</svg></div>
    <p class="muted">Highlighted stretches are long regions where both chromosome copies are identical, inherited from a shared ancestor on both sides. Everyone has some; long ones are more common when parents share ancestry, which is usual in many communities.</p></div>`;
};

// ------------------------------------------------------------------ family

async function familyPage() {
  let f;
  try { f = await api('/family'); } catch (e) { return `<h1>Family</h1><div class="empty">${esc(e.message)}</div>`; }
  return `<h1>Family</h1><p class="lead">How the people in Mendel are related — measured directly from their DNA.</p>` + gate('family', () => renderFamily(f));
}

function renderFamily(f) {
  const name = id => f.genomes.find(g => g.id === id)?.name || id;
  const ids = f.genomes.map(g => g.id);
  const pair = (a, b) => f.pairs.find(p => (p.a === a && p.b === b) || (p.a === b && p.b === a));
  const kind = rel => rel === 'parent-child' || rel === 'full siblings' ? 'good' : rel === 'unrelated' ? '' : 'info';
  const matrix = `<div class="scroll"><table><thead><tr><th></th>${ids.map(i => `<th>${esc(name(i))}</th>`).join('')}</tr></thead><tbody>
    ${ids.map(a => `<tr><th>${esc(name(a))}</th>${ids.map(b => {
      if (a === b) return '<td class="muted">—</td>';
      const p = pair(a, b);
      return `<td>${badge(p.relationship, kind(p.relationship))}<span class="adv"><br><small class="mono">φ=${p.kinship} · IBS0=${p.ibs0}</small></span></td>`;
    }).join('')}</tr>`).join('')}</tbody></table></div>`;
  const trios = (f.trios || []).map(t => `<li><b>${esc(name(t.child))}</b> is the child of <b>${esc(name(t.father))}</b> and <b>${esc(name(t.mother))}</b>
    — ${pct(1 - t.error_rate, 1)} of ${t.sites.toLocaleString()} genotypes fit Mendel's laws <small class="muted">(the rest are sequencing errors, mostly in hard-to-read regions)</small></li>`).join('');
  const sibs = (f.siblings || []).map(s => siblingMap(s, name)).join('');
  return `<div class="card"><h3>Who is related to whom</h3>${matrix}
      <p class="muted" style="margin-top:8px">Parent–child pairs share exactly half their DNA and never have opposite homozygous genotypes; full siblings share about half on average.</p></div>
    ${trios ? `<div class="card"><h3>Parents and children</h3><ul>${trios}</ul></div>` : ''}${sibs}`;
}

function siblingMap(s, name) {
  const W = 760, rowH = 26, left = 34;
  const chroms = [...Array(22).keys()].map(i => String(i + 1));
  const len = { 1: 248.9, 2: 242.2, 3: 198.3, 4: 190.2, 5: 181.5, 6: 170.8, 7: 159.3, 8: 145.1, 9: 138.4, 10: 133.8, 11: 135.1, 12: 133.3, 13: 114.4, 14: 107.0, 15: 102.0, 16: 90.3, 17: 83.3, 18: 80.4, 19: 58.6, 20: 64.4, 21: 46.7, 22: 50.8 };
  const x = mb => left + (mb / 250) * (W - left - 10);
  let svg = '';
  chroms.forEach((c, i) => {
    const y = 8 + i * rowH;
    svg += `<text x="${left - 6}" y="${y + 13}" text-anchor="end">${c}</text>`;
    svg += `<rect x="${x(0)}" y="${y}" width="${x(len[c]) - x(0)}" height="${rowH - 8}" rx="4" fill="var(--surface-2)"/>`;
    for (const [side, dy] of [['paternal', 0], ['maternal', (rowH - 8) / 2]]) {
      for (const seg of (s[side]?.segments || []).filter(g => g.chrom === c)) {
        svg += `<rect x="${x(seg.start / 1e6)}" y="${y + dy}" width="${Math.max(1, x(seg.end / 1e6) - x(seg.start / 1e6))}" height="${(rowH - 8) / 2}" fill="${seg.shared ? (side === 'paternal' ? 'var(--c3)' : 'var(--c2)') : 'transparent'}"><title>${side} copy ${seg.shared ? 'shared' : 'different'}: ${(seg.start / 1e6).toFixed(1)}–${(seg.end / 1e6).toFixed(1)} Mb</title></rect>`;
      }
    }
  });
  return `<div class="card"><h3>What ${esc(name(s.a))} and ${esc(name(s.b))} inherited in common</h3>
    <p class="muted">Each bar is a chromosome. The top half shows where both siblings received the <b>same copy from their father</b> (${esc(name(s.father))}), the bottom half the same copy from their mother (${esc(name(s.mother))}). Gaps are places they received different copies.</p>
    <div class="svgwrap"><svg viewBox="0 0 ${W} ${22 * rowH + 10}" width="100%" role="img" aria-label="Sibling inheritance map">${svg}</svg></div>
    <div class="legend"><span><i style="background:var(--c3)"></i>same copy from father — ${pct(s.paternal?.shared_fraction)}</span><span><i style="background:var(--c2)"></i>same copy from mother — ${pct(s.maternal?.shared_fraction)}</span></div>
    <p class="muted" style="margin-top:8px">Siblings share about 50% from each parent on average. Each change along a bar marks a crossover in one of the two children's eggs or sperm — here ${s.paternal?.switches} on the paternal side and ${s.maternal?.switches} on the maternal side.</p></div>`;
}

// ------------------------------------------------------------------ couple planner

async function couplePage(qs) {
  await refreshGenomes();
  const p = new URLSearchParams(qs || '');
  const ready = state.genomes.filter(g => g.status === 'ready');
  const males = ready.filter(g => g.sex?.call === 'male'), females = ready.filter(g => g.sex?.call === 'female');
  let kin = {};
  try { (await api('/family')).pairs.forEach(x => { kin[[x.a, x.b].sort().join()] = x.kinship; }); } catch {}
  const related = (x, y) => (kin[[x, y].sort().join()] ?? 0) > 0.177;  // first-degree relatives
  const pair = males.flatMap(m => females.map(f => [m.id, f.id])).find(([m, f]) => !related(m, f)) || [males[0]?.id, females[0]?.id];
  const a = p.get('a') || pair[0], b = p.get('b') || pair[1];
  const sel = (id, list, val) => `<select id="${id}">${list.map(g => `<option value="${esc(g.id)}" ${g.id === val ? 'selected' : ''}>${esc(g.name)}</option>`).join('')}</select>`;
  after(() => {
    const go = $('#cp-go');
    if (go) go.onclick = () => { location.hash = `#/couple?a=${$('#cp-a').value}&b=${$('#cp-b').value}&run=1`; };
  });
  let res = '';
  if (p.get('run') && consented('couple')) {
    try {
      const [c, st, sim] = await Promise.all([api(`/couple?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`),
        api('/ai/status').catch(() => null), api('/couple/simulator').catch(() => null)]);
      state.aiStatus = st || state.aiStatus;
      state.sim = sim;
      res = renderCouple(c);
    } catch (e) { res = `<div class="callout bad">${esc(e.message)}</div>`; }
  }
  return `<h1>Couple planner</h1>
    <p class="lead">What could a child of these two people inherit? Mendel combines both genomes gene by gene and works out the
    Mendelian chances for the variants that could be detected — single-gene conditions, traits, lineages and the spread of
    polygenic tendencies among their possible children.</p>
    ${gate('couple', () => `<div class="card"><div class="row"><label for="cp-a">Father</label>${sel('cp-a', males, a)}<label for="cp-b">Mother</label>${sel('cp-b', females, b)}
      <button class="btn" id="cp-go">Compare</button></div>
      <p class="muted" style="margin-top:8px">The first comparison takes up to a minute.</p></div>${res}`)}`;
}

function renderCouple(c) {
  const [f, m] = c.partners;
  const cond = (c.conditions || []).map(r => {
    const kind = r.pattern === 'both carriers' || r.pattern === 'dominant' ? 'bad' : r.pattern === 'x-linked' ? 'warn' : r.pattern === 'consanguinity' ? 'warn' : 'info';
    const risk = r.pattern === 'x-linked' ? `sons ${oneIn(r.affected_children?.sons)} · daughters carriers ${oneIn(r.carriers_children?.daughters)}`
      : r.risk ? `${r.risk_kind ? r.risk_kind + ' ' : ''}${oneIn(r.risk)}` : 'reduced, but not zero';
    const title = r.gene ? (r.condition || r.gene) : r.pattern === 'shared ancestry' ? 'Shared ancestry' : 'Related partners';
    return `<div class="card finding ${kind}"><h3>${esc(title)} ${r.gene ? `<small class="muted">${esc(r.gene)}</small> ${badge(r.pattern, kind)}` : ''}</h3>
      ${r.gene ? `<p><b>Chance for each pregnancy:</b> ${risk}</p>` : ''}
      ${r.pattern === 'x-linked' && r.affected_children?.sons ? iconArray(r.affected_children.sons, 'sons affected') : r.risk >= 0.01 ? iconArray(r.risk, r.risk_kind === 'roughly' ? 'pregnancies affected (a rough estimate)' : 'pregnancies affected') : ''}
      <p class="muted">${esc(r.basis)}</p>
      ${r.confidence ? `<small class="muted">${esc(r.confidence)}</small>` : ''}${r.kinship != null ? `<small class="adv muted">Kinship ${esc(r.kinship)}</small>` : ''}</div>`;
  }).join('') || '<div class="card callout good">Neither partner carries a detectable variant in the same recessive gene, and no dominant or X-linked findings were seen — among genes that could be assessed.</div>';
  const traits = (c.traits || []).map(t => `<div class="card"><h3>${esc(t.label)}</h3>${dist(t.outcomes)}</div>`).join('');
  const scores = (c.scores || []).length ? gate('prs', () => tendencySection(c), true) : '';
  // the check against the couple's real children reveals parentage, so it needs the family-comparison consent; no gate
  // here, as a gate shown only for some couples would itself tell that their children were found
  const val = !consented('family') ? `<p class="footnote">When a couple's children are also in Mendel, the model is checked against them once you agree to family comparisons on the <a href="#/family">Family</a> page.</p>`
    : c.validation ? validationCard(c.validation) : '';
  const lin = c.lineages || {};
  return `<div class="callout">${esc(c.summary)}</div>${c.background ? `<div class="callout warn">${esc(c.background)}</div>` : ''}
    <p>${askLink([f.id, m.id], `What should ${f.name} and ${m.name} know about what their children could inherit?`, 'Ask AI about this couple')}</p>
    <h2>Single-gene conditions</h2>${cond}
    ${lin.maternal || lin.paternal ? `<h2>Lineages</h2><div class="card">${lin.maternal ? `<p>Every child inherits the mother's mitochondrial lineage: <b>${esc(lin.maternal)}</b>.</p>` : ''}${lin.paternal ? `<p>Sons inherit the father's Y-chromosome lineage: <b>${esc(lin.paternal)}</b>.</p>` : ''}</div>` : ''}
    ${traits ? `<h2>Traits a child might have</h2><p class="muted">Mendelian chances for one child, from every combination of the variants the two parents can pass on.</p><div class="grid">${traits}</div>` : ''}
    ${simBox(c)}
    ${scores ? `<h2>Polygenic tendencies</h2><p class="muted">These spreads describe all the children these two people could have and cannot predict any one child. They must not be used to choose between embryos: ACMG (2024) and ESHG (2022) advise against polygenic embryo screening.</p>${scores}` : ''}${val}
    ${limitations(c)}`;
}

function dist(outcomes) {
  const e = Object.entries(outcomes || {});
  return e.map(([k, v], i) => `<div style="margin:6px 0"><div class="row" style="justify-content:space-between"><span>${esc(k)}</span><b>${pct(v)}</b></div>
    <div class="bar"><span style="width:${pct(v)};background:var(--c${(i % 10) + 1})"></span></div></div>`).join('');
}

// ------------------------------------------------------------------ couple planner: polygenic tendencies
// The viewer chooses the traits (search, or Ask AI in the floating panel); the list is kept per couple in this browser.
// Each card says in plain words where the couple's possible children would fall, with an interactive chart.

state.plan = { turns: [], running: null, key: null, open: false };
// standard normal CDF (Abramowitz & Stegun 7.1.26, error < 1.5e-7) and its inverse (bisection)
const Phi = z => { const t = 1 / (1 + 0.3275911 * Math.abs(z) / Math.SQRT2), y = 1 - t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429)))) * Math.exp(-z * z / 2); return z >= 0 ? (1 + y) / 2 : (1 - y) / 2; };
const PhiInv = p => { let lo = -8, hi = 8; for (let i = 0; i < 60; i++) { const mid = (lo + hi) / 2; if (Phi(mid) < p) lo = mid; else hi = mid; } return (lo + hi) / 2; };
const pctOf = z => ord(Math.min(99, Math.max(1, Math.round(100 * Phi(z)))));
const num = x => x < 10 ? x.toFixed(1).replace(/\.0$/, '') : String(Math.round(x));
// a share given in percent, in words with a fixed denominator where it can be ("about 11 in 100", "about 1 in 380")
const share = x => x >= 99.5 ? 'more than 99 in 100' : x >= 1 ? `about ${num(x)} in 100` : x < 0.01 ? 'fewer than 1 in 10,000'
  : `about 1 in ${(+(100 / x).toPrecision(2)).toLocaleString()}`;
const cap = t => t[0].toUpperCase() + t.slice(1);
const REF = { mid: 'people of Middle Eastern ancestry', nfe: 'people of European ancestry', study: 'the people in the study it comes from' };
const tendKey = () => `tendencies:${state.tend.key}`;
const coupleUnlocked = () => ['health', 'apoe'].filter(consented);
const zOf = s => [s.mean ?? s.child_z.p50, s.sd ?? (s.child_z.p95 - s.child_z.p5) / 3.29];
const whoOf = s => s.applies_to === 'female' ? 'daughters' : s.applies_to === 'male' ? 'sons' : 'children';
function chosen() {
  try { const x = JSON.parse(store.get(tendKey())); if (Array.isArray(x)) return x; } catch {}
  return (state.tend.c.scores || []).map(s => ({ id: s.id, label: s.trait }));  // the standard list
}
const saveChosen = list => store.set(tendKey(), JSON.stringify(list));
const TEND_HELP = `<div class="t-help-body">
  <p><b>Polygenic</b> means “many genes”. Height, migraine, type 2 diabetes and most other common traits are shaped by thousands of small genetic differences, together with lifestyle, environment and chance. A <b>polygenic score</b> adds up the small differences a person carries into one number.</p>
  <p><b>Why a range, not one answer?</b> Every child receives a random half of each parent's DNA, so brothers and sisters get different mixes. Mendel works out exactly how all the possible mixes spread out. On each chart the <b class="t-c1">coloured curve</b> is all the children these two people could have, and the <b>dashed curve</b> is everyone in the comparison group.</p>
  <p><b>Percentiles.</b> The 70th percentile means a higher score than 70 out of 100 people in the comparison group; the 50th is the middle. Children usually land near the average of their two parents, spread out on both sides of it.</p>
  <p><b>A tendency, not a forecast.</b> These scores capture only part of what genes do, and genes are only part of the story: most children in the top 10% for a condition never develop it, and many in the bottom half do. A measured value (such as a cholesterol test), family history and lifestyle usually say more.</p>
  <p><b>Try it:</b> drag the slider under a chart to move the orange line, and see how many of their children would land in the top 1%, 10% or 25%, compared with everyone else.</p></div>`;

function tendencySection(c) {
  const [f, m] = c.partners, key = `${f.id}+${m.id}`;
  if (state.plan.key !== key) { state.plan.running?.abort(); state.plan = { turns: [], running: null, key, open: false }; }
  state.tend = { key, c, rows: Object.fromEntries((c.scores || []).map(s => [s.id, s])), top: {} };
  after(wireTendencies);
  return `<details class="card t-help" id="t-help" ${store.get('tend:help') === 'closed' ? '' : 'open'}><summary>New to this? How to read polygenic tendencies</summary>${TEND_HELP}</details>
    <div class="card tpick"><label class="k" for="tp-q">Add a trait or condition</label>
      <input id="tp-q" type="search" autocomplete="off" spellcheck="false" aria-controls="tp-results" aria-describedby="tp-tip"
        placeholder="Search, e.g. migraine, asthma, height, acne, or a gene such as FTO">
      <div id="tp-results" class="tp-results"></div>
      <p class="muted small" id="tp-tip">Or press <b>✦ Ask AI</b> (bottom right) to have the AI research which traits fit a question and add them here.</p></div>
    <div id="tendencies">${chosen().map(tendencyCard).join('')}</div>
    <p class="footnote"><a href="#" id="tp-reset">Show the standard list again</a></p>
    ${plannerPanel(c)}`;
}

function tendencyCard(e) {
  const s = state.tend.rows[e.id], title = s?.trait || e.label || e.id, need = s?.locked || e.needs;
  const head = (extra = '') => `<div class="t-head"><h3>${esc(title)} ${extra}</h3><button type="button" class="t-x" data-t-remove="${esc(e.id)}" aria-label="Remove ${esc(title)}" title="Remove from this page">×</button></div>`;
  const wrap = (body, more = '') => `<div class="card tendency" data-tid="${esc(e.id)}"${more}>${body}</div>`;
  if (need && (s?.locked || !consented(need))) return wrap(head() + gate(need, () => '', true));
  if (!s) return wrap(head() + '<p class="muted"><span class="spin"></span> Working out the spread among their possible children…</p>', ' data-pending="1"');
  if (s.error) return wrap(head() + `<p class="muted">${esc(s.error)}</p>`);
  const [zm, zs] = zOf(s), who = whoOf(s), top = state.tend.top[e.id] || 10, r = s.child_risk, [f, m] = state.tend.c.partners;
  const a = Math.abs(zm), level = a < 0.2 ? 'about average' : `${a < 0.5 ? 'slightly ' : a >= 1 ? 'well ' : ''}${zm > 0 ? 'above' : 'below'} average`;
  const ref = REF[s.reference] || 'the comparison group', sid = `t-r-${e.id.replace(/\W/g, '_')}`;
  const shown = [f, m].every(p => store.get(`consent:${p.id}:prs`) === '1');
  const bad = asList(e.unverified);
  return wrap(head(`${s.kind === 'gwas' ? badge('built from a GWAS study', 'info') : badge('curated polygenic score', 'good')}${e.by === 'ai' ? ' ' + badge('✦ added by AI', 'info') : ''}${who !== 'children' ? ' ' + badge(`${who} only`) : ''}`) + `
    <p class="t-lead">Their ${who === 'children' ? 'children’s' : who + '’'} genetic tendency would most likely be <b>${level}</b> compared with ${esc(ref)}.</p>
    <p>Half of their possible ${who} would fall between the <b>${pctOf(zm - 0.674 * zs)}</b> and <b>${pctOf(zm + 0.674 * zs)}</b> percentile, and 9 in 10 between the ${pctOf(zm - 1.645 * zs)} and ${pctOf(zm + 1.645 * zs)}.</p>
    <div class="t-chart">${tendencyChart(s, zm, zs, top)}</div>
    <div class="t-slider"><label for="${sid}">Chance of being in the top <output>${top}</output>%</label><input id="${sid}" type="range" min="50" max="99" step="1" value="${100 - top}" data-t="${esc(e.id)}" aria-valuetext="top ${top}%"></div>
    <p class="t-answer" aria-live="polite">${tendencyAnswer(s, zm, zs, top)}</p>
    ${r ? `<p><b>What it could mean for health:</b> on average <b>${share(r.average_pct)}</b> of their ${who} would develop ${esc(r.outcome)}${r.horizon ? ` (${esc(r.horizon)})` : ''}, compared with ${share(r.baseline_pct)} ${who === 'children' ? 'people' : who === 'daughters' ? 'women' : 'men'} in general. For the ${who} at the low and high ends of the range it would be about ${num(r.range_pct[0])} and ${num(r.range_pct[1])} in 100.</p>
      ${iconArray(r.average_pct / 100, `of their ${who} on average`, 'var(--c2)')}` : ''}
    ${e.why ? `<div class="t-ai"><b>✦ Why the AI added this</b><div class="answer">${md(e.why)}</div>${bad.length ? `<p class="small">Not retrieved while researching, so check before relying on ${bad.length === 1 ? 'it' : 'them'}: ${bad.map(u => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(clip(u, 60))}</a>`).join(', ')}</p>` : ''}</div>` : ''}
    <details><summary>What this score measures</summary><p>${esc(s.about || '')}</p>
      <p class="muted">Most of the differences between people in ${esc(title)} come from things this score cannot see: other genes, rare variants, environment and chance. Treat it as one small piece of the picture.</p></details>
    <details><summary>Where these numbers come from</summary>
      <p>${s.source?.url ? `<a href="${esc(s.source.url)}" target="_blank" rel="noopener">${esc(s.source.name)}</a>` : esc(s.source?.name || s.id)} ${s.evidence ? evidence(s.evidence) : ''}</p>
      <p class="muted">${(s.sites || 0).toLocaleString()} variants were read confidently in both genomes${s.coverage != null ? ` (${pct(s.coverage)} of the score's variation)` : ''}. Compared with ${esc(ref)}.
        ${shown ? '' : `Each parent's own position appears on the chart once their own polygenic scores have been opened on their Polygenic scores page.`}</p>
      ${asList(s.caveats).length ? `<ul>${asList(s.caveats).map(x => `<li class="muted">${esc(x)}</li>`).join('')}</ul>` : ''}
      <p class="muted adv">Children's z against the reference: mean ${zm.toFixed(2)}, SD ${zs.toFixed(2)}; ${esc(s.method || '')}</p></details>`);
}

// the population (dashed) and the couple's possible children (coloured), percentiles on the axis, the children above the
// slider's line shaded, and each parent's own score when both have opened their polygenic scores
function tendencyChart(s, zm, zs, top) {
  const [f, m] = state.tend.c.partners, pz = s.parents_z || {}, who = whoOf(s);
  const parents = [f, m].every(p => store.get(`consent:${p.id}:prs`) === '1' && pz[p.id] != null) ? [[f.name, pz[f.id]], [m.name, pz[m.id]]] : [];
  const W = 480, base = 124, top0 = 16, H = base + 24 + parents.length * 17;
  const x = z => 24 + (Math.max(-3.5, Math.min(3.5, z)) + 3.5) / 7 * (W - 48);
  const pdf = (z, mu, sd) => Math.exp(-0.5 * ((z - mu) / sd) ** 2) / (sd * 2.5066283);
  const peak = 1.04 * Math.max(pdf(0, 0, 1), pdf(zm, zm, zs)), y = d => (base - d / peak * (base - top0)).toFixed(1);
  const curve = (mu, sd, a = -3.5) => { let p = ''; for (let z = a; z < 3.5; z += 0.05) p += `${p ? 'L' : 'M'}${x(z).toFixed(1)},${y(pdf(z, mu, sd))}`; return `${p}L${x(3.5)},${y(pdf(3.5, mu, sd))}`; };
  const zT = PhiInv(1 - top / 100), xT = x(zT).toFixed(1), right = xT > W - 90;
  let svg = `<path d="${curve(zm, zs)}L${x(3.5)},${base}L${x(-3.5)},${base}Z" fill="var(--c1)" fill-opacity=".16" stroke="var(--c1)" stroke-width="2"/>`
    + `<path d="${curve(zm, zs, zT)}L${x(3.5)},${base}L${xT},${base}Z" fill="var(--c1)" fill-opacity=".45"/>`
    + `<path d="${curve(0, 1)}" fill="none" stroke="var(--faint)" stroke-width="1.6" stroke-dasharray="5 4"/>`
    + `<line x1="24" y1="${base}" x2="${W - 24}" y2="${base}" stroke="var(--border)"/>`;
  for (const [p, z] of [[1, -2.326], [10, -1.282], [25, -0.674], [50, 0], [75, 0.674], [90, 1.282], [99, 2.326]])
    svg += `<line x1="${x(z)}" y1="${base}" x2="${x(z)}" y2="${base + 4}" stroke="var(--faint)"/><text x="${x(z)}" y="${base + 16}" text-anchor="middle">${ord(p)}</text>`;
  svg += `<line x1="${xT}" y1="${top0 - 6}" x2="${xT}" y2="${base}" stroke="var(--c2)" stroke-width="2" stroke-dasharray="4 3"/>`
    + `<text x="${right ? xT - 6 : +xT + 6}" y="${top0 + 4}"${right ? ' text-anchor="end"' : ''} style="fill:var(--c2);font-weight:600">top ${top}%</text>`;
  parents.forEach(([name, z], i) => {
    const px = x(z), ly = base + 36 + i * 17, anchor = px < 80 ? 'start' : px > W - 80 ? 'end' : 'middle';
    svg += `<path d="M${px},${base - 1}l-5,-9h10z" fill="var(--c3)"/><text x="${px}" y="${ly}" text-anchor="${anchor}" style="fill:var(--c3);font-weight:600">${esc(name)} (${pctOf(z)})</text>`;
  });
  return `<div class="svgwrap"><svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Their possible ${who} (coloured curve) compared with everyone in the comparison group (dashed curve); the middle child is at the ${pctOf(zm)} percentile">${svg}</svg></div>
    <div class="legend"><span><i class="t-c1bg"></i>their possible ${who}</span><span><i class="dash"></i>everyone in the comparison group</span>${parents.length ? '<span><i class="t-c3bg"></i>each parent’s own score</span>' : ''}</div>`;
}

function tendencyAnswer(s, zm, zs, top) {
  const zT = PhiInv(1 - top / 100), above = 100 * (1 - Phi((zT - zm) / zs)), mdl = s.child_risk?.model;
  return `<b>${cap(share(above))}</b> of their ${whoOf(s)} would be in the top ${top}% of ${esc(REF[s.reference] || 'the comparison group')}, compared with ${top} in 100 of everyone in that group.`
    + (mdl ? ` A ${whoOf(s).replace(/ren$|s$/, '')} right at that line (the ${ord(100 - top)} percentile) would have ${share(100 / (1 + Math.exp(-(mdl.intercept + mdl.log_or_per_sd * zT))))} chance of developing ${esc(s.child_risk.outcome)}${s.child_risk.horizon ? ` (${esc(s.child_risk.horizon)})` : ''}.` : '');
}

const cardEl = id => document.querySelector(`.tendency[data-tid="${CSS.escape(id)}"]`);
function loadPending() {
  const { key, c } = state.tend, [f, m] = c.partners;
  for (const el of document.querySelectorAll('.tendency[data-pending]')) {
    const id = el.dataset.tid;
    el.removeAttribute('data-pending');
    api(`/couple/tendency?a=${encodeURIComponent(f.id)}&b=${encodeURIComponent(m.id)}&trait=${encodeURIComponent(id)}&unlocked=${coupleUnlocked().join(',')}`)
      .catch(e => ({ error: e.message })).then(r => {
        if (state.tend?.key !== key) return;  // the page moved on
        state.tend.rows[id] = r;
        const e = chosen().find(x => x.id === id), card = cardEl(id);
        if (e && card) card.outerHTML = tendencyCard(e);
      });
  }
}
function addTendency(e) {
  const list = chosen();
  if (!list.some(x => x.id === e.id)) { list.push(e); saveChosen(list); $('#tendencies').insertAdjacentHTML('beforeend', tendencyCard(e)); loadPending(); }
  cardEl(e.id)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
}
// a trait the AI added (a 'planner' event): kept with the couple's list, drawn at once when that couple is on screen
function plannerAdd(key, item) {
  let list = [];
  try { list = JSON.parse(store.get(`tendencies:${key}`)) || []; } catch {}
  const i = list.findIndex(x => x.id === item.id), e = { ...list[i], id: item.id, label: item.trait, by: 'ai', why: item.why, unverified: item.unverified };
  if (i >= 0) list[i] = e; else list.push(e);
  store.set(`tendencies:${key}`, JSON.stringify(list));
  if (state.tend?.key !== key || !$('#tendencies')) return;
  state.tend.rows[item.id] = item;
  const card = cardEl(item.id);
  if (card) card.outerHTML = tendencyCard(e); else $('#tendencies').insertAdjacentHTML('beforeend', tendencyCard(e));
  cardEl(item.id)?.classList.add('t-new');
}

function wireTendencies() {
  const q = $('#tp-q'), box = $('#tp-results'), list = $('#tendencies');
  if (!q) return;
  let timer, seq = 0;
  const show = async () => {
    const my = ++seq;
    let r;
    try { r = await api(`/couple/traits?q=${encodeURIComponent(q.value.trim())}`); } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
    if (my !== seq) return;
    const have = new Set(chosen().map(x => x.id));
    box.innerHTML = (r.results.map(h => `<button type="button" class="hit" data-add="${esc(h.id)}" data-label="${esc(h.label)}" data-needs="${esc(h.needs || '')}">
        <b>${esc(h.label)}</b> ${h.kind === 'curated' ? badge('curated score', 'good') : ''} ${h.needs ? badge(h.needs === 'apoe' ? 'needs the APOE opt-in' : 'needs the health opt-in', 'warn') : ''} ${have.has(h.id) ? badge('on the page') : ''}
        <br><small class="muted">${esc(h.note || '')}</small></button>`).join('') || '<p class="muted">No trait with usable genetic data matches. Try another word, or ask the AI.</p>')
      + (r.note ? `<p class="muted small">${esc(r.note)}</p>` : '');
  };
  q.onfocus = () => { if (!box.innerHTML) show(); };
  q.oninput = () => { clearTimeout(timer); timer = setTimeout(show, 250); };
  q.onkeydown = ev => {
    if (ev.key === 'Escape') { q.value = ''; box.innerHTML = ''; }
    if (ev.key === 'Enter') { ev.preventDefault(); box.querySelector('[data-add]')?.click(); }
  };
  box.onclick = ev => {
    const b = ev.target.closest('[data-add]');
    if (!b) return;
    addTendency({ id: b.dataset.add, label: b.dataset.label, ...(b.dataset.needs ? { needs: b.dataset.needs } : {}) });
    q.value = ''; box.innerHTML = '';
  };
  list.onclick = ev => {
    const b = ev.target.closest('[data-t-remove]');
    if (!b) return;
    saveChosen(chosen().filter(x => x.id !== b.dataset.tRemove));
    b.closest('.tendency').remove();
  };
  list.oninput = ev => {  // the slider redraws only its chart and sentence, so dragging keeps going
    const r = ev.target.closest('input[data-t]');
    if (!r) return;
    const s = state.tend.rows[r.dataset.t], card = r.closest('.tendency'), [zm, zs] = zOf(s), top = state.tend.top[r.dataset.t] = 100 - r.value;
    r.setAttribute('aria-valuetext', `top ${top}%`);
    card.querySelector('.t-chart').innerHTML = tendencyChart(s, zm, zs, top);
    card.querySelector('.t-answer').innerHTML = tendencyAnswer(s, zm, zs, top);
    card.querySelector('output').textContent = top;
  };
  $('#tp-reset').onclick = ev => { ev.preventDefault(); store.del(tendKey()); list.innerHTML = chosen().map(tendencyCard).join(''); loadPending(); };
  $('#t-help').ontoggle = () => store.set('tend:help', $('#t-help').open ? 'open' : 'closed');
  loadPending();
}

// the floating Ask AI panel: the AI researches the request and adds tendencies to the page (planner mode, mendel/ai.py)
function plannerPanel(c) {
  const [f, m] = c.partners, st = state.aiStatus, pv = st?.providers?.[st.provider] || {};
  const ex = ['Heart and metabolic health', 'Allergies, asthma and eczema', 'Eye, hair and skin pigmentation', 'Common conditions in Middle Eastern populations'];
  after(wirePlanner);
  return `<button type="button" class="btn fab" id="plan-open" aria-haspopup="dialog" aria-controls="plan">✦ Ask AI</button>
  <aside class="ai-panel" id="plan" role="dialog" aria-labelledby="plan-title" tabindex="-1" hidden>
    <div class="pa-head"><h2 id="plan-title">✦ Ask AI to add traits</h2><button type="button" class="t-x" id="plan-close" aria-label="Close">×</button></div>
    <div class="pa-body">
      <p class="muted small">Say what you would like to know about ${esc(f.name)} and ${esc(m.name)}'s possible children. The AI researches both genomes and the scientific literature, then adds the polygenic tendencies it finds well supported to this page, each with an explanation. Mendel computes every number itself.</p>
      ${!st ? '<div class="callout bad">Ask AI cannot be reached.</div>' : pv.ready ? '' : `<div class="callout warn"><b>Set up an AI provider first.</b> ${esc(pv.problem || '')} <a href="#/ask">Open Ask AI</a> and choose AI settings.</div>`}
      <div id="plan-thread">${state.plan.turns.map((t, i) => renderTurn(t, i, 'plan')).join('')}</div>
      ${st ? `<form id="plan-form" class="ask">
        <label class="k" for="plan-q">What would you like to know?</label>
        <textarea id="plan-q" rows="3" maxlength="4000" placeholder="e.g. Heart and metabolic health, or allergies and asthma"></textarea>
        <div class="pill-tabs">${ex.map(x => `<a href="#" data-plan-ex="${esc(x)}">${esc(x)}</a>`).join('')}</div>
        ${aiOpts('plan')}
        <div class="row"><button class="btn" id="plan-go" ${pv.ready && !state.plan.running ? '' : 'disabled'}>Research and add</button>
          <button type="button" class="btn ghost" id="plan-new" ${state.plan.turns.length && !state.plan.running ? '' : 'hidden'}>New conversation</button></div>
      </form>` : ''}
      <p class="footnote">Only what the AI looks up in ${esc(f.name)}'s and ${esc(m.name)}'s results is sent, to the AI provider you set up; sections you have not unlocked stay withheld. AI explanations can be wrong.</p>
    </div></aside>`;
}

function wirePlanner() {
  const panel = $('#plan'), open = $('#plan-open'), f = $('#plan-form'), box = $('#plan-q');
  const show = (on, focus = true) => {
    panel.hidden = !on; open.hidden = on; state.plan.open = on;
    if (focus) (on ? box || panel : open).focus();
  };
  open.onclick = () => show(true);
  $('#plan-close').onclick = () => show(false);
  panel.onkeydown = e => { if (e.key === 'Escape') show(false); };
  if (state.plan.open) show(true, false);  // stays open when the page is redrawn (e.g. after an opt-in)
  if (!f) return;
  wireOpts('plan');
  panel.querySelectorAll('[data-plan-ex]').forEach(a => a.onclick = e => { e.preventDefault(); box.value = a.dataset.planEx; box.focus(); });
  $('#plan-new').onclick = () => { state.plan.turns = []; $('#plan-thread').innerHTML = ''; $('#plan-new').hidden = true; box.focus(); };
  f.onsubmit = e => { e.preventDefault(); if (!state.plan.running && box.value.trim()) planRun(box.value.trim()); };
  box.onkeydown = e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) f.requestSubmit(); };
}

async function planRun(question) {
  const st = state.aiStatus, { key, c } = state.tend, who = c.partners.map(p => p.id);
  if (!aiAgreed(who, () => planRun(question))) return;  // both partners' agreement, asked in the Access panel
  saveChosen(chosen());  // what the AI adds goes after what the page shows now
  const prev = state.plan.turns.filter(t => t.answer && t.status === 'done' && t.where === aiWhere()).slice(-3);
  const body = {
    question, provider: st.provider, model: $('#plan-model')?.value, depth: $('#plan-form').querySelector('[name=plan-depth]:checked')?.value,
    ...planConsents(who, key), planner: true, shown: chosen().map(x => x.id), history: prev.map(t => ({ q: t.q.slice(0, 2000), a: t.answer.slice(0, 8000) })),
  };
  $('#plan-q').value = '';
  await streamAnswer('plan', { ...newTurn(question, who), key, consents: () => planConsents(who, key) }, body);
}

// ------------------------------------------------------------------ couple planner: the child simulator (off by default)
// Two in-force US patents claim generating "virtual progeny" (docs/RESEARCH.md §5.8), so the simulator stays off until
// the viewer has read this notice and turned it on. The planner's numbers never come from it.
const SIM_NOTICE = `<div class="card consent"><h3 tabindex="-1">Turn on the child simulator?</h3>
  <p>The simulator makes up a few example children of these two people. For each one it picks a random half of each parent’s DNA, cut at random crossover points as in real eggs and sperm, and shows the traits that child’s DNA would give.</p>
  <p><b>Two US patents.</b> US 11,545,235 and US 10,658,068, owned by Ancestry.com DNA LLC, are in force and claim generating “virtual progeny” (simulated children) from two parents’ genomes. Mendel cannot tell you whether running a simulator like this one on your own computer falls under them.</p>
  <p><b>Your decision.</b> Turning the simulator on is your own decision, and this notice is not legal advice. If it matters to you, ask a patent lawyer first.</p>
  <p><b>Nothing is lost by leaving it off.</b> The planner’s exact mode already gives the same probabilities for everything it shows. The simulator only adds examples, and they are not predictions.</p>
  <div class="row"><button class="btn" data-sim="on">I understand — turn it on</button><button class="btn ghost" data-sim="cancel">Cancel</button></div></div>`;
let simSeed = 1, simSeq = 0;

function simBox(c) {
  if (!state.sim) return '';
  state.simFor = c.partners;
  if (state.sim.on) after(() => loadExamples(1));
  return `<div id="sim">${simHtml(state.sim.on ? 'on' : 'off')}</div>`;
}

function simHtml(view) {
  const [f, m] = state.simFor;
  if (view === 'notice') return SIM_NOTICE;
  if (view === 'off') return `<p class="muted small"><b>Child simulator:</b> off. It can show a few simulated example children of these two people. <a href="#" data-sim="notice">Turn it on…</a></p>`;
  const key = (fill, text) => `<span><i style="background:${fill}"></i>${esc(text)}</span>`;
  return `<h2 tabindex="-1">Simulated example children ${badge('examples, not predictions', 'warn')}</h2>
    <p class="muted">Children these two people could have, made up by the simulator. Each received a random half of each parent’s DNA: the chromosomes show which of each parent’s two copies every stretch came from (a change of shade is a crossover), and the list shows the traits that child’s DNA would give. A real child would be another, different draw. The chances above are exact and do not depend on these examples.</p>
    <div class="legend">${key(SHADES.father[0], `${f.name}’s first copy`)}${key(SHADES.father[1], `${f.name}’s second copy`)}${key(SHADES.mother[0], `${m.name}’s first copy`)}${key(SHADES.mother[1], `${m.name}’s second copy`)}${key('var(--faint)', 'Y chromosome (sons)')}</div>
    <div class="grid sim-kids" id="sim-kids"></div>
    <div class="row"><button class="btn ghost" data-sim="more">Show other examples</button></div>
    <p class="footnote">${state.sim.forced ? 'The simulator is on because Mendel was started with MENDEL_SIMULATE=1.' : '<a href="#" data-sim="off">Turn the child simulator off</a>'}</p>`;
}

document.addEventListener('click', async e => {
  const b = e.target.closest('[data-sim]'), box = $('#sim');
  if (!b || !box) return;
  e.preventDefault();
  const v = b.dataset.sim;
  if (v === 'more') return loadExamples(simSeed + 1);
  if (v === 'notice' || v === 'cancel') {
    box.innerHTML = simHtml(v === 'notice' ? 'notice' : 'off');
    return box.querySelector(v === 'notice' ? 'h3' : 'a').focus();
  }
  try { state.sim = await api('/couple/simulator', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on: v === 'on' }) }); }
  catch (err) { return toast(err.message); }
  box.innerHTML = simHtml(state.sim.on ? 'on' : 'off');
  box.querySelector(state.sim.on ? 'h2' : 'a').focus();
  if (state.sim.on) loadExamples(1);
  toast(`Child simulator ${state.sim.on ? 'on' : 'off'}`);
});

async function loadExamples(seed) {
  const list = $('#sim-kids'), [f, m] = state.simFor, my = ++simSeq;
  if (!list) return;
  simSeed = seed;
  list.innerHTML = '<p class="muted"><span class="spin"></span> Simulating example children…</p>';
  let r;
  try { r = await api(`/couple/examples?a=${encodeURIComponent(f.id)}&b=${encodeURIComponent(m.id)}&seed=${seed}`); }
  catch (err) { r = { error: err.message }; }
  if (my !== simSeq) return;  // a newer draw (or another couple) took over
  list.innerHTML = r.error ? `<p class="muted">${esc(r.error)}</p>` : r.children.map(exampleCard).join('');
}

function exampleCard(k, i) {
  const [f, m] = state.simFor, son = k.sex === 'male';
  const crossovers = side => k.chromosomes.reduce((n, c) => n + Math.max(0, (c[side] || []).length - 1), 0);
  const value = t => t.value || (t.probabilities ? Object.entries(t.probabilities).sort((x, y) => y[1] - x[1]).map(([v, p]) => `${v} (${pct(p)})`).join(' or ') : 'not determined');
  return `<div class="card"><h3>Example ${i + 1}: a simulated ${son ? 'son' : 'daughter'}</h3>
    ${karyotype(k, i)}
    <p class="muted small">${crossovers('father')} crossovers in the sperm from ${esc(f.name)}, ${crossovers('mother')} in the egg from ${esc(m.name)}.</p>
    <dl class="kv">${k.traits.map(t => `<dt>${esc(t.label.replace(/\s*\([^)]*\)$/, ''))}</dt><dd>${esc(value(t))}</dd>`).join('')}</dl></div>`;
}

// one simulated child's chromosomes side by side: the copy from the father (left) and the one from the mother (right),
// each stretch shaded by which of that parent's own two copies it came from (a light tint reads in both themes)
const SHADES = { father: ['var(--c3)', 'color-mix(in srgb, var(--c3) 35%, #fff)'], mother: ['var(--c2)', 'color-mix(in srgb, var(--c2) 35%, #fff)'] };
function karyotype(k, i) {
  const [f, m] = state.simFor, H = 110, col = 16, y = bp => 4 + bp / 249e6 * H, mb = bp => (bp / 1e6).toFixed(1);
  let svg = '';
  k.chromosomes.forEach((c, j) => {
    const x = 4 + j * col;
    for (const [st, side, dx, p] of [[c.father, 'father', 0, f], [c.mother, 'mother', 6, m]]) {
      if (!st) { svg += `<rect x="${x + dx}" y="4" width="5" height="${(y(57.2e6) - 4).toFixed(1)}" fill="var(--faint)"><title>Y chromosome from ${esc(f.name)}</title></rect>`; continue; }
      for (const [a, b, copy] of st) svg += `<rect x="${x + dx}" y="${y(a).toFixed(1)}" width="5" height="${(y(b) - y(a)).toFixed(1)}" style="fill:${SHADES[side][copy]}"><title>Chromosome ${c.chrom}, ${mb(a)}–${mb(b)} Mb: ${esc(p.name)}’s ${copy ? 'second' : 'first'} copy</title></rect>`;
      svg += `<rect x="${x + dx}" y="4" width="5" height="${(y(c.length) - 4).toFixed(1)}" fill="none" stroke="${SHADES[side][0]}" stroke-width=".6"/>`;
    }
    svg += `<text x="${x + 5.5}" y="${H + 18}" text-anchor="middle">${c.chrom === 'X' && !c.father ? 'XY' : c.chrom}</text>`;
  });
  return `<div class="svgwrap"><svg viewBox="0 0 ${8 + k.chromosomes.length * col} ${H + 24}" width="100%" role="img" aria-label="Simulated example ${i + 1}: which of each parent’s two copies every stretch of its chromosomes came from">${svg}</svg></div>`;
}

function validationCard(v) {
  const rows = [];
  if (v.sibling_ibd) {
    const x = v.sibling_ibd, ok = Math.abs(x.z) < 2;
    rows.push(`<tr><td>DNA shared by the siblings</td><td>${pct(x.observed, 1)}</td><td>${pct(x.expected, 1)} ± ${pct(x.sd, 1)}</td><td>${badge(ok ? 'consistent' : 'check', ok ? 'good' : 'warn')}</td></tr>`);
  }
  for (const side of ['paternal', 'maternal']) {
    const x = v[`${side}_crossovers`];
    if (!x) continue;
    const ok = x.observed >= x.range90[0] - 2 && x.observed <= x.range90[1] + 2;
    rows.push(`<tr><td>Crossovers in the ${side === 'paternal' ? "father's sperm" : "mother's eggs"} (both children)</td><td>${x.observed}</td><td>${x.expected} (90%: ${x.range90[0]}–${x.range90[1]})</td><td>${badge(ok ? 'consistent' : 'check', ok ? 'good' : 'warn')}</td></tr>`);
  }
  // the children's own polygenic positions stay behind the polygenic-score consent
  const sc = !consented('prs') ? '' : (v.scores || []).map(s => `<tr><td>${esc(s.trait || s.id)}</td><td>${esc(personName(s.child))}</td><td>${pct(s.percentile_among_possible_siblings ?? s.percentile_among_simulated_siblings)}</td></tr>`).join('');
  return `<h2>Checking the model against real children</h2><div class="card">
    <p class="muted">This couple already has children in Mendel, so the model can be tested: do the real siblings look like the children it predicts?</p>
    <div class="scroll"><table><thead><tr><th>Check</th><th>Observed</th><th>Expected</th><th></th></tr></thead><tbody>${rows.join('')}</tbody></table></div>
    ${sc ? `<details><summary>Where each real child falls among all children these parents could have (polygenic scores)</summary>
      <p class="muted">If the model is calibrated these percentiles look like random draws between 0% and 100%.</p>
      <div class="scroll"><table><thead><tr><th>Score</th><th>Child</th><th>Percentile</th></tr></thead><tbody>${sc}</tbody></table></div></details>` : ''}</div>`;
}

// ------------------------------------------------------------------ explorer

async function explorePage(qs) {
  const q = new URLSearchParams(qs || '').get('q') || '';
  after(() => {
    const f = $('#ex-form');
    f.onsubmit = e => { e.preventDefault(); location.hash = `#/explore?q=${encodeURIComponent($('#ex-q').value)}`; };
    $('#ex-q').focus();
  });
  let results = '';
  if (q) {
    try {
      const hits = await api(`/search?q=${encodeURIComponent(q)}`);
      const href = h => h.kind === 'gene' ? `#/gene/${encodeURIComponent(h.key)}?genome=${state.person || ''}`
        : h.kind === 'condition' || h.kind === 'trait' ? `#/condition/${encodeURIComponent(h.key)}?genome=${state.person || ''}`
        : h.kind === 'variant' || h.kind === 'region' ? `#/region/${h.chrom}:${Math.max(1, (h.start || 0) - (h.kind === 'variant' ? 50 : 0))}-${(h.end || h.start || 0) + (h.kind === 'variant' ? 50 : 0)}?genome=${state.person || ''}` : '#/explore';
      results = hits.length ? `<div class="card">${hits.map(h => `<a class="hit" href="${href(h)}">${badge(h.kind)} <b>${esc(h.label)}</b><br><small class="muted">${esc(h.snippet || '')}</small></a>`).join('')}</div>`
        : '<div class="empty">No matches. Try a gene symbol (e.g. CFTR), a condition (e.g. "thalassemia") or an rsID.</div>';
    } catch (e) { results = `<div class="callout bad">${esc(e.message)}</div>`; }
  }
  return `<h1>Genome explorer</h1>
    <p class="lead">Search a condition, gene, trait or variant. You'll see what science links to it and what ${esc(person()?.name || 'this person')}'s genome contains there.</p>
    <form class="search" id="ex-form" role="search"><input type="search" id="ex-q" value="${esc(q)}" placeholder="e.g. breast cancer, CFTR, lactose, rs4988235" aria-label="Search conditions, genes, traits or variants"><button class="btn">Search</button></form>
    <div class="pill-tabs" style="margin-top:12px">${['cystic fibrosis', 'thalassemia', 'familial mediterranean fever', 'breast cancer', 'lactose intolerance', 'hearing loss'].map(s => `<a href="#/explore?q=${encodeURIComponent(s)}"${s === q ? ' class="on"' : ''}>${esc(s)}</a>`).join('')}</div>
    ${results}`;
}

const linkList = links => Object.entries(links || {}).map(([k, u]) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(k)}</a>`).join(' · ');
const gencc = (cls, rank) => cls ? badge(cls, rank != null && rank <= 2 ? 'good' : rank === 3 ? 'info' : rank != null && rank >= 7 ? 'bad' : 'warn') : '';
const personName = gid => (state.genomes.find(x => x.id === gid) || {}).name || 'this genome';

async function genePage(sym, qs) {
  const gid = genomeParam(qs);
  const g = await api(`/gene/${encodeURIComponent(sym)}?genome=${encodeURIComponent(gid)}`);
  const info = g.gene || {};
  // each variant follows its own gene's flag (a neighbouring cancer gene's variants stay behind the health opt-in)
  const mine = asList(g.items).filter(v => !needs(v.sensitive, apoeLocus(v.chrom, v.pos)));
  // a long structural call can cover a sensitive gene; loss-of-heterozygosity calls are runs of homozygosity
  const svs = asList(g.structural).filter(sv => !needs(sv.sensitive, apoeLocus(sv.chrom, sv.start, sv.end)) && (sv.type !== 'LOH' || consented('roh')));
  const hidden = needs(g.sensitive, apoeLocus(info.chrom, info.start, info.end));  // the consent still missing, if any
  const notable = mine.filter(v => v.clinvar?.plp || /missense|stop|frameshift|splice_(donor|acceptor)|inframe|start_lost/.test(v.consequence || ''));
  const conds = asList(g.conditions).map(c => `<li><a href="#/condition/${encodeURIComponent(c.id)}?genome=${encodeURIComponent(gid)}">${esc(c.name)}</a> ${gencc(c.gencc, c.rank)} ${c.moi ? `<small class="muted">${esc(c.moi)}</small>` : ''}</li>`).join('');
  const cc = g.clinvar?.counts || {};
  const cov = g.coverage || {};
  const mineHtml = hidden ? gate(hidden, () => '', true) : `
      <p>${mine.length} variant(s) in or near this gene; <b>${notable.length}</b> change the protein or are classified in ClinVar.</p>
      ${cov.certified_fraction != null ? `<p class="muted">Coding sequence confidently read: ${pct(cov.certified_fraction, 1)}${cov.paralog_fraction > 0.2 ? ` ${badge('duplicated region — limited accuracy', 'warn')}` : ''}</p>` : ''}`;
  return `<h1>${esc(info.symbol || sym)} <small class="muted">${esc(info.name || '')}</small></h1>
    ${gid ? `<p>${askLink(gid, `What does ${info.symbol || sym} do, and does ${personName(gid)}'s DNA show anything notable in it?`, 'Ask AI about this gene')}</p>` : ''}
    <p class="lead">${esc(info.summary || (hidden || needs(g.neighbours_sensitive) ? '' : g.summary) || '')}${info.summary_url ? ` <a href="${esc(info.summary_url)}" target="_blank" rel="noopener">${esc(info.summary_source || 'source')}</a>` : ''}</p>
    ${geneTrack(g, hidden ? [] : mine)}
    <div class="grid">
      <div class="card"><h3>Linked conditions</h3>${conds ? `<ul>${conds}</ul>` : '<p class="muted">No curated gene–condition links.</p>'}
        <p class="muted">Evidence from GenCC curators (Definitive/Strong/Moderate are well established).</p></div>
      <div class="card"><h3>In ${esc(personName(gid))}</h3>${mineHtml}
        <p class="muted">ClinVar lists ${cc.plp ?? 0} pathogenic/likely pathogenic variants in this gene (${cc.plp_2stars ?? 0} with 2+ stars).</p></div></div>
    ${hidden ? '' : `<h2>Variants in ${esc(info.symbol || sym)}</h2>
    <p class="muted">Most variants are common and harmless. Protein-changing and ClinVar-classified variants are listed; the advanced view shows every variant.</p>
    ${variantTable(notable)}<div class="adv"><h2>All variants in the region</h2>${variantTable(mine)}</div>
    ${svs.length ? `<div class="adv"><h2>Structural-variant calls overlapping the gene</h2><pre class="mono">${esc(JSON.stringify(svs, null, 1))}</pre></div>` : ''}`}
    ${asList(g.gwas?.items).length && !needs(g.gwas.sensitive) ? `<h2>Associations from genome-wide studies</h2>${gwasTable(g.gwas.items)}` : ''}
    <div class="adv"><h2>Known ClinVar variants (top)</h2>${variantTable(asList(g.clinvar?.top).map(v => ({ ...v, clinvar: { url: v.url, sig: v.sig, stars: v.stars, conditions: v.conditions }, zygosity: v.carried ? 'carried' : '' })), hidden ? ['locus', 'clinvar'] : ['locus', 'clinvar', 'zygosity'])}</div>
    <p class="footnote">Read more: ${linkList(g.links)}</p>`;
}

function geneTrack(g, vs) {
  const t = g.transcript;
  if (!t || !asList(t.exons).length) return '';
  const start = t.start, end = t.end, W = 900, x = p => 10 + ((p - start) / Math.max(1, end - start)) * (W - 20);
  let svg = `<line x1="10" y1="50" x2="${W - 10}" y2="50" stroke="var(--faint)"/>`;
  for (const [a, b] of t.exons) svg += `<rect x="${x(a)}" y="44" width="${Math.max(1.5, x(b) - x(a))}" height="12" fill="var(--c1)" fill-opacity=".45"/>`;
  for (const [a, b] of asList(t.cds)) svg += `<rect x="${x(a)}" y="40" width="${Math.max(1.5, x(b) - x(a))}" height="20" fill="var(--c1)"/>`;
  for (const v of vs.filter(v => v.pos >= start && v.pos <= end)) {
    const plp = v.clinvar?.plp, coding = /missense|stop|frameshift|splice_(donor|acceptor)|inframe|start_lost/.test(v.consequence || '');
    const col = plp ? 'var(--bad)' : coding ? 'var(--c2)' : 'var(--faint)';
    // other variants are drawn for the Advanced view only (by CSS, so toggling it needs no re-render)
    svg += `<g${plp || coding ? '' : ' class="adv"'}><line x1="${x(v.pos)}" y1="38" x2="${x(v.pos)}" y2="${plp ? 8 : 18}" stroke="${col}"/><circle cx="${x(v.pos)}" cy="${plp ? 8 : 18}" r="4" fill="${col}"><title>${esc(v.hgvs_p || v.consequence)} ${esc(v.chrom)}:${v.pos} ${esc(v.ref)}>${esc(v.alt)} (${esc(v.zygosity)})</title></circle></g>`;
  }
  return `<div class="card"><div class="svgwrap"><svg viewBox="0 0 ${W} 72" width="100%" role="img" aria-label="Gene structure with variants">${svg}
    <text x="10" y="70">${esc(g.gene?.chrom || '')}:${(start / 1e6).toFixed(3)} Mb</text><text x="${W - 10}" y="70" text-anchor="end">${(end / 1e6).toFixed(3)} Mb · ${t.strand === '-' ? '← reverse strand' : 'forward strand →'}</text></svg></div>
    <div class="legend"><span><i style="background:var(--c1)"></i>exons (coding part taller) — ${esc(t.id || '')}</span><span><i style="background:var(--c2)"></i>protein-changing variant</span><span><i style="background:var(--bad)"></i>ClinVar pathogenic/likely pathogenic</span></div></div>`;
}

function gwasTable(rows) {
  // copies at the APOE locus (e.g. rs429358/rs7412 under any lipid trait) or for dementia traits need the APOE opt-in
  const masked = r => needs(false, apoeLocus(r.chrom, r.pos) || apoeTrait(r.trait || r.efo_label));
  return `<div class="scroll"><table><thead><tr><th>Trait</th><th>Variant</th><th>Risk allele</th><th>Your copies</th><th>Effect</th><th>p-value</th><th>Study</th></tr></thead><tbody>
    ${asList(rows).slice(0, 200).map(r => `<tr><td>${esc(r.trait || r.efo_label)}</td><td class="mono">${r.litvar ? `<a href="${esc(r.litvar)}" target="_blank" rel="noopener">${esc(r.rsid)}</a>` : esc(r.rsid)}</td><td class="mono">${esc(r.risk_allele)}</td>
      <td>${masked(r) ? '<small class="muted">hidden (APOE opt-in)</small>' : `${r.risk_count ?? '—'}${r.note ? ` <small class="muted">${esc(r.note)}</small>` : ''}`}</td><td>${esc(r.or_beta ?? '')}</td><td>${esc(r.p_value ?? '')}</td>
      <td>${r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">${esc((r.author || 'study') + (r.year ? ' ' + r.year : ''))}</a>` : ''}</td></tr>`).join('')}</tbody></table></div>
    <p class="muted">Each association is a small statistical effect found in large studies; one variant rarely matters much on its own.</p>`;
}

async function conditionPage(cid, qs) {
  const gid = genomeParam(qs);
  const c = await api(`/condition/${encodeURIComponent(cid)}?genome=${encodeURIComponent(gid)}`);
  const info = c.condition || {};
  const hidden = needs(info.sensitive, apoeTrait(info.name));  // the consent still missing, if any
  // each gene and variant also follows its own flag: a non-sensitive condition can list sensitive genes (e.g. BRCA2).
  // The gate depends only on these public flags, so its presence reveals nothing about the person.
  const lockOf = x => hidden || needs(x.sensitive, x.symbol === 'APOE');
  const lock = hidden || asList(c.genes).map(lockOf).find(Boolean);
  const items = asList(c.items).filter(v => !needs(v.sensitive, apoeLocus(v.chrom, v.pos)));
  const st = { variant_noted: ['variant noted', 'warn'], not_found: ['nothing found', 'good'], partly_assessed: ['partly assessed', 'warn'], not_assessed: ['not assessed', ''], not_scanned: ['not scanned', ''] };
  const genes = asList(c.genes).map(x => `<tr><td><a href="#/gene/${esc(x.symbol)}?genome=${encodeURIComponent(gid)}">${esc(x.symbol)}</a> <small class="muted">${esc(x.name || '')}</small></td>
    <td>${gencc(x.gencc, x.rank) || '<span class="muted">—</span>'}</td><td>${esc(x.moi || '')}</td><td>${lockOf(x) ? '<small class="muted">hidden</small>' : x.status ? badge(...(st[x.status] || [x.status, ''])) : ''}</td></tr>`).join('');
  return `<h1>${esc(info.name || cid)}</h1>
    ${gid ? `<p>${askLink(gid, `Does ${personName(gid)}'s DNA show anything relevant to ${info.name || cid}?`, 'Ask AI about this')}</p>` : ''}
    <p class="lead">${esc(info.summary || (lock ? '' : c.summary) || '')}${info.summary_url ? ` <a href="${esc(info.summary_url)}" target="_blank" rel="noopener">${esc(info.summary_source || 'source')}</a>` : ''}</p>
    ${info.inheritance ? `<p>${asList(info.inheritance).map(i => badge(i, 'info')).join(' ')}</p>` : ''}
    ${asList(info.synonyms).length ? `<p class="muted adv">Also known as: ${esc(asList(info.synonyms).slice(0, 12).join('; '))}</p>` : ''}
    <h2>Genes linked to this condition</h2>
    ${genes ? `<div class="scroll"><table><thead><tr><th>Gene</th><th>Evidence (GenCC)</th><th>Inheritance</th><th>${esc(personName(gid))}</th></tr></thead><tbody>${genes}</tbody></table></div>` : '<p class="muted">No curated genes; see genome-wide associations below.</p>'}
    <h2>What ${esc(personName(gid))} has in these genes</h2>
    ${lock ? gate(lock, () => '', true) + (!hidden && items.length ? variantTable(items) : '') : variantTable(items)}
    ${asList(c.gwas?.items).length && !hidden ? `<h2>Genome-wide association signals</h2>${gwasTable(c.gwas.items)}` : ''}
    <p class="footnote">Read more: ${linkList(c.links)}</p>`;
}

async function regionPage(loc, qs) {
  const gid = genomeParam(qs);
  const m = loc.match(/^(\w+):(\d+)-(\d+)$/);
  if (!m) return '<div class="empty">Use a region like 7:117480000-117670000.</div>';
  const r = await api(`/region?genome=${encodeURIComponent(gid)}&chrom=${m[1]}&start=${m[2]}&end=${m[3]}`);
  // gene sensitivity is not in this response: look it up per gene (public, no genome), treating a window with many
  // genes as sensitive. While anything could be hidden, the variant count (in the summary) is withheld and the gate
  // shown whatever was found, so neither reveals what the person carries.
  const syms = asList(r.genes).map(g => g.symbol);
  const sens = !consented('health') && syms.length > 0 && (syms.length > 8
    || (await Promise.all(syms.map(s => api(`/gene/${encodeURIComponent(s)}`).then(g => g.sensitive, () => true)))).some(Boolean));
  const lock = needs(sens, apoeLocus(m[1], +m[2], +m[3]));
  const items = asList(r.items).filter(v => !needs(v.sensitive, apoeLocus(v.chrom, v.pos)));
  return `<h1>Region ${esc(loc)}</h1>${lock ? '' : `<p class="lead">${esc(r.summary || '')}</p>`}
    <p>${asList(r.genes).map(g => `<a href="#/gene/${esc(g.symbol)}?genome=${encodeURIComponent(gid)}">${esc(g.symbol)}</a>`).join(' · ') || '<span class="muted">No genes here.</span>'}</p>
    ${lock ? gate(lock, () => '', true) + (items.length ? variantTable(items) : '') : variantTable(items)}`;
}

// ------------------------------------------------------------------ Ask AI (bring your own provider)

// Questions answered by an AI the user sets up (their own Claude API key, or any OpenAI-compatible provider). The AI
// looks evidence up through Mendel's tools; only what it looks up is sent, only for people the viewer included (each
// with an AI consent), and sections the viewer has not unlocked stay withheld (enforced by the server, mendel/ai.py).
state.ask = { turns: [], who: null, running: null };
const AI_GATES = ['health', 'apoe', 'prs', 'roh'];
// per provider: agreeing to send someone's results to a model on this computer is not agreeing to a cloud provider
const aiWhere = () => { const st = state.aiStatus || {}, p = st.provider || 'anthropic'; return p === 'openai' ? `${p}@${st.providers?.openai?.base_url || ''}` : p; };
const aiConsent = id => store.get(`consent:${id}:ai:${aiWhere()}`) === '1';
const askLink = (who, q, label = 'Ask AI about this') =>
  `<a class="btn ghost small ask-link" href="#/ask?who=${encodeURIComponent([].concat(who).join(','))}&q=${encodeURIComponent(q)}">✦ ${esc(label)}</a>`;
const ASK_EXAMPLES = ['What do my carrier results mean for having children?', 'Do I have variants linked to lactose intolerance?',
  'Which common medications could my genes affect?', 'Would our children more likely have brown or blue eyes?'];
// the exploratory mode (mendel/ai.py EXPLORE): hypotheses beyond the literature, tested with Mendel's statistics, with charts
const ASK_MODES = {
  evidence: ['Evidence-based', 'Answers come from the genomes and the published literature, with sources.', ASK_EXAMPLES],
  exploratory: ['✦ Exploratory', 'The AI may also propose hypotheses that go beyond the published literature, reasoning from biology, genetics and population genetics, then tests them statistically on the genomes and shows its work in interactive charts. Treat its answers as ideas to investigate, not findings. Thorough or Expert depth gives it room to test.',
    ['What in my DNA could explain a tendency to migraine? Propose and test hypotheses.', 'Is my load of LDL cholesterol risk alleles unusual, and why might it be?',
      'Could my variants point to faster or slower caffeine metabolism? Test the idea.']],
};

// Markdown from model output, escaped first: headings, lists (nested by indentation, numbered on from where they
// start, across blank lines), tables, quotes, code blocks, rules, bold, italics, code and http(s) links. A line break
// in a paragraph stays one: models do not hard-wrap, so a new line is meant (e.g. "**Gene:** …" lines).
const MD = { item: /^( *)([-*+•]|(\d{1,9})[.)])[ \t]+(.*)$/, head: /^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$/,
  fence: /^ *(`{3,}|~{3,})/, rule: /^ {0,3}([-*_])( *\1){2,} *$/, quote: /^ *>/, row: /^ *\|.*\| *$/ };
function md(src) {
  const inline = t => { const kept = [], keep = s => `\u0000${kept.push(s) - 1}\u0000`; return esc(t)
    .replace(/\\`|`([^`]+)`/g, (m, c) => keep(c === undefined ? '`' : `<code>${c}</code>`))  // \` is a backtick; code is literal
    .replace(/\\([\\`*_{}[\]()#+.!|~-])/g, (_, c) => keep(c))  // \* etc.: a literal character
    .replace(/&lt;(https?:\/\/\S+?)&gt;/g, (_, u) => keep(`<a href="${u}" target="_blank" rel="noopener">${u}</a>`))
    .replace(/\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*/g, '<b><i>$1</i></b>')
    .replace(/(\*\*|__)(?=\S)(.+?)(?<=\S)\1/g, '<b>$2</b>')  // **CYP2C19*2** too: star alleles inside bold
    .replace(/(^|[\s(;[])\*(?=\S)([^*\n]*\S)\*(?=[\s).,;:!?&\]]|$)/g, '$1<i>$2</i>')  // never *1/*2
    .replace(/\[([^\]]+)\]\((https?:\/\/(?:[^\s()]|\([^\s()]*\))+)\)/g, (_, t, u) => /^\d+$/.test(t)
      ? `<sup><a href="${u}" target="_blank" rel="noopener">${t}</a></sup>` : `<a href="${u}" target="_blank" rel="noopener">${t}</a>`)
    .replace(/\u0000(\d+)\u0000/g, (_, i) => kept[i]); };
  const ind = l => l.length - l.trimStart().length;
  const cells = l => l.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map(c => c.trim());
  const table = ([head, delim, ...rest]) => {  // GFM: the second row sets each column's alignment
    const al = /^ *\|? *:?-+:? *(\| *:?-+:? *)*\|? *$/.test(delim || '') ? cells(delim).map(c => c.endsWith(':') ? c.startsWith(':') ? 'center' : 'right' : '') : null;
    const tr = (tag, r) => `<tr>${cells(r).map((c, k) => `<${tag}${al?.[k] ? ` style="text-align:${al[k]}"` : ''}>${inline(c)}</${tag}>`).join('')}</tr>`;
    return `<div class="scroll"><table><thead>${tr('th', head)}</thead><tbody>${(al ? rest : [delim, ...rest].filter(Boolean)).map(r => tr('td', r)).join('')}</tbody></table></div>`;
  };
  const starts = l => Object.values(MD).some(rx => rx.test(l));  // a line that ends a paragraph
  // a list: each item runs on over every line indented past its marker (more paragraphs, nested lists), and is
  // parsed again without that indent; its first paragraph stays bare, so a tight list stays tight
  const list = (lines, i, out) => {
    const ord = lines[i].match(MD.item)[3];
    out.push(ord ? `<ol${+ord !== 1 ? ` start="${+ord}"` : ''}>` : '<ul>');
    for (let m; i < lines.length && (m = lines[i].match(MD.item)) && !m[3] === !ord;) {
      let end = i + 1;
      for (let k = end; k < lines.length; k++) if (lines[k].trim()) { if (ind(lines[k]) <= m[1].length) break; end = k + 1; }
      const sub = lines.slice(i + 1, end), cut = Math.min(...sub.filter(l => l.trim()).map(ind));
      out.push(`<li>${blocks([m[4], ...sub.map(l => l.slice(Math.min(cut, ind(l))))]).replace(/^<p>([\s\S]*?)<\/p>/, '$1')}</li>`);
      for (i = end; i < lines.length && !lines[i].trim();) i++;
    }
    out.push(ord ? '</ol>' : '</ul>');
    return i;
  };
  const blocks = lines => {
    const out = [];
    for (let i = 0, m; i < lines.length;) {
      const l = lines[i];
      if (!l.trim()) i++;
      else if ((m = l.match(MD.fence))) {  // to the closing fence, or to the end while the answer streams
        const code = [], end = new RegExp(`^ *${m[1][0]}{${m[1].length},} *$`);
        while (++i < lines.length && !end.test(lines[i])) code.push(lines[i].slice(Math.min(ind(l), ind(lines[i]))));
        i++;
        out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
      } else if ((m = l.match(MD.head))) { const h = m[1].length < 3 ? 3 : 4; out.push(`<h${h}>${inline(m[2])}</h${h}>`); i++; }
      else if (MD.rule.test(l)) { out.push('<hr>'); i++; }
      else if (MD.quote.test(l)) {
        const q = [];
        for (; i < lines.length && MD.quote.test(lines[i]); i++) q.push(lines[i].replace(/^ *> ?/, ''));
        out.push(`<blockquote>${blocks(q)}</blockquote>`);
      } else if (MD.row.test(l)) {
        const rows = [];
        for (; i < lines.length && lines[i].includes('|'); i++) rows.push(lines[i]);
        out.push(table(rows));
      } else if (MD.item.test(l)) i = list(lines, i, out);
      else {
        const p = [l.trim()];
        while (++i < lines.length && lines[i].trim() && !starts(lines[i])) p.push(lines[i].trim());
        out.push(`<p>${inline(p.join('\n')).replace(/\n/g, '<br>')}</p>`);
      }
    }
    return out.join('');
  };
  return blocks(String(src || '').replace(/\r\n?/g, '\n').replace(/\t/g, '    ').split('\n'));
}

async function askPage(qs) {
  await refreshGenomes();
  const p = new URLSearchParams(qs || '');
  let st;
  try { st = state.aiStatus = await api('/ai/status'); }
  catch (e) { return `<h1>Ask AI</h1><div class="callout bad">${esc(e.message)}</div>`; }
  const ready = state.genomes.filter(g => g.status === 'ready');
  const want = p.get('who') ? p.get('who').split(',') : state.ask.who || [person()?.id];
  state.ask.who = want.filter(id => ready.some(g => g.id === id));
  const pv = st.providers[st.provider] || {};
  after(() => wireAsk(p.get('q') || ''));
  return `<h1>Ask AI</h1>
    <p class="lead">Ask what a finding means, whether someone's DNA points to a trait, or what a couple's children could
    inherit. The AI looks the evidence up in the genomes you choose and in the scientific literature, and shows you what it checked.</p>
    ${pv.ready ? '' : `<div class="callout warn"><b>Set up an AI provider first.</b> ${esc(pv.problem || '')} <a href="#" data-ai-settings>Open AI settings</a></div>`}
    <div id="ask-thread">${state.ask.turns.map((t, i) => renderTurn(t, i, 'ask')).join('')}</div>
    <div class="card ask"><form id="ask-form">
      <label class="k" for="ask-q">Your question</label>
      <textarea id="ask-q" rows="3" maxlength="4000" placeholder="e.g. Do I carry anything that affects how I process caffeine?"></textarea>
      <div class="pill-tabs" id="ask-examples"></div>
      <div class="row ask-opts"><span class="k">Mode</span><div class="seg" role="radiogroup" aria-label="Mode">${Object.entries(ASK_MODES).map(([id, [label]]) => `<label><input type="radio" name="ask-mode" value="${id}" ${id === (Object.hasOwn(ASK_MODES, store.get('ai:mode')) ? store.get('ai:mode') : 'evidence') ? 'checked' : ''}><span>${esc(label)}</span></label>`).join('')}</div></div>
      <p id="ask-mode-hint"></p>
      <fieldset class="ask-who"><legend>Genomes the AI may use <button type="button" class="linkish" popovertarget="access">See what is withheld</button></legend>
        ${ready.map(g => `<label class="check"><input type="checkbox" value="${esc(g.id)}" ${state.ask.who.includes(g.id) ? 'checked' : ''}> ${esc(g.name)}</label>`).join('') || '<span class="muted">No genomes yet.</span>'}
      </fieldset>
      ${aiOpts('ask')}
      <div class="row"><button class="btn" id="ask-go" ${pv.ready && !state.ask.running ? '' : 'disabled'}>Ask</button>
        <button type="button" class="btn ghost" id="ask-new" ${state.ask.turns.length && !state.ask.running ? '' : 'hidden'}>New conversation</button>
        <span class="spacer"></span><span class="muted small">${esc(pv.label || '')}</span> <a href="#" data-ai-settings>AI settings</a></div>
    </form></div>
    <div id="ai-settings"></div>
    <p class="footnote">How this works: your question, and the parts of the chosen genomes' results that the AI looks up (for
    example the variants in one gene), are sent to the AI provider you set up, under your own account and its terms. Genome
    files never leave this computer, and sections you have not unlocked in Mendel are withheld from the AI too. Literature
    searches send only search terms (people's names are removed) to Europe PMC; Claude's web searches run on Anthropic's
    servers. AI answers can be wrong and are not medical advice.</p>`;
}

function wireAsk(q) {
  const f = $('#ask-form');
  if (!f) return;
  const box = $('#ask-q');
  box.value = q || state.ask.draft || '';
  if (q) box.focus();  // a question from an "Ask AI about this" link: ready to send, below any conversation
  box.oninput = () => { state.ask.draft = box.value; };
  wireOpts('ask');
  const mode = () => {  // the hint and the example questions follow the mode
    const [, note, examples] = ASK_MODES[f.querySelector('[name=ask-mode]:checked').value];
    $('#ask-mode-hint').className = f.querySelector('[name=ask-mode]:checked').value === 'evidence' ? 'muted small' : 'callout warn small';
    $('#ask-mode-hint').textContent = note;
    $('#ask-examples').innerHTML = examples.map(x => `<a href="#" data-example="${esc(x)}">${esc(x)}</a>`).join('');
    $('#ask-examples').querySelectorAll('[data-example]').forEach(a => a.onclick = e => { e.preventDefault(); box.value = state.ask.draft = a.dataset.example; box.focus(); });
  };
  f.querySelectorAll('[name=ask-mode]').forEach(r => r.onchange = () => { store.set('ai:mode', r.value); mode(); });
  mode();
  f.querySelectorAll('.ask-who input').forEach(c => c.onchange = () => {
    if (c.checked && !aiAgreed([c.value], () => { c.checked = true; c.onchange(); })) c.checked = false;
    state.ask.who = [...f.querySelectorAll('.ask-who input:checked')].map(x => x.value);
    renderAccess();
  });
  main().querySelectorAll('[data-ai-settings]').forEach(a => a.onclick = e => { e.preventDefault(); showAiSettings(); });
  $('#ask-new').onclick = () => { state.ask.turns = []; $('#ask-thread').innerHTML = ''; $('#ask-new').hidden = true; box.focus(); };
  f.onsubmit = e => { e.preventDefault(); if (!state.ask.running && box.value.trim()) askRun(box.value.trim()); };
  box.onkeydown = e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) f.requestSubmit(); };
}

async function askRun(question) {
  const st = state.aiStatus, f = $('#ask-form');
  const who = state.ask.who = [...f.querySelectorAll('.ask-who input:checked')].map(x => x.value);
  if (!who.length) return toast('Choose the genomes the AI may use');
  if (!aiAgreed(who, () => askRun(question))) return;  // e.g. people a link preselected: agreed in the panel, then asked
  // earlier answers go along only to the same provider, about the same people
  const prev = state.ask.turns.filter(t => t.answer && t.status === 'done' && t.who === who.join() && t.where === aiWhere()).slice(-3);
  const body = {
    question, ...askConsents(who), provider: st.provider, model: $('#ask-model')?.value,
    depth: f.querySelector('[name=ask-depth]:checked')?.value, mode: f.querySelector('[name=ask-mode]:checked')?.value,
    history: prev.map(t => ({ q: t.q.slice(0, 2000), a: t.answer.slice(0, 8000) })),
  };
  $('#ask-q').value = state.ask.draft = '';
  await streamAnswer('ask', { ...newTurn(question, who), mode: body.mode, consents: () => askConsents(who) }, body);
}

// depth and model pickers, shared by the Ask page ('ask') and the couple planner's AI panel ('plan')
function aiOpts(id) {
  const st = state.aiStatus, pv = st.providers[st.provider] || {}, depth = store.get('ai:depth') || st.default_depth;
  const model = store.get(`ai:model:${st.provider}`);
  const models = (pv.models || []).map(m => `<option value="${esc(m.id)}" ${m.id === (model || pv.default_model) ? 'selected' : ''}>${esc(m.label)}</option>`).join('');
  return `<div class="row ask-opts"><span class="k">Depth</span>
      <div class="seg" role="radiogroup" aria-label="Depth">${st.depths.map(d => `<label title="${esc(d.note)}"><input type="radio" name="${id}-depth" value="${esc(d.id)}" ${d.id === depth ? 'checked' : ''}><span>${esc(d.label)}</span></label>`).join('')}</div>
      ${models ? `<label class="k" for="${id}-model">Model</label><select id="${id}-model">${models}</select>` : ''}</div>
    <p class="muted" id="${id}-hint"></p>`;
}
function wireOpts(id) {
  const f = $(`#${id}-form`), sel = $(`#${id}-model`);
  const hint = () => {
    const st = state.aiStatus, pv = st.providers[st.provider] || {};
    const d = st.depths.find(x => x.id === (f.querySelector(`[name=${id}-depth]:checked`) || {}).value) || st.depths[0];
    const m = (pv.models || []).find(x => x.id === sel?.value);
    $(`#${id}-hint`).textContent = `${d.note}. ` + (pv.priced ? `Stops at about $${d.cap} of API credit.` : `Up to ${d.tools} genome look-ups.`)
      + (m?.note ? ` ${m.label}: ${m.note}.` : '');
  };
  hint();
  f.querySelectorAll(`[name=${id}-depth]`).forEach(r => r.onchange = () => { store.set('ai:depth', r.value); hint(); });
  if (sel) sel.onchange = () => { store.set(`ai:model:${state.aiStatus.provider}`, sel.value); hint(); };
}
const newTurn = (q, who) => ({ q, who: who.join(), where: aiWhere(), steps: [], live: '', answer: '', draft: '', reads: [], cites: new Map(), searched: 0, status: 'running', meta: {} });

// streams one answer into a conversation: state.ask (the Ask page) or state.plan (the couple planner's panel), each
// with its own buttons (#<conv>-go, -new) and thread (#<conv>-thread); the turn's own Stop button aborts it
async function streamAnswer(conv, t, body) {
  const c = state[conv];
  let i = c.turns.indexOf(t);  // a turn that goes on (body.resume) streams into its own card
  if (i < 0) {
    i = c.turns.push(t) - 1;
    $(`#${conv}-thread`)?.insertAdjacentHTML('beforeend', renderTurn(t, i, conv));
    const el = $(`#${conv}-turn-${i}`);
    if (el && conv === 'ask') el.style.scrollMarginTop = `${$('.top').offsetHeight + 16}px`;  // clear of the sticky top bar, however it wraps
    el?.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  }
  Object.assign(t, { status: 'running', error: null });
  const ctrl = c.running = new AbortController();
  const busy = on => { const b = id => $(`#${conv}-${id}`) || {}; b('go').disabled = on; b('new').hidden = on || !c.turns.length; };
  busy(true);
  let frame = 0;
  const paint = () => {  // the steps log keeps following the newest step, unless the reader scrolled back in it
    frame = 0;
    const el = $(`#${conv}-turn-${i}`), log = el?.querySelector('.steps ol');
    if (!el) return;
    const tail = !log || log.scrollTop + log.clientHeight > log.scrollHeight - 12, top = log?.scrollTop;
    el.outerHTML = renderTurn(t, i, conv);
    const now = $(`#${conv}-turn-${i} .steps ol`);
    if (now) now.scrollTop = tail ? now.scrollHeight : top;
  };
  try {
    const r = await fetch('/api/ai/ask', { method: 'POST', signal: ctrl.signal, headers: { 'X-Mendel': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!r.ok) { let m = r.statusText; try { m = (await r.json()).error || m; } catch {} if (r.status === 404) t.job = null; throw new Error(m); }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let n;
      while ((n = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, n); buf = buf.slice(n + 1); if (line.trim()) onAskEvent(t, JSON.parse(line)); }
      if (!frame) frame = requestAnimationFrame(paint);
    }
    if (t.status === 'running') { t.status = t.answer ? 'done' : 'error'; if (!t.answer) t.error = 'The answer stopped unexpectedly.'; }
  } catch (e) {
    ctrl.abort();  // a broken stream is closed too, so Mendel stops the question at its next step, ready to go on
    t.status = e.name === 'AbortError' ? 'stopped' : 'error';
    // TypeError: the browser lost the stream (Safari: "Error in input stream", Chrome: "network error")
    if (e.name !== 'AbortError') t.error = e.name === 'TypeError' ? `The connection to Mendel was lost (${e.message}).` : e.message;
    if (!t.answer && t.live) { t.answer = t.live; t.live = ''; }
  }
  c.running = null;
  cancelAnimationFrame(frame); paint(); busy(false);
}

function onAskEvent(t, e) {
  const last = () => t.steps[t.steps.length - 1];
  switch (e.type) {
    case 'text': t.live += e.text; break;
    case 'note_start': t.steps.push({ kind: 'note', text: '' }); break;
    case 'note': if (last()?.kind !== 'note') t.steps.push({ kind: 'note', text: '' }); last().text += e.text; break;
    case 'tool': t.steps.push({ kind: 'tool', text: e.label }); break;
    case 'tool_done': {
      const s = [...t.steps].reverse().find(x => x.kind === 'tool' && !x.done); if (s) Object.assign(s, { done: true, error: e.error, detail: e.summary });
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
      t.live += e.refs.map(x => ` [${t.cites.get(x.url).n}](${x.url})`).join('');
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
    case 'planner': plannerAdd(t.key, e.item); (t.added ||= []).push(e.item.trait); break;
    case 'figure': (t.figs ||= []).push({ n: e.n, ...e.figure }); break;
    case 'job':  // this question's id, to go on with it if it stops; going on, it writes its answer anew
      t.job = e.id;
      if (e.resumed) { Object.assign(t, { answer: '', live: '', stop: null, unverified: null }); t.steps.push({ kind: 'phase', text: 'Went on from where it stopped, with everything it had found' }); }
      break;
    case 'done': t.meta = e; if (t.status === 'running') t.status = 'done'; break;
  }
}

// sections the reader opened or closed stay that way while the answer streams in (each frame re-renders the turn)
document.addEventListener('click', e => {
  const d = e.target.closest('.ask-turn summary')?.parentElement;
  if (d?.dataset.k) setTimeout(() => { const t = state[d.dataset.conv]?.turns[+d.dataset.turn]; if (t) (t.ui ||= {})[d.dataset.k] = d.open; });
});

// go on with a question that stopped (an error, a lost connection, Stop): Mendel kept its transcript for an hour
async function resumeAnswer(conv, i) {
  const c = state[conv], t = c?.turns[i];
  if (!t?.job || c.running || !aiAgreed(t.who.split(','), () => resumeAnswer(conv, i))) return;
  await streamAnswer(conv, t, { resume: t.job, provider: state.aiStatus?.provider, ...t.consents() });
}
// copy an answer as formatted text for notes, emails or documents, with its Markdown as the plain text
function copyAnswer(conv, i) {
  const a = state[conv]?.turns[i]?.answer, done = () => toast('Answer copied'), failed = () => toast('Could not copy the answer');
  if (!a) return;
  const html = md(a.replace(FIG_MARK, '')).replace(/\{\{figure (\d+)\}\}/g, 'Figure $1'), blob = (s, type) => new Blob([s], { type });
  try {  // created and written in the click itself: Safari allows the clipboard only there
    (window.ClipboardItem ? navigator.clipboard.write([new ClipboardItem({ 'text/html': blob(html, 'text/html'), 'text/plain': blob(a, 'text/plain') })])
      : navigator.clipboard.writeText(a)).then(done, failed);
  } catch { failed(); }
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-resume], [data-stop], [data-copy]');
  if (b?.dataset.stop) state[b.dataset.stop]?.running?.abort();
  else if (b?.dataset.copy) copyAnswer(b.dataset.copy, +b.dataset.turn);
  else if (b) resumeAnswer(b.dataset.resume, +b.dataset.turn);
});

function renderTurn(t, i, conv = 'ask') {
  const open = (k, dflt) => ((t.ui && k in t.ui) ? t.ui[k] : dflt) ? 'open' : '';
  const icon = s => s.kind === 'tool' ? (!s.done ? '<span class="spin"></span>' : s.error ? '!' : '✓') : s.kind === 'web' ? '↗' : s.kind === 'phase' ? '↻' : '·';
  const tools = t.steps.filter(s => s.kind === 'tool').length, web = t.steps.filter(s => s.kind === 'web').length;
  const steps = t.steps.filter(s => s.text).map(s => `<li class="${s.kind}${s.error ? ' err' : ''}"><span class="ico">${icon(s)}</span><span>${esc(s.kind === 'note' ? clip(s.text, 400) : s.text)}${s.detail ? `<small class="muted"> — ${esc(clip(s.detail, 180))}</small>` : ''}</span></li>`).join('');
  const body = t.answer || t.live;
  const placed = placeFigures(body, t.figs || [], conv, i), rest = (t.figs || []).filter(f => !placed.ids.has(f.n));
  const m = t.meta || {}, u = m.usage || {};
  const pv = state.aiStatus?.providers?.[m.provider] || {};
  const label = (pv.models || []).find(x => x.id === m.model)?.label || m.model;
  const cost = m.usage ? [label, (state.aiStatus?.depths || []).find(d => d.id === m.depth)?.label, `${Math.floor(m.seconds / 60)}:${String(m.seconds % 60).padStart(2, '0')} min`,
    `${m.tools} genome look-up${m.tools === 1 ? '' : 's'}`, u.searches ? `${u.searches} web search${u.searches === 1 ? '' : 'es'}` : '',
    m.priced ? `≈ $${(u.cost || 0).toFixed(2)}` : `${((u.input || 0) + (u.cache_read || 0) + (u.cache_write || 0)).toLocaleString()} tokens in, ${(u.output || 0).toLocaleString()} out`,
    m.fallback ? 'answered by a fallback model after a refusal' : ''].filter(Boolean).join(' · ') : '';
  // sources: the answer's own links, Claude's search citations, and the pages and papers it read
  const linked = [...(t.answer || '').matchAll(/\[([^\]]+)\]\((https?:\/\/(?:[^\s()]|\([^\s()]*\))+)\)/g)].filter(m => !/^\d+$/.test(m[1])).map(m => ({ title: m[1], url: m[2] }));
  const refs = [...new Map([...linked, ...t.cites.values(), ...t.reads].map(x => [x.url, x])).values()].filter(x => /^https?:\/\//i.test(x.url));
  const k = `data-conv="${conv}" data-turn="${i}"`, running = t.status === 'running', copy = t.answer && !running;
  // while it streams, the cursor sits at the end of the text: inside the last paragraph, item or code block
  const caret = h => h.replace(/(?:<\/(?:p|li|ul|ol|h[34]|blockquote|code|pre)>)*$/, '<span class="caret" aria-hidden="true"></span>$&');
  return `<div class="card ask-turn" id="${conv}-turn-${i}">
    <div class="ask-q">${esc(t.q)}</div>
    ${t.mode === 'exploratory' ? `<p class="small">${badge('✦ Exploratory: hypotheses beyond the literature, tested on the genomes', 'warn')}</p>` : ''}
    ${t.steps.length ? `<details class="steps" ${k} data-k="steps" ${open('steps', running)}><summary>${running ? '<span class="spin"></span> Working' : 'What the AI checked'} · ${tools} genome look-up${tools === 1 ? '' : 's'}${web ? ` · ${web} web step${web === 1 ? '' : 's'}` : ''}${running && t.spent?.priced ? ` · ≈ $${t.spent.cost.toFixed(2)} so far` : ''}</summary><ol>${steps}</ol></details>`
      : running ? '<p class="muted"><span class="spin"></span> Thinking…</p>' : ''}
    ${t.draft ? `<details ${k} data-k="draft" ${open('draft', false)}><summary>Draft before the review</summary><div class="answer">${figureRefs(md(t.draft), conv, i)}</div></details>` : ''}
    ${t.added?.length ? `<p class="callout good small">Added to the planner: ${esc(t.added.join(', '))}</p>` : ''}
    ${body ? `<div class="answer">${t.answer ? placed.html : caret(placed.html)}</div>` : ''}
    ${rest.length ? `<div class="figs">${body ? `<h3>${placed.n ? 'More figures' : 'Figures'}</h3>` : ''}${rest.map(f => figureCard(f, `fig-${conv}-${i}-${f.n}`)).join('')}</div>` : ''}
    ${running ? `<div class="row turn-foot"><button type="button" class="btn ghost small" data-stop="${conv}">Stop</button></div>` : ''}
    ${t.stop === 'max_tokens' ? '<div class="callout warn">The answer reached the length limit and may be cut off.</div>' : ''}
    ${t.stop === 'turn_limit' ? '<div class="callout warn">The AI used all its steps for this depth before finishing; the answer may be incomplete.</div>' : ''}
    ${t.error ? `<div class="callout ${t.status === 'refused' ? 'warn' : 'bad'}">${esc(t.error)}</div>` : ''}
    ${t.status === 'stopped' ? '<div class="callout warn">Stopped.</div>' : ''}
    ${t.job && (t.status === 'error' || t.status === 'stopped') ? `<div class="row resume"><button type="button" class="btn small" data-resume="${conv}" data-turn="${i}">Continue where it stopped</button>
      <span class="muted small">It keeps everything it found and checked so far, and the rest of its budget.</span></div>` : ''}
    ${t.unverified?.length ? `<div class="callout warn">${t.unverified.length === 1 ? 'This link was' : 'These links were'} not retrieved while writing the answer, so the AI may have cited ${t.unverified.length === 1 ? 'it' : 'them'} from memory. Check before relying on ${t.unverified.length === 1 ? 'it' : 'them'}: ${t.unverified.map(u => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(clip(u, 70))}</a>`).join(', ')}</div>` : ''}
    ${refs.length ? `<details ${k} data-k="refs" ${open('refs', false)}><summary>Sources the AI cited or read (${refs.length})</summary><ol class="refs">${refs.map(x => `<li><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title || x.url)}</a></li>`).join('')}</ol></details>` : ''}
    ${copy || cost ? `<div class="row turn-foot">${copy ? `<button type="button" class="btn ghost small" data-copy="${conv}" data-turn="${i}">Copy answer</button>` : ''}<span class="muted small">${esc(cost)}</span></div>` : ''}
    ${t.status === 'done' ? `<p class="footnote">${t.mode === 'exploratory' ? 'An exploratory answer: its hypotheses go beyond established science, and tests on one genome or one family have little power. Treat them as ideas to check, not findings. ' : ''}AI answers can be wrong. Check the evidence above, and confirm anything health-related with a clinician or genetic counsellor.</p>` : ''}
  </div>`;
}

// ------------------------------------------------------------------ Ask AI: figures (exploratory mode)
// Charts from Mendel's statistical tests (by: 'mendel', mendel/stats.py) or drawn by the AI from its look-ups (by: 'ai').
// Hover or focus a mark to read its value, click a legend entry to hide a series (the axes rescale), open Data for every
// number. The answer places a figure with a {{figure N}} line; the rest follow the answer.
const figs = new Map(), figOff = new Map();  // figure element id -> its spec, its hidden series
const SC = i => ['var(--accent)', 'var(--c3)', 'var(--c4)', 'var(--c5)', 'var(--c6)', 'var(--c8)'][i % 6];  // --c2: highlights
const fmt = (v, percent) => v == null || !isFinite(v) ? '—' : percent ? pct(v, 1)
  : Math.abs(v) >= 1e5 || (v && Math.abs(v) < 1e-3) ? v.toExponential(2) : String(+(+v).toPrecision(4));
const FIG_MARK = /^[ \t]*\{\{figure (\d+)\}\}[ \t]*$/gm;

function placeFigures(src, list, conv, i) {
  const ids = new Set();
  let html = md(String(src || '').replace(FIG_MARK, '\n\n{{figure $1}}\n\n')).replace(/<p>\{\{figure (\d+)\}\}<\/p>/g, (m, n) => {
    const f = list.find(x => x.n === +n);
    if (!f || ids.has(f.n)) return '';
    ids.add(f.n);
    return figureCard(f, `fig-${conv}-${i}-${f.n}`);
  });
  html = figureRefs(html, conv, i);
  return { html, ids, n: ids.size };
}
// a {{figure N}} inside a sentence becomes a link that scrolls to the figure (not a #hash: that is the page's route)
const figureRefs = (html, conv, i) => html.replace(/\{\{figure (\d+)\}\}/g, (m, n) => `<a href="#" data-fig-ref="fig-${conv}-${i}-${n}">Figure ${n}</a>`);

function ticks(lo, hi, log) {
  if (log && hi / lo >= 4) return [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500].filter(v => v >= lo && v <= hi);
  if (!(hi > lo)) { const d = Math.abs(lo) || 1; lo -= d / 2; hi += d / 2; }
  const raw = (hi - lo) / 5, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map(x => x * mag).find(s => s >= raw * 0.999);
  const out = [];
  for (let v = Math.floor(lo / step + 1e-9) * step; v <= hi + step * 0.999; v += step) out.push(+v.toPrecision(12));
  return out;
}
const lin = (lo, hi, a, b, log) => log ? v => a + (Math.log(v) - Math.log(lo)) / (Math.log(hi) - Math.log(lo) || 1) * (b - a)
  : v => a + (v - lo) / (hi - lo || 1) * (b - a);
const extent = vs => { const f = vs.filter(v => v != null && isFinite(v)); return f.length ? [Math.min(...f), Math.max(...f)] : [0, 1]; };
// a mark the reader can hover or focus (focusable while the chart has few marks; Data lists every value)
const markAttrs = (tip, focus) => `data-tip="${esc(tip)}"${focus ? ` tabindex="0" aria-label="${esc(tip)}"` : ''}`;
const refLine = (r, x1, y1, x2, y2, tx, ty, anchor) => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="var(--c2)" stroke-width="1.5" stroke-dasharray="5 4"/>`
  + `<text x="${tx}" y="${ty}" text-anchor="${anchor}" style="fill:var(--c2);font-weight:600">${esc(r.label || fmt(r.value))}</text>`;

const tickText = (v, yt, percent) => percent ? pct(v, yt[1] - yt[0] < 0.01 ? 1 : 0) : fmt(v);
// room on the left for the value axis' tick labels and its title
const left = (f, yt) => Math.max(44, 14 + 6.8 * Math.max(...yt.map(v => tickText(v, yt, f.percent).length)) + (f.y_label ? 16 : 0));
function axes(f, yt, y, m, W, H) {  // value axis on the left, with light gridlines
  let s = '';
  for (const v of yt) s += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}" stroke="var(--border)"/><text x="${m.l - 6}" y="${(y(v) + 4).toFixed(1)}" text-anchor="end">${esc(tickText(v, yt, f.percent))}</text>`;
  if (f.y_label) s += `<text transform="translate(13 ${(m.t + H - m.b) / 2}) rotate(-90)" text-anchor="middle">${esc(f.y_label)}</text>`;
  if (f.x_label) s += `<text x="${(m.l + W - m.r) / 2}" y="${H - 6}" text-anchor="middle">${esc(f.x_label)}</text>`;
  return s;
}

function barChart(f, series, W, H) {
  const cats = [...new Set(series.flatMap(s => s.points.map(p => p.x)))], refs = (f.refs || []).filter(r => r.axis === 'y');
  let [lo, hi] = extent(series.flatMap(s => s.points.flatMap(p => [p.y, p.lo, p.hi])).concat(refs.map(r => r.value), [0]));
  const yt = ticks(lo, hi), m = { l: left(f, yt), r: 14, t: 16 }, band = (W - m.l - m.r) / cats.length;
  const every = Math.ceil(cats.length / 30), rot = cats.some(c => clip(String(c), 16).length * 6.8 > band * every - 6);
  m.b = (rot ? 100 : 30) + (f.x_label ? 18 : 0);
  lo = Math.min(lo, yt[0]); hi = Math.max(hi, yt.at(-1));
  const y = lin(lo, hi, H - m.b, m.t), bw = Math.min(44, band * 0.8 / series.length), focus = cats.length * series.length <= 80;
  let s = axes(f, yt, y, m, W, H);
  series.forEach((sr, j) => sr.points.forEach(p => {
    const i = cats.indexOf(p.x), x = m.l + band * i + (band - bw * series.length) / 2 + bw * j, top = Math.min(y(p.y), y(0));
    const tip = `${series.length > 1 ? sr.name + ' · ' : ''}${p.x}: ${fmt(p.y, f.percent)}${p.lo != null ? ` (95% CI ${fmt(p.lo, f.percent)} to ${fmt(p.hi, f.percent)})` : ''}${p.label ? ` · ${p.label}` : ''}`;
    s += `<rect x="${x.toFixed(1)}" y="${top.toFixed(1)}" width="${Math.max(1, bw - 2).toFixed(1)}" height="${Math.max(0.8, Math.abs(y(p.y) - y(0))).toFixed(1)}" rx="2" fill="${p.hl ? 'var(--c2)' : SC(sr.i)}"${p.obs ? ' stroke="var(--text)" stroke-width="1.5"' : ''} ${markAttrs(tip, focus)}/>`;
    if (p.lo != null) { const cx = (x + bw / 2 - 1).toFixed(1); s += `<path d="M${cx},${y(p.lo).toFixed(1)}V${y(p.hi).toFixed(1)}M${+cx - 4},${y(p.lo).toFixed(1)}h8M${+cx - 4},${y(p.hi).toFixed(1)}h8" stroke="var(--text)" stroke-width="1.3" fill="none"/>`; }
    if (p.obs) s += `<text x="${(x + bw / 2).toFixed(1)}" y="${(top - 5).toFixed(1)}" text-anchor="middle" style="fill:var(--text);font-weight:600">observed</text>`;
  }));
  s += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(0).toFixed(1)}" y2="${y(0).toFixed(1)}" stroke="var(--faint)"/>`;
  cats.forEach((c, i) => {
    if (i % every) return;
    const x = (m.l + band * (i + 0.5)).toFixed(1), yy = H - m.b + 14;
    s += rot ? `<text transform="translate(${x} ${yy}) rotate(-45)" text-anchor="end">${esc(clip(String(c), 18))}</text>` : `<text x="${x}" y="${yy}" text-anchor="middle">${esc(clip(String(c), 16))}</text>`;
  });
  for (const r of refs) s += refLine(r, m.l, y(r.value).toFixed(1), W - m.r, y(r.value).toFixed(1), W - m.r, (y(r.value) - 5).toFixed(1), 'end');
  return s;
}

function xyChart(f, series, W, H) {
  const pts = series.flatMap(s => s.points.filter(p => p.y != null));
  const rx = (f.refs || []).filter(r => r.axis === 'x'), ry = (f.refs || []).filter(r => r.axis === 'y');
  const curve = series.some(s => s.style === 'line' || s.style === 'area');
  let [x0, x1] = extent(pts.map(p => p.x).concat(rx.map(r => r.value))), [y0, y1] = extent(pts.map(p => p.y).concat(ry.map(r => r.value), curve ? [0] : []));
  const xt = ticks(x0, x1), yt = ticks(y0, y1), m = { l: left(f, yt), r: 16, t: 22, b: 30 + (f.x_label ? 18 : 0) };
  [x0, x1, y0, y1] = [Math.min(x0, xt[0]), Math.max(x1, xt.at(-1)), Math.min(y0, yt[0]), Math.max(y1, yt.at(-1))];
  const x = lin(x0, x1, m.l, W - m.r), y = lin(y0, y1, H - m.b, m.t), focus = pts.length <= 80;
  let s = axes(f, yt, y, m, W, H);
  for (const v of xt) s += `<line x1="${x(v).toFixed(1)}" x2="${x(v).toFixed(1)}" y1="${H - m.b}" y2="${H - m.b + 4}" stroke="var(--faint)"/><text x="${x(v).toFixed(1)}" y="${H - m.b + 16}" text-anchor="middle">${esc(fmt(v))}</text>`;
  s += `<line x1="${m.l}" x2="${W - m.r}" y1="${H - m.b}" y2="${H - m.b}" stroke="var(--faint)"/>`;
  for (const sr of series) {
    const col = SC(sr.i), tipOf = p => `${series.length > 1 ? sr.name + ' · ' : ''}${p.label ? p.label + ': ' : ''}x ${fmt(p.x)}, y ${fmt(p.y)}`;
    if ((sr.style || 'points') === 'points') {
      for (const p of sr.points) if (p.y != null) s += `<circle cx="${x(p.x).toFixed(1)}" cy="${y(p.y).toFixed(1)}" r="4.5" fill="${col}" fill-opacity=".8" stroke="var(--surface)" ${markAttrs(tipOf(p), focus)}/>`;
      continue;
    }
    // a line (or a shaded area) through the points, broken where y is missing
    const runs = [[]];
    for (const p of sr.points) { if (p.y == null) { if (runs.at(-1).length) runs.push([]); } else runs.at(-1).push(p); }
    for (const r of runs.filter(r => r.length)) {
      const d = r.map((p, k) => `${k ? 'L' : 'M'}${x(p.x).toFixed(1)},${y(p.y).toFixed(1)}`).join('');
      s += sr.style === 'area' ? `<path d="${d}L${x(r.at(-1).x).toFixed(1)},${y(Math.max(y0, 0)).toFixed(1)}L${x(r[0].x).toFixed(1)},${y(Math.max(y0, 0)).toFixed(1)}Z" fill="var(--c2)" fill-opacity=".35" stroke="none"/>`
        : `<path d="${d}" fill="none" stroke="${col}" stroke-width="2.2"/>`;
    }
    const step = Math.max(1, Math.ceil(sr.points.length / 60));  // hover targets along the curve
    if (sr.style !== 'area') sr.points.forEach((p, k) => { if (p.y != null && !(k % step)) s += `<circle cx="${x(p.x).toFixed(1)}" cy="${y(p.y).toFixed(1)}" r="6" fill="transparent" ${markAttrs(tipOf(p), false)}/>`; });
  }
  for (const r of rx) { const xx = x(r.value), right = xx > (m.l + W - m.r) / 2; s += refLine(r, xx.toFixed(1), m.t - 4, xx.toFixed(1), H - m.b, (xx + (right ? -6 : 6)).toFixed(1), m.t + 6, right ? 'end' : 'start'); }
  for (const r of ry) s += refLine(r, m.l, y(r.value).toFixed(1), W - m.r, y(r.value).toFixed(1), W - m.r, (y(r.value) - 5).toFixed(1), 'end');
  return s;
}

function stripChart(f, series, W, H) {  // each value as a dot per group, with the group's centre (and its 95% CI)
  const refs = (f.refs || []).filter(r => r.axis === 'y');
  let [lo, hi] = extent(series.flatMap(s => s.points.map(p => p.y).concat([s.lo, s.hi])).concat(refs.map(r => r.value)));
  const yt = ticks(lo, hi), m = { l: left(f, yt), r: 14, t: 16, b: 34 };
  lo = Math.min(lo, yt[0]); hi = Math.max(hi, yt.at(-1));
  const y = lin(lo, hi, H - m.b, m.t), band = (W - m.l - m.r) / series.length, focus = series.reduce((n, s) => n + s.points.length, 0) <= 80;
  let s = axes(f, yt, y, m, W, H);
  series.forEach((sr, j) => {
    const cx = m.l + band * (j + 0.5), col = SC(sr.i);
    sr.points.forEach((p, k) => {
      const jx = cx + (((k * 0.618034) % 1) - 0.5) * Math.min(80, band * 0.5);
      s += `<circle cx="${jx.toFixed(1)}" cy="${y(p.y).toFixed(1)}" r="4.5" fill="${col}" fill-opacity=".7" stroke="var(--surface)" ${markAttrs(`${sr.name}: ${fmt(p.y)}`, focus)}/>`;
    });
    if (sr.lo != null && sr.hi != null) s += `<path d="M${cx.toFixed(1)},${y(sr.lo).toFixed(1)}V${y(sr.hi).toFixed(1)}" stroke="var(--text)" stroke-width="1.5"/>`;
    if (sr.center != null) s += `<path d="M${(cx - Math.min(50, band * 0.35)).toFixed(1)},${y(sr.center).toFixed(1)}H${(cx + Math.min(50, band * 0.35)).toFixed(1)}" stroke="var(--text)" stroke-width="3" ${markAttrs(`${sr.name}: ${sr.center_label || 'centre'} ${fmt(sr.center)}${sr.lo != null ? ` (95% CI ${fmt(sr.lo)} to ${fmt(sr.hi)})` : ''}`, true)}/>`;
    s += `<text x="${cx.toFixed(1)}" y="${H - m.b + 16}" text-anchor="middle">${esc(clip(sr.name, 24))} (n = ${sr.points.length})</text>`;
  });
  for (const r of refs) s += refLine(r, m.l, y(r.value).toFixed(1), W - m.r, y(r.value).toFixed(1), W - m.r, (y(r.value) - 5).toFixed(1), 'end');
  return s;
}

function forestChart(f, series, W) {  // one row per estimate with its 95% CI, the value axis across
  const rows = series.flatMap(s => s.points.map(p => ({ ...p, sr: s }))), refs = f.refs || [], log = f.log;
  const m = { l: 160, r: 18, t: refs.length ? 24 : 10, b: 40 }, H = m.t + rows.length * 24 + m.b;
  let [lo, hi] = extent(rows.flatMap(p => [p.y, p.lo, p.hi]).concat(refs.map(r => r.value)));
  if (log) [lo, hi] = [Math.max(lo, 1e-6) / 1.1, hi * 1.1];
  const xt = ticks(lo, hi, log).filter(v => !log || v > 0);
  if (!log || hi / lo < 4) { lo = Math.min(lo, xt[0]); hi = Math.max(hi, xt.at(-1)); }
  const x = lin(lo, hi, m.l, W - m.r, log), focus = rows.length <= 80;
  let s = '';
  for (const v of xt) s += `<line x1="${x(v).toFixed(1)}" x2="${x(v).toFixed(1)}" y1="${m.t}" y2="${H - m.b}" stroke="var(--border)"/><text x="${x(v).toFixed(1)}" y="${H - m.b + 16}" text-anchor="middle">${esc(fmt(v))}</text>`;
  if (f.y_label || f.x_label) s += `<text x="${(m.l + W - m.r) / 2}" y="${H - 6}" text-anchor="middle">${esc(f.y_label || f.x_label)}</text>`;
  for (const r of refs) s += refLine(r, x(r.value).toFixed(1), m.t - 4, x(r.value).toFixed(1), H - m.b, x(r.value).toFixed(1), m.t - 8, 'middle');
  rows.forEach((p, k) => {
    const cy = m.t + 12 + k * 24, col = SC(p.sr.i), tip = `${p.x}: ${fmt(p.y)}${p.lo != null ? ` (95% CI ${fmt(p.lo)} to ${fmt(p.hi)})` : ''}${p.label ? ` · ${p.label}` : ''}`;
    s += `<text x="${m.l - 8}" y="${cy + 4}" text-anchor="end">${esc(clip(String(p.x), 26))}</text>`;
    if (p.lo != null && p.hi != null) s += `<line x1="${x(Math.max(lo, p.lo)).toFixed(1)}" x2="${x(Math.min(hi, p.hi)).toFixed(1)}" y1="${cy}" y2="${cy}" stroke="${col}" stroke-width="2"/>`;
    s += `<rect x="${(x(p.y) - 5).toFixed(1)}" y="${cy - 5}" width="10" height="10" fill="${col}" ${markAttrs(tip, focus)}/>`;
  });
  return [s, H];
}

function figureCard(f, id) {
  figs.set(id, f);
  const off = figOff.get(id) || new Set(), series = f.series.map((s, i) => ({ ...s, i })).filter(s => !off.has(s.i));
  const W = 520;
  let svg = '', H = 270;
  if (!series.length) svg = '';
  else if (f.kind === 'forest') [svg, H] = forestChart(f, series, W);
  else svg = ({ bar: barChart, xy: xyChart, strip: stripChart }[f.kind] || (() => ''))(f, series, W, H);
  const hl = f.series.some(s => s.points.some(p => p.hl)) || f.series.some(s => s.style === 'area');
  const keys = (f.series.length > 1 ? f.series.map((s, i) => `<button type="button" data-fig-s="${i}" aria-pressed="${!off.has(i)}" title="Show or hide this series">${s.style === 'area' ? '<i style="background:var(--c2);opacity:.5"></i>' : `<i style="background:${SC(i)}"></i>`}${esc(s.name)}</button>`).join('') : '')
    + (hl && f.hl_label ? `<span><i style="background:var(--c2)"></i>${esc(f.hl_label)}</span>` : '');
  const cols = f.kind === 'strip' ? ['Group', 'Value'] : f.kind === 'forest' ? ['Row', 'Estimate'] : [f.kind === 'bar' ? 'Category' : f.x_label || 'x', f.y_label || 'y'];
  const ci = f.series.some(s => s.points.some(p => p.lo != null) || s.lo != null), notes = f.series.some(s => s.points.some(p => p.label));
  const rows = f.series.filter(s => s.style !== 'area').flatMap(s => [...s.points.filter(p => p.y != null).map(p => [f.series.length > 1 ? s.name : '', f.kind === 'strip' ? s.name : p.x, fmt(p.y, f.percent), p.lo != null ? `${fmt(p.lo, f.percent)} to ${fmt(p.hi, f.percent)}` : '', p.label || '']),
    ...(f.kind === 'strip' && s.center != null ? [['', `${s.name}: ${s.center_label || 'centre'}`, fmt(s.center), s.lo != null ? `${fmt(s.lo)} to ${fmt(s.hi)}` : '', '']] : [])]);
  return `<figure class="fig" id="${esc(id)}"><figcaption><b>Figure ${f.n}.</b> ${esc(f.title)} ${badge(f.by === 'mendel' ? 'computed by Mendel' : 'drawn by the AI from its look-ups', f.by === 'mendel' ? 'good' : 'info')}</figcaption>
    ${f.hypothesis ? `<p class="fig-h">Hypothesis tested: ${esc(f.hypothesis)}</p>` : ''}
    ${series.length ? `<div class="svgwrap"><svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="${esc(f.title)}">${svg}</svg></div>` : '<p class="muted small">Every series is hidden: choose one below to show it.</p>'}
    ${keys ? `<div class="legend fig-keys">${keys}</div>` : ''}
    ${f.caption ? `<p class="muted small">${esc(f.caption)}</p>` : ''}
    <details class="fig-data"><summary>Data</summary><div class="scroll"><table><thead><tr>${f.series.length > 1 ? '<th>Series</th>' : ''}<th>${esc(cols[0])}</th><th>${esc(cols[1])}</th>${ci ? '<th>95% CI</th>' : ''}${notes ? '<th>Note</th>' : ''}</tr></thead>
      <tbody>${rows.map(r => `<tr>${f.series.length > 1 ? `<td>${esc(r[0])}</td>` : ''}<td>${esc(r[1])}</td><td>${esc(r[2])}</td>${ci ? `<td>${esc(r[3])}</td>` : ''}${notes ? `<td>${esc(r[4])}</td>` : ''}</tr>`).join('')}</tbody></table></div></details></figure>`;
}

// one tooltip for every chart mark ([data-tip]), on hover and on keyboard focus
const tipEl = Object.assign(document.createElement('div'), { className: 'tip', hidden: true });
document.body.append(tipEl);
function showTip(el, x, y) {
  tipEl.textContent = el.dataset.tip; tipEl.hidden = false;
  const r = tipEl.getBoundingClientRect();
  tipEl.style.left = `${Math.max(8, Math.min(x + 12, innerWidth - r.width - 8))}px`;
  tipEl.style.top = `${y - r.height - 12 < 8 ? y + 18 : y - r.height - 12}px`;
}
document.addEventListener('pointermove', e => { const el = e.target.closest?.('[data-tip]'); if (el) showTip(el, e.clientX, e.clientY); else tipEl.hidden = true; });
document.addEventListener('focusin', e => { const el = e.target.closest?.('[data-tip]'); if (el) { const r = el.getBoundingClientRect(); showTip(el, r.left + r.width / 2, r.top); } else tipEl.hidden = true; });
document.addEventListener('focusout', () => { tipEl.hidden = true; });
window.addEventListener('scroll', () => { tipEl.hidden = true; }, { passive: true });
document.addEventListener('click', e => {
  const ref = e.target.closest('[data-fig-ref]');
  if (ref) { e.preventDefault(); return document.getElementById(ref.dataset.figRef)?.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
  const b = e.target.closest('[data-fig-s]');
  if (!b) return;
  const el = b.closest('.fig'), s = +b.dataset.figS, off = figOff.get(el.id) || new Set();
  if (!off.delete(s)) off.add(s);
  figOff.set(el.id, off);
  el.outerHTML = figureCard(figs.get(el.id), el.id);
  document.getElementById(el.id)?.querySelector(`[data-fig-s="${s}"]`)?.focus();
});

function showAiSettings() {
  const st = state.aiStatus, a = st.providers.anthropic || {}, o = st.providers.openai || {};
  const keyLine = k => k?.source ? `Using a key ${k.source === 'environment' ? 'from the environment' : k.source === 'token' ? 'token from the environment' : 'saved in Mendel'}${k.hint ? ` (${esc(k.hint)})` : ''}.` : 'No key yet.';
  const el = $('#ai-settings');
  el.innerHTML = `<div class="card"><h2 style="margin-top:0">AI settings</h2>
    <p class="muted">Bring your own AI. Mendel works with your own Claude API key, or with any OpenAI-compatible provider: OpenAI,
    Google Gemini, Mistral, OpenRouter, Groq, or a model running on this computer with Ollama or LM Studio. Keys are kept in
    Mendel's data folder on this computer (readable only by you) and sent only to that provider.</p>
    <div class="seg" role="radiogroup" aria-label="Provider">${Object.entries(st.providers).map(([id, x]) => `<label><input type="radio" name="ai-prov" value="${esc(id)}" ${id === st.provider ? 'checked' : ''}><span>${esc(x.label)}${x.ready ? ' ✓' : ''}</span></label>`).join('')}</div>
    <form id="ai-anthropic" class="ai-form" ${st.provider === 'anthropic' ? '' : 'hidden'}>
      <p>Claude by Anthropic, with web search for the literature, effort levels and progress notes. ${a.missing ? '' : esc(keyLine(a.key))}</p>
      ${a.missing ? `<div class="callout warn">${esc(a.problem)}</div>` : `
      <label class="k" for="ai-key">Anthropic API key</label>
      <div class="row"><input type="password" id="ai-key" autocomplete="off" spellcheck="false" placeholder="sk-ant-…" style="flex:1;min-width:240px">
        <button class="btn">Save and use Claude</button>${a.key?.source === 'saved' ? '<button type="button" class="btn ghost" data-forget="anthropic">Remove saved key</button>' : ''}</div>
      <p class="muted small">Create a key in the Claude Console (API keys). Usage is billed to that API account; the Ask page shows the cost of each answer.</p>`}
    </form>
    <form id="ai-openai" class="ai-form" ${st.provider === 'openai' ? '' : 'hidden'}>
      <p>Any provider that offers the OpenAI-compatible chat API with tool calling. ${o.base_url ? esc(keyLine(o.key)) : ''}</p>
      <div class="row"><label class="k" for="ai-preset">Provider</label><select id="ai-preset"><option value="">Choose…</option>${(o.presets || []).map(x => `<option value="${esc(x.base_url)}">${esc(x.label)}</option>`).join('')}</select></div>
      <label class="k" for="ai-base">API address</label><input id="ai-base" type="text" value="${esc(o.base_url || '')}" placeholder="https://api.openai.com/v1" style="width:100%">
      <label class="k" for="ai-okey">API key <span class="muted">(not needed for Ollama or LM Studio)</span></label><input id="ai-okey" type="password" autocomplete="off" spellcheck="false" placeholder="${o.key?.hint ? 'saved ' + esc(o.key.hint) + ' (leave empty to keep)' : ''}" style="width:100%">
      <label class="k" for="ai-models">Models <span class="muted">(comma-separated model ids; the first is the default)</span></label>
      <div class="row"><input id="ai-models" type="text" value="${esc((o.models || []).map(m => m.id).join(', '))}" style="flex:1;min-width:240px"><button type="button" class="btn ghost" id="ai-list">List the provider's models</button></div>
      <div id="ai-model-list" class="pill-tabs"></div>
      <p class="muted small">The model must support tool (function) calling. Literature comes from Mendel's own Europe PMC search; prices vary by provider, so answers show tokens instead of dollars.</p>
      <div class="row"><button class="btn">Save and use this provider</button>${o.base_url ? '<button type="button" class="btn ghost" data-forget="openai">Forget this provider</button>' : ''}</div>
    </form><p id="ai-msg" class="muted"></p></div>`;
  el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  const msg = t => { $('#ai-msg').textContent = t; };
  const save = async body => {
    try { const r = await api('/ai/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); toast(r.note || 'Saved'); route(); }
    catch (e) { msg(e.message); }
  };
  el.querySelectorAll('[name=ai-prov]').forEach(r => r.onchange = () => {
    $('#ai-anthropic').hidden = r.value !== 'anthropic'; $('#ai-openai').hidden = r.value !== 'openai';
    if (st.providers[r.value]?.ready) save({ provider: r.value });  // switch to an already set-up provider
  });
  const fa = $('#ai-anthropic');
  fa.onsubmit = e => { e.preventDefault(); const k = $('#ai-key'); if (k) save({ provider: 'anthropic', key: k.value.trim() }); };
  const fo = $('#ai-openai');
  $('#ai-preset').onchange = e => { if (e.target.value) $('#ai-base').value = e.target.value; };
  $('#ai-list').onclick = async () => {
    try {
      const r = await api('/ai/models', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider: 'openai', base_url: $('#ai-base').value.trim() }) });
      $('#ai-model-list').innerHTML = r.models.slice(0, 60).map(m => `<a href="#" data-model="${esc(m)}">${esc(m)}</a>`).join('') || '<span class="muted">The provider listed no models.</span>';
      $('#ai-model-list').querySelectorAll('[data-model]').forEach(a => a.onclick = ev => {
        ev.preventDefault(); const cur = $('#ai-models').value.split(',').map(x => x.trim()).filter(Boolean);
        if (!cur.includes(a.dataset.model)) $('#ai-models').value = [...cur, a.dataset.model].join(', ');
      });
    } catch (e) { msg(e.message); }
  };
  fo.onsubmit = e => { e.preventDefault(); save({ provider: 'openai', base_url: $('#ai-base').value.trim(), key: $('#ai-okey').value.trim(), models: $('#ai-models').value }); };
  el.querySelectorAll('[data-forget]').forEach(b => b.onclick = async () => {
    if (!confirm('Remove this provider\'s saved settings and key from Mendel?')) return;
    try { await api(`/ai/settings?provider=${b.dataset.forget}`, { method: 'DELETE' }); toast('Removed'); route(); } catch (e) { msg(e.message); }
  });
}

// ------------------------------------------------------------------ boot

refreshGenomes().then(route).catch(e => { main().innerHTML = `<div class="callout bad">Cannot reach the Mendel server: ${esc(e.message)}</div>`; });
api('/ai/status').then(s => { state.aiStatus ||= s; renderAccess(); }).catch(() => {});  // Ask AI's consent is per provider
