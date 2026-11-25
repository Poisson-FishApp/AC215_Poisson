import { describe, expect, it } from 'vitest';
import { jurisdictionLabel, localDate, percent, placeLabel, speciesName } from './format.js';

describe('speciesName', () => {
    it('capitalizes the common name', () => {
        expect(speciesName({ common_name: 'largemouth bass', scientific_name: 'Micropterus salmoides' }))
            .toBe('Largemouth bass');
    });
    it('falls back to the scientific name when there is no common name', () => {
        expect(speciesName({ common_name: '', scientific_name: 'Faxonius rusticus' })).toBe('Faxonius rusticus');
    });
    it('turns a CNN class key into words', () => {
        expect(speciesName({ species: 'mahi_mahi' })).toBe('Mahi mahi');
    });
});

describe('location labels', () => {
    it('prefers the label, then outside US waters, then the jurisdiction', () => {
        expect(placeLabel({ label: 'Florida (Gulf)', jurisdiction: 'Florida' })).toBe('Florida (Gulf)');
        expect(placeLabel({ kind: 'none', jurisdiction: 'none' })).toBe('Outside US waters');
        expect(placeLabel({ kind: 'state', jurisdiction: 'Maine' })).toBe('Maine');
    });
    it('names federal waters', () => {
        expect(jurisdictionLabel('Federal - Gulf')).toBe('Federal waters: Gulf');
    });
});

describe('numbers and dates', () => {
    it('rounds a confidence to a percentage', () => {
        expect(percent(0.917)).toBe('92%');
    });
    it('formats the local date as YYYY-MM-DD', () => {
        expect(localDate(new Date(2026, 0, 5))).toBe('2026-01-05');
    });
});
