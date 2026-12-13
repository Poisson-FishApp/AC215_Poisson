// Sign-in with Google (Google Identity Services). On when config.js sets POISSON_GOOGLE_CLIENT_ID
// (serve.sh writes it on Cloud Run from GOOGLE_CLIENT_ID); off otherwise, as in docker compose and
// the tests, and then the app works as before.
//
// Google gives the page an ID token: a signed JWT naming the angler, valid for an hour. It's the
// whole session: kept in sessionStorage (this tab only), sent with every API call (src/api.js) and
// checked by api-service (api/user_auth.py). Nothing about the angler is stored on a server.
// When it expires, or the API refuses it, the angler is asked to sign in again.

import { useCallback, useEffect, useState } from 'react';
import * as api from '../api.js';

const STORAGE_KEY = 'poisson-id-token';
const GIS_SRC = 'https://accounts.google.com/gsi/client';

/** The Google OAuth client ID, or '' when sign-in is off. */
export function clientId() {
    return (typeof window !== 'undefined' && window.POISSON_GOOGLE_CLIENT_ID) || '';
}

/** Must the angler sign in before using the app? (config.js: SIGN_IN_REQUIRED). Else it's optional. */
export function signInRequired() {
    const value = typeof window !== 'undefined' && window.POISSON_SIGN_IN_REQUIRED;
    return value === true || value === 'true';
}

/** A JWT's claims (not verified: the API does that), or null. */
export function decodeToken(token) {
    try {
        const part = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
        const bytes = Uint8Array.from(atob(part.padEnd(part.length + ((4 - (part.length % 4)) % 4), '=')),
            (c) => c.charCodeAt(0));
        return JSON.parse(new TextDecoder().decode(bytes));
    } catch {
        return null;
    }
}

/** The user in a token that is still good for at least a minute, else null. */
export function userFromToken(token, now = Date.now()) {
    const claims = token && decodeToken(token);
    if (!claims || !claims.exp || claims.exp * 1000 - now < 60_000) return null;
    // id: Google's stable account ID (the API keys the angler's catch log by the same one)
    return { id: claims.sub || null, email: claims.email, name: claims.name || claims.email,
             picture: claims.picture || null, expiresAt: claims.exp * 1000 };
}

function stored() {
    try { return sessionStorage.getItem(STORAGE_KEY); } catch { return null; }
}

function store(token) {
    try {
        if (token) sessionStorage.setItem(STORAGE_KEY, token);
        else sessionStorage.removeItem(STORAGE_KEY);
    } catch { /* private mode: the session lasts until the page closes */ }
}

let gisLoading = null;
/** Load Google's sign-in script once; resolves to window.google.accounts.id. */
export function loadGoogleSignIn() {
    if (window.google?.accounts?.id) return Promise.resolve(window.google.accounts.id);
    if (!gisLoading) {
        gisLoading = new Promise((resolve, reject) => {
            const script = document.createElement('script');
            script.src = GIS_SRC;
            script.async = true;
            script.onload = () => resolve(window.google.accounts.id);
            script.onerror = () => { gisLoading = null; reject(new Error('Could not load Google sign-in')); };
            document.head.appendChild(script);
        });
    }
    return gisLoading;
}

function initialState() {
    if (!clientId()) return { status: 'off', user: null, token: null };
    const token = stored();
    const user = userFromToken(token);
    if (user) return { status: 'signedIn', user, token };
    store(null);
    return { status: 'signedOut', user: null, token: null };
}

/**
 * {status: 'off' | 'signedOut' | 'checking' | 'signedIn', user, message, clientId, signIn, signOut}
 * signIn(credential): the ID token Google's button returned; checked with the API before use.
 */
export default function useAuth() {
    const [state, setState] = useState(() => ({ ...initialState(), message: '' }));

    // The token on every API call, from the first render on
    api.setAuthToken(state.token);

    const signOut = useCallback((message = '') => {
        store(null);
        api.setAuthToken(null);
        try { window.google?.accounts?.id?.disableAutoSelect(); } catch { /* script not loaded */ }
        setState((s) => (s.status === 'off' ? s : { status: 'signedOut', user: null, token: null, message }));
    }, []);

    const signIn = useCallback(async (credential) => {
        const user = userFromToken(credential);
        if (!user) {
            setState({ status: 'signedOut', user: null, token: null, message: 'That sign-in didn’t work. Please try again.' });
            return;
        }
        setState({ status: 'checking', user: null, token: credential, message: '' });
        api.setAuthToken(credential);
        try {
            await api.getMe();   // does the API accept this account?
        } catch (error) {
            api.setAuthToken(null);
            setState({
                status: 'signedOut', user: null, token: null,
                message: error.status === 403
                    ? 'This Google account isn’t allowed to use Poisson. Try another account.'
                    : 'Couldn’t reach Poisson to sign you in. Please try again.',
            });
            return;
        }
        store(credential);
        setState({ status: 'signedIn', user, token: credential, message: '' });
    }, []);

    // The API refused the token (expired, revoked, or the account isn't allowed): sign in again
    useEffect(() => {
        api.onUnauthorized((status) => signOut(status === 403
            ? 'This Google account isn’t allowed to use Poisson.'
            : 'Your sign-in expired. Please sign in again.'));
        return () => api.onUnauthorized(null);
    }, [signOut]);

    // Sign out when the token expires, rather than on the next call that fails
    useEffect(() => {
        if (state.status !== 'signedIn' || !state.user) return undefined;
        const timer = setTimeout(() => signOut('Your sign-in expired. Please sign in again.'),
            Math.max(0, state.user.expiresAt - Date.now() - 30_000));
        return () => clearTimeout(timer);
    }, [state.status, state.user, signOut]);

    // The reason shown after a session ended, once the angler has seen it
    const clearMessage = useCallback(() => setState((s) => (s.message ? { ...s, message: '' } : s)), []);

    return { ...state, clientId: clientId(), required: signInRequired(), signIn, signOut, clearMessage };
}
