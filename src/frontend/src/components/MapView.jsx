// An OpenStreetMap map (Leaflet): tap to drop a pin where you're fishing. The pin is a circle, not
// Leaflet's image marker, so no marker images need bundling.

import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';

const US = [38.5, -96];     // the lower 48, at a zoom that shows the coasts
const US_ZOOM = 4;
const PIN_ZOOM = 8;

/**
 * @param {{pin: {latitude: number, longitude: number}|null, onPick: (lat: number, lon: number) => void,
 *          disabled?: boolean}} props
 */
export default function MapView({ pin, onPick, disabled = false }) {
    const box = useRef(null);
    const map = useRef(null);
    const marker = useRef(null);
    const pick = useRef(onPick);
    const off = useRef(disabled);

    useEffect(() => { pick.current = onPick; off.current = disabled; }, [onPick, disabled]);

    // The map, once
    useEffect(() => {
        const m = L.map(box.current, { center: US, zoom: US_ZOOM, worldCopyJump: true, zoomControl: true });
        L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
            maxZoom: 18,
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
        }).addTo(m);
        m.on('click', (e) => {
            if (!off.current) pick.current(e.latlng.lat, ((e.latlng.lng + 540) % 360) - 180);
        });
        map.current = m;
        // The box can change size after the first paint (the panel's layout): let Leaflet re-measure
        const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => m.invalidateSize());
        resize?.observe(box.current);
        return () => { resize?.disconnect(); m.remove(); map.current = null; marker.current = null; };
    }, []);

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

    return (
        <div className="map" ref={box} role="application"
            aria-label="Map: tap where you're fishing to see the species around it" />
    );
}
