import PhotoPicker from './PhotoPicker.jsx';
import { BookIcon, ChatIcon, FishIcon, MapIcon, PinIcon, ScrollIcon } from './Icons.jsx';

const STEPS = [
    { icon: FishIcon, title: 'Identify', text: 'A photo of your catch is all it takes to name the species.' },
    { icon: PinIcon, title: 'Locate', text: 'Improve accuracy by including where it was caught, from the photo, your phone, or a list of states and federal waters.' },
    { icon: ScrollIcon, title: 'Know the rules', text: 'Ask away! Poisson keeps you informed about size, bag, and other limits, cited from the official regulations.' },
];

export default function StartScreen({ onPhoto, onChat, onExplore, onLog, logCount = 0 }) {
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

            <div className="steps-area">
                <ol className="steps" aria-label="How it works">
                    {STEPS.map(({ icon: StepIcon, title, text }, i) => (
                        <li key={title}>
                            <span className="step-icon"><StepIcon /></span>
                            <span>
                                <strong><span className="step-num">{i + 1}</span>{title}</strong>
                                <span className="step-text">{text}</span>
                            </span>
                        </li>
                    ))}
                </ol>
                <p className="steps-note">
                    The information provided through this application is intended for general informational and
                    educational purposes only. It is not intended to constitute legal advice, legal opinions, or
                    professional guidance regarding any individual's specific circumstances. Although we make
                    reasonable efforts to provide accurate and up-to-date information, we make no representations
                    or warranties regarding the accuracy, completeness, reliability, validity, or timeliness of any
                    information provided. Laws, regulations, and legal interpretations may change without notice.
                    Information may be incomplete, outdated, or contain errors. Users should independently verify all
                    legal information through official government sources or other authoritative legal resources
                    before relying on it. The information provided through this application should not be used as
                    a substitute for consultation with a qualified attorney or other appropriate legal professional.
                    Users should not take, refrain from taking, or make decisions about any legal action solely in
                    reliance on information provided by this application. To the fullest extent permitted by applicable
                    law, the developers, owners, operators, and affiliates of this App disclaim liability for any loss,
                    injury, damage, or adverse consequence arising from or related to the use of, reliance upon, or
                    inability to use information provided through this App, including consequences resulting from
                    inaccurate, incomplete, or outdated information. Use of this App does not establish an attorney-client
                    relationship or any other professional relationship between the user and the developers, owners,
                    or operators of the App.
                </p>
            </div>

            <div className="start-side">
            <section className="start-card panel" aria-label="Get started">
                <h2>Start with your catch</h2>
                <PhotoPicker onPick={onPhoto} dropzone />
                <div className="divider"><span>or</span></div>
                <button type="button" className="btn btn-secondary start-chat" onClick={onChat}>
                    <ChatIcon /> Ask a regulations question
                </button>
                <p className="fine-print">
                    Answers come from state and federal regulation documents. Always check the official
                    rules before you keep a fish.
                </p>
            </section>

            {(onExplore || onLog) && (
                <nav className="start-more" aria-label="More">
                    {onExplore && (
                        <button type="button" className="start-more-btn" onClick={onExplore}>
                            <MapIcon />
                            <span><strong>Explore</strong><span>What’s around where you fish</span></span>
                        </button>
                    )}
                    {onLog && (
                        <button type="button" className="start-more-btn" onClick={onLog}>
                            <BookIcon />
                            <span><strong>My log</strong><span>{logCount === 0 ? 'Catches you save'
                                : `${logCount} ${logCount === 1 ? 'catch' : 'catches'} saved`}</span></span>
                        </button>
                    )}
                </nav>
            )}
            </div>
        </main>
    );
}
