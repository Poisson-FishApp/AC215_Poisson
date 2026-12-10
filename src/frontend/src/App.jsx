import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import Scene from './components/Scene.jsx';
import Logo from './components/Logo.jsx';
import StartScreen from './components/StartScreen.jsx';
import CatchPanel from './components/CatchPanel.jsx';
import ChatPanel from './components/ChatPanel.jsx';
import LogScreen from './components/LogScreen.jsx';
import { BackIcon } from './components/Icons.jsx';
import useCatchLog from './hooks/useCatchLog.js';
import useConversation from './hooks/useConversation.js';
import useMotion from './hooks/useMotion.js';
import useRoute from './hooks/useRoute.js';

// Explore brings the map library (Leaflet, ~150 KB): loaded only when someone opens it
const ExploreScreen = lazy(() => import('./components/ExploreScreen.jsx'));

// The views, each with its own address (hooks/useRoute.js): the start screen (#/), the photo and chat
// flow (#/chat), Explore (#/explore) and the catch log (#/log). The start screen is the hub: Explore
// and My log are reached from under its card. Back goes to the previous view, e.g. from a chat about
// a species back to the map it was picked on.

const EXPLORE_KEY = 'poisson-explore-v1';   // the place last picked on the map, for this tab

function loadExploreMemory() {
    try {
        return JSON.parse(sessionStorage.getItem(EXPLORE_KEY)) || null;
    } catch {
        return null;
    }
}

const ORIGIN_LABEL = { explore: 'Map', log: 'Log' };

export default function App() {
    const convo = useConversation();
    const log = useCatchLog();
    const [route, go] = useRoute();
    const [origin, setOrigin] = useState(null);   // where the chat was opened from: 'explore' | 'log' | null
    const [exploreMemory, setExploreMemory] = useState(loadExploreMemory);
    useMotion();

    const inChat = route === 'chat' && convo.screen === 'chat';
    const tall = route === 'explore' || route === 'log' || inChat;   // a shallower sky, so the panels get the room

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

    const openChat = (from) => {
        setOrigin(from);
        go('chat');
    };

    const startWithPhoto = (file) => {
        convo.startWithPhoto(file);
        openChat(null);
    };

    const startChat = () => {
        convo.startChat();
        openChat(null);
    };

    // Explore and the log ask about a species in the chat, at the place they show
    const askAbout = (from) => (question, place, fish) => {
        convo.startChatAbout(question, place, fish);
        openChat(from);
    };

    const info = convo.catchInfo;
    const fromLog = Boolean(info.logId && log.entries.some((e) => e.id === info.logId));
    const canLog = Boolean(info.species) && !info.identifying && !fromLog;
    const logCatch = () => log.add({
        catchKey: convo.activeKey,
        species: info.species,
        scientificName: info.scientificName,
        confidence: info.confidence,
        corrected: info.corrected,
        ragKeys: info.ragKeys,
        place: info.place,
        photo: info.croppedPhoto || info.photo,
    });

    return (
        <div className={`page ${tall ? 'page-chat' : 'page-start'}`}>
            <Scene start={!tall} />
            <div className={`app ${tall ? 'app-chat' : 'app-start'}`}>
                <header className="topbar">
                    <Logo onClick={tall ? goHome : undefined} />
                    <div className="topbar-actions">
                        {inChat && origin && (
                            // Back where the chat was opened from (the history entry before it)
                            <button type="button" className="btn btn-secondary btn-small topbar-back topbar-origin"
                                onClick={() => window.history.back()}>
                                <BackIcon /> <span>{ORIGIN_LABEL[origin]}</span>
                            </button>
                        )}
                        {inChat && (
                            <button type="button" className="btn btn-secondary btn-small topbar-back" onClick={goHome}>
                                <BackIcon /> <span>Start over</span>
                            </button>
                        )}
                        {(route === 'explore' || route === 'log') && (
                            <button type="button" className="btn btn-secondary btn-small topbar-back" onClick={() => go('start')}>
                                <BackIcon /> <span>Home</span>
                            </button>
                        )}
                    </div>
                </header>

                {route === 'explore' ? (
                    <Suspense fallback={<main className="explore" aria-busy="true" />}>
                        <ExploreScreen onAsk={askAbout('explore')} memory={exploreMemory} onRemember={rememberExplore} />
                    </Suspense>
                ) : route === 'log' ? (
                    <LogScreen log={log} onAsk={askAbout('log')} onIdentify={goHome} />
                ) : inChat ? (
                    <main className="workspace">
                        <CatchPanel info={info} catches={convo.catches} activeKey={convo.activeKey}
                            busy={convo.busy} onChangeLocation={() => convo.changeLocation()}
                            onPhoto={convo.addPhoto} onSelect={convo.selectCatch} onFeedback={convo.correctSpecies}
                            onLog={canLog ? logCatch : undefined} onViewLog={() => go('log')}
                            logged={fromLog || log.isLogged(convo.activeKey)} />
                        <ChatPanel convo={convo} />
                    </main>
                ) : (
                    <StartScreen onPhoto={startWithPhoto} onChat={startChat}
                        onExplore={() => go('explore')} onLog={() => go('log')} logCount={log.entries.length} />
                )}
            </div>
        </div>
    );
}
