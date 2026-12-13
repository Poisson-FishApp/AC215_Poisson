// My catch log: every catch saved, newest first: in the angler's account when signed in (it follows
// them to any device), else in this browser (hooks/useCatchLog.js). A catch is saved from the
// identify screen or a chat about a species ("Add to my log"), or entered here by hand (Log a catch),
// photo optional. Each one can be edited, given a note, deleted (with undo), or asked about again,
// and the log downloads as CSV. List | Map: the map (CatchMap.jsx) shows each catch's spot, which can be
// placed, moved or removed there, or picked on a map in the form.

import { lazy, Suspense, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import * as api from '../api.js';
import { formatDate, jurisdictionLabel, localDate, percent, placeLabel } from '../lib/format.js';
import { hasSpot, roundCoord, spotFields, spotFrom, summarize, toCsv } from '../lib/catchLog.js';
import {
    canLocate, deviceContext, isFresh, locationAccess, needsCheck, startDevicePosition,
} from '../lib/deviceLocation.js';
import PhotoPicker from './PhotoPicker.jsx';
import { ChatIcon, FishIcon, PinIcon } from './Icons.jsx';

// The maps bring Leaflet (~150 KB): loaded only when one is opened
const CatchMap = lazy(() => import('./CatchMap.jsx'));
const MapView = lazy(() => import('./MapView.jsx'));
const SPOT_NOTES = { photo: 'from your photo', phone: 'your current location', pin: 'placed on the map' };

const NOTE_SAVE_DELAY = 500;   // ms after the last keystroke

function download(entries) {
    const url = URL.createObjectURL(new Blob([toCsv(entries)], { type: 'text/csv' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `poisson-catch-log-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
}

/** Grow a text box with its text, so a note never hides behind a scroll bar. */
function autoGrow(el) {
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
}

/**
 * A catch's note. Shown as text; tapping it (or "Add note") opens a box that saves as you type, a
 * moment after the last keystroke, and right away when the box closes, the page is hidden (switching
 * apps on a phone) or the page closes, so nothing typed is lost.
 */
function Note({ entry, onNote, editing, setEditing }) {
    const [text, setText] = useState(entry.note || '');
    const [status, setStatus] = useState('');   // '' | 'saving' | 'saved'
    const saved = useRef(entry.note || '');
    const latest = useRef(text);
    const timer = useRef(null);
    const box = useRef(null);
    const report = useRef(onNote);
    useEffect(() => { report.current = onNote; }, [onNote]);

    const save = useCallback(() => {
        clearTimeout(timer.current);
        timer.current = null;
        const note = latest.current.trim();
        if (note === saved.current) return;
        saved.current = note;
        report.current(entry.id, note);
    }, [entry.id]);

    // Save what's typed when the page is hidden or closes, and when the note goes away
    useEffect(() => {
        const onHide = () => { if (document.visibilityState === 'hidden') save(); };
        window.addEventListener('pagehide', save);
        document.addEventListener('visibilitychange', onHide);
        return () => {
            window.removeEventListener('pagehide', save);
            document.removeEventListener('visibilitychange', onHide);
            save();
        };
    }, [save]);

    useEffect(() => {
        if (editing && box.current) {
            autoGrow(box.current);
            box.current.focus();
            const end = box.current.value.length;
            box.current.setSelectionRange(end, end);
        }
    }, [editing]);

    const change = (value) => {
        setText(value);
        latest.current = value;
        setStatus('saving');
        clearTimeout(timer.current);
        timer.current = setTimeout(() => {
            save();
            setStatus('saved');
        }, NOTE_SAVE_DELAY);
    };

    const close = () => {
        save();
        setStatus('');
        setEditing(false);
    };

    if (editing) {
        return (
            <div className="log-note-edit">
                <label className="visually-hidden" htmlFor={`note-${entry.id}`}>Note for {entry.species}</label>
                <textarea id={`note-${entry.id}`} ref={box} rows={2} maxLength={500} value={text}
                    placeholder="Length, weight, bait, released or kept…"
                    onChange={(e) => { change(e.target.value); autoGrow(e.target); }} onBlur={close}
                    onKeyDown={(e) => { if (e.key === 'Escape') close(); }} />
                <span className="log-note-status" role="status">
                    {status === 'saving' ? 'Saving…' : status === 'saved' ? 'Saved' : ''}
                </span>
            </div>
        );
    }
    if (!text.trim()) return null;
    return (
        <button type="button" className="log-note" onClick={() => setEditing(true)}
            aria-label={`Note for ${entry.species}: ${text.trim()}. Edit`}>
            {text.trim()}
        </button>
    );
}

function Entry({ entry, onNote, onRemove, onAsk, onEdit }) {
    const [editingNote, setEditingNote] = useState(false);
    const hasNote = Boolean((entry.note || '').trim());
    return (
        <li className="log-entry">
            <div className="log-photo">
                {entry.photo ? <img src={entry.photo} alt={`Your ${entry.species}`} /> : <FishIcon />}
            </div>
            <div className="log-body">
                <div className="log-title">
                    <h3>{entry.species}</h3>
                    {entry.scientificName && entry.scientificName !== entry.species && <em>{entry.scientificName}</em>}
                </div>
                <p className="log-meta">
                    {formatDate(entry.date)}
                    {entry.placeLabel && <> · {jurisdictionLabel(entry.placeLabel)}</>}
                    {entry.corrected
                        ? <> · named by you</>
                        : entry.confidence != null && <> · {percent(entry.confidence)} match</>}
                </p>
                <Note entry={entry} onNote={onNote} editing={editingNote} setEditing={setEditingNote} />
                <div className="card-actions log-actions">
                    <button type="button" className="chip" onClick={() => onAsk(entry)}><ChatIcon /> Rules</button>
                    {!hasNote && !editingNote && (
                        <button type="button" className="chip chip-quiet" onClick={() => setEditingNote(true)}
                            aria-label={`Add a note to ${entry.species}`}>Add note</button>
                    )}
                    <button type="button" className="chip chip-quiet" onClick={() => onEdit(entry)}
                        aria-label={`Edit ${entry.species} from ${formatDate(entry.date)}`}>Edit</button>
                    <button type="button" className="chip chip-quiet" onClick={() => onRemove(entry)}
                        aria-label={`Delete ${entry.species} from ${formatDate(entry.date)}`}>Delete</button>
                </div>
            </div>
        </li>
    );
}

/** A LocationContext for a name from the jurisdiction list, as the log keeps it. */
export function placeFor(name, choices) {
    if (!name) return null;
    if (choices && name === choices.outside) return { jurisdiction: 'none', kind: 'none', nearest_state: null, label: name };
    const federal = name.startsWith('Federal - ') || (choices && choices.federal.includes(name));
    return federal
        ? { jurisdiction: name, kind: 'federal', nearest_state: null, label: jurisdictionLabel(name) }
        : { jurisdiction: name, kind: 'state', nearest_state: name, label: name };
}

/**
 * Log a catch by hand, or edit one. `entry`: the catch being edited; `draft`: a new catch from the
 * chat, with its photo (a File or Blob) and place already known, so only the species is left to fill.
 *
 * A photo added here fills in Where (and the date) if Where isn't set yet: from the photo's GPS, or,
 * for a photo just taken with location allowed, from the phone's location (lib/deviceLocation.js).
 * "Use my location" fills it from the phone at any time. The angler's own choice is never replaced.
 * The catch's spot (for the catch map) comes with those, or from "Pick on map": a tap on the map drops
 * the pin, and Where becomes the waters it's in. Choosing Where from the list leaves the spot as it is.
 */
function CatchForm({ entry, draft, knownSpecies, onSave, onCancel }) {
    const editing = Boolean(entry);
    const start = entry || draft || null;
    const startPlace = start && start.place && start.place.kind !== 'none' ? start.place : null;
    const [species, setSpecies] = useState(entry ? entry.species : (draft && draft.species) || '');
    const [date, setDate] = useState(entry ? entry.date : (startPlace && startPlace.catch_date) || localDate());
    const [where, setWhere] = useState(startPlace ? startPlace.jurisdiction : '');
    const [note, setNote] = useState(entry ? entry.note || '' : '');
    const [photo, setPhoto] = useState(start ? start.photo || null : null);   // a File/Blob, or the entry's data URL
    // what's shown: the entry's data URL, or a blob URL for a picked (or the chat's) photo
    const [preview, setPreview] = useState(() => {
        if (!start || !start.photo) return null;
        return typeof start.photo === 'string' ? start.photo : URL.createObjectURL(start.photo);
    });
    const [choices, setChoices] = useState(null);
    const [saving, setSaving] = useState(false);
    const [located, setLocated] = useState(null);       // the LocationContext Where was filled from
    const [locating, setLocating] = useState(false);
    const [whereNote, setWhereNote] = useState('');     // where Where came from, or why it couldn't be found
    // The catch's spot on the map, {latitude, longitude, spotSource}, or null
    const [spot, setSpot] = useState(() => (entry ? (hasSpot(entry) ? spotFields(entry) : null)
        : spotFrom(draft && draft.place)));
    const [picking, setPicking] = useState(false);       // the map is open to pick the spot
    const [pickCenter, setPickCenter] = useState(null);  // where it opens without a spot: the angler, if allowed
    const whereNow = useRef(where);                     // Where as it is now, for the lookups below
    const autoWhere = useRef(null);                     // the value they filled in (replaceable by the next photo)
    const dateTouched = useRef(editing);                // the angler set the date (or it's a saved catch's)
    const lookup = useRef(0);                           // the latest lookup: an older one's answer is dropped
    const listId = useId();
    const speciesBox = useRef(null);

    useEffect(() => {
        api.getJurisdictions().then(setChoices).catch(() => setChoices(null));
        speciesBox.current?.focus();
    }, []);
    useEffect(() => () => { lookup.current += 1; }, []);   // closed: drop any lookup still running

    const chooseWhere = (value) => {
        whereNow.current = value;
        setWhere(value);
    };

    /**
     * Fill Where (and the spot, if the context has coordinates) from a LocationContext; false if it's
     * not a place the list has (outside US waters). `pinned`: the spot was placed on the map.
     */
    const applyContext = (context, note, pinned = false) => {
        if (!context || !context.found || context.kind === 'none' || !context.jurisdiction) return false;
        autoWhere.current = context.jurisdiction;
        chooseWhere(context.jurisdiction);
        setLocated(context);
        setWhereNote(note);
        const found = spotFrom(pinned ? { ...context, pinned: true } : context);
        if (found) setSpot(found);
        return true;
    };

    const deviceNote = (context) => (needsCheck(context)
        ? 'Your current location (approximate or near a boundary: please check it)'
        : 'Your current location');

    /** A photo was added: fill Where (if the angler hasn't chosen it) and the date from it. */
    const findPlace = async (file, camera) => {
        const run = ++lookup.current;
        setLocating(true);
        try {
            const access = await locationAccess();
            const pending = access === 'granted' && camera ? startDevicePosition() : null;
            let fromPhoto = null;
            try {
                fromPhoto = await api.locatePhoto(file);
            } catch (error) {
                console.warn(error);   // no location service: Where stays for the angler to choose
            }
            if (run !== lookup.current) return;
            if (fromPhoto && fromPhoto.photo_taken_at && fromPhoto.catch_date && !dateTouched.current) {
                setDate(fromPhoto.catch_date);
            }
            const free = !whereNow.current || whereNow.current === autoWhere.current;
            if (!free) return;
            if (fromPhoto && fromPhoto.found) {
                applyContext(fromPhoto, 'From your photo');
            } else if (access === 'granted' && isFresh(fromPhoto, { camera })) {
                const context = await deviceContext(fromPhoto, pending).catch(() => null);
                if (run !== lookup.current) return;
                applyContext(context, context && deviceNote(context));
            }
        } finally {
            if (run === lookup.current) setLocating(false);
        }
    };

    /** "Use my location": the phone's location, whatever Where says (the browser may ask first). */
    const locateMe = async () => {
        const run = ++lookup.current;
        setLocating(true);
        setWhereNote('');
        try {
            const context = await deviceContext();
            if (run !== lookup.current) return;
            if (!applyContext(context, deviceNote(context))) setWhereNote('That’s outside US waters: choose from the list.');
        } catch (error) {
            if (run !== lookup.current) return;
            console.warn(error);
            setWhereNote(error.geolocation
                ? 'Couldn’t get your location. Check that location is allowed for this site, or choose from the list.'
                : 'Couldn’t work out where that is. Choose from the list.');
        } finally {
            if (run === lookup.current) setLocating(false);
        }
    };

    /** "Pick on map": open the map, on the spot, else where the angler is (if location is allowed). */
    const openPicker = async () => {
        setPicking(true);
        if (spot || pickCenter) return;
        if ((await locationAccess()) !== 'granted') return;
        const position = await startDevicePosition();
        if (position) setPickCenter({ latitude: position.coords.latitude, longitude: position.coords.longitude });
    };

    /** A tap on the form's map: the pin goes there, and Where becomes the waters it's in. */
    const pickOnMap = async (latitude, longitude) => {
        const run = ++lookup.current;
        const pin = { latitude: roundCoord(latitude), longitude: roundCoord(longitude), spotSource: 'pin' };
        setSpot(pin);
        setLocating(true);
        setWhereNote('');
        try {
            const context = await api.locate({ latitude: pin.latitude, longitude: pin.longitude });
            if (run !== lookup.current) return;
            if (context && context.kind === 'none') {
                autoWhere.current = '';
                chooseWhere('');
                setLocated(null);
                setWhereNote('That spot is outside US waters.');
            } else if (!applyContext(context, 'From the map', true)) {
                setWhereNote('Couldn’t work out which waters that is. Choose from the list.');
            }
        } catch (error) {
            if (run !== lookup.current) return;
            console.warn(error);
            setWhereNote('Couldn’t work out which waters that is. Choose from the list.');
        } finally {
            if (run === lookup.current) setLocating(false);
        }
    };

    const pickPhoto = (file, how = {}) => {
        setPhoto(file);
        setPreview(file ? URL.createObjectURL(file) : null);
        if (file) findPlace(file, Boolean(how.camera));
    };
    // A picked photo's preview is released when it's replaced, and when the form closes
    useEffect(() => () => {
        if (preview && preview.startsWith('blob:')) URL.revokeObjectURL(preview);
    }, [preview]);

    // The saved (or found) place keeps its name in the list even when the list isn't available
    const listed = choices ? [...choices.states, ...choices.federal] : [];
    const extraWhere = [...new Set([startPlace && startPlace.jurisdiction, located && located.jurisdiction])]
        .filter((name) => name && !listed.includes(name));

    const submit = async (e) => {
        e.preventDefault();
        if (!species.trim() || saving) return;
        setSaving(true);
        lookup.current += 1;   // a lookup still running mustn't change the form now
        const place = located && where === located.jurisdiction ? located
            : startPlace && where === startPlace.jurisdiction ? startPlace : placeFor(where, choices);
        await onSave({ species: species.trim(), date, note, photo, spot,
                       place: place && { ...place, catch_date: date } });
        setSaving(false);
    };

    return (
        <form className="log-form" onSubmit={submit} aria-label={editing ? `Edit ${entry.species}` : 'Log a catch'}>
            <h3>{editing ? 'Edit catch' : 'Log a catch'}</h3>
            <div className="log-form-grid">
                <div className="log-form-photo">
                    <div className="log-photo">
                        {preview ? <img src={preview} alt="Your catch" /> : <FishIcon />}
                    </div>
                    <div className="log-form-photo-actions">
                        {/* The library or the camera (a logged catch's photo is usually in the library) */}
                        <PhotoPicker onPick={pickPhoto} label={preview ? 'Change photo' : 'Add photo'}
                            className="chip" testId="log-photo-input" />
                        {preview && (
                            <button type="button" className="chip chip-quiet" onClick={() => pickPhoto(null)}>Remove</button>
                        )}
                    </div>
                </div>
                <div className="log-form-fields">
                    <label className="field">
                        <span className="field-label">Species</span>
                        <input ref={speciesBox} type="text" required list={listId} maxLength={100} value={species}
                            placeholder="e.g. Red drum" onChange={(e) => setSpecies(e.target.value)} />
                        {knownSpecies.length > 0 && (
                            <datalist id={listId}>{knownSpecies.map((n) => <option key={n} value={n} />)}</datalist>
                        )}
                    </label>
                    <div className="log-form-row">
                        <label className="field">
                            <span className="field-label">Date</span>
                            <input type="date" value={date} max={localDate()} required
                                onChange={(e) => { dateTouched.current = true; setDate(e.target.value); }} />
                        </label>
                        <label className="field">
                            <span className="field-label">Where</span>
                            <select value={where} onChange={(e) => { chooseWhere(e.target.value); setWhereNote(''); }}>
                                <option value="">Not set</option>
                                {extraWhere.map((name) => (
                                    <option key={name} value={name}>{jurisdictionLabel(name)}</option>
                                ))}
                                {choices && (
                                    <>
                                        <optgroup label="States">
                                            {choices.states.map((n) => <option key={n} value={n}>{n}</option>)}
                                        </optgroup>
                                        <optgroup label="Federal waters">
                                            {choices.federal.map((n) => <option key={n} value={n}>{jurisdictionLabel(n)}</option>)}
                                        </optgroup>
                                    </>
                                )}
                            </select>
                        </label>
                    </div>
                    <div className="log-form-where">
                        {canLocate() && (
                            <button type="button" className="chip chip-quiet" onClick={locateMe} disabled={locating}>
                                <PinIcon /> Use my location
                            </button>
                        )}
                        <button type="button" className="chip chip-quiet" aria-expanded={picking}
                            onClick={picking ? () => setPicking(false) : openPicker}>
                            {picking ? 'Done' : <><PinIcon /> {spot ? 'Move on map' : 'Pick on map'}</>}
                        </button>
                        <span className="log-form-where-note muted" role="status">
                            {locating ? 'Finding where you caught it…' : whereNote}
                        </span>
                    </div>
                    <p className="log-form-spot muted">
                        {spot ? (
                            <>On the map, {SPOT_NOTES[spot.spotSource] || SPOT_NOTES.pin}.{' '}
                                <button type="button" className="link-button" onClick={() => setSpot(null)}>Remove from map</button></>
                        ) : 'Not on the map yet.'}
                    </p>
                    {picking && (
                        <div className="log-form-map">
                            <p className="muted">Tap where you caught it. Tap again to move the pin.</p>
                            <Suspense fallback={<p className="muted">Loading the map…</p>}>
                                <MapView pin={spot} onPick={pickOnMap} center={pickCenter}
                                    label="Map: tap where you caught this fish" />
                            </Suspense>
                        </div>
                    )}
                    <label className="field">
                        <span className="field-label">Note</span>
                        <textarea rows={2} maxLength={500} value={note} placeholder="Length, weight, bait, released or kept…"
                            onChange={(e) => { setNote(e.target.value); autoGrow(e.target); }} />
                    </label>
                </div>
            </div>
            <div className="card-actions log-form-actions">
                <button type="submit" className="btn btn-primary btn-small" disabled={!species.trim() || saving}>
                    {editing ? 'Save changes' : 'Save to log'}
                </button>
                <button type="button" className="btn btn-secondary btn-small" onClick={onCancel}>Cancel</button>
            </div>
        </form>
    );
}

/**
 * @param {{log: ReturnType<import('../hooks/useCatchLog.js').default>,
 *          onAsk: (question: string, place: object|null, fish: object) => void, onIdentify: () => void,
 *          view?: 'list'|'map', onView?: (view: 'list'|'map') => void}} props
 *   view: the list or the map (#/log, #/log/map); onView switches
 */
export default function LogScreen({ log, onAsk, onIdentify, draft = null, onDraftDone, onSignIn,
                                    view = 'list', onView = () => {} }) {
    const [removed, setRemoved] = useState(null);   // the last deleted entry, for undo
    const [confirmingDeleteAll, setConfirmingDeleteAll] = useState(false);
    // null | 'new' | the entry being edited. A catch sent from the chat opens the form straight away
    const [form, setForm] = useState(draft ? 'new' : null);
    const { catches, species } = summarize(log.entries);
    const knownSpecies = useMemo(() => [...new Set([
        ...((draft && draft.suggestions) || []),   // the identifier's guesses for the photo, first
        ...log.entries.map((e) => e.species).filter(Boolean).sort(),
    ])], [log.entries, draft]);

    const remove = (entry) => {
        log.remove(entry.id);
        setRemoved(entry);
    };
    const undo = () => {
        if (!removed) return;
        log.restore(removed);
        setRemoved(null);
    };
    const ask = (entry) => onAsk(`What are the regulations for ${entry.species}?`, entry.place,
        { species: entry.species, ragKeys: entry.ragKeys || [], scientificName: entry.scientificName || null,
          confidence: entry.confidence ?? null, corrected: Boolean(entry.corrected), photo: entry.photo || null,
          logId: entry.id });
    const closeForm = () => {
        setForm(null);
        if (draft && onDraftDone) onDraftDone();
    };
    const save = async (fish) => {
        // From the chat: the same catch, so the chat shows it as logged
        if (form === 'new') await log.add(draft ? { ...fish, catchKey: draft.catchKey, corrected: true } : fish);
        else await log.edit(form.id, fish);
        closeForm();
    };

    /**
     * A pin placed or moved on the map: save the spot, and the waters it's in (they decide the rules
     * shown for the catch). Resolves to what to tell the angler.
     */
    const saveSpot = async (entry, latitude, longitude) => {
        const spot = { latitude: roundCoord(latitude), longitude: roundCoord(longitude), spotSource: 'pin' };
        let context = null;
        try {
            context = await api.locate({ latitude: spot.latitude, longitude: spot.longitude, catch_date: entry.date });
        } catch (error) {
            console.warn(error);   // the spot is still saved; Where stays as it was
        }
        const changes = spotFields(spot);
        let message = `Saved where you caught your ${entry.species.toLowerCase()}.`;
        if (context && context.found) {
            const outside = context.kind === 'none';
            const jurisdiction = outside ? null : context.jurisdiction;
            Object.assign(changes, {
                jurisdiction,
                placeLabel: placeLabel(context),
                place: { jurisdiction: outside ? 'none' : context.jurisdiction, kind: context.kind,
                         nearest_state: context.nearest_state || null, label: placeLabel(context), catch_date: entry.date },
            });
            if (jurisdiction !== (entry.jurisdiction || null)) {
                message = outside
                    ? 'Saved. That spot is outside US waters, so this catch has no regulations to look up.'
                    : `Saved. That spot is in ${placeLabel(context)}, so this catch’s Rules now use those waters.`;
            }
        } else {
            message = 'Saved the pin, but I couldn’t check which waters it’s in, so Where is unchanged.';
        }
        return (await log.update(entry.id, changes)) ? message : 'That pin couldn’t be saved. Please try again.';
    };
    const removeSpot = (entry) => log.update(entry.id, spotFields(null));

    const formView = form && (
        <CatchForm key={form === 'new' ? 'new' : form.id} entry={form === 'new' ? null : form}
            draft={form === 'new' ? draft : null} knownSpecies={knownSpecies} onSave={save} onCancel={closeForm} />
    );

    return (
        <main className="log">
            <section className="log-panel panel" aria-label="My catch log">
                <div className="log-head">
                    <div>
                        <span className="eyebrow">My catch log</span>
                        <h2>{catches === 0 ? 'Nothing logged yet'
                            : `${catches} ${catches === 1 ? 'catch' : 'catches'}, ${species} ${species === 1 ? 'species' : 'species'}`}</h2>
                    </div>
                    <div className="log-head-actions">
                        {catches > 0 && (
                            <div className="segmented" role="group" aria-label="Show the log as">
                                <button type="button" aria-pressed={view !== 'map'} onClick={() => onView('list')}>List</button>
                                <button type="button" aria-pressed={view === 'map'} onClick={() => onView('map')}>
                                    <PinIcon /> Map</button>
                            </div>
                        )}
                        {catches > 0 && (
                            <button type="button" className="btn btn-secondary btn-small" onClick={() => download(log.entries)}>
                                Download CSV
                            </button>
                        )}
                        {!form && catches > 0 && (
                            <button type="button" className="btn btn-primary btn-small" onClick={() => setForm('new')}>
                                Log a catch
                            </button>
                        )}
                    </div>
                </div>

                {log.error && <p className="notice" role="alert">{log.error}</p>}
                {log.pendingImport > 0 && (
                    <div className="notice log-import" role="status">
                        <p>This browser has {log.pendingImport} {log.pendingImport === 1 ? 'catch' : 'catches'} you
                            logged before signing in. Add {log.pendingImport === 1 ? 'it' : 'them'} to your account?</p>
                        <div className="card-actions">
                            <button type="button" className="chip chip-solid" onClick={log.importLocal}>Add to my account</button>
                            <button type="button" className="chip" onClick={log.dismissImport}>No thanks</button>
                        </div>
                    </div>
                )}
                {log.loading && <p className="explore-status" role="status">Loading your log…</p>}
                {onSignIn && !log.remote && (
                    <div className="log-sign-in">
                        <p>Sign in to keep your log in your account, on any device.</p>
                        <button type="button" className="chip chip-solid" onClick={onSignIn}>Sign in</button>
                    </div>
                )}
                {removed && (
                    <p className="log-undo" role="status">
                        Deleted {removed.species}.{' '}
                        <button type="button" className="link-button" onClick={undo}>Undo</button>
                    </p>
                )}

                {form === 'new' && formView}

                {log.loading ? null : catches === 0 && !form ? (
                    <div className="explore-empty">
                        <p>Log a catch here, with or without a photo, or identify a fish and choose <b>Add to my
                            log</b>. {log.remote ? 'Your log is kept in your account, on any device you sign in on.'
                                : 'Your log stays in this browser on this device.'}</p>
                        <div className="card-actions log-empty-actions">
                            <button type="button" className="btn btn-primary" onClick={() => setForm('new')}>Log a catch</button>
                            <button type="button" className="btn btn-secondary" onClick={onIdentify}>Identify a fish</button>
                        </div>
                    </div>
                ) : view === 'map' ? (
                    <Suspense fallback={<p className="explore-status" role="status">Loading the map…</p>}>
                        <CatchMap entries={log.entries} onSaveSpot={saveSpot} onRemoveSpot={removeSpot} onAsk={ask} />
                    </Suspense>
                ) : (
                    <ul className="log-list">
                        {log.entries.map((entry) => (form && form !== 'new' && form.id === entry.id
                            ? <li key={entry.id} className="log-entry log-entry-editing">{formView}</li>
                            : <Entry key={entry.id} entry={entry} onAsk={ask} onRemove={remove} onEdit={setForm}
                                onNote={(id, note) => log.update(id, { note })} />
                        ))}
                    </ul>
                )}
                {log.remote ? (
                    <div className="log-account">
                        <p className="fine-print">Kept in your account: sign in on any device to see it. Only you can see it.</p>
                        {catches > 0 && (confirmingDeleteAll ? (
                            <p className="fine-print" role="alert">
                                Delete all {catches} {catches === 1 ? 'catch' : 'catches'} from your account? This can’t be undone.{' '}
                                <button type="button" className="link-button log-delete-all"
                                    onClick={() => { log.removeAll(); setConfirmingDeleteAll(false); setRemoved(null); }}>
                                    Delete everything</button>{' '}
                                <button type="button" className="link-button" onClick={() => setConfirmingDeleteAll(false)}>Cancel</button>
                            </p>
                        ) : (
                            <button type="button" className="link-button log-delete-all" onClick={() => setConfirmingDeleteAll(true)}>
                                Delete my whole log</button>
                        ))}
                    </div>
                ) : (
                    <p className="fine-print">Saved in this browser only: clearing its site data deletes the log.
                        Download it to keep a copy.</p>
                )}
            </section>
        </main>
    );
}
