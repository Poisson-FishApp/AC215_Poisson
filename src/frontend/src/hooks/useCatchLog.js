// The catch log as state: add, edit, change a note, remove, and where it's kept.
//
// Signed in (account = the signed-in user): in the angler's account, through the API (/log, kept in
// Firestore), so it follows them to any device and nobody else on this one sees it. Changes show at
// once and are sent in the background; one the server refuses is undone, with a message. Catches
// already kept in this browser before signing in can be imported once.
//
// Not signed in: in this browser's localStorage (lib/catchLog.js).

import { useCallback, useEffect, useRef, useState } from 'react';
import * as api from '../api.js';
import { MAX_ENTRIES, loadLog, makeThumbnail, newId, saveLog, spotFields, spotFrom } from '../lib/catchLog.js';
import { localDate } from '../lib/format.js';

const IMPORTED_KEY = 'poisson-log-imported-';   // + account id: this browser's log was offered to it
const SAVE_FAILED = 'That change couldn’t be saved to your account. Please try again.';

function newestFirst(a, b) {
    return a.savedAt < b.savedAt ? 1 : a.savedAt > b.savedAt ? -1 : 0;
}

function importDone(accountId) {
    try { return localStorage.getItem(IMPORTED_KEY + accountId) === '1'; } catch { return true; }
}

function markImportDone(accountId) {
    try { localStorage.setItem(IMPORTED_KEY + accountId, '1'); } catch { /* blocked: offered again next time */ }
}

/** @param {{id: string}|null} account the signed-in user, or null for the browser's own log */
export default function useCatchLog(account = null) {
    const accountId = account && account.id ? account.id : null;
    const remote = Boolean(accountId);
    const [entries, setEntries] = useState(() => (remote ? [] : loadLog()));
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(remote);
    const [pendingImport, setPendingImport] = useState(0);   // catches in this browser not yet offered
    // The latest list, for changes made from async code (adding waits for the thumbnail)
    const latest = useRef(entries);
    // Catches of this page's conversations already logged (their keys restart on reload, so not saved)
    const [loggedKeys, setLoggedKeys] = useState(() => new Set());

    const show = useCallback((next) => {
        latest.current = next;
        setEntries(next);
    }, []);

    // Someone signed in or out: start over with that log (React's reset-on-change, during render)
    const [shownFor, setShownFor] = useState(accountId);
    if (shownFor !== accountId) {
        setShownFor(accountId);
        setEntries(accountId ? [] : loadLog());
        setLoading(Boolean(accountId));
        setPendingImport(0);
        setError('');
        setLoggedKeys(new Set());
    }
    // The ref follows what's shown (changes made here also set it at once, in commit)
    useEffect(() => { latest.current = entries; }, [entries]);

    // Load the account's log when someone signs in
    useEffect(() => {
        if (!accountId) return undefined;
        let cancelled = false;
        api.getLog().then((result) => {
            if (cancelled) return;
            show(result.entries || []);
            const local = loadLog();
            setPendingImport(local.length && !importDone(accountId) ? local.length : 0);
        }).catch((e) => {
            if (cancelled) return;
            console.error(e);
            setError('Your log couldn’t be loaded. Please try again in a moment.');
        }).finally(() => { if (!cancelled) setLoading(false); });
        return () => { cancelled = true; };
    }, [accountId, show]);

    // Keep a change: in the browser, or in the account (undone if the server refuses it)
    const commit = useCallback((next, send, undo) => {
        show(next);
        if (!remote) {
            try {
                saveLog(next);
                setError('');
            } catch {
                setError('Your browser couldn’t save the log. It stays until you close this page; download it to keep a copy.');
            }
            return Promise.resolve(true);
        }
        return send().then(() => { setError(''); return true; }).catch((e) => {
            console.error(e);
            show(undo(latest.current));
            setError(SAVE_FAILED);
            return false;
        });
    }, [remote, show]);

    /**
     * Log a catch. `fish`: {species, scientificName, confidence, corrected, ragKeys, place (a
     * LocationContext), photo (a File, a Blob or a data URL), catchKey}, and for a catch entered by
     * hand its `date`, `note` and `spot` ({latitude, longitude, spotSource} or null; left out, the
     * place's coordinates are used, if it has them). Resolves to the new entry.
     */
    const add = useCallback(async (fish) => {
        if (fish.catchKey != null) setLoggedKeys((keys) => new Set(keys).add(fish.catchKey));
        const photo = await makeThumbnail(fish.photo);
        const place = fish.place || null;
        const entry = {
            id: newId(),
            savedAt: new Date().toISOString(),
            species: fish.species,
            scientificName: fish.scientificName || null,
            confidence: fish.confidence ?? null,
            corrected: Boolean(fish.corrected),
            ragKeys: fish.ragKeys || [],
            date: fish.date || (place && place.catch_date) || localDate(),
            jurisdiction: place && place.kind !== 'none' ? place.jurisdiction : null,
            placeLabel: place ? place.label || place.jurisdiction : null,
            place: place && {
                jurisdiction: place.jurisdiction, kind: place.kind, nearest_state: place.nearest_state || null,
                label: place.label || null, catch_date: place.catch_date || null,
            },
            photo,
            note: (fish.note || '').trim(),
            ...spotFields(fish.spot !== undefined ? fish.spot : spotFrom(place)),
        };
        const saved = await commit([entry, ...latest.current].slice(0, MAX_ENTRIES),
            () => api.putLogEntry(entry),
            (list) => list.filter((e) => e.id !== entry.id));
        if (!saved && fish.catchKey != null) {
            setLoggedKeys((keys) => { const next = new Set(keys); next.delete(fish.catchKey); return next; });
        }
        return entry;
    }, [commit]);

    /**
     * Change an entry from the edit form: species, date, place, note, photo (a new File, the entry's
     * own data URL, or null to remove it) and spot (null removes it; left out, it's kept). A renamed
     * species drops the classifier's match and regulation keys, which belonged to the old name.
     */
    const edit = useCallback(async (id, fish) => {
        const old = latest.current.find((e) => e.id === id);
        if (!old) return null;
        const photo = fish.photo === old.photo ? old.photo : await makeThumbnail(fish.photo);
        const renamed = fish.species.trim().toLowerCase() !== (old.species || '').toLowerCase();
        const place = fish.place || null;
        const changes = {
            species: fish.species.trim(),
            date: fish.date || old.date,
            note: (fish.note || '').trim(),
            photo,
            jurisdiction: place && place.kind !== 'none' ? place.jurisdiction : null,
            placeLabel: place ? place.label || place.jurisdiction : null,
            place: place && { jurisdiction: place.jurisdiction, kind: place.kind, nearest_state: place.nearest_state || null,
                              label: place.label || null, catch_date: fish.date || old.date },
            ...(renamed ? { scientificName: null, confidence: null, corrected: true, ragKeys: [] } : {}),
            ...(fish.spot !== undefined ? spotFields(fish.spot) : {}),
        };
        await commit(latest.current.map((e) => (e.id === id ? { ...e, ...changes } : e)),
            () => api.patchLogEntry(id, changes),
            (list) => list.map((e) => (e.id === id ? old : e)));
        return { ...old, ...changes };
    }, [commit]);

    const update = useCallback((id, changes) => {
        const old = latest.current.find((e) => e.id === id);
        if (!old) return Promise.resolve(false);
        return commit(latest.current.map((e) => (e.id === id ? { ...e, ...changes } : e)),
            () => api.patchLogEntry(id, changes),
            (list) => list.map((e) => (e.id === id ? old : e)));
    }, [commit]);

    const remove = useCallback((id) => {
        const old = latest.current.find((e) => e.id === id);
        if (!old) return Promise.resolve(false);
        return commit(latest.current.filter((e) => e.id !== id),
            () => api.deleteLogEntry(id),
            (list) => [...list, old].sort(newestFirst));
    }, [commit]);

    /** Put a deleted entry back where it was (by when it was saved): undo. */
    const restore = useCallback((entry) => commit(
        [...latest.current.filter((e) => e.id !== entry.id), entry].sort(newestFirst),
        () => api.putLogEntry(entry),
        (list) => list.filter((e) => e.id !== entry.id),
    ), [commit]);

    /** Delete every catch: in the account when signed in, else in this browser. */
    const removeAll = useCallback(async () => {
        const old = latest.current;
        return commit([], () => api.deleteLog(), () => old);
    }, [commit]);

    /** Bring the catches kept in this browser into the account (those already there are skipped). */
    const importLocal = useCallback(async () => {
        if (!accountId) return 0;
        try {
            const result = await api.importLog(loadLog());
            markImportDone(accountId);
            setPendingImport(0);
            show(((await api.getLog()).entries) || []);
            setError('');
            return result.imported;
        } catch (e) {
            console.error(e);
            setError('Those catches couldn’t be brought into your account. Please try again.');
            return 0;
        }
    }, [accountId, show]);

    const dismissImport = useCallback(() => {
        if (accountId) markImportDone(accountId);
        setPendingImport(0);
    }, [accountId]);

    const isLogged = useCallback((catchKey) => loggedKeys.has(catchKey), [loggedKeys]);

    return { entries, error, loading, remote, pendingImport, add, edit, update, remove, restore, removeAll,
             importLocal, dismissImport, isLogged };
}
