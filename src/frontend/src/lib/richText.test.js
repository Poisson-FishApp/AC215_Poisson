import { describe, expect, it } from 'vitest';
import { parseInline, parseRichText } from './richText.js';

describe('parseInline', () => {
    it('finds bold text and citations', () => {
        expect(parseInline('**Minimum size:** 14 inches [1][3]')).toEqual([
            { type: 'bold', text: 'Minimum size:' },
            { type: 'text', text: ' 14 inches ' },
            { type: 'cite', numbers: [1, 3] },   // side by side: one group
        ]);
    });
    it('keeps citations apart when text comes between them', () => {
        expect(parseInline('5 a day [1] [2], 14 inches [1]')).toEqual([
            { type: 'text', text: '5 a day ' },
            { type: 'cite', numbers: [1, 2] },
            { type: 'text', text: ', 14 inches ' },
            { type: 'cite', numbers: [1] },
        ]);
    });
    it('reads grouped citations', () => {
        expect(parseInline('Closed in May [1, 2].')).toEqual([
            { type: 'text', text: 'Closed in May ' },
            { type: 'cite', numbers: [1, 2] },
            { type: 'text', text: '.' },
        ]);
    });
    it('leaves lone asterisks and snake_case alone', () => {
        expect(parseInline('5 * 3 and red_snapper')).toEqual([{ type: 'text', text: '5 * 3 and red_snapper' }]);
    });
});

describe('parseRichText', () => {
    it('splits paragraphs and bullet lists', () => {
        const blocks = parseRichText('Here are the rules:\n* Size: 12 in [1]\n* Bag: 5\n\nCheck locally.');
        expect(blocks.map((b) => b.type)).toEqual(['p', 'ul', 'p']);
        expect(blocks[1].items).toHaveLength(2);
    });
    it('keeps single line breaks inside a paragraph', () => {
        const [block] = parseRichText('Line one\nLine two');
        expect(block.lines).toHaveLength(2);
    });
    it('handles numbered lists and bullets made with •', () => {
        expect(parseRichText('1. First\n2. Second').map((b) => b.type)).toEqual(['ol']);
        expect(parseRichText('• Bass: 80%\n• Perch: 10%')[0].items).toHaveLength(2);
    });
    it('copes with empty answers', () => {
        expect(parseRichText('')).toEqual([]);
        expect(parseRichText(null)).toEqual([]);
    });
});
