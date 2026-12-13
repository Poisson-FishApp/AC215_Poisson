// Signing in when it's optional: a "Sign in" button in the top bar that opens a small panel with
// Google's button. Signing in keeps the catch log in the angler's account, on any device; everything
// else works without it. The panel also says why, when a session has just ended.

import { useEffect, useId, useRef } from 'react';
import GoogleButton from './GoogleButton.jsx';

/**
 * @param {{clientId: string, open: boolean, onOpenChange: (open: boolean) => void, message?: string,
 *          checking?: boolean, onCredential: (credential: string) => void}} props
 */
export default function SignInMenu({ clientId, open, onOpenChange, message = '', checking = false, onCredential }) {
    const box = useRef(null);
    const panelId = useId();

    // Close on Escape, or a click outside
    useEffect(() => {
        if (!open) return undefined;
        const onKey = (e) => { if (e.key === 'Escape') onOpenChange(false); };
        const onClick = (e) => { if (box.current && !box.current.contains(e.target)) onOpenChange(false); };
        document.addEventListener('keydown', onKey);
        document.addEventListener('mousedown', onClick);
        return () => {
            document.removeEventListener('keydown', onKey);
            document.removeEventListener('mousedown', onClick);
        };
    }, [open, onOpenChange]);

    return (
        <div className="sign-in-menu" ref={box}>
            <button type="button" className="btn btn-secondary btn-small" aria-expanded={open} aria-controls={panelId}
                onClick={() => onOpenChange(!open)}>Sign in</button>
            {open && (
                <div className="sign-in-panel panel" id={panelId} role="dialog" aria-label="Sign in">
                    <h2>Sign in</h2>
                    <p>Keep your catch log in your account, on any device. Everything else works without signing in.</p>
                    {message && <p className="sign-in-message" role="alert">{message}</p>}
                    {checking
                        ? <p className="sign-in-status" role="status">Signing you in…</p>
                        : <GoogleButton clientId={clientId} onCredential={onCredential} width={260} />}
                    <p className="fine-print"><a href="/privacy.html">Privacy policy</a></p>
                </div>
            )}
        </div>
    );
}
