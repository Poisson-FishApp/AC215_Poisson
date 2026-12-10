import { useId, useState } from 'react';
import PhotoPicker from './PhotoPicker.jsx';
import { CalendarIcon, FishIcon, PinIcon } from './Icons.jsx';
import { formatDate, percent, placeLabel } from '../lib/format.js';

/**
 * "Wrong species?": the angler names the fish, which is sent as feedback (a labelled example) and
 * becomes the species the questions are about. Offered once per catch.
 */
function Feedback({ info, busy, onFeedback }) {
    const [open, setOpen] = useState(false);
    const [name, setName] = useState('');
    const listId = useId();
    const options = (info.topK || []).map((g) => g.name).filter((n) => n && n !== info.species);
    if (info.feedback === 'sent') return <p className="feedback-thanks">Thanks! That helps Poisson learn.</p>;
    if (info.feedback === 'failed') return <p className="feedback-thanks">Sorry, that didn't send. Please try again later.</p>;
    if (!open) {
        return (
            <button type="button" className="link-button feedback-open" disabled={busy} onClick={() => setOpen(true)}>
                {info.species ? 'Wrong species?' : 'None of these?'}
            </button>
        );
    }
    const submit = (e) => {
        e.preventDefault();
        const correct = name.trim();
        if (!correct || busy) return;
        onFeedback(correct);
    };
    return (
        <form className="feedback" onSubmit={submit}>
            <label className="field">
                <span className="field-label">What is it?</span>
                <input type="text" list={listId} value={name} maxLength={100} placeholder="e.g. pinfish"
                    disabled={busy} onChange={(e) => setName(e.target.value)} />
                {options.length > 0 && (
                    <datalist id={listId}>{options.map((n) => <option key={n} value={n} />)}</datalist>
                )}
            </label>
            <div className="card-actions">
                <button type="submit" className="chip chip-solid" disabled={busy || !name.trim()}>Send correction</button>
                <button type="button" className="chip" disabled={busy} onClick={() => setOpen(false)}>Cancel</button>
            </div>
        </form>
    );
}

/** Save this catch to the log, once; then say it's there, with a way to see it. */
function LogButton({ logged, busy, onLog, onViewLog }) {
    if (logged) {
        return (
            <p className="feedback-thanks log-saved">
                <span className="log-saved-long">In your log.{' '}</span>
                {onViewLog && (
                    <button type="button" className="link-button" onClick={onViewLog} aria-label="View log">
                        <span className="log-saved-long">View log</span>
                        {/* phones: one short link, so it fits the catch strip's second line */}
                        <span className="log-saved-short" aria-hidden="true">✓ In your log</span>
                    </button>
                )}
            </p>
        );
    }
    return (
        <button type="button" className="btn btn-secondary btn-small log-add" disabled={busy} onClick={onLog}
            aria-label="Add to my log">
            {/* the short label fits the catch strip's second line on a phone */}
            <span className="log-add-long">Add to my log</span>
            <span className="log-add-short" aria-hidden="true">+ Log</span>
        </button>
    );
}

const EYEBROW = { log: 'From your log', explore: 'Asking about' };

function SpeciesSummary({ info, busy, onFeedback, onLog, onViewLog, logged }) {
    // Feedback is a labelled photo: only for a fish identified from a photo in this conversation
    const canCorrect = Boolean(onFeedback && info.photo);
    if (info.identifying) {
        return (
            <div className="species species-loading" aria-live="polite">
                <span className="eyebrow">Identifying…</span>
                <span className="skeleton skeleton-title" />
                <span className="skeleton skeleton-line" />
            </div>
        );
    }
    if (info.species) {
        return (
            <div className="species">
                <span className="eyebrow">{EYEBROW[info.from] || 'Your catch'}</span>
                <h2 className="species-name">{info.species}</h2>
                {info.scientificName && info.scientificName !== info.species &&
                    <p className="species-sci">{info.scientificName}</p>}
                {info.confidence != null && (
                    <div className="confidence" title="How sure the classifier is">
                        <span className="confidence-bar"><span style={{ width: percent(info.confidence) }} /></span>
                        <span className="confidence-label">{percent(info.confidence)} match</span>
                    </div>
                )}
                {info.corrected && <p className="species-sci species-help">As you told us.</p>}
                {canCorrect && !info.corrected && <Feedback info={info} busy={busy} onFeedback={onFeedback} />}
                {(onLog || logged) &&
                    <LogButton logged={logged} busy={busy} onLog={onLog} onViewLog={onViewLog} />}
            </div>
        );
    }
    if (info.guesses) {
        return (
            <div className="species">
                <span className="eyebrow">Not sure yet</span>
                <h2 className="species-name species-unknown">Could be one of these</h2>
                <ul className="guess-mini">
                    {info.guesses.slice(0, 3).map((g) => (
                        <li key={g.name}><span>{g.name}</span><span>{percent(g.confidence)}</span></li>
                    ))}
                </ul>
                {canCorrect && <Feedback info={info} busy={busy} onFeedback={onFeedback} />}
            </div>
        );
    }
    if (info.noFish) {
        return (
            <div className="species">
                <span className="eyebrow">No fish found</span>
                <h2 className="species-name species-unknown">Try another photo</h2>
            </div>
        );
    }
    if (info.photoUrl) {
        return (
            <div className="species">
                <span className="eyebrow">Your catch</span>
                <h2 className="species-name species-unknown">Getting ready…</h2>
            </div>
        );
    }
    return (
        <div className="species">
            <span className="eyebrow">No photo yet</span>
            <h2 className="species-name species-unknown">Ask away</h2>
            <p className="species-sci species-help">Add a photo any time to identify your fish and get its rules.</p>
        </div>
    );
}

/** Every catch so far, as thumbnails: pick one to ask about it again. */
function CatchList({ catches, activeKey, busy, onSelect }) {
    return (
        <div className="catch-list">
            <span className="catch-list-title">Your catches · {catches.length}</span>
            <ul>
                {catches.map((c, i) => {
                    const name = c.species || (c.identifying ? 'Identifying…' : `Photo ${i + 1}`);
                    const active = c.key === activeKey;
                    return (
                        <li key={c.key}>
                            <button type="button" className={`catch-thumb ${active ? 'active' : ''}`} aria-pressed={active}
                                disabled={busy && !active} onClick={() => onSelect(c.key)}
                                aria-label={active ? `${name}: asking about this one` : `Ask about ${name}`}
                                title={active ? `${name}: asking about this one` : `Ask about ${name}`}>
                                {c.photoUrl ? <img src={c.photoUrl} alt="" /> : <FishIcon />}
                            </button>
                        </li>
                    );
                })}
            </ul>
        </div>
    );
}

/** The catch at a glance: photo, species, where and when. A side panel on wide screens, a strip on narrow ones. */
export default function CatchPanel({ info, catches = [], activeKey, busy, onChangeLocation, onPhoto, onSelect, onFeedback,
                                     onLog, onViewLog, logged = false }) {
    const place = info.place;
    return (
        <aside className="catch panel" aria-label="Your catch">
            {info.photoUrl ? (
                <div className="catch-photo">
                    <img src={info.photoUrl} alt="Your fish" />
                    {info.identifying && <span className="scan" aria-hidden="true" />}
                </div>
            ) : (
                // No photo yet: the photo's spot is where to add one
                <div className="catch-photo catch-photo-add">
                    <PhotoPicker tile onPick={onPhoto} disabled={busy} testId="panel-photo-input"
                        label="Add a photo of your catch" />
                </div>
            )}

            <div className="catch-body">
                <SpeciesSummary info={info} busy={busy} onFeedback={onFeedback} onLog={onLog} onViewLog={onViewLog}
                    logged={logged} />

                <dl className="catch-facts">
                    <div>
                        <dt><PinIcon /><span className="visually-hidden">Location</span></dt>
                        <dd>
                            <span className={place ? '' : 'muted'}>{place ? placeLabel(place) : 'No location set'}</span>
                            <button type="button" className="link-button" onClick={() => onChangeLocation()} disabled={busy}>
                                {place ? 'Change' : 'Set'}
                            </button>
                        </dd>
                    </div>
                    {place && place.catch_date && (
                        <div>
                            <dt><CalendarIcon /><span className="visually-hidden">Date</span></dt>
                            <dd>Caught {formatDate(place.catch_date)}</dd>
                        </div>
                    )}
                </dl>
            </div>

            {catches.length > 1 &&
                <CatchList catches={catches} activeKey={activeKey} busy={busy} onSelect={onSelect} />}

            {info.photoUrl && (
                <div className="catch-actions">
                    <PhotoPicker onPick={onPhoto} disabled={busy} testId="panel-photo-input"
                        label="Add another fish" className="btn btn-secondary btn-small" />
                </div>
            )}
            <span className="catch-watermark" aria-hidden="true"><FishIcon /></span>
        </aside>
    );
}
