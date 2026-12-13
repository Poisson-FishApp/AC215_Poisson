// The catch log hook: adding a catch entered by hand, and editing one.
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import useCatchLog from './useCatchLog.js';

const FLORIDA = { jurisdiction: 'Florida', kind: 'state', nearest_state: 'Florida', label: 'Florida' };

beforeEach(() => localStorage.clear());

describe('useCatchLog', () => {
    it('adds a catch entered by hand with its own date and note, and keeps a log photo as it is', async () => {
        const { result } = renderHook(() => useCatchLog());
        await act(() => result.current.add({ species: 'Sheepshead', date: '2026-12-01', note: ' pier ',
                                             place: FLORIDA, photo: 'data:image/jpeg;base64,xx' }));
        expect(result.current.entries[0]).toMatchObject({
            species: 'Sheepshead', date: '2026-12-01', note: 'pier', jurisdiction: 'Florida',
            photo: 'data:image/jpeg;base64,xx',
        });
        expect(JSON.parse(localStorage.getItem('poisson-catch-log-v1'))).toHaveLength(1);
    });

    it('edits a catch; a new species name drops the old match and regulation keys', async () => {
        const { result } = renderHook(() => useCatchLog());
        const entry = await act(() => result.current.add({ species: 'Red drum', confidence: 0.9, ragKeys: ['red_drum'],
                                                            place: { ...FLORIDA, catch_date: '2026-11-08' } }));
        await act(() => result.current.edit(entry.id, { species: 'Red drum', date: '2026-11-09', note: 'kept',
                                                         place: null, photo: null }));
        expect(result.current.entries[0]).toMatchObject({ species: 'Red drum', date: '2026-11-09', note: 'kept',
                                                          confidence: 0.9, ragKeys: ['red_drum'], jurisdiction: null });
        await act(() => result.current.edit(entry.id, { species: 'Black drum', date: '2026-11-09', note: 'kept',
                                                         place: FLORIDA, photo: null }));
        expect(result.current.entries[0]).toMatchObject({ species: 'Black drum', confidence: null, ragKeys: [],
                                                          corrected: true, jurisdiction: 'Florida' });
    });

    it('keeps the spot: from the place’s coordinates, or as given; an edit keeps or clears it', async () => {
        const { result } = renderHook(() => useCatchLog());
        // From the chat: the photo's GPS, in the place
        const fromPhoto = await act(() => result.current.add({ species: 'Red drum', place: {
            ...FLORIDA, latitude: 27.950123, longitude: -82.457891, source: 'photo' } }));
        expect(fromPhoto).toMatchObject({ latitude: 27.9501, longitude: -82.4579, spotSource: 'photo' });
        // Picked on the form's map; and a place chosen from the list, with no spot
        const pinned = await act(() => result.current.add({ species: 'Snook', place: FLORIDA,
                                                             spot: { latitude: 26.1, longitude: -81.8, spotSource: 'pin' } }));
        expect(pinned).toMatchObject({ latitude: 26.1, longitude: -81.8, spotSource: 'pin' });
        const none = await act(() => result.current.add({ species: 'Pinfish', place: FLORIDA }));
        expect(none).toMatchObject({ latitude: null, longitude: null, spotSource: null });

        const edit = (changes) => act(() => result.current.edit(pinned.id, {
            species: 'Snook', date: '2026-11-09', note: '', place: FLORIDA, photo: null, ...changes }));
        await edit({});   // no spot given: kept
        expect(result.current.entries.find((e) => e.id === pinned.id)).toMatchObject({ latitude: 26.1, spotSource: 'pin' });
        await edit({ spot: null });
        expect(result.current.entries.find((e) => e.id === pinned.id)).toMatchObject({ latitude: null, spotSource: null });
    });
});
