// The chat panel's scrolling: a new answer too tall to fit is shown from its top (not its end), and the
// chat stays there while it's read; anything else follows the end. jsdom has no layout, so the sizes are faked.
import { render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import ChatPanel from './ChatPanel.jsx';

const CHAT = 1000;    // the messages' full height
const SHOWN = 300;    // the part in view

function convo(items) {
    return { items, busy: false, suggestions: [], send: vi.fn(), addPhoto: vi.fn(), answer: vi.fn(),
             changeLocation: vi.fn(), retry: vi.fn(), catches: [], activeKey: null, selectCatch: vi.fn() };
}

let lastRowTop;   // where the newest message starts, from the top of the chat's content
let scrollTo;

beforeEach(() => {
    scrollTo = vi.fn();
    Element.prototype.scrollTo = scrollTo;
    vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(CHAT);
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(SHOWN);
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function rect() {
        const top = this.classList.contains('row') ? lastRowTop : 0;
        return { top, bottom: top, left: 0, right: 0, width: 0, height: 0 };
    });
});

afterEach(() => vi.restoreAllMocks());

const question = { id: 1, type: 'user', text: 'Bag limit?' };
const answer = (text = 'Five a day [1].') => ({ id: 2, type: 'bot', text, answer: true, sources: [] });

describe('ChatPanel scrolling', () => {
    it('shows a tall new answer from its top', () => {
        lastRowTop = 400;
        const { rerender } = render(<ChatPanel convo={convo([question])} />);
        expect(scrollTo).toHaveBeenLastCalledWith({ top: CHAT, behavior: 'smooth' });   // the question: the end
        rerender(<ChatPanel convo={convo([question, answer()])} />);
        expect(scrollTo).toHaveBeenLastCalledWith({ top: 388, behavior: 'smooth' });    // its top, 12 px below the edge
    });

    it('goes to the end when the answer fits', () => {
        lastRowTop = 900;
        const { rerender } = render(<ChatPanel convo={convo([question])} />);
        rerender(<ChatPanel convo={convo([question, answer()])} />);
        expect(scrollTo).toHaveBeenLastCalledWith({ top: CHAT - SHOWN, behavior: 'smooth' });
    });

    it('stays on a tall answer when a card follows it, until the angler sends something', () => {
        lastRowTop = 400;
        const card = { id: 3, type: 'moreFish', remaining: 1 };
        const { rerender } = render(<ChatPanel convo={convo([question, answer()])} />);
        scrollTo.mockClear();
        rerender(<ChatPanel convo={convo([question, answer(), card])} />);
        expect(scrollTo).not.toHaveBeenCalled();
        rerender(<ChatPanel convo={convo([question, answer(), card, { id: 4, type: 'user', text: 'And trout?' }])} />);
        expect(scrollTo).toHaveBeenLastCalledWith({ top: CHAT, behavior: 'smooth' });
    });
});

describe('ChatPanel composer focus', () => {
    const pointer = (fine) => {
        window.matchMedia = vi.fn((query) => ({ matches: query === '(pointer: fine)' ? fine : false }));
    };
    afterEach(() => { delete window.matchMedia; });

    it('is ready for the next question with a mouse or trackpad', () => {
        pointer(true);
        lastRowTop = 0;
        render(<ChatPanel convo={convo([question])} />);
        expect(document.activeElement).toBe(document.querySelector('.composer textarea'));
    });

    it('waits for a tap on a touch screen, so no keyboard opens uninvited', () => {
        pointer(false);
        lastRowTop = 0;
        render(<ChatPanel convo={convo([question])} />);
        expect(document.activeElement).not.toBe(document.querySelector('.composer textarea'));
    });
});
