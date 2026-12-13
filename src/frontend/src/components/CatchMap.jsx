// My log as a map: a pin for every catch with a spot (from its photo's GPS, the phone's location, or
// placed by the angler), the catch shown when its pin (or its name in the list) is tapped, and the
// catches without a spot listed to be placed. A pin can be moved (dragged, or the map tapped where the
// fish was caught) or removed. Saving a spot is the log screen's (onSaveSpot): it also checks which
// waters the spot is in, since that decides the regulations. Loaded only when the map is opened.

import { useEffect, useMemo, useRef, useState } from 'react';
import L from 'leaflet';
import { createBaseMap, wrapLongitude } from './MapView.jsx';
import { formatDate, jurisdictionLabel } from '../lib/format.js';
import { hasSpot } from '../lib/catchLog.js';
import { ChatIcon, FishIcon, PinIcon } from './Icons.jsx';

const ONE_PIN_ZOOM = 11;
const MAX_FIT_ZOOM = 12;
const SOURCES = { photo: 'from your photo', phone: 'your phone’s location', pin: 'placed by you' };

function pinIcon(kind = '') {
    // A CSS-drawn dot, not Leaflet's image marker: no marker images to bundle
    return L.divIcon({ className: `catch-pin ${kind}`, iconSize: [20, 20], iconAnchor: [10, 10] });
}

function describe(entry) {
    return [entry.species, formatDate(entry.date), entry.placeLabel && jurisdictionLabel(entry.placeLabel)]
        .filter(Boolean).join(' · ');
}

/**
 * The Leaflet part: the pins, the one being moved (draggable), and taps on the map.
 * @param {{pins: Array<{id: string, latitude: number, longitude: number, title: string}>, selectedId: string|null,
 *          moving: {id: string, latitude: number|null, longitude: number|null}|null,
 *          onSelect: (id: string|null) => void, onPick: (lat: number, lon: number) => void}} props
 */
function PinMap({ pins, selectedId, moving, onSelect, onPick }) {
    const box = useRef(null);
    const map = useRef(null);
    const layer = useRef(null);
    const handlers = useRef({ onSelect, onPick, moving });
    useEffect(() => { handlers.current = { onSelect, onPick, moving }; }, [onSelect, onPick, moving]);

    // The map, once, fitted to the pins it starts with
    useEffect(() => {
        const { map: m, dispose } = createBaseMap(box.current);
        layer.current = L.layerGroup().addTo(m);
        m.on('click', (e) => {
            const h = handlers.current;
            if (h.moving) h.onPick(e.latlng.lat, wrapLongitude(e.latlng.lng));
            else h.onSelect(null);
        });
        if (pins.length === 1) m.setView([pins[0].latitude, pins[0].longitude], ONE_PIN_ZOOM);
        else if (pins.length > 1) {
            m.fitBounds(L.latLngBounds(pins.map((p) => [p.latitude, p.longitude])), { padding: [32, 32], maxZoom: MAX_FIT_ZOOM });
        }
        map.current = m;
        return () => { dispose(); map.current = null; layer.current = null; };
        // eslint-disable-next-line react-hooks/exhaustive-deps -- fitted once; later changes keep the angler's view
    }, []);

    // The pins: drawn again when they, the selection or the pin being moved change (300 at most)
    useEffect(() => {
        const group = layer.current;
        if (!group) return;
        group.clearLayers();
        for (const pin of pins) {
            if (moving && moving.id === pin.id) continue;   // drawn below, draggable
            const marker = L.marker([pin.latitude, pin.longitude], {
                icon: pinIcon(pin.id === selectedId ? 'selected' : ''), title: pin.title, alt: pin.title, keyboard: true,
            });
            marker.on('click', () => handlers.current.onSelect(pin.id));
            group.addLayer(marker);
        }
        if (moving && moving.latitude != null) {
            const marker = L.marker([moving.latitude, moving.longitude], {
                icon: pinIcon('moving'), draggable: true, title: 'Drag to where you caught it', keyboard: true,
            });
            marker.on('dragend', () => {
                const at = marker.getLatLng();
                handlers.current.onPick(at.lat, wrapLongitude(at.lng));
            });
            group.addLayer(marker);
        }
    }, [pins, selectedId, moving]);

    // Bring a chosen catch (from the list) into view
    useEffect(() => {
        const m = map.current;
        const pin = pins.find((p) => p.id === selectedId);
        if (m && pin) m.panTo([pin.latitude, pin.longitude]);
        // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the selection changes
    }, [selectedId]);

    return <div className="map catch-map-map" ref={box} role="application"
        aria-label="Map of your catches: tap a pin to see the catch" />;
}

/**
 * @param {{entries: object[], onSaveSpot: (entry: object, lat: number, lon: number) => Promise<string>,
 *          onRemoveSpot: (entry: object) => Promise<boolean>, onAsk: (entry: object) => void}} props
 *   onSaveSpot resolves to the message to show (where the spot is, or why it wasn't saved)
 */
export default function CatchMap({ entries, onSaveSpot, onRemoveSpot, onAsk }) {
    const [selectedId, setSelectedId] = useState(null);
    // The catch whose pin is being placed or moved: {id, latitude, longitude} (no coordinates yet: placing)
    const [moving, setMoving] = useState(null);
    const [saving, setSaving] = useState(false);
    const [message, setMessage] = useState('');

    const pinned = useMemo(() => entries.filter(hasSpot), [entries]);
    const unpinned = useMemo(() => entries.filter((e) => !hasSpot(e)), [entries]);
    const pins = useMemo(() => pinned.map((e) => ({ id: e.id, latitude: e.latitude, longitude: e.longitude,
                                                     title: describe(e) })), [pinned]);
    const selected = entries.find((e) => e.id === selectedId) || null;
    const movingEntry = moving && entries.find((e) => e.id === moving.id);

    const select = (id) => {
        setSelectedId(id);
        setMessage('');
    };
    const startMoving = (entry) => {
        setSelectedId(entry.id);
        setMessage('');
        setMoving({ id: entry.id, latitude: hasSpot(entry) ? entry.latitude : null,
                    longitude: hasSpot(entry) ? entry.longitude : null });
    };
    const pick = (latitude, longitude) => setMoving((m) => (m ? { ...m, latitude, longitude } : m));
    const save = async () => {
        if (!movingEntry || moving.latitude == null) return;
        setSaving(true);
        const text = await onSaveSpot(movingEntry, moving.latitude, moving.longitude);
        setSaving(false);
        setMoving(null);
        setMessage(text);
    };
    const removePin = async (entry) => {
        const ok = await onRemoveSpot(entry);
        setMessage(ok ? `Removed ${entry.species} from the map.` : 'That couldn’t be saved. Please try again.');
    };

    return (
        <div className="catch-map">
            <PinMap pins={pins} selectedId={selectedId} moving={moving} onSelect={select} onPick={pick} />

            {moving && movingEntry ? (
                <div className="card catch-map-card" role="group" aria-label={`Placing ${movingEntry.species}`}>
                    <p><strong>{movingEntry.species}</strong>: {moving.latitude == null
                        ? 'tap the map where you caught it.'
                        : 'drag the pin, or tap the map, to where you caught it.'}</p>
                    <div className="card-actions">
                        <button type="button" className="chip chip-solid" onClick={save}
                            disabled={saving || moving.latitude == null}>{saving ? 'Saving…' : 'Save pin'}</button>
                        <button type="button" className="chip" onClick={() => setMoving(null)} disabled={saving}>Cancel</button>
                    </div>
                </div>
            ) : selected ? (
                <div className="card catch-map-card" role="group" aria-label={selected.species}>
                    <div className="catch-map-catch">
                        <div className="log-photo">
                            {selected.photo ? <img src={selected.photo} alt={`Your ${selected.species}`} /> : <FishIcon />}
                        </div>
                        <div>
                            <h3>{selected.species}</h3>
                            <p className="log-meta">{formatDate(selected.date)}
                                {selected.placeLabel && <> · {jurisdictionLabel(selected.placeLabel)}</>}</p>
                            {hasSpot(selected) && selected.spotSource && (
                                <p className="muted catch-map-source">Spot {SOURCES[selected.spotSource] || ''}</p>
                            )}
                        </div>
                    </div>
                    <div className="card-actions">
                        <button type="button" className="chip" onClick={() => onAsk(selected)}><ChatIcon /> Rules</button>
                        <button type="button" className="chip" onClick={() => startMoving(selected)}>
                            <PinIcon /> {hasSpot(selected) ? 'Move pin' : 'Place on map'}</button>
                        {hasSpot(selected) && (
                            <button type="button" className="chip chip-quiet" onClick={() => removePin(selected)}>Remove pin</button>
                        )}
                        <button type="button" className="chip chip-quiet" onClick={() => select(null)}>Close</button>
                    </div>
                </div>
            ) : (
                <p className="muted catch-map-hint">{pinned.length
                    ? 'Tap a pin, or a catch below, to see it.'
                    : 'None of your catches are on the map yet: place them below.'}</p>
            )}
            {message && <p className="catch-map-message" role="status">{message}</p>}

            {pinned.length > 0 && (
                <section className="catch-map-list" aria-label="On the map">
                    <h3>On the map ({pinned.length})</h3>
                    <ul>
                        {pinned.map((e) => (
                            <li key={e.id}>
                                <button type="button" className={`link-button ${e.id === selectedId ? 'chosen' : ''}`}
                                    onClick={() => select(e.id)} disabled={Boolean(moving)}>{describe(e)}</button>
                            </li>
                        ))}
                    </ul>
                </section>
            )}
            {unpinned.length > 0 && (
                <section className="catch-map-list" aria-label="Not on the map yet">
                    <h3>Not on the map yet ({unpinned.length})</h3>
                    <ul>
                        {unpinned.map((e) => (
                            <li key={e.id}>
                                <span>{describe(e)}</span>
                                <button type="button" className="chip chip-quiet" onClick={() => startMoving(e)}
                                    disabled={Boolean(moving)} aria-label={`Place ${e.species} from ${formatDate(e.date)} on the map`}>
                                    <PinIcon /> Place on map
                                </button>
                            </li>
                        ))}
                    </ul>
                </section>
            )}
        </div>
    );
}
