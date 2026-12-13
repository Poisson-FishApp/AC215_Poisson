// The sign-in hook's helpers: reading Google's token, and when sign-in is on.
import { afterEach, describe, expect, it } from 'vitest';
import { fakeToken } from '../test/tokens.js';
import { clientId, decodeToken, userFromToken } from './useAuth.js';

const NOW = Date.UTC(2026, 11, 8, 12, 0, 0);
const HOUR = 3600;

describe('decodeToken', () => {
    it('reads the claims, accents included', () => {
        const token = fakeToken({ email: 'a@b.c', name: 'José Peña' });
        expect(decodeToken(token)).toEqual({ email: 'a@b.c', name: 'José Peña' });
    });

    it('gives null for anything that is not a JWT', () => {
        expect(decodeToken('nonsense')).toBeNull();
        expect(decodeToken('a.%%%.c')).toBeNull();
    });
});

describe('userFromToken', () => {
    it('gives the user while the token has more than a minute left', () => {
        const token = fakeToken({ sub: '123', email: 'a@b.c', name: 'An Angler', picture: 'p.png', exp: NOW / 1000 + HOUR });
        expect(userFromToken(token, NOW)).toEqual({
            id: '123', email: 'a@b.c', name: 'An Angler', picture: 'p.png', expiresAt: NOW + HOUR * 1000,
        });
    });

    it('falls back to the email for the name', () => {
        const token = fakeToken({ email: 'a@b.c', exp: NOW / 1000 + HOUR });
        expect(userFromToken(token, NOW).name).toBe('a@b.c');
    });

    it('refuses a token that is expired or about to be', () => {
        expect(userFromToken(fakeToken({ email: 'a@b.c', exp: NOW / 1000 - 1 }), NOW)).toBeNull();
        expect(userFromToken(fakeToken({ email: 'a@b.c', exp: NOW / 1000 + 30 }), NOW)).toBeNull();
        expect(userFromToken(fakeToken({ email: 'a@b.c' }), NOW)).toBeNull();
        expect(userFromToken(null, NOW)).toBeNull();
    });
});

describe('clientId', () => {
    afterEach(() => { delete window.POISSON_GOOGLE_CLIENT_ID; });

    it('is empty, so sign-in is off, unless config.js sets it', () => {
        expect(clientId()).toBe('');
        window.POISSON_GOOGLE_CLIENT_ID = 'client-123';
        expect(clientId()).toBe('client-123');
    });
});
