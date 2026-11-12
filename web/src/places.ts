// Where the genes and variants that an Ask AI answer names are. Mendel sends the places of what the AI looked up with
// each tool result (`loci`, mendel/ai.py); here the first mention of each in the answer becomes a button that opens it
// in the chromosome view, and the names the answer adds from the literature are picked out to be looked up. Strings in
// and out, as in md.ts, whose HTML this works on (tests/md_check.ts checks both).
import { esc } from './md.ts';

// a gene or variant an Ask AI tool result placed (`loci`, mendel/ai.py)
export interface Locus { label: string; kind: string; chrom: string; start: number; end: number; band?: string | null }

// a place as something the chromosome view opens (see Chip in chromosomes.tsx), and in words
export const targetOf = (l: Locus): string => l.kind === 'gene' ? `gene:${l.label}` : `${l.chrom}:${l.start}${l.end > l.start ? `-${l.end}` : ''}`;
export const whereOf = (l: Locus): string => `${l.label}: chromosome ${l.chrom}${l.band ? ` ${l.band}` : ''}`;

// The answer's HTML with the first mention of each place turned into a button: in its text, not in links, code or
// headings. who: whose genome it opens; done: the labels linked so far (an answer is drawn in runs between its figures),
// which is also what the map under the answer lists. A gene must be written as its symbol is, capitals and all: WAS is a
// gene and "was" is not.
// ponytail: a symbol that is also an abbreviation (AR, MAF, HR) is linked in either sense once a look-up returned that
// gene; if that proves common, ask for italics for those wherever the answer italicises its genes.
export function linkAnswer(html: string, loci: Locus[] | null | undefined, who: string, done: Set<string>): string {
  const by = new Map((loci || []).filter(l => l.label?.length > 1).map(l => [l.label.toLowerCase(), l]));
  if (!by.size) return html;
  const names = [...by.keys()].sort((a, b) => b.length - a.length).map(k => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const rx = new RegExp(`(^|[^A-Za-z0-9_-])(${names.join('|')})(?![A-Za-z0-9_-])`, 'gi');
  let skip = 0;
  return html.replace(/(<\/?(?:a|code|pre|button|h3|h4)\b[^>]*>)|(<[^>]+>)|([^<]+)/g, (m, tag, other, text) => {
    if (tag) { skip += tag[1] === '/' ? -1 : 1; return m; }
    if (other || skip > 0) return m;
    return text.replace(rx, (mm: string, pre: string, word: string) => {
      const l = by.get(word.toLowerCase());
      if (!l || (l.kind === 'gene' && word !== l.label) || done.has(l.label)) return mm;
      done.add(l.label);
      // word is the answer's own text, escaped by md() already
      return `${pre}<button type="button" class="cv-chip plain" data-cv="${esc(targetOf(l))}"${who ? ` data-cv-g="${esc(who)}"` : ''} data-cv-label="${esc(l.label)}" title="${esc(whereOf(l))}. See it on the chromosome">${word}</button>`;
    });
  });
}

// Names in an answer that might be genes or variants but were not among what the AI looked up: rsIDs, and words in
// italics shaped like gene symbols (the convention, and what the AI is asked to do; bold is not enough, since a bold FH
// or CAD is more often a condition than the gene of that name). The knowledge base then says which are real, so nothing
// is guessed.
export function candidates(answer: string | null | undefined, loci: Locus[] | null | undefined): string[] {
  const text = answer || '', have = new Set((loci || []).map(l => l.label.toLowerCase())), out = new Set<string>();
  for (const m of text.matchAll(/\brs\d{3,}\b/gi)) out.add(m[0].toLowerCase());
  for (const m of text.matchAll(/(^|[^*\w])(\*\*\*|\*)([A-Z](?:[A-Z0-9-]|orf){1,11}(?:\/[A-Z](?:[A-Z0-9-]|orf){1,11})*)\2(?![*\w])/g)) for (const w of m[3].split('/')) out.add(w);
  return [...out].filter(w => !have.has(w.toLowerCase())).slice(0, 120);
}
