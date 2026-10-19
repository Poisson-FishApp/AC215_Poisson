// api.js
//
// All calls to the backend go through these two functions. For now they return
// placeholder responses after a short delay, so the UI can be clicked through
// without the CNN or RAG services.
//
// To connect the real services later, set USE_PLACEHOLDERS = false and point
// API_BASE_URL at the API service. The response shapes below are what main.js
// expects, so the backend should return the same fields.

const USE_PLACEHOLDERS = true;
const API_BASE_URL = 'http://localhost:9000';  // future API service (not built yet)

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Identify the fish in a photo (future: CNN species classifier).
 * @param {File} imageFile
 * @returns {Promise<{species: string, confidence: number}>}
 */
async function identifyFish(imageFile) {
    if (USE_PLACEHOLDERS) {
        await delay(1200);
        return { species: 'Largemouth bass', confidence: 0.92 };
    }
    const form = new FormData();
    form.append('file', imageFile);
    const response = await fetch(`${API_BASE_URL}/predict`, { method: 'POST', body: form });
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
