// Reading the view from the page's address.
import { describe, expect, it } from 'vitest';
import { hashFor, routeFromHash } from './useRoute.js';

describe('routeFromHash', () => {
    it('reads each view, and treats anything else as the start screen', () => {
        expect(routeFromHash('#/explore')).toBe('explore');
        expect(routeFromHash('#/log')).toBe('log');
        expect(routeFromHash('#/chat')).toBe('chat');
        expect(routeFromHash('#log')).toBe('log');
        expect(routeFromHash('#/log?x=1')).toBe('log');
        expect(routeFromHash('')).toBe('start');
        expect(routeFromHash('#/')).toBe('start');
        expect(routeFromHash('#/nowhere')).toBe('start');
    });

    it('round-trips with hashFor', () => {
        for (const route of ['start', 'chat', 'explore', 'log']) expect(routeFromHash(hashFor(route))).toBe(route);
        expect(hashFor('start')).toBe('#/');
    });
});
