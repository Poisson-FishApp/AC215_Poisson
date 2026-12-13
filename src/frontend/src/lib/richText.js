// The bot's answers are plain text from the LLM, often with light Markdown (**bold**, "* " bullets)
// and citations like [1], [1][4] or [1, 2]. parseRichText turns that into blocks of inline pieces,
// which RichText renders as React elements (never as HTML, so nothing in an answer can inject markup).

const BULLET_RE = /^\s*(?:[*•-])\s+(.*)$/;
const NUMBERED_RE = /^\s*\d+[.)]\s+(.*)$/;
// **bold**, *italic* / _italic_, or a citation group
const INLINE_RE = /\*\*(.+?)\*\*|(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)|(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)|\[(\d+(?:\s*,\s*\d+)*)\]/g;

/** Inline pieces of one line: {type: 'text' | 'bold' | 'italic', text} or {type: 'cite', numbers}. */
export function parseInline(text) {
    const pieces = [];
    let last = 0;
    for (const match of text.matchAll(INLINE_RE)) {
        const between = text.slice(last, match.index);
        const previous = pieces[pieces.length - 1];
        if (match[4] !== undefined && previous && previous.type === 'cite' && !between.trim()) {
            // [1][4] or [1] [4]: one group of citations
            previous.numbers.push(...match[4].split(/\s*,\s*/).map(Number));
            last = match.index + match[0].length;
            continue;
        }
        if (match.index > last) pieces.push({ type: 'text', text: between });
        if (match[1] !== undefined) pieces.push({ type: 'bold', text: match[1] });
        else if (match[2] !== undefined) pieces.push({ type: 'italic', text: match[2] });
        else if (match[3] !== undefined) pieces.push({ type: 'italic', text: match[3] });
        else pieces.push({ type: 'cite', numbers: match[4].split(/\s*,\s*/).map(Number) });
        last = match.index + match[0].length;
    }
    if (last < text.length) pieces.push({ type: 'text', text: text.slice(last) });
    return pieces;
}

/**
 * Blocks of an answer: {type: 'p', lines: [pieces, ...]} for a paragraph (its lines kept apart),
 * {type: 'ul' | 'ol', items: [pieces, ...]} for a list. Blank lines separate paragraphs.
 */
export function parseRichText(text) {
    const blocks = [];
    let current = null;
    const close = () => { current = null; };

    for (const line of (text || '').split(/\r?\n/)) {
        if (!line.trim()) { close(); continue; }
        const bullet = line.match(BULLET_RE);
        const numbered = !bullet && line.match(NUMBERED_RE);
        const listType = bullet ? 'ul' : numbered ? 'ol' : null;
        if (listType) {
            if (!current || current.type !== listType) {
                current = { type: listType, items: [] };
                blocks.push(current);
            }
            current.items.push(parseInline((bullet || numbered)[1]));
            continue;
        }
        // A heading-ish line ("## Size limits"): shown bold
        const heading = line.match(/^\s*#{1,6}\s+(.*)$/);
        const pieces = heading ? [{ type: 'bold', text: heading[1] }] : parseInline(line.trim());
        if (!current || current.type !== 'p') {
            current = { type: 'p', lines: [] };
            blocks.push(current);
        }
        current.lines.push(pieces);
    }
    return blocks;
}
