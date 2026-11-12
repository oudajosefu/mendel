// The Ask AI answer renderer (md in web/app.js) on what models write: lists nested by indentation and numbered across
// blank lines, star alleles inside bold, tables, quotes, code, line breaks, and nothing unescaped. Run: node tests/md_check.js
'use strict';
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');

const src = fs.readFileSync(path.join(__dirname, '..', 'web', 'app.js'), 'utf8'), from = src.indexOf('const MD = ');
const md = vm.runInNewContext(`${src.match(/^const esc = .*$/m)[0]}\n${src.slice(from, src.indexOf('\n}\n', from) + 3)}\nmd`);
const a = (u, t) => `<a href="${u}" target="_blank" rel="noopener">${t}</a>`;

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
console.log('md: ok');
