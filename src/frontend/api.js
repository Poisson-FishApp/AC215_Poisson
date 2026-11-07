// api.js
//
// All calls to the backend go through these two functions, which call the API
// service (src/api-service) at API_BASE_URL. The response shapes below are what
// main.js expects, so the API must return the same fields.
//
// Set USE_PLACEHOLDERS = true to click through the UI without the API running;
// the functions then return built-in placeholder responses instead.

const USE_PLACEHOLDERS = false;
// src/api-service, on port 9000 of the host this page was opened from, so the
// same page works at http://localhost:8080 and on a GCP VM (http://<VM IP>:8080).
// The API must allow that origin (ALLOWED_ORIGINS in docker-compose.yml).
const API_BASE_URL = `${location.protocol === 'https:' ? 'https:' : 'http:'}//${location.hostname || 'localhost'}:9000`;

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Find the fish in a photo without classifying it (the auto-crop preview).
 * `box` is [x1, y1, x2, y2] in pixels of the `width` x `height` original image.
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
 * Identify the fish in a photo (future: CNN species classifier).
 * @param {File} imageFile
 * @param {boolean} crop  false: classify the full photo even if a fish was detected
 * @returns {Promise<{species: string, confidence: number}>}
 */
async function identifyFish(imageFile, crop = true) {
    if (USE_PLACEHOLDERS) {
        await delay(1200);
        return { species: 'Largemouth bass', confidence: 0.92 };
    }
    const form = new FormData();
    form.append('file', imageFile);
    const response = await fetch(`${API_BASE_URL}/predict?crop=${crop}`, { method: 'POST', body: form });
    if (!response.ok) throw new Error(`Identify failed: ${response.status}`);
    return response.json();
}

/**
 * Ask a question about fishing regulations (future: llm-rag chat).
 * @param {{message: string, species: string|null, history: Array<{role: string, text: string}>}} request
 * @returns {Promise<{answer: string, sources: Array<{state: string, title: string, section: string, link: string}>}>}
 *   The answer cites sources as [1], [2], ... matching the order of `sources`.
 */
async function sendChatMessage({ message, species, history }) {
    if (USE_PLACEHOLDERS) {
        await delay(1000);
        return placeholderAnswer(message, species);
    }
    const response = await fetch(`${API_BASE_URL}/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, species, history }),
    });
    if (!response.ok) throw new Error(`Chat failed: ${response.status}`);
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
