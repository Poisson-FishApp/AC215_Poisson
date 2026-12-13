import { useRef, useState } from 'react';
import { AddPhotoIcon, CameraIcon } from './Icons.jsx';

/**
 * Pick a fish photo: a button that opens the file picker. On a phone that's the system's own menu,
 * offering the photo library and the camera. onPick(file, {camera}): `camera` is true for a photo
 * taken with a camera button, so just taken (lib/deviceLocation.js uses it: a library photo's file
 * time is when it was picked, not when it was taken).
 *   dropzone  the start screen's panel, which a photo can also be dragged onto; on a phone it also
 *             has a "Take a photo" button that opens the camera directly
 *   tile      the catch panel's empty photo spot: the whole spot is the button, and takes a drop
 *   iconOnly  just the add-photo icon, `label` as its name
 *   capture   null (default): the library or the camera; 'environment': straight to the camera
 */
export default function PhotoPicker({ onPick, dropzone = false, tile = false, label = 'Upload a fish photo',
                                      className = 'btn btn-primary', disabled, iconOnly = false, testId = 'photo-input',
                                      capture = null }) {
    const input = useRef(null);
    const camera = useRef(null);
    const [dragging, setDragging] = useState(false);

    const pick = (file, fromCamera = false) => {
        if (file && file.type.startsWith('image/')) onPick(file, { camera: fromCamera });
    };
    const open = () => input.current && input.current.click();
    const fileInput = (
        <input ref={input} type="file" accept="image/*" capture={capture || undefined} hidden
            data-testid={testId}
            onChange={(e) => { pick(e.target.files[0], Boolean(capture)); e.target.value = ''; }} />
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
            <div className="dropzone-actions">
                {/* Phones: straight to the camera, one tap, the main action (hidden with a mouse) */}
                <button type="button" className="btn btn-primary only-touch"
                    onClick={() => camera.current && camera.current.click()}>
                    <CameraIcon /> <span>Take a photo</span>
                </button>
                {/* The library (or the camera); orange with a mouse, white below "Take a photo" on a phone */}
                <button type="button" className="btn btn-primary dropzone-upload" onClick={open}>
                    <AddPhotoIcon /> <span>{label}</span>
                </button>
            </div>
            <p className="dropzone-hint">
                <span className="only-pointer">or drop a photo here · </span>JPG, PNG or HEIC
            </p>
            {fileInput}
            <input ref={camera} type="file" accept="image/*" capture="environment" hidden data-testid="camera-input"
                onChange={(e) => { pick(e.target.files[0], true); e.target.value = ''; }} />
        </div>
    );
}
