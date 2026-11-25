// Background animation follows the system's reduced-motion setting (Reduce motion on macOS/iOS,
// Animation effects off on Windows), including changes while the page is open. The CSS reads it
// from <html data-motion="on|off">.

import { useEffect } from 'react';

const QUERY = '(prefers-reduced-motion: reduce)';

export default function useMotion() {
    useEffect(() => {
        if (!window.matchMedia) return undefined;
        const media = window.matchMedia(QUERY);
        const apply = () => { document.documentElement.dataset.motion = media.matches ? 'off' : 'on'; };
        apply();
        media.addEventListener?.('change', apply);
        return () => media.removeEventListener?.('change', apply);
    }, []);
}
