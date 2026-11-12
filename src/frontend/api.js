// api.js
//
// All calls to the backend go through these functions, which call the API
// service (src/api-service) at API_BASE_URL. The response shapes below are what
// main.js expects, so the API must return the same fields.
//
// Set USE_PLACEHOLDERS = true to click through the UI without the API running;
// the functions then return built-in placeholder responses instead.

const USE_PLACEHOLDERS = false;
// src/api-service: the URL in config.js (Cloud Run, where each service has its own address), or
// port 9000 of the host this page was opened from, so the same page works at http://localhost:8080
// and on a GCP VM (http://<VM IP>:8080). The API must allow this page's origin (ALLOWED_ORIGINS).
const API_BASE_URL = (window.POISSON_API_URL ||
    `${location.protocol === 'https:' ? 'https:' : 'http:'}//${location.hostname || 'localhost'}:9000`
).replace(/\/$/, '');

// Earlier messages sent with each question; the API refuses more than 20, and the LLM only uses the last 6
const CHAT_HISTORY_TURNS = 20;

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Find the fish in a photo without classifying it (the auto-crop preview).
 * `box` is [x1, y1, x2, y2] in pixels of the `width` x `height` original image.
 * enabled is false when no detector is configured (DETECTOR_MODEL on cnn-deploy).
 * @param {File} imageFile
 * @returns {Promise<{enabled: boolean, found: boolean, width: number, height: number, box?: number[], confidence?: number}>}
 */
async function detectFish(imageFile) {
    if (USE_PLACEHOLDERS) {
        await delay(600);
        return { enabled: false, found: false, width: 0, height: 0 };
    }
    const form = new FormData();
    form.append('file', imageFile);
    const response = await fetch(`${API_BASE_URL}/detect`, { method: 'POST', body: form });
    if (!response.ok) throw new Error(`Detect failed: ${response.status}`);
    return response.json();
}

/**
 * Identify the fish in a photo: BioCLIP 2 (zero-shot-deploy), favouring the species found where it
 * was caught; or the CNN (cnn-deploy), which only returns species and confidence.
 * @param {File} imageFile
 * @param {object|null} location  the confirmed LocationContext, if any
 * @param {boolean} crop  false: classify the photo exactly as sent (the auto-crop already ran,
 *   or the angler asked for the full photo)
 * @returns {Promise<{species: string, confidence: number, common_name?: string, scientific_name?: string,
 *   confirmed?: boolean, rag_keys?: string[], tier?: string,
 *   top_k?: Array<{species: string, common_name: string, scientific_name: string, confidence: number}>}>}
 *   confirmed false: not sure enough to name the species; show top_k as guesses instead.
 */
async function identifyFish(imageFile, location = null, crop = true) {
    if (USE_PLACEHOLDERS) {
        await delay(1200);
        return { species: 'largemouth_bass', common_name: 'largemouth bass', scientific_name: 'Micropterus salmoides',
                 confidence: 0.92, confirmed: true, rag_keys: ['largemouth_bass'], top_k: [] };
    }
    const form = new FormData();
    form.append('file', imageFile);
    // The classifier favours the species found there; none (outside US waters): no preference
    if (location && location.kind !== 'none') form.append('jurisdiction', location.jurisdiction);
    const response = await fetch(`${API_BASE_URL}/predict?crop=${crop}`, { method: 'POST', body: form });
    if (!response.ok) throw new Error(`Identify failed: ${response.status}`);
    return response.json();
}

/**
 * Ask a question about fishing regulations (answered by llm-rag's rag-service, through the API).
 * @param {{message: string, species: string|null, history: Array<{role: string, text: string}>,
 *          location: object|null, ragKeys: string[]}} request  location: the confirmed LocationContext,
 *          if any; ragKeys: the species' keys for the regulations search (from identifyFish)
 * @returns {Promise<{answer: string, sources: Array<{state: string, title: string, section: string, link: string}>}>}
 *   The answer cites sources as [1], [2], ... matching the order of `sources`.
 *   On failure the Error has the HTTP `status`: 429 means too many questions in a minute.
 */
async function sendChatMessage({ message, species, history, location, ragKeys = [] }) {
    if (USE_PLACEHOLDERS) {
        await delay(1000);
        return placeholderAnswer(message, species);
    }
    // Only the fields the regulations depend on
    const where = location ? {
        jurisdiction: location.jurisdiction, kind: location.kind,
        nearest_state: location.nearest_state, catch_date: location.catch_date,
    } : null;
    // Only the most recent messages: the API takes at most 20 (MAX_HISTORY_TURNS in its limits.py)
    const recent = history.slice(-CHAT_HISTORY_TURNS);
    const response = await fetch(`${API_BASE_URL}/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, species, history: recent, location: where, rag_keys: ragKeys }),
    });
    if (!response.ok) {
        const error = new Error(`Chat failed: ${response.status}`);
        error.status = response.status;
        throw error;
    }
    return response.json();
}

// Location (src/location-service, through the API). Every call returns a LocationContext:
// {found, jurisdiction, kind, nearest_state, label, latitude, longitude, accuracy_m, alternatives,
//  catch_date, date_source, photo_taken_at, photo_age_days, source, needs_confirmation, release}
// (see src/location-service/README.md).

/** Today's date on this device, YYYY-MM-DD (the server doesn't know the angler's time zone). */
function localDate() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/**
 * Where and when, from the photo's own GPS and date. No GPS: found is false.
 * @param {File} imageFile  the original file: resizing it would drop the GPS
 */
async function locatePhoto(imageFile) {
    if (USE_PLACEHOLDERS) {
        await delay(500);
        return { found: false, catch_date: localDate(), date_source: 'client', photo_taken_at: null,
                 photo_age_days: null, alternatives: [], needs_confirmation: true };
    }
    const form = new FormData();
    form.append('file', imageFile);
    form.append('client_date', localDate());
    const response = await fetch(`${API_BASE_URL}/locate/photo`, { method: 'POST', body: form });
    if (!response.ok) throw new Error(`Locate failed: ${response.status}`);
    return response.json();
}

/**
 * Where and when, from the device's GPS ({latitude, longitude, accuracy_m}) or the angler's
 * choice ({jurisdiction, nearest_state}); optionally catch_date (set by the angler) and
 * photo_taken_at (from locatePhoto).
 */
async function locate(request) {
    if (USE_PLACEHOLDERS) {
        await delay(500);
        const name = request.jurisdiction || 'Florida';
        const federal = name.startsWith('Federal - ');
        return { found: true, jurisdiction: name, kind: federal ? 'federal' : 'state',
                 nearest_state: federal ? request.nearest_state || null : name, label: name,
                 alternatives: [], catch_date: request.catch_date || localDate(),
                 date_source: request.catch_date ? 'manual' : 'client',
                 source: request.jurisdiction ? 'manual' : 'device',
                 needs_confirmation: !request.jurisdiction };
    }
    const response = await fetch(`${API_BASE_URL}/locate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ client_date: localDate(), ...request }),
    });
    if (!response.ok) throw new Error(`Locate failed: ${response.status}`);
    return response.json();
}

/** The choices for picking a location by hand. */
async function getJurisdictions() {
    if (USE_PLACEHOLDERS) {
        return { states: ['Florida', 'Maine', 'Texas'], federal: ['Federal - Gulf'], outside: 'Outside US waters' };
    }
    const response = await fetch(`${API_BASE_URL}/jurisdictions`);
    if (!response.ok) throw new Error(`Jurisdictions failed: ${response.status}`);
    return response.json();
}

// Placeholder answers: clearly marked, never real regulations
function placeholderAnswer(message, species) {
    const about = species ? ` about ${species.toLowerCase()}` : '';
    if (message === null) {
        // First answer after a photo: species + regulations
        return {
            answer: `Species identified: ${species}\n\n` +
                `Regulations (placeholder): once Poisson is connected, the size limits, bag limits ` +
                `and seasons for ${species.toLowerCase()} will appear here, with sources [1].\n\n` +
                `Which state are you fishing in?`,
            sources: [placeholderSource()],
        };
    }
    return {
        answer: `(Placeholder answer${about}) You asked: "${message}". Once Poisson is connected, ` +
            `the answer will come from the fishing regulation documents, with sources [1].`,
        sources: [placeholderSource()],
    };
}

function placeholderSource() {
    return {
        state: 'Example',
        title: 'Placeholder regulation document',
        section: 'Size and bag limits',
        link: 'https://www.ecfr.gov/current/title-50',
    };
}
