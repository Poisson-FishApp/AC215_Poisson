// The app with sign-in on: the sign-in screen, Google's button, the API's check, the account in the
// top bar, signing out, and being sent back when the API refuses the token. Google's script and the
// API are mocked.
import { act, render, screen, waitFor } from '@testing-library/react';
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
    setAuthToken: vi.fn(),
    onUnauthorized: vi.fn(),
    locatePhoto: vi.fn(),
    locate: vi.fn(),
    getJurisdictions: vi.fn(),
}));

const TOKEN = fakeToken({ email: 'angler@g.harvard.edu', name: 'An Angler', picture: 'https://example.com/a.png',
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
    Element.prototype.scrollTo = vi.fn();
    installGoogle();
    api.getMe.mockResolvedValue({ signed_in: true, email: 'angler@g.harvard.edu' });
});

afterEach(() => {
    delete window.POISSON_GOOGLE_CLIENT_ID;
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

    it('stays signed in across a reload of the tab', () => {
        sessionStorage.setItem('poisson-id-token', TOKEN);
        render(<App />);
        expect(screen.getByRole('button', { name: /upload a fish photo/i })).toBeInTheDocument();
        expect(api.setAuthToken).toHaveBeenCalledWith(TOKEN);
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
