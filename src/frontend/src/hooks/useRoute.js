// Which view is open, kept in the page's address (#/explore, #/log, #/chat), so the browser's and the
// phone's Back button move between views instead of leaving the app, and a refresh stays on Explore or
// the log. A hash, not a path: the production server (http-server, serve.sh) only serves files, so
// /explore would be a 404 there, while #/explore is always index.html.

import { useCallback, useEffect, useState } from 'react';

export const ROUTES = ['start', 'chat', 'explore', 'log'];

/** "#/explore" -> "explore"; anything unknown is the start screen. */
export function routeFromHash(hash) {
    const name = (hash || '').replace(/^#\/?/, '').split(/[/?]/)[0];
    return ROUTES.includes(name) ? name : 'start';
}

export function hashFor(route) {
    return route === 'start' ? '#/' : `#/${route}`;
}

/**
 * [route, go]. go(route) adds a history entry (Back returns to where you were); go(route, {replace: true})
 * swaps the current one, for a view that can't be shown (a chat after a refresh).
 */
export default function useRoute() {
    const [route, setRoute] = useState(() => routeFromHash(window.location.hash));

    useEffect(() => {
        const onChange = () => setRoute(routeFromHash(window.location.hash));
        window.addEventListener('hashchange', onChange);
        window.addEventListener('popstate', onChange);
        return () => {
            window.removeEventListener('hashchange', onChange);
            window.removeEventListener('popstate', onChange);
        };
    }, []);

    const go = useCallback((next, { replace = false } = {}) => {
        if (routeFromHash(window.location.hash) !== next) {
            const url = `${window.location.pathname}${window.location.search}${hashFor(next)}`;
            if (replace) window.history.replaceState(null, '', url);
            else window.history.pushState(null, '', url);
        }
        setRoute(next);
    }, []);

    return [route, go];
}
