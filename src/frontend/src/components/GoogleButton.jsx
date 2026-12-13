// Google's own "Sign in with Google" button, rendered by Google's script into a box. Calls
// onCredential with the ID token Google gives the page.

import { useEffect, useRef, useState } from 'react';
import { loadGoogleSignIn } from '../hooks/useAuth.js';

export default function GoogleButton({ clientId, onCredential, width = 280 }) {
    const box = useRef(null);
    const [failed, setFailed] = useState(false);

    useEffect(() => {
        let cancelled = false;
        loadGoogleSignIn().then((gis) => {
            if (cancelled || !box.current) return;
            gis.initialize({
                client_id: clientId,
                callback: (response) => onCredential(response.credential),
                ux_mode: 'popup',
            });
            gis.renderButton(box.current, { theme: 'outline', size: 'large', shape: 'pill',
                                            text: 'signin_with', width });
        }).catch(() => { if (!cancelled) setFailed(true); });
        return () => { cancelled = true; };
    }, [clientId, onCredential, width]);

    return (
        <>
            <div className="sign-in-button" ref={box} data-testid="google-sign-in" />
            {failed && (
                <p className="sign-in-message" role="alert">
                    Google sign-in didn’t load. Check your connection, or turn off a blocker for
                    accounts.google.com, then reload the page.
                </p>
            )}
        </>
    );
}
