import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import Scene from './components/Scene.jsx';
import Logo from './components/Logo.jsx';
import StartScreen from './components/StartScreen.jsx';
import SignInScreen from './components/SignInScreen.jsx';
import SignInMenu from './components/SignInMenu.jsx';
import CatchPanel from './components/CatchPanel.jsx';
import ChatPanel from './components/ChatPanel.jsx';
import LogScreen from './components/LogScreen.jsx';
import Tabs from './components/Tabs.jsx';
import { BackIcon } from './components/Icons.jsx';
import useAuth from './hooks/useAuth.js';
import useCatchLog from './hooks/useCatchLog.js';
import useConversation from './hooks/useConversation.js';
import useMotion from './hooks/useMotion.js';
import useRoute from './hooks/useRoute.js';

// Explore brings the map library (Leaflet, ~150 KB): loaded only when someone opens it
const ExploreScreen = lazy(() => import('./components/ExploreScreen.jsx'));

// The views, each with its own address (hooks/useRoute.js): the start screen (#/), the photo and chat
// flow (#/chat), Explore (#/explore) and the catch log (#/log, and #/log/map as a map). The tabs (components/Tabs.jsx) switch
// between the three sections: Identify (the start screen, or the chat in progress), Explore and My log.
// Back goes to the previous view, e.g. from a chat about a species back to the map it was picked on.
// Sign-in (hooks/useAuth.js) is optional, from the top bar; with SIGN_IN_REQUIRED the sign-in screen
// comes first and replaces every view.

const EXPLORE_KEY = 'poisson-explore-v1';   // the place last picked on the map, for this tab

function loadExploreMemory() {
    try {
        return JSON.parse(sessionStorage.getItem(EXPLORE_KEY)) || null;
    } catch {
        return null;
    }
}

export default function App() {
    const auth = useAuth();
    const convo = useConversation();
    // Signed in: the log is kept in the angler's account (the API); otherwise in this browser
    const log = useCatchLog(auth.status === 'signedIn' ? auth.user : null);
    const [route, go, sub] = useRoute();
    const [exploreMemory, setExploreMemory] = useState(loadExploreMemory);
    // A catch on its way to the log form ("Something else…"): its photo and place, the name to fill in
    const [logDraft, setLogDraft] = useState(null);
    useMotion();

    // Sign-in on and nobody signed in: required, the sign-in screen replaces every view; optional (the
    // default), the app works as usual and the top bar offers it
    const signedOut = auth.status === 'signedOut' || auth.status === 'checking';
    const walled = auth.required && signedOut;
    const offerSignIn = !auth.required && signedOut;
    const [signInOpen, setSignInOpen] = useState(false);
    if (auth.status === 'signedIn' && signInOpen) setSignInOpen(false);   // signed in: the panel's done
    // Opened by the angler, or because a session just ended (the panel says why)
    const signInMenuOpen = offerSignIn && (signInOpen || Boolean(auth.message));
    const openSignIn = (open) => {
        setSignInOpen(open);
        if (!open) auth.clearMessage();
    };
    const inChat = !walled && route === 'chat' && convo.screen === 'chat';
    const tall = !walled && (route === 'explore' || route === 'log' || inChat);   // a shallower sky, so the panels get the room

    // A chat can't be shown again after a refresh (it lived in this page): go to the start screen instead
    useEffect(() => {
        if (route === 'chat' && convo.screen !== 'chat') go('start', { replace: true });
    }, [route, convo.screen, go]);

    const rememberExplore = useCallback((memory) => {
        setExploreMemory(memory);
        try {
            sessionStorage.setItem(EXPLORE_KEY, JSON.stringify(memory));
        } catch {
            // storage blocked: remembered until the page closes
        }
    }, []);

    const goHome = () => {
        convo.goHome();
        go('start');
    };

    // Signing out starts over, so the next person doesn't see this conversation
    const signOut = () => {
        goHome();
        auth.signOut();
    };

    const startWithPhoto = (file, how) => {
        convo.startWithPhoto(file, how);
        go('chat');
    };

    const startChat = () => {
        convo.startChat();
        go('chat');
    };

    // The log's "Identify a fish": straight to a chat that's ready for a photo
    const identifyFromLog = () => {
        convo.startChat({ photoFirst: true });
        go('chat');
    };

    // Explore and the log ask about a species in the chat, at the place they show
    const askAbout = (question, place, fish) => {
        convo.startChatAbout(question, place, fish);
        go('chat');
    };

    // Identify goes back to the chat in progress, if there is one
    const tab = route === 'explore' || route === 'log' ? route : 'identify';
    const selectTab = (id) => {
        if (id === 'identify') go(convo.screen === 'chat' ? 'chat' : 'start');
        else go(id);
    };

    const info = convo.catchInfo;
    const fromLog = Boolean(info.logId && log.entries.some((e) => e.id === info.logId));
    const canLog = Boolean(info.species) && !info.identifying && !fromLog;
    /**
     * Log a catch of this conversation, as identified, or as the species the angler picked from the
     * guesses (then it's theirs: no match score, and no regulation keys of the classifier's).
     */
    const logFish = (key, name = null) => {
        const fish = convo.catches.find((c) => c.key === key);
        if (!fish) return undefined;
        const picked = name && name !== fish.species ? (fish.guesses || []).find((g) => g.name === name) || { name } : null;
        return log.add({
            catchKey: key,
            species: picked ? picked.name : fish.species,
            scientificName: picked ? picked.scientificName || null : fish.scientificName,
            confidence: picked ? null : fish.confidence,
            corrected: picked ? true : fish.corrected,
            ragKeys: picked ? [] : fish.ragKeys,
            place: info.place,
            photo: fish.croppedPhoto || fish.photo,
        });
    };
    const logCatch = () => logFish(convo.activeKey);
    const logging = {
        isLogged: (key) => log.isLogged(key) || (fromLog && key === convo.activeKey),
        log: logFish,
        // Name it yourself: the log form, with the photo and place already in
        logOther: (key) => {
            const fish = convo.catches.find((c) => c.key === key);
            if (!fish) return;
            setLogDraft({ catchKey: key, photo: fish.croppedPhoto || fish.photo, place: info.place,
                          suggestions: (fish.guesses || []).map((g) => g.name) });
            go('log');
        },
        view: () => go('log'),
    };

    return (
        <div className={`page ${tall ? 'page-chat' : 'page-start'}`}>
            <Scene start={!tall} />
            <div className={`app ${tall ? 'app-chat' : 'app-start'}`}>
                <header className="topbar">
                    <Logo onClick={tall ? goHome : undefined} />
                    {!walled && <Tabs active={tab} onSelect={selectTab} logCount={log.entries.length} />}
                    <div className="topbar-actions">
                        {inChat && (
                            <button type="button" className="btn btn-secondary btn-small topbar-back" onClick={goHome}>
                                <BackIcon /> <span>Start over</span>
                            </button>
                        )}
                        {offerSignIn && (
                            <SignInMenu clientId={auth.clientId} open={signInMenuOpen} onOpenChange={openSignIn}
                                message={auth.message} checking={auth.status === 'checking'} onCredential={auth.signIn} />
                        )}
                        {auth.status === 'signedIn' && (
                            <div className="account">
                                {auth.user.picture
                                    ? <img className="account-avatar" src={auth.user.picture} alt="" referrerPolicy="no-referrer" />
                                    : <span className="account-avatar account-initial" aria-hidden="true">
                                        {(auth.user.name || '?').charAt(0).toUpperCase()}
                                    </span>}
                                <span className="account-name" title={auth.user.email}>{auth.user.name}</span>
                                <button type="button" className="btn btn-secondary btn-small" onClick={signOut}>
                                    Sign out
                                </button>
                            </div>
                        )}
                    </div>
                </header>

                {walled ? (
                    <SignInScreen clientId={auth.clientId} message={auth.message}
                        checking={auth.status === 'checking'} onCredential={auth.signIn} />
                ) : route === 'explore' ? (
                    <Suspense fallback={<main className="explore" aria-busy="true" />}>
                        <ExploreScreen onAsk={askAbout} memory={exploreMemory} onRemember={rememberExplore} />
                    </Suspense>
                ) : route === 'log' ? (
                    <LogScreen log={log} onAsk={askAbout} onIdentify={identifyFromLog}
                        view={sub === 'map' ? 'map' : 'list'}
                        onView={(next) => go('log', { sub: next === 'map' ? 'map' : '' })}
                        draft={logDraft} onDraftDone={() => setLogDraft(null)}
                        onSignIn={offerSignIn ? () => openSignIn(true) : undefined} />
                ) : inChat ? (
                    <main className="workspace">
                        <CatchPanel info={info} catches={convo.catches} activeKey={convo.activeKey}
                            busy={convo.busy} onChangeLocation={() => convo.changeLocation()}
                            onPhoto={convo.addPhoto} onSelect={convo.selectCatch} onFeedback={convo.correctSpecies}
                            onLog={canLog ? logCatch : undefined} onViewLog={() => go('log')}
                            logged={fromLog || log.isLogged(convo.activeKey)} />
                        <ChatPanel convo={convo} logging={logging} />
                    </main>
                ) : (
                    <StartScreen onPhoto={startWithPhoto} onChat={startChat} />
                )}
            </div>
        </div>
    );
}
