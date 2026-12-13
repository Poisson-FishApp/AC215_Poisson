// The app's three sections, always one tap away: Identify (the start screen, or the chat in progress),
// Explore and My log. A pill of tabs beside the logo on wide screens, a tab bar along the bottom on
// phones (styles: .tabs in app.css).

import { BookIcon, MapIcon } from './Icons.jsx';
import { LogoMark } from './Logo.jsx';

// Identify is Poisson's own fish, from the logo
const IdentifyIcon = () => <LogoMark className="tab-mark" />;

const TABS = [
    { id: 'identify', label: 'Identify', icon: IdentifyIcon },
    { id: 'explore', label: 'Explore', icon: MapIcon },
    { id: 'log', label: 'My log', icon: BookIcon },
];

/**
 * @param {{active: 'identify' | 'explore' | 'log', onSelect: (id: string) => void, logCount?: number}} props
 */
export default function Tabs({ active, onSelect, logCount = 0 }) {
    return (
        <nav className="tabs" aria-label="Sections">
            {TABS.map(({ id, label, icon: TabIcon }) => {
                const current = id === active;
                const count = id === 'log' && logCount > 0 ? logCount : null;
                return (
                    <button key={id} type="button" className={`tab ${current ? 'active' : ''}`}
                        aria-current={current ? 'page' : undefined} onClick={() => onSelect(id)}
                        aria-label={count ? `${label}, ${count} ${count === 1 ? 'catch' : 'catches'}` : undefined}>
                        <TabIcon />
                        <span className="tab-label">{label}</span>
                        {count && <span className="tab-count" aria-hidden="true">{count > 99 ? '99+' : count}</span>}
                    </button>
                );
            })}
        </nav>
    );
}
