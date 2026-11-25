// The background: a golden-hour sky over the water's surface, a fishing boat with its line and hook
// running down into the water, and fish, light rays and kelp below. Flat layered SVG and CSS;
// the motion is slow and stops for visitors who ask for reduced motion (styles/scene.css).
// The shapes' editable drawings are in design/ (background-fish, boat, hook-and-kelp, sky, seafloor).

import { MARK_VIEWBOX } from './Logo.jsx';

// A wave across two 1440-wide tiles, so sliding it left by one tile loops seamlessly
function wavePath(baseY, amplitude, wavelength, height = 90) {
    const half = wavelength / 2;
    let d = `M0 ${baseY} Q ${half / 2} ${baseY - amplitude} ${half} ${baseY}`;
    for (let x = half * 2; x <= 2880; x += half) d += ` T ${x} ${baseY}`;
    return `${d} V ${height} H 0 Z`;
}

const WAVES = [
    { cls: 'wave-back', d: wavePath(34, 10, 360) },
    { cls: 'wave-mid', d: wavePath(44, 8, 480) },
    { cls: 'wave-front', d: wavePath(54, 6, 288) },
];

// Fish silhouettes, all facing right (design/background-fish.svg and, for "mark", the logo's fish in
// design/fish-mark.svg). Each has its own box; most are 100 x 50.
const FISH = {
    // a bass: long body, spiny dorsal fin
    bass: {
        viewBox: '0 0 100 50',
        shape: (
            <>
                <path d="M18,26c12-16,44-18,66-4,4,2,6,4,6,5-2,3-6,6-12,8-20,9-48,7-60-7v-2Z" />
                <path d="M20,27l-18-15,5,15-5,15,18-15Z" />
                <path d="M34.13,18.85l8.56-12.68,8.56,9.22,8.56-8.07,5.7,9.22-17.11,3.46-14.26-1.15Z" />
                <path d="M51.65,32.74l-2.43,12.47,10.18-6.15-7.75-6.32Z" />
                <circle className="fish-eye" cx="80" cy="24" r="1.8" />
            </>
        ),
    },
    // a sunfish: deep, round body
    round: {
        viewBox: '0 0 100 50',
        shape: (
            <>
                <path d="M24,25c2-19,42-23,58-5,4,4,4,8,0,11-16,17-56,13-58-6Z" />
                <path d="M31.91,26.3l-15.93-15.47,2.08,13.44-5.84,12.28,19.69-10.26Z" />
                <path d="M37.71,12.41c.88-2.24,3.42-8.01,7.58-8.38.91-.08,1.6.12,2.05.25,4.77,1.44,10.14,3.91,13.73,5.67l-23.36,2.45Z" />
                <path d="M42,40c6.24,7.48,13.72,7.48,17.46.94l-17.46-.94Z" />
                <circle className="fish-eye" cx="74" cy="21" r="2" />
            </>
        ),
    },
    // a tuna: torpedo body, crescent tail
    tuna: {
        viewBox: '0 0 100 50',
        shape: (
            <>
                <path d="M20,25c14-13,46-13,72-1,1,1,1,2,0,2-26,12-58,12-72-1Z" />
                <path d="M22,25c-8-7-14-15-18-21,6,8,8,14,9,21-1,7-3,13-9,21,4-6,10-14,18-21Z" />
                <path d="M50,16l6-9,4,9h-10Z" />
                <path d="M62.29,26l-2.43,12.47,10.18-6.15-7.75-6.32Z" />
                <circle className="fish-eye" cx="84" cy="24" r="1.6" />
            </>
        ),
    },
    // a minnow, for schools
    small: {
        viewBox: '0 0 100 50',
        shape: (
            <>
                <path d="M30,25c12-9,40-9,56,0-16,9-44,9-56,0Z" />
                <path d="M32,25l-14-8,3,8-3,8,14-8Z" />
            </>
        ),
    },
    // the logo's fish, in silhouette
    mark: {
        viewBox: MARK_VIEWBOX,
        shape: (
            <>
                <path d="M242.32,79.98c27.02-25.17,90.91-32.85,105.19-34.27,1.84-.19,3.61.72,4.88,2.52,7.66,10.71,34.07,49.01,22.97,53.36-10.37,4.06-96.6-2.84-130.1-5.73-5.98-.5-7.99-11.18-2.94-15.88Z" />
                <path d="M263.85,302.52l-16.22,64.98c-2.81,11.25,4.55,17.45,14.21,12l55.87-31.47c11.17-6.27,16.89-22.87,9.9-28.76l-39.65-33.48c-6.95-5.89-20.86,3.78-24.11,16.76v-.03Z" />
                <path d="M193.3,189.91L54.34,118.41c30.03,46.9,42.9,131.42,28.35,185.98l110.61-114.47h0Z" />
                <path d="M147.79,204.81c0-93.55,77.97-129.91,164.94-135.67,16.89-1.13,33.8,1.1,49.99,6.39,65.7,21.42,107.26,50.65,129.03,98.22,8.73,19.12,9.4,41.26,2.31,61.14-21.33,59.72-65.17,95.1-144.07,113.59-5.68,1.32-11.5,1.98-17.32,1.83-93.79-2.49-184.87-45.77-184.87-145.47v-.03Z" />
                <ellipse className="fish-eye" cx="427.45" cy="170.47" rx="21.37" ry="23.69" />
            </>
        ),
    },
};

// Fish crossing the water: depth (top, as % of the water), size, speed, direction
const SWIMMERS = [
    { kind: 'mark', top: 16, size: 100, duration: 70, delay: -18, tone: 'warm' },
    { kind: 'tuna', top: 38, size: 150, duration: 55, delay: -40, reverse: true },
    { kind: 'round', top: 60, size: 90, duration: 85, delay: -5 },
    { kind: 'bass', top: 74, size: 70, duration: 95, delay: -60, reverse: true, tone: 'far' },
    { kind: 'round', top: 30, size: 60, duration: 110, delay: -80, tone: 'far' },
];

// Schools of minnows: offsets of each fish within the school
const SCHOOL = [[0, 0], [26, -12], [30, 14], [56, 0], [60, -20], [84, 10], [92, -6]];

function Fish({ kind }) {
    return <svg viewBox={FISH[kind].viewBox} className="fish-shape">{FISH[kind].shape}</svg>;
}

function Boat() {
    // A small skiff with an angler, and the rod bent out over the water (rod tip at 176, 8)
    return (
        <svg className="boat" viewBox="0 0 200 110">
            {/* outboard motor */}
            <path className="boat-motor" d="M2 56 L14 56 L14 72 L10 92 L6 92 L8 72 L2 70 Z" />
            {/* angler: life vest, arm, head, hat */}
            <path className="boat-vest" d="M88 40 C92 36 106 36 110 40 L114 70 L84 70 Z" />
            <path className="boat-vest-strap" d="M93 40 L95 70 M105 40 L103 70" fill="none" strokeWidth="2" />
            <path className="boat-arm" d="M108 44 L128 40 L130 44 L110 52 Z" />
            <circle className="boat-head" cx="99" cy="31" r="7" />
            <path className="boat-hat" d="M89.57,31.89l17.46-5.38c.31-.1.34-.56.04-.74,0,0-3.81-2.32-3.85-2.37-3.3-5.57-12.77-2.62-12.25,3.88l-1.85,4.03c-.14.31.14.68.45.59Z" />
            {/* cooler */}
            <rect className="boat-cooler" x="40" y="58" width="26" height="12" rx="2" />
            <rect className="boat-cooler-lid" x="40" y="58" width="26" height="4" rx="2" />
            {/* hull: white topsides, a stripe, a dark bottom */}
            <path className="boat-hull" d="M8 70 L150 70 C148 80 140 90 124 94 L34 94 C20 92 12 84 8 70 Z" />
            <path className="boat-stripe" d="M10.5 77 L146.5 77 L145 81 L12.5 81 Z" />
            <path className="boat-bottom" d="M16 88 L140 88 C134 93 128 96 120 96 L36 96 C28 96 21 93 16 88 Z" />
            <path className="boat-rail" d="M8 70 L150 70" fill="none" strokeWidth="2.5" strokeLinecap="round" />
            {/* rod */}
            <path className="boat-rod" d="M126 44 C146 26 162 14 176 8" fill="none" strokeWidth="2.4" strokeLinecap="round" />
        </svg>
    );
}

function Hook() {
    return (
        <svg className="hook" viewBox="0 0 30 60">
            <circle cx="15" cy="5" r="3.2" fill="none" strokeWidth="2" />
            <path d="M15 8 V40 C15 50 4 50 4 42 L8 38" fill="none" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
            {/* a small lure */}
            <path className="lure" d="M15 14 C21 18 21 26 15 30 C9 26 9 18 15 14 Z" />
        </svg>
    );
}

function Kelp({ left, height, delay, tone = '' }) {
    return (
        <svg className={`kelp ${tone}`} style={{ left: `${left}%`, height: `${height}px`, animationDelay: `${delay}s` }}
            viewBox="0 0 40 200" preserveAspectRatio="xMidYMax meet">
            <path d="M20 200 C10 160 30 130 18 96 C8 66 28 40 20 0" fill="none" strokeWidth="5" strokeLinecap="round" />
            <path d="M19 150 C8 144 4 132 6 124 C14 128 20 138 19 150 Z" />
            <path d="M21 112 C32 106 36 94 34 86 C26 90 20 100 21 112 Z" />
            <path d="M19 66 C8 60 6 48 8 42 C16 46 20 56 19 66 Z" />
        </svg>
    );
}

export default function Scene({ start = false }) {
    return (
        <div className={`scene ${start ? 'scene-start' : ''}`} aria-hidden="true">
            <div className="sky">
                <div className="sun" />
                <svg className="cloud cloud-1" viewBox="0 0 180 60"><path d="M20 50 C4 50 4 30 22 30 C24 14 46 10 56 22 C64 6 96 6 102 24 C114 14 140 18 140 34 C160 30 176 50 156 50 Z" /></svg>
                <svg className="cloud cloud-2" viewBox="0 0 180 60"><path d="M14 50 C0 50 2 34 18 34 C22 20 42 18 50 28 C60 14 86 16 90 30 C104 24 120 36 112 50 Z" /></svg>
                <svg className="cloud cloud-3" viewBox="0 0 180 60"><path d="M20 50 C4 50 4 30 22 30 C24 14 46 10 56 22 C64 6 96 6 102 24 C114 14 140 18 140 34 C160 30 176 50 156 50 Z" /></svg>
                <svg className="birds" viewBox="0 0 120 30">
                    <path d="M4 16 Q10 8 16 14 Q22 8 28 16" />
                    <path d="M40 8 Q45 2 50 6 Q55 2 60 8" />
                    <path d="M70 20 Q74 15 78 18 Q82 15 86 20" />
                </svg>
            </div>

            <div className="water">
                <div className="glints">
                    <span /><span /><span /><span /><span />
                </div>
                <div className="rays">
                    <span /><span /><span /><span />
                </div>
                <div className="swimmers">
                    {SWIMMERS.map((f, i) => (
                        <div key={i} className={`swimmer ${f.reverse ? 'reverse' : ''} ${f.tone || ''}`}
                            style={{ top: `${f.top}%`, width: `${f.size}px`,
                                     animationDuration: `${f.duration}s`, animationDelay: `${f.delay}s` }}>
                            <div className="bob" style={{ animationDelay: `${i * -1.3}s` }}><Fish kind={f.kind} /></div>
                        </div>
                    ))}
                    {[{ top: 48, duration: 60, delay: -25 }, { top: 84, duration: 75, delay: -50, reverse: true }].map((school, i) => (
                        <div key={`school-${i}`} className={`swimmer school ${school.reverse ? 'reverse' : ''}`}
                            style={{ top: `${school.top}%`, animationDuration: `${school.duration}s`,
                                     animationDelay: `${school.delay}s` }}>
                            {SCHOOL.map(([x, y], j) => (
                                <div key={j} className="bob" style={{ left: `${x}px`, top: `${y}px`, animationDelay: `${j * -0.7}s` }}>
                                    <Fish kind="small" />
                                </div>
                            ))}
                        </div>
                    ))}
                </div>
                <div className="bubbles">
                    <span /><span /><span /><span /><span /><span />
                </div>
                <div className="seafloor">
                    <svg className="dunes" viewBox="0 0 1440 160" preserveAspectRatio="none">
                        <path className="dune-back" d="M0 70 C180 40 360 90 560 64 C760 38 940 84 1140 60 C1280 44 1380 56 1440 50 V160 H0 Z" />
                        <path className="dune-front" d="M0 112 C220 86 420 128 660 104 C880 82 1080 124 1300 100 C1360 94 1410 98 1440 96 V160 H0 Z" />
                    </svg>
                    <Kelp left={4} height={190} delay={0} />
                    <Kelp left={7} height={130} delay={-2} tone="far" />
                    <Kelp left={44} height={110} delay={-1} tone="far" />
                    <Kelp left={88} height={210} delay={-3} />
                    <Kelp left={92} height={140} delay={-1.5} tone="far" />
                </div>
            </div>

            <div className="surface">
                {WAVES.map((wave) => (
                    <svg key={wave.cls} className={`wave ${wave.cls}`} viewBox="0 0 2880 90" preserveAspectRatio="none">
                        <path d={wave.d} />
                    </svg>
                ))}
            </div>

            <div className="rig">
                <div className="rig-bob">
                    <Boat />
                    <div className="line"><Hook /></div>
                </div>
            </div>
        </div>
    );
}
