import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import RichText from './RichText.jsx';
import { AskWhereCard, ChooseListCard, ConfirmWhereCard, CropCard, GuessesCard, LogCatchCard, MoreFishCard, PlaceCard, SetLocationCard } from './Cards.jsx';
import { ChevronIcon, ExternalIcon, RetryIcon, SendIcon } from './Icons.jsx';
import { LogoMark } from './Logo.jsx';
import PhotoPicker from './PhotoPicker.jsx';

// The API's limit on a question (src/api-service/api/limits.py)
const MAX_QUESTION = 1000;
// Cards that wait on the angler: no suggested questions while one is open
const WAITING = new Set(['askWhere', 'confirmWhere', 'chooseList', 'crop']);

/**
 * An answer's sources, folded to one line ("3 sources · Florida, Federal") until opened, so they don't
 * crowd the answer. Tapping a citation in the answer opens them and highlights the one it points to.
 */
function Sources({ sources, highlighted, open, onToggle }) {
    const places = [...new Set(sources.map((s) => s.state).filter(Boolean))].join(', ');
    return (
        <div className={`sources ${open ? 'open' : ''}`}>
            <button type="button" className="sources-toggle" aria-expanded={open} onClick={onToggle}>
                <span className="sources-title">{sources.length === 1 ? '1 source' : `${sources.length} sources`}</span>
                {places && <span className="sources-places">{places}</span>}
                <ChevronIcon className="sources-chevron" />
            </button>
            {open && (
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
            )}
        </div>
    );
}

function BotMessage({ item, busy, onRetry }) {
    const [highlighted, setHighlighted] = useState(null);
    const [open, setOpen] = useState(false);
    const timer = useRef(null);
    useEffect(() => () => clearTimeout(timer.current), []);
    const cite = (n) => {
        setOpen(true);
        setHighlighted(n);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setHighlighted(null), 2200);
    };
    return (
        <div className={`bubble bot ${item.error ? 'error' : ''}`}>
            <div className="rich"><RichText text={item.text} sources={item.sources} onCite={cite} /></div>
            {item.sources && item.sources.length > 0 && (
                <Sources sources={item.sources} highlighted={highlighted} open={open} onToggle={() => setOpen((o) => !o)} />
            )}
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

function Item({ item, convo, logging }) {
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
        case 'place': return (
            <PlaceCard item={item} busy={busy} onChange={() => changeLocation(item.id)}
                onStopAuto={convo.stopAutoLocation ? () => convo.stopAutoLocation(item.id) : null} />
        );
        case 'askWhere': return <AskWhereCard item={item} answer={respond} />;
        case 'confirmWhere': return <ConfirmWhereCard item={item} answer={respond} />;
        case 'chooseList': return <ChooseListCard item={item} answer={respond} />;
        case 'crop': return <CropCard item={item} answer={respond} />;
        case 'moreFish': return <MoreFishCard item={item} answer={respond} />;
        case 'logCatch': return (
            <LogCatchCard item={item} fish={catches.find((c) => c.key === item.catchKey)} busy={busy}
                place={convo.catchInfo.place} logging={logging} />
        );
        case 'setLocation': return <SetLocationCard item={item} busy={busy} onSet={() => changeLocation(item.id)} />;
        case 'guesses': return <GuessesCard item={item} busy={busy} onAsk={send} />;
        case 'note': return (
            <div className="note">{item.url && <img src={item.url} alt="" />}<span>{item.text}</span></div>
        );
        default: return null;
    }
}

// Items the angler started: when one appears, the chat follows to the end again
const FROM_ANGLER = new Set(['user', 'image']);

const FROM_BOT = new Set(['bot', 'typing', 'place', 'askWhere', 'confirmWhere', 'chooseList', 'crop', 'moreFish', 'logCatch', 'setLocation', 'guesses']);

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
    // Ready for the next question: focus the box, but only with a mouse or trackpad. On a phone that
    // would open the keyboard uninvited (and hide the tab bar, which steps aside while typing).
    useEffect(() => {
        const finePointer = typeof window.matchMedia !== 'function' || window.matchMedia('(pointer: fine)').matches;
        if (!busy && box.current && finePointer) box.current.focus({ preventScroll: true });
    }, [busy]);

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

export default function ChatPanel({ convo, logging }) {
    const { items, busy, suggestions, send, addPhoto } = convo;
    const scroller = useRef(null);
    const [dragging, setDragging] = useState(false);
    // An answer too tall to fit is shown from its top, and the chat stays there while it's read
    // (no following the end) until the angler sends something or scrolls to the end themselves
    const anchored = useRef(false);

    // Keep the newest message in view (also once a photo has loaded)
    const scrollToEnd = () => {
        const el = scroller.current;
        if (el && !anchored.current) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    };
    // Before the browser paints, so the end-following below never jumps past a new answer first
    useLayoutEffect(() => {
        const el = scroller.current;
        const last = items[items.length - 1];
        if (!el || !last) {
            anchored.current = false;
            return;
        }
        if (FROM_ANGLER.has(last.type)) anchored.current = false;
        if (last.type === 'bot' && last.answer && el.lastElementChild) {
            // The answer's top a little below the top of the chat, or the end if it all fits
            const row = el.lastElementChild.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop;
            const end = el.scrollHeight - el.clientHeight;
            const top = Math.max(0, Math.min(row - 12, end));
            anchored.current = top < end - 1;
            el.scrollTo({ top, behavior: 'smooth' });
            return;
        }
        scrollToEnd();
    }, [items]);
    useEffect(() => {
        const el = scroller.current;
        if (!el || typeof MutationObserver === 'undefined') return undefined;
        let atEnd = true;
        const onScroll = () => {
            atEnd = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
            if (el.scrollHeight - el.scrollTop - el.clientHeight < 4) anchored.current = false;   // read to the end
        };
        const observer = new MutationObserver(() => { if (atEnd && !anchored.current) el.scrollTo({ top: el.scrollHeight }); });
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
                        return <div key={item.id} className="row row-note"><Item item={item} convo={convo} logging={logging} /></div>;
                    }
                    const fromBot = FROM_BOT.has(item.type);
                    const prev = items[i - 1];
                    // The avatar on the first of a run of bot items
                    const first = fromBot && !(prev && FROM_BOT.has(prev.type));
                    return (
                        <div key={item.id} className={`row ${fromBot ? 'row-bot' : 'row-user'}`}>
                            {fromBot && <span className="avatar">{first && <LogoMark size={30} />}</span>}
                            <Item item={item} convo={convo} logging={logging} />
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
