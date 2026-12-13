// The catch log screen on its own, with a fake log: empty state, entries, notes (saved as you type),
// logging and editing a catch by hand, delete and undo, asking about a catch, and the CSV download.
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import LogScreen, { placeFor } from './LogScreen.jsx';
import * as api from '../api.js';
import { localDate } from '../lib/format.js';
import { allowLocation, clearLocation } from '../test/location.js';

vi.mock('../api.js', () => ({ getJurisdictions: vi.fn(), locatePhoto: vi.fn(), locate: vi.fn() }));

const FLORIDA = { jurisdiction: 'Florida', kind: 'state', nearest_state: 'Florida', label: 'Florida', catch_date: '2026-11-08' };
const ENTRY = { id: 'a', savedAt: '2026-11-08T10:00:00Z', species: 'Red drum', scientificName: 'Sciaenops ocellatus',
                confidence: 0.92, corrected: false, ragKeys: ['red_drum'], date: '2026-11-08', jurisdiction: 'Florida',
                placeLabel: 'Florida', place: FLORIDA, photo: 'data:image/jpeg;base64,xx', note: '' };
const CHOICES = { states: ['Florida', 'Maine'], federal: ['Federal - Gulf'], outside: 'Outside US waters' };

function fakeLog(entries = [ENTRY]) {
    return { entries, error: '', update: vi.fn(), remove: vi.fn(), restore: vi.fn(),
             add: vi.fn().mockResolvedValue({}), edit: vi.fn().mockResolvedValue({}) };
}

function show(log = fakeLog(), props = {}) {
    const handlers = { onAsk: vi.fn(), onIdentify: vi.fn() };
    const view = render(<LogScreen log={log} {...handlers} {...props} />);
    return { log, ...handlers, ...view };
}

beforeEach(() => {
    vi.clearAllMocks();
    api.getJurisdictions.mockResolvedValue(CHOICES);
    // A photo without GPS or a date, as phone browsers hand them over
    api.locatePhoto.mockResolvedValue({ found: false, catch_date: localDate(), photo_taken_at: null });
    URL.createObjectURL = vi.fn(() => 'blob:photo');
    URL.revokeObjectURL = vi.fn();
    localStorage.clear();
});
afterEach(clearLocation);

describe('LogScreen', () => {
    it('offers to log a catch or identify one when the log is empty', async () => {
        const user = userEvent.setup();
        const { onIdentify } = show(fakeLog([]));
        expect(screen.getByRole('heading', { name: 'Nothing logged yet' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Download CSV' })).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Identify a fish' }));
        expect(onIdentify).toHaveBeenCalled();
        expect(screen.getAllByRole('button', { name: 'Log a catch' })).toHaveLength(1);   // not twice on an empty log
    });

    it('lists each catch with its photo, place, date and match', () => {
        show(fakeLog([ENTRY, { ...ENTRY, id: 'b', species: 'Pinfish', corrected: true, photo: null,
                               placeLabel: 'Federal - Gulf' }]));
        expect(screen.getByRole('heading', { name: '2 catches, 2 species' })).toBeInTheDocument();
        expect(screen.getByRole('img', { name: 'Your Red drum' })).toHaveAttribute('src', ENTRY.photo);
        expect(screen.getByText(/Florida · 92% match/)).toBeInTheDocument();
        expect(screen.getByText(/Federal waters: Gulf · named by you/)).toBeInTheDocument();
    });

    it('deletes with an undo', async () => {
        const user = userEvent.setup();
        const { log } = show();
        await user.click(screen.getByRole('button', { name: /delete red drum/i }));
        expect(log.remove).toHaveBeenCalledWith('a');
        expect(screen.getByRole('status')).toHaveTextContent('Deleted Red drum.');
        await user.click(screen.getByRole('button', { name: 'Undo' }));
        expect(log.restore).toHaveBeenCalledWith(ENTRY);
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });

    it('asks about the rules for a logged catch, where it was caught, as that catch', async () => {
        const user = userEvent.setup();
        const { onAsk } = show();
        await user.click(screen.getByRole('button', { name: 'Rules' }));
        expect(onAsk).toHaveBeenCalledWith('What are the regulations for Red drum?', FLORIDA, {
            species: 'Red drum', ragKeys: ['red_drum'], scientificName: 'Sciaenops ocellatus', confidence: 0.92,
            corrected: false, photo: ENTRY.photo, logId: 'a',
        });
    });

    it('downloads the log as a CSV file', async () => {
        const user = userEvent.setup();
        const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
        show();
        await user.click(screen.getByRole('button', { name: 'Download CSV' }));
        expect(URL.createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
        expect(click).toHaveBeenCalled();
        click.mockRestore();
    });

    it('shows a storage problem', () => {
        show({ ...fakeLog(), error: 'Your browser couldn’t save the log.' });
        expect(screen.getByRole('alert')).toHaveTextContent('couldn’t save');
    });
});

describe('notes', () => {
    it('saves a note as you type, without leaving the box', async () => {
        const user = userEvent.setup();
        const { log } = show();
        await user.click(screen.getByRole('button', { name: 'Add a note to Red drum' }));
        const box = screen.getByRole('textbox', { name: 'Note for Red drum' });
        expect(box).toHaveFocus();
        await user.type(box, ' 24 inches, released ');
        await waitFor(() => expect(log.update).toHaveBeenCalledWith('a', { note: '24 inches, released' }));
        expect(box).toHaveFocus();
        expect(screen.getByRole('status')).toHaveTextContent('Saved');
    });

    it('saves right away when the page is hidden, as when switching apps on a phone', async () => {
        const user = userEvent.setup();
        const { log } = show();
        await user.click(screen.getByRole('button', { name: 'Add a note to Red drum' }));
        await user.type(screen.getByRole('textbox', { name: 'Note for Red drum' }), 'kept');
        act(() => { window.dispatchEvent(new Event('pagehide')); });
        expect(log.update).toHaveBeenCalledWith('a', { note: 'kept' });
        expect(log.update).toHaveBeenCalledTimes(1);   // not again once the delay is up
    });

    it('saves when the box closes, and then shows the note, which opens again for editing', async () => {
        const user = userEvent.setup();
        const { log } = show();
        await user.click(screen.getByRole('button', { name: 'Add a note to Red drum' }));
        await user.type(screen.getByRole('textbox', { name: 'Note for Red drum' }), 'on a gold spoon{Escape}');
        expect(log.update).toHaveBeenCalledWith('a', { note: 'on a gold spoon' });
        expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /note for red drum: on a gold spoon/i }));
        expect(screen.getByRole('textbox', { name: 'Note for Red drum' })).toHaveValue('on a gold spoon');
    });

    it('saves nothing when nothing changed', async () => {
        const user = userEvent.setup();
        const { log } = show(fakeLog([{ ...ENTRY, note: 'released' }]));
        expect(screen.queryByRole('button', { name: 'Add a note to Red drum' })).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /note for red drum: released/i }));
        await user.tab();
        expect(log.update).not.toHaveBeenCalled();
    });
});

describe('logging a catch by hand', () => {
    it('saves the species, date, place and note, with no photo needed', async () => {
        const user = userEvent.setup();
        const { log } = show(fakeLog([]));
        await user.click(screen.getAllByRole('button', { name: 'Log a catch' })[0]);
        const form = screen.getByRole('form', { name: 'Log a catch' });
        expect(within(form).getByLabelText('Date')).toHaveValue(localDate());
        expect(within(form).getByRole('button', { name: 'Save to log' })).toBeDisabled();

        await user.type(within(form).getByLabelText('Species'), 'Sheepshead');
        fireEvent.change(within(form).getByLabelText('Date'), { target: { value: '2026-12-01' } });
        await user.selectOptions(await within(form).findByRole('combobox', { name: 'Where' }), 'Florida');
        await user.type(within(form).getByLabelText('Note'), 'off the pier');
        await user.click(within(form).getByRole('button', { name: 'Save to log' }));

        expect(log.add).toHaveBeenCalledWith({
            species: 'Sheepshead', date: '2026-12-01', note: 'off the pier', photo: null,
            place: { jurisdiction: 'Florida', kind: 'state', nearest_state: 'Florida', label: 'Florida', catch_date: '2026-12-01' },
        });
        await waitFor(() => expect(screen.queryByRole('form')).not.toBeInTheDocument());
    });

    it('takes a photo from the gallery as well as the camera, and can be cancelled', async () => {
        const user = userEvent.setup();
        const { log } = show();
        await user.click(screen.getByRole('button', { name: 'Log a catch' }));
        const input = screen.getByTestId('log-photo-input');
        expect(input).not.toHaveAttribute('capture');
        await user.upload(input, new File(['fish'], 'drum.jpg', { type: 'image/jpeg' }));
        expect(screen.getByRole('img', { name: 'Your catch' })).toHaveAttribute('src', 'blob:photo');
        await user.click(screen.getByRole('button', { name: 'Cancel' }));
        expect(screen.queryByRole('form')).not.toBeInTheDocument();
        expect(log.add).not.toHaveBeenCalled();
    });
});

describe('where a catch logged by hand was caught', () => {
    const MAINE = { found: true, jurisdiction: 'Maine', kind: 'state', nearest_state: 'Maine', label: 'Maine',
                    catch_date: '2026-12-02', photo_taken_at: '2026-12-02T08:00:00', alternatives: [] };
    const HERE = { found: true, jurisdiction: 'Florida', kind: 'state', nearest_state: 'Florida', label: 'Florida',
                   catch_date: localDate(), photo_taken_at: null, alternatives: [], accuracy_m: 20 };
    const aPhoto = () => new File(['fish'], 'fish.jpg', { type: 'image/jpeg' });
    // A photo without GPS whose EXIF date is a few minutes ago (local time, as /locate/photo gives it)
    const minutesAgo = (m) => {
        const t = new Date(Date.now() - m * 60_000);
        return new Date(t.getTime() - t.getTimezoneOffset() * 60_000).toISOString().slice(0, 19);
    };
    const NO_GPS_JUST_TAKEN = () => ({ found: false, catch_date: localDate(), photo_taken_at: minutesAgo(3) });

    async function openForm(user) {
        await user.click(screen.getAllByRole('button', { name: 'Log a catch' })[0]);
        return screen.getByRole('form', { name: 'Log a catch' });
    }

    it('fills Where and the date from the photo’s GPS', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(MAINE);
        const { log } = show(fakeLog([]));
        const form = await openForm(user);
        await user.upload(screen.getByTestId('log-photo-input'), aPhoto());

        expect(await within(form).findByText('From your photo')).toBeInTheDocument();
        expect(within(form).getByRole('combobox', { name: 'Where' })).toHaveValue('Maine');
        expect(within(form).getByLabelText('Date')).toHaveValue('2026-12-02');
        expect(api.locate).not.toHaveBeenCalled();

        await user.type(within(form).getByLabelText('Species'), 'Striped bass');
        await user.click(within(form).getByRole('button', { name: 'Save to log' }));
        expect(log.add).toHaveBeenCalledWith(expect.objectContaining({
            date: '2026-12-02', place: expect.objectContaining({ jurisdiction: 'Maine', catch_date: '2026-12-02' }),
        }));
    });

    it('uses the phone’s location for a photo just taken without GPS, once location is allowed', async () => {
        const user = userEvent.setup();
        allowLocation('granted');
        api.locatePhoto.mockResolvedValue(NO_GPS_JUST_TAKEN());
        api.locate.mockResolvedValue(HERE);
        show(fakeLog([]));
        const form = await openForm(user);
        await user.upload(screen.getByTestId('log-photo-input'), aPhoto());

        expect(await within(form).findByText('Your current location')).toBeInTheDocument();
        expect(within(form).getByRole('combobox', { name: 'Where' })).toHaveValue('Florida');
        expect(api.locate).toHaveBeenCalledWith(expect.objectContaining({ latitude: 27.95, longitude: -82.46 }));
    });

    it('doesn’t use the location on its own before it’s allowed, for an older photo, or one with no date', async () => {
        const user = userEvent.setup();
        allowLocation('prompt');
        api.locatePhoto.mockResolvedValue(NO_GPS_JUST_TAKEN());
        show(fakeLog([]));
        const form = await openForm(user);
        await user.upload(screen.getByTestId('log-photo-input'), aPhoto());
        await waitFor(() => expect(api.locatePhoto).toHaveBeenCalled());

        allowLocation('granted');
        api.locatePhoto.mockResolvedValue({ found: false, catch_date: '2026-11-01', photo_taken_at: '2026-11-01T09:00:00' });
        await user.upload(screen.getByTestId('log-photo-input'), aPhoto());
        // No date at all (a library photo stripped of it): its file time isn't trusted, so it isn't "just taken"
        api.locatePhoto.mockResolvedValue({ found: false, catch_date: localDate(), photo_taken_at: null });
        await user.upload(screen.getByTestId('log-photo-input'), aPhoto());
        await waitFor(() => expect(api.locatePhoto).toHaveBeenCalledTimes(3));
        await waitFor(() => expect(within(form).queryByText(/finding where/i)).not.toBeInTheDocument());
        expect(navigator.geolocation.getCurrentPosition).not.toHaveBeenCalled();
        expect(within(form).getByRole('combobox', { name: 'Where' })).toHaveValue('');
    });

    it('never replaces a place the angler chose', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(MAINE);
        show(fakeLog([]));
        const form = await openForm(user);
        await user.selectOptions(await within(form).findByRole('combobox', { name: 'Where' }), 'Florida');
        await user.upload(screen.getByTestId('log-photo-input'), aPhoto());
        await waitFor(() => expect(within(form).getByLabelText('Date')).toHaveValue('2026-12-02'));
        expect(within(form).getByRole('combobox', { name: 'Where' })).toHaveValue('Florida');
    });

    it('fills Where from “Use my location”, and says when the location can’t be had', async () => {
        const user = userEvent.setup();
        allowLocation('prompt');
        api.locate.mockResolvedValue({ ...HERE, alternatives: ['Federal - Gulf'] });
        show(fakeLog([]));
        const form = await openForm(user);

        await user.click(within(form).getByRole('button', { name: 'Use my location' }));
        expect(await within(form).findByText(/please check it/i)).toBeInTheDocument();
        expect(within(form).getByRole('combobox', { name: 'Where' })).toHaveValue('Florida');

        api.locate.mockResolvedValue({ found: true, jurisdiction: 'none', kind: 'none', label: 'Outside US waters' });
        await user.click(within(form).getByRole('button', { name: 'Use my location' }));
        expect(await within(form).findByText(/outside US waters/i)).toBeInTheDocument();

        vi.spyOn(console, 'warn').mockImplementation(() => {});
        navigator.geolocation.getCurrentPosition.mockImplementation((ok, fail) => fail(new Error('denied')));
        await user.click(within(form).getByRole('button', { name: 'Use my location' }));
        expect(await within(form).findByText(/couldn’t get your location/i)).toBeInTheDocument();
    });
});

describe('editing a catch', () => {
    it('opens the catch in the form, filled in, and saves the changes', async () => {
        const user = userEvent.setup();
        const { log } = show();
        await user.click(screen.getByRole('button', { name: /edit red drum/i }));
        const form = screen.getByRole('form', { name: 'Edit Red drum' });
        const species = within(form).getByLabelText('Species');
        expect(species).toHaveValue('Red drum');
        expect(within(form).getByRole('img', { name: 'Your catch' })).toHaveAttribute('src', ENTRY.photo);
        await user.clear(species);
        await user.type(species, 'Black drum');
        await user.click(within(form).getByRole('button', { name: 'Save changes' }));
        expect(log.edit).toHaveBeenCalledWith('a', expect.objectContaining({
            species: 'Black drum', date: '2026-11-08', photo: ENTRY.photo,
            place: expect.objectContaining({ jurisdiction: 'Florida' }),
        }));
    });
});

describe('placeFor', () => {
    it('makes a place from a state, federal waters, or outside US waters', () => {
        expect(placeFor('', CHOICES)).toBeNull();
        expect(placeFor('Maine', CHOICES)).toMatchObject({ jurisdiction: 'Maine', kind: 'state', nearest_state: 'Maine' });
        expect(placeFor('Federal - Gulf', CHOICES)).toMatchObject({ kind: 'federal', label: 'Federal waters: Gulf' });
        expect(placeFor('Outside US waters', CHOICES)).toMatchObject({ jurisdiction: 'none', kind: 'none' });
    });
});
