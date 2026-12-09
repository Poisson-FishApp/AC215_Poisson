// The app's main flows against a mocked API (src/api.js).
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App.jsx';
import * as api from './api.js';

vi.mock('./api.js', () => ({
    detectFish: vi.fn(),
    identifyFish: vi.fn(),
    sendChatMessage: vi.fn(),
    sendFeedback: vi.fn(),
    getMe: vi.fn(),
    setAuthToken: vi.fn(),
    onUnauthorized: vi.fn(),
    locatePhoto: vi.fn(),
    locate: vi.fn(),
    getJurisdictions: vi.fn(),
}));

const FLORIDA = { found: true, jurisdiction: 'Florida', kind: 'state', label: 'Florida', catch_date: '2026-11-08',
                  alternatives: [], photo_taken_at: '2026-11-08T10:00:00', photo_age_days: 2 };

beforeEach(() => {
    vi.clearAllMocks();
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
        const link = screen.getByRole('link', { name: /freshwater regulations/i });
        expect(link).toHaveAttribute('href', 'https://example.gov/fl');
        expect(screen.getByRole('button', { name: /source 1/i })).toBeInTheDocument();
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
        await user.click(await screen.findByRole('button', { name: /bluegill/i }));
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
