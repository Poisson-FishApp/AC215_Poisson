// Small formatting helpers shared by the app and the API client.

/** Today's date on this device, YYYY-MM-DD (the server doesn't know the angler's time zone). */
export function localDate(d = new Date()) {
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** "2026-11-08" -> "Nov 8, 2026" */
export function formatDate(isoDate) {
    if (!isoDate) return '';
    return new Date(`${isoDate}T12:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

/** The name anglers use: the common name ("largemouth bass" -> "Largemouth bass"); the scientific
 * name only for species without one (some GBIF-added crayfish); the class key from the CNN ("mahi_mahi"). */
export function speciesName(guess) {
    if (!guess.common_name && guess.scientific_name) return guess.scientific_name;
    const common = (guess.common_name || guess.species || '').replace(/_/g, ' ');
    return common.charAt(0).toUpperCase() + common.slice(1);
}

/** A LocationContext's display name. */
export function placeLabel(context) {
    return jurisdictionLabel(context.label || (context.kind === 'none' ? 'Outside US waters' : context.jurisdiction) || '');
}

/** "Federal - Gulf" -> "Federal waters: Gulf" (the jurisdiction list's names) */
export function jurisdictionLabel(name) {
    return name.replace('Federal - ', 'Federal waters: ');
}

/** 0.917 -> "92%" */
export function percent(confidence) {
    return `${Math.round(confidence * 100)}%`;
}
