import { lazy, Suspense, useState } from 'react';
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

// Explore brings the map library (Leaflet, ~150 KB): loaded only when someone opens it
const ExploreScreen = lazy(() => import('./components/ExploreScreen.jsx'));

// The views: identify a catch (the start screen, then the photo and chat flow), explore a place,
// and the catch log. The start screen is the hub: Explore and My log are reached from under its card.

export default function App() {
    const convo = useConversation();
    const log = useCatchLog();
    const [view, setView] = useState('identify');
    useMotion();
    const inChat = view === 'identify' && convo.screen === 'chat';
    const tall = view !== 'identify' || inChat;   // a shallower sky, so the panels get the room

    // Explore and the log ask about a species in the chat, at the place they show
    const goHome = () => {
        convo.goHome();
        setView('identify');
    };

    const askAbout = (question, place, fish) => {
        setView('identify');
        convo.startChatAbout(question, place, fish);
    };

    const info = convo.catchInfo;
    const canLog = Boolean(info.species) && !info.identifying;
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
                        {inChat && (
                            <button type="button" className="btn btn-secondary btn-small topbar-back" onClick={convo.goHome}>
                                <BackIcon /> <span>Start over</span>
                            </button>
                        )}
                        {view !== 'identify' && (
                            <button type="button" className="btn btn-secondary btn-small topbar-back" onClick={goHome}>
                                <BackIcon /> <span>Home</span>
                            </button>
                        )}
                    </div>
                </header>

                {view === 'explore' ? (
                    <Suspense fallback={<main className="explore" aria-busy="true" />}>
                        <ExploreScreen onAsk={askAbout} />
                    </Suspense>
                ) : view === 'log' ? (
                    <LogScreen log={log} onAsk={askAbout} onIdentify={goHome} />
                ) : inChat ? (
                    <main className="workspace">
                        <CatchPanel info={info} catches={convo.catches} activeKey={convo.activeKey}
                            busy={convo.busy} onChangeLocation={() => convo.changeLocation()}
                            onPhoto={convo.addPhoto} onSelect={convo.selectCatch} onFeedback={convo.correctSpecies}
                            onLog={canLog ? logCatch : undefined} logged={log.isLogged(convo.activeKey)} />
                        <ChatPanel convo={convo} />
                    </main>
                ) : (
                    <StartScreen onPhoto={convo.startWithPhoto} onChat={convo.startChat}
                        onExplore={() => setView('explore')} onLog={() => setView('log')} logCount={log.entries.length} />
                )}
            </div>
        </div>
    );
}
