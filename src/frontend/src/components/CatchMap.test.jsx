// The catch map with Leaflet faked: a pin per catch with a spot, the rest listed to be placed, and
// placing, moving (tap or drag), removing and asking about a catch.
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { act } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const leaflet = vi.hoisted(() => {
    const state = { markers: [] };
    const map = {
        on: vi.fn((event, handler) => { state[event] = handler; }),
        setView: vi.fn(), fitBounds: vi.fn(), panTo: vi.fn(), flyTo: vi.fn(),
        getZoom: vi.fn(() => 4), invalidateSize: vi.fn(), remove: vi.fn(),
    };
    const group = {
        addTo: vi.fn(() => group),
        clearLayers: vi.fn(() => { state.markers = []; }),
        addLayer: vi.fn((m) => { state.markers.push(m); }),
    };
    function marker(at, options) {
        const handlers = {};
        let position = { lat: at[0], lng: at[1] };
        return {
            at, options, handlers,
            on: vi.fn((event, handler) => { handlers[event] = handler; }),
            getLatLng: () => position,
            dragTo: (lat, lng) => { position = { lat, lng }; handlers.dragend(); },
        };
    }
    return {
        state, map, group,
        L: {
            map: vi.fn(() => map), tileLayer: vi.fn(() => ({ addTo: vi.fn() })), layerGroup: vi.fn(() => group),
            marker: vi.fn(marker), divIcon: vi.fn((o) => o), latLngBounds: vi.fn((points) => ({ points })),
        },
    };
});
vi.mock('leaflet', () => ({ default: leaflet.L }));
vi.mock('leaflet/dist/leaflet.css', () => ({}));

import CatchMap from './CatchMap.jsx';

const DRUM = { id: 'a', species: 'Red drum', date: '2026-11-08', placeLabel: 'Florida', jurisdiction: 'Florida',
               photo: 'data:image/jpeg;base64,xx', latitude: 27.95, longitude: -82.46, spotSource: 'photo' };
const SNOOK = { id: 'b', species: 'Snook', date: '2026-11-09', placeLabel: 'Florida', jurisdiction: 'Florida',
                latitude: 26.1, longitude: -81.8, spotSource: 'pin' };
const BASS = { id: 'c', species: 'Striped bass', date: '2026-10-01', placeLabel: 'Maine', jurisdiction: 'Maine',
               latitude: null, longitude: null, spotSource: null };

const pinFor = (title) => leaflet.state.markers.find((m) => m.options.title && m.options.title.startsWith(title));
const movingPin = () => leaflet.state.markers.find((m) => m.options.draggable);

function show(entries = [DRUM, SNOOK, BASS]) {
    const handlers = {
        onSaveSpot: vi.fn().mockResolvedValue('Saved where you caught it.'),
        onRemoveSpot: vi.fn().mockResolvedValue(true),
        onAsk: vi.fn(),
    };
    render(<CatchMap entries={entries} {...handlers} />);
    return handlers;
}

beforeEach(() => {
    vi.clearAllMocks();
    leaflet.state.markers = [];
});

describe('CatchMap', () => {
    it('pins each catch with a spot, fits the map to them, and lists the rest to place', () => {
        show();
        expect(leaflet.state.markers.map((m) => m.at)).toEqual([[27.95, -82.46], [26.1, -81.8]]);
        expect(leaflet.L.divIcon).toHaveBeenCalledWith(expect.objectContaining({ className: 'catch-pin ' }));
        expect(leaflet.map.fitBounds).toHaveBeenCalledWith({ points: [[27.95, -82.46], [26.1, -81.8]] },
            expect.objectContaining({ maxZoom: 12 }));
        expect(within(screen.getByRole('region', { name: 'On the map' })).getAllByRole('listitem')).toHaveLength(2);
        const unplaced = screen.getByRole('region', { name: 'Not on the map yet' });
        expect(within(unplaced).getByText(/Striped bass/)).toBeInTheDocument();
    });

    it('zooms in on a single pin, and says when nothing is on the map yet', () => {
        show([DRUM]);
        expect(leaflet.map.setView).toHaveBeenCalledWith([27.95, -82.46], 11);
        vi.clearAllMocks();
        render(<CatchMap entries={[BASS]} onSaveSpot={vi.fn()} onRemoveSpot={vi.fn()} onAsk={vi.fn()} />);
        expect(screen.getByText(/none of your catches are on the map yet/i)).toBeInTheDocument();
    });

    it('shows a catch when its pin is tapped, and asks about its rules', async () => {
        const user = userEvent.setup();
        const { onAsk } = show();
        act(() => pinFor('Red drum').handlers.click());
        const card = screen.getByRole('group', { name: 'Red drum' });
        expect(within(card).getByRole('img', { name: 'Your Red drum' })).toBeInTheDocument();
        expect(within(card).getByText('Spot from your photo')).toBeInTheDocument();
        expect(leaflet.map.panTo).toHaveBeenCalledWith([27.95, -82.46]);
        await user.click(within(card).getByRole('button', { name: 'Rules' }));
        expect(onAsk).toHaveBeenCalledWith(DRUM);

        // Tapping the map elsewhere closes it
        act(() => leaflet.state.click({ latlng: { lat: 1, lng: 2 } }));
        expect(screen.queryByRole('group', { name: 'Red drum' })).not.toBeInTheDocument();
    });

    it('moves a pin by tapping the map, then saves it', async () => {
        const user = userEvent.setup();
        const { onSaveSpot } = show();
        await user.click(within(screen.getByRole('region', { name: 'On the map' })).getByRole('button', { name: /Snook/ }));
        await user.click(screen.getByRole('button', { name: 'Move pin' }));
        expect(movingPin().at).toEqual([26.1, -81.8]);
        expect(pinFor('Snook')).toBeUndefined();   // drawn as the draggable one instead

        act(() => leaflet.state.click({ latlng: { lat: 26.3, lng: 278.1 } }));   // wrapped back into -180..180
        expect(movingPin().at[0]).toBe(26.3);
        await user.click(screen.getByRole('button', { name: 'Save pin' }));
        expect(onSaveSpot).toHaveBeenCalledWith(SNOOK, 26.3, expect.closeTo(-81.9, 6));
        expect(await screen.findByText('Saved where you caught it.')).toBeInTheDocument();
        expect(movingPin()).toBeUndefined();
    });

    it('moves a pin by dragging it, and can cancel', async () => {
        const user = userEvent.setup();
        const { onSaveSpot } = show();
        act(() => pinFor('Red drum').handlers.click());
        await user.click(screen.getByRole('button', { name: 'Move pin' }));
        act(() => movingPin().dragTo(28, -83));
        expect(movingPin().at).toEqual([28, -83]);
        await user.click(screen.getByRole('button', { name: 'Cancel' }));
        expect(onSaveSpot).not.toHaveBeenCalled();
        expect(pinFor('Red drum').at).toEqual([27.95, -82.46]);

        act(() => pinFor('Red drum').handlers.click());
        await user.click(screen.getByRole('button', { name: 'Move pin' }));
        act(() => movingPin().dragTo(28, -83));
        await user.click(screen.getByRole('button', { name: 'Save pin' }));
        expect(onSaveSpot).toHaveBeenCalledWith(DRUM, 28, -83);
    });

    it('places a catch that had no spot: Save waits for a tap on the map', async () => {
        const user = userEvent.setup();
        const { onSaveSpot } = show();
        await user.click(screen.getByRole('button', { name: /place striped bass/i }));
        expect(screen.getByText(/tap the map where you caught it/i)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Save pin' })).toBeDisabled();
        expect(movingPin()).toBeUndefined();

        act(() => leaflet.state.click({ latlng: { lat: 43.6, lng: -70.2 } }));
        expect(movingPin().at).toEqual([43.6, -70.2]);
        await user.click(screen.getByRole('button', { name: 'Save pin' }));
        expect(onSaveSpot).toHaveBeenCalledWith(BASS, 43.6, -70.2);
    });

    it('removes a pin, and says when that fails', async () => {
        const user = userEvent.setup();
        const { onRemoveSpot } = show();
        act(() => pinFor('Red drum').handlers.click());
        await user.click(screen.getByRole('button', { name: 'Remove pin' }));
        expect(onRemoveSpot).toHaveBeenCalledWith(DRUM);
        expect(await screen.findByText('Removed Red drum from the map.')).toBeInTheDocument();

        onRemoveSpot.mockResolvedValue(false);
        await user.click(screen.getByRole('button', { name: 'Remove pin' }));
        await waitFor(() => expect(screen.getByText(/couldn’t be saved/i)).toBeInTheDocument());
    });
});
