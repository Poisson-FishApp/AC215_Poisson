// The phone's location for photos without GPS: when a photo counts as just taken, when a location
// needs the angler's check, the permission states, the off switch, and the lookup itself.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '../api.js';
import {
    autoLocationOn, canLocate, deviceContext, isFresh, locationAccess, needsCheck, photoTime, setAutoLocation,
    startDevicePosition,
} from './deviceLocation.js';
import { allowLocation, blockLocation, clearLocation } from '../test/location.js';

vi.mock('../api.js', () => ({ locate: vi.fn() }));

const NOW = Date.parse('2026-12-13T15:00:00');
const taken = (iso) => ({ photo_taken_at: iso });   // what /locate/photo says of a photo with an EXIF date

beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
});
afterEach(clearLocation);

describe('isFresh', () => {
    it('counts a photo taken in the last half hour, by its EXIF date (local time)', () => {
        expect(isFresh(taken('2026-12-13T14:58:00'), { now: NOW })).toBe(true);
        expect(isFresh(taken('2026-12-13T14:31:00'), { now: NOW })).toBe(true);
        expect(isFresh(taken('2026-12-13T14:29:00'), { now: NOW })).toBe(false);
        // An old photo from the library stays old even if it came through a camera button somehow
        expect(isFresh(taken('2026-12-01T09:00:00'), { camera: true, now: NOW })).toBe(false);
        // A clock a little ahead is fine; far in the future isn't
        expect(isFresh(taken('2026-12-13T15:03:00'), { now: NOW })).toBe(true);
        expect(isFresh(taken('2026-12-13T16:00:00'), { now: NOW })).toBe(false);
    });

    it('without an EXIF date, counts only a photo from a camera button', () => {
        expect(isFresh({ photo_taken_at: null }, { camera: true, now: NOW })).toBe(true);
        expect(isFresh(null, { camera: true, now: NOW })).toBe(true);
        expect(isFresh({ photo_taken_at: null }, { now: NOW })).toBe(false);
        expect(isFresh(taken('not a date'), { now: NOW })).toBe(false);
        expect(photoTime(taken('2026-12-13T14:58:00'))).toBe(NOW - 2 * 60_000);
        expect(photoTime(null)).toBeNull();
    });
});

describe('needsCheck', () => {
    it('asks the angler outside US waters, near a boundary, or for a coarse fix', () => {
        const florida = { found: true, jurisdiction: 'Florida', kind: 'state', alternatives: [], accuracy_m: 15 };
        expect(needsCheck(florida)).toBe(false);
        expect(needsCheck({ ...florida, accuracy_m: null })).toBe(false);
        expect(needsCheck({ ...florida, alternatives: ['Federal - Gulf'] })).toBe(true);
        expect(needsCheck({ ...florida, accuracy_m: 5000 })).toBe(true);
        expect(needsCheck({ ...florida, kind: 'none' })).toBe(true);
        expect(needsCheck(null)).toBe(true);
    });
});

describe('locationAccess', () => {
    it('is denied without https or geolocation', async () => {
        expect(canLocate()).toBe(false);
        expect(await locationAccess()).toBe('denied');
    });

    it('reports the browser permission', async () => {
        allowLocation('granted');
        expect(await locationAccess()).toBe('granted');
        allowLocation('prompt');
        expect(await locationAccess()).toBe('prompt');
    });

    it('is unknown when the browser has no Permissions API', async () => {
        allowLocation('granted');
        delete navigator.permissions;
        expect(await locationAccess()).toBe('unknown');
    });

    it('is off once the angler turns it off, until they turn it on again', async () => {
        allowLocation('granted');
        expect(autoLocationOn()).toBe(true);
        setAutoLocation(false);
        expect(autoLocationOn()).toBe(false);
        expect(await locationAccess()).toBe('off');
        setAutoLocation(true);
        expect(await locationAccess()).toBe('granted');
    });
});

describe('deviceContext', () => {
    it('sends the position, and the photo date, to /locate', async () => {
        allowLocation('granted', { latitude: 27.95, longitude: -82.46, accuracy: 12 });
        api.locate.mockResolvedValue({ found: true, jurisdiction: 'Florida' });
        expect(await deviceContext({ photo_taken_at: '2026-12-13T14:55:00' })).toEqual({ found: true, jurisdiction: 'Florida' });
        expect(api.locate).toHaveBeenCalledWith({ latitude: 27.95, longitude: -82.46, accuracy_m: 12,
                                                  photo_taken_at: '2026-12-13T14:55:00' });
    });

    it('uses a position already being found, and finds it again if that one failed', async () => {
        allowLocation('granted');
        api.locate.mockResolvedValue({ found: true });
        const early = startDevicePosition();
        await deviceContext(null, early);
        expect(navigator.geolocation.getCurrentPosition).toHaveBeenCalledTimes(1);

        blockLocation();
        await expect(deviceContext(null, startDevicePosition())).rejects.toMatchObject({ geolocation: true });
        expect(api.locate).toHaveBeenCalledTimes(1);
    });
});
