// src/api.js: with a sign-in token set, every call to the API carries it, and a refusal is reported.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from './api.js';
import { clearCanvas, fakeCanvas, readText } from './test/canvas.js';

const ok = (body = {}) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
const photo = () => new File(['x'], 'f.jpg', { type: 'image/jpeg' });

beforeEach(() => {
    globalThis.fetch = vi.fn(() => ok({ answer: '', sources: [] }));
    fakeCanvas();   // sendFeedback redraws its photo (lib/photo.js)
});
afterEach(() => { api.setAuthToken(null); api.onUnauthorized(null); clearCanvas(); });

const CALLS = {
    getMe: () => api.getMe(),
    detectFish: () => api.detectFish(photo()),
    identifyFish: () => api.identifyFish(photo(), null),
    sendFeedback: () => api.sendFeedback({ photo: photo(), correct: 'pinfish' }),
    sendChatMessage: () => api.sendChatMessage({ message: 'hi', species: null, history: [], location: null }),
    locatePhoto: () => api.locatePhoto(photo()),
    locate: () => api.locate({ jurisdiction: 'Florida' }),
    getSpecies: () => api.getSpecies('Florida'),
    getJurisdictions: () => api.getJurisdictions(),
};

describe('the sign-in token', () => {
    it.each(Object.keys(CALLS))('%s sends it', async (name) => {
        api.setAuthToken('tok');
        await CALLS[name]();
        const init = globalThis.fetch.mock.calls[0][1] || {};
        expect(init.headers?.Authorization).toBe('Bearer tok');
    });

    it('is left out when nobody is signed in', async () => {
        await api.getJurisdictions();
        expect(globalThis.fetch.mock.calls[0][1].headers.Authorization).toBeUndefined();
    });

    it('keeps the other headers', async () => {
        api.setAuthToken('tok');
        await api.locate({ jurisdiction: 'Florida' });
        expect(globalThis.fetch.mock.calls[0][1].headers).toMatchObject({ 'Content-Type': 'application/json', Authorization: 'Bearer tok' });
    });

    it('reports a refusal with its status and reason, then fails the call', async () => {
        const refused = vi.fn();
        api.onUnauthorized(refused);
        globalThis.fetch = vi.fn(() => Promise.resolve(new Response(JSON.stringify({ detail: 'Please sign in again' }), { status: 401 })));
        await expect(api.getJurisdictions()).rejects.toMatchObject({ status: 401 });
        expect(refused).toHaveBeenCalledWith(401, 'Please sign in again');
    });
});

describe('a species correction', () => {
    const phonePhoto = () => new File(['\xff\xd8 Exif GPSLatitude 27.9501 GPSLongitude -82.4579'], 'IMG_0412.jpg',
                                      { type: 'image/jpeg' });

    it('sends a re-encoded copy of the photo, never the original file with its GPS', async () => {
        await api.sendFeedback({ photo: phonePhoto(), predicted: 'red_drum', correct: 'black drum' });
        const form = globalThis.fetch.mock.calls[0][1].body;
        const sent = form.get('file');
        expect(sent.name).toBe('photo.jpg');
        expect(await readText(sent)).toBe('clean 2048x1536');
        expect(form.get('correct')).toBe('black drum');
    });

    it('sends nothing when the photo can’t be re-encoded', async () => {
        clearCanvas();   // jsdom: no createImageBitmap
        await expect(api.sendFeedback({ photo: phonePhoto(), correct: 'black drum' })).rejects.toThrow();
        expect(globalThis.fetch).not.toHaveBeenCalled();
    });
});
