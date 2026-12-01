// The photo with the detector's boxes drawn on it. The chosen box can be dragged by its edges, corners
// or middle; another box is chosen by tapping it. Coordinates are in pixels of the stored image (EXIF
// rotation ignored, like the detector and the client-side crop), so the <img> is shown unrotated too.

import { useLayoutEffect, useRef, useState } from 'react';

const MIN_SIZE = 16;  // image pixels: smaller than this isn't a fish
const HANDLES = ['n', 'e', 's', 'w', 'nw', 'ne', 'sw', 'se'];

const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

/** Move or resize `box` by (dx, dy) image pixels according to which part was grabbed. */
export function moveBox(box, grab, dx, dy, width, height) {
    let [x1, y1, x2, y2] = box;
    if (grab === 'move') {
        const w = x2 - x1, h = y2 - y1;
        x1 = clamp(x1 + dx, 0, width - w);
        y1 = clamp(y1 + dy, 0, height - h);
        return [x1, y1, x1 + w, y1 + h];
    }
    if (grab.includes('w')) x1 = clamp(x1 + dx, 0, x2 - MIN_SIZE);
    if (grab.includes('e')) x2 = clamp(x2 + dx, x1 + MIN_SIZE, width);
    if (grab.includes('n')) y1 = clamp(y1 + dy, 0, y2 - MIN_SIZE);
    if (grab.includes('s')) y2 = clamp(y2 + dy, y1 + MIN_SIZE, height);
    return [x1, y1, x2, y2];
}

/**
 * @param {{url: string, width: number, height: number, boxes: number[][], index: number, box: number[],
 *          disabled?: boolean, onChange: (box: number[]) => void, onSelect: (index: number) => void}} props
 *   boxes: every fish (image pixels); index: the chosen one; box: its current, possibly adjusted, position
 */
export default function BoxEditor({ url, width, height, boxes, index, box, disabled = false, onChange, onSelect }) {
    const frame = useRef(null);
    const [scale, setScale] = useState(1);   // displayed pixels per image pixel
    const drag = useRef(null);

    // The frame's width follows the card; the image's aspect ratio sets its height
    useLayoutEffect(() => {
        const el = frame.current;
        if (!el || !width) return undefined;
        const measure = () => setScale(el.clientWidth / width);
        measure();
        if (typeof ResizeObserver === 'undefined') return undefined;
        const observer = new ResizeObserver(measure);
        observer.observe(el);
        return () => observer.disconnect();
    }, [width]);

    const toStyle = ([x1, y1, x2, y2]) => ({
        left: `${(x1 / width) * 100}%`, top: `${(y1 / height) * 100}%`,
        width: `${((x2 - x1) / width) * 100}%`, height: `${((y2 - y1) / height) * 100}%`,
    });

    // The handlers read which part was grabbed from the element (data-grab), so nothing touches the
    // drag ref during render
    const start = (e) => {
        if (disabled || e.button > 0) return;
        e.preventDefault();
        e.stopPropagation();
        drag.current = { grab: e.currentTarget.dataset.grab, x: e.clientX, y: e.clientY, box };
        e.currentTarget.setPointerCapture?.(e.pointerId);
    };
    const move = (e) => {
        const d = drag.current;
        if (!d) return;
        if (!scale) return;  // not laid out yet
        const dx = (e.clientX - d.x) / scale, dy = (e.clientY - d.y) / scale;
        onChange(moveBox(d.box, d.grab, dx, dy, width, height).map(Math.round));
    };
    const end = () => { drag.current = null; };

    return (
        <div ref={frame} className={`box-editor ${disabled ? 'disabled' : ''}`}
            style={{ aspectRatio: `${width} / ${height}` }}>
            <img src={url} alt="Your photo, with the fish the detector found" draggable="false"
                style={{ imageOrientation: 'none' }} />
            {boxes.map((other, i) => i !== index && (
                <button key={i} type="button" className="box-other" style={toStyle(other)} disabled={disabled}
                    aria-label={`Choose fish ${i + 1}`} title="Choose this fish" onClick={() => onSelect(i)} />
            ))}
            <div className="box-chosen" style={toStyle(box)} role="group" aria-label="The crop: drag to adjust"
                data-grab="move" onPointerDown={start} onPointerMove={move} onPointerUp={end} onPointerCancel={end}>
                {HANDLES.map((h) => (
                    <span key={h} className={`box-handle box-handle-${h}`} aria-hidden="true" data-grab={h}
                        onPointerDown={start} onPointerMove={move} onPointerUp={end} onPointerCancel={end} />
                ))}
            </div>
        </div>
    );
}
