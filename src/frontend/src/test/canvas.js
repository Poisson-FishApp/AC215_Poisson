// Test stand-ins for drawing a photo on a canvas, which jsdom can't do: createImageBitmap gives a
// bitmap of the given size, and the canvas saves whatever was drawn as a small "clean" JPEG blob.
import { vi } from 'vitest';

const saved = {};

/** Decoding and redrawing work; returns the spies, to check what was drawn and saved. */
export function fakeCanvas({ width = 4032, height = 3024 } = {}) {
    if (!('createImageBitmap' in saved)) {   // jsdom's own, once (a test may fake it twice)
        saved.createImageBitmap = globalThis.createImageBitmap;
        saved.getContext = HTMLCanvasElement.prototype.getContext;
        saved.toBlob = HTMLCanvasElement.prototype.toBlob;
    }
    const bitmap = { width, height, close: vi.fn() };
    const context = { drawImage: vi.fn() };
    globalThis.createImageBitmap = vi.fn(async () => bitmap);
    HTMLCanvasElement.prototype.getContext = vi.fn(() => context);
    HTMLCanvasElement.prototype.toBlob = vi.fn(function toBlob(callback, type) {
        callback(new Blob([`clean ${this.width}x${this.height}`], { type }));
    });
    return { bitmap, context };
}

/** Back to jsdom's own (no createImageBitmap, no canvas drawing). */
export function clearCanvas() {
    if ('createImageBitmap' in saved) {
        if (saved.createImageBitmap) globalThis.createImageBitmap = saved.createImageBitmap;
        else delete globalThis.createImageBitmap;
        HTMLCanvasElement.prototype.getContext = saved.getContext;
        HTMLCanvasElement.prototype.toBlob = saved.toBlob;
        delete saved.createImageBitmap;
    }
}

/** A blob's text (jsdom's Blob has no .text()). */
export function readText(blob) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsText(blob);
    });
}
