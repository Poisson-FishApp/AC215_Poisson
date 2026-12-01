import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import RichText from './RichText.jsx';
import { AskWhereCard, ChooseListCard, ConfirmWhereCard, CropCard, GuessesCard, MoreFishCard, PlaceCard, SetLocationCard } from './Cards.jsx';
import { ExternalIcon, RetryIcon, SendIcon } from './Icons.jsx';
import { LogoMark } from './Logo.jsx';
import PhotoPicker from './PhotoPicker.jsx';

// The API's limit on a question (src/api-service/api/limits.py)
const MAX_QUESTION = 1000;
// Cards that wait on the angler: no suggested questions while one is open
const WAITING = new Set(['askWhere', 'confirmWhere', 'chooseList', 'crop']);

function Sources({ sources, highlighted }) {
    return (
        <div className="sources">
            <span className="sources-title">Sources</span>
            <ol>
                {sources.map((source, i) => {
                    const label = `${source.state} – ${source.title}${source.section ? `, ${source.section}` : ''}`;
                    return (
                        <li key={i} className={highlighted === i + 1 ? 'highlight' : ''}>
                            <span className="source-num">{i + 1}</span>
                            {source.link
                                ? <a href={source.link} target="_blank" rel="noopener noreferrer">{label} <ExternalIcon /></a>
                                : <span>{label}</span>}
                        </li>
                    );
                })}
            </ol>
        </div>
    );
}

function BotMessage({ item, busy, onRetry }) {
    const [highlighted, setHighlighted] = useState(null);
    const timer = useRef(null);
    useEffect(() => () => clearTimeout(timer.current), []);
    const cite = (n) => {
        setHighlighted(n);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setHighlighted(null), 2200);
    };
    return (
        <div className={`bubble bot ${item.error ? 'error' : ''}`}>
            <div className="rich"><RichText text={item.text} sources={item.sources} onCite={cite} /></div>
            {item.sources && item.sources.length > 0 && <Sources sources={item.sources} highlighted={highlighted} />}
            {item.retry && (
                <button type="button" className="chip retry" disabled={busy}
                    onClick={() => onRetry(item.id, item.retry.message)}><RetryIcon /> Try again</button>
            )}
        </div>
    );
}

function Typing({ text }) {
    return (
        <div className="bubble typing" role="status">
            <span className="dots" aria-hidden="true"><span /><span /><span /></span>
            <span>{text}…</span>
        </div>
    );
}

function Item({ item, convo }) {
    const { busy, answer, changeLocation, send, retry, catches, activeKey, selectCatch } = convo;
    const respond = (value) => answer(item.id, value);
    switch (item.type) {
        case 'user': return <div className="bubble user">{item.text}</div>;
        case 'image': {
            // With several catches, a photo is a button: ask about that fish again
            const switchable = catches.length > 1 && item.catchKey !== activeKey;
            return switchable ? (
                <button type="button" className="bubble photo photo-switch" disabled={busy}
                    onClick={() => selectCatch(item.catchKey)} title="Ask about this fish">
                    <img src={item.url} alt="Earlier fish photo" />
                    <span className="photo-switch-label">Ask about this fish</span>
                </button>
            ) : <div className="bubble photo"><img src={item.url} alt="Your fish photo" /></div>;
        }
        case 'typing': return <Typing text={item.text} />;
        case 'bot': return <BotMessage item={item} busy={busy} onRetry={retry} />;
        case 'place': return <PlaceCard item={item} busy={busy} onChange={() => changeLocation(item.id)} />;
        case 'askWhere': return <AskWhereCard item={item} answer={respond} />;
        case 'confirmWhere': return <ConfirmWhereCard item={item} answer={respond} />;
        case 'chooseList': return <ChooseListCard item={item} answer={respond} />;
        case 'crop': return <CropCard item={item} answer={respond} />;
        case 'moreFish': return <MoreFishCard item={item} answer={respond} />;
        case 'setLocation': return <SetLocationCard item={item} busy={busy} onSet={() => changeLocation(item.id)} />;
        case 'guesses': return <GuessesCard item={item} busy={busy} onAsk={send} />;
        case 'note': return (
            <div className="note">{item.url && <img src={item.url} alt="" />}<span>{item.text}</span></div>
        );
        default: return null;
    }
}

const FROM_BOT = new Set(['bot', 'typing', 'place', 'askWhere', 'confirmWhere', 'chooseList', 'crop', 'moreFish', 'setLocation', 'guesses']);

function Composer({ busy, onSend, onPhoto }) {
    const [text, setText] = useState('');
    const box = useRef(null);

    // Grow with the text, up to a few lines
    useLayoutEffect(() => {
        const el = box.current;
        if (!el) return;
        el.style.height = 'auto';
        el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
        el.style.overflowY = el.scrollHeight > 160 ? 'auto' : 'hidden';
    }, [text]);
    useEffect(() => { if (!busy && box.current) box.current.focus({ preventScroll: true }); }, [busy]);

    const submit = (e) => {
        e.preventDefault();
        if (!text.trim() || busy) return;
        onSend(text);
        setText('');
    };
    // A pasted image is another photo
    const paste = (e) => {
        const file = [...(e.clipboardData?.files || [])].find((f) => f.type.startsWith('image/'));
        if (file && !busy) {
            e.preventDefault();
            onPhoto(file);
        }
    };
    return (
        <form className="composer" onSubmit={submit}>
            <PhotoPicker onPick={onPhoto} iconOnly label="Add another fish photo" className="attach"
                disabled={busy} testId="chat-photo-input" />
            <label htmlFor="question" className="visually-hidden">Your question</label>
            <textarea id="question" ref={box} rows={1} value={text} maxLength={MAX_QUESTION}
                placeholder={busy ? 'One moment…' : 'Ask a fishy question…'}
                onChange={(e) => setText(e.target.value)} onPaste={paste}
                onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) submit(e); }} />
            {text.length > MAX_QUESTION - 200 && <span className="counter">{MAX_QUESTION - text.length}</span>}
            <button type="submit" className="send" disabled={busy || !text.trim()} aria-label="Send">
                <SendIcon />
            </button>
        </form>
    );
}

export default function ChatPanel({ convo }) {
    const { items, busy, suggestions, send, addPhoto } = convo;
    const scroller = useRef(null);
    const [dragging, setDragging] = useState(false);

    // Keep the newest message in view (also once a photo has loaded)
    const scrollToEnd = () => {
        const el = scroller.current;
        if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    };
    useEffect(scrollToEnd, [items]);
    useEffect(() => {
        const el = scroller.current;
        if (!el || typeof MutationObserver === 'undefined') return undefined;
        let atEnd = true;
        const onScroll = () => { atEnd = el.scrollHeight - el.scrollTop - el.clientHeight < 80; };
        const observer = new MutationObserver(() => { if (atEnd) el.scrollTo({ top: el.scrollHeight }); });
        observer.observe(el, { childList: true, subtree: true });
        el.addEventListener('scroll', onScroll, { passive: true });
        return () => { observer.disconnect(); el.removeEventListener('scroll', onScroll); };
    }, []);

    const waiting = items.some((item) => WAITING.has(item.type) && !item.done);
    const showSuggestions = !busy && !waiting && items.length > 0;

    return (
        <section className={`chat panel ${dragging ? 'dragging' : ''}`} aria-label="Conversation"
            onDragOver={(e) => { if (!busy && e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDragging(true); } }}
            onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setDragging(false); }}
            onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                const file = [...e.dataTransfer.files].find((f) => f.type.startsWith('image/'));
                if (file) addPhoto(file);
            }}>
            {dragging && <div className="drop-hint" aria-hidden="true">Drop to add this fish</div>}
            <div className="messages" ref={scroller} aria-live="polite" onLoadCapture={scrollToEnd}>
                {items.map((item, i) => {
                    if (item.type === 'note') {
                        return <div key={item.id} className="row row-note"><Item item={item} convo={convo} /></div>;
                    }
                    const fromBot = FROM_BOT.has(item.type);
                    const prev = items[i - 1];
                    // The avatar on the first of a run of bot items
                    const first = fromBot && !(prev && FROM_BOT.has(prev.type));
                    return (
                        <div key={item.id} className={`row ${fromBot ? 'row-bot' : 'row-user'}`}>
                            {fromBot && <span className="avatar">{first && <LogoMark size={30} />}</span>}
                            <Item item={item} convo={convo} />
                        </div>
                    );
                })}
            </div>
            {showSuggestions && (
                <div className="suggestions" aria-label="Suggested questions">
                    {suggestions.map((q) => (
                        <button key={q} type="button" className="chip chip-suggest" onClick={() => send(q)}>{q}</button>
                    ))}
                </div>
            )}
            <Composer busy={busy} onSend={send} onPhoto={addPhoto} />
        </section>
    );
}
