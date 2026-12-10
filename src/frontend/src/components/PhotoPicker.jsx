import { useRef, useState } from 'react';
import { AddPhotoIcon, CameraIcon } from './Icons.jsx';

/**
 * Pick a fish photo: a button that opens the file picker (the camera on a phone).
 *   dropzone  the start screen's panel, which a photo can also be dragged onto
 *   tile      the catch panel's empty photo spot: the whole spot is the button, and takes a drop
 *   iconOnly  just the add-photo icon, `label` as its name
 *   capture   'environment' (default): phones may open the camera; null: the gallery too
 */
export default function PhotoPicker({ onPick, dropzone = false, tile = false, label = 'Upload a fish photo',
                                      className = 'btn btn-primary', disabled, iconOnly = false, testId = 'photo-input',
                                      capture = 'environment' }) {
    const input = useRef(null);
    const [dragging, setDragging] = useState(false);

    const pick = (file) => {
        if (file && file.type.startsWith('image/')) onPick(file);
    };
    const open = () => input.current && input.current.click();
    const fileInput = (
        <input ref={input} type="file" accept="image/*" capture={capture || undefined} hidden
            data-testid={testId}
            onChange={(e) => { pick(e.target.files[0]); e.target.value = ''; }} />
    );

    const dragProps = {
        onDragOver: (e) => { e.preventDefault(); setDragging(true); },
        onDragLeave: () => setDragging(false),
        onDrop: (e) => { e.preventDefault(); setDragging(false); pick(e.dataTransfer.files[0]); },
    };

    if (tile) {
        return (
            <>
                <button type="button" className={`photo-tile ${dragging ? 'dragging' : ''}`} onClick={open}
                    disabled={disabled} aria-label={label} {...dragProps}>
                    <span className="photo-tile-icon" aria-hidden="true"><AddPhotoIcon /></span>
                    <span className="photo-tile-label" aria-hidden="true">{label}</span>
                    <span className="photo-tile-hint only-pointer" aria-hidden="true">or drop it here</span>
                </button>
                {fileInput}
            </>
        );
    }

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
        <div className={`dropzone ${dragging ? 'dragging' : ''}`} {...dragProps}>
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
