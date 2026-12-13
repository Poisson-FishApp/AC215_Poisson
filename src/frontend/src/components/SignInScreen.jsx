// The sign-in screen, when sign-in is required (SIGN_IN_REQUIRED) and nobody is signed in: Google's
// button, and why the angler is here again if the last session ended. When signing in is optional,
// the top bar's SignInMenu offers it instead.

import GoogleButton from './GoogleButton.jsx';

export default function SignInScreen({ clientId, message, checking, onCredential }) {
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
                    : <GoogleButton clientId={clientId} onCredential={onCredential} />}
                <p className="fine-print">
                    Poisson uses your Google account to let you in and to keep your catch log, which only
                    you can see. Your conversation stays in this browser tab.{' '}
                    <a href="/privacy.html">Privacy policy</a>
                </p>
            </section>
        </main>
    );
}
