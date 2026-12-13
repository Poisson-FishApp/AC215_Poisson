// The phone's own location, for photos that don't carry one.
//
// Phone browsers give web pages photos without GPS: a photo taken from the page (the camera button)
// never has it, and iOS Safari and Android Chrome usually strip it from library photos too. So for a
// photo taken just now (by its EXIF date, or because it came from a camera button), where the angler
// is now is where the fish was caught: once the angler has allowed location (the browser asks), the
// app uses the phone's location instead of asking. Older photos still ask, since the angler may have
// moved since. Browsers only share the location with https pages (and localhost).

import * as api from '../api.js';

export const FRESH_MINUTES = 30;        // a photo this recent was taken where the angler still is
export const MAX_ACCURACY_M = 2000;     // a fix less precise than this is confirmed, not used as is
const PREF_KEY = 'poisson-auto-location';

/** Can this page ask for the device's location? (https, and a browser with geolocation) */
export function canLocate() {
    return typeof window !== 'undefined' && Boolean(window.isSecureContext)
        && typeof navigator !== 'undefined' && 'geolocation' in navigator;
}

/** The device's position (a GeolocationPosition); rejects if it's refused or can't be found. */
export function devicePosition() {
    return new Promise((resolve, reject) => {
        navigator.geolocation.getCurrentPosition(resolve, reject,
            { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
    });
}

/** The same, resolving to null instead of failing: started early, while other work goes on. */
export function startDevicePosition() {
    return devicePosition().catch(() => null);
}

/** Has the angler turned off using their location automatically? (on by default) */
export function autoLocationOn() {
    try { return localStorage.getItem(PREF_KEY) !== 'off'; } catch { return true; }
}

export function setAutoLocation(on) {
    try {
        if (on) localStorage.removeItem(PREF_KEY);
        else localStorage.setItem(PREF_KEY, 'off');
    } catch { /* storage blocked: the choice lasts until the page closes */ }
}

/**
 * May the app use the location without asking? 'granted' (yes), 'prompt' or 'unknown' (the browser
 * will ask first), 'denied' (blocked, or no geolocation here), 'off' (the angler turned it off here).
 */
export async function locationAccess() {
    if (!canLocate()) return 'denied';
    if (!autoLocationOn()) return 'off';
    try {
        const status = await navigator.permissions.query({ name: 'geolocation' });
        return status.state;
    } catch {
        return 'unknown';   // no Permissions API (older Safari): the browser asks when it's used
    }
}

/** When the photo was taken (ms), from its EXIF date (local time), or null. */
export function photoTime(photoContext) {
    const exif = photoContext && photoContext.photo_taken_at;
    if (!exif) return null;
    const t = Date.parse(exif);
    return Number.isNaN(t) ? null : t;
}

/**
 * Was the photo taken in the last FRESH_MINUTES? By its EXIF date if it has one (a little in the
 * future allows for clock drift); without one, only a photo from a camera button counts (`camera`).
 * The file's own time isn't used: a photo picked from an iPhone's library is "modified" when picked.
 */
export function isFresh(photoContext = null, { camera = false, now = Date.now() } = {}) {
    const t = photoTime(photoContext);
    if (t == null) return camera;
    const age = now - t;
    return age > -5 * 60_000 && age <= FRESH_MINUTES * 60_000;
}

/**
 * Should the angler confirm a location from the phone before it's used? Yes outside US waters, when
 * another jurisdiction is within the fix's uncertainty (e.g. the state / federal line), or when the
 * fix is coarse (a laptop's Wi-Fi location).
 */
export function needsCheck(context) {
    if (!context || context.kind === 'none') return true;
    if ((context.alternatives || []).length > 0) return true;
    return context.accuracy_m != null && context.accuracy_m > MAX_ACCURACY_M;
}

/**
 * The phone's location as a LocationContext (POST /locate). `pending`: a position already being
 * found (startDevicePosition). Throws; an error from the phone's side has `geolocation: true`.
 */
export async function deviceContext(photoContext = null, pending = null) {
    let position;
    try {
        position = (pending && await pending) || await devicePosition();
    } catch (error) {
        error.geolocation = true;
        throw error;
    }
    return api.locate({
        latitude: position.coords.latitude,
        longitude: position.coords.longitude,
        accuracy_m: position.coords.accuracy,
        photo_taken_at: photoContext ? photoContext.photo_taken_at : null,
    });
}
