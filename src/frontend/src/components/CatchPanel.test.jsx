// The catch panel on its own: what it shows for each state of a catch (no photo, identifying, a species,
// guesses, no fish), the location line, and the controls it hands back to the app.
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import CatchPanel from './CatchPanel.jsx';

const EMPTY = { photoUrl: null, species: null, scientificName: null, confidence: null, guesses: null,
                noFish: false, identifying: false, place: null };
const FLORIDA = { jurisdiction: 'Florida', kind: 'state', label: 'Florida', catch_date: '2026-11-08' };

function panel(info = {}, props = {}) {
    const handlers = { onChangeLocation: vi.fn(), onPhoto: vi.fn(), onSelect: vi.fn(), onFeedback: vi.fn() };
    render(<CatchPanel info={{ ...EMPTY, ...info }} {...handlers} {...props} />);
    return handlers;
}

describe('before a photo', () => {
    it('invites a photo and says a question works without one', () => {
        panel();
        expect(screen.getByText('No photo yet')).toBeInTheDocument();
        expect(screen.getByRole('heading', { name: 'Ask away' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /add a photo of your catch/i })).toBeInTheDocument();
        expect(screen.getByText('No location set')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Set' })).toBeInTheDocument();
    });

    it('hands a chosen photo to the app, and ignores a non-image', async () => {
        const user = userEvent.setup();
        const { onPhoto } = panel();
        const input = screen.getByTestId('panel-photo-input');
        await user.upload(input, new File(['notes'], 'notes.txt', { type: 'text/plain' }));
        expect(onPhoto).not.toHaveBeenCalled();
        const photo = new File(['fish'], 'bass.jpg', { type: 'image/jpeg' });
        await user.upload(input, photo);
        // From the library or the camera (the system's menu), so not known to be just taken
        expect(screen.getByTestId('panel-photo-input')).not.toHaveAttribute('capture');
        expect(onPhoto).toHaveBeenCalledWith(photo, { camera: false });
    });
});

describe('with a photo', () => {
    it('shows the photo and a skeleton while identifying', () => {
        panel({ photoUrl: 'blob:photo', identifying: true });
        expect(screen.getByRole('img', { name: 'Your fish' })).toHaveAttribute('src', 'blob:photo');
        expect(screen.getByText('Identifying…')).toBeInTheDocument();
        expect(screen.queryByRole('heading')).not.toBeInTheDocument();
    });

    it('names the species with its scientific name and how sure the classifier is', () => {
        panel({ photoUrl: 'blob:photo', species: 'Largemouth bass', scientificName: 'Micropterus salmoides', confidence: 0.917 });
        expect(screen.getByRole('heading', { name: 'Largemouth bass' })).toBeInTheDocument();
        expect(screen.getByText('Micropterus salmoides')).toBeInTheDocument();
        expect(screen.getByText('92% match')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /add another fish/i })).toBeInTheDocument();
    });

    it('does not repeat the name when the species has no separate scientific name', () => {
        panel({ photoUrl: 'blob:photo', species: 'Procambarus clarkii', scientificName: 'Procambarus clarkii', confidence: 0.8 });
        expect(screen.getAllByText('Procambarus clarkii')).toHaveLength(1);
    });

    it('lists the top three guesses when the species is uncertain', () => {
        const guesses = [{ name: 'Scup', confidence: 0.4 }, { name: 'Pinfish', confidence: 0.3 },
                         { name: 'Sheepshead', confidence: 0.1 }, { name: 'Black drum', confidence: 0.05 }];
        panel({ photoUrl: 'blob:photo', guesses });
        expect(screen.getByRole('heading', { name: 'Could be one of these' })).toBeInTheDocument();
        const items = within(screen.getByRole('list')).getAllByRole('listitem');
        expect(items.map((li) => li.textContent)).toEqual(['Scup40%', 'Pinfish30%', 'Sheepshead10%']);
    });

    it('asks for another photo when no fish was found', () => {
        panel({ photoUrl: 'blob:photo', noFish: true });
        expect(screen.getByText('No fish found')).toBeInTheDocument();
        expect(screen.getByRole('heading', { name: 'Try another photo' })).toBeInTheDocument();
    });
});

describe('the location line', () => {
    it('shows the place and date, and lets the angler change it', async () => {
        const user = userEvent.setup();
        const { onChangeLocation } = panel({ place: FLORIDA });
        expect(screen.getByText('Florida')).toBeInTheDocument();
        expect(screen.getByText(/caught nov 8, 2026/i)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Change' }));
        expect(onChangeLocation).toHaveBeenCalledTimes(1);
    });

    it('labels federal waters and skips the date when there is none', () => {
        panel({ place: { jurisdiction: 'Federal - Gulf', kind: 'federal' } });
        expect(screen.getByText('Federal waters: Gulf')).toBeInTheDocument();
        expect(screen.queryByText(/caught/i)).not.toBeInTheDocument();
    });

    it('freezes its controls while the app is busy', () => {
        panel({ place: FLORIDA }, { busy: true });
        expect(screen.getByRole('button', { name: 'Change' })).toBeDisabled();
        expect(screen.getByRole('button', { name: /add a photo of your catch/i })).toBeDisabled();
    });
});

describe('several catches', () => {
    const catches = [
        { key: 'a', photoUrl: 'blob:a', species: 'Largemouth bass' },
        { key: 'b', photoUrl: 'blob:b', identifying: true },
        { key: 'c', photoUrl: 'blob:c' },
    ];

    it('lists every catch, marks the active one, and switches on a click', async () => {
        const user = userEvent.setup();
        const { onSelect } = panel({ photoUrl: 'blob:a', species: 'Largemouth bass' }, { catches, activeKey: 'a' });
        expect(screen.getByText('Your catches · 3')).toBeInTheDocument();
        const active = screen.getByRole('button', { name: 'Largemouth bass: asking about this one' });
        expect(active).toHaveAttribute('aria-pressed', 'true');
        expect(screen.getByRole('button', { name: 'Ask about Identifying…' })).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Ask about Photo 3' }));
        expect(onSelect).toHaveBeenCalledWith('c');
    });

    it('is not shown for a single catch', () => {
        panel({ photoUrl: 'blob:a' }, { catches: catches.slice(0, 1), activeKey: 'a' });
        expect(screen.queryByText(/your catches/i)).not.toBeInTheDocument();
    });

    it('only the active catch stays clickable while busy', () => {
        panel({ photoUrl: 'blob:a' }, { catches, activeKey: 'a', busy: true });
        expect(screen.getByRole('button', { name: /asking about this one/i })).toBeEnabled();
        expect(screen.getByRole('button', { name: 'Ask about Photo 3' })).toBeDisabled();
    });
});

describe('wrong species?', () => {
    const photo = new File(['fish'], 'scup.jpg', { type: 'image/jpeg' });
    const identified = { photoUrl: 'blob:photo', photo, species: 'Scup', confidence: 0.8,
                         topK: [{ name: 'Scup', confidence: 0.8 }, { name: 'Pinfish', confidence: 0.1 }] };

    it('asks what the fish is and sends the name, with the other guesses as suggestions', async () => {
        const user = userEvent.setup();
        const { onFeedback } = panel(identified);
        await user.click(screen.getByRole('button', { name: 'Wrong species?' }));
        const input = screen.getByRole('combobox', { name: 'What is it?' });
        expect(screen.getByRole('button', { name: 'Send correction' })).toBeDisabled();
        expect(document.querySelectorAll('datalist option')).toHaveLength(1);  // Pinfish, not Scup itself
        await user.type(input, '  pinfish ');
        await user.click(screen.getByRole('button', { name: 'Send correction' }));
        expect(onFeedback).toHaveBeenCalledWith('pinfish');
    });

    it('is offered for guesses too, and can be cancelled', async () => {
        const user = userEvent.setup();
        panel({ photoUrl: 'blob:photo', photo, guesses: [{ name: 'Scup', confidence: 0.4 }] });
        await user.click(screen.getByRole('button', { name: 'None of these?' }));
        await user.click(screen.getByRole('button', { name: 'Cancel' }));
        expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'None of these?' })).toBeInTheDocument();
    });

    it('thanks the angler once sent, and shows the corrected species as theirs', () => {
        panel({ ...identified, species: 'Pinfish', feedback: 'sent', corrected: true });
        expect(screen.getByRole('heading', { name: 'Pinfish' })).toBeInTheDocument();
        expect(screen.getByText('As you told us.')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Wrong species?' })).not.toBeInTheDocument();
    });

    it('says so when sending failed', () => {
        panel({ ...identified, feedback: 'failed' });
        expect(screen.getByText(/didn't send/i)).toBeInTheDocument();
    });

    it('is not offered without a handler, or while busy', () => {
        render(<CatchPanel info={{ ...EMPTY, ...identified }} onChangeLocation={vi.fn()} onPhoto={vi.fn()} onSelect={vi.fn()} />);
        expect(screen.queryByRole('button', { name: 'Wrong species?' })).not.toBeInTheDocument();
        panel(identified, { busy: true });
        expect(screen.getByRole('button', { name: 'Wrong species?' })).toBeDisabled();
    });
});

describe('a fish asked about from Explore or the log', () => {
    it('names the fish without offering a correction, since there is no photo to label', () => {
        panel({ species: 'Red drum', from: 'explore' }, { onLog: vi.fn() });
        expect(screen.getByText('Asking about')).toBeInTheDocument();
        expect(screen.getByRole('heading', { name: 'Red drum' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Wrong species?' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Add to my log' })).toBeInTheDocument();
    });

    it('says a fish from the log is already there, with a way back to it', async () => {
        const user = userEvent.setup();
        const onViewLog = vi.fn();
        panel({ species: 'Red drum', from: 'log', photoUrl: 'data:image/jpeg;base64,xx' }, { logged: true, onViewLog });
        expect(screen.getByText('From your log')).toBeInTheDocument();
        expect(screen.getByText('In your log.')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Add to my log' })).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'View log' }));
        expect(onViewLog).toHaveBeenCalled();
    });
});
