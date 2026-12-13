// An OpenStreetMap map (Leaflet): tap to drop a pin, on Explore (where you're fishing) and in the log
// form (where a catch was caught). The pin is a circle, not Leaflet's image marker, so no marker
// images need bundling. createBaseMap is shared with the catch map (CatchMap.jsx).

import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';

export const US = [38.5, -96];     // the lower 48, at a zoom that shows the coasts
export const US_ZOOM = 4;
const PIN_ZOOM = 8;
const CENTER_ZOOM = 10;            // opening on the angler's location: a lake or a stretch of coast

/** A wrapped longitude back into -180..180 (the map repeats sideways). */
export function wrapLongitude(lng) {
    if (lng >= -180 && lng <= 180) return lng;   // already in range: unchanged (no floating-point drift)
    return ((lng + 540) % 360) - 180;
}

/**
 * A Leaflet map in `box` with OpenStreetMap tiles, re-measured when the box changes size. Returns
 * {map, dispose}.
 */
export function createBaseMap(box, { center = US, zoom = US_ZOOM } = {}) {
    const map = L.map(box, { center, zoom, worldCopyJump: true, zoomControl: true });
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 18,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map);
    // The box can change size after the first paint (the panel's layout): let Leaflet re-measure
    const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => map.invalidateSize());
    resize?.observe(box);
    return { map, dispose: () => { resize?.disconnect(); map.remove(); } };
}

/**
 * @param {{pin: {latitude: number, longitude: number}|null, onPick: (lat: number, lon: number) => void,
 *          disabled?: boolean, center?: {latitude: number, longitude: number}|null, label?: string}} props
 *   center: where to look when there's no pin (e.g. the angler's location), without dropping one
 */
export default function MapView({ pin, onPick, disabled = false, center = null,
                                  label = "Map: tap where you're fishing to see the species around it" }) {
    const box = useRef(null);
    const map = useRef(null);
    const marker = useRef(null);
    const pick = useRef(onPick);
    const off = useRef(disabled);

    useEffect(() => { pick.current = onPick; off.current = disabled; }, [onPick, disabled]);

    // The map, once
    useEffect(() => {
        const { map: m, dispose } = createBaseMap(box.current);
        m.on('click', (e) => {
            if (!off.current) pick.current(e.latlng.lat, wrapLongitude(e.latlng.lng));
        });
        map.current = m;
        return () => { dispose(); map.current = null; marker.current = null; };
    }, []);

    // Where to look, until there's a pin
    const centerLat = center ? center.latitude : null;
    const centerLon = center ? center.longitude : null;
    const hasPin = Boolean(pin);
    useEffect(() => {
        const m = map.current;
        if (!m || centerLat == null || hasPin) return;
        m.setView([centerLat, centerLon], CENTER_ZOOM);
    }, [centerLat, centerLon, hasPin]);

    // The pin
    useEffect(() => {
        const m = map.current;
        if (!m) return;
        if (!pin) {
            marker.current?.remove();
            marker.current = null;
            return;
        }
        const at = [pin.latitude, pin.longitude];
        if (marker.current) marker.current.setLatLng(at);
        else {
            marker.current = L.circleMarker(at, { radius: 9, weight: 3, color: '#fbf1e4', fillColor: '#e07c44',
                                                  fillOpacity: 1 }).addTo(m);
        }
        m.flyTo(at, Math.max(m.getZoom(), PIN_ZOOM), { duration: 0.6 });
    }, [pin]);

    return <div className="map" ref={box} role="application" aria-label={label} />;
}
