// Markdown from model output (Ask AI's answers), escaped first: headings, lists (nested by indentation, numbered on from
// where they start, across blank lines), tables, quotes, code blocks, rules, bold, italics, code and http(s) links. A
// line break in a paragraph stays one: models do not hard-wrap, so a new line is meant (e.g. "**Gene:** …" lines).
// It returns HTML for dangerouslySetInnerHTML, so nothing the model writes reaches the page unescaped
// (tests/md_check.mjs checks both).

export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const MD = { item: /^( *)([-*+•]|(\d{1,9})[.)])[ \t]+(.*)$/, head: /^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$/,
  fence: /^ *(`{3,}|~{3,})/, rule: /^ {0,3}([-*_])( *\1){2,} *$/, quote: /^ *>/, row: /^ *\|.*\| *$/ };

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
    out.push(`<li>${blocks([m[4], ...sub.map(l => l.slice(Math.min(cut, ind(l))))]).join('').replace(/^<p>([\s\S]*?)<\/p>/, '$1')}</li>`);
    for (i = end; i < lines.length && !lines[i].trim();) i++;
  }
  out.push(ord ? '</ol>' : '</ul>');
  return i;
};

// the HTML of each block, in order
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
      out.push(`<blockquote>${blocks(q).join('')}</blockquote>`);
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
  return out;
};

// the top-level blocks, so an answer can place a chart between two of them
export const mdBlocks = src => blocks(String(src || '').replace(/\r\n?/g, '\n').replace(/\t/g, '    ').split('\n'));
export const md = src => mdBlocks(src).join('');
