// The Ask AI answer renderer (md in web/src/md.ts) on what models write: lists nested by indentation and numbered across
// blank lines, star alleles inside bold, tables, quotes, code, line breaks, and nothing unescaped; and the links from an
// answer to the chromosome view (web/src/places.ts): each gene and variant once, where it is meant. Run: node tests/md_check.ts
import assert from 'node:assert/strict';
import { md } from '../web/src/md.ts';
import { candidates, linkAnswer } from '../web/src/places.ts';
import type { Locus } from '../web/src/places.ts';

const a = (u: string, t: string) => `<a href="${u}" target="_blank" rel="noopener">${t}</a>`;

assert.equal(md('1. **CYP2C19*2**: one copy\n   - 38 reads\n     - GQ 99\n\n2. *17: not carried'),
  '<ol><li><b>CYP2C19*2</b>: one copy<ul><li>38 reads<ul><li>GQ 99</li></ul></li></ul></li><li>*17: not carried</li></ol>');
assert.equal(md('- a\n    - four spaces\n- b\n\n  more about b\n\nAfter'), '<ul><li>a<ul><li>four spaces</li></ul></li><li>b<p>more about b</p></li></ul><p>After</p>');
assert.equal(md('Text\n\n3. three\n- other'), '<p>Text</p><ol start="3"><li>three</li></ol><ul><li>other</li></ul>');
assert.equal(md('*1/*2, *italic* and ***both***'), '<p>*1/*2, <i>italic</i> and <b><i>both</i></b></p>');
assert.equal(md('**Gene:** A\n**Variant:** B'), '<p><b>Gene:</b> A<br><b>Variant:</b> B</p>');
assert.equal(md('## Title\n##### Small\n---'), '<h3>Title</h3><h4>Small</h4><hr>');
assert.equal(md('| a | b \\| c |\n|:-|-:|\n| 1 | 2 |'), '<div class="scroll"><table><thead><tr><th>a</th><th style="text-align:right">b | c</th></tr></thead>'
  + '<tbody><tr><td>1</td><td style="text-align:right">2</td></tr></tbody></table></div>');
assert.equal(md('> **Note:** x\n> - y\n\n```\n  <b>\n```'), '<blockquote><p><b>Note:</b> x</p><ul><li>y</li></ul></blockquote><pre><code>  &lt;b&gt;</code></pre>');
assert.equal(md('Claim [1](https://a.org/x_(y)) in [*Nature*](https://b.org)'), `<p>Claim <sup>${a('https://a.org/x_(y)', '1')}</sup> in ${a('https://b.org', '<i>Nature</i>')}</p>`);
assert.equal(md('<img src=x onerror=alert(1)> [x](javascript:alert(1)) <https://a.org/"x>'),
  `<p>&lt;img src=x onerror=alert(1)&gt; [x](javascript:alert(1)) ${a('https://a.org/&quot;x', 'https://a.org/&quot;x')}</p>`);
assert.equal(md('a\n\n{{figure 1}}\n\nb'), '<p>a</p><p>{{figure 1}}</p><p>b</p>');  // placeFigures swaps the figure's own paragraph

// the first mention of a gene or variant the AI looked up opens it on its chromosome: not "was" for the gene WAS, not
// code, a link's text or a heading, and not a second time (nor in a later run of the same answer)
const loci: Locus[] = [{ label: 'AR', kind: 'gene', chrom: 'X', start: 67544021, end: 67730619, band: 'q12' }, { label: 'WAS', kind: 'gene', chrom: 'X', start: 48683752, end: 48691427 },
  { label: 'rs2180439', kind: 'variant', chrom: '20', start: 22037575, end: 22037575, band: 'p11.22' }, { label: 'p.Phe508del', kind: 'variant', chrom: '7', start: 117559590, end: 117559593 }];
const said = new Set<string>(), linked = linkAnswer(md('## AR\nIt was `AR`, [AR](https://a.org), then *AR* and AR again, RS2180439 and <b>p.Phe508del</b>.'), loci, 'someone', said);
assert.deepEqual([...said], ['AR', 'rs2180439', 'p.Phe508del']);
assert.equal(linked.match(/<button /g)?.length, 3);
assert.ok(linked.includes('<i><button type="button" class="cv-chip plain" data-cv="gene:AR" data-cv-g="someone" data-cv-label="AR" title="AR: chromosome X q12. See it on the chromosome">AR</button></i> and AR again'));
assert.ok(linked.includes('data-cv="20:22037575"') && linked.includes('data-cv="7:117559590-117559593"') && linked.includes('&lt;b&gt;<button'));
assert.equal(linkAnswer('<p>AR once more</p>', loci, '', said), '<p>AR once more</p>');
assert.equal(linkAnswer('<p>AR</p>', [], '', new Set()), '<p>AR</p>');
// names the answer adds are looked up only when nothing is guessed: rsIDs, and gene symbols in italics (not in bold)
assert.deepEqual(candidates('*EDA2R*, ***PAX1***, *WNT10A*/*HDAC9* and *C9orf72*; **FH**, **CAD**, *not a gene*, *1/*2, rs4988235, rs2180439 and *AR*', loci),
  ['rs4988235', 'EDA2R', 'PAX1', 'WNT10A', 'HDAC9', 'C9orf72']);
console.log('md: ok');
