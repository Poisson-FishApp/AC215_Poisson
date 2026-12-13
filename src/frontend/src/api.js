// api.js
//
// All calls to the backend go through these functions, which call the API service
// (src/api-service) at API_BASE_URL. The response shapes below are what the app expects,
// so the API must return the same fields.
//
// VITE_USE_PLACEHOLDERS=true (e.g. `VITE_USE_PLACEHOLDERS=true npm run dev`) clicks through the
// UI without the API running: the functions then return built-in placeholder responses instead.

import { localDate } from './lib/format.js';
import { withoutMetadata } from './lib/photo.js';

const USE_PLACEHOLDERS = import.meta.env.VITE_USE_PLACEHOLDERS === 'true';

// src/api-service: the URL in config.js (Cloud Run, where each service has its own address), or
// port 9000 of the host this page was opened from, so the same build works at http://localhost:8080
// and on a GCP VM (http://<VM IP>:8080). The API must allow this page's origin (ALLOWED_ORIGINS).
const API_BASE_URL = (window.POISSON_API_URL ||
    `${location.protocol === 'https:' ? 'https:' : 'http:'}//${location.hostname || 'localhost'}:9000`
).replace(/\/$/, '');

// Earlier messages sent with each question; the API refuses more than 20, and the LLM only uses the last 6
const CHAT_HISTORY_TURNS = 20;

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Sign-in (hooks/useAuth.js): the angler's Google ID token, sent as a Bearer token on every call.
// api-service checks it (api/user_auth.py) when sign-in is on. null: not signed in, or sign-in off
let authToken = null;
let unauthorized = null;   // called when the API says the token is missing, expired or refused

export function setAuthToken(token) {
    authToken = token;
}

export function onUnauthorized(callback) {
    unauthorized = callback;
}

/** fetch() with the sign-in token added. */
function call(url, init = {}) {
    const headers = { ...(init.headers || {}) };
    if (authToken) headers.Authorization = `Bearer ${authToken}`;
    return fetch(url, { ...init, headers });
}

async function json(response, what) {
    if (!response.ok) {
        const error = new Error(`${what} failed: ${response.status}`);
        error.status = response.status;
        // 401: the token expired or was refused; 403: this account isn't allowed. Back to sign-in
        if ((response.status === 401 || response.status === 403) && unauthorized) {
            let detail = '';
            try { detail = (await response.json()).detail || ''; } catch { /* not JSON */ }
            unauthorized(response.status, detail);
        }
        throw error;
    }
    return response.json();
}

/**
 * The signed-in angler, as the API sees the token: {signed_in, email, name, picture}.
 * Fails with status 403 when the account isn't allowed to use the app.
 */
export async function getMe() {
    if (USE_PLACEHOLDERS) return { signed_in: false };
    return json(await call(`${API_BASE_URL}/me`), 'Sign-in');
}

/**
 * Find the fish in a photo without classifying it (the auto-crop preview).
 * `boxes` are every fish found, most confident first, each [x1, y1, x2, y2] in pixels of the
 * `width` x `height` original image (as stored: EXIF rotation ignored); `box` / `confidence` are
 * the first. enabled is false when the detector is off or down.
 * @param {File} imageFile
 * @returns {Promise<{enabled: boolean, found: boolean, width: number, height: number, box?: number[], confidence?: number,
 *   boxes?: Array<{box: number[], confidence: number}>}>}
 */
export async function detectFish(imageFile) {
    if (USE_PLACEHOLDERS) {
        await delay(600);
        return { enabled: false, found: false, width: 0, height: 0, boxes: [] };
    }
    const form = new FormData();
    form.append('file', imageFile);
    return json(await call(`${API_BASE_URL}/detect`, { method: 'POST', body: form }), 'Detect');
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
export async function identifyFish(imageFile, location = null, crop = true) {
    if (USE_PLACEHOLDERS) {
        await delay(1200);
        return { species: 'largemouth_bass', common_name: 'largemouth bass', scientific_name: 'Micropterus salmoides',
                 confidence: 0.92, confirmed: true, rag_keys: ['largemouth_bass'], top_k: [] };
    }
    const form = new FormData();
    form.append('file', imageFile);
    // The classifier favours the species found there; none (outside US waters): no preference
    if (location && location.kind !== 'none') form.append('jurisdiction', location.jurisdiction);
    return json(await call(`${API_BASE_URL}/predict?crop=${crop}`, { method: 'POST', body: form }), 'Identify');
}

/**
 * The angler says the species was wrong, and what it was. The photo (the crop that was classified)
 * and the correction are kept as a labelled example (api-service's /feedback). The photo is sent as a
 * re-encoded copy (lib/photo.js), without its metadata (GPS, time, device); if it can't be re-encoded,
 * nothing is sent and the call fails.
 * @param {{photo: File, predicted: string|null, correct: string, confidence: number|null,
 *          jurisdiction: string|null, model: string|null, note?: string}} report
 * @returns {Promise<{stored: boolean, id: string}>}
 */
export async function sendFeedback({ photo, predicted, correct, confidence, jurisdiction, model, note }) {
    if (USE_PLACEHOLDERS) {
        await delay(400);
        return { stored: false, id: 'placeholder' };
    }
    const form = new FormData();
    form.append('file', await withoutMetadata(photo));
    form.append('correct', correct);
    if (predicted) form.append('predicted', predicted);
    if (confidence != null) form.append('confidence', String(confidence));
    if (jurisdiction) form.append('jurisdiction', jurisdiction);
    if (model) form.append('model', model);
    if (note) form.append('note', note);
    return json(await call(`${API_BASE_URL}/feedback`, { method: 'POST', body: form }), 'Feedback');
}

/**
 * Ask a question about fishing regulations (answered by llm-rag's rag-service, through the API).
 * @param {{message: string|null, species: string|null, history: Array<{role: string, text: string}>,
 *          location: object|null, ragKeys: string[]}} request  message null: the first answer after a
 *          photo; location: the confirmed LocationContext, if any; ragKeys: the species' keys for the
 *          regulations search (from identifyFish)
 * @returns {Promise<{answer: string, sources: Array<{state: string, title: string, section: string, link: string}>}>}
 *   The answer cites sources as [1], [2], ... matching the order of `sources`.
 *   On failure the Error has the HTTP `status`: 429 means too many questions in a minute.
 */
export async function sendChatMessage({ message, species, history, location, ragKeys = [] }) {
    if (USE_PLACEHOLDERS) {
        await delay(1400);
        return placeholderAnswer(message, species);
    }
    // Only the fields the regulations depend on
    const where = location ? {
        jurisdiction: location.jurisdiction, kind: location.kind,
        nearest_state: location.nearest_state, catch_date: location.catch_date,
    } : null;
    // Only the most recent messages: the API takes at most 20 (MAX_HISTORY_TURNS in its limits.py)
    const recent = history.slice(-CHAT_HISTORY_TURNS);
    const response = await call(`${API_BASE_URL}/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, species, history: recent, location: where, rag_keys: ragKeys }),
    });
    return json(response, 'Chat');
}

// Location (src/location-service, through the API). Every call returns a LocationContext:
// {found, jurisdiction, kind, nearest_state, label, latitude, longitude, accuracy_m, alternatives,
//  catch_date, date_source, photo_taken_at, photo_age_days, source, needs_confirmation, release}
// (see src/location-service/README.md).

/**
 * Where and when, from the photo's own GPS and date. No GPS: found is false.
 * @param {File} imageFile  the original file: resizing it would drop the GPS
 */
export async function locatePhoto(imageFile) {
    if (USE_PLACEHOLDERS) {
        await delay(500);
        return { found: false, catch_date: localDate(), date_source: 'client', photo_taken_at: null,
                 photo_age_days: null, alternatives: [], needs_confirmation: true };
    }
    const form = new FormData();
    form.append('file', imageFile);
    form.append('client_date', localDate());
    return json(await call(`${API_BASE_URL}/locate/photo`, { method: 'POST', body: form }), 'Locate');
}

/**
 * Where and when, from the device's GPS ({latitude, longitude, accuracy_m}) or the angler's
 * choice ({jurisdiction, nearest_state}); optionally catch_date (set by the angler) and
 * photo_taken_at (from locatePhoto).
 */
export async function locate(request) {
    if (USE_PLACEHOLDERS) {
        await delay(500);
        const name = request.jurisdiction || 'Florida';
        const federal = name.startsWith('Federal - ');
        return { found: true, jurisdiction: name, kind: federal ? 'federal' : 'state',
                 nearest_state: federal ? request.nearest_state || null : name, label: name,
                 alternatives: request.jurisdiction ? [] : ['Federal - Gulf'],
                 catch_date: request.catch_date || localDate(),
                 date_source: request.catch_date ? 'manual' : 'client',
                 source: request.jurisdiction ? 'manual' : 'device',
                 needs_confirmation: !request.jurisdiction };
    }
    const response = await call(`${API_BASE_URL}/locate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ client_date: localDate(), ...request }),
    });
    return json(response, 'Locate');
}

/**
 * The species that may be around a jurisdiction (a state, "Federal - <region>" or "none"): the
 * classifier's classes that are home there and nearby, regulated ones first.
 * @param {string} jurisdiction
 * @returns {Promise<{jurisdiction: string, label: string,
 *   home: Array<{species: string, common_name: string|null, scientific_name: string|null, kind: string,
 *                rag_keys: string[], regulated: boolean}>, nearby: Array<object>}>}
 */
export async function getSpecies(jurisdiction) {
    if (USE_PLACEHOLDERS) {
        await delay(300);
        return { jurisdiction, label: jurisdiction, nearby: [], home: [
            { species: 'red_drum', common_name: 'red drum', scientific_name: 'Sciaenops ocellatus', kind: 'fish',
              rag_keys: ['red_drum'], regulated: true },
        ] };
    }
    const query = new URLSearchParams({ jurisdiction });
    return json(await call(`${API_BASE_URL}/species?${query}`), 'Species');
}

// The signed-in angler's catch log, kept in their account (api-service's /log, in Firestore). Entries
// have the shape hooks/useCatchLog.js makes; the photo is a small JPEG data URL.

/** @returns {Promise<{entries: object[]}>} the log, newest first */
export async function getLog() {
    return json(await call(`${API_BASE_URL}/log`), 'Log');
}

/** Add a catch, or replace it: the id is made here, so a retried save never adds it twice. */
export async function putLogEntry(entry) {
    return json(await call(`${API_BASE_URL}/log/${encodeURIComponent(entry.id)}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(entry),
    }), 'Log');
}

/** Change some of a catch's fields. */
export async function patchLogEntry(id, changes) {
    return json(await call(`${API_BASE_URL}/log/${encodeURIComponent(id)}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(changes),
    }), 'Log');
}

export async function deleteLogEntry(id) {
    return json(await call(`${API_BASE_URL}/log/${encodeURIComponent(id)}`, { method: 'DELETE' }), 'Log');
}

/** Delete the whole log. */
export async function deleteLog() {
    return json(await call(`${API_BASE_URL}/log`, { method: 'DELETE' }), 'Log');
}

/** Bring catches kept in this browser into the account; those already there are left alone. */
export async function importLog(entries) {
    return json(await call(`${API_BASE_URL}/log/import`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ entries }),
    }), 'Log');
}

/** The choices for picking a location by hand. */
export async function getJurisdictions() {
    if (USE_PLACEHOLDERS) {
        return { states: ['Florida', 'Maine', 'Texas'], federal: ['Federal - Gulf'], outside: 'Outside US waters' };
    }
    return json(await call(`${API_BASE_URL}/jurisdictions`), 'Jurisdictions');
}

// Placeholder answers: clearly marked, never real regulations
function placeholderAnswer(message, species) {
    const about = species ? ` about ${species.toLowerCase()}` : '';
    if (message === null) {
        // First answer after a photo: species + regulations
        return {
            answer: `**${species}** Nice catch! (placeholder answer)\n\n` +
                `* **Keep it?** from the state's rules [1]\n` +
                `* **Size:** from the state's rules [1]\n` +
                `* **Bag limit:** from the state's rules [1][2]\n` +
                `* **Season:** open or closed today [2]`,
            sources: [placeholderSource(), { ...placeholderSource(), title: 'Second placeholder document', section: 'Seasons' }],
        };
    }
    return {
        answer: `(Placeholder answer${about}) You asked: "${message}". Once Poisson is connected, ` +
            'the answer will come from the regulation knowledgebase, with sources [1].',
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
