// The map on its own, with Leaflet faked: OpenStreetMap tiles, a tap picks a point, the pin follows.
import { render } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const leaflet = vi.hoisted(() => {
    const state = {};
    const map = {
        on: vi.fn((event, handler) => { state[event] = handler; }),
        flyTo: vi.fn(),
        setView: vi.fn(),
        getZoom: vi.fn(() => 4),
        invalidateSize: vi.fn(),
        remove: vi.fn(),
    };
    const marker = { addTo: vi.fn(() => marker), setLatLng: vi.fn(), remove: vi.fn() };
    const tiles = { addTo: vi.fn() };
    return {
        state, map, marker, tiles,
        L: { map: vi.fn(() => map), tileLayer: vi.fn(() => tiles), circleMarker: vi.fn(() => marker) },
    };
});
vi.mock('leaflet', () => ({ default: leaflet.L }));
vi.mock('leaflet/dist/leaflet.css', () => ({}));

import MapView from './MapView.jsx';

beforeEach(() => vi.clearAllMocks());

describe('MapView', () => {
    it('shows OpenStreetMap over the US, with its attribution', () => {
        render(<MapView pin={null} onPick={vi.fn()} />);
        expect(leaflet.L.map).toHaveBeenCalledWith(expect.any(HTMLElement), expect.objectContaining({ zoom: 4 }));
        const [url, options] = leaflet.L.tileLayer.mock.calls[0];
        expect(url).toBe('https://tile.openstreetmap.org/{z}/{x}/{y}.png');
        expect(options.attribution).toContain('OpenStreetMap');
    });

    it('passes a tap on the map on, with the longitude wrapped into -180..180', () => {
        const onPick = vi.fn();
        render(<MapView pin={null} onPick={onPick} />);
        leaflet.state.click({ latlng: { lat: 27.9, lng: -82.5 } });
        leaflet.state.click({ latlng: { lat: 27.9, lng: 277.5 } });   // a second copy of the world
        expect(onPick.mock.calls).toEqual([[27.9, -82.5], [27.9, -82.5]]);
    });

    it('ignores taps while disabled', () => {
        const onPick = vi.fn();
        render(<MapView pin={null} onPick={onPick} disabled />);
        leaflet.state.click({ latlng: { lat: 1, lng: 2 } });
        expect(onPick).not.toHaveBeenCalled();
    });

    it('opens on a given place without dropping a pin, until there is one', () => {
        const { rerender } = render(<MapView pin={null} onPick={vi.fn()} center={{ latitude: 27.9, longitude: -82.5 }}
            label="Map: tap where you caught it" />);
        expect(leaflet.map.setView).toHaveBeenCalledWith([27.9, -82.5], 10);
        expect(leaflet.L.circleMarker).not.toHaveBeenCalled();
        rerender(<MapView pin={{ latitude: 28, longitude: -83 }} onPick={vi.fn()} center={{ latitude: 30, longitude: -88 }} />);
        expect(leaflet.map.setView).toHaveBeenCalledTimes(1);   // the pin decides where to look now
    });

    it('drops the pin and flies to it, then moves it, then removes it', () => {
        const { rerender, unmount } = render(<MapView pin={{ latitude: 27.9, longitude: -82.5 }} onPick={vi.fn()} />);
        expect(leaflet.L.circleMarker).toHaveBeenCalledWith([27.9, -82.5], expect.any(Object));
        expect(leaflet.map.flyTo).toHaveBeenCalledWith([27.9, -82.5], 8, expect.any(Object));
        rerender(<MapView pin={{ latitude: 30, longitude: -88 }} onPick={vi.fn()} />);
        expect(leaflet.marker.setLatLng).toHaveBeenCalledWith([30, -88]);
        rerender(<MapView pin={null} onPick={vi.fn()} />);
        expect(leaflet.marker.remove).toHaveBeenCalled();
        unmount();
        expect(leaflet.map.remove).toHaveBeenCalled();
    });
});
