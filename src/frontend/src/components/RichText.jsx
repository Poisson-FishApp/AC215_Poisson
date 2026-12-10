import { Fragment } from 'react';
import { parseRichText } from '../lib/richText.js';

const MAX_CITES = 2;

function Inline({ pieces, sources, onCite }) {
    return pieces.map((piece, i) => {
        if (piece.type === 'bold') return <strong key={i}>{piece.text}</strong>;
        if (piece.type === 'italic') return <em key={i}>{piece.text}</em>;
        if (piece.type === 'cite') {
            return (
                <span className="cites" key={i}>
                    {/* No repeats and at most two side by side (the server does the same; an older one may not) */}
                    {[...new Set(piece.numbers)].slice(0, MAX_CITES).map((n) => {
                        const source = sources[n - 1];
                        if (!source) return null;
                        return (
                            <button type="button" className="cite" key={n}
                                title={`${source.state} – ${source.title}`}
                                aria-label={`Source ${n}: ${source.title}`}
                                onClick={() => onCite(n)}>
                                {n}
                            </button>
                        );
                    })}
                </span>
            );
        }
        return <Fragment key={i}>{piece.text}</Fragment>;
    });
}

/** An answer's text with light Markdown and clickable [n] citations (see lib/richText.js). */
export default function RichText({ text, sources = [], onCite = () => {} }) {
    return parseRichText(text).map((block, i) => {
        if (block.type === 'p') {
            return (
                <p key={i}>
                    {block.lines.map((pieces, j) => (
                        <Fragment key={j}>
                            {j > 0 && <br />}
                            <Inline pieces={pieces} sources={sources} onCite={onCite} />
                        </Fragment>
                    ))}
                </p>
            );
        }
        const List = block.type;
        return (
            <List key={i}>
                {block.items.map((pieces, j) => (
                    <li key={j}><Inline pieces={pieces} sources={sources} onCite={onCite} /></li>
                ))}
            </List>
        );
    });
}
