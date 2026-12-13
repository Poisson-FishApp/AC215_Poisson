// The crop card and the "another fish" card on their own.
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CropCard, LogCatchCard, MoreFishCard } from './Cards.jsx';

const boxes = [[100, 100, 300, 200], [500, 300, 700, 500]];
const crop = (item = {}) => ({ url: 'blob:photo', width: 1000, height: 800, boxes, index: 0, done: false, ...item });

describe('CropCard', () => {
    it('confirms the chosen box', async () => {
        const user = userEvent.setup();
        const answer = vi.fn();
        render(<CropCard item={crop({ boxes: boxes.slice(0, 1) })} answer={answer} />);
        expect(screen.getByText(/I found a fish!/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /yes, that's my fish/i }));
        expect(answer).toHaveBeenCalledWith({ use: true, box: boxes[0], index: 0 });
    });

    it('offers the other fish and confirms the one tapped', async () => {
        const user = userEvent.setup();
        const answer = vi.fn();
        render(<CropCard item={crop()} answer={answer} />);
        expect(screen.getByText(/I found 2 fish!/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Choose fish 2' }));
        expect(screen.getByRole('button', { name: 'Choose fish 1' })).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /yes, that's my fish/i }));
        expect(answer).toHaveBeenCalledWith({ use: true, box: boxes[1], index: 1 });
    });

    it('can decline the crop, and freezes once answered', async () => {
        const user = userEvent.setup();
        const answer = vi.fn();
        render(<CropCard item={crop()} answer={answer} />);
        await user.click(screen.getByRole('button', { name: /use the full photo/i }));
        expect(answer).toHaveBeenCalledWith({ use: false });
        render(<CropCard item={crop({ done: true, value: { use: false } })} answer={answer} />);
        const [, declined] = screen.getAllByRole('button', { name: /use the full photo/i });
        expect(declined).toBeDisabled();
        expect(declined).toHaveClass('chosen');
    });
});

describe('MoreFishCard', () => {
    it('counts the fish left and answers yes or no', async () => {
        const user = userEvent.setup();
        const answer = vi.fn();
        render(<MoreFishCard item={{ remaining: 1 }} answer={answer} />);
        expect(screen.getByText(/another fish in this photo/i)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /yes, the next fish/i }));
        expect(answer).toHaveBeenCalledWith(true);

        render(<MoreFishCard item={{ remaining: 3 }} answer={answer} />);
        expect(screen.getByText(/3 more fish/i)).toBeInTheDocument();
        await user.click(screen.getAllByRole('button', { name: /no thanks/i })[1]);
        expect(answer).toHaveBeenLastCalledWith(false);
    });
});

describe('LogCatchCard', () => {
    const FLORIDA = { jurisdiction: 'Florida', kind: 'state', label: 'Florida', catch_date: '2026-11-08' };
    const logging = (logged = false) => ({ isLogged: vi.fn(() => logged), log: vi.fn(), logOther: vi.fn(), view: vi.fn() });
    const card = (fish, props = {}) => render(<LogCatchCard item={{ catchKey: 7 }} fish={fish} place={FLORIDA}
        busy={false} logging={logging()} {...props} />);

    it('logs an identified catch in one tap, saying what it will keep', async () => {
        const user = userEvent.setup();
        const l = logging();
        card({ species: 'Red drum' }, { logging: l });
        expect(screen.getByText(/Red drum, Florida, Nov 8, 2026, with your photo/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Log this catch' }));
        expect(l.log).toHaveBeenCalledWith(7);
    });

    it('offers the guesses, or naming it, when the species is uncertain', async () => {
        const user = userEvent.setup();
        const l = logging();
        card({ species: null, guesses: [{ name: 'Scup' }, { name: 'Pinfish' }, { name: 'Sheepshead' }, { name: 'Porgy' }] },
            { logging: l });
        expect(screen.getAllByRole('button', { name: /^Log as/ })).toHaveLength(3);
        await user.click(screen.getByRole('button', { name: 'Log as Pinfish' }));
        expect(l.log).toHaveBeenCalledWith(7, 'Pinfish');
        await user.click(screen.getByRole('button', { name: 'Something else…' }));
        expect(l.logOther).toHaveBeenCalledWith(7);
    });

    it('says it’s saved once logged, with a way to the log', async () => {
        const user = userEvent.setup();
        const l = logging(true);
        card({ species: 'Red drum' }, { logging: l });
        expect(screen.getByText(/Saved to your log: Red drum/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Log this catch' })).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Open my log' }));
        expect(l.view).toHaveBeenCalled();
    });

    it('shows nothing while identifying, when no fish was found, or without a log', () => {
        const { container: a } = card({ identifying: true });
        expect(a).toBeEmptyDOMElement();
        const { container: b } = card({ noFish: true });
        expect(b).toBeEmptyDOMElement();
        const { container: c } = card({ species: 'Red drum' }, { logging: null });
        expect(c).toBeEmptyDOMElement();
    });

    it('freezes while the app is busy', () => {
        card({ species: 'Red drum' }, { busy: true });
        expect(screen.getByRole('button', { name: 'Log this catch' })).toBeDisabled();
    });
});
