// The catch log when signed in: kept in the account through the API (mocked here), with changes
// shown at once and undone if the server refuses them, and this browser's log offered for import.
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import useCatchLog from './useCatchLog.js';
import * as api from '../api.js';

vi.mock('../api.js', () => ({
    getLog: vi.fn(), putLogEntry: vi.fn(), patchLogEntry: vi.fn(), deleteLogEntry: vi.fn(),
    deleteLog: vi.fn(), importLog: vi.fn(),
}));

const ANN = { id: 'acct-ann' };
const SAVED = { id: 's1', savedAt: '2026-11-08T10:00:00Z', species: 'Red drum', date: '2026-11-08', note: '' };
const LOCAL = { id: 'l1', savedAt: '2026-10-01T10:00:00Z', species: 'Scup', date: '2026-10-01', note: '' };

beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    api.getLog.mockResolvedValue({ entries: [SAVED] });
    api.putLogEntry.mockResolvedValue({});
    api.patchLogEntry.mockResolvedValue({});
    api.deleteLogEntry.mockResolvedValue({});
    api.deleteLog.mockResolvedValue({ deleted: 1 });
    api.importLog.mockResolvedValue({ imported: 1 });
});

async function signedIn(account = ANN) {
    const hook = renderHook(({ who }) => useCatchLog(who), { initialProps: { who: account } });
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    return hook;
}

describe('useCatchLog, signed in', () => {
    it('loads the account’s log, not this browser’s', async () => {
        localStorage.setItem('poisson-catch-log-v1', JSON.stringify([LOCAL]));
        const { result } = await signedIn();
        expect(result.current.remote).toBe(true);
        expect(result.current.entries).toEqual([SAVED]);
    });

    it('saves a new catch to the account, shown at once', async () => {
        const { result } = await signedIn();
        const entry = await act(() => result.current.add({ species: 'Pinfish', date: '2026-11-09', catchKey: 3 }));
        expect(api.putLogEntry).toHaveBeenCalledWith(expect.objectContaining({ id: entry.id, species: 'Pinfish' }));
        expect(result.current.entries.map((e) => e.species)).toEqual(['Pinfish', 'Red drum']);
        expect(result.current.isLogged(3)).toBe(true);
        expect(localStorage.getItem('poisson-catch-log-v1')).toBeNull();   // nothing kept in the browser
    });

    it('undoes a save the server refuses, and says so', async () => {
        api.putLogEntry.mockRejectedValue(Object.assign(new Error('Log failed: 503'), { status: 503 }));
        const { result } = await signedIn();
        await act(() => result.current.add({ species: 'Pinfish', catchKey: 3 }));
        expect(result.current.entries).toEqual([SAVED]);
        expect(result.current.isLogged(3)).toBe(false);
        expect(result.current.error).toMatch(/couldn’t be saved/);
    });

    it('sends edits, notes and deletes; a refused one comes back', async () => {
        const { result } = await signedIn();
        await act(() => result.current.update('s1', { note: 'released' }));
        expect(api.patchLogEntry).toHaveBeenCalledWith('s1', { note: 'released' });
        expect(result.current.entries[0].note).toBe('released');

        api.deleteLogEntry.mockRejectedValueOnce(new Error('Log failed: 503'));
        await act(() => result.current.remove('s1'));
        expect(result.current.entries.map((e) => e.id)).toEqual(['s1']);   // back
        await act(() => result.current.remove('s1'));
        expect(api.deleteLogEntry).toHaveBeenLastCalledWith('s1');
        expect(result.current.entries).toEqual([]);
        await act(() => result.current.restore({ ...SAVED, note: 'released' }));
        expect(api.putLogEntry).toHaveBeenLastCalledWith(expect.objectContaining({ id: 's1' }));
    });

    it('deletes the whole log', async () => {
        const { result } = await signedIn();
        await act(() => result.current.removeAll());
        expect(api.deleteLog).toHaveBeenCalled();
        expect(result.current.entries).toEqual([]);
    });

    it('offers this browser’s catches once, and imports them', async () => {
        localStorage.setItem('poisson-catch-log-v1', JSON.stringify([LOCAL]));
        const { result } = await signedIn();
        expect(result.current.pendingImport).toBe(1);
        api.getLog.mockResolvedValue({ entries: [SAVED, LOCAL] });
        await act(() => result.current.importLocal());
        expect(api.importLog).toHaveBeenCalledWith([LOCAL]);
        expect(result.current.entries.map((e) => e.id)).toEqual(['s1', 'l1']);
        expect(result.current.pendingImport).toBe(0);
        // Not offered again to this account
        const again = await signedIn();
        expect(again.result.current.pendingImport).toBe(0);
    });

    it('can decline the import, for good', async () => {
        localStorage.setItem('poisson-catch-log-v1', JSON.stringify([LOCAL]));
        const { result } = await signedIn();
        act(() => result.current.dismissImport());
        expect(result.current.pendingImport).toBe(0);
        expect(api.importLog).not.toHaveBeenCalled();
        expect((await signedIn()).result.current.pendingImport).toBe(0);
        expect((await signedIn({ id: 'acct-bob' })).result.current.pendingImport).toBe(1);   // another account: offered
    });

    it('says so when the log can’t be loaded', async () => {
        api.getLog.mockRejectedValue(new Error('Log failed: 503'));
        const { result } = await signedIn();
        expect(result.current.error).toMatch(/couldn’t be loaded/);
    });

    it('switches to this browser’s log on signing out', async () => {
        localStorage.setItem('poisson-catch-log-v1', JSON.stringify([LOCAL]));
        const hook = await signedIn();
        hook.rerender({ who: null });
        await waitFor(() => expect(hook.result.current.remote).toBe(false));
        expect(hook.result.current.entries).toEqual([LOCAL]);
    });
});
