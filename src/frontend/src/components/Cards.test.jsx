// The crop card and the "another fish" card on their own.
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CropCard, MoreFishCard } from './Cards.jsx';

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
