import Scene from './components/Scene.jsx';
import Logo from './components/Logo.jsx';
import StartScreen from './components/StartScreen.jsx';
import SignInScreen from './components/SignInScreen.jsx';
import CatchPanel from './components/CatchPanel.jsx';
import ChatPanel from './components/ChatPanel.jsx';
import { BackIcon } from './components/Icons.jsx';
import useAuth from './hooks/useAuth.js';
import useConversation from './hooks/useConversation.js';
import useMotion from './hooks/useMotion.js';

export default function App() {
    const auth = useAuth();
    const convo = useConversation();
    useMotion();
    const signedOut = auth.status === 'signedOut' || auth.status === 'checking';
    const inChat = !signedOut && convo.screen === 'chat';

    // Signing out starts a new conversation, so the next person doesn't see this one
    const signOut = () => {
        convo.goHome();
        auth.signOut();
    };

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

                {signedOut ? (
                    <SignInScreen clientId={auth.clientId} message={auth.message}
                        checking={auth.status === 'checking'} onCredential={auth.signIn} />
                ) : inChat ? (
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
