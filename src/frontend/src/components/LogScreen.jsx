// My catch log: every catch saved from the identify screen, newest first, kept in this browser.
// A note per catch, delete (with undo), ask about its rules again, and download the log as CSV.

import { useState } from 'react';
import { formatDate, percent } from '../lib/format.js';
import { summarize, toCsv } from '../lib/catchLog.js';
import { ChatIcon, FishIcon } from './Icons.jsx';

function download(entries) {
    const url = URL.createObjectURL(new Blob([toCsv(entries)], { type: 'text/csv' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `poisson-catch-log-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
}

function Entry({ entry, onNote, onRemove, onAsk }) {
    const [note, setNote] = useState(entry.note || '');
    const saveNote = () => { if (note !== (entry.note || '')) onNote(entry.id, note.trim()); };
    return (
        <li className="log-entry">
            <div className="log-photo">
                {entry.photo ? <img src={entry.photo} alt={`Your ${entry.species}`} /> : <FishIcon />}
            </div>
            <div className="log-body">
                <div className="log-title">
                    <h3>{entry.species}</h3>
                    {entry.scientificName && entry.scientificName !== entry.species && <em>{entry.scientificName}</em>}
                </div>
                <p className="log-meta">
                    {formatDate(entry.date)}
                    {entry.placeLabel && <> · {entry.placeLabel}</>}
                    {entry.corrected
                        ? <> · named by you</>
                        : entry.confidence != null && <> · {percent(entry.confidence)} match</>}
                </p>
                <label className="field">
                    <span className="visually-hidden">Note for {entry.species}</span>
                    <textarea rows={1} maxLength={500} placeholder="Add a note: length, bait, released…" value={note}
                        onChange={(e) => setNote(e.target.value)} onBlur={saveNote} />
                </label>
                <div className="card-actions">
                    <button type="button" className="chip" onClick={() => onAsk(entry)}><ChatIcon /> Rules</button>
                    <button type="button" className="chip" onClick={() => onRemove(entry)}
                        aria-label={`Delete ${entry.species} from ${formatDate(entry.date)}`}>Delete</button>
                </div>
            </div>
        </li>
    );
}

/**
 * @param {{log: ReturnType<import('../hooks/useCatchLog.js').default>,
 *          onAsk: (question: string, place: object|null, fish: object) => void, onIdentify: () => void}} props
 */
export default function LogScreen({ log, onAsk, onIdentify }) {
    const [removed, setRemoved] = useState(null);   // the last deleted entry, for undo
    const { catches, species } = summarize(log.entries);

    const remove = (entry) => {
        log.remove(entry.id);
        setRemoved(entry);
    };
    const undo = () => {
        if (!removed) return;
        log.restore(removed);
        setRemoved(null);
    };
    const ask = (entry) => onAsk(`What are the regulations for ${entry.species}?`, entry.place,
        { species: entry.species, ragKeys: entry.ragKeys || [] });

    return (
        <main className="log">
            <section className="log-panel panel" aria-label="My catch log">
                <div className="log-head">
                    <div>
                        <span className="eyebrow">My catch log</span>
                        <h2>{catches === 0 ? 'Nothing logged yet'
                            : `${catches} ${catches === 1 ? 'catch' : 'catches'}, ${species} ${species === 1 ? 'species' : 'species'}`}</h2>
                    </div>
                    {catches > 0 && (
                        <button type="button" className="btn btn-secondary btn-small" onClick={() => download(log.entries)}>
                            Download CSV
                        </button>
                    )}
                </div>

                {log.error && <p className="notice" role="alert">{log.error}</p>}
                {removed && (
                    <p className="log-undo" role="status">
                        Deleted {removed.species}.{' '}
                        <button type="button" className="link-button" onClick={undo}>Undo</button>
                    </p>
                )}

                {catches === 0 ? (
                    <div className="explore-empty">
                        <p>Identify a fish, then choose <b>Add to my log</b> in the catch panel. Your log stays in
                            this browser on this device.</p>
                        <button type="button" className="btn btn-primary" onClick={onIdentify}>Identify a catch</button>
                    </div>
                ) : (
                    <ul className="log-list">
                        {log.entries.map((entry) => (
                            <Entry key={entry.id} entry={entry} onAsk={ask} onRemove={remove}
                                onNote={(id, note) => log.update(id, { note })} />
                        ))}
                    </ul>
                )}
                <p className="fine-print">Saved in this browser only: clearing its site data deletes the log.
                    Download it to keep a copy.</p>
            </section>
        </main>
    );
}
