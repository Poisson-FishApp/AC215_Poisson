// Small line icons (24 x 24, stroke = currentColor)

function Icon({ children, ...props }) {
    return (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"
            strokeLinejoin="round" aria-hidden="true" {...props}>
            {children}
        </svg>
    );
}

export const CameraIcon = (p) => (
    <Icon {...p}>
        <path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z" />
        <circle cx="12" cy="13.5" r="3.5" />
    </Icon>
);

export const ChatIcon = (p) => (
    <Icon {...p}>
        <path d="M20 12a8 8 0 0 1-11.6 7.1L4 20l1-4.2A8 8 0 1 1 20 12z" />
        <path d="M8.5 11h7M8.5 14h4" />
    </Icon>
);

export const PinIcon = (p) => (
    <Icon {...p}>
        <path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z" />
        <circle cx="12" cy="9.5" r="2.5" />
    </Icon>
);

export const CalendarIcon = (p) => (
    <Icon {...p}>
        <rect x="3.5" y="5" width="17" height="15" rx="2" />
        <path d="M3.5 10h17M8 3v4M16 3v4" />
    </Icon>
);

export const SendIcon = (p) => (
    <Icon {...p}>
        <path d="M5 12h13M13 6l6 6-6 6" />
    </Icon>
);

export const BackIcon = (p) => (
    <Icon {...p}>
        <path d="M15 5l-7 7 7 7" />
    </Icon>
);

export const RetryIcon = (p) => (
    <Icon {...p}>
        <path d="M4 12a8 8 0 0 1 14-5.3L20 9M20 4v5h-5M20 12a8 8 0 0 1-14 5.3L4 15M4 20v-5h5" />
    </Icon>
);

export const HookIcon = (p) => (
    <Icon {...p}>
        <circle cx="14" cy="4" r="1.8" />
        <path d="M14 6v9a4.5 4.5 0 0 1-9 0v-1.5l2.5 2" />
    </Icon>
);

export const FishIcon = (p) => (
    <Icon {...p}>
        <path d="M3 12c3-5 10-6 15 0-5 6-12 5-15 0z" />
        <path d="M18 12l3-3v6z" />
        <circle cx="7.5" cy="11" r="0.6" fill="currentColor" />
    </Icon>
);

export const ScrollIcon = (p) => (
    <Icon {...p}>
        <path d="M7 4h11a2 2 0 0 1 2 2v1h-4M7 4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2V7" />
        <path d="M9 9h6M9 12.5h6M9 16h4" />
    </Icon>
);

export const ExternalIcon = (p) => (
    <Icon {...p}>
        <path d="M14 5h5v5M19 5l-8 8M18 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h4" />
    </Icon>
);

export const AddPhotoIcon = (p) => (
    <Icon {...p}>
        <path d="M13 6h2l1.5-2h-6L9 6H4a1 1 0 0 0-1 1v11a1 1 0 0 0 1 1h16a1 1 0 0 0 1-1v-6" />
        <circle cx="11" cy="12.5" r="3.2" />
        <path d="M19 3v6M16 6h6" />
    </Icon>
);
