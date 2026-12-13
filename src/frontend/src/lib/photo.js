// A photo the app sends to be kept (a species correction, api.sendFeedback) is re-encoded first: drawn
// onto a canvas and saved as a new JPEG, so only its pixels leave the browser. A phone or camera file
// can carry the exact GPS position, the time and the device in its metadata (EXIF); a canvas copy has
// none of it. The EXIF rotation is applied while drawing, so the photo still looks as the angler saw it.

export const MAX_SIDE = 2048;   // px: plenty for a test photo (the models see 224-640 px), and smaller to store

/**
 * A metadata-free JPEG copy of the photo (a File), at most MAX_SIDE px on its longer side. Throws if
 * this browser can't decode or redraw it: then the photo isn't sent at all, rather than sent as it is.
 */
export async function withoutMetadata(file, { maxSide = MAX_SIDE, quality = 0.9 } = {}) {
    if (typeof createImageBitmap === 'undefined') throw new Error('This browser can’t prepare the photo');
    const bitmap = await createImageBitmap(file);   // EXIF rotation applied (the tag itself isn't copied)
    try {
        const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        const context = canvas.getContext('2d');
        if (!context) throw new Error('This browser can’t prepare the photo');
        context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', quality));
        if (!blob) throw new Error('The photo couldn’t be prepared');
        return new File([blob], 'photo.jpg', { type: 'image/jpeg' });
    } finally {
        bitmap.close?.();
    }
}
