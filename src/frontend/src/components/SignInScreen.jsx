// The sign-in screen, when sign-in is on and nobody is signed in: Google's own "Sign in with Google"
// button (rendered by Google's script into the box below), and why the angler is here again if the
// last session ended.

import { useEffect, useRef, useState } from 'react';
import { loadGoogleSignIn } from '../hooks/useAuth.js';

export default function SignInScreen({ clientId, message, checking, onCredential }) {
    const button = useRef(null);
    const [failed, setFailed] = useState(false);

    useEffect(() => {
        let cancelled = false;
        loadGoogleSignIn().then((gis) => {
            if (cancelled || !button.current) return;
            gis.initialize({
                client_id: clientId,
                callback: (response) => onCredential(response.credential),
                ux_mode: 'popup',
            });
            gis.renderButton(button.current, { theme: 'outline', size: 'large', shape: 'pill',
                                               text: 'signin_with', width: 280 });
        }).catch(() => { if (!cancelled) setFailed(true); });
        return () => { cancelled = true; };
    }, [clientId, onCredential]);

    return (
        <main className="start">
            <section className="start-hero">
                <h1>What did you <em>catch</em>?</h1>
                <p className="eyebrow">Stay hooked on the rules of recreational fishing</p>
                <p className="start-lead">
                    Snap a photo of your fish. Poisson identifies the species and tells you the
                    regulations that apply where you caught it.
                </p>
            </section>

            <section className="start-card panel sign-in" aria-label="Sign in">
                <h2>Sign in to start</h2>
                {message && <p className="sign-in-message" role="alert">{message}</p>}
                {checking
                    ? <p className="sign-in-status" role="status">Signing you in…</p>
                    : <div className="sign-in-button" ref={button} data-testid="google-sign-in" />}
                {failed && (
                    <p className="sign-in-message" role="alert">
                        Google sign-in didn’t load. Check your connection, or turn off a blocker for
                        accounts.google.com, then reload the page.
                    </p>
                )}
                <p className="fine-print">
                    Poisson uses your Google account to let you in and to keep your catch log, which only
                    you can see. Your conversation stays in this browser tab.{' '}
                    <a href="/privacy.html">Privacy policy</a>
                </p>
            </section>
        </main>
    );
}
