import PhotoPicker from './PhotoPicker.jsx';
import { ChatIcon, FishIcon, PinIcon, ScrollIcon } from './Icons.jsx';

const STEPS = [
    { icon: FishIcon, title: 'Identify', text: 'A photo of your catch is all it takes to name the species.' },
    { icon: PinIcon, title: 'Locate', text: 'Where it was caught, from the photo, your phone, or a list of states and federal waters.' },
    { icon: ScrollIcon, title: 'Know the rules', text: 'Size and bag limits and seasons, cited from the official regulations.' },
];

export default function StartScreen({ onPhoto, onChat }) {
    return (
        <main className="start">
            <section className="start-hero">
                <p className="eyebrow">Recreational fishing, made clear</p>
                <h1>What did you <em>catch</em>?</h1>
                <p className="start-lead">
                    Snap a photo of your fish. Poisson identifies the species and tells you the
                    regulations that apply where you caught it.
                </p>
            </section>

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
        </main>
    );
}
