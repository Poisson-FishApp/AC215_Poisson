// Explore on its own, with the map and the API faked: choose a place, see and filter its species,
// ask about one.
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ExploreScreen from './ExploreScreen.jsx';
import * as api from '../api.js';

vi.mock('../api.js', () => ({ getJurisdictions: vi.fn(), locate: vi.fn(), getSpecies: vi.fn() }));
// The map: a button that "taps" Tampa
vi.mock('./MapView.jsx', () => ({
    default: ({ onPick, pin }) => (
        <button type="button" onClick={() => onPick(27.95, -82.46)}>{pin ? `pin ${pin.latitude}` : 'tap the map'}</button>
    ),
}));

const fish = (species, name, regulated, extra = {}) => ({
    species, common_name: name, scientific_name: `${name} sci`, kind: 'fish', rag_keys: regulated ? [species] : [],
    regulated, ...extra,
});
const FLORIDA = { found: true, jurisdiction: 'Florida', kind: 'state', label: 'Florida', alternatives: [] };
const SPECIES = {
    jurisdiction: 'Florida', label: 'Florida',
    home: [fish('red_drum', 'red drum', true), fish('blue_crab', 'blue crab', true, { kind: 'shellfish' }),
           fish('pinfish', 'pinfish', false)],
    nearby: [fish('striped_bass', 'striped bass', true)],
};

beforeEach(() => {
    vi.clearAllMocks();
    api.getJurisdictions.mockResolvedValue({ states: ['Florida', 'Georgia'], federal: ['Federal - Gulf'], outside: 'Outside US waters' });
    api.locate.mockResolvedValue(FLORIDA);
    api.getSpecies.mockResolvedValue(SPECIES);
});

const names = () => within(screen.getByRole('list')).getAllByRole('listitem').map((li) => li.querySelector('strong').textContent);

describe('ExploreScreen', () => {
    it('explains what to do before a place is chosen', async () => {
        render(<ExploreScreen onAsk={vi.fn()} />);
        expect(screen.getByText(/tap the map where you’re fishing/i)).toBeInTheDocument();
        await screen.findByRole('option', { name: 'Georgia' });   // the list of places has loaded
    });

    it('locates a tap on the map, then lists the species with rules there', async () => {
        const user = userEvent.setup();
        render(<ExploreScreen onAsk={vi.fn()} />);
        await user.click(screen.getByRole('button', { name: 'tap the map' }));
        expect(api.locate).toHaveBeenCalledWith({ latitude: 27.95, longitude: -82.46, accuracy_m: null });
        expect(api.getSpecies).toHaveBeenCalledWith('Florida');
        expect(await screen.findByRole('heading', { name: 'Florida' })).toBeInTheDocument();
        expect(names()).toEqual(['Red drum', 'Blue crab']);   // pinfish has no rules: hidden by default
        expect(screen.getByText('2 species recorded in Florida')).toBeInTheDocument();
    });

    it('chooses a place from the list without the map', async () => {
        const user = userEvent.setup();
        render(<ExploreScreen onAsk={vi.fn()} />);
        await screen.findByRole('option', { name: 'Georgia' });
        await user.selectOptions(screen.getByRole('combobox', { name: /choose a state/i }), 'Florida');
        expect(api.locate).toHaveBeenCalledWith({ jurisdiction: 'Florida' });
        await screen.findByRole('heading', { name: 'Florida' });
    });

    it('filters: search, all species, nearby waters, kind', async () => {
        const user = userEvent.setup();
        render(<ExploreScreen onAsk={vi.fn()} />);
        await user.click(screen.getByRole('button', { name: 'tap the map' }));
        await screen.findByRole('heading', { name: 'Florida' });
        await user.click(screen.getByRole('checkbox', { name: 'With rules only' }));
        expect(names()).toEqual(['Red drum', 'Blue crab', 'Pinfish']);
        await user.click(screen.getByRole('checkbox', { name: 'Include nearby waters' }));
        expect(names()).toContain('Striped bass');
        await user.selectOptions(screen.getByRole('combobox', { name: 'Kind' }), 'shellfish');
        expect(names()).toEqual(['Blue crab']);
        await user.selectOptions(screen.getByRole('combobox', { name: 'Kind' }), 'all');
        await user.type(screen.getByRole('searchbox', { name: 'Search species' }), 'drum sci');
        expect(names()).toEqual(['Red drum']);
        await user.clear(screen.getByRole('searchbox', { name: 'Search species' }));
        await user.type(screen.getByRole('searchbox', { name: 'Search species' }), 'zzz');
        expect(screen.getByText('No species match.')).toBeInTheDocument();
    });

    it('marks species without rules, and asks about one that has them', async () => {
        const user = userEvent.setup();
        const onAsk = vi.fn();
        render(<ExploreScreen onAsk={onAsk} />);
        await user.click(screen.getByRole('button', { name: 'tap the map' }));
        await screen.findByRole('heading', { name: 'Florida' });
        await user.click(screen.getByRole('checkbox', { name: 'With rules only' }));
        expect(screen.getByText('No rules found')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Ask about the rules for Red drum' }));
        // A tap on the map is a pin the angler placed: a catch logged from that chat gets it as its spot
        expect(onAsk).toHaveBeenCalledWith('What are the regulations for Red drum?', { ...FLORIDA, pinned: true },
            { species: 'Red drum', ragKeys: ['red_drum'] });
    });

    it('shows a long list a page at a time', async () => {
        const user = userEvent.setup();
        api.getSpecies.mockResolvedValue({ ...SPECIES, home: Array.from({ length: 45 }, (_, i) => fish(`f${i}`, `fish ${i}`, true)) });
        render(<ExploreScreen onAsk={vi.fn()} />);
        await user.click(screen.getByRole('button', { name: 'tap the map' }));
        await screen.findByRole('heading', { name: 'Florida' });
        expect(names()).toHaveLength(40);
        await user.click(screen.getByRole('button', { name: 'Show more (5 left)' }));
        expect(names()).toHaveLength(45);
    });

    it('offers the other side of a nearby boundary', async () => {
        const user = userEvent.setup();
        api.locate.mockResolvedValueOnce({ ...FLORIDA, alternatives: ['Federal - Gulf'] })
            .mockResolvedValueOnce({ found: true, jurisdiction: 'Federal - Gulf', kind: 'federal', label: 'Federal waters (Gulf)', alternatives: [] });
        render(<ExploreScreen onAsk={vi.fn()} />);
        await user.click(screen.getByRole('button', { name: 'tap the map' }));
        await user.click(await screen.findByRole('button', { name: 'see Federal waters: Gulf' }));
        expect(api.locate).toHaveBeenLastCalledWith({ jurisdiction: 'Federal - Gulf' });
        await screen.findByRole('heading', { name: 'Federal waters (Gulf)' });
    });

    it('says so outside US waters, and when a lookup fails', async () => {
        const user = userEvent.setup();
        api.locate.mockResolvedValueOnce({ found: true, jurisdiction: 'none', kind: 'none', label: 'Outside US waters', alternatives: [] });
        render(<ExploreScreen onAsk={vi.fn()} />);
        await user.click(screen.getByRole('button', { name: 'tap the map' }));
        expect(await screen.findByText(/outside US waters, so there are no US rules/)).toBeInTheDocument();
        expect(api.getSpecies).not.toHaveBeenCalled();

        api.locate.mockRejectedValueOnce(new Error('Locate failed: 503'));
        await user.click(screen.getByRole('button', { name: /pin/ }));
        expect(await screen.findByRole('alert')).toHaveTextContent(/couldn’t work out where/);

        api.getSpecies.mockRejectedValueOnce(new Error('Species failed: 503'));
        await user.click(screen.getByRole('button', { name: /pin/ }));
        await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/species list isn’t available/));
    });
});
