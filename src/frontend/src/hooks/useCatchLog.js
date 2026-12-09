// The catch log as state: add, change a note, remove, and how it's saved (lib/catchLog.js).

import { useCallback, useRef, useState } from 'react';
import { MAX_ENTRIES, loadLog, makeThumbnail, newId, saveLog } from '../lib/catchLog.js';

export default function useCatchLog() {
    const [entries, setEntries] = useState(loadLog);
    const [error, setError] = useState('');
    // The latest list, for changes made from async code (adding waits for the thumbnail)
    const latest = useRef(entries);
    // Catches of this page's conversations already logged (their keys restart on reload, so not saved)
    const [loggedKeys, setLoggedKeys] = useState(() => new Set());

    // Save, and say so when the browser won't (full, or a private window that blocks storage)
    const commit = useCallback((next) => {
        latest.current = next;
        try {
            saveLog(next);
            setError('');
        } catch {
            setError('Your browser couldn’t save the log. It stays until you close this page; download it to keep a copy.');
        }
        setEntries(next);
    }, []);

    /**
     * Log a catch. `fish`: {species, scientificName, confidence, corrected, ragKeys, place (a
     * LocationContext), photo (a File or Blob), catchKey}. Resolves to the new entry.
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
            date: (place && place.catch_date) || new Date().toISOString().slice(0, 10),
            jurisdiction: place && place.kind !== 'none' ? place.jurisdiction : null,
            placeLabel: place ? place.label || place.jurisdiction : null,
            place: place && {
                jurisdiction: place.jurisdiction, kind: place.kind, nearest_state: place.nearest_state || null,
                label: place.label || null, catch_date: place.catch_date || null,
            },
            photo,
            note: '',
        };
        commit([entry, ...latest.current].slice(0, MAX_ENTRIES));
        return entry;
    }, [commit]);

    const update = useCallback((id, changes) => {
        commit(latest.current.map((e) => (e.id === id ? { ...e, ...changes } : e)));
    }, [commit]);

    const remove = useCallback((id) => {
        commit(latest.current.filter((e) => e.id !== id));
    }, [commit]);

    /** Put a deleted entry back where it was (by when it was saved): undo. */
    const restore = useCallback((entry) => {
        const next = [...latest.current.filter((e) => e.id !== entry.id), entry]
            .sort((a, b) => (a.savedAt < b.savedAt ? 1 : a.savedAt > b.savedAt ? -1 : 0));
        commit(next);
    }, [commit]);

    const isLogged = useCallback((catchKey) => loggedKeys.has(catchKey), [loggedKeys]);

    return { entries, error, add, update, remove, restore, isLogged };
}
