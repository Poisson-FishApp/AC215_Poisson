// The catch log's storage helpers: saving and loading, the summary, the CSV, and the thumbnail fallback.
import { beforeEach, describe, expect, it } from 'vitest';
import {
    hasSpot, loadLog, makeThumbnail, newId, roundCoord, saveLog, spotFields, spotFrom, summarize, toCsv,
} from './catchLog.js';

const ENTRY = {
    id: 'a', date: '2026-11-08', species: 'Red drum', scientificName: 'Sciaenops ocellatus',
    placeLabel: 'Florida', jurisdiction: 'Florida', confidence: 0.917, corrected: false, note: '',
};

beforeEach(() => localStorage.clear());

describe('loadLog and saveLog', () => {
    it('starts empty and round-trips what was saved', () => {
        expect(loadLog()).toEqual([]);
        saveLog([ENTRY]);
        expect(loadLog()).toEqual([ENTRY]);
    });

    it('treats damaged storage as an empty log', () => {
        localStorage.setItem('poisson-catch-log-v1', '{not json');
        expect(loadLog()).toEqual([]);
        localStorage.setItem('poisson-catch-log-v1', '{"an": "object"}');
        expect(loadLog()).toEqual([]);
    });
});

describe('summarize', () => {
    it('counts catches and different species, whatever the case', () => {
        expect(summarize([])).toEqual({ catches: 0, species: 0 });
        expect(summarize([ENTRY, { ...ENTRY, id: 'b', species: 'red drum' }, { ...ENTRY, id: 'c', species: 'Scup' }]))
            .toEqual({ catches: 3, species: 2 });
    });
});

describe('toCsv', () => {
    it('has a header and one row per catch, oldest first', () => {
        const csv = toCsv([{ ...ENTRY, id: 'new', date: '2026-11-09' }, ENTRY]);
        const lines = csv.trim().split('\n');
        expect(lines[0]).toBe('date,species,scientific_name,where,jurisdiction,latitude,longitude,confidence,identified_by,note');
        expect(lines[1]).toBe('2026-11-08,Red drum,Sciaenops ocellatus,Florida,Florida,,,92%,Poisson,');
        expect(lines[2].startsWith('2026-11-09')).toBe(true);
    });

    it('quotes commas, quotes and line breaks, and defuses spreadsheet formulas', () => {
        const csv = toCsv([{ ...ENTRY, placeLabel: 'Federal waters (Gulf), off Florida', corrected: true,
                             confidence: null, note: 'said "huge"\nreleased' },
                           { ...ENTRY, note: '=HYPERLINK("x")' }]);
        expect(csv).toContain('"Federal waters (Gulf), off Florida"');
        expect(csv).toContain(',,you,"said ""huge""\nreleased"');
        expect(csv).toContain(`"'=HYPERLINK(""x"")"`);
    });
});

describe('spots', () => {
    it('writes a spot as numbers, a negative longitude included (not a "formula")', () => {
        const csv = toCsv([{ ...ENTRY, latitude: 27.9501, longitude: -82.4579, spotSource: 'pin' }]);
        expect(csv.split('\n')[1]).toContain(',Florida,27.9501,-82.4579,');
    });

    it('takes a place’s coordinates, rounded to ~10 m, with where they came from', () => {
        expect(spotFrom({ latitude: 27.950123, longitude: -82.457891, source: 'photo' }))
            .toEqual({ latitude: 27.9501, longitude: -82.4579, spotSource: 'photo' });
        expect(spotFrom({ latitude: 27.95, longitude: -82.46, source: 'device' }).spotSource).toBe('phone');
        expect(spotFrom({ latitude: 27.95, longitude: -82.46, source: 'device', pinned: true }).spotSource).toBe('pin');
        expect(spotFrom({ jurisdiction: 'Florida', source: 'manual' })).toBeNull();
        expect(spotFrom(null)).toBeNull();
    });

    it('turns a spot into an entry’s fields, or clears them', () => {
        expect(spotFields({ latitude: 1.000049, longitude: 2, spotSource: 'phone' }))
            .toEqual({ latitude: 1, longitude: 2, spotSource: 'phone' });
        expect(spotFields({ latitude: 1, longitude: 2 }).spotSource).toBe('pin');
        expect(spotFields(null)).toEqual({ latitude: null, longitude: null, spotSource: null });
        expect(hasSpot({ latitude: 0, longitude: 0 })).toBe(true);
        expect(hasSpot({ latitude: null, longitude: 3 })).toBe(false);
        expect(hasSpot(ENTRY)).toBe(false);
        expect(roundCoord(-82.45789)).toBe(-82.4579);
    });
});

describe('newId and makeThumbnail', () => {
    it('makes distinct ids', () => {
        const ids = new Set(Array.from({ length: 50 }, () => newId(1)));
        expect(ids.size).toBe(50);
    });

    it('gives no thumbnail where the browser can’t make one', async () => {
        expect(await makeThumbnail(null)).toBeNull();
        expect(await makeThumbnail(new File(['x'], 'a.jpg', { type: 'image/jpeg' }))).toBeNull();  // jsdom: no createImageBitmap
    });
});
