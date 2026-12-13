// The app with sign-in on: the sign-in screen, Google's button, the API's check, the account in the
// top bar, signing out, and being sent back when the API refuses the token. Google's script and the
// API are mocked.
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App.jsx';
import * as api from './api.js';
import { fakeToken } from './test/tokens.js';

vi.mock('./api.js', () => ({
    detectFish: vi.fn(),
    identifyFish: vi.fn(),
    sendChatMessage: vi.fn(),
    sendFeedback: vi.fn(),
    getMe: vi.fn(),
    getLog: vi.fn(() => Promise.resolve({ entries: [] })),
    putLogEntry: vi.fn(() => Promise.resolve({})),
    patchLogEntry: vi.fn(() => Promise.resolve({})),
    deleteLogEntry: vi.fn(() => Promise.resolve({})),
    deleteLog: vi.fn(() => Promise.resolve({})),
    importLog: vi.fn(() => Promise.resolve({ imported: 0 })),
    setAuthToken: vi.fn(),
    onUnauthorized: vi.fn(),
    locatePhoto: vi.fn(),
    locate: vi.fn(),
    getJurisdictions: vi.fn(),
}));

const TOKEN = fakeToken({ sub: 'acct-123', email: 'angler@g.harvard.edu', name: 'An Angler', picture: 'https://example.com/a.png',
                          exp: Math.floor(Date.now() / 1000) + 3600 });

let gis;   // the fake Google Identity Services: renders a button that "signs in" with credential
function installGoogle(credential = TOKEN) {
    gis = {
        initialize: vi.fn((options) => { gis.options = options; }),
        renderButton: vi.fn((element) => {
            const button = document.createElement('button');
            button.textContent = 'Sign in with Google';
            button.onclick = () => gis.options.callback({ credential });
            element.appendChild(button);
        }),
        disableAutoSelect: vi.fn(),
    };
    window.google = { accounts: { id: gis } };
}

beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
    window.POISSON_GOOGLE_CLIENT_ID = 'client-123.apps.googleusercontent.com';
    window.POISSON_SIGN_IN_REQUIRED = true;   // most tests here: the wall; the optional ones turn it off
    Element.prototype.scrollTo = vi.fn();
    installGoogle();
    api.getMe.mockResolvedValue({ signed_in: true, email: 'angler@g.harvard.edu' });
});

afterEach(() => {
    delete window.POISSON_GOOGLE_CLIENT_ID;
    delete window.POISSON_SIGN_IN_REQUIRED;
    delete window.google;
});

async function signIn(user) {
    render(<App />);
    await user.click(await screen.findByRole('button', { name: 'Sign in with Google' }));
}

describe('sign-in on', () => {
    it('asks the angler to sign in first, with Google’s button for our client', async () => {
        render(<App />);
        expect(screen.getByRole('heading', { name: 'Sign in to start' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /upload a fish photo/i })).not.toBeInTheDocument();
        await screen.findByRole('button', { name: 'Sign in with Google' });
        expect(gis.initialize).toHaveBeenCalledWith(expect.objectContaining({ client_id: 'client-123.apps.googleusercontent.com' }));
        expect(screen.getByRole('link', { name: 'Privacy policy' })).toHaveAttribute('href', '/privacy.html');
    });

    it('checks the token with the API, then opens the app with the account in the top bar', async () => {
        const user = userEvent.setup();
        await signIn(user);
        await screen.findByRole('button', { name: /upload a fish photo/i });
        expect(api.getMe).toHaveBeenCalledTimes(1);
        expect(api.setAuthToken).toHaveBeenLastCalledWith(TOKEN);
        expect(screen.getByText('An Angler')).toHaveAttribute('title', 'angler@g.harvard.edu');
        expect(sessionStorage.getItem('poisson-id-token')).toBe(TOKEN);
    });

    it('stays signed in across a reload of the tab', async () => {
        sessionStorage.setItem('poisson-id-token', TOKEN);
        render(<App />);
        expect(screen.getByRole('button', { name: /upload a fish photo/i })).toBeInTheDocument();
        expect(api.setAuthToken).toHaveBeenCalledWith(TOKEN);
        await waitFor(() => expect(api.getLog).toHaveBeenCalled());   // the account's log loads too
    });

    it('turns away an account the API refuses', async () => {
        const user = userEvent.setup();
        api.getMe.mockRejectedValue(Object.assign(new Error('Sign-in failed: 403'), { status: 403 }));
        await signIn(user);
        expect(await screen.findByRole('alert')).toHaveTextContent(/isn’t allowed/);
        expect(screen.queryByRole('button', { name: /upload a fish photo/i })).not.toBeInTheDocument();
        expect(sessionStorage.getItem('poisson-id-token')).toBeNull();
    });

    it('rejects a credential that is already expired without asking the API', async () => {
        const user = userEvent.setup();
        installGoogle(fakeToken({ email: 'a@b.c', exp: 1 }));
        await signIn(user);
        expect(await screen.findByRole('alert')).toHaveTextContent(/didn’t work/);
        expect(api.getMe).not.toHaveBeenCalled();
    });

    it('signs out: back to the sign-in screen, token forgotten, no auto sign-in', async () => {
        const user = userEvent.setup();
        await signIn(user);
        await user.click(await screen.findByRole('button', { name: 'Sign out' }));
        expect(screen.getByRole('heading', { name: 'Sign in to start' })).toBeInTheDocument();
        expect(sessionStorage.getItem('poisson-id-token')).toBeNull();
        expect(api.setAuthToken).toHaveBeenLastCalledWith(null);
        expect(gis.disableAutoSelect).toHaveBeenCalled();
    });

    it('goes back to sign-in when the API refuses the token mid-session', async () => {
        const user = userEvent.setup();
        await signIn(user);
        await screen.findByRole('button', { name: /upload a fish photo/i });
        const refused = api.onUnauthorized.mock.calls.map((c) => c[0]).filter(Boolean).at(-1);
        act(() => refused(401, 'Please sign in again'));
        await waitFor(() => expect(screen.getByRole('heading', { name: 'Sign in to start' })).toBeInTheDocument());
        expect(screen.getByRole('alert')).toHaveTextContent(/expired/);
    });
});

describe('sign-in off', () => {
    it('opens straight to the app, with no account in the top bar', () => {
        delete window.POISSON_GOOGLE_CLIENT_ID;
        render(<App />);
        expect(screen.getByRole('button', { name: /upload a fish photo/i })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Sign out' })).not.toBeInTheDocument();
    });
});

describe('the catch log in your account', () => {
    const SAVED = { id: 's1', savedAt: '2026-11-08T10:00:00Z', species: 'Red drum', date: '2026-11-08', note: '',
                    placeLabel: 'Florida', jurisdiction: 'Florida' };

    it('shows the account’s catches, offers this browser’s, and can delete them all', async () => {
        const user = userEvent.setup();
        localStorage.setItem('poisson-catch-log-v1', JSON.stringify([{ id: 'l1', savedAt: '2026-10-01T10:00:00Z',
                                                                         species: 'Scup', date: '2026-10-01', note: '' }]));
        api.getLog.mockResolvedValue({ entries: [SAVED] });
        await signIn(user);
        await screen.findByRole('button', { name: /upload a fish photo/i });

        await user.click(screen.getByRole('button', { name: /my log/i }));
        expect(await screen.findByRole('heading', { name: 'Red drum' })).toBeInTheDocument();
        expect(screen.queryByRole('heading', { name: 'Scup' })).not.toBeInTheDocument();   // the browser's isn't mixed in
        expect(screen.getByText(/Kept in your account/)).toBeInTheDocument();

        expect(screen.getByText(/1 catch you logged before signing in/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Add to my account' }));
        expect(api.importLog).toHaveBeenCalledWith([expect.objectContaining({ id: 'l1', species: 'Scup' })]);

        await user.click(screen.getByRole('button', { name: 'Delete my whole log' }));
        await user.click(screen.getByRole('button', { name: 'Delete everything' }));
        expect(api.deleteLog).toHaveBeenCalled();
        localStorage.clear();
    });
});

describe('sign-in optional (the default)', () => {
    beforeEach(() => {
        window.POISSON_SIGN_IN_REQUIRED = false;
        window.history.replaceState(null, '', '/');   // start on the start screen, whatever the last test left
    });

    it('opens straight to the app, with Sign in in the top bar', async () => {
        const user = userEvent.setup();
        render(<App />);
        expect(screen.getByRole('button', { name: /upload a fish photo/i })).toBeInTheDocument();
        expect(screen.queryByRole('heading', { name: 'Sign in to start' })).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Sign in' }));
        const panel = screen.getByRole('dialog', { name: 'Sign in' });
        expect(within(panel).getByText(/Keep your catch log in your account/)).toBeInTheDocument();
        await within(panel).findByRole('button', { name: 'Sign in with Google' });
        await user.keyboard('{Escape}');
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('signs in from the panel: the account replaces the button, and the log moves to the account', async () => {
        const user = userEvent.setup();
        render(<App />);
        await user.click(screen.getByRole('button', { name: 'Sign in' }));
        await user.click(await screen.findByRole('button', { name: 'Sign in with Google' }));
        expect(await screen.findByRole('button', { name: 'Sign out' })).toBeInTheDocument();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        await waitFor(() => expect(api.getLog).toHaveBeenCalled());

        await user.click(screen.getByRole('button', { name: 'Sign out' }));
        expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();   // not reopened on signing out
        expect(screen.getByRole('button', { name: /upload a fish photo/i })).toBeInTheDocument();
    });

    it('the log offers signing in, and works without it', async () => {
        const user = userEvent.setup();
        render(<App />);
        await user.click(screen.getByRole('button', { name: /my log/i }));
        expect(screen.getByText(/Sign in to keep your log in your account/)).toBeInTheDocument();
        await user.click(within(screen.getByText(/Sign in to keep your log/).parentElement).getByRole('button', { name: 'Sign in' }));
        expect(screen.getByRole('dialog', { name: 'Sign in' })).toBeInTheDocument();
        expect(api.getLog).not.toHaveBeenCalled();   // the browser's log, until signed in
    });

    it('when a session ends, says why and carries on signed out', async () => {
        const user = userEvent.setup();
        render(<App />);
        await user.click(screen.getByRole('button', { name: 'Sign in' }));
        await user.click(await screen.findByRole('button', { name: 'Sign in with Google' }));
        await screen.findByRole('button', { name: 'Sign out' });
        await waitFor(() => expect(api.getLog).toHaveBeenCalled());
        const refused = api.onUnauthorized.mock.calls.map((c) => c[0]).filter(Boolean).at(-1);
        act(() => refused(401, 'Please sign in again'));
        expect(await screen.findByRole('dialog', { name: 'Sign in' })).toBeInTheDocument();
        expect(screen.getByRole('alert')).toHaveTextContent(/expired/);
        expect(screen.getByRole('button', { name: /upload a fish photo/i })).toBeInTheDocument();   // no wall
        await user.click(screen.getByRole('button', { name: 'Sign in' }));   // closing it
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
});
