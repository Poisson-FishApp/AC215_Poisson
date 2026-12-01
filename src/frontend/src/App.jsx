import Scene from './components/Scene.jsx';
import Logo from './components/Logo.jsx';
import StartScreen from './components/StartScreen.jsx';
import CatchPanel from './components/CatchPanel.jsx';
import ChatPanel from './components/ChatPanel.jsx';
import { BackIcon } from './components/Icons.jsx';
import useConversation from './hooks/useConversation.js';
import useMotion from './hooks/useMotion.js';

export default function App() {
    const convo = useConversation();
    useMotion();
    const inChat = convo.screen === 'chat';

    return (
        // page-chat: a shallower sky on the chat page (styles/base.css), so the chat gets more room
        <div className={`page ${inChat ? 'page-chat' : 'page-start'}`}>
            <Scene start={!inChat} />
            <div className={`app ${inChat ? 'app-chat' : 'app-start'}`}>
                <header className="topbar">
                    <Logo onClick={inChat ? convo.goHome : undefined} />
                    <div className="topbar-actions">
                        {inChat && (
                            <button type="button" className="btn btn-secondary btn-small topbar-back" onClick={convo.goHome}>
                                <BackIcon /> <span>Start over</span>
                            </button>
                        )}
                    </div>
                </header>

                {inChat ? (
                    <main className="workspace">
                        <CatchPanel info={convo.catchInfo} catches={convo.catches} activeKey={convo.activeKey}
                            busy={convo.busy} onChangeLocation={() => convo.changeLocation()}
                            onPhoto={convo.addPhoto} onSelect={convo.selectCatch} onFeedback={convo.correctSpecies} />
                        <ChatPanel convo={convo} />
                    </main>
                ) : (
                    <StartScreen onPhoto={convo.startWithPhoto} onChat={convo.startChat} />
                )}
            </div>
        </div>
    );
}
