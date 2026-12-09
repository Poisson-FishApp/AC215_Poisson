// The catch log screen on its own, with a fake log: empty state, entries, notes, delete and undo,
// asking about a catch, and the CSV download.
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import LogScreen from './LogScreen.jsx';

const FLORIDA = { jurisdiction: 'Florida', kind: 'state', nearest_state: 'Florida', label: 'Florida', catch_date: '2026-11-08' };
const ENTRY = { id: 'a', savedAt: '2026-11-08T10:00:00Z', species: 'Red drum', scientificName: 'Sciaenops ocellatus',
                confidence: 0.92, corrected: false, ragKeys: ['red_drum'], date: '2026-11-08', jurisdiction: 'Florida',
                placeLabel: 'Florida', place: FLORIDA, photo: 'data:image/jpeg;base64,xx', note: '' };

function fakeLog(entries = [ENTRY]) {
    return { entries, error: '', update: vi.fn(), remove: vi.fn(), restore: vi.fn() };
}

beforeEach(() => {
    URL.createObjectURL = vi.fn(() => 'blob:csv');
    URL.revokeObjectURL = vi.fn();
});

describe('LogScreen', () => {
    it('points to identifying a fish when the log is empty', async () => {
        const user = userEvent.setup();
        const onIdentify = vi.fn();
        render(<LogScreen log={fakeLog([])} onAsk={vi.fn()} onIdentify={onIdentify} />);
        expect(screen.getByRole('heading', { name: 'Nothing logged yet' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Download CSV' })).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Identify a catch' }));
        expect(onIdentify).toHaveBeenCalled();
    });

    it('lists each catch with its photo, place, date and match', () => {
        render(<LogScreen log={fakeLog([ENTRY, { ...ENTRY, id: 'b', species: 'Pinfish', corrected: true, photo: null }])}
            onAsk={vi.fn()} onIdentify={vi.fn()} />);
        expect(screen.getByRole('heading', { name: '2 catches, 2 species' })).toBeInTheDocument();
        expect(screen.getByRole('img', { name: 'Your Red drum' })).toHaveAttribute('src', ENTRY.photo);
        expect(screen.getByText(/Florida · 92% match/)).toBeInTheDocument();
        expect(screen.getByText(/named by you/)).toBeInTheDocument();
    });

    it('saves a note when the box loses focus, trimmed, and only if it changed', async () => {
        const user = userEvent.setup();
        const log = fakeLog();
        render(<LogScreen log={log} onAsk={vi.fn()} onIdentify={vi.fn()} />);
        const box = screen.getByRole('textbox', { name: 'Note for Red drum' });
        await user.click(box);
        await user.tab();
        expect(log.update).not.toHaveBeenCalled();
        await user.type(box, ' 24 inches, released ');
        await user.tab();
        expect(log.update).toHaveBeenCalledWith('a', { note: '24 inches, released' });
    });

    it('deletes with an undo', async () => {
        const user = userEvent.setup();
        const log = fakeLog();
        render(<LogScreen log={log} onAsk={vi.fn()} onIdentify={vi.fn()} />);
        await user.click(screen.getByRole('button', { name: /delete red drum/i }));
        expect(log.remove).toHaveBeenCalledWith('a');
        expect(screen.getByRole('status')).toHaveTextContent('Deleted Red drum.');
        await user.click(screen.getByRole('button', { name: 'Undo' }));
        expect(log.restore).toHaveBeenCalledWith(ENTRY);
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });

    it('asks about the rules for a logged catch, where it was caught', async () => {
        const user = userEvent.setup();
        const onAsk = vi.fn();
        render(<LogScreen log={fakeLog()} onAsk={onAsk} onIdentify={vi.fn()} />);
        await user.click(screen.getByRole('button', { name: 'Rules' }));
        expect(onAsk).toHaveBeenCalledWith('What are the regulations for Red drum?', FLORIDA,
            { species: 'Red drum', ragKeys: ['red_drum'] });
    });

    it('downloads the log as a CSV file', async () => {
        const user = userEvent.setup();
        const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
        render(<LogScreen log={fakeLog()} onAsk={vi.fn()} onIdentify={vi.fn()} />);
        await user.click(screen.getByRole('button', { name: 'Download CSV' }));
        expect(URL.createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
        expect(click).toHaveBeenCalled();
        click.mockRestore();
    });

    it('shows a storage problem', () => {
        render(<LogScreen log={{ ...fakeLog(), error: 'Your browser couldn’t save the log.' }} onAsk={vi.fn()} onIdentify={vi.fn()} />);
        expect(screen.getByRole('alert')).toHaveTextContent('couldn’t save');
    });
});
