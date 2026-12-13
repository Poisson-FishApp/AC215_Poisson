// The catch log kept in this browser (localStorage), used when the angler isn't signed in: it stays
// on this device, survives closing the page, and is gone if the browser's site data is cleared.
// Signed in, the log is kept in the account instead (hooks/useCatchLog.js).

const STORAGE_KEY = 'poisson-catch-log-v1';
export const MAX_ENTRIES = 300;      // a season of fishing; each entry is ~20-40 KB with its photo
const THUMB_SIZE = 320;              // px, the photo's longer side in the log

/** The saved log, newest first; [] when there is none or storage is unavailable. */
export function loadLog() {
    try {
        const entries = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
        return Array.isArray(entries) ? entries : [];
    } catch {
        return [];
    }
}

/** Save the log. Throws when the browser refuses (storage full, or blocked). */
export function saveLog(entries) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(entries));
}

/** A small JPEG of the photo as a data URL, to keep in the log; null if it can't be made. A data URL
 * (a photo already in the log) is kept as it is. */
export async function makeThumbnail(file, size = THUMB_SIZE) {
    if (typeof file === 'string') return file.startsWith('data:image/') ? file : null;
    if (!file || typeof createImageBitmap === 'undefined') return null;
    try {
        const bitmap = await createImageBitmap(file);   // EXIF rotation applied: the photo as the angler sees it
        const scale = Math.min(1, size / Math.max(bitmap.width, bitmap.height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        return canvas.toDataURL('image/jpeg', 0.8);
    } catch {
        return null;
    }
}

let counter = 0;
/** A new entry's id: time-ordered and unique on this device. */
export function newId(now = Date.now()) {
    counter = (counter + 1) % 1000;
    return `${now.toString(36)}-${counter.toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

// A catch's spot, for the catch map: latitude and longitude kept to 4 decimals (~10 m), and where it
// came from ('photo': its GPS; 'phone': the phone's location; 'pin': placed on a map by the angler)
const SPOT_SCALE = 1e4;

export function roundCoord(value) {
    return Math.round(value * SPOT_SCALE) / SPOT_SCALE;
}

/** The spot in a LocationContext (its coordinates, if it has them), as an entry keeps it; or null. */
export function spotFrom(place) {
    if (!place || place.latitude == null || place.longitude == null) return null;
    const spotSource = place.pinned ? 'pin' : place.source === 'photo' ? 'photo' : 'phone';
    return { latitude: roundCoord(place.latitude), longitude: roundCoord(place.longitude), spotSource };
}

/** The entry's fields for a spot: null clears them. */
export function spotFields(spot) {
    return spot
        ? { latitude: roundCoord(spot.latitude), longitude: roundCoord(spot.longitude), spotSource: spot.spotSource || 'pin' }
        : { latitude: null, longitude: null, spotSource: null };
}

/** Is the catch on the map? */
export function hasSpot(entry) {
    return Boolean(entry) && entry.latitude != null && entry.longitude != null;
}

/** How many entries, and how many different species. */
export function summarize(entries) {
    const species = new Set(entries.map((e) => (e.species || '').toLowerCase()).filter(Boolean));
    return { catches: entries.length, species: species.size };
}

const CSV_COLUMNS = [
    ['date', (e) => e.date || ''],
    ['species', (e) => e.species || ''],
    ['scientific_name', (e) => e.scientificName || ''],
    ['where', (e) => e.placeLabel || ''],
    ['jurisdiction', (e) => e.jurisdiction || ''],
    ['latitude', (e) => (hasSpot(e) ? e.latitude : '')],
    ['longitude', (e) => (hasSpot(e) ? e.longitude : '')],
    ['confidence', (e) => (e.confidence == null ? '' : Math.round(e.confidence * 100) + '%')],
    ['identified_by', (e) => (e.corrected ? 'you' : 'Poisson')],
    ['note', (e) => e.note || ''],
];

function csvCell(value) {
    if (typeof value === 'number') return String(value);   // e.g. a longitude: -82.4579 is a number, not a formula
    const text = String(value);
    // Quote anything with a separator, quote or line break; neutralise spreadsheet formulas
    const safe = /^[=+\-@]/.test(text) ? `'${text}` : text;
    return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

/** The log as CSV (no photos), oldest first, for a spreadsheet. */
export function toCsv(entries) {
    const rows = [...entries].reverse().map((e) => CSV_COLUMNS.map(([, get]) => csvCell(get(e))).join(','));
    return [CSV_COLUMNS.map(([name]) => name).join(','), ...rows].join('\n') + '\n';
}
