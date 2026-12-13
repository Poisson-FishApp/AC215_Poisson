// Re-encoding a photo before it's kept: only the pixels go, at most 2048 px, as the angler saw it, and
// nothing at all when the browser can't redraw it.
import { afterEach, describe, expect, it } from 'vitest';
import { MAX_SIDE, withoutMetadata } from './photo.js';
import { clearCanvas, fakeCanvas, readText } from '../test/canvas.js';

// A JPEG whose bytes include its GPS position, as a phone's original file would
const original = () => new File(['\xff\xd8 Exif GPSLatitude 27.9501 GPSLongitude -82.4579 iPhone 15'], 'IMG_0412.jpg',
                                { type: 'image/jpeg' });

afterEach(clearCanvas);

describe('withoutMetadata', () => {
    it('makes a new JPEG of the pixels only, so the GPS and device don’t go with it', async () => {
        const { context, bitmap } = fakeCanvas();
        const copy = await withoutMetadata(original());
        expect(copy).toBeInstanceOf(File);
        expect(copy).toMatchObject({ name: 'photo.jpg', type: 'image/jpeg' });
        const text = await readText(copy);
        expect(text).not.toMatch(/GPS|27\.95|iPhone|IMG_0412/);
        expect(context.drawImage).toHaveBeenCalledWith(bitmap, 0, 0, MAX_SIDE, 1536);
        // Decoded with the photo's own rotation applied (the default), so it looks as the angler saw it
        expect(globalThis.createImageBitmap).toHaveBeenCalledWith(expect.any(File));
        expect(bitmap.close).toHaveBeenCalled();
    });

    it('scales a large photo down to 2048 px on its longer side, and leaves a small one as it is', async () => {
        fakeCanvas({ width: 3024, height: 4032 });
        expect(await readText(await withoutMetadata(original()))).toBe('clean 1536x2048');
        fakeCanvas({ width: 640, height: 480 });
        expect(await readText(await withoutMetadata(original()))).toBe('clean 640x480');
    });

    it('refuses, rather than sending the original, when the browser can’t redraw the photo', async () => {
        await expect(withoutMetadata(original())).rejects.toThrow(/can’t prepare/);   // jsdom: no createImageBitmap

        fakeCanvas();
        HTMLCanvasElement.prototype.getContext = () => null;
        await expect(withoutMetadata(original())).rejects.toThrow(/can’t prepare/);

        fakeCanvas();
        HTMLCanvasElement.prototype.toBlob = (callback) => callback(null);
        await expect(withoutMetadata(original())).rejects.toThrow(/couldn’t be prepared/);
    });
});
