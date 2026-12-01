// The box editor on its own: the box arithmetic, what it draws, choosing another fish, and dragging.
import { fireEvent, render, screen } from '@testing-library/react';

// jsdom has no PointerEvent: a MouseEvent with the pointer event's name carries clientX / clientY
const pointer = (el, type, init = {}) => fireEvent(el, new MouseEvent(type, { bubbles: true, button: 0, ...init }));
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import BoxEditor, { moveBox } from './BoxEditor.jsx';

describe('moveBox', () => {
    const box = [100, 100, 300, 200];   // in a 1000 x 800 image

    it('moves the whole box and keeps it inside the image', () => {
        expect(moveBox(box, 'move', 50, -20, 1000, 800)).toEqual([150, 80, 350, 180]);
        expect(moveBox(box, 'move', 900, 900, 1000, 800)).toEqual([800, 700, 1000, 800]);
        expect(moveBox(box, 'move', -500, -500, 1000, 800)).toEqual([0, 0, 200, 100]);
    });

    it('resizes from an edge or a corner', () => {
        expect(moveBox(box, 'e', 40, 999, 1000, 800)).toEqual([100, 100, 340, 200]);
        expect(moveBox(box, 'n', 999, -30, 1000, 800)).toEqual([100, 70, 300, 200]);
        expect(moveBox(box, 'sw', -10, 25, 1000, 800)).toEqual([90, 100, 300, 225]);
    });

    it('never gets smaller than a fish or larger than the image', () => {
        expect(moveBox(box, 'w', 500, 0, 1000, 800)).toEqual([284, 100, 300, 200]);
        expect(moveBox(box, 's', 0, 5000, 1000, 800)).toEqual([100, 100, 300, 800]);
    });
});

describe('BoxEditor', () => {
    const boxes = [[100, 100, 300, 200], [500, 300, 700, 500]];

    function editor(props = {}) {
        const handlers = { onChange: vi.fn(), onSelect: vi.fn() };
        render(<BoxEditor url="blob:photo" width={1000} height={800} boxes={boxes} index={0} box={boxes[0]}
            {...handlers} {...props} />);
        return handlers;
    }

    it('shows the photo unrotated with the chosen box and the other fish', () => {
        editor();
        expect(screen.getByRole('img')).toHaveStyle({ imageOrientation: 'none' });
        const chosen = screen.getByRole('group', { name: /drag to adjust/i });
        expect(chosen).toHaveStyle({ left: '10%', top: '12.5%', width: '20%', height: '12.5%' });
        expect(screen.getByRole('button', { name: 'Choose fish 2' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Choose fish 1' })).not.toBeInTheDocument();
    });

    it('chooses another fish on a tap', async () => {
        const user = userEvent.setup();
        const { onSelect } = editor();
        await user.click(screen.getByRole('button', { name: 'Choose fish 2' }));
        expect(onSelect).toHaveBeenCalledWith(1);
    });

    it('drags the box, in image pixels', () => {
        // jsdom has no layout: pretend the frame is 500 px wide, so one screen pixel is two image pixels
        const clientWidth = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(500);
        try {
            const { onChange } = editor();
            const chosen = screen.getByRole('group', { name: /drag to adjust/i });
            pointer(chosen, 'pointerdown', { clientX: 10, clientY: 10 });
            pointer(chosen, 'pointermove', { clientX: 30, clientY: 15 });
            expect(onChange).toHaveBeenLastCalledWith([140, 110, 340, 210]);
            pointer(chosen, 'pointerup');
            pointer(chosen, 'pointermove', { clientX: 90, clientY: 90 });
            expect(onChange).toHaveBeenCalledTimes(1);  // released: no more moves
        } finally {
            clientWidth.mockRestore();
        }
    });

    it('resizes from a handle', () => {
        const clientWidth = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(500);
        try {
            const { onChange } = editor();
            const handle = document.querySelector('.box-handle-se');
            pointer(handle, 'pointerdown', { clientX: 0, clientY: 0 });
            pointer(handle, 'pointermove', { clientX: 10, clientY: 10 });
            expect(onChange).toHaveBeenLastCalledWith([100, 100, 320, 220]);
        } finally {
            clientWidth.mockRestore();
        }
    });

    it('does nothing once disabled', () => {
        const { onChange } = editor({ disabled: true });
        const chosen = screen.getByRole('group', { name: /drag to adjust/i });
        pointer(chosen, 'pointerdown', { clientX: 10, clientY: 10 });
        pointer(chosen, 'pointermove', { clientX: 50, clientY: 50 });
        expect(onChange).not.toHaveBeenCalled();
        expect(screen.getByRole('button', { name: 'Choose fish 2' })).toBeDisabled();
    });
});
