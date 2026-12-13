// Which view is open, kept in the page's address (#/explore, #/log, #/chat), so the browser's and the
// phone's Back button move between views instead of leaving the app, and a refresh stays on Explore or
// the log. A view can have a sub-view after it (#/log/map: the log as a map), with its own history entry. A hash, not a path: the production server (http-server, serve.sh) only serves files, so
// /explore would be a 404 there, while #/explore is always index.html.

import { useCallback, useEffect, useState } from 'react';

export const ROUTES = ['start', 'chat', 'explore', 'log'];

/** "#/explore" -> "explore"; anything unknown is the start screen. */
export function routeFromHash(hash) {
    const name = (hash || '').replace(/^#\/?/, '').split(/[/?]/)[0];
    return ROUTES.includes(name) ? name : 'start';
}

/** "#/log/map" -> "map"; '' when there's no sub-view. */
export function subFromHash(hash) {
    const parts = (hash || '').replace(/^#\/?/, '').split('?')[0].split('/');
    return parts[1] || '';
}

export function hashFor(route, sub = '') {
    if (route === 'start') return '#/';
    return sub ? `#/${route}/${sub}` : `#/${route}`;
}

/**
 * [route, go, sub]. go(route) adds a history entry (Back returns to where you were); go(route, {replace: true})
 * swaps the current one, for a view that can't be shown (a chat after a refresh); go(route, {sub}) opens
 * a sub-view of it (go('log', {sub: 'map'})).
 */
export default function useRoute() {
    const [route, setRoute] = useState(() => routeFromHash(window.location.hash));
    const [sub, setSub] = useState(() => subFromHash(window.location.hash));

    useEffect(() => {
        const onChange = () => {
            setRoute(routeFromHash(window.location.hash));
            setSub(subFromHash(window.location.hash));
        };
        window.addEventListener('hashchange', onChange);
        window.addEventListener('popstate', onChange);
        return () => {
            window.removeEventListener('hashchange', onChange);
            window.removeEventListener('popstate', onChange);
        };
    }, []);

    const go = useCallback((next, { replace = false, sub: nextSub = '' } = {}) => {
        const { hash } = window.location;
        if (routeFromHash(hash) !== next || subFromHash(hash) !== nextSub) {
            const url = `${window.location.pathname}${window.location.search}${hashFor(next, nextSub)}`;
            if (replace) window.history.replaceState(null, '', url);
            else window.history.pushState(null, '', url);
        }
        setRoute(next);
        setSub(nextSub);
    }, []);

    return [route, go, sub];
}
