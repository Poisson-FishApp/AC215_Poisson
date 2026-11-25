import { useRef, useState } from 'react';
import { AddPhotoIcon, CameraIcon } from './Icons.jsx';

/**
 * Pick a fish photo: a button that opens the file picker (the camera on a phone), and, as `dropzone`,
 * a panel a photo can also be dragged onto. `iconOnly`: just the add-photo icon, `label` as its name.
 */
export default function PhotoPicker({ onPick, dropzone = false, label = 'Upload a fish photo', className = 'btn btn-primary',
                                      disabled, iconOnly = false, testId = 'photo-input' }) {
    const input = useRef(null);
    const [dragging, setDragging] = useState(false);

    const pick = (file) => {
        if (file && file.type.startsWith('image/')) onPick(file);
    };
    const open = () => input.current && input.current.click();
    const fileInput = (
        <input ref={input} type="file" accept="image/*" capture="environment" hidden
            data-testid={testId}
            onChange={(e) => { pick(e.target.files[0]); e.target.value = ''; }} />
    );

    if (!dropzone) {
        return (
            <>
                <button type="button" className={className} onClick={open} disabled={disabled}
                    aria-label={iconOnly ? label : undefined} title={iconOnly ? label : undefined}>
                    {iconOnly ? <AddPhotoIcon /> : <><CameraIcon /> <span>{label}</span></>}
                </button>
                {fileInput}
            </>
        );
    }

    return (
        <div className={`dropzone ${dragging ? 'dragging' : ''}`}
            onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => { e.preventDefault(); setDragging(false); pick(e.dataTransfer.files[0]); }}>
            <div className="dropzone-art" aria-hidden="true">
                <CameraIcon />
            </div>
            <button type="button" className="btn btn-primary" onClick={open}>
                <CameraIcon /> <span>{label}</span>
            </button>
            <p className="dropzone-hint">
                <span className="only-pointer">or drop a photo here · </span>JPG, PNG or HEIC
            </p>
            {fileInput}
        </div>
    );
}
