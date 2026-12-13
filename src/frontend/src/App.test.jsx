// The app's main flows against a mocked API (src/api.js).
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App.jsx';
import * as api from './api.js';
import { localDate } from './lib/format.js';
import { allowLocation, clearLocation } from './test/location.js';

vi.mock('./api.js', () => ({
    detectFish: vi.fn(),
    identifyFish: vi.fn(),
    sendChatMessage: vi.fn(),
    sendFeedback: vi.fn(),
    getMe: vi.fn(),
    getLog: vi.fn(() => Promise.resolve({ entries: [] })),
    putLogEntry: vi.fn(() => Promise.resolve({})),
    patchLogEntry: vi.fn(() => Promise.resolve({})),
    deleteLogEntry: vi.fn(() => Promise.resolve({})),
    deleteLog: vi.fn(() => Promise.resolve({})),
    importLog: vi.fn(() => Promise.resolve({ imported: 0 })),
    setAuthToken: vi.fn(),
    onUnauthorized: vi.fn(),
    locatePhoto: vi.fn(),
    locate: vi.fn(),
    getJurisdictions: vi.fn(),
    getSpecies: vi.fn(),
}));
// The catch map (Leaflet) as a stand-in
vi.mock('./components/CatchMap.jsx', () => ({
    default: ({ entries }) => <p>catch map: {entries.length} catches</p>,
}));
// Leaflet needs a real browser; the explore tests use a stand-in map that "taps" Tampa
vi.mock('./components/MapView.jsx', () => ({
    default: ({ onPick }) => <button type="button" onClick={() => onPick(27.95, -82.46)}>tap the map</button>,
}));

const FLORIDA = { found: true, jurisdiction: 'Florida', kind: 'state', label: 'Florida', catch_date: '2026-11-08',
                  alternatives: [], photo_taken_at: '2026-11-08T10:00:00', photo_age_days: 2 };

beforeEach(() => {
    vi.clearAllMocks();
    // Each test starts on the start screen, with nothing remembered from the last one
    window.history.replaceState(null, '', '/');
    sessionStorage.clear();
    URL.createObjectURL = vi.fn(() => 'blob:photo');
    URL.revokeObjectURL = vi.fn();
    Element.prototype.scrollTo = vi.fn();
    api.getJurisdictions.mockResolvedValue({ states: ['Florida', 'Maine'], federal: ['Federal - Gulf'], outside: 'Outside US waters' });
    api.sendChatMessage.mockResolvedValue({
        answer: '**Minimum size:** 14 inches [1]',
        sources: [{ state: 'Florida', title: 'Freshwater Regulations', section: 'Black bass', link: 'https://example.gov/fl' }],
    });
});

const photo = () => new File(['fish'], 'bass.jpg', { type: 'image/jpeg' });

describe('start screen', () => {
    it('offers a photo upload and a question', () => {
        render(<App />);
        expect(screen.getByRole('heading', { name: /what did you catch/i })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /upload a fish photo/i })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /ask a regulations question/i })).toBeInTheDocument();
    });
});

describe('asking a question without a photo', () => {
    it('sets a location, then answers with linked sources', async () => {
        const user = userEvent.setup();
        api.locate.mockResolvedValue({ ...FLORIDA, photo_taken_at: null });
        render(<App />);

        await user.click(screen.getByRole('button', { name: /ask a regulations question/i }));
        expect(screen.getByText(/ask me anything about recreational fishing regulations/i)).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: /set location/i }));
        await user.selectOptions(await screen.findByRole('combobox', { name: /state or waters/i }), 'Florida');
        await user.click(screen.getByRole('button', { name: 'Done' }));
        expect(api.locate).toHaveBeenCalledWith(expect.objectContaining({ jurisdiction: 'Florida' }));
        expect(await screen.findAllByText('Florida')).not.toHaveLength(0);

        await user.type(screen.getByLabelText(/your question/i), 'What is the size limit for bass?{Enter}');
        expect(await screen.findByText('Minimum size:')).toBeInTheDocument();
        expect(api.sendChatMessage).toHaveBeenLastCalledWith(expect.objectContaining({
            message: 'What is the size limit for bass?',
            location: expect.objectContaining({ jurisdiction: 'Florida' }),
        }));
        // The sources are folded to one line until opened
        const toggle = screen.getByRole('button', { name: /1 source.*florida/i });
        expect(toggle).toHaveAttribute('aria-expanded', 'false');
        expect(screen.queryByRole('link', { name: /freshwater regulations/i })).not.toBeInTheDocument();
        await user.click(toggle);
        const link = screen.getByRole('link', { name: /freshwater regulations/i });
        expect(link).toHaveAttribute('href', 'https://example.gov/fl');
        await user.click(toggle);
        expect(screen.queryByRole('link')).not.toBeInTheDocument();
        // A citation opens them, with its source highlighted
        await user.click(screen.getByRole('button', { name: /source 1/i }));
        expect(screen.getByRole('link', { name: /freshwater regulations/i }).closest('li')).toHaveClass('highlight');
    });

    it('offers to try again when the answer fails', async () => {
        const user = userEvent.setup();
        api.sendChatMessage.mockRejectedValueOnce(Object.assign(new Error('down'), { status: 500 }));
        render(<App />);
        await user.click(screen.getByRole('button', { name: /ask a regulations question/i }));
        await user.type(screen.getByLabelText(/your question/i), 'Do I need a license?{Enter}');
        await user.click(await screen.findByRole('button', { name: /try again/i }));
        expect(await screen.findByText('Minimum size:')).toBeInTheDocument();
        expect(api.sendChatMessage).toHaveBeenCalledTimes(2);
    });
});

describe('identifying a photo', () => {
    it('uses the photo GPS, names the species and answers its regulations', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue({ species: 'largemouth_bass', common_name: 'largemouth bass',
            scientific_name: 'Micropterus salmoides', confidence: 0.92, confirmed: true, rag_keys: ['largemouth_bass'] });
        render(<App />);

        await user.upload(screen.getByTestId('photo-input'), photo());
        const panel = await screen.findByRole('complementary', { name: /your catch/i });
        expect(await within(panel).findByText('Largemouth bass')).toBeInTheDocument();
        expect(within(panel).getByText('92% match')).toBeInTheDocument();
        expect(await screen.findByText(/from your photo/i)).toBeInTheDocument();
        await waitFor(() => expect(api.sendChatMessage).toHaveBeenCalledWith(expect.objectContaining({
            message: null, species: 'Largemouth bass', ragKeys: ['largemouth_bass'],
        })));
        expect(api.identifyFish).toHaveBeenCalledWith(expect.any(File), FLORIDA, true);
    });

    it('shows guesses when the species is uncertain, and asks about one', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue({ species: 'x', confidence: 0.4, confirmed: false, top_k: [
            { species: 'bluegill', common_name: 'bluegill', scientific_name: 'Lepomis macrochirus', confidence: 0.4 },
            { species: 'non_fish', common_name: '', scientific_name: '', confidence: 0.1 },
        ] });
        render(<App />);

        await user.upload(screen.getByTestId('photo-input'), photo());
        await user.click(await screen.findByRole('button', { name: /^bluegill/i }));
        await waitFor(() => expect(api.sendChatMessage).toHaveBeenCalledWith(expect.objectContaining({
            message: 'What are the regulations for Bluegill?',
        })));
    });

    it('asks where it was caught when the photo has no GPS', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue({ found: false, catch_date: '2026-11-20', photo_taken_at: null });
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue({ species: 'bluegill', common_name: 'bluegill', confidence: 0.9, confirmed: true });
        render(<App />);

        await user.upload(screen.getByTestId('photo-input'), photo());
        await user.click(await screen.findByRole('button', { name: 'Skip' }));
        await waitFor(() => expect(api.identifyFish).toHaveBeenCalledWith(expect.any(File), null, true));
    });

    it('adds another fish without losing the conversation, and switches back to the first', async () => {
        const user = userEvent.setup();
        api.locatePhoto
            .mockResolvedValueOnce(FLORIDA)
            .mockResolvedValueOnce({ found: false, catch_date: '2026-11-20', photo_taken_at: null });
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish
            .mockResolvedValueOnce({ species: 'largemouth_bass', common_name: 'largemouth bass', confidence: 0.92,
                                     confirmed: true, rag_keys: ['largemouth_bass'] })
            .mockResolvedValueOnce({ species: 'bluegill', common_name: 'bluegill', confidence: 0.88,
                                     confirmed: true, rag_keys: ['bluegill'] });
        render(<App />);

        await user.upload(screen.getByTestId('photo-input'), photo());
        const panel = await screen.findByRole('complementary', { name: /your catch/i });
        await within(panel).findByText('Largemouth bass');
        await waitFor(() => expect(screen.getByTestId('chat-photo-input')).not.toBeDisabled());

        // The second photo has no GPS: the first catch's location is kept, not asked again
        await user.upload(screen.getByTestId('chat-photo-input'), photo());
        expect(await within(panel).findByRole('heading', { name: 'Bluegill' })).toBeInTheDocument();
        expect(screen.getByText(/same as your last catch/i)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Skip' })).not.toBeInTheDocument();
        expect(api.identifyFish).toHaveBeenLastCalledWith(expect.any(File), FLORIDA, true);
        await waitFor(() => expect(api.sendChatMessage).toHaveBeenLastCalledWith(expect.objectContaining({
            message: null, species: 'Bluegill',
            history: expect.arrayContaining([expect.objectContaining({ text: '**Minimum size:** 14 inches [1]' })]),
        })));

        // Back to the bass: questions are about it again
        await waitFor(() => expect(within(panel).getByRole('button', { name: /ask about largemouth bass/i })).not.toBeDisabled());
        await user.click(within(panel).getByRole('button', { name: /ask about largemouth bass/i }));
        expect(screen.getByText(/now asking about your largemouth bass/i)).toBeInTheDocument();
        await user.type(screen.getByLabelText(/your question/i), 'Bag limit?{Enter}');
        await waitFor(() => expect(api.sendChatMessage).toHaveBeenLastCalledWith(expect.objectContaining({
            message: 'Bag limit?', species: 'Largemouth bass', ragKeys: ['largemouth_bass'],
        })));
    });
});

describe('a photo just taken on a phone (no GPS in it)', () => {
    const NO_GPS = { found: false, catch_date: localDate(), photo_taken_at: null };
    const HERE = { found: true, jurisdiction: 'Florida', kind: 'state', nearest_state: 'Florida', label: 'Florida',
                   catch_date: localDate(), alternatives: [], accuracy_m: 20, source: 'device', needs_confirmation: true };
    const BASS = { species: 'largemouth_bass', common_name: 'largemouth bass', confidence: 0.92, confirmed: true };

    beforeEach(() => {
        localStorage.clear();
        api.locatePhoto.mockResolvedValue(NO_GPS);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue(BASS);
    });
    afterEach(clearLocation);

    it('uses where the angler is, without asking, once location is allowed', async () => {
        const user = userEvent.setup();
        allowLocation('granted');
        api.locate.mockResolvedValue(HERE);
        render(<App />);

        await user.upload(screen.getByTestId('camera-input'), photo());
        expect(await screen.findByText(/your current location/i)).toBeInTheDocument();
        await waitFor(() => expect(api.identifyFish).toHaveBeenCalledWith(expect.any(File),
            expect.objectContaining({ jurisdiction: 'Florida' }), true));
        expect(api.locate).toHaveBeenCalledWith(expect.objectContaining({ latitude: 27.95, longitude: -82.46, accuracy_m: 20 }));
        expect(screen.queryByRole('button', { name: 'Skip' })).not.toBeInTheDocument();
        expect(screen.queryByText(/did you catch it in/i)).not.toBeInTheDocument();

        // "Ask me each time": the next photo asks again
        await user.click(screen.getByRole('button', { name: 'Ask me each time' }));
        expect(screen.getByText(/I'll ask where you caught the fish/i)).toBeInTheDocument();
        await user.click(screen.getAllByRole('button', { name: /start over/i })[0]);
        await user.upload(await screen.findByTestId('camera-input'), photo());
        expect(await screen.findByRole('button', { name: 'Always use it for new photos' })).toBeInTheDocument();
        expect(api.locate).toHaveBeenCalledTimes(1);
    });

    it('asks the angler to confirm a location near a boundary', async () => {
        const user = userEvent.setup();
        allowLocation('granted');
        api.locate.mockResolvedValue({ ...HERE, alternatives: ['Federal - Gulf'] });
        render(<App />);

        await user.upload(screen.getByTestId('camera-input'), photo());
        expect(await screen.findByText(/did you catch it in/i)).toBeInTheDocument();
        expect(api.identifyFish).not.toHaveBeenCalled();
        await user.click(screen.getByRole('radio', { name: 'Federal waters: Gulf' }));
        api.locate.mockResolvedValue({ ...HERE, jurisdiction: 'Federal - Gulf', kind: 'federal' });
        await user.click(screen.getByRole('button', { name: 'Yes' }));
        await waitFor(() => expect(api.identifyFish).toHaveBeenCalledWith(expect.any(File),
            expect.objectContaining({ jurisdiction: 'Federal - Gulf' }), true));
    });

    it('offers the current location first before it is allowed, and says the browser will ask', async () => {
        const user = userEvent.setup();
        allowLocation('prompt');
        api.locate.mockResolvedValue(HERE);
        render(<App />);

        await user.upload(screen.getByTestId('camera-input'), photo());
        expect(await screen.findByText(/if your browser asks, allow location/i)).toBeInTheDocument();
        expect(navigator.geolocation.getCurrentPosition).not.toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: /use my current location/i }));
        await user.click(await screen.findByRole('button', { name: 'Yes' }));
        await waitFor(() => expect(api.identifyFish).toHaveBeenCalledWith(expect.any(File),
            expect.objectContaining({ jurisdiction: 'Florida' }), true));
    });

    it('lets the angler pick a photo from the library, or go straight to the camera', () => {
        render(<App />);
        expect(screen.getByTestId('photo-input')).not.toHaveAttribute('capture');
        expect(screen.getByTestId('camera-input')).toHaveAttribute('capture', 'environment');
        expect(screen.getByRole('button', { name: /take a photo/i })).toBeInTheDocument();
    });

    it('asks for a library photo with no date, even with location allowed', async () => {
        const user = userEvent.setup();
        allowLocation('granted');
        render(<App />);

        await user.upload(screen.getByTestId('photo-input'), photo());
        expect(await screen.findByRole('button', { name: 'Skip' })).toBeInTheDocument();
        expect(navigator.geolocation.getCurrentPosition).not.toHaveBeenCalled();
    });

    it('uses where the angler is for a library photo whose date says it was just taken', async () => {
        const user = userEvent.setup();
        allowLocation('granted');
        const t = new Date(Date.now() - 5 * 60_000);
        const fiveMinutesAgo = new Date(t.getTime() - t.getTimezoneOffset() * 60_000).toISOString().slice(0, 19);
        api.locatePhoto.mockResolvedValue({ ...NO_GPS, photo_taken_at: fiveMinutesAgo });
        api.locate.mockResolvedValue(HERE);
        render(<App />);

        await user.upload(screen.getByTestId('photo-input'), photo());
        expect(await screen.findByText(/your current location/i)).toBeInTheDocument();
        expect(api.locate).toHaveBeenCalledWith(expect.objectContaining({ photo_taken_at: fiveMinutesAgo }));
    });

    it('still asks for an older photo from the library', async () => {
        const user = userEvent.setup();
        allowLocation('granted');
        api.locatePhoto.mockResolvedValue({ ...NO_GPS, catch_date: '2026-11-01', photo_taken_at: '2026-11-01T09:00:00' });
        render(<App />);

        await user.upload(screen.getByTestId('photo-input'), photo());
        expect(await screen.findByText(/it was taken on/i)).toBeInTheDocument();
        expect(navigator.geolocation.getCurrentPosition).not.toHaveBeenCalled();
        expect(api.locate).not.toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: 'Skip' }));
        await waitFor(() => expect(api.identifyFish).toHaveBeenCalledWith(expect.any(File), null, true));
    });
});

describe('the detector found fish', () => {
    const twoFish = { enabled: true, found: true, width: 1000, height: 800, box: [100, 100, 300, 200], confidence: 0.9,
                      boxes: [{ box: [100, 100, 300, 200], confidence: 0.9 }, { box: [500, 300, 700, 500], confidence: 0.6 }] };

    it('shows the boxes on the photo, identifies the chosen fish, then offers the next one', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue(twoFish);
        api.identifyFish
            .mockResolvedValueOnce({ species: 'scup', common_name: 'scup', confidence: 0.9, confirmed: true, rag_keys: ['scup'] })
            .mockResolvedValueOnce({ species: 'pinfish', common_name: 'pinfish', confidence: 0.8, confirmed: true, rag_keys: [] });
        render(<App />);
        await user.upload(screen.getByTestId('photo-input'), photo());

        // The crop card: two fish, the first chosen; no crop in jsdom (createImageBitmap is missing), so the
        // full photo is sent, but the flow is the same
        await screen.findByText(/I found 2 fish!/);
        expect(screen.getByRole('button', { name: 'Choose fish 2' })).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /yes, that's my fish/i }));
        await screen.findByRole('heading', { name: 'Scup' });
        expect(api.detectFish).toHaveBeenCalledTimes(1);

        // Another fish? Yes: the detector isn't asked again, the second box is chosen
        await user.click(await screen.findByRole('button', { name: /yes, the next fish/i }));
        const cards = await screen.findAllByText(/I found 2 fish!/);
        expect(cards).toHaveLength(2);
        expect(screen.getByRole('button', { name: 'Choose fish 1' })).toBeInTheDocument();
        await user.click(screen.getAllByRole('button', { name: /yes, that's my fish/i })[1]);
        await screen.findByRole('heading', { name: 'Pinfish' });
        expect(api.detectFish).toHaveBeenCalledTimes(1);
        expect(screen.getByText('Your catches · 2')).toBeInTheDocument();
        expect(screen.getAllByText(/I also spotted/)).toHaveLength(1);  // not asked again: none left
    });

    it('lets the angler decline the crop', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ ...twoFish, boxes: twoFish.boxes.slice(0, 1) });
        api.identifyFish.mockResolvedValue({ species: 'scup', common_name: 'scup', confidence: 0.9, confirmed: true, rag_keys: ['scup'] });
        render(<App />);
        await user.upload(screen.getByTestId('photo-input'), photo());
        await user.click(await screen.findByRole('button', { name: /use the full photo/i }));
        await screen.findByRole('heading', { name: 'Scup' });
        expect(api.identifyFish.mock.calls[0][2]).toBe(false);  // crop=false: the photo as sent
        expect(screen.queryByText(/I also spotted/)).not.toBeInTheDocument();
    });
});

describe('correcting the species', () => {
    it('sends the feedback with the photo and prediction, then answers about the corrected fish', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue({ species: 'scup', common_name: 'scup', confidence: 0.8, confirmed: true,
                                            rag_keys: ['scup'], model: 'release_1/bioclip-2@abcdef0',
                                            top_k: [{ species: 'scup', common_name: 'scup', confidence: 0.8 },
                                                    { species: 'pinfish', common_name: 'pinfish', confidence: 0.1 }] });
        api.sendFeedback.mockResolvedValue({ stored: true, id: '2026-12-01/x' });
        render(<App />);
        await user.upload(screen.getByTestId('photo-input'), photo());
        await screen.findByRole('heading', { name: 'Scup' });
        await waitFor(() => expect(api.sendChatMessage).toHaveBeenCalledTimes(1));

        await user.click(await screen.findByRole('button', { name: 'Wrong species?' }));
        await user.type(screen.getByRole('combobox', { name: 'What is it?' }), 'pinfish');
        await user.click(screen.getByRole('button', { name: 'Send correction' }));

        await screen.findByText(/as you told us/i);
        expect(api.sendFeedback).toHaveBeenCalledWith(expect.objectContaining({
            predicted: 'scup', correct: 'pinfish', confidence: 0.8, jurisdiction: 'Florida', model: 'release_1/bioclip-2@abcdef0',
        }));
        expect(api.sendFeedback.mock.calls[0][0].photo).toBeInstanceOf(File);
        expect(screen.getByRole('heading', { name: 'Pinfish' })).toBeInTheDocument();
        expect(screen.getByText("It's actually a pinfish.")).toBeInTheDocument();
        // The regulations for the corrected species: no question, the species, no rag keys
        const last = api.sendChatMessage.mock.calls.at(-1)[0];
        expect(last).toMatchObject({ message: null, species: 'Pinfish', ragKeys: [] });
    });

    it('reports a failed send and keeps the species', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue({ species: 'scup', common_name: 'scup', confidence: 0.8, confirmed: true, rag_keys: ['scup'] });
        api.sendFeedback.mockRejectedValue(new Error('Feedback failed: 503'));
        render(<App />);
        await user.upload(screen.getByTestId('photo-input'), photo());
        await screen.findByRole('heading', { name: 'Scup' });
        await waitFor(() => expect(api.sendChatMessage).toHaveBeenCalledTimes(1));
        await user.click(await screen.findByRole('button', { name: 'Wrong species?' }));
        await user.type(screen.getByRole('combobox', { name: 'What is it?' }), 'pinfish');
        await user.click(screen.getByRole('button', { name: 'Send correction' }));
        await screen.findByText(/didn't send/i);
        expect(screen.getByRole('heading', { name: 'Scup' })).toBeInTheDocument();
    });
});

describe('the catch log', () => {
    beforeEach(() => localStorage.clear());

    const identifyRedDrum = async (user) => {
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue({ species: 'red_drum', common_name: 'red drum', scientific_name: 'Sciaenops ocellatus',
                                            confidence: 0.92, confirmed: true, rag_keys: ['red_drum'] });
        await user.upload(screen.getByTestId('photo-input'), photo());
        await screen.findByRole('heading', { name: 'Red drum' });
        await waitFor(() => expect(api.sendChatMessage).toHaveBeenCalledTimes(1));
    };

    it('logs an identified catch, lists it under My log, and asks about it from there as that catch', async () => {
        const user = userEvent.setup();
        render(<App />);
        await identifyRedDrum(user);

        await user.click(screen.getByRole('button', { name: 'Add to my log' }));
        expect(await screen.findByText('In your log.')).toBeInTheDocument();
        const saved = JSON.parse(localStorage.getItem('poisson-catch-log-v1'));
        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ species: 'Red drum', jurisdiction: 'Florida', date: '2026-11-08', confidence: 0.92 });

        // "View log" opens it; its Rules opens a chat about the logged fish, with the way back to the log
        await user.click(screen.getByRole('button', { name: 'View log' }));
        expect(window.location.hash).toBe('#/log');
        expect(screen.getByRole('heading', { name: '1 catch, 1 species' })).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Rules' }));
        await waitFor(() => expect(api.sendChatMessage).toHaveBeenCalledTimes(2));
        expect(api.sendChatMessage.mock.calls[1][0]).toMatchObject({
            message: 'What are the regulations for Red drum?', species: 'Red drum', ragKeys: ['red_drum'],
            location: expect.objectContaining({ jurisdiction: 'Florida' }),
        });
        const panel = screen.getByRole('complementary', { name: 'Your catch' });
        expect(within(panel).getByText('From your log')).toBeInTheDocument();
        expect(within(panel).getByRole('heading', { name: 'Red drum' })).toBeInTheDocument();
        expect(within(panel).queryByRole('button', { name: 'Add to my log' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: /tell me more about the red drum rules/i })).toBeInTheDocument();
        // Back to the log: the browser's Back, or the My log tab
        await user.click(screen.getByRole('button', { name: /my log/i }));
        expect(window.location.hash).toBe('#/log');
    });

    it("opens a chat ready for a photo from an empty log's Identify a fish, then identifies it", async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue({ species: 'red_drum', common_name: 'red drum', confidence: 0.92,
                                            confirmed: true, rag_keys: ['red_drum'] });
        render(<App />);
        await user.click(screen.getByRole('button', { name: /my log/i }));
        await user.click(screen.getByRole('button', { name: 'Identify a fish' }));
        expect(window.location.hash).toBe('#/chat');
        expect(screen.getByText(/send me a photo of your fish/i)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /set location/i })).not.toBeInTheDocument();   // the photo asks
        await user.upload(screen.getByTestId('panel-photo-input'), photo());
        expect(await screen.findByRole('heading', { name: 'Red drum' })).toBeInTheDocument();
    });

    it('keeps the log after a reload, and counts it on the My log tab', () => {
        localStorage.setItem('poisson-catch-log-v1', JSON.stringify([{ id: 'x', species: 'Scup', date: '2026-10-01' }]));
        render(<App />);
        expect(screen.getByRole('button', { name: 'My log, 1 catch' })).toHaveTextContent('1');
    });

    it('logs a fish asked about from Explore, without a photo', async () => {
        const user = userEvent.setup();
        api.locate.mockResolvedValue(FLORIDA);
        api.getSpecies.mockResolvedValue({ jurisdiction: 'Florida', label: 'Florida', nearby: [], home: [
            { species: 'red_drum', common_name: 'red drum', kind: 'fish', rag_keys: ['red_drum'], regulated: true },
        ] });
        render(<App />);
        await user.click(screen.getByRole('button', { name: /explore/i }));
        await user.click(await screen.findByRole('button', { name: 'tap the map' }));
        await user.click(await screen.findByRole('button', { name: 'Ask about the rules for Red drum' }));
        await user.click(await screen.findByRole('button', { name: 'Add to my log' }));
        await screen.findByText('In your log.');
        expect(JSON.parse(localStorage.getItem('poisson-catch-log-v1'))[0])
            .toMatchObject({ species: 'Red drum', jurisdiction: 'Florida', photo: null, ragKeys: ['red_drum'] });
    });
});

describe('explore', () => {
    const species = { jurisdiction: 'Florida', label: 'Florida', nearby: [], home: [
        { species: 'red_drum', common_name: 'red drum', scientific_name: 'Sciaenops ocellatus', kind: 'fish',
          rag_keys: ['red_drum', 'drums'], regulated: true },
    ] };

    it('finds the species around a tapped spot and asks about one in the chat', async () => {
        const user = userEvent.setup();
        api.locate.mockResolvedValue(FLORIDA);
        api.getSpecies.mockResolvedValue(species);
        render(<App />);
        await user.click(screen.getByRole('button', { name: /explore/i }));
        await user.click(await screen.findByRole('button', { name: 'tap the map' }));
        await user.click(await screen.findByRole('button', { name: 'Ask about the rules for Red drum' }));
        await waitFor(() => expect(api.sendChatMessage).toHaveBeenCalledTimes(1));
        expect(api.sendChatMessage.mock.calls[0][0]).toMatchObject({
            message: 'What are the regulations for Red drum?', species: 'Red drum', ragKeys: ['red_drum', 'drums'],
            location: expect.objectContaining({ jurisdiction: 'Florida' }),
        });
        expect(screen.getByRole('button', { name: 'Start over' })).toBeInTheDocument();   // in the chat
        expect(screen.getByText('Asking about')).toBeInTheDocument();
        expect(screen.getByRole('heading', { name: 'Red drum' })).toBeInTheDocument();
    });

    it('goes back from the chat to the map, at the same place', async () => {
        const user = userEvent.setup();
        api.locate.mockResolvedValue(FLORIDA);
        api.getSpecies.mockResolvedValue(species);
        render(<App />);
        await user.click(screen.getByRole('button', { name: /explore/i }));
        await user.click(await screen.findByRole('button', { name: 'tap the map' }));
        await user.click(await screen.findByRole('button', { name: 'Ask about the rules for Red drum' }));
        expect(window.location.hash).toBe('#/chat');

        await user.click(screen.getByRole('button', { name: 'Explore' }));
        expect(await screen.findByRole('heading', { name: 'Florida' })).toBeInTheDocument();
        expect(await screen.findByRole('button', { name: 'Ask about the rules for Red drum' })).toBeInTheDocument();
        expect(window.location.hash).toBe('#/explore');
        expect(api.getSpecies).toHaveBeenCalledTimes(2);   // looked up again on the way back
    });
});

describe('addresses and the Back button', () => {
    it('gives each view its own address, and Back returns to the previous one', async () => {
        const user = userEvent.setup();
        localStorage.clear();
        render(<App />);
        await user.click(screen.getByRole('button', { name: /my log/i }));
        expect(window.location.hash).toBe('#/log');
        expect(screen.getByRole('heading', { name: 'Nothing logged yet' })).toBeInTheDocument();

        act(() => {
            window.history.back();
        });
        await waitFor(() => expect(screen.getByRole('heading', { name: /what did you catch/i })).toBeInTheDocument());
    });

    it('opens the view in the address, e.g. after a refresh on the log', () => {
        window.history.replaceState(null, '', '/#/log');
        render(<App />);
        expect(screen.getByRole('heading', { name: /nothing logged yet|catch/i })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'My log' })).toHaveAttribute('aria-current', 'page');
    });

    it('shows the start screen for a chat that is gone after a refresh', () => {
        window.history.replaceState(null, '', '/#/chat');
        render(<App />);
        expect(screen.getByRole('heading', { name: /what did you catch/i })).toBeInTheDocument();
        expect(window.location.hash).toBe('#/');
    });
});

describe('the tabs', () => {
    it('switch between Identify, Explore and My log, marking the one shown', async () => {
        const user = userEvent.setup();
        localStorage.clear();
        render(<App />);
        const tabs = screen.getByRole('navigation', { name: 'Sections' });
        const tab = (name) => within(tabs).getByRole('button', { name });
        expect(tab('Identify')).toHaveAttribute('aria-current', 'page');

        await user.click(tab('Explore'));
        expect(await screen.findByText(/tap the map where you’re fishing/i)).toBeInTheDocument();
        expect(tab('Explore')).toHaveAttribute('aria-current', 'page');
        expect(tab('Identify')).not.toHaveAttribute('aria-current');

        await user.click(tab('My log'));
        expect(screen.getByRole('heading', { name: 'Nothing logged yet' })).toBeInTheDocument();

        await user.click(tab('Identify'));
        expect(screen.getByRole('heading', { name: /what did you catch/i })).toBeInTheDocument();
    });

    it('bring Identify back to the chat in progress, not a new start', async () => {
        const user = userEvent.setup();
        render(<App />);
        await user.click(screen.getByRole('button', { name: /ask a regulations question/i }));
        expect(screen.getByText(/ask me anything/i)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Explore' }));
        await user.click(screen.getByRole('button', { name: 'Identify' }));
        expect(window.location.hash).toBe('#/chat');
        expect(screen.getByText(/ask me anything/i)).toBeInTheDocument();
        // Start over is the way to a new start
        await user.click(screen.getByRole('button', { name: 'Start over' }));
        expect(screen.getByRole('heading', { name: /what did you catch/i })).toBeInTheDocument();
    });
});

describe('logging from the identify chat', () => {
    beforeEach(() => localStorage.clear());
    const saved = () => JSON.parse(localStorage.getItem('poisson-catch-log-v1') || '[]');
    const unsure = { species: 'x', confidence: 0.4, confirmed: false, top_k: [
        { species: 'scup', common_name: 'scup', scientific_name: 'Stenotomus chrysops', confidence: 0.4 },
        { species: 'pinfish', common_name: 'pinfish', scientific_name: 'Lagodon rhomboides', confidence: 0.3 },
    ] };

    it('logs an identified catch from the chat, with its species, place and date, no typing', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue({ species: 'red_drum', common_name: 'red drum', scientific_name: 'Sciaenops ocellatus',
                                            confidence: 0.92, confirmed: true, rag_keys: ['red_drum'] });
        render(<App />);
        await user.upload(screen.getByTestId('photo-input'), photo());
        await user.click(await screen.findByRole('button', { name: 'Log this catch' }));
        expect(await screen.findByText(/Saved to your log: Red drum/)).toBeInTheDocument();
        expect(saved()).toHaveLength(1);
        expect(saved()[0]).toMatchObject({ species: 'Red drum', scientificName: 'Sciaenops ocellatus', confidence: 0.92,
                                           corrected: false, jurisdiction: 'Florida', date: '2026-11-08', ragKeys: ['red_drum'] });
        // The catch panel knows too: no second way to log the same catch
        expect(screen.queryByRole('button', { name: 'Add to my log' })).not.toBeInTheDocument();
    });

    it('logs an uncertain catch as the guess the angler picks', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue(unsure);
        render(<App />);
        await user.upload(screen.getByTestId('photo-input'), photo());
        await user.click(await screen.findByRole('button', { name: 'Log as Pinfish' }));
        expect(await screen.findByText(/Saved to your log/)).toBeInTheDocument();
        expect(saved()[0]).toMatchObject({ species: 'Pinfish', scientificName: 'Lagodon rhomboides', confidence: null,
                                           corrected: true, ragKeys: [], jurisdiction: 'Florida' });
    });

    it('names it in the log form, with the photo and place already filled in', async () => {
        const user = userEvent.setup();
        api.locatePhoto.mockResolvedValue(FLORIDA);
        api.detectFish.mockResolvedValue({ enabled: false, found: false });
        api.identifyFish.mockResolvedValue(unsure);
        api.getJurisdictions.mockResolvedValue({ states: ['Florida', 'Maine'], federal: ['Federal - Gulf'], outside: 'Outside US waters' });
        render(<App />);
        await user.upload(screen.getByTestId('photo-input'), photo());
        await user.click(await screen.findByRole('button', { name: 'Something else…' }));

        const form = await screen.findByRole('form', { name: 'Log a catch' });
        expect(within(form).getByRole('img', { name: 'Your catch' })).toBeInTheDocument();
        expect(within(form).getByLabelText('Date')).toHaveValue('2026-11-08');
        await waitFor(() => expect(within(form).getByLabelText('Where')).toHaveValue('Florida'));
        await user.type(within(form).getByRole('combobox', { name: 'Species' }), 'Sheepshead');
        await user.click(within(form).getByRole('button', { name: 'Save to log' }));

        await waitFor(() => expect(saved()).toHaveLength(1));
        expect(saved()[0]).toMatchObject({ species: 'Sheepshead', jurisdiction: 'Florida', date: '2026-11-08', corrected: true });
        // Back in the chat, that catch shows as logged
        await user.click(screen.getByRole('button', { name: /identify/i }));
        expect(await screen.findByText(/Saved to your log/)).toBeInTheDocument();
    });
});

describe('the catch log as a map', () => {
    it('has its own address, so Back returns to the list', async () => {
        const user = userEvent.setup();
        localStorage.setItem('poisson-catch-log-v1', JSON.stringify([{
            id: 'a', savedAt: '2026-11-08T10:00:00Z', species: 'Red drum', date: '2026-11-08', note: '',
            latitude: 27.95, longitude: -82.46, spotSource: 'pin',
        }]));
        window.history.replaceState(null, '', '/#/log');
        render(<App />);

        await user.click(screen.getByRole('button', { name: 'Map' }));
        expect(window.location.hash).toBe('#/log/map');
        expect(await screen.findByText('catch map: 1 catches')).toBeInTheDocument();

        await act(async () => {
            window.history.back();
            await new Promise((resolve) => { window.addEventListener('popstate', resolve, { once: true }); });
        });
        expect(window.location.hash).toBe('#/log');
        expect(await screen.findByRole('heading', { name: 'Red drum' })).toBeInTheDocument();
        localStorage.clear();
    });
});
