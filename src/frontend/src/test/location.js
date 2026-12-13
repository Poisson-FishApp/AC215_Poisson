// Test stand-ins for the browser's location: an https page with geolocation and a permission state.
import { vi } from 'vitest';

const FLORIDA_COAST = { latitude: 27.95, longitude: -82.46, accuracy: 20 };

function define(target, name, value) {
    Object.defineProperty(target, name, { value, configurable: true, writable: true });
}

/** Location available, with this permission state; getCurrentPosition answers with `coords`. */
export function allowLocation(state = 'granted', coords = FLORIDA_COAST) {
    define(window, 'isSecureContext', true);
    define(navigator, 'geolocation', { getCurrentPosition: vi.fn((ok) => ok({ coords })) });
    define(navigator, 'permissions', { query: vi.fn().mockResolvedValue({ state }) });
}

/** Location available, but the angler refuses it. */
export function blockLocation() {
    define(window, 'isSecureContext', true);
    define(navigator, 'geolocation', {
        getCurrentPosition: vi.fn((ok, fail) => fail(Object.assign(new Error('User denied Geolocation'), { code: 1 }))),
    });
    define(navigator, 'permissions', { query: vi.fn().mockResolvedValue({ state: 'denied' }) });
}

/** Back to the test browser's own: no https, no geolocation. */
export function clearLocation() {
    delete navigator.geolocation;
    delete navigator.permissions;
    define(window, 'isSecureContext', false);
}
