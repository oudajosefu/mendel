// Markdown from model output (Ask AI's answers), escaped first: headings, lists (nested by indentation, numbered on from
// where they start, across blank lines), tables, quotes, code blocks, rules, bold, italics, code and http(s) links. A
// line break in a paragraph stays one: models do not hard-wrap, so a new line is meant (e.g. "**Gene:** …" lines).
// It returns HTML for dangerouslySetInnerHTML, so nothing the model writes reaches the page unescaped
// (tests/md_check.ts checks both).

const ENTITY: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const esc = (s: unknown): string => String(s ?? '').replace(/[&<>"']/g, c => ENTITY[c]);

const MD = { item: /^( *)([-*+•]|(\d{1,9})[.)])[ \t]+(.*)$/, head: /^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$/,
  fence: /^ *(`{3,}|~{3,})/, rule: /^ {0,3}([-*_])( *\1){2,} *$/, quote: /^ *>/, row: /^ *\|.*\| *$/ };

// The AI's explanation of a number or a term where it stands (mendel/ai.py asks for one for every statistic):
// [[text|what it means here]] or [[text|what it means|Wikipedia article]]. It becomes a mark (.gl) that shows the
// explanation in the glossary card (GlossCard in ui.tsx). One still being written, at the end of a streaming answer, is
// drawn as far as it goes; [[text]] is its text.
export const NOTE = /\[\[([^[\]|\n]+)(?:\|([^[\]|\n]*))?(?:\|([^[\]|\n]*))?(\]\]|$)/g;

const emph = (s: string): string => s
  .replace(/\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*/g, '<b><i>$1</i></b>')
  .replace(/(\*\*|__)(?=\S)(.+?)(?<=\S)\1/g, '<b>$2</b>')  // **CYP2C19*2** too: star alleles inside bold
  .replace(/(^|[\s(;[])\*(?=\S)([^*\n]*\S)\*(?=[\s).,;:!?&\]]|$)/g, '$1<i>$2</i>');  // never *1/*2
const inline = (t: string): string => {
  const kept: string[] = [], keep = (s: string) => `\u0000${kept.push(s) - 1}\u0000`, back = (s: string) => s.replace(/\u0000(\d+)\u0000/g, (_, i) => kept[i]);
  const attr = (s = '') => back(emph(s)).replace(/<[^>]*>/g, '').trim();  // escaped already; *italics* and code as plain text
  return back(emph(esc(t)
    .replace(/\\`|`([^`]+)`/g, (_, c) => keep(c === undefined ? '`' : `<code>${c}</code>`))  // \` is a backtick; code is literal
    .replace(/\\([\\`*_{}[\]()#+.!|~-])/g, (_, c) => keep(c))  // \* etc.: a literal character
    .replace(/&lt;(https?:\/\/\S+?)&gt;/g, (_, u) => keep(`<a href="${u}" target="_blank" rel="noopener">${u}</a>`))
    .replace(NOTE, (_, text, why, wiki) => {
      const s = back(emph(text));
      return keep(why == null ? s : `<button type="button" class="gl" data-gl="${attr(why)}"${attr(wiki) ? ` data-gl-wiki="${attr(wiki)}"` : ''}>${s}</button>`);
    }))
    .replace(/\[([^\]]+)\]\((https?:\/\/(?:[^\s()]|\([^\s()]*\))+)\)/g, (_, t, u) => /^\d+$/.test(t)
      ? `<sup><a href="${u}" target="_blank" rel="noopener">${t}</a></sup>` : `<a href="${u}" target="_blank" rel="noopener">${t}</a>`));
};
const ind = (l: string): number => l.length - l.trimStart().length;
// a row's cells: split at each | that is not escaped and not inside a [[text|explanation]]
const cells = (l: string): string[] => l.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|(?![^[]*\]\])/).map(c => c.trim());
const table = ([head, delim, ...rest]: string[]): string => {  // GFM: the second row sets each column's alignment
  const al = /^ *\|? *:?-+:? *(\| *:?-+:? *)*\|? *$/.test(delim || '') ? cells(delim).map(c => c.endsWith(':') ? c.startsWith(':') ? 'center' : 'right' : '') : null;
  const tr = (tag: string, r: string) => `<tr>${cells(r).map((c, k) => `<${tag}${al?.[k] ? ` style="text-align:${al[k]}"` : ''}>${inline(c)}</${tag}>`).join('')}</tr>`;
  return `<div class="scroll"><table><thead>${tr('th', head)}</thead><tbody>${(al ? rest : [delim, ...rest].filter(Boolean)).map(r => tr('td', r)).join('')}</tbody></table></div>`;
};
const starts = (l: string): boolean => Object.values(MD).some(rx => rx.test(l));  // a line that ends a paragraph

// a list: each item runs on over every line indented past its marker (more paragraphs, nested lists), and is
// parsed again without that indent; its first paragraph stays bare, so a tight list stays tight
const list = (lines: string[], i: number, out: string[]): number => {
  const ord = lines[i].match(MD.item)![3];  // the caller matched MD.item
  out.push(ord ? `<ol${+ord !== 1 ? ` start="${+ord}"` : ''}>` : '<ul>');
  for (let m: RegExpMatchArray | null; i < lines.length && (m = lines[i].match(MD.item)) && !m[3] === !ord;) {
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
const blocks = (lines: string[]): string[] => {
  const out: string[] = [];
  for (let i = 0, m: RegExpMatchArray | null; i < lines.length;) {
    const l = lines[i];
    if (!l.trim()) i++;
    else if ((m = l.match(MD.fence))) {  // to the closing fence, or to the end while the answer streams
      const code: string[] = [], end = new RegExp(`^ *${m[1][0]}{${m[1].length},} *$`);
      while (++i < lines.length && !end.test(lines[i])) code.push(lines[i].slice(Math.min(ind(l), ind(lines[i]))));
      i++;
      out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
    } else if ((m = l.match(MD.head))) { const h = m[1].length < 3 ? 3 : 4; out.push(`<h${h}>${inline(m[2])}</h${h}>`); i++; }
    else if (MD.rule.test(l)) { out.push('<hr>'); i++; }
    else if (MD.quote.test(l)) {
      const q: string[] = [];
      for (; i < lines.length && MD.quote.test(lines[i]); i++) q.push(lines[i].replace(/^ *> ?/, ''));
      out.push(`<blockquote>${blocks(q).join('')}</blockquote>`);
    } else if (MD.row.test(l)) {
      const rows: string[] = [];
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
export const mdBlocks = (src: string | null | undefined): string[] => blocks(String(src || '').replace(/\r\n?/g, '\n').replace(/\t/g, '    ').split('\n'));
export const md = (src: string | null | undefined): string => mdBlocks(src).join('');
