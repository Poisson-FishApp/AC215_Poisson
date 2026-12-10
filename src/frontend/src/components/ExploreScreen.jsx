// Explore: where are you fishing, and what may be around? Pick a place on the map, use the phone's
// GPS, or choose a state or federal waters from a list; the place's species come from the classifier's
// own list (home there, then nearby), those with regulations first. Each one can be asked about.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as api from '../api.js';
import { jurisdictionLabel, speciesName } from '../lib/format.js';
import MapView from './MapView.jsx';
import { ChatIcon, PinIcon } from './Icons.jsx';

const PAGE = 40;   // species shown before "Show more"

function devicePosition() {
    return new Promise((resolve, reject) => {
        navigator.geolocation.getCurrentPosition(resolve, reject,
            { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
    });
}

function SpeciesRow({ entry, onAsk }) {
    const name = speciesName(entry);
    const scientific = entry.scientific_name && entry.scientific_name !== name ? entry.scientific_name : null;
    return (
        <li className="species-row">
            <span className="species-row-name">
                <strong>{name}</strong>
                {scientific && <em>{scientific}</em>}
            </span>
            {entry.kind === 'shellfish' && <span className="tag">Shellfish</span>}
            {entry.regulated
                ? <button type="button" className="chip chip-ask" onClick={() => onAsk(entry, name)}
                    aria-label={`Ask about the rules for ${name}`}><ChatIcon /> Rules</button>
                : <span className="tag tag-quiet" title="No regulation document names this species">No rules found</span>}
        </li>
    );
}

/**
 * @param {{onAsk: (question: string, place: object, fish: {species: string, ragKeys: string[]}) => void,
 *          memory?: {place: object|null, pin: object|null}, onRemember?: (memory: object) => void}} props
 * memory: the place picked last time, shown again on return (Back from a chat about one of its
 * species); onRemember is told each new place.
 */
export default function ExploreScreen({ onAsk, memory = null, onRemember = () => {} }) {
    const [choices, setChoices] = useState(null);
    // Back on Explore (from a chat, or after a refresh): the place from last time, its species looked up again
    const restoring = Boolean(memory && memory.place && memory.place.kind !== 'none');
    const [place, setPlace] = useState(() => (memory && memory.place) || null);   // a LocationContext
    const [pin, setPin] = useState(() => (memory && memory.pin) || null);   // {latitude, longitude} on the map
    const [found, setFound] = useState(null);       // the species around the place
    const [busy, setBusy] = useState(restoring ? 'Finding the species around here' : '');   // for the status line
    const [error, setError] = useState('');
    const [query, setQuery] = useState('');
    const [onlyRegulated, setOnlyRegulated] = useState(true);
    const [kind, setKind] = useState('all');
    const [showNearby, setShowNearby] = useState(false);
    const [shown, setShown] = useState(PAGE);
    const canLocate = typeof window !== 'undefined' && window.isSecureContext && 'geolocation' in navigator;

    useEffect(() => {
        api.getJurisdictions().then(setChoices).catch(() => setChoices(null));
    }, []);

    const remember = useRef(onRemember);
    useEffect(() => { remember.current = onRemember; }, [onRemember]);

    const loadSpecies = useCallback(async (context, at = null) => {
        setPlace(context);
        remember.current({ place: context, pin: at });
        setFound(null);
        setShown(PAGE);
        if (!context || context.kind === 'none') return;
        setBusy('Finding the species around here');
        try {
            setFound(await api.getSpecies(context.jurisdiction));
            setError('');
        } catch (e) {
            console.error(e);
            setError('Sorry, the species list isn’t available right now.');
        } finally {
            setBusy('');
        }
    }, []);

    const pickPoint = useCallback(async (latitude, longitude, accuracy_m = null) => {
        setPin({ latitude, longitude });
        setError('');
        setBusy('Finding where that is');
        try {
            const context = await api.locate({ latitude, longitude, accuracy_m });
            setBusy('');
            await loadSpecies(context, { latitude, longitude });
        } catch (e) {
            console.error(e);
            setBusy('');
            setError('Sorry, I couldn’t work out where that is. Try choosing from the list.');
        }
    }, [loadSpecies]);

    useEffect(() => {
        if (!restoring) return undefined;
        let live = true;
        api.getSpecies(memory.place.jurisdiction)
            .then((species) => { if (live) setFound(species); })
            .catch((e) => {
                console.error(e);
                if (live) setError('Sorry, the species list isn’t available right now.');
            })
            .finally(() => { if (live) setBusy(''); });
        return () => { live = false; };
        // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on arrival
    }, []);

    const useMyLocation = async () => {
        setError('');
        setBusy('Finding your location');
        try {
            const position = await devicePosition();
            await pickPoint(position.coords.latitude, position.coords.longitude, position.coords.accuracy);
        } catch (e) {
            console.warn(e);
            setBusy('');
            setError('I couldn’t get your location. Tap the map or choose from the list instead.');
        }
    };

    const chooseFromList = async (name) => {
        if (!name) return;
        setPin(null);
        setError('');
        try {
            await loadSpecies(await api.locate({ jurisdiction: name }));
        } catch (e) {
            console.error(e);
            setError('Sorry, that didn’t work. Please try again.');
        }
    };

    const list = useMemo(() => {
        if (!found) return [];
        const q = query.trim().toLowerCase();
        return [...found.home, ...(showNearby ? found.nearby.map((e) => ({ ...e, nearby: true })) : [])]
            .filter((e) => !onlyRegulated || e.regulated)
            .filter((e) => kind === 'all' || e.kind === kind)
            .filter((e) => !q || [e.common_name, e.scientific_name, e.species].some((v) => v && v.toLowerCase().includes(q)));
    }, [found, query, onlyRegulated, kind, showNearby]);

    const ask = (entry, name) => {
        onAsk(`What are the regulations for ${name}?`, place, { species: name, ragKeys: entry.rag_keys || [] });
    };

    const where = place && (place.label || jurisdictionLabel(place.jurisdiction));
    const homeCount = found ? found.home.filter((e) => !onlyRegulated || e.regulated).length : 0;

    return (
        <main className="explore">
            <section className="explore-map panel" aria-label="Where you're fishing">
                <MapView pin={pin} onPick={pickPoint} disabled={Boolean(busy)} />
                <div className="explore-controls">
                    {canLocate && (
                        <button type="button" className="btn btn-primary btn-small" onClick={useMyLocation} disabled={Boolean(busy)}>
                            <PinIcon /> Use my location
                        </button>
                    )}
                    <label className="field explore-select">
                        <span className="visually-hidden">Choose a state or federal waters</span>
                        <select value="" disabled={!choices || Boolean(busy)} onChange={(e) => chooseFromList(e.target.value)}>
                            <option value="">Or choose a state or federal waters…</option>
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
            </section>

            <section className="explore-list panel" aria-label="Species around here" aria-live="polite">
                {!place && !busy && !error && (
                    <div className="explore-empty">
                        <span className="eyebrow">Explore</span>
                        <h2>What’s biting around here?</h2>
                        <p>Tap the map where you’re fishing, use your location, or choose a state or federal
                            waters. You’ll see the species recorded there and can ask about their rules.</p>
                    </div>
                )}
                {busy && <p className="explore-status" role="status">{busy}…</p>}
                {error && <p className="notice" role="alert">{error}</p>}

                {place && !busy && (
                    <>
                        <div className="explore-head">
                            <span className="eyebrow">Around</span>
                            <h2>{where}</h2>
                            {place.alternatives && place.alternatives.length > 0 && (
                                <p className="card-note">
                                    Close to {place.alternatives.map(jurisdictionLabel).join(', ')}:{' '}
                                    {place.alternatives.map((alt) => (
                                        <button key={alt} type="button" className="link-button"
                                            onClick={() => chooseFromList(alt)}>see {jurisdictionLabel(alt)}</button>
                                    ))}
                                </p>
                            )}
                            {place.kind === 'none' && <p>That’s outside US waters, so there are no US rules to show.</p>}
                        </div>

                        {found && (
                            <>
                                <div className="explore-filters">
                                    <label className="field">
                                        <span className="visually-hidden">Search species</span>
                                        <input type="search" placeholder="Search species" value={query}
                                            onChange={(e) => { setQuery(e.target.value); setShown(PAGE); }} />
                                    </label>
                                    <div className="explore-toggles">
                                        <label className="toggle">
                                            <input type="checkbox" checked={onlyRegulated}
                                                onChange={(e) => { setOnlyRegulated(e.target.checked); setShown(PAGE); }} />
                                            With rules only
                                        </label>
                                        <label className="toggle">
                                            <input type="checkbox" checked={showNearby}
                                                onChange={(e) => { setShowNearby(e.target.checked); setShown(PAGE); }} />
                                            Include nearby waters
                                        </label>
                                        <label className="field field-inline">
                                            <span className="visually-hidden">Kind</span>
                                            <select value={kind} onChange={(e) => { setKind(e.target.value); setShown(PAGE); }}>
                                                <option value="all">Fish and shellfish</option>
                                                <option value="fish">Fish</option>
                                                <option value="shellfish">Shellfish</option>
                                            </select>
                                        </label>
                                    </div>
                                </div>
                                <p className="explore-count">
                                    {list.length === 0
                                        ? 'No species match.'
                                        : `${list.length} species${showNearby ? '' : ` recorded in ${where}`}`}
                                    {!showNearby && found.nearby.length > 0 && homeCount === 0 && ' Try including nearby waters.'}
                                </p>
                                <ul className="species-list">
                                    {list.slice(0, shown).map((entry) => (
                                        <SpeciesRow key={`${entry.species}${entry.nearby ? '-n' : ''}`} entry={entry} onAsk={ask} />
                                    ))}
                                </ul>
                                {list.length > shown && (
                                    <button type="button" className="btn btn-secondary btn-small explore-more"
                                        onClick={() => setShown((n) => n + PAGE)}>
                                        Show more ({list.length - shown} left)
                                    </button>
                                )}
                                <p className="fine-print">
                                    From GBIF records of where each species has been seen, as the fish identifier uses them.
                                    “No rules found” means no regulation document we have names the species.
                                </p>
                            </>
                        )}
                    </>
                )}
            </section>
        </main>
    );
}
