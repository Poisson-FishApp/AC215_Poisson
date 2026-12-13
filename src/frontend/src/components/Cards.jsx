// Bot bubbles with controls in them. A card that waits for an answer calls answer(value) once;
// it's then `done` and its controls are frozen, so old buttons can't be pressed again.

import { useId, useState } from 'react';
import { CalendarIcon, PinIcon } from './Icons.jsx';
import BoxEditor from './BoxEditor.jsx';
import { formatDate, jurisdictionLabel, localDate, percent, placeLabel } from '../lib/format.js';

function DateField({ value, onChange, disabled }) {
    return (
        <label className="field field-inline">
            <span className="field-label"><CalendarIcon /> Caught on</span>
            <input type="date" value={value} max={localDate()} disabled={disabled}
                onChange={(e) => onChange(e.target.value)} />
        </label>
    );
}

/**
 * The location in use, with a button to change it. `onStopAuto`: for a place found from the phone's
 * location without asking, turn that off ("Ask me each time").
 */
export function PlaceCard({ item, busy, onChange, onStopAuto }) {
    const { context, fromPhoto, fromDevice, reused, autoOff } = item;
    return (
        <div className={`card card-place ${item.done ? 'done' : ''}`}>
            <div className="place-row">
                <span className="place-pin"><PinIcon /></span>
                <span className="place-text">
                    <strong>{placeLabel(context)}</strong>
                    {context.catch_date && <span> · caught {formatDate(context.catch_date)}</span>}
                    {fromPhoto && <span className="muted"> (from your photo)</span>}
                    {fromDevice && <span className="muted"> (your current location)</span>}
                    {reused && <span className="muted"> (same as your last catch)</span>}
                </span>
                <button type="button" className="link-button" onClick={onChange} disabled={item.done || busy}>Change</button>
            </div>
            {fromDevice && onStopAuto && (autoOff
                ? <p className="card-note">Okay: for your next photos, I'll ask where you caught the fish.</p>
                : (
                    <p className="card-note">Your photo didn't say where it was taken, so I used where you are now.{' '}
                        <button type="button" className="link-button" onClick={onStopAuto}>Ask me each time</button>
                    </p>
                ))}
            {context.photo_age_days > 30 &&
                <p className="card-note">This photo is from a while ago: the rules shown are today's.</p>}
        </div>
    );
}

/**
 * No GPS in the photo: where was it caught? `fresh`: the photo was just taken, so the current location
 * is offered first; `willAsk`: the browser will ask to share it; `autoOff`: the angler turned off using
 * it automatically, and can turn it back on here.
 */
export function AskWhereCard({ item, answer }) {
    const { photoContext, canLocate, fresh, willAsk, autoOff, done, value } = item;
    const taken = photoContext && photoContext.photo_taken_at;
    return (
        <div className={`card ${done ? 'done' : ''}`}>
            <p>Where did you catch it? Your photo doesn't say.
                {taken && !fresh && ` It was taken on ${formatDate(photoContext.catch_date)}.`}
                {fresh && canLocate && ' If you’re still where you caught it, I can use your current location.'}</p>
            <div className="card-actions">
                {canLocate && (
                    <button type="button" className={`chip ${fresh ? 'chip-solid' : ''} ${value === 'device' ? 'chosen' : ''}`}
                        disabled={done} onClick={() => answer('device')}><PinIcon /> Use my current location</button>
                )}
                {canLocate && fresh && autoOff && (
                    <button type="button" className={`chip ${value === 'deviceAlways' ? 'chosen' : ''}`} disabled={done}
                        onClick={() => answer('deviceAlways')}>Always use it for new photos</button>
                )}
                <button type="button" className={`chip ${value === 'list' ? 'chosen' : ''}`} disabled={done}
                    onClick={() => answer('list')}>Choose from a list</button>
                <button type="button" className={`chip ${value === 'skip' ? 'chosen' : ''}`} disabled={done}
                    onClick={() => answer('skip')}>Skip</button>
            </div>
            {canLocate && fresh && willAsk && !done && (
                <p className="card-note">If your browser asks, allow location: then I’ll use it on its own for
                    photos you’ve just taken, without asking.</p>
            )}
        </div>
    );
}

/** The device's GPS: is this where the fish was caught (and when)? */
export function ConfirmWhereCard({ item, answer }) {
    const { context, done } = item;
    const group = useId();
    const [jurisdiction, setJurisdiction] = useState(context.jurisdiction);
    const [date, setDate] = useState(context.catch_date || localDate());
    const options = [context.jurisdiction, ...(context.alternatives || [])];
    return (
        <div className={`card ${done ? 'done' : ''}`}>
            <p>Did you catch it {context.kind === 'none' ? 'outside US waters' : <>in <strong>{placeLabel(context)}</strong></>}?</p>
            {/* Within the GPS's uncertainty of a boundary (e.g. state vs federal waters): let the angler pick */}
            {options.length > 1 && (
                <fieldset className="options">
                    <legend className="visually-hidden">Which waters</legend>
                    {options.map((name, i) => (
                        <label key={name} className="option">
                            <input type="radio" name={group} checked={jurisdiction === name} disabled={done}
                                onChange={() => setJurisdiction(name)} />
                            <span>{i === 0 ? placeLabel(context) : jurisdictionLabel(name)}</span>
                        </label>
                    ))}
                </fieldset>
            )}
            <DateField value={date} onChange={setDate} disabled={done} />
            <div className="card-actions">
                <button type="button" className="chip chip-solid" disabled={done}
                    onClick={() => answer({ action: 'yes', jurisdiction, date })}>Yes</button>
                <button type="button" className="chip" disabled={done}
                    onClick={() => answer({ action: 'list' })}>No, choose from a list</button>
            </div>
        </div>
    );
}

/** Pick a state, a federal region, or outside US waters, and the date. */
export function ChooseListCard({ item, answer }) {
    const { choices, photoDate, done } = item;
    const defaultDate = photoDate || localDate();
    const [jurisdiction, setJurisdiction] = useState('');
    const [landing, setLanding] = useState('');
    const [date, setDate] = useState(defaultDate);
    const federal = jurisdiction.startsWith('Federal - ');
    return (
        <div className={`card ${done ? 'done' : ''}`}>
            <p>Where did you catch it?</p>
            <label className="field">
                <span className="visually-hidden">State or waters</span>
                <select value={jurisdiction} disabled={done} onChange={(e) => setJurisdiction(e.target.value)}>
                    <option value="" disabled>Choose a state or federal waters</option>
                    <optgroup label="States">
                        {choices.states.map((name) => <option key={name} value={name}>{name}</option>)}
                    </optgroup>
                    <optgroup label="Federal waters (more than 3 miles offshore; 9 off Texas and Gulf Florida)">
                        {choices.federal.map((name) => <option key={name} value={name}>{jurisdictionLabel(name)}</option>)}
                    </optgroup>
                    <option value={choices.outside}>{choices.outside}</option>
                </select>
            </label>
            {/* Federal waters: the state the angler lands in usually has rules too */}
            {federal && (
                <label className="field">
                    <span className="visually-hidden">Landing state</span>
                    <select value={landing} disabled={done} onChange={(e) => setLanding(e.target.value)}>
                        <option value="">Which state will you land in? (optional)</option>
                        {choices.states.map((name) => <option key={name} value={name}>{name}</option>)}
                    </select>
                </label>
            )}
            <DateField value={date} onChange={setDate} disabled={done} />
            <div className="card-actions">
                <button type="button" className="chip chip-solid" disabled={done || !jurisdiction}
                    onClick={() => answer({ jurisdiction, landing: federal ? landing : '', date,
                                           dateChanged: date !== defaultDate })}>Done</button>
            </div>
        </div>
    );
}

/**
 * The detector's crop, drawn on the photo: the angler can drag it, pick another fish it found, and
 * confirm. Answers {use: true, box, index} (image pixels) or {use: false}.
 */
export function CropCard({ item, answer }) {
    const { url, width, height, boxes, done, value } = item;
    const [index, setIndex] = useState(item.index || 0);
    const [box, setBox] = useState(boxes[index]);
    const choose = (i) => { setIndex(i); setBox(boxes[i]); };
    const several = boxes.length > 1;
    return (
        <div className={`card card-crop ${done ? 'done' : ''}`}>
            <p>
                {several ? `I found ${boxes.length} fish! ` : 'I found a fish! '}
                Is this the one you want identified? Drag the box if it needs adjusting
                {several ? ', or tap another fish.' : '.'}
            </p>
            <BoxEditor url={url} width={width} height={height} boxes={boxes} index={index} box={box}
                disabled={done} onChange={setBox} onSelect={choose} />
            <div className="card-actions">
                <button type="button" className={`chip chip-solid ${value && value.use ? 'chosen' : ''}`} disabled={done}
                    onClick={() => answer({ use: true, box, index })}>Yes, that's my fish</button>
                <button type="button" className={`chip ${value && value.use === false ? 'chosen' : ''}`} disabled={done}
                    onClick={() => answer({ use: false })}>No, use the full photo</button>
            </div>
        </div>
    );
}

/** The detector saw another fish in the same photo: identify it too? Answers true or false. */
export function MoreFishCard({ item, answer }) {
    const { remaining, done, value } = item;
    return (
        <div className={`card ${done ? 'done' : ''}`}>
            <p>I also spotted {remaining === 1 ? 'another fish' : `${remaining} more fish`} in this photo. Identify
                {remaining === 1 ? ' it' : ' the next one'} too?</p>
            <div className="card-actions">
                <button type="button" className={`chip chip-solid ${value === true ? 'chosen' : ''}`} disabled={done}
                    onClick={() => answer(true)}>Yes, the next fish</button>
                <button type="button" className={`chip ${value === false ? 'chosen' : ''}`} disabled={done}
                    onClick={() => answer(false)}>No thanks</button>
            </div>
        </div>
    );
}

/**
 * Log this catch without typing anything: the photo, species, place and date come from the chat.
 * Not sure of the species: log it as one of the guesses, or open the log form with the photo and
 * place filled in to name it. `fish`: the catch ({species, guesses, photoUrl}); `logging`:
 * {isLogged(key), log(key, name?), logOther(key), view()}.
 */
export function LogCatchCard({ item, fish, busy, place, logging }) {
    if (!fish || !logging || fish.identifying || fish.noFish) return null;
    const where = place && place.kind !== 'none' ? placeLabel(place) : null;
    const when = place && place.catch_date ? formatDate(place.catch_date) : null;
    const details = [where, when].filter(Boolean).join(', ');
    if (logging.isLogged(item.catchKey)) {
        return (
            <div className="card card-log done">
                <p>Saved to your log{fish.species ? `: ${fish.species}` : ''}.{' '}
                    <button type="button" className="link-button" onClick={logging.view}>Open my log</button></p>
            </div>
        );
    }
    if (fish.species) {
        return (
            <div className="card card-log">
                <p>Keep a record of this catch?{details && <span className="muted"> {fish.species}, {details}, with your photo.</span>}</p>
                <div className="card-actions">
                    <button type="button" className="chip chip-solid" disabled={busy}
                        onClick={() => logging.log(item.catchKey)}>Log this catch</button>
                </div>
            </div>
        );
    }
    const guesses = (fish.guesses || []).slice(0, 3);
    return (
        <div className="card card-log">
            <p>Want to log it anyway? Pick the species, or name it yourself.</p>
            <div className="card-actions">
                {guesses.map((g) => (
                    <button key={g.name} type="button" className="chip" disabled={busy}
                        onClick={() => logging.log(item.catchKey, g.name)}>Log as {g.name}</button>
                ))}
                <button type="button" className="chip" disabled={busy}
                    onClick={() => logging.logOther(item.catchKey)}>Something else…</button>
            </div>
        </div>
    );
}

/** After skipping the photo: set the location for the questions. */
export function SetLocationCard({ item, busy, onSet }) {
    return (
        <div className={`card card-bare ${item.done ? 'done' : ''}`}>
            <button type="button" className="chip" onClick={onSet} disabled={item.done || busy}>
                <PinIcon /> Set location
            </button>
        </div>
    );
}

/** Not sure enough to name the species: the classifier's top guesses, each a question away. */
export function GuessesCard({ item, busy, onAsk }) {
    return (
        <div className="card">
            <p>I can't confirm the species from this photo.{item.guesses.length ? ' It might be:' : ''}</p>
            {item.guesses.length > 0 && (
                <ul className="guesses">
                    {item.guesses.map((g) => (
                        <li key={g.name}>
                            <button type="button" className="guess" disabled={busy}
                                onClick={() => onAsk(`What are the regulations for ${g.name}?`)}>
                                <span className="guess-name">{g.name}
                                    {g.scientificName && g.scientificName !== g.name && <em> {g.scientificName}</em>}
                                </span>
                                <span className="guess-bar"><span style={{ width: percent(g.confidence) }} /></span>
                                <span className="guess-pct">{percent(g.confidence)}</span>
                            </button>
                        </li>
                    ))}
                </ul>
            )}
            <p className="card-note">Tap one to ask about its rules, or try a closer photo of the fish.</p>
        </div>
    );
}
