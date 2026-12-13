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
});
